"""Live availability for every mounted plugin, including root and WS routes."""

from typing import Any

from starlette.responses import JSONResponse

from .registry import all_plugins, plugin_enabled


def availability(app: Any) -> dict[str, bool]:
    mounted = getattr(app.state, "mounted_plugins", None)
    components = {info.name: info for info in all_plugins()}
    active: dict[str, bool] = {}

    def available(name: str, visiting: frozenset[str]) -> bool:
        if name in active:
            return active[name]
        info = components.get(name)
        if info is None or name in visiting:
            return False
        loaded = mounted is None or info.create_router is None or name in mounted
        active[name] = (
            loaded
            and plugin_enabled(name)
            and all(
                available(required, visiting | {name}) for required in info.requires
            )
        )
        return active[name]

    for name in components:
        available(name, frozenset())
    return active


def snapshot(app: Any) -> dict[str, dict[str, bool]]:
    enabled = availability(app)
    permissions: dict[str, bool] = {}
    for info in all_plugins():
        for key, _ in info.permissions:
            permissions[key] = permissions.get(key, False) or enabled[info.name]
    return {"plugins": enabled, "permissions": permissions}


class PluginAvailabilityMiddleware:
    def __init__(self, app, *, owner_app, prefixes):
        self.app = app
        self.owner_app = owner_app
        self.prefixes = prefixes

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            path = scope.get("path", "")
            for prefix, owner in self.prefixes:
                if path == prefix or path.startswith(prefix + "/"):
                    if not availability(self.owner_app).get(owner, False):
                        if scope["type"] == "websocket":
                            await send({"type": "websocket.close", "code": 1008})
                        else:
                            await JSONResponse(
                                {"detail": "组件未启用或尚未加载"}, status_code=404
                            )(scope, receive, send)
                        return
                    break
        await self.app(scope, receive, send)
