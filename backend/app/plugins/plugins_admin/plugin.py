"""插件管理核心模块 — 组件开关管理 + ZIP 安装（仅超级管理员）。"""

import asyncio
import functools
import io
import logging
import re
import zipfile
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel

if TYPE_CHECKING:
    from ...plugins.registry import PluginContext

PLUGIN = {
    "kind": "core",
    "name": "plugins",
    "mount": "plugins",
    "title": "插件管理",
    "version": "1.2.0",
    "description": "按规则引擎、插件、核心模块查看组件；管理可选组件并安装 ZIP",
    "order": 22,
    "permissions": [("plugins.manage", "管理规则引擎与插件")],
}

# ZIP 安装的安全上限
_MAX_ZIP_BYTES = 50 * 1024 * 1024  # 压缩包体积
_MAX_TOTAL_UNCOMPRESSED = 128 * 1024 * 1024  # 解压后总体积
_MAX_MEMBERS = 2000  # 条目数量
log = logging.getLogger(__name__)


def _sanitize_dirname(name: str) -> str:
    """把任意字符串收敛成合法的插件目录名。

    registry 会跳过以 '_' 开头的包，这里同样剥掉前导下划线。
    """
    cleaned = re.sub(r"[^A-Za-z0-9\-]", "_", name).lstrip("_-")
    return cleaned or "uploaded_plugin"


def _plan_install(
    zf: zipfile.ZipFile, upload_name: str
) -> tuple[list[zipfile.ZipInfo], str, int]:
    """校验 ZIP 内容并推断安装布局 → (待解压成员, 目录名, 剥离的前置段数)。

    - ``plugin.py`` 在压缩包根目录：原样解压（strip=0），目录名取上传文件名；
    - ``plugin.py`` 在唯一顶层目录内：剥掉该目录层解压（strip=1）。
    """
    members = [
        i
        for i in zf.infolist()
        if not i.is_dir()
        and not i.filename.startswith("__MACOSX/")
        and PurePosixPath(i.filename).name != ".DS_Store"
    ]
    if not members:
        raise HTTPException(400, "ZIP 内没有文件")
    if len(members) > _MAX_MEMBERS:
        raise HTTPException(400, f"ZIP 内文件过多（>{_MAX_MEMBERS}）")
    if sum(i.file_size for i in members) > _MAX_TOTAL_UNCOMPRESSED:
        raise HTTPException(400, "解压后的总体积超过限制")

    # zip-slip 防护：拒绝绝对路径与 ..
    for m in members:
        original = m.orig_filename
        p = PurePosixPath(original)
        if (
            p.is_absolute()
            or ".." in p.parts
            or "\\" in original
            or ":" in original
            or "\x00" in original
        ):
            raise HTTPException(400, f"ZIP 内包含非法路径: {m.filename}")

    def is_junk(parts: tuple[str, ...]) -> bool:
        return bool(parts) and (parts[0] == "__MACOSX" or ".DS_Store" in parts)

    candidates = []
    for m in members:
        parts = PurePosixPath(m.filename).parts
        if not parts or is_junk(parts):
            continue
        if parts[-1] == "plugin.py":
            candidates.append(parts)

    if not candidates:
        raise HTTPException(
            400, "ZIP 中找不到 plugin.py：包根目录或唯一子目录下需有 plugin.py"
        )

    top = min(candidates, key=len)  # 取最浅的 plugin.py
    if len(top) == 1:
        # plugin.py 在压缩包根目录 → 用上传文件名做插件目录名
        stem = Path(upload_name or "plugin.zip").stem
        dirname = _sanitize_dirname(stem)
        return members, dirname, 0

    root = top[0]
    mixed = {
        PurePosixPath(m.filename).parts[0]
        for m in members
        if PurePosixPath(m.filename).parts
        and not is_junk(PurePosixPath(m.filename).parts)
    } - {root}
    if mixed:
        raise HTTPException(
            400,
            f"ZIP 结构不支持：除 {root}/ 外还有顶层条目 {sorted(mixed)[:3]}",
        )
    dirname = _sanitize_dirname(root)
    # 剥掉顶层目录层，把该目录的“内容”作为插件包体
    stripped = [i for i in members if len(PurePosixPath(i.filename).parts) > 1]
    return stripped, dirname, 1


