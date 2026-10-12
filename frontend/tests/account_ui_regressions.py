"""Account and admin browser regression with isolated API fixtures.

Run with Vite listening on 127.0.0.1:5173. No production account is modified.
"""

import asyncio
import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "frontend/.tmp-account-ui"
USER = {
    "id": 1,
    "username": "root",
    "display_name": "管理员",
    "email": "root@example.test",
    "bio": "阅读与内容管理",
    "avatar_hue": 217,
    "is_superuser": True,
    "is_active": True,
    "permissions": ["*"],
    "role_ids": [1],
    "shelf_count": 12,
    "created_at": "2026-10-01T00:00:00",
    "last_login_at": "2026-10-11T03:00:00Z",
}
CATALOG = [
    {"key": "books.search", "title": "搜索书籍"},
    {"key": "books.explore", "title": "发现书籍"},
    {"key": "users.read", "title": "查看用户列表"},
    {"key": "users.update", "title": "修改用户"},
]


async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        candidates = sorted(
            (ROOT / "backend/data/chromium/Win_x64").glob("*/chrome-win/chrome.exe"),
            key=lambda path: int(path.parents[1].name),
        )
        chrome = os.environ.get("UI_CHROMIUM_EXECUTABLE") or (
            str(candidates[-1]) if candidates else None
        )
        browser = await pw.chromium.launch(executable_path=chrome, headless=True)
        errors = []
        diagnostics = []
        state = {
            "user": dict(USER),
            "users_failure": False,
            "roles_failure": False,
            "requests": [],
        }
        users = [dict(USER)] + [
            {
                **USER,
                "id": i,
                "username": f"reader{i}",
                "display_name": f"读者 {i}",
                "is_superuser": False,
                "role_ids": [2],
                "last_login_at": None,
                "email": f"reader{i}@example.test",
            }
            for i in range(2, 26)
        ]
        roles = [
            {
                "id": 1,
                "name": "admin",
                "description": "系统管理员",
                "permissions": ["*"],
                "is_system": True,
                "users_count": 1,
            },
            {
                "id": 2,
                "name": "user",
                "description": "普通读者",
                "permissions": ["books.search"],
                "is_system": True,
                "users_count": 24,
            },
            {
                "id": 3,
                "name": "编辑",
                "description": "负责阅读内容",
                "permissions": ["books.*"],
                "is_system": False,
                "users_count": 0,
            },
        ]

        async def fixture(route):
            req = route.request
            url = urlparse(req.url)
            if not url.path.startswith("/api/"):
                await route.continue_()
                return
            path, query = url.path.removeprefix("/api"), parse_qs(url.query)
            body = req.post_data_json if req.post_data else {}
            state["requests"].append((path, req.method, body, query))
            status, data = 200, {}
            if path == "/health":
                data = {"status": "ok"}
            elif path == "/auth/me":
                data = state["user"]
            elif path == "/auth/me/profile":
                await asyncio.sleep(0.2)
                state["user"].update(body)
                data = {k: v for k, v in state["user"].items() if k != "shelf_count"}
            elif path == "/auth/me/password":
                await asyncio.sleep(0.2)
                data = {"ok": True, "token": "rotated-token"}
            elif path == "/users":
                if req.method == "POST":
                    data = {**USER, **body, "id": 26, "is_superuser": False}
                    users.append(data)
                    status = 201
                elif state["users_failure"]:
                    status, data = 503, {"detail": "暂时无法获取用户"}
                else:
                    key = query.get("keyword", [""])[0]
                    selected = [
                        user
                        for user in users
                        if key
                        in f"{user['username']} {user['email']} {user['display_name']}"
                    ]
                    start = (int(query.get("page", [1])[0]) - 1) * int(
                        query.get("size", [20])[0]
                    )
                    data = {
                        "total": len(selected),
                        "items": selected[start : start + 20],
                    }
            elif re.fullmatch(r"/users/\d+", path):
                user = next(u for u in users if u["id"] == int(path.rsplit("/", 1)[1]))
                user.update(body)
                data = user
            elif path == "/roles":
                if state["roles_failure"]:
                    status, data = 503, {"detail": "暂时无法获取权限组"}
                else:
                    data = {"items": roles}
            elif path == "/roles/permissions/catalog":
                data = {
                    "items": CATALOG,
                    "grouped": {"books": CATALOG[:2], "users": CATALOG[2:]},
                }
            elif re.fullmatch(r"/roles/\d+", path):
                role = next(r for r in roles if r["id"] == int(path.rsplit("/", 1)[1]))
                role.update(body)
                data = role
            elif path == "/dashboard":
                data = {
                    "users_total": 25,
                    "users_active": 24,
                    "superusers_active": 1,
                    "sources_total": 800,
                    "rss_sources_total": 12,
                    "media_sources_total": 98,
                    "shelf_total": 120,
                    "roles_total": 3,
                    "plugins_total": 6,
                    "plugins_enabled": 5,
                    "rule_engines_total": 1,
                    "rule_engines_enabled": 1,
                    "core_modules_total": 7,
                    "recent_users": users[:5],
                    "server_time": "2026-10-11T03:00:00Z",
                }
            elif path == "/js/engines":
                data = {"current": "quickjs", "items": []}
            elif path in ["/books/sources", "/books/shelf"]:
                data = {"items": []}
            elif path == "/webview/verifications":
                data = {"items": []}
            await route.fulfill(status=status, json=data)

        async def context_for(user, design="miuix", mode="light", width=1280):
            context = await browser.new_context(
                viewport={"width": width, "height": 900}, reduced_motion="reduce"
            )
            await context.add_init_script(
                f"localStorage.setItem('viewer_token','fixture'); localStorage.setItem('viewer_user',{json.dumps(json.dumps(user))}); localStorage.setItem('viewer_design',{json.dumps(design)}); localStorage.setItem('viewer_theme_mode',{json.dumps(mode)});"
            )
            await context.route("**/api/**", fixture)
            page = await context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on(
                "console",
                lambda message: (
                    diagnostics.append(message.text)
                    if message.type == "error"
                    else None
                ),
            )
            page.on(
                "requestfailed",
                lambda request: diagnostics.append(f"{request.url}: {request.failure}"),
            )
            return context, page

        base = os.environ.get("UI_BASE_URL", "http://127.0.0.1:5173")
        context, page = await context_for(USER)
        await page.goto(base + "/admin/users")
        try:
            await expect(
                page.get_by_role("heading", name="用户管理", exact=True)
            ).to_be_visible()
        except AssertionError:
            print("Browser errors:", errors, diagnostics)
            print("Page body:", await page.locator("body").inner_text())
            await page.screenshot(path=str(OUT / "failure.png"), full_page=True)
            raise
        await expect(page.locator("tbody tr")).to_have_count(20)
        await page.get_by_role("button", name="下一页", exact=True).click()
        await expect(page.locator("tbody tr")).to_have_count(5)
        await page.get_by_label("搜索用户", exact=True).fill("reader25")
        await page.get_by_label("搜索用户", exact=True).press("Enter")
        await expect(page.locator("tbody tr")).to_have_count(1)
        await page.get_by_role("button", name="编辑", exact=True).click()
        dialog = page.get_by_role("dialog")
        await expect(dialog).to_be_visible()
        await dialog.get_by_label("昵称", exact=True).fill("新的昵称")
        await dialog.get_by_role("button", name="保存", exact=True).click()
        await expect(page.get_by_text("用户资料已更新", exact=True)).to_be_visible()
        await expect(page.get_by_text("新的昵称", exact=True)).to_be_visible()
        state["users_failure"] = True
        await (
            page.get_by_role("main")
            .get_by_role("button", name="搜索", exact=True)
            .click()
        )
        await expect(page.get_by_role("alert")).to_contain_text("暂时无法获取用户")
        state["users_failure"] = False
        await page.get_by_role("button", name="重试", exact=True).click()
        await expect(page.get_by_role("alert")).to_have_count(0)
        print("PASS user pagination, search, edit and failure recovery")

        await page.goto(base + "/admin/roles")
        editor = (
            page.locator(".role-card")
            .filter(has=page.get_by_text("编辑", exact=True))
            .last
        )
        await editor.get_by_role("button", name="编辑", exact=True).click()
        dialog = page.get_by_role("dialog")
        await dialog.locator("legend input").first.uncheck()
        await expect(
            dialog.get_by_role("checkbox", name="搜索书籍", exact=True)
        ).not_to_be_checked()
        await dialog.get_by_role("button", name="保存", exact=True).click()
        await expect(dialog).to_have_count(0)
        patches = [
            r for r in state["requests"] if r[0] == "/roles/3" and r[1] == "PATCH"
        ]
        assert patches[-1][2]["permissions"] == [], patches
        await page.get_by_role("checkbox", name="选择权限组 编辑", exact=True).check()
        assert not await page.get_by_role("button", name="批量启用", exact=True).count()
        assert not await page.get_by_role("button", name="批量停用", exact=True).count()
        await expect(
            page.get_by_role("button", name="批量删除", exact=True)
        ).to_be_visible()
        print("PASS group deselection revokes wildcard and role batch controls")

        await page.goto(base + "/me")
        await expect(
            page.get_by_role("heading", name="个人中心", exact=True)
        ).to_be_visible()
        await page.get_by_label("昵称", exact=True).fill("修改后的管理员")
        await page.get_by_role("button", name="保存资料", exact=True).click()
        await expect(page.get_by_text("已保存", exact=True)).to_be_visible()
        assert (await page.evaluate("JSON.parse(localStorage.getItem('viewer_user'))"))[
            "shelf_count"
        ] == 12
        await page.get_by_label("当前密码", exact=True).fill("old123456")
        await page.get_by_label("新密码（至少 6 位）", exact=True).fill("new123456")
        await page.get_by_label("确认新密码", exact=True).fill("mismatch")
        await page.get_by_role("button", name="更新密码", exact=True).click()
        await expect(page.get_by_role("alert")).to_contain_text(
            "两次输入的新密码不一致"
        )
        assert not any(r[0] == "/auth/me/password" for r in state["requests"])
        await page.get_by_label("确认新密码", exact=True).fill("new123456")
        await page.get_by_role("button", name="更新密码", exact=True).click()
        await expect(
            page.get_by_text("密码已更新，其他会话需要重新登录", exact=True)
        ).to_be_visible()
        assert (
            await page.evaluate("localStorage.getItem('viewer_token')")
            == "rotated-token"
        )
        print("PASS profile persistence, password confirmation and token rotation")
        await context.close()

        for design, mode, width in [
            ("miuix", "light", 1280),
            ("md3e", "dark", 1280),
            ("miuix", "dark", 390),
            ("md3e", "light", 390),
        ]:
            context, page = await context_for(USER, design, mode, width)
            for path in ["/admin", "/admin/users", "/admin/roles", "/me"]:
                await page.goto(base + path)
                await expect(page.locator(".page-title")).to_be_visible()
                if path == "/admin":
                    await expect(
                        page.get_by_role("button", name="刷新数据", exact=True)
                    ).to_be_enabled()
                elif path == "/admin/users":
                    await expect(page.locator(".table-scroll")).to_have_attribute(
                        "aria-busy", "false"
                    )
                elif path == "/admin/roles":
                    await expect(page.locator(".role-grid")).to_have_attribute(
                        "aria-busy", "false"
                    )
                await page.screenshot(
                    path=str(
                        OUT / f"{design}-{mode}-{width}-{path.rsplit('/', 1)[-1]}.png"
                    ),
                    full_page=True,
                )
                assert await page.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                ), (design, mode, width, path)
            await context.close()
        print("PASS desktop/mobile overflow in both designs and light/dark themes")

        state["user"] = {**USER, "is_superuser": False, "permissions": ["users.read"]}
        context, page = await context_for(state["user"])
        await page.goto(base + "/admin")
        await expect(page).to_have_url(base + "/admin/users")
        await expect(
            page.get_by_role("button", name="新建用户", exact=True)
        ).to_have_count(0)
        await expect(page.locator(".batch-bar")).to_have_count(0)
        await page.goto(base + "/admin/plugins")
        await expect(page).to_have_url(base + "/admin/users")
        await expect(
            page.get_by_role("navigation", name="管理员面板").get_by_role("link")
        ).to_have_count(1)
        assert not any(r[0] == "/plugins" for r in state["requests"])
        await context.close()
        print("PASS restricted admin landing page, navigation and action visibility")
        assert not errors, errors
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
