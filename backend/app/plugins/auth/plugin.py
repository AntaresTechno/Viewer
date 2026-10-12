"""auth 插件 — 登录 / 注册 / 个人资料。"""

import secrets
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...services.accounts import Username, permissions_for

if TYPE_CHECKING:
    from ...plugins.registry import PluginContext

PLUGIN = {
    "kind": "core",
    "name": "auth",
    "mount": "auth",
    "title": "认证",
    "version": "1.0.0",
    "description": "登录、注册、个人资料与密码管理",
    "order": 10,
    "permissions": [
        ("auth.basic", "基础登录权限"),
        ("auth.register", "允许注册新账号"),
        ("auth.admin.view", "查看他人资料（管理）"),
    ],
}


def create_router(ctx: "PluginContext") -> APIRouter:
    from ...core.db import get_db
    from ...core.deps import get_current_user
    from ...core.security import create_access_token, hash_password, verify_password
    from ...models import Role, ShelfItem, User

    router = APIRouter(tags=["auth"])

    class LoginBody(BaseModel):
        username: str = Field(min_length=1, max_length=64)
        password: str = Field(min_length=1, max_length=128)

    class RegisterBody(LoginBody):
        username: Username
        password: str = Field(min_length=6, max_length=128)
        display_name: str = Field(default="", max_length=64)

    class PasswordBody(BaseModel):
        old_password: str = Field(min_length=1, max_length=128)
        new_password: str = Field(min_length=6, max_length=128)

    class ProfileBody(BaseModel):
        display_name: str | None = Field(default=None, max_length=64)
        email: str | None = Field(default=None, max_length=128)
        bio: str | None = Field(default=None, max_length=2000)
        avatar_hue: int | None = Field(default=None, ge=0, le=360)

    def user_public(user: User, perms: list[str]) -> dict:
        return {
            "id": user.id,
            "username": user.username,
            "display_name": user.display_name or user.username,
            "email": user.email,
            "bio": user.bio,
            "avatar_hue": user.avatar_hue,
            "is_superuser": user.is_superuser,
            "is_active": user.is_active,
            "role_ids": user.role_ids,
            "permissions": perms,
            "created_at": user.created_at.isoformat() if user.created_at else None,
            "last_login_at": (
                user.last_login_at.isoformat() if user.last_login_at else None
            ),
        }

    @router.post("/register")
    async def register(body: RegisterBody, db: AsyncSession = Depends(get_db)):
        exists = await db.scalar(select(User).where(User.username == body.username))
        if exists:
            raise HTTPException(400, "用户名已存在")
        default_role = await db.scalar(select(Role).where(Role.name == "user"))
        user = User(
            username=body.username,
            password_hash=hash_password(body.password),
            token_version=secrets.randbelow(2**31 - 1) + 1,
            display_name=body.display_name or body.username,
            role_ids=[default_role.id] if default_role else [],
        )
        db.add(user)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(409, "用户名已存在") from None
        await db.refresh(user)
        token = create_access_token(
            user.id, user.username, user.is_superuser, user.token_version
        )
        return {
            "token": token,
            "user": user_public(user, await permissions_for(db, user)),
        }

    @router.post("/login")
    async def login(body: LoginBody, db: AsyncSession = Depends(get_db)):
        user = await db.scalar(
            select(User).where(User.username == body.username.strip())
        )
        if not user or not verify_password(body.password, user.password_hash):
            raise HTTPException(401, "用户名或密码错误")
        if not user.is_active:
            raise HTTPException(403, "账号已被禁用")
        user.last_login_at = datetime.now(timezone.utc)
        await db.commit()
        perms = await permissions_for(db, user)
        token = create_access_token(
            user.id, user.username, user.is_superuser, user.token_version
        )
        return {"token": token, "user": user_public(user, perms)}

    @router.get("/me")
    async def me(current=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
        from sqlalchemy import func

        user, perms = current
        shelf_count = await db.scalar(
            select(func.count())
            .select_from(ShelfItem)
            .where(ShelfItem.user_id == user.id)
        )
        data = user_public(user, perms)
        data["shelf_count"] = shelf_count or 0
        return data

    @router.patch("/me/profile")
    async def update_profile(
        body: ProfileBody,
        current=Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ):
        user, perms = current
        if body.display_name is not None:
            user.display_name = body.display_name[:64]
        if body.email is not None:
            user.email = body.email[:128]
        if body.bio is not None:
            user.bio = body.bio[:2000]
        if body.avatar_hue is not None:
            user.avatar_hue = max(0, min(360, int(body.avatar_hue)))
        await db.commit()
        return user_public(user, perms)

    @router.post("/me/password")
    async def change_password(
        body: PasswordBody,
        current=Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ):
        user, _ = current
        if not verify_password(body.old_password, user.password_hash):
            raise HTTPException(400, "原密码不正确")
        user.password_hash = hash_password(body.new_password)
        user.token_version += 1
        await db.commit()
        return {
            "ok": True,
            "token": create_access_token(
                user.id,
                user.username,
                user.is_superuser,
                user.token_version,
            ),
        }

    return router
