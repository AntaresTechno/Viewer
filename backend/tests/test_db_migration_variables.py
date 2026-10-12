# -*- coding: utf-8 -*-
"""旧库升级：_migrate_sqlite 对缺少新增列的旧结构数据库做增量迁移。

覆盖 T1 引入的书籍/章节级变量列：
- shelf_items.variable_map（legado Book.variableMap）
- book_chapters.variable_map / update_time / is_pay
"""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.db import _migrate_sqlite

OLD_SHELF_SQL = """
CREATE TABLE shelf_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    source_url VARCHAR(512) NOT NULL,
    book_url VARCHAR(1024) NOT NULL,
    name VARCHAR(256) NOT NULL,
    author VARCHAR(256) NOT NULL,
    cover_url VARCHAR(1024),
    intro TEXT,
    latest_chapter VARCHAR(256),
    toc_url VARCHAR(1024),
    created_at DATETIME,
    updated_at DATETIME,
    has_update BOOLEAN
)
"""

OLD_CHAPTER_SQL = """
CREATE TABLE book_chapters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_url VARCHAR(512) NOT NULL,
    book_url VARCHAR(1024) NOT NULL,
    idx INTEGER,
    title VARCHAR(256),
    url VARCHAR(1024),
    base_url VARCHAR(1024),
    is_volume BOOLEAN,
    is_vip BOOLEAN
)
"""

# _migrate_sqlite 会逐一探测它管理的表；旧库结构里给出空壳即可。
STUB_TABLES = (
    "CREATE TABLE book_sources (id INTEGER PRIMARY KEY)",
    "CREATE TABLE book_refs (id INTEGER PRIMARY KEY)",
    "CREATE TABLE book_chapter_contents (id INTEGER PRIMARY KEY)",
    "CREATE TABLE purify_rules (id INTEGER PRIMARY KEY)",
    "CREATE TABLE webdav_configs (id INTEGER PRIMARY KEY)",
)


@pytest.mark.asyncio
async def test_migrate_sqlite_adds_variable_columns_to_legacy_db():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.execute(text(OLD_SHELF_SQL))
        await conn.execute(text(OLD_CHAPTER_SQL))
        for ddl in STUB_TABLES:
            await conn.execute(text(ddl))

        await _migrate_sqlite(conn)

        shelf_cols = {
            row[1]
            for row in (
                await conn.execute(text("PRAGMA table_info(shelf_items)"))
            ).fetchall()
        }
        chapter_cols = {
            row[1]
            for row in (
                await conn.execute(text("PRAGMA table_info(book_chapters)"))
            ).fetchall()
        }

    assert "variable_map" in shelf_cols
    assert {"variable_map", "update_time", "is_pay"} <= chapter_cols

    await engine.dispose()
