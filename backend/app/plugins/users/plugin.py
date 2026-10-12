"""users 插件 — 管理员用户管理。"""

import secrets
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...services.accounts import (
    Username,
    check_target,
    delete_account_data,
    retain_active_superuser,
    validate_roles,
)

if TYPE_CHECKING:
    from ...plugins.registry import PluginContext

PLUGIN = {
    "kind": "core",
    "name": "users",
    "mount": "users",
    "title": "用户管理",
    "version": "1.0.0",
    "description": "管理员对用户账号进行增删改查、分配权限组",
    "order": 20,
    "permissions": [
        ("users.read", "查看用户列表"),
        ("users.create", "创建用户"),
        ("users.update", "修改用户"),
        ("users.delete", "删除用户"),
        ("users.reset_password", "重置用户密码"),
    ],
}


def create_router(ctx: "PluginContext") -> APIRouter:
    from ...core.db import get_db
    from ...core.deps import require_perm
    from ...core.security import hash_password
    from ...models import User

    router = APIRouter(tags=["users"])

    class CreateBody(BaseModel):
        username: Username
        password: str = Field(min_length=6, max_length=128)
        display_name: str = Field(default="", max_length=64)
        email: str = Field(default="", max_length=128)
        is_superuser: bool = False
        role_ids: list[int] = Field(default_factory=list, max_length=100)

    class UpdateBody(BaseModel):
        display_name: str | None = Field(default=None, max_length=64)
        email: str | None = Field(default=None, max_length=128)
        bio: str | None = Field(default=None, max_length=2000)
        avatar_hue: int | None = Field(default=None, ge=0, le=360)
        is_active: bool | None = None
        is_superuser: bool | None = None
        role_ids: list[int] | None = Field(default=None, max_length=100)

        @field_validator("*")
        @classmethod
        def reject_null(cls, value):
            if value is None:
                raise ValueError("字段不能为 null")
            return value

    class ResetPasswordBody(BaseModel):
        new_password: str = Field(min_length=6, max_length=128)

    class BatchActiveBody(BaseModel):
        ids: list[int] = Field(min_length=1, max_length=500)
        active: bool

    class BatchIdsBody(BaseModel):
        ids: list[int] = Field(min_length=1, max_length=500)

    def _pub(u: User) -> dict:
        return {
            "id": u.id,
            "username": u.username,
            "display_name": u.display_name or u.username,
            "email": u.email,
            "bio": u.bio,
            "avatar_hue": u.avatar_hue,
            "is_superuser": u.is_superuser,
            "is_active": u.is_active,
            "role_ids": u.role_ids,
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "last_login_at": (u.last_login_at.isoformat() if u.last_login_at else None),
        }

    @router.get("")
    async def list_users(
        keyword: str = Query(default="", max_length=128),
        page: int = Query(default=1, ge=1),
        size: int = Query(default=20, ge=1, le=100),
        active: bool | None = None,
        current=Depends(require_perm("users.read")),
        db: AsyncSession = Depends(get_db),
    ):
        stmt = select(User).order_by(User.id)
        if keyword.strip():
            keyword = keyword.strip()
            stmt = stmt.where(
                or_(
                    User.username.contains(keyword, autoescape=True),
                    User.display_name.contains(keyword, autoescape=True),
                    User.email.contains(keyword, autoescape=True),
                )
            )
        if active is not None:
            stmt = stmt.where(User.is_active == active)
        total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = (
            (await db.execute(stmt.limit(size).offset((page - 1) * size)))
            .scalars()
            .all()
        )
        return {"total": total or 0, "items": [_pub(r) for r in rows]}

    @router.post("", status_code=201)
    async def create_user(
        body: CreateBody,
        current=Depends(require_perm("users.create")),
        db: AsyncSession = Depends(get_db),
    ):
        actor, perms = current
        if body.is_superuser and not actor.is_superuser:
            raise HTTPException(403, "只有超级管理员可以创建超级管理员")
        role_ids = await validate_roles(db, body.role_ids, actor, perms)
        if await db.scalar(select(User).where(User.username == body.username)):
            raise HTTPException(400, "用户名已存在")
        u = User(
            username=body.username,
            password_hash=hash_password(body.password),
            token_version=secrets.randbelow(2**31 - 1) + 1,
            display_name=body.display_name,
            email=body.email,
            is_superuser=body.is_superuser,
            role_ids=role_ids,
        )
        db.add(u)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(409, "用户名已存在") from None
        await db.refresh(u)
        return _pub(u)

    @router.patch("/{user_id}")
    async def update_user(
        user_id: int,
        body: UpdateBody,
        current=Depends(require_perm("users.update")),
        db: AsyncSession = Depends(get_db),
    ):
        actor, perms = current
        u = await db.get(User, user_id)
        if not u:
            raise HTTPException(404, "用户不存在")
        check_target(actor, u)
        await validate_roles(db, u.role_ids or [], actor, perms)
        data = body.model_dump(exclude_unset=True)
        if "is_superuser" in data and not actor.is_superuser:
            raise HTTPException(403, "只有超级管理员可以修改超级管理员身份")
        if "role_ids" in data:
            data["role_ids"] = await validate_roles(db, data["role_ids"], actor, perms)
        if "is_active" in data and u.id == actor.id and not data["is_active"]:
            raise HTTPException(400, "不能禁用自己")
        if (
            u.is_superuser
            and u.is_active
            and (data.get("is_active") is False or data.get("is_superuser") is False)
        ):
            await retain_active_superuser(db, [u.id])
        for k, v in data.items():
            if k == "is_active" and u.is_active != v:
                u.token_version += 1
            setattr(u, k, v)
        await db.commit()
        return _pub(u)

    @router.post("/batch-active")
    async def set_users_active(
        body: BatchActiveBody,
        current=Depends(require_perm("users.update")),
        db: AsyncSession = Depends(get_db),
    ):
        actor, perms = current
        ids = set(body.ids)
        if not body.active and actor.id in ids:
            raise HTTPException(400, "不能批量禁用自己")
        rows = (await db.execute(select(User).where(User.id.in_(ids)))).scalars().all()
        for user in rows:
            check_target(actor, user)
            await validate_roles(db, user.role_ids or [], actor, perms)
        if not body.active and any(u.is_superuser and u.is_active for u in rows):
            await retain_active_superuser(db, list(ids))
        for user in rows:
            if user.is_active != body.active:
                user.token_version += 1
            user.is_active = body.active
        await db.commit()
        return {"updated": len(rows), "active": body.active}

    @router.post("/batch-delete")
    async def delete_users(
        body: BatchIdsBody,
        current=Depends(require_perm("users.delete")),
        db: AsyncSession = Depends(get_db),
    ):
        actor, perms = current
        ids = set(body.ids)
        if actor.id in ids:
            raise HTTPException(400, "不能批量删除自己")
        rows = (await db.execute(select(User).where(User.id.in_(ids)))).scalars().all()
        for user in rows:
            check_target(actor, user)
            await validate_roles(db, user.role_ids or [], actor, perms)
        if any(u.is_superuser and u.is_active for u in rows):
            await retain_active_superuser(db, list(ids))
        await delete_account_data(db, list(ids))
        for user in rows:
            await db.delete(user)
        await db.commit()
        return {"deleted": len(rows)}

    @router.delete("/{user_id}")
    async def delete_user(
        user_id: int,
        current=Depends(require_perm("users.delete")),
        db: AsyncSession = Depends(get_db),
    ):
        actor, perms = current
        if user_id == actor.id:
            raise HTTPException(400, "不能删除自己")
        u = await db.get(User, user_id)
        if not u:
            raise HTTPException(404, "用户不存在")
        check_target(actor, u)
        await validate_roles(db, u.role_ids or [], actor, perms)
        if u.is_superuser and u.is_active:
            await retain_active_superuser(db, [u.id])
        await delete_account_data(db, [u.id])
        await db.delete(u)
        await db.commit()
        return {"ok": True}

    @router.post("/{user_id}/reset-password")
    async def reset_password(
        user_id: int,
        body: ResetPasswordBody,
        current=Depends(require_perm("users.reset_password")),
        db: AsyncSession = Depends(get_db),
    ):
        u = await db.get(User, user_id)
        if not u:
            raise HTTPException(404, "用户不存在")
        actor, perms = current
        check_target(actor, u)
        await validate_roles(db, u.role_ids or [], actor, perms)
        u.password_hash = hash_password(body.new_password)
        u.token_version += 1
        await db.commit()
        return {"ok": True}

    return router
