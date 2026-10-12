"""Async SQLAlchemy engine/session + startup seeding."""

from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from ..models import Base  # noqa: F401  (ensures tables registered)
from .config import settings


class _Db:
    engine: AsyncEngine | None = None
    session_factory: async_sessionmaker[AsyncSession] | None = None


db = _Db()


def get_engine() -> AsyncEngine:
    if db.engine is None:
        db.engine = create_async_engine(settings.database_url, echo=False)
        db.session_factory = async_sessionmaker(db.engine, expire_on_commit=False)
    return db.engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert db.session_factory is not None
    return db.session_factory


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def _migrate_sqlite(conn) -> None:
    """Tiny additive-column migrations for pre-existing dev databases."""
    from sqlalchemy import text

    res = await conn.execute(text("PRAGMA table_info(users)"))
    user_cols = {row[1] for row in res.fetchall()}
    if user_cols and "token_version" not in user_cols:
        await conn.execute(
            text(
                "ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0"
            )
        )

    # Media BookSources also carry book/chapter variables and separate toc URLs.
    for table in ("media_library_items", "media_units"):
        res = await conn.execute(text(f"PRAGMA table_info({table})"))
        media_cols = {row[1] for row in res.fetchall()}
        if media_cols and "rule_data_json" not in media_cols:
            await conn.execute(
                text(
                    f"ALTER TABLE {table} ADD COLUMN rule_data_json JSON NOT NULL DEFAULT '{{}}'"
                )
            )

    # Preserve the chapter location across scroll/paged layouts and devices.
    res = await conn.execute(text("PRAGMA table_info(read_progress)"))
    progress_cols = {row[1] for row in res.fetchall()}
    if progress_cols:
        if "read_mode" not in progress_cols:
            await conn.execute(
                text(
                    "ALTER TABLE read_progress ADD COLUMN read_mode VARCHAR(16) NOT NULL DEFAULT ''"
                )
            )
        if "read_ratio" not in progress_cols:
            await conn.execute(
                text("ALTER TABLE read_progress ADD COLUMN read_ratio FLOAT")
            )

    res = await conn.execute(text("PRAGMA table_info(book_sources)"))
    cols = {row[1] for row in res.fetchall()}
    if "engine" not in cols:
        await conn.execute(
            text(
                "ALTER TABLE book_sources ADD COLUMN engine VARCHAR(32) "
                "NOT NULL DEFAULT 'legado'"
            )
        )

    # book_refs：阅读器短链缓存的最基本信息（简介/分类/最新章节/目录页）
    res = await conn.execute(text("PRAGMA table_info(book_refs)"))
    cols = {row[1] for row in res.fetchall()}
    additive = {
        "intro": "TEXT NOT NULL DEFAULT ''",
        "kind": "VARCHAR(256) NOT NULL DEFAULT ''",
        "last_chapter": "VARCHAR(256) NOT NULL DEFAULT ''",
        "toc_url": "VARCHAR(1024) NOT NULL DEFAULT ''",
    }
    for col, ddl in additive.items():
        if col not in cols:
            await conn.execute(text(f"ALTER TABLE book_refs ADD COLUMN {col} {ddl}"))

    # book_chapter_contents：本地书库按“书”分组的书 URL 列（预下载/本地库统计用）
    res = await conn.execute(text("PRAGMA table_info(book_chapter_contents)"))
    cols = {row[1] for row in res.fetchall()}
    if "book_url" not in cols:
        await conn.execute(
            text(
                "ALTER TABLE book_chapter_contents ADD COLUMN "
                "book_url VARCHAR(1024) NOT NULL DEFAULT ''"
            )
        )

    # purify_rules：legado 新版导出格式的作用域字段（正文净化插件）
    res = await conn.execute(text("PRAGMA table_info(purify_rules)"))
    cols = {row[1] for row in res.fetchall()}
    for col in ("scope_content", "scope_title"):
        if col not in cols:
            await conn.execute(
                text(
                    f"ALTER TABLE purify_rules ADD COLUMN {col} "
                    "BOOLEAN NOT NULL DEFAULT "
                    f"{'1' if col == 'scope_content' else '0'}"
                )
            )

    # shelf_items：书源侧更新时间与「有更新」徽标（首页/书架排序）
    res = await conn.execute(text("PRAGMA table_info(shelf_items)"))
    cols = {row[1] for row in res.fetchall()}
    if "updated_at" not in cols:
        await conn.execute(
            text("ALTER TABLE shelf_items ADD COLUMN updated_at DATETIME")
        )
        # 老数据以加入书架的时间作为初始更新时间
        await conn.execute(
            text(
                "UPDATE shelf_items SET updated_at = created_at "
                "WHERE updated_at IS NULL"
            )
        )
    if "has_update" not in cols:
        await conn.execute(
            text(
                "ALTER TABLE shelf_items ADD COLUMN has_update "
                "BOOLEAN NOT NULL DEFAULT 0"
            )
        )
    # shelf_items：书籍级书源变量（legado Book.variableMap，JSON 字符串）
    if "variable_map" not in cols:
        await conn.execute(
            text(
                "ALTER TABLE shelf_items ADD COLUMN variable_map "
                "TEXT NOT NULL DEFAULT ''"
            )
        )

    # book_chapters：章节级书源变量 + updateTime/isPay（目录规则可选输出）
    res = await conn.execute(text("PRAGMA table_info(book_chapters)"))
    cols = {row[1] for row in res.fetchall()}
    for col, ddl in (
        ("variable_map", "TEXT NOT NULL DEFAULT ''"),
        ("update_time", "VARCHAR(256) NOT NULL DEFAULT ''"),
        ("is_pay", "BOOLEAN NOT NULL DEFAULT 0"),
    ):
        if col not in cols:
            await conn.execute(
                text(f"ALTER TABLE book_chapters ADD COLUMN {col} {ddl}")
            )

    # webdav_configs：WebDAV 服务端（legado 进度同步专用路径）字段
    res = await conn.execute(text("PRAGMA table_info(webdav_configs)"))
    cols = {row[1] for row in res.fetchall()}
    additive = {
        "dav_enabled": "BOOLEAN NOT NULL DEFAULT 0",
        "dav_secret_hash": "TEXT NOT NULL DEFAULT ''",
        "last_sync_at": "DATETIME",
        # 客户端「启用网盘连接」总开关（旧库默认启用）
        "enabled": "BOOLEAN NOT NULL DEFAULT 1",
        # legado 备份同步（复用同一远端服务器、legado 目录）
        "legado_enabled": "BOOLEAN NOT NULL DEFAULT 0",
        "legado_directory": "VARCHAR(256) NOT NULL DEFAULT 'legado'",
        "legado_last_sync_at": "DATETIME",
    }
    for col, ddl in additive.items():
        if col not in cols:
            await conn.execute(
                text(f"ALTER TABLE webdav_configs ADD COLUMN {col} {ddl}")
            )


