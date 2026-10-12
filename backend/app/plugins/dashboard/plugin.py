"""dashboard 插件 — 管理端仪表盘统计。"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...services.accounts import grants

if TYPE_CHECKING:
    from ...plugins.registry import PluginContext

PLUGIN = {
    "kind": "core",
    "name": "dashboard",
    "mount": "dashboard",
    "title": "仪表盘",
    "version": "1.0.0",
    "description": "站点概览统计",
    "order": 23,
    "permissions": [("dashboard.read", "查看仪表盘统计")],
}


def create_router(ctx: "PluginContext") -> APIRouter:
    from ...core.db import get_db
    from ...core.deps import require_perm
    from ...models import (
        BookSourceRow,
        MediaSourceRow,
        Role,
        RssSourceRow,
        ShelfItem,
        User,
    )
    from ...plugins.registry import all_plugins

    router = APIRouter(tags=["dashboard"])

    @router.get("")
    async def summary(
        request: Request,
        current=Depends(require_perm("dashboard.read")),
        db: AsyncSession = Depends(get_db),
    ):
        users_total = await db.scalar(select(func.count()).select_from(User))
        users_active = await db.scalar(
            select(func.count()).select_from(User).where(User.is_active)
        )
        superusers_active = await db.scalar(
            select(func.count())
            .select_from(User)
            .where(
                User.is_active,
                User.is_superuser,
            )
        )
        sources_total = await db.scalar(select(func.count()).select_from(BookSourceRow))
        rss_sources_total = await db.scalar(
            select(func.count()).select_from(RssSourceRow)
        )
        shelf_total = await db.scalar(select(func.count()).select_from(ShelfItem))
        roles_total = await db.scalar(select(func.count()).select_from(Role))
        media_sources_total = await db.scalar(
            select(func.count()).select_from(MediaSourceRow)
        )
        actor, perms = current
        recent_users = []
        if actor.is_superuser or grants(perms, "users.read"):
            recent_users = (
                (
                    await db.execute(
                        select(User).order_by(User.created_at.desc()).limit(5)
                    )
                )
                .scalars()
                .all()
            )
        components = all_plugins()
        from ..availability import availability

        states = availability(request.app)
        return {
            "users_total": users_total or 0,
            "users_active": users_active or 0,
            "superusers_active": superusers_active or 0,
            "sources_total": sources_total or 0,
            "rss_sources_total": rss_sources_total or 0,
            "shelf_total": shelf_total or 0,
            "roles_total": roles_total or 0,
            "media_sources_total": media_sources_total or 0,
            "plugins_enabled": sum(
                1 for p in components if p.kind == "plugin" and states.get(p.name, True)
            ),
            "plugins_total": sum(1 for p in components if p.kind == "plugin"),
            "rule_engines_enabled": sum(
                1 for p in components if p.kind == "engine" and states.get(p.name, True)
            ),
            "rule_engines_total": sum(1 for p in components if p.kind == "engine"),
            "core_modules_total": sum(1 for p in components if p.kind == "core"),
            "recent_users": [
                {
                    "id": u.id,
                    "username": u.username,
                    "display_name": u.display_name or u.username,
                    "created_at": u.created_at.isoformat() if u.created_at else None,
                }
                for u in recent_users
            ],
            "server_time": datetime.now(timezone.utc).isoformat(),
        }

    return router
