"""Plugin state changes must affect running routes and preserve existing packages."""

import asyncio
import io
import types
import zipfile

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import db as core_db
from app.core import deps
from app.models import Base
from app.plugins import registry
from app.plugins.availability import PluginAvailabilityMiddleware, snapshot


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'plugins.db'}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(core_db.db, "engine", engine)
    monkeypatch.setattr(core_db.db, "session_factory", factory)
    previous = set(registry._DISABLED_PLUGINS)

    async def prepare():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(prepare())
    registry.set_disabled_plugins(set())
    yield factory
    registry.set_disabled_plugins(previous)
    asyncio.run(engine.dispose())


def make_app():
    app = FastAPI()
    app.state.mounted_plugins = set()
    prefixes = []
    for info in registry.all_plugins():
        if info.create_router is None:
            continue
        router = info.create_router(registry.PluginContext(settings=None))
        app.include_router(router, prefix=f"/api/{info.mount}")
        app.state.mounted_plugins.add(info.name)
        prefixes.append((f"/api/{info.mount}", info.name))
        if info.mount_root:
            app.include_router(
                info.create_root_router(None), prefix=f"/{info.mount_root}"
            )
            prefixes.append((f"/{info.mount_root}", info.name))
    app.add_middleware(PluginAvailabilityMiddleware, owner_app=app, prefixes=prefixes)
    app.dependency_overrides[deps.get_current_user] = lambda: (
        types.SimpleNamespace(id=1, is_superuser=True),
        ["*"],
    )

    @app.get("/api/health")
    async def health():
        return snapshot(app)

    return app


@pytest.mark.parametrize(
    "name,path",
    [
        ("rss", "/api/rss/sources"),
        ("media", "/api/media/sources"),
        ("content_purify", "/api/purify/packs"),
        ("webdav", "/api/webdav/config"),
        ("engine_legado", "/api/legado/login/form"),
        ("webview", "/api/webview/verifications"),
        ("protocol_bridge", "/api/protocol-bridge/handlers"),
        ("protocol_legado", "/api/protocol-legado/resolve"),
    ],
)
def test_running_optional_routes_follow_state(isolated_db, name, path):
    app = make_app()

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as client:
            # Missing query fields or a method mismatch still reaches a mounted router.
            initial = await client.get(path)
            assert initial.status_code != 404, initial.text
            registry.set_disabled_plugins({name})
            assert (await client.get(path)).status_code == 404
            assert (await client.get("/api/health")).json()["plugins"][name] is False
            for key, _ in registry.discover_plugins()[name].permissions:
                assert snapshot(app)["permissions"][key] is False
            if name == "webdav":
                assert (await client.request("PROPFIND", "/dav/")).status_code == 404
            registry.set_disabled_plugins(set())
            assert (await client.get(path)).status_code == initial.status_code

    asyncio.run(scenario())


def test_toggle_response_and_dependency_block(isolated_db):
    app = make_app()

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as client:
            assert (
                await client.post("/api/plugins/rss/toggle", json={"enabled": False})
            ).status_code == 400
            result = await client.post(
                "/api/plugins/protocol_legado/toggle", json={"enabled": False}
            )
            assert (
                result.status_code == 200
                and result.json()["plugins"]["protocol_legado"] is False
            )
            result = await client.post(
                "/api/plugins/rss/toggle", json={"enabled": False}
            )
            assert (
                result.status_code == 200
                and result.json()["permissions"]["rss.read"] is False
            )
            assert (await client.get("/api/rss/sources")).status_code == 404
            assert (
                await client.post("/api/plugins/auth/toggle", json={"enabled": False})
            ).status_code == 400

    asyncio.run(scenario())


def test_no_mounted_routes_not_advertised_as_active(isolated_db):
    app = make_app()
    app.state.mounted_plugins.discard("rss")
    assert not snapshot(app)["plugins"]["rss"]
    assert not snapshot(app)["permissions"]["rss.read"]


def test_unloaded_dependency_blocks_routes_and_management_ui(isolated_db):
    app = make_app()
    app.state.mounted_plugins.discard("rss")
    assert not snapshot(app)["plugins"]["protocol_legado"]
    app.state.mounted_plugins.discard("webview")

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as client:
            assert (await client.get("/api/protocol-legado/resolve")).status_code == 404
            assert (await client.get("/api/plugins/webview/ui")).status_code == 409
            rows = (await client.get("/api/plugins")).json()["items"]
            item = next(row for row in rows if row["name"] == "protocol_legado")
            assert "rss" in item["missingDependencies"]

    asyncio.run(scenario())


def test_cleanup_failure_does_not_undo_successful_disable(isolated_db, monkeypatch):
    app = make_app()

    async def fail_cleanup(info):
        raise RuntimeError("cleanup failed")

    monkeypatch.setattr(registry, "shutdown_component", fail_cleanup)

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as client:
            result = await client.post(
                "/api/plugins/protocol_legado/toggle", json={"enabled": False}
            )
            assert result.status_code == 200
            assert result.json()["plugins"]["protocol_legado"] is False
            assert (await client.get("/api/protocol-legado/resolve")).status_code == 404

    asyncio.run(scenario())


