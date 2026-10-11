"""Viewer — FastAPI application factory with plugin architecture."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .core.config import settings
from .core.db import init_db
from .plugins.registry import (
    PluginContext,
    all_plugins,
    discover_plugins,
    enabled_plugin_names,
    plugin_enabled,
    set_disabled_plugins,
)

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    from .services import background
    from .services.toc_queue import toc_queue

    background.start()
    await toc_queue.recover()
    # 每日自动刷新（书架目录更新检查 + WebDAV 自动备份）
    from .services import daily_refresh

    daily_refresh.start()
    try:
        yield
    finally:
        await daily_refresh.stop()
        await background.shutdown()
        from .plugins.registry import shutdown_component
        from .services.source_browser import source_browser
        from .services.toc_queue import toc_queue

        await toc_queue.shutdown()
        from .services.rule_work import drain_all

        await drain_all()
        for info in reversed(app.state.components):
            try:
                await shutdown_component(info)
            except Exception:
                log.exception("Component shutdown failed: %s", info.name)
        await source_browser.shutdown()
        from .core.db import db
        from .legado_rule.net import close_clients
        from .services.image_cache import close_clients as close_image_clients

        await close_image_clients()
        await close_clients()
        if db.engine is not None:
            await db.engine.dispose()
            db.engine = None
            db.session_factory = None


FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def create_app() -> FastAPI:
    from .services.legado_browser_host import configure_legado_host

    configure_legado_host()
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    from .services.rule_interaction import InteractionMiddleware

    app.add_middleware(InteractionMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins + ["*"],
        allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    ctx = PluginContext(settings=settings)
    known = set(discover_plugins().keys())
    enabled = enabled_plugin_names()
    disabled = known - enabled
    set_disabled_plugins(disabled)

    # 缓存策略：HTML 页面（含 SPA 回退页）强制协商缓存，更新后浏览器立刻
    # 拿到新版本；接口与 DAV 响应不缓存；带 hash 的 /assets 资源保持默认。
    @app.middleware("http")
    async def _cache_headers(request: Request, call_next):
        response = await call_next(request)
        p = request.url.path
        if p.startswith("/api/") or p == "/api" or p.startswith("/dav/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif "text/html" in response.headers.get("content-type", ""):
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    api_root = "/api"
    mounted: list[str] = []
    app.state.mounted_plugins = set()
    app.state.components = all_plugins()
    plugin_prefixes = []

    for info in all_plugins():
        if info.mount:
            plugin_prefixes.append((f"{api_root}/{info.mount}", info.name))
        if info.mount_root:
            plugin_prefixes.append((f"/{info.mount_root}", info.name))
        if info.name not in enabled or not plugin_enabled(info.name):
            continue
        if info.create_router is None:
            continue  # engine-only plugin, nothing to mount
        try:
            router = info.create_router(ctx)
            root_router = (
                info.create_root_router(ctx)
                if info.create_root_router and info.mount_root
                else None
            )
            if not isinstance(router, APIRouter) or (
                root_router is not None and not isinstance(root_router, APIRouter)
            ):
                raise TypeError("Component factories must return APIRouter")
        except Exception:
            if info.kind == "core":
                raise
            log.exception("Optional component failed to initialize: %s", info.name)
            disabled.add(info.name)
            set_disabled_plugins(disabled)
            continue
        app.include_router(router, prefix=f"{api_root}/{info.mount}")
        app.state.mounted_plugins.add(info.name)
        mounted.append(info.mount)
        # 可选的站点根路径路由（如 WebDAV 服务端 /dav）
        if info.create_root_router is not None and info.mount_root:
            app.include_router(root_router, prefix=f"/{info.mount_root}")
            mounted.append(f"{info.mount_root} (root)")

    from .plugins.availability import PluginAvailabilityMiddleware, snapshot

    app.add_middleware(
        PluginAvailabilityMiddleware,
        owner_app=app,
        prefixes=sorted(plugin_prefixes, key=lambda item: -len(item[0])),
    )
    original_openapi = app.openapi

    def active_openapi():
        schema = dict(original_openapi())
        active = snapshot(app)["plugins"]
        schema["paths"] = {
            path: item
            for path, item in schema["paths"].items()
            if not any(
                (path == prefix or path.startswith(prefix + "/"))
                and not active.get(owner, False)
                for prefix, owner in plugin_prefixes
            )
        }
        return schema

    app.openapi = active_openapi

    @app.get("/api/health")
    async def health():
        return {
            "status": "ok",
            "app": settings.app_name,
            **snapshot(app),
        }

    # Serve built frontend when present (production mode).
    if FRONTEND_DIST.exists():
        from starlette.exceptions import HTTPException as StarletteHTTPException

        class _SPA(StaticFiles):
            async def get_response(self, path: str, scope):  # type: ignore[override]
                # 未匹配的 /api 路径不回退到前端页面：避免旧进程/未启用插件时
                # 接口请求被静默吞成 HTML（GET 返回 index.html、POST 变 405）
                # 注意 Windows 上 path 分隔符可能是 "\"
                rel = path.replace("\\", "/").lstrip("/")
                if rel == "api" or rel.startswith("api/"):
                    from starlette.responses import JSONResponse

                    return JSONResponse({"detail": "Not Found"}, status_code=404)
                try:
                    response = await super().get_response(path, scope)
                except StarletteHTTPException as exc:
                    if exc.status_code != 404:
                        raise
                    response = await super().get_response("index.html", scope)
                else:
                    if response.status_code == 404:
                        response = await super().get_response("index.html", scope)
                return response

        app.mount("/", _SPA(directory=str(FRONTEND_DIST), html=True), name="spa")

    print(f"[viewer] mounted plugins: {', '.join(mounted) or '(none)'}")
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
