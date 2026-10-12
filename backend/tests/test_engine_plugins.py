"""Tests for the pluggable source-engine architecture."""

from __future__ import annotations

import asyncio

import pytest

from app.plugins.registry import (
    PluginContext,
    all_engines,
    all_plugins,
    discover_plugins,
    engine_keys,
    get_engine,
    plugin_enabled,
    set_disabled_plugins,
    toggle_plugin,
)


class TestEngineRegistry:
    def test_legado_engine_discovered(self):
        discover_plugins(force=True)
        keys = engine_keys()
        assert "legado" in keys
        info = next(e for e in all_engines() if e.key == "legado")
        assert info.plugin_name == "engine_legado"
        assert info.title

    def test_get_engine_instance_and_missing_key(self):
        ctx = PluginContext(settings=None)
        eng = get_engine("legado", ctx)
        # interface contract required by the books plugin
        for op in ("search_book", "book_info", "get_toc", "get_content"):
            assert callable(getattr(eng, op, None)), op
        # same instance is cached
        assert get_engine("legado", ctx) is eng
        assert get_engine(None, ctx) is eng
        # Removed or misspelled engines must not silently execute another engine.
        with pytest.raises(KeyError, match="no source engine"):
            get_engine("does-not-exist", ctx)
        assert type(eng).__name__ == "LegadoEngine"

    def test_disabled_plugin_blocks_engine(self):
        set_disabled_plugins({"engine_legado"})
        try:
            try:
                get_engine("legado", PluginContext(settings=None))
                raised = False
            except KeyError:
                raised = True
            assert raised, "disabled engine plugin must raise KeyError"
        finally:
            set_disabled_plugins(set())

    def test_matches_sniffing(self):
        eng = get_engine("legado", PluginContext(settings=None))
        assert eng.matches({"bookSourceUrl": "http://x"}) is True
        assert eng.matches({"foo": 1}) is False
        assert eng.matches("nope") is False

    def test_hybrid_plugin_has_login_router(self):
        discover_plugins(force=True)
        info = discover_plugins()["engine_legado"]
        # 引擎 + API 混合插件：登录端点挂 /api/legado
        assert info.mount == "legado"
        assert callable(info.create_router)
        assert (
            "legado.login",
            "管理书源登录（登录/退出/登录头/Cookie）",
        ) in info.permissions

    def test_builtin_components_declare_three_kinds(self):
        discover_plugins(force=True)
        by_name = {item.name: item for item in all_plugins()}
        assert by_name["engine_legado"].kind == "engine"
        assert by_name["rss"].kind == "plugin"
        assert by_name["auth"].kind == "core"
        assert {item.kind for item in by_name.values()} == {"engine", "plugin", "core"}
        builtin_names = {
            "auth",
            "books",
            "content_purify",
            "dashboard",
            "engine_legado",
            "home",
            "js_engine",
            "plugins",
            "roles",
            "rss",
            "users",
            "webdav",
        }
        assert all(not by_name[name].legacy_manifest for name in builtin_names)

    def test_core_module_cannot_be_disabled(self):
        set_disabled_plugins({"auth"})
        try:
            assert plugin_enabled("auth") is True
            with pytest.raises(ValueError, match="core module"):
                asyncio.run(toggle_plugin("auth", False))
        finally:
            set_disabled_plugins(set())

    def test_protocol_plugin_declares_and_honors_dependencies(self):
        discover_plugins(force=True)
        by_name = {item.name: item for item in all_plugins()}
        assert by_name["protocol_legado"].requires == (
            "protocol_bridge",
            "engine_legado",
            "rss",
            "media",
        )
        assert by_name["protocol_bridge"].ui is not None
        assert by_name["protocol_bridge"].ui.entry == "ui/index.html"
        assert by_name["protocol_legado"].ui is not None
        assert by_name["protocol_legado"].ui.entry == "ui/index.html"
        assert (
            by_name["protocol_bridge"].module_name
            != by_name["protocol_legado"].module_name
        )
        names = [item.name for item in all_plugins()]
        assert names.index("protocol_bridge") < names.index("protocol_legado")
        assert names.index("engine_legado") < names.index("protocol_legado")

        with pytest.raises(ValueError, match="required by"):
            asyncio.run(toggle_plugin("protocol_bridge", False))

        set_disabled_plugins({"protocol_bridge"})
        try:
            assert plugin_enabled("protocol_bridge") is False
            assert plugin_enabled("protocol_legado") is False
        finally:
            set_disabled_plugins(set())
