"""Optional WebView API and runtime setup page."""

from typing import TYPE_CHECKING, Literal

from fastapi import APIRouter


async def shutdown():
    from .service import service

    await service.shutdown()


if TYPE_CHECKING:
    from ..registry import PluginContext

PLUGIN = {
    "kind": "plugin",
    "name": "webview",
    "mount": "webview",
    "title": "WebView",
    "version": "1.0.0",
    "order": 6,
    "description": "Chromium 网页登录、人机验证和无头书源渲染",
    "requires": ["engine_legado"],
    "permissions": [("webview.use", "使用 WebView 登录与人机验证")],
    "ui": {"entry": "ui/index.html", "title": "WebView 运行环境"},
}


def create_router(ctx: "PluginContext") -> APIRouter:
    import json
    from contextlib import asynccontextmanager
    from dataclasses import replace

    from fastapi import Depends, HTTPException
    from pydantic import BaseModel, Field, model_validator
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    from ...core.db import get_db
    from ...core.deps import require_perm
    from ...legado_rule import source_login
    from ...legado_rule.analyze_url import AnalyzeUrl
    from ...models import BookSourceRow
    from ..registry import plugin_enabled
    from .service import WebViewError, service, validate_url

    async def active():
        if not plugin_enabled("webview"):
            raise HTTPException(503, "WebView 插件已停用")

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            await service.shutdown()

    router = APIRouter(
        tags=["webview"], dependencies=[Depends(active)], lifespan=lifespan
    )

    async def access(
        current=Depends(require_perm("webview.use")),
        login=Depends(require_perm("legado.login")),
    ):
        return current

    async def invoke(coro):
        try:
            return await service.call(coro)
        except WebViewError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                502, "WebView 页面操作失败，请刷新页面或重新打开会话"
            ) from exc

    @router.get("/status")
    async def status(current=Depends(access)):
        try:
            await service.call(service._ensure_browser())
            return {"ready": True, "message": "Chromium 已就绪"}
        except WebViewError as exc:
            return {"ready": False, "message": str(exc)}

    def client_id():
        from ...services.rule_interaction import interaction

        scope = interaction.get()
        if scope is None or not scope.active():
            raise HTTPException(400, "验证码操作需要前端会话标识")
        return scope.client

    @router.get("/verifications")
    async def pending_verifications(current=Depends(access)):
        return await invoke(service._pending_verifications(current[0].id, client_id()))

    class VerificationBody(BaseModel):
        code: str | None = Field(default=None, max_length=256)
        cancel: bool = False

    @router.post("/verifications/{sid}")
    async def submit_verification(
        sid: str, body: VerificationBody, current=Depends(access)
    ):
        return await invoke(
            service._settle_verification(
                sid, current[0].id, client_id(), body.code, body.cancel
            )
        )

    class OpenBody(BaseModel):
        source_url: str = Field(min_length=1, max_length=8192)
        url: str | None = Field(default=None, max_length=8192)

    @router.post("/sessions")
    async def open_session(
        body: OpenBody, current=Depends(access), db: AsyncSession = Depends(get_db)
    ):
        row = await db.scalar(
            select(BookSourceRow).where(BookSourceRow.source_url == body.source_url)
        )
        if row is None:
            raise HTTPException(404, "书源不存在")
        src = json.loads(row.raw_json)
        target = (
            body.url or source_login.web_login_url(src) or body.source_url.split("#")[0]
        )
        try:
            validate_url(target)
        except WebViewError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        # Source headers/login headers are shared with ordinary rule requests.
        spec = AnalyzeUrl(body.source_url, source=src).spec()
        spec = replace(spec, url=target, method="GET", body=None, web_js=None)
        return await invoke(service._open(current[0].id, spec))

    @router.get("/sessions/{sid}/frame")
    async def frame(sid: str, current=Depends(access)):
        return await invoke(service._frame(sid, current[0].id))

    class InputBody(BaseModel):
        type: Literal["down", "up", "move", "text", "key", "scroll", "reload"]
        x: float = Field(default=0, ge=0, le=1000, allow_inf_nan=False)
        y: float = Field(default=0, ge=0, le=720, allow_inf_nan=False)
        dx: float = Field(default=0, ge=-2000, le=2000, allow_inf_nan=False)
        dy: float = Field(default=0, ge=-2000, le=2000, allow_inf_nan=False)
        text: str = Field(default="", max_length=4000)
        key: (
            Literal[
                "Enter",
                "Tab",
                "Shift+Tab",
                "Backspace",
                "Delete",
                "Escape",
                "ArrowLeft",
                "ArrowRight",
                "ArrowUp",
                "ArrowDown",
                "Home",
                "End",
                "Control+A",
                "Meta+A",
            ]
            | None
        ) = None

        @model_validator(mode="after")
        def require_key(self):
            if self.type == "key" and self.key is None:
                raise ValueError("key 操作需要 key")
            return self

    @router.post("/sessions/{sid}/input")
    async def input_event(sid: str, body: InputBody, current=Depends(access)):
        return await invoke(service._input(sid, current[0].id, body.model_dump()))

    @router.delete("/sessions/{sid}")
    async def close_session(sid: str, current=Depends(access)):
        return await invoke(service._close(sid, current[0].id))

    @router.delete("/profile")
    async def reset_profile(source_url: str, current=Depends(access)):
        await service.reset(source_url)
        return {"ok": True}

    return router