async def init_db() -> None:
    """Create tables and seed defaults (roles, admin user)."""
    from sqlalchemy import select

    from ..models import AppKV, Role, User
    from .security import hash_password

    factory = get_session_factory()
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _migrate_sqlite(conn)

    async with factory() as session:
        # default roles
        roles = {
            "admin": ("管理员", ["*"]),
            "user": (
                "普通用户",
                [
                    "auth.basic",
                    "books.shelf.read",
                    "books.shelf.write",
                    "books.sources.read",
                    "books.search",
                    "books.explore",
                    "books.toc",
                    "books.content",
                    "books.progress.write",
                    # 首页插件（最近阅读 / 阅读统计）
                    "home.read",
                    "home.stats.write",
                    # 订阅插件（管理源仍只授予管理员）
                    "rss.read",
                    "rss.favorite",
                    # 媒体库插件（源管理仍只授予管理员）
                    "media.read",
                    "media.library.write",
                    "media.sources.read",
                ],
            ),
            "guest": ("访客", ["auth.basic"]),
        }
        existing = (await session.execute(select(Role))).scalars().all()
        by_name = {r.name: r for r in existing}
        for name, (desc, perms) in roles.items():
            if name not in by_name:
                session.add(
                    Role(name=name, description=desc, permissions=perms, is_system=True)
                )
            else:
                by_name[name].is_system = True

        # 一次性为旧库补种后加的默认权限（只跑一次，之后以界面编辑为准）
        seeded = await session.get(AppKV, "seeded_default_perms")
        seed_version = seeded.value if seeded is not None else ""
        if seed_version != "v4":
            if seeded is None:
                seeded = AppKV(key="seeded_default_perms", value="v4")
                session.add(seeded)
            else:
                seeded.value = "v4"
            user_role = by_name.get("user")
            if user_role is not None:
                have = set(user_role.permissions or [])
                user_role.permissions = sorted(
                    have
                    | {
                        "home.read",
                        "home.stats.write",
                        "rss.read",
                        "rss.favorite",
                        "media.read",
                        "media.library.write",
                        "media.sources.read",
                    }
                )

        # default admin account
        has_user = (await session.execute(select(User).limit(1))).scalars().first()
        if has_user is None:
            admin_role = await session.scalar(select(Role).where(Role.name == "admin"))
            session.add(
                User(
                    username=settings.first_admin_username,
                    password_hash=hash_password(settings.first_admin_password),
                    display_name="Administrator",
                    email="",
                    is_superuser=True,
                    role_ids=[admin_role.id] if admin_role else [],
                )
            )
        await session.commit()


async def permission_catalog() -> list[dict]:
    """Aggregate permission declarations from all plugins."""
    from ..plugins.registry import all_permission_keys

    return [{"key": k, "title": t} for k, t in all_permission_keys()]
