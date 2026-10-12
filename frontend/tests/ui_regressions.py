"""Browser regressions against Vite, with isolated API fixtures (no user data writes).

Run from the repository root:
  backend/.venv/Scripts/python.exe frontend/tests/ui_regressions.py
Requires a Vite server on http://127.0.0.1:5173 (UI_BASE_URL overrides it).
"""

import asyncio
import io
import json
import os
import re
import wave
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(os.environ.get("UI_OUTPUT", ROOT / "frontend/.tmp-ui-regressions"))
USER = {
    "id": 999,
    "username": "ui-test",
    "display_name": "UI 测试",
    "is_superuser": True,
    "permissions": ["*"],
}
SOURCES = [
    {
        "id": i,
        "sourceUrl": f"https://fixture-{i}.invalid",
        "sourceName": f"测试书源 {i}",
        "enabled": True,
        "hasExplore": True,
        "sourceGroup": "测试",
        "sourceType": 0,
    }
    for i in range(1, 801)
]


def media(id=1, kind="video"):
    return {
        "id": id,
        "title": f"测试媒体 {id}",
        "mediaKind": kind,
        "sourceId": 1,
        "sourceName": "测试源",
        "creator": "测试作者",
        "coverUrl": "",
        "intro": "媒体简介",
        "progress": None,
        "hasUpdate": False,
    }


