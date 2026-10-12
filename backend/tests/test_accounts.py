"""Account APIs use real authentication against an isolated database."""

import asyncio

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.db import _migrate_sqlite, get_db
from app.core.security import hash_password
from app.models import Base, ReadProgress, Role, ShelfItem, User
from app.plugins.auth.plugin import create_router as auth_router
from app.plugins.dashboard.plugin import create_router as dashboard_router
from app.plugins.registry import PluginContext
from app.plugins.roles.plugin import create_router as roles_router
from app.plugins.users.plugin import create_router as users_router


@pytest_asyncio.fixture
async def accounts(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'accounts.db'}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as db:
        db.add_all(
            [
                Role(id=1, name="admin", permissions=["*"], is_system=True),
                Role(
                    id=2,
                    name="user",
                    permissions=["auth.basic", "books.search"],
                    is_system=True,
                ),
                Role(
                    id=3,
                    name="operator",
                    permissions=[
                        "users.read",
                        "users.create",
                        "users.update",
                        "users.delete",
                        "users.reset_password",
                        "roles.read",
                        "roles.manage",
                        "roles.catalog",
                        "auth.basic",
                        "books.search",
                    ],
                ),
            ]
        )
        password = hash_password("test123456")
        db.add_all(
            [
                User(
                    id=1,
                    username="root",
                    password_hash=password,
                    is_superuser=True,
                    role_ids=[1],
                ),
                User(
                    id=2,
                    username="second",
                    password_hash=password,
                    is_superuser=True,
                    role_ids=[1],
                ),
                User(id=3, username="operator", password_hash=password, role_ids=[3]),
                User(
                    id=4,
                    username="reader",
                    display_name="Reader",
                    email="reader@example.test",
                    password_hash=password,
                    role_ids=[2],
                ),
            ]
        )
        await db.commit()

    async def isolated_db():
        async with factory() as db:
            yield db

    app = FastAPI()
    app.dependency_overrides[get_db] = isolated_db
    ctx = PluginContext(settings=None)
    for mount, router in [
        ("auth", auth_router),
        ("users", users_router),
        ("roles", roles_router),
        ("dashboard", dashboard_router),
    ]:
        app.include_router(router(ctx), prefix=f"/api/{mount}")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        yield client, factory
    await engine.dispose()


async def login(client, username):
    result = await client.post(
        "/api/auth/login", json={"username": username, "password": "test123456"}
    )
    assert result.status_code == 200, result.text
    return {"Authorization": f"Bearer {result.json()['token']}"}


@pytest.mark.asyncio
async def test_registration_and_profile_preserve_real_permissions(accounts):
    client, _ = accounts
    for username, password in [
        ("x", "test123456"),
        ("has space", "test123456"),
        ("newreader", "123"),
    ]:
        result = await client.post(
            "/api/auth/register", json={"username": username, "password": password}
        )
        assert result.status_code == 422
    result = await client.post(
        "/api/auth/register", json={"username": " newreader ", "password": "test123456"}
    )
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["user"]["username"] == "newreader"
    assert data["user"]["permissions"] == ["auth.basic", "books.search"]
    headers = {"Authorization": f"Bearer {data['token']}"}
    profile = await client.patch(
        "/api/auth/me/profile",
        headers=headers,
        json={"display_name": "New Reader", "avatar_hue": 42},
    )
    assert profile.status_code == 200
    assert profile.json()["permissions"] == data["user"]["permissions"]
    assert (await client.get("/api/auth/me", headers=headers)).json()[
        "display_name"
    ] == "New Reader"
    assert (
        await client.patch(
            "/api/auth/me/profile", headers=headers, json={"avatar_hue": 361}
        )
    ).status_code == 422
    assert (
        await client.patch(
            "/api/auth/me/profile", headers=headers, json={"bio": "x" * 2001}
        )
    ).status_code == 422
    assert (
        await client.post(
            "/api/auth/register",
            json={"username": "newreader", "password": "test123456"},
        )
    ).status_code == 400


@pytest.mark.asyncio
async def test_password_rotation_invalidates_previous_sessions(accounts):
    client, _ = accounts
    original = await login(client, "reader")
    failure = await client.post(
        "/api/auth/me/password",
        headers=original,
        json={"old_password": "wrong", "new_password": "new123456"},
    )
    assert failure.status_code == 400
    assert (await client.get("/api/auth/me", headers=original)).status_code == 200
    changed = await client.post(
        "/api/auth/me/password",
        headers=original,
        json={"old_password": "test123456", "new_password": "new123456"},
    )
    assert changed.status_code == 200
    assert (await client.get("/api/auth/me", headers=original)).status_code == 401
    current = {"Authorization": f"Bearer {changed.json()['token']}"}
    assert (await client.get("/api/auth/me", headers=current)).status_code == 200
    assert (
        await client.post(
            "/api/auth/login", json={"username": "reader", "password": "test123456"}
        )
    ).status_code == 401
    root = await login(client, "root")
    assert (
        await client.post(
            "/api/users/4/reset-password",
            headers=root,
            json={"new_password": "reset123456"},
        )
    ).status_code == 200
    assert (await client.get("/api/auth/me", headers=current)).status_code == 401