def create_router(ctx: "PluginContext") -> APIRouter:
    from ...core.deps import require_superuser
    from ...plugins import registry as registry_mod
    from ...plugins.registry import all_plugins, load_plugin_ui, toggle_plugin

    router = APIRouter(tags=["plugins"])
    mutation_lock = asyncio.Lock()

    def serialized(operation):
        @functools.wraps(operation)
        async def wrapped(*args, **kwargs):
            async with mutation_lock:
                return await operation(*args, **kwargs)

        return wrapped

    class ToggleBody(BaseModel):
        enabled: bool

    @router.get("")
    async def list_plugins(
        request: Request,
        current=Depends(require_superuser),
    ):
        from ..availability import availability

        active = availability(request.app)
        return {
            "items": [
                {
                    "name": p.name,
                    "title": p.title,
                    "version": p.version,
                    "description": p.description,
                    "mount": p.mount,
                    "kind": p.kind,
                    "kindLabel": registry_mod.PLUGIN_KIND_LABELS[p.kind],
                    "requires": list(p.requires),
                    "missingDependencies": [
                        name for name in p.requires if not active.get(name, False)
                    ],
                    "canToggle": p.kind != "core",
                    "legacyManifest": p.legacy_manifest,
                    "enabled": registry_mod.plugin_enabled(p.name),
                    "active": active[p.name],
                    "ui": {"title": p.ui.title} if p.ui is not None else None,
                }
                for p in all_plugins()
            ]
        }

    @router.get("/{name}/ui")
    async def plugin_ui(
        name: str,
        request: Request,
        current=Depends(require_superuser),
    ):
        info = next((p for p in all_plugins() if p.name == name), None)
        if info is None:
            raise HTTPException(404, "组件不存在")
        if info.ui is None:
            raise HTTPException(404, "该组件没有管理界面")
        from ..availability import availability

        if not availability(request.app).get(name, False):
            raise HTTPException(409, "组件未启用或尚未加载，无法打开管理界面")
        try:
            html = load_plugin_ui(info)
        except (OSError, UnicodeError, ValueError) as exc:
            raise HTTPException(500, "插件界面文件不可用") from exc
        return {
            "name": info.name,
            "title": info.ui.title,
            "apiBase": f"/{info.mount}" if info.mount else None,
            "html": html,
        }

    @router.post("/{name}/toggle")
    @serialized
    async def toggle(
        name: str,
        body: ToggleBody,
        request: Request,
        current=Depends(require_superuser),
    ):
        known = {p.name for p in all_plugins()}
        if name not in known:
            raise HTTPException(404, "组件不存在")
        info = next(p for p in all_plugins() if p.name == name)
        if info.kind == "core":
            raise HTTPException(400, "核心模块固定启用，不能停用")
        try:
            await toggle_plugin(name, body.enabled)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        # keep the live disabled-set in sync so engine lookups respect it
        from ...plugins.registry import _DISABLED_PLUGINS, set_disabled_plugins

        disabled = set(_DISABLED_PLUGINS)
        if body.enabled:
            disabled.discard(name)
        else:
            disabled.add(name)
        set_disabled_plugins(disabled)
        if not body.enabled:
            try:
                await registry_mod.shutdown_component(info)
            except Exception:
                # The persisted state and access guard already deny new work.
                log.exception("Component cleanup failed after disabling: %s", name)
        from ..availability import snapshot

        state = snapshot(request.app)
        note = (
            "组件尚未加载，重启后端后启用"
            if body.enabled and not state["plugins"][name]
            else None
        )
        return {"ok": True, "note": note, **state}

    @router.post("/install", status_code=201)
    @serialized
    async def install_plugin(
        request: Request,
        file: UploadFile = File(...),
        current=Depends(require_superuser),
    ):
        """上传 ZIP 安装插件。

        - 包内根目录（或唯一子目录）需含 ``plugin.py``；
        - 安装即校验导入，失败自动回滚并返回原因；
        - 规则引擎即时生效；带 API 的组件需重启后端挂载。
        """
        import importlib
        import shutil
        import sys

        raw = await file.read()
        if len(raw) > _MAX_ZIP_BYTES:
            raise HTTPException(400, "ZIP 文件过大（>50MB）")
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile as exc:
            raise HTTPException(400, "不是有效的 ZIP 文件") from exc

        base_pkg = registry_mod.__package__  # e.g. "app.plugins"
        pkg_root = Path(registry_mod.__file__).parent  # .../app/plugins

        def purge_modules(dirname: str) -> None:
            prefix = f"{base_pkg}.{dirname}"
            for mod_name in [
                k
                for k in list(sys.modules)
                if k == prefix or k.startswith(prefix + ".")
            ]:
                del sys.modules[mod_name]

        def refresh_import_caches() -> None:
            """让导入系统看到刚落盘的新包目录。

            仅 invalidate_caches() 在部分 Python 版本上不足以刷新
            sys.path_importer_cache 里缓存的 FileFinder（目录列表按 mtime
            粒度失效），同一秒内新建的插件目录会被当作不存在；
            这里把整个 path-importer 缓存清掉，强制重新扫描。
            """
            importlib.invalidate_caches()
            sys.path_importer_cache.clear()

        # 单个 with 块内完成「规划 + 解压」，避免 ZipFile 提前 close。
        with zf:
            members, dirname, strip = _plan_install(zf, file.filename or "")

            dest = pkg_root / dirname
            if dest.is_symlink() or dest.resolve().parent != pkg_root.resolve():
                raise HTTPException(400, "插件目录不在安装根目录内")
            backup = pkg_root / f"_backup_{dirname}_{id(file)}"
            staging = pkg_root / f"_upload_{dirname}_{id(file)}"
            had_old = dest.exists()
            activated = backed_up = False

            existing_info = next(
                (
                    p
                    for p in all_plugins()
                    if p.module_name == f"{base_pkg}.{dirname}.plugin"
                ),
                None,
            )
            if existing_info is not None and existing_info.kind == "core":
                raise HTTPException(400, "核心模块不能通过插件 ZIP 覆盖安装")

            try:
                shutil.rmtree(staging, ignore_errors=True)
                staging.mkdir(parents=True)
                for m in members:
                    parts = PurePosixPath(m.filename).parts[strip:]
                    if not parts:
                        continue
                    target = staging.joinpath(*parts)
                    if staging.resolve() not in target.resolve().parents:
                        raise ValueError("ZIP 路径超出插件目录")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(m))

                # Python 3.14 起 iter_modules 不再把缺 __init__.py 的目录
                # 当作包，registry 会发现不了插件 —— 缺就补一个空的。
                init_file = staging / "__init__.py"
                if not init_file.exists():
                    init_file.write_text("", encoding="utf-8")

                if had_old:
                    shutil.move(str(dest), str(backup))
                    backed_up = True
                shutil.move(str(staging), str(dest))
                activated = True

                # 新建的包目录可能落在 FileFinder 的目录缓存（按 mtime 粒度）
                # 之内，必须先失效导入缓存，否则 import/发现都看不到新目录。
                refresh_import_caches()

                # 校验：真实走一遍 import，PLUGIN 不合规视为坏包并回滚
                if existing_info is not None:
                    await registry_mod.shutdown_component(existing_info)
                purge_modules(dirname)
                module = importlib.import_module(f"{base_pkg}.{dirname}.plugin")
                manifest_obj = getattr(module, "PLUGIN", None)
                legacy = False
                if not isinstance(manifest_obj, dict):
                    manifest_obj = getattr(module, "meta", None)
                    legacy = isinstance(manifest_obj, dict)
                if not isinstance(manifest_obj, dict) or not manifest_obj.get("name"):
                    raise ValueError(
                        "plugin.py 缺少有效的 PLUGIN 声明（需至少包含 name 与 kind）"
                    )
                registry_mod.validate_manifest(manifest_obj, module)
                others = [p for p in all_plugins() if p.module_name != module.__name__]
                if any(
                    p.name == manifest_obj["name"]
                    or (manifest_obj.get("mount") and p.mount == manifest_obj["mount"])
                    or (
                        manifest_obj.get("mount_root")
                        and p.mount_root == manifest_obj["mount_root"]
                    )
                    for p in others
                ):
                    raise ValueError("组件名称或路由挂载点与其他组件冲突")
                engine_meta = getattr(module, "ENGINE", {})
                if isinstance(engine_meta, dict) and engine_meta:
                    key = str(engine_meta.get("key") or manifest_obj["name"])
                    if any(
                        e.key == key
                        and e.plugin_name
                        != (existing_info.name if existing_info else None)
                        for e in registry_mod.all_engines()
                    ):
                        raise ValueError("规则引擎标识与其他组件冲突")
                declared_kind = str(manifest_obj.get("kind") or "").strip().lower()
                if legacy and not declared_kind:
                    declared_kind = (
                        "engine"
                        if isinstance(getattr(module, "ENGINE", None), dict)
                        and callable(getattr(module, "create_engine", None))
                        else "plugin"
                    )
                if declared_kind not in registry_mod.PLUGIN_KINDS:
                    raise ValueError("PLUGIN.kind 必须是 engine、plugin 或 core")
                if declared_kind == "core":
                    raise ValueError("外部安装包不能声明为核心模块")
                if declared_kind == "engine" and not (
                    isinstance(getattr(module, "ENGINE", None), dict)
                    and callable(getattr(module, "create_engine", None))
                ):
                    raise ValueError("规则引擎声明需要同时提供 ENGINE 与 create_engine")
                ui_info = registry_mod.parse_plugin_ui(manifest_obj, module)
                if (
                    not callable(getattr(module, "create_router", None))
                    and not (
                        declared_kind == "engine"
                        and callable(getattr(module, "create_engine", None))
                    )
                    and ui_info is None
                ):
                    raise ValueError(
                        "插件需要 API、规则引擎或 PLUGIN.ui 中的至少一种能力"
                    )
            except HTTPException:
                purge_modules(dirname)
                if activated and dest.exists():
                    shutil.rmtree(dest, ignore_errors=True)
                if backed_up and backup.exists():
                    shutil.move(str(backup), str(dest))
                raise
            except Exception as exc:  # noqa: BLE001 — 任何加载失败都回滚
                purge_modules(dirname)
                if activated and dest.exists():
                    shutil.rmtree(dest, ignore_errors=True)
                if backed_up and backup.exists():
                    shutil.move(str(backup), str(dest))
                msg = repr(exc) if len(repr(exc)) < 300 else type(exc).__name__
                raise HTTPException(400, f"插件加载失败，已回滚：{msg}") from exc
            finally:
                shutil.rmtree(staging, ignore_errors=True)
                if activated and backup.exists() and dest.exists():
                    shutil.rmtree(backup, ignore_errors=True)

        # 让新插件进入注册表；引擎缓存清空以便覆盖安装后重建实例
        refresh_import_caches()
        registry_mod.discover_plugins(force=True)
        # Existing mounted handlers still reference the old Python module.
        # Keep them inaccessible until the next app assembly.
        mounted = getattr(request.app.state, "mounted_plugins", None)
        if mounted is not None:
            mounted.discard(manifest_obj["name"])

        info = next((p for p in all_plugins() if p.name == manifest_obj["name"]), None)
        has_router = bool(info and info.create_router)
        has_ui = bool(info and info.ui)
        if info and info.kind == "engine":
            note = (
                "规则引擎已生效；附带的 API 路由将在重启后端后挂载。"
                if has_router
                else "规则引擎已即时生效。"
            )
        else:
            if has_router:
                note = "插件安装成功；API 路由将在重启后端后挂载生效。"
            elif has_ui:
                note = "插件界面已安装，可从插件管理中打开。"
            else:
                note = "插件安装成功。"
        return {
            "ok": True,
            "name": manifest_obj["name"],
            "title": manifest_obj.get("title", manifest_obj["name"]),
            "version": manifest_obj.get("version", "?"),
            "kind": info.kind if info else declared_kind,
            "note": note,
        }

    return router