async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        candidates = sorted(
            (ROOT / "backend/data/chromium/Win_x64").glob("*/chrome-win/chrome.exe"),
            key=lambda p: int(p.parents[1].name),
        )
        chrome = os.environ.get("UI_CHROMIUM_EXECUTABLE") or (
            str(candidates[-1]) if candidates else None
        )
        engine = os.environ.get("UI_BROWSER", "chromium")
        channel = os.environ.get("UI_BROWSER_CHANNEL") or None
        options = {"headless": True}
        if engine == "chromium":
            options.update(channel=channel, executable_path=None if channel else chrome)
        browser = await getattr(pw, engine).launch(**options)
        print(
            f"BROWSER {os.environ.get('UI_BROWSER_CHANNEL') or engine} {browser.version}; device={os.environ.get('UI_DEVICE') or 'desktop'}"
        )
        device = os.environ.get("UI_DEVICE")
        context = await browser.new_context(
            **(
                pw.devices[device]
                if device
                else {"viewport": {"width": 1280, "height": 800}}
            )
        )
        await context.add_init_script(
            f"if (!sessionStorage.getItem('ui_seeded')) {{ localStorage.setItem('viewer_token', 'fixture'); localStorage.setItem('viewer_user', {json.dumps(json.dumps(USER))}); sessionStorage.setItem('ui_seeded', '1'); }}"
        )
        requests, errors = [], []
        failures = {
            "search": False,
            "units": True,
            "library": False,
            "article": True,
            "session": False,
            "book": False,
        }
        webview = {"opened": 0, "closed": [], "frames": {}, "reloaded": set()}
        pcm = io.BytesIO()
        with wave.open(pcm, "wb") as sound:
            sound.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            sound.writeframes(b"\0\0" * 8000 * 8)

        async def fixture(route):
            req = route.request
            url = urlparse(req.url)
            if not url.path.startswith("/api/"):
                await route.continue_()
                return
            path, q = url.path.removeprefix("/api"), parse_qs(url.query)
            body = req.post_data_json if req.post_data else {}
            requests.append((path, q, body))
            data = {}
            status = 200
            if path == "/media-test.wav":
                if os.environ.get("UI_STREAM_FIXTURE"):
                    await route.continue_()
                    return
                await route.fulfill(
                    status=200, content_type="audio/wav", body=pcm.getvalue()
                )
                return
            if path == "/auth/me":
                if (
                    failures["session"]
                    and req.headers.get("authorization") == "Bearer fixture"
                ):
                    status, data = 401, {"detail": "会话已过期"}
                else:
                    data = USER
            elif path == "/auth/login":
                await asyncio.sleep(0.3)
                data = {"token": "renewed", "user": USER}
            elif path == "/books/sources":
                data = {"items": SOURCES, "groups": ["测试"]}
            elif path == "/books/search/stream":
                key = body["key"]
                await asyncio.sleep(0.7 if key == "旧搜索" else 0.06)
                if (
                    failures["session"]
                    and req.headers.get("authorization") == "Bearer fixture"
                ):
                    status, data = 401, {"detail": "会话已过期"}
                elif failures["search"]:
                    status, data = 503, {"detail": "搜索暂时失败"}
                else:
                    data = {
                        "items": [
                            {
                                "name": key,
                                "author": "作者",
                                "bookUrl": key,
                                "origin": SOURCES[0]["sourceUrl"],
                            }
                        ],
                        "errors": [],
                    }
                    if os.environ.get("UI_STREAM_FIXTURE"):
                        await route.continue_()
                        return
            elif path == "/media/library":
                kind = q.get("kind", ["video"])[0]
                await asyncio.sleep(0.6 if kind == "comic" else 0.05)
                if failures["library"]:
                    status, data = 503, {"detail": "媒体库暂时失败"}
                else:
                    data = {"items": [media(1 if kind == "comic" else 2, kind)]}
            elif path.endswith("/units"):
                if failures["units"]:
                    status, data = 503, {"detail": "目录暂时失败"}
                else:
                    data = {
                        "items": [{"unitKey": "first", "index": 0, "title": "第一集"}]
                    }
            elif path == "/media/library/3/units/first/resolve":
                data = {
                    "mode": "native",
                    "kind": "audio",
                    "streams": [{"url": "/api/media-test.wav", "mime": "audio/wav"}],
                }
            elif path == "/media/library/3/progress":
                data = {"progress": body}
            elif path.startswith("/media/library/"):
                data = media(int(path.split("/")[3]))
                if path == "/media/library/3":
                    data["mediaKind"] = "audio"
            elif path == "/books/explore/kinds":
                data = {
                    "items": [
                        {"title": "分类甲", "url": "a", "type": "url"},
                        {"title": "分类乙", "url": "b", "type": "url"},
                        {"title": "登录测试", "type": "button", "action": "fixture"},
                    ]
                }
            elif path == "/books/explore/action":
                data = {"openLogin": True}
            elif path == "/legado/login/form":
                await asyncio.sleep(0.5)
                data = {
                    "mode": "form",
                    "rows": [{"name": "username", "title": "源账号", "type": "text"}],
                    "values": {"username": "迟到的源账号"},
                    "cookie": "",
                    "hasLoginHeader": False,
                    "webView": True,
                }
            elif path == "/webview/sessions":
                webview["opened"] += 1
                sid = str(webview["opened"])
                await asyncio.sleep(0.4)
                data = {"id": sid, "url": body["url"], "width": 1000, "height": 720}
            elif path.startswith("/webview/sessions/"):
                sid = path.split("/")[3]
                if path.endswith("/frame"):
                    webview["frames"][sid] = webview["frames"].get(sid, 0) + 1
                    current = sid in webview["reloaded"]
                    await asyncio.sleep(0.7 if webview["frames"][sid] == 2 else 0.04)
                    data = {
                        "title": "刷新后的网页" if current else "验证网页",
                        "url": "https://fixture-1.invalid/login",
                        "image": "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='1000' height='720'%3E%3Crect width='1000' height='720' fill='%23f5f5f5'/%3E%3C/svg%3E",
                    }
                elif path.endswith("/input"):
                    if body["type"] == "reload":
                        webview["reloaded"].add(sid)
                    data = {"ok": True}
                elif req.method == "DELETE":
                    webview["closed"].append(sid)
                    data = {"ok": True}
            elif path == "/books/explore":
                category = q.get("url", q.get("explore_url", ["a"]))[0]
                await asyncio.sleep(0.7 if category == "a" else 0.05)
                data = {
                    "items": [
                        {
                            "name": "结果" + category,
                            "bookUrl": category,
                            "origin": SOURCES[0]["sourceUrl"],
                        }
                    ]
                }
            elif path == "/books/shelf":
                data = {
                    "items": [
                        {
                            "id": 1,
                            "bookUrl": "book-1",
                            "origin": SOURCES[0]["sourceUrl"],
                            "name": "书籍 1",
                            "progress": None,
                        }
                    ]
                }
            elif path.startswith("/books/refs/"):
                id = int(path.rsplit("/", 1)[1])
                await asyncio.sleep(0.15)
                if failures["book"]:
                    status, data = 503, {"detail": "档案暂时失败"}
                else:
                    data = {
                        "bookUrl": f"book-{id}",
                        "sourceUrl": SOURCES[0]["sourceUrl"],
                        "name": f"书籍 {id}",
                        "tocUrl": f"toc-{id}",
                    }
            elif path == "/books/info":
                id = q["book_url"][0].rsplit("-", 1)[1]
                await asyncio.sleep(0.5)
                data = {"name": f"书籍 {id}", "tocUrl": f"toc-{id}"}
            elif path == "/books/chapters":
                data = {
                    "chapters": [
                        {"index": 0, "title": "阅读回归章节", "url": "chapter-1"}
                    ]
                    if q.get("book_url") == ["book-3"]
                    else [],
                    "cached": True,
                }
            elif path == "/books/content":
                data = {
                    "content": "\n".join(
                        ["本地阅读回归正文，检查窄屏排版和滚动区域。"] * 30
                    )
                }
            elif path == "/books/toc":
                data = {"chapters": [], "cached": False}
            elif path == "/books/progress":
                data = {"progress": None}
            elif path == "/rss/sources":
                data = {
                    "items": [
                        {
                            "id": id,
                            "sourceUrl": f"rss-{id}",
                            "sourceName": f"订阅 {id}",
                            "sourceGroup": "",
                            "enabled": True,
                            "singleUrl": id == 3,
                            "hasSearch": False,
                        }
                        for id in [1, 2, 3]
                    ],
                    "groups": [],
                }
            elif path == "/rss/sorts":
                await asyncio.sleep(0.05)
                data = {
                    "items": [
                        {
                            "name": "最新",
                            "url": "https://fixture.invalid"
                            if q["source_url"][0] == "rss-3"
                            else q["source_url"][0],
                        }
                    ]
                }
            elif path == "/rss/articles":
                source = q["source_url"][0]
                await asyncio.sleep(0.7 if source == "rss-1" else 0.05)
                data = {
                    "items": [
                        {
                            "id": 1 if source == "rss-1" else 2,
                            "title": "文章" + source,
                            "origin": source,
                            "read": False,
                            "favorite": False,
                            "pubDate": "",
                            "description": "测试摘要",
                        }
                    ],
                    "nextUrl": None,
                    "warning": "",
                }
            elif path.startswith("/rss/articles/"):
                if failures["article"]:
                    status, data = 503, {"detail": "正文暂时失败"}
                else:
                    await asyncio.sleep(0.1)
                    data = {
                        "id": 2,
                        "title": "文章rss-2",
                        "content": "<p>测试正文</p>",
                        "pubDate": "",
                        "favorite": False,
                        "link": "https://fixture.invalid",
                    }
            if path == "/books/search/stream" and status == 200:
                metadata = {"sourceCount": 1, "totalSources": 1, "sourceLimit": 60}
                events = [
                    ("start", metadata),
                    ("source", {"index": 0, "completed": 1, **data}),
                    ("done", {**data, **metadata}),
                ]
                stream = "".join(
                    f"event: {event}\ndata: {json.dumps(value, ensure_ascii=False)}\n\n"
                    for event, value in events
                )
                await route.fulfill(
                    status=200, content_type="text/event-stream", body=stream
                )
            else:
                await route.fulfill(
                    status=status,
                    json=data,
                    headers={
                        "Access-Control-Allow-Origin": f"{url.scheme}://{url.netloc}",
                        "Access-Control-Allow-Credentials": "true",
                        "Access-Control-Allow-Headers": "Authorization, Content-Type, X-Viewer-Interaction",
                        "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
                    },
                )

        await context.route("**/api/**", fixture)
        page = await context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        base = os.environ.get("UI_BASE_URL", "http://127.0.0.1:5173")
        await page.goto(base + "/search")
        await page.locator(".source-picker > summary").click()
        await expect(page.locator(".src-row .chip").last).to_be_visible()
        await page.set_viewport_size({"width": 390, "height": 844})
        await page.screenshot(path=str(OUT / "search-mobile.png"), full_page=True)
        # Search must remain accessible with 800 sources at phone width.
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert await page.locator(".src-row").last.evaluate(
            "el => el.getBoundingClientRect().height < 300"
        )
        field = page.locator(".big-input")
        await field.fill("正在组字")
        await field.dispatch_event(
            "keydown", {"key": "Enter", "code": "Enter", "isComposing": True}
        )
        await asyncio.sleep(0.1)
        assert not [req for req in requests if req[0] == "/books/search/stream"]
        await field.fill("旧搜索")
        await field.press("Enter")
        await field.press("Enter")
        await asyncio.sleep(0.08)
        await field.fill("新搜索")
        await field.press("Enter")
        await expect(page.locator(".ctile-name")).to_have_text("新搜索")
        assert (
            len(
                [
                    req
                    for req in requests
                    if req[0] == "/books/search/stream" and req[2]["key"] == "旧搜索"
                ]
            )
            == 1
        )
        await asyncio.sleep(0.8)
        await expect(page.locator(".ctile-name")).to_have_text("新搜索")
        failures["search"] = True
        await field.fill("失败搜索")
        await field.press("Enter")
        await expect(page.get_by_text("搜索暂时失败", exact=True)).to_be_visible()
        await expect(page.locator(".ctile-name")).to_have_count(0)
        await expect(page.get_by_text("「失败搜索」没有结果")).to_have_count(0)
        failures["search"] = False
        await page.get_by_role("button", name="重试", exact=True).click()
        await expect(page.locator(".ctile-name")).to_have_text("失败搜索")
        await page.screenshot(path=str(OUT / "search-mobile.png"), full_page=True)
        print("PASS search race, failure, retry and mobile overflow")
        if os.environ.get("UI_STREAM_FIXTURE"):
            await field.fill("渐进搜索")
            await field.press("Enter")
            await expect(page.locator(".ctile-name")).to_have_text("渐进搜索")
            await expect(
                page.get_by_text("已完成 1 / 2 个书源", exact=True)
            ).to_be_visible()
            await expect(
                page.get_by_role("button", name="取消", exact=True)
            ).to_be_visible()
            await expect(
                page.get_by_role("button", name="取消", exact=True)
            ).to_have_count(0)
            await field.fill("断流搜索")
            await field.press("Enter")
            await expect(
                page.get_by_text(
                    "搜索连接已中断，已收到的结果已保留，请重新搜索", exact=True
                )
            ).to_be_visible()
            await expect(page.locator(".ctile-name")).to_have_text("断流搜索")
            print(
                "PASS real incremental fetch stream and partial results after disconnect"
            )
        await page.set_viewport_size({"width": 1280, "height": 800})
        await page.goto(base + "/media/comic?sort=viewed")
        await expect(
            page.get_by_role("button", name="最后阅读", exact=True)
        ).to_have_class(re.compile("selected"))
        await page.get_by_role("tab", name="视频", exact=True).click()
        await expect(page.locator(".ctile-name")).to_have_text("测试媒体 2")
        await asyncio.sleep(0.7)
        await expect(page.locator(".ctile-name")).to_have_text("测试媒体 2")
        print("PASS media category race and initial query sort")
        failures["library"] = True
        await (
            page.get_by_role("button", name="正序", exact=True)
            .or_(page.get_by_role("button", name="倒序", exact=True))
            .click()
        )
        await expect(page.get_by_text("媒体库暂时失败", exact=True)).to_be_visible()
        failures["library"] = False
        await page.get_by_role("button", name="重试", exact=True).click()
        await expect(page.locator(".ctile-name")).to_have_text("测试媒体 2")
        await page.goto(base + "/media/detail/1")
        await expect(page.get_by_text("目录暂时失败", exact=True)).to_be_visible()
        await page.set_viewport_size({"width": 390, "height": 844})
        await page.screenshot(path=str(OUT / "detail-error-mobile.png"), full_page=True)
        await page.set_viewport_size({"width": 1280, "height": 800})
        await expect(
            page.get_by_role("button", name="兼容播放器", exact=True)
        ).to_have_count(0)
        failures["units"] = False
        await page.get_by_role("button", name="重试目录", exact=True).click()
        await expect(page.get_by_text("第一集", exact=True)).to_be_visible()
        await page.screenshot(path=str(OUT / "detail-desktop.png"), full_page=True)
        await page.get_by_title("切换深色 / 浅色").click()
        await expect(page.locator("html")).to_have_class(re.compile("m-theme-dark"))
        await page.evaluate(
            "async () => { await new Promise(requestAnimationFrame); await Promise.all(document.getAnimations().map(a => a.finished.catch(() => {}))); }"
        )
        await page.screenshot(path=str(OUT / "detail-dark.png"), full_page=True)
        assert await page.locator(".unit-btn").evaluate(
            "el => getComputedStyle(el).backgroundColor !== 'rgb(255, 255, 255)'"
        )
        await page.get_by_title("切换深色 / 浅色").click()
        await expect(page.locator("html")).not_to_have_class(re.compile("m-theme-dark"))
        await page.evaluate(
            "async () => { await new Promise(requestAnimationFrame); await Promise.all(document.getAnimations().map(a => a.finished.catch(() => {}))); }"
        )
        await page.set_viewport_size({"width": 390, "height": 844})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        await page.screenshot(path=str(OUT / "detail-mobile.png"), full_page=True)
        await page.set_viewport_size({"width": 320, "height": 740})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        await page.set_viewport_size({"width": 390, "height": 844})

        async def navigate(path):
            # Trigger normal Vue Router history navigation without recreating the app.
            await page.evaluate(
                "path => { history.pushState({...history.state, current:path}, '', path); dispatchEvent(new PopStateEvent('popstate', {state:history.state})); }",
                path,
            )

        await navigate("/media/detail/2")
        await expect(page.locator(".hero-title")).to_have_text("测试媒体 2")
        print("PASS media directory error and recovery, desktop/mobile rendering")
        await page.goto(base + "/explore?tab=books")
        await page.get_by_role("button", name="测试书源 1", exact=True).click()
        await expect(
            page.get_by_role("button", name="分类乙", exact=True)
        ).to_be_visible()
        await page.get_by_role("button", name="分类乙", exact=True).click()
        await expect(page.locator(".ctile-name")).to_have_text("结果b")
        await asyncio.sleep(0.8)
        await expect(page.locator(".ctile-name")).to_have_text("结果b")
        print("PASS book discovery category race")
        await page.get_by_role("button", name="登录测试", exact=True).click()
        await expect(
            page.get_by_role("button", name="关闭", exact=True)
        ).to_be_visible()
        await page.get_by_role("button", name="关闭", exact=True).click()
        await asyncio.sleep(0.6)
        await expect(page.get_by_role("button", name="关闭", exact=True)).to_have_count(
            0
        )
        print("PASS source login dialog close during pending request")
        await page.get_by_role("button", name="登录测试", exact=True).click()
        await page.get_by_role(
            "button", name="WebView 登录 / 人机验证", exact=True
        ).click()
        webdialog = page.get_by_role("dialog", name="书源网页登录与验证")
        await expect(webdialog.get_by_text("验证网页", exact=True)).to_be_visible()
        for width in [390, 320]:
            await page.set_viewport_size({"width": width, "height": 844})
            assert await webdialog.evaluate("el => el.scrollWidth <= el.clientWidth")
        await page.screenshot(path=str(OUT / "webview-mobile.png"), full_page=True)
        # A frame from before reload must not overwrite the new page title.
        while webview["frames"].get("1", 0) < 2:
            await asyncio.sleep(0.05)
        await webdialog.get_by_role("button", name="刷新", exact=True).click()
        await expect(webdialog.get_by_text("刷新后的网页", exact=True)).to_be_visible()
        await asyncio.sleep(0.8)
        await expect(webdialog.get_by_text("刷新后的网页", exact=True)).to_be_visible()
        await webdialog.get_by_role("button", name="完成并保存", exact=True).click()
        await expect(webdialog).to_have_count(0)
        assert webview["closed"] == ["1"], webview
        await page.get_by_role(
            "button", name="WebView 登录 / 人机验证", exact=True
        ).click()
        await expect(webdialog.get_by_role("status")).to_be_visible()
        await page.keyboard.press("Escape")
        await expect(webdialog).to_have_count(0)
        deadline = asyncio.get_running_loop().time() + 5
        while (
            webview["closed"] != ["1", "2"]
            and asyncio.get_running_loop().time() < deadline
        ):
            await asyncio.sleep(0.05)
        assert webview["opened"] == 2 and webview["closed"] == ["1", "2"], webview
        await page.get_by_role("button", name="关闭", exact=True).click()
        print(
            "PASS WebView mobile layout, stale frame after reload, save and cancelled opening cleanup"
        )
        failures["book"] = True
        await page.goto(base + "/book/ref/1")
        await expect(page.get_by_text("档案暂时失败", exact=True)).to_be_visible()
        assert not [
            req
            for req in requests
            if req[0] == "/books/info" and not req[1].get("book_url", [""])[0]
        ]
        failures["book"] = False
        await page.get_by_role("button", name="重试", exact=True).click()
        await expect(
            page.get_by_role("button", name="移出书架", exact=True)
        ).to_be_visible()
        await navigate("/book/ref/2")
        await expect(page.locator(".bd-title")).to_have_text("书籍 2")
        await asyncio.sleep(0.7)
        assert await page.title() == "书籍 2 · Viewer"
        await expect(
            page.get_by_role("button", name="加入书架", exact=True)
        ).to_be_visible()
        print("PASS book short-link retry, route reuse and shelf identity")
        await page.goto(base + "/rss")
        await page.get_by_role("button", name="订阅 1", exact=False).click()
        await asyncio.sleep(0.1)
        await page.get_by_role("button", name="订阅 2", exact=False).click()
        await expect(page.locator(".article-main h3")).to_have_text("文章rss-2")
        await asyncio.sleep(0.8)
        await expect(page.locator(".article-main h3")).to_have_text("文章rss-2")
        await page.locator(".article-card").click()
        await expect(page.get_by_text("正文暂时失败", exact=True)).to_be_visible()
        await expect(page.locator(".article-card")).not_to_have_class(
            re.compile("read")
        )
        failures["article"] = False
        await page.locator(".article-card").click()
        await expect(page.locator(".reader-content")).to_have_text("测试正文")
        await expect(page.locator(".article-card")).to_have_class(re.compile("read"))
        await page.get_by_role("button", name="关闭", exact=True).click()
        await page.get_by_role("button", name="订阅 3", exact=False).click()
        await expect(page.get_by_role("link", name="在新窗口打开 ↗")).to_have_attribute(
            "href", "https://fixture.invalid"
        )
        print("PASS RSS source race and read state after content failure")
        await navigate("/reader?id=3")
        await expect(page.locator(".reader-page .para").first).to_be_visible()
        for width in (390, 320):
            await page.set_viewport_size({"width": width, "height": 844})
            assert await page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth"
            )
            assert await page.locator(".reader-page").evaluate(
                "el => Math.abs(el.getBoundingClientRect().height - innerHeight) < 2"
            )
        await page.screenshot(path=str(OUT / "novel-reader-mobile.png"), full_page=True)
        print("PASS novel reader viewport height and narrow layout")
        await navigate("/media/play/3")
        audio = page.locator("audio")
        await expect(audio).to_be_visible()
        await page.wait_for_function("document.querySelector('audio')?.readyState >= 2")
        await page.get_by_role("button", name="第一集", exact=True).click()
        await audio.evaluate("el => el.play()")
        await page.wait_for_function(
            "document.querySelector('audio')?.currentTime > .1"
        )
        await audio.evaluate("el => { el.pause(); el.currentTime = 2; }")
        await page.wait_for_function(
            "Math.abs((document.querySelector('audio')?.currentTime ?? 0) - 2) < .1 && document.querySelector('audio')?.paused"
        )
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        print("PASS native PCM audio decoding, playback, pause and seek")
        failures["session"] = True
        await navigate("/search?q=回到此页")
        await expect(page).to_have_url(re.compile(r"/login\?next="))
        await page.locator("input").first.fill(" ui-test ")
        password = page.locator("input[type=password]")
        await password.fill("test-password")
        await password.press("Enter")
        await password.press("Enter")
        await expect(page).to_have_url(re.compile(r"/search\?q="))
        logins = [req for req in requests if req[0] == "/auth/login"]
        assert len(logins) == 1 and logins[0][2]["username"] == "ui-test", logins
        print("PASS session expiration return path and duplicate login prevention")
        for cache in [
            "{broken-json",
            json.dumps({"username": "bad", "is_superuser": False, "permissions": {}}),
        ]:
            corrupt = await browser.new_context()
            await corrupt.add_init_script(
                f"localStorage.setItem('viewer_token','renewed'); localStorage.setItem('viewer_user',{json.dumps(cache)});"
            )
            await corrupt.route("**/api/**", fixture)
            other = await corrupt.new_page()
            other.on("pageerror", lambda e: errors.append(str(e)))
            await other.goto(base + "/search")
            await expect(other.locator(".big-input")).to_be_visible()
            await corrupt.close()
        print("PASS malformed login cache recovery")
        assert not errors, errors
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