@pytest.mark.asyncio
async def test_disabled_sessions_do_not_revive_on_reactivation(accounts):
    client, _ = accounts
    reader = await login(client, "reader")
    root = await login(client, "root")
    for active in [False, True]:
        assert (
            await client.patch("/api/users/4", headers=root, json={"is_active": active})
        ).status_code == 200
        assert (await client.get("/api/auth/me", headers=reader)).status_code == 401
    new_session = await login(client, "reader")
    assert (await client.get("/api/auth/me", headers=new_session)).status_code == 200


@pytest.mark.asyncio
async def test_admin_delegation_cannot_escalate_or_modify_superusers(accounts):
    client, factory = accounts
    operator = await login(client, "operator")
    for body in [{"is_superuser": True}, {"role_ids": [1]}, {"is_active": False}]:
        assert (
            await client.patch("/api/users/1", headers=operator, json=body)
        ).status_code == 403
    assert (
        await client.patch(
            "/api/users/4", headers=operator, json={"is_superuser": True}
        )
    ).status_code == 403
    assert (
        await client.patch("/api/users/4", headers=operator, json={"role_ids": [1]})
    ).status_code == 403
    assert (
        await client.post(
            "/api/users",
            headers=operator,
            json={
                "username": "badroot",
                "password": "test123456",
                "is_superuser": True,
            },
        )
    ).status_code == 403
    assert (
        await client.post(
            "/api/users/1/reset-password",
            headers=operator,
            json={"new_password": "test123456"},
        )
    ).status_code == 403
    for endpoint, body in [
        ("batch-active", {"ids": [4, 2], "active": False}),
        ("batch-delete", {"ids": [4, 2]}),
    ]:
        assert (
            await client.post(f"/api/users/{endpoint}", headers=operator, json=body)
        ).status_code == 403
    async with factory() as db:
        assert (await db.get(User, 4)).is_active
    created = await client.post(
        "/api/users",
        headers=operator,
        json={"username": "managed", "password": "test123456", "role_ids": [2, 2]},
    )
    assert created.status_code == 201, created.text
    assert created.json()["role_ids"] == [2]


@pytest.mark.asyncio
async def test_last_active_superuser_and_self_are_protected(accounts):
    client, _ = accounts
    root = await login(client, "root")
    assert (
        await client.patch("/api/users/2", headers=root, json={"is_active": False})
    ).status_code == 200
    assert (
        await client.patch("/api/users/1", headers=root, json={"is_superuser": False})
    ).status_code == 400
    assert (
        await client.patch("/api/users/1", headers=root, json={"is_active": False})
    ).status_code == 400
    assert (await client.delete("/api/users/1", headers=root)).status_code == 400
    assert (
        await client.post(
            "/api/users/batch-active",
            headers=root,
            json={"ids": [1, 4], "active": False},
        )
    ).status_code == 400
    assert (
        await client.post("/api/users/batch-delete", headers=root, json={"ids": [1, 4]})
    ).status_code == 400


@pytest.mark.asyncio
async def test_concurrent_demotion_retains_one_active_superuser(accounts):
    client, factory = accounts
    root, second = await login(client, "root"), await login(client, "second")
    responses = await asyncio.gather(
        client.patch("/api/users/2", headers=root, json={"is_superuser": False}),
        client.patch("/api/users/1", headers=second, json={"is_superuser": False}),
    )
    assert sum(response.status_code == 200 for response in responses) == 1
    async with factory() as db:
        supers = (
            (await db.execute(select(User).where(User.is_superuser, User.is_active)))
            .scalars()
            .all()
        )
        assert len(supers) == 1


