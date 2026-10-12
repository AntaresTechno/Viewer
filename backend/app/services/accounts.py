"""Shared account validation and delegation boundaries."""

from typing import Annotated

from fastapi import HTTPException
from pydantic import StringConstraints
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    DavResource,
    MediaLibraryItem,
    MediaProgress,
    ReadingStat,
    ReadProgress,
    Role,
    RssFavorite,
    RssReadState,
    ShelfItem,
    User,
    WebDavConfig,
)

Username = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=2,
        max_length=64,
        pattern=r"^\S+$",
    ),
]


def grants(perms: list[str], key: str) -> bool:
    return "*" in perms or key in perms or f"{key.split('.')[0]}.*" in perms


def check_delegation(actor: User, perms: list[str], requested: list[str]) -> None:
    if not actor.is_superuser and any(not grants(perms, key) for key in requested):
        raise HTTPException(403, "不能授予或管理超出自身范围的权限")


def check_target(actor: User, target: User) -> None:
    if target.is_superuser and not actor.is_superuser:
        raise HTTPException(403, "只有超级管理员可以管理超级管理员账号")


async def validate_roles(
    db: AsyncSession,
    ids: list[int],
    actor: User,
    perms: list[str],
) -> list[int]:
    unique = list(dict.fromkeys(ids))
    roles = (await db.execute(select(Role).where(Role.id.in_(unique)))).scalars().all()
    if len(roles) != len(unique):
        raise HTTPException(400, "权限组不存在")
    for role in roles:
        check_delegation(actor, perms, role.permissions or [])
    return unique


async def retain_active_superuser(db: AsyncSession, removed: list[int]) -> None:
    # Acquire the write lock before checking the invariant, so concurrent
    # removals cannot both observe the other administrator as still active.
    await db.execute(
        update(User)
        .where(User.id.in_(removed))
        .values(
            token_version=User.token_version,
        )
        .execution_options(synchronize_session=False)
    )
    remaining = await db.scalar(
        select(func.count())
        .select_from(User)
        .where(
            User.is_superuser.is_(True),
            User.is_active.is_(True),
            User.id.not_in(removed),
        )
    )
    if not remaining:
        raise HTTPException(400, "至少保留一个启用的超级管理员")


async def delete_account_data(db: AsyncSession, ids: list[int]) -> None:
    # Media units and source/content caches are shared; only ownership rows
    # and personal progress are deleted, with children before library items.
    for model in (
        MediaProgress,
        MediaLibraryItem,
        RssFavorite,
        RssReadState,
        ShelfItem,
        ReadProgress,
        ReadingStat,
        DavResource,
        WebDavConfig,
    ):
        await db.execute(delete(model).where(model.user_id.in_(ids)))


async def permissions_for(db: AsyncSession, user: User) -> list[str]:
    roles = (
        (
            await db.execute(
                select(Role).where(
                    Role.id.in_(user.role_ids or []),
                )
            )
        )
        .scalars()
        .all()
    )
    return sorted({key for role in roles for key in (role.permissions or [])})