def test_protocol_handler_unavailable_after_owner_disable():
    from app.plugins.protocol_bridge.service import (
        ProtocolBridgeError,
        handler_catalog,
        resolve_uri,
    )
    from app.plugins.protocol_legado.plugin import create_router

    create_router(None)
    try:
        registry.set_disabled_plugins({"protocol_legado"})
        assert not any(row["handler"] == "protocol_legado" for row in handler_catalog())
        with pytest.raises(ProtocolBridgeError, match="没有插件"):
            resolve_uri(
                "legado://import/bookSource?src=https%3A%2F%2Fexample.test%2Fsource.json"
            )
    finally:
        registry.set_disabled_plugins(set())


@pytest.mark.parametrize(
    "field,value",
    [
        ("order", {}),
        ("requires", "rss"),
        ("permissions", ["bad"]),
        ("mount", "../escape"),
        ("mount", "C:\\escape"),
        ("name", "../bad"),
        ("mount_root", "fixture"),
    ],
)
def test_invalid_manifest_is_rejected(field, value):
    manifest = dict(name="fixture", mount="fixture", order=100)
    manifest[field] = value
    with pytest.raises((ValueError, TypeError)):
        registry.validate_manifest(
            manifest, types.SimpleNamespace(create_router=lambda ctx: None)
        )


@pytest.mark.parametrize("entry", ["../plugin.py", "C:/plugin.py", "nested\\plugin.py"])
def test_zip_rejects_windows_and_parent_paths(entry):
    from fastapi import HTTPException

    from app.plugins.plugins_admin.plugin import _plan_install

    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("plugin.py", "PLUGIN = {}")
        archive.writestr(entry, "bad")
    data = raw.getvalue()
    # ZipInfo normalizes Windows separators on creation; model a received ZIP.
    if "\\" in entry:
        data = data.replace(entry.replace("\\", "/").encode(), entry.encode())
    with zipfile.ZipFile(io.BytesIO(data)) as archive, pytest.raises(HTTPException):
        _plan_install(archive, "fixture.zip")


def test_failed_extraction_preserves_existing_package(tmp_path, monkeypatch):
    from app.plugins.plugins_admin.plugin import create_router

    root = tmp_path / "packages"
    old = root / "fixture"
    old.mkdir(parents=True)
    original = old / "plugin.py"
    original.write_text("original package", encoding="utf-8")
    monkeypatch.setattr(registry, "__file__", str(root / "registry.py"))
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("plugin.py", "PLUGIN = {}")
    monkeypatch.setattr(
        zipfile.ZipFile,
        "read",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("extraction failed")),
    )
    app = FastAPI()
    app.include_router(create_router(None), prefix="/api/plugins")
    app.dependency_overrides[deps.require_superuser] = lambda: object()

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as client:
            r = await client.post(
                "/api/plugins/install",
                files={"file": ("fixture.zip", raw.getvalue(), "application/zip")},
            )
            assert r.status_code == 400

    asyncio.run(scenario())
    assert original.read_text(encoding="utf-8") == "original package"


def test_media_disabled_does_not_touch_db(monkeypatch):
    from app.services.media_refresh import refresh_all_media

    registry.set_disabled_plugins({"media"})
    monkeypatch.setattr(
        core_db,
        "get_session_factory",
        lambda: (_ for _ in ()).throw(AssertionError("DB used")),
    )
    try:
        assert asyncio.run(refresh_all_media()) == {
            "items": 0,
            "refreshed": 0,
            "changed": 0,
        }
    finally:
        registry.set_disabled_plugins(set())


def test_optional_factory_failure_does_not_take_down_core(isolated_db, monkeypatch):
    from app import main

    info = registry.discover_plugins()["media"]
    monkeypatch.setattr(info, "create_router", lambda ctx: None)
    app = main.create_app()
    active = snapshot(app)["plugins"]
    assert active["auth"] and active["books"] and active["plugins"]
    assert not active["media"] and not active["protocol_legado"]
    assert not any(path.startswith("/api/media") for path in app.openapi()["paths"])


def test_toc_worker_shutdown_cancels_and_finishes_queue(monkeypatch):
    from app.services import toc_queue as module

    marked = []

    async def scenario():
        started = asyncio.Event()

        async def process(job):
            started.set()
            await asyncio.Event().wait()

        async def mark(job, message):
            marked.append(job)

        monkeypatch.setattr(module, "process_job", process)
        monkeypatch.setattr(module, "_mark_error", mark)
        queue = module.TocQueue()
        queue.enqueue(1)
        queue.enqueue(2)
        await started.wait()
        worker = queue._worker
        await queue.shutdown()
        assert worker.done() and queue._worker is None and queue._q.empty()
        await queue._q.join()

    asyncio.run(scenario())
    assert marked == [1, 2]