@pytest.mark.asyncio
async def test_delete_cleans_owned_data_and_old_token_cannot_access_reused_id(accounts):
    client, factory = accounts
    old = await login(client, "reader")
    async with factory() as db:
        db.add(
            ShelfItem(user_id=4, source_url="fixture", book_url="book", name="private")
        )
        db.add(ReadProgress(user_id=4, book_url="book", chapter_index=1))
        await db.commit()
    root = await login(client, "root")
    assert (await client.delete("/api/users/4", headers=root)).status_code == 200
    async with factory() as db:
        assert await db.scalar(select(ShelfItem).where(ShelfItem.user_id == 4)) is None
        assert (
            await db.scalar(select(ReadProgress).where(ReadProgress.user_id == 4))
            is None
        )
    replacement = await client.post(
        "/api/auth/register", json={"username": "reader", "password": "test123456"}
    )
    assert replacement.status_code == 200
    assert replacement.json()["user"]["id"] == 4  # Legacy SQLite can recycle IDs.
    assert (await client.get("/api/auth/me", headers=old)).status_code == 401


@pytest.mark.asyncio
async def test_search_pagination_and_schema_validation(accounts):
    client, _ = accounts
    root = await login(client, "root")
    page = await client.get("/api/users", headers=root, params={"page": 2, "size": 2})
    assert page.json()["total"] == 4
    assert [u["id"] for u in page.json()["items"]] == [3, 4]
    assert (
        await client.get(
            "/api/users", headers=root, params={"keyword": "@example.test"}
        )
    ).json()["items"][0]["id"] == 4
    assert (
        await client.get("/api/users", headers=root, params={"keyword": "%"})
    ).json()["total"] == 0
    for params in [{"page": 0}, {"size": 0}, {"size": 101}]:
        assert (
            await client.get("/api/users", headers=root, params=params)
        ).status_code == 422
    assert (
        await client.patch("/api/users/4", headers=root, json={"is_active": None})
    ).status_code == 422
    assert (
        await client.patch("/api/users/4", headers=root, json={"role_ids": [999]})
    ).status_code == 400
    await client.patch("/api/users/4", headers=root, json={"is_active": False})
    assert (
        await client.get("/api/users", headers=root, params={"active": False})
    ).json()["total"] == 1


@pytest.mark.asyncio
async def test_role_changes_validate_permissions_and_remove_assignments(accounts):
    client, factory = accounts
    operator = await login(client, "operator")
    for permissions, status in [
        (["*"], 403),
        (["books.*"], 403),
        (["dashboard.read"], 403),
        (["missing.unknown"], 400),
    ]:
        assert (
            await client.post(
                "/api/roles",
                headers=operator,
                json={"name": "denied", "permissions": permissions},
            )
        ).status_code == status
    created = await client.post(
        "/api/roles",
        headers=operator,
        json={"name": " searcher ", "permissions": ["books.search", "books.search"]},
    )
    assert created.status_code == 201, created.text
    role = created.json()
    assert role["name"] == "searcher" and role["permissions"] == ["books.search"]
    assert (
        await client.patch(
            "/api/users/4", headers=operator, json={"role_ids": [2, role["id"]]}
        )
    ).status_code == 200
    assert (
        await client.delete(f"/api/roles/{role['id']}", headers=operator)
    ).status_code == 200
    async with factory() as db:
        assert (await db.get(User, 4)).role_ids == [2]
    root = await login(client, "root")
    assert (
        await client.patch(
            "/api/roles/2", headers=root, json={"name": "user", "permissions": []}
        )
    ).status_code == 400
    assert (
        await client.post("/api/roles/batch-delete", headers=root, json={"ids": [2, 3]})
    ).status_code == 400
    async with factory() as db:
        assert await db.scalar(select(Role).where(Role.id == 3)) is not None


@pytest.mark.asyncio
async def test_token_version_migration_preserves_legacy_users():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("ALTER TABLE users DROP COLUMN token_version"))
        await conn.execute(
            text(
                "INSERT INTO users (id, username, password_hash, display_name, email, bio, avatar_hue, is_superuser, is_active, role_ids, created_at) VALUES (1, 'legacy', 'hash', '', '', '', 217, 1, 1, '[]', '2026-01-01')"
            )
        )
        await _migrate_sqlite(conn)
        await _migrate_sqlite(conn)
        row = (
            await conn.execute(text("SELECT username, token_version FROM users"))
        ).one()
        assert row == ("legacy", 0)
    await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_user_details_require_user_read_permission(accounts):
    client, factory = accounts
    async with factory() as db:
        role = Role(name="reporter", permissions=["dashboard.read"])
        db.add(role)
        await db.flush()
        reader = await db.get(User, 4)
        reader.role_ids = [role.id]
        await db.commit()
    reader = await login(client, "reader")
    summary = await client.get("/api/dashboard", headers=reader)
    assert summary.status_code == 200, summary.text
    assert summary.json()["users_active"] == 4
    assert summary.json()["superusers_active"] == 2
    assert summary.json()["recent_users"] == []
    root = await login(client, "root")
    assert (
        len((await client.get("/api/dashboard", headers=root)).json()["recent_users"])
        == 4
    )
