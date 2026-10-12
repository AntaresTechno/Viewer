"""Read-only live source audit, one isolated subprocess per source.

Run from backend: .venv/Scripts/python.exe scripts/audit_sources.py
Results and guest state live in .tmp-source-audit-20261008 (no real DB writes).
Each source samples a work, two text chapters or one media resource. A failed
sample is evidence about that attempt, not proof that an entire site is dead.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parents[1]
_WRITE_LOCK = threading.RLock()
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def code_fingerprint() -> str:
    """Include engine, host adapters, configuration and the audit runner itself."""
    digest = hashlib.sha256()
    paths = [
        path for path in (ROOT / "app").rglob("*") if path.suffix in (".py", ".js")
    ]
    paths += [ROOT / "requirements.txt", Path(__file__).resolve()]
    for path in sorted(paths):
        data = path.read_bytes()
        digest.update(path.relative_to(ROOT).as_posix().encode("utf-8") + b"\0")
        digest.update(str(len(data)).encode("ascii") + b"\0" + data)
    return digest.hexdigest()


def save(path, value):
    with _WRITE_LOCK:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        for attempt in range(5):
            try:
                tmp.replace(path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))


def classify(message):
    text = (
        f"{type(message).__name__}: {message}"
        if isinstance(message, BaseException)
        else str(message)
    )
    if re.search(r"PermissionError|WinError 5|operation not permitted", text, re.I):
        return "environment_error"
    if re.search(r"timeout|timed out|超时", text, re.I):
        return "timeout"
    if re.search(r"需要.*登录|请.*登录|login required", text, re.I):
        return "login_required"
    if re.search(r"HTTP (401|403|429)|验证码|Cloudflare|Just a moment", text, re.I):
        return "upstream_rejected"
    if re.search(r"HTTP \d{3}", text):
        return "http_error"
    if re.search(
        r"ERR_|Connect|连接|SSL|TLS|certificate|getaddrinfo|resolve|Name or service|无法解析媒体主机",
        text,
        re.I,
    ):
        return "network_error"
    if "章节列表为空" in text:
        return "empty_toc"
    if re.search(r"内容为空|未解析到可读图片|正文规则未返回可播放地址", text):
        return "empty_content"
    if re.search(r"UnidentifiedImageError|cannot identify image", text):
        return "invalid_resource"
    return "rule_or_execution_error"


def failure(exc):
    from app.services.compatibility_evidence import category

    return {
        "evidenceCategory": category(exc),
        "status": "fail",
        "failure": classify(exc),
        "exception": type(exc).__name__,
        "error": re.sub(r"https?://[^\s]+", "[URL]", str(exc))[:500],
        "trace": [
            {
                "file": Path(frame.filename).name,
                "line": frame.lineno,
                "function": frame.name,
            }
            for frame in traceback.extract_tb(exc.__traceback__)[-8:]
        ],
    }


def direct_browser_options(options, evidence):
    """Disable Chromium's system, explicit, and command-line proxy settings."""
    options = dict(options)
    if options.pop("proxy", None):
        evidence["browserProxyOptionsSuppressed"] += 1
    args = list(options.get("args") or [])
    args = [
        arg
        for arg in args
        if not str(arg).startswith(("--proxy-", "--no-proxy-server"))
    ]
    options["args"] = [*args, "--no-proxy-server"]
    return options


def install_direct_http():
    """Process-local audit policy, including source-specified proxies.

    Raw source JSON stays unchanged. All HTTPX clients in this isolated worker
    receive the policy, including requests from ajax, jsLib, and file tools.
    """
    import httpx

    evidence = {
        "mode": "direct",
        "environmentProxyVariablesRemoved": [],
        "httpClientProxyOptionsSuppressed": 0,
        "browserProxyOptionsSuppressed": 0,
        "httpTrustEnv": False,
        "chromiumNoProxyServer": True,
    }
    for name in list(os.environ):
        if name.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
            evidence["environmentProxyVariablesRemoved"].append(name)
            del os.environ[name]
    for client in (httpx.Client, httpx.AsyncClient):
        original = client.__init__

        def direct_init(self, *args, _original=original, **kwargs):
            proxy = kwargs.pop("proxy", None)
            proxies = kwargs.pop("proxies", None)
            if proxy or proxies:
                evidence["httpClientProxyOptionsSuppressed"] += 1
            # A custom mount/transport can hide a proxy. Fail visibly instead
            # of claiming a direct audit when that route cannot be inspected.
            if kwargs.get("mounts") or kwargs.get("transport") is not None:
                raise RuntimeError("Direct audit forbids custom HTTP mounts/transports")
            kwargs.update(trust_env=False, proxy=None)
            _original(self, *args, **kwargs)

        client.__init__ = direct_init
    return evidence


def snapshot(out, source_json=None):
    tasks = []
    if source_json is not None:
        sources = json.loads(source_json.read_text(encoding="utf-8-sig"))
        if isinstance(sources, dict):
            sources = [sources]
        if not isinstance(sources, list) or not all(
            isinstance(source, dict) for source in sources
        ):
            raise ValueError("Source corpus must be a JSON object or array of objects")
        for index, source in enumerate(sources, 1):
            from app.plugins.media.schemas import detect_media_kind

            kind = detect_media_kind(source)[0]
            family = "media" if kind else "book"
            tasks.append(
                {
                    "key": f"{family}-{index}",
                    "family": family,
                    "id": index,
                    "source_name": source.get("bookSourceName")
                    or source.get("bookSourceUrl")
                    or str(index),
                    "enabled": source.get("enabled") is not False,
                    "media_kind": kind,
                    "source_format": "booksource",
                    "raw_json": json.dumps(source, ensure_ascii=False),
                }
            )
        save(out / "snapshot.json", tasks)
        return tasks
    with sqlite3.connect(
        f"file:{ROOT.as_posix()}/data/viewer.db?mode=ro", uri=True
    ) as db:
        for table, family in (("book_sources", "book"), ("media_sources", "media")):
            db.row_factory = sqlite3.Row
            for row in db.execute(f"SELECT * FROM {table} ORDER BY id"):
                row = dict(row)
                tasks.append({"key": f"{family}-{row['id']}", "family": family, **row})
    save(out / "snapshot.json", tasks)
    return tasks


def worker(out, key, no_proxy=False):
    network = install_direct_http() if no_proxy else {"mode": "source-configured"}
    from app.services.legado_browser_host import configure_legado_host

    configure_legado_host()
    from playwright.async_api import Browser as AsyncBrowser
    from playwright.async_api import BrowserType as AsyncBrowserType
    from playwright.sync_api import Browser, BrowserType

    from app.core.config import settings
    from app.legado_rule import file_tools, source_state, web_book
    from app.plugins.webview.service import service as webview_service
    from app.services import source_browser

    task = next(
        t
        for t in json.loads((out / "snapshot.json").read_text(encoding="utf-8"))
        if t["key"] == key
    )
    # Observe actual host bridge requests, rather than inferring coverage from
    # class names mentioned in a source's jsLib. Audits run in their own process.
    from app.legado_rule.java_runtime import JavaRuntime

    bridge_calls = Counter()
    bridge_errors = Counter()
    original_dispatch = JavaRuntime.dispatch

    def observed_dispatch(runtime, payload):
        response = original_dispatch(runtime, payload)
        request = json.loads(payload)
        label = (
            str(request.get("class"))
            + "."
            + (
                "<init>"
                if request.get("action") == "construct"
                else str(request.get("method"))
            )
        )
        with _WRITE_LOCK:
            bridge_calls[label] += 1
        failure = json.loads(response).get("error")
        if failure:
            with _WRITE_LOCK:
                bridge_errors[label + ":" + failure["className"]] += 1
        return response

    JavaRuntime.dispatch = observed_dispatch
    source_state._STATE_PATH = out / f"guest-{key}.json"
    file_tools.FILES_ROOT = out / f"files-{key}"
    webview_service.state_dir = out / f"webview-{key}"
    settings.browser_cdp_url = settings.browser_headless_cdp_url = ""
    settings.browser_login_headless = True
    settings.toc_page_limit = settings.content_page_limit = 2
    browsers = list((ROOT / "data/chromium").glob("Win_x64/*/chrome-win/chrome.exe"))
    if browsers:
        settings.browser_executable_path = str(browsers[-1])
    started = time.monotonic()
    result = {
        "key": key,
        "id": task["id"],
        "family": task["family"],
        "name": task["source_name"],
        "enabled": bool(task["enabled"]),
        "kind": task.get("media_kind") or "text",
        "phase": "config",
        "status": "running",
        "stages": {},
        "headlessLaunches": 0,
        "httpRequests": 0,
    }
    result["network"] = network
    result["startedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    result["codeSha256"] = code_fingerprint()

    def emit(phase=None):
        if phase:
            result["phase"] = phase
        result["seconds"] = round(time.monotonic() - started, 1)
        save(out / f"result-{key}.json", result)

    def stage(name, **details):
        result["stages"][name] = details
        emit(name)

    launch_real = BrowserType.launch

    def launch(self, *args, **kwargs):
        if kwargs.get("headless") is not True:
            raise AssertionError("Audit forbids headed browsers")
        if no_proxy:
            kwargs = direct_browser_options(kwargs, network)
        browser = launch_real(self, *args, **kwargs)
        result["headlessLaunches"] += 1
        emit()
        return browser

    def forbid(*args, **kwargs):
        raise AssertionError("Audit forbids interactive/persistent/CDP browsers")

    BrowserType.launch = launch
    BrowserType.launch_persistent_context = BrowserType.connect_over_cdp = forbid
    launch_async_real = AsyncBrowserType.launch

    async def launch_async(self, *args, **kwargs):
        if kwargs.get("headless") is not True:
            raise AssertionError("Audit forbids headed browsers")
        if no_proxy:
            kwargs = direct_browser_options(kwargs, network)
        browser = await launch_async_real(self, *args, **kwargs)
        result["headlessLaunches"] += 1
        emit()
        return browser

    AsyncBrowserType.launch = launch_async
    AsyncBrowserType.launch_persistent_context = AsyncBrowserType.connect_over_cdp = (
        forbid
    )
    if no_proxy:
        context_real = Browser.new_context
        context_async_real = AsyncBrowser.new_context

        def context(self, *args, **kwargs):
            if kwargs.pop("proxy", None):
                network["browserProxyOptionsSuppressed"] += 1
            return context_real(self, *args, **kwargs)

        async def context_async(self, *args, **kwargs):
            if kwargs.pop("proxy", None):
                network["browserProxyOptionsSuppressed"] += 1
            return await context_async_real(self, *args, **kwargs)

        Browser.new_context = context
        AsyncBrowser.new_context = context_async
    source_browser.SourceBrowser.start = forbid
    real_fetch = web_book.fetch_str

    async def fetch(*args, **kwargs):
        response = await real_fetch(*args, **kwargs)
        result["httpRequests"] += 1
        result["lastHttpStatus"] = response.status
        title = re.search(
            r"<title[^>]*>(.*?)</title>", response.body or "", re.I | re.S
        )
        if title and re.search(
            r"Just a moment|Attention Required|Access Denied|安全验证|验证码",
            title[1],
            re.I,
        ):
            result["challengeObserved"] = True
        emit()
        return response

    web_book.fetch_str = fetch

    async def books(source):
        emit("catalog")
        attempts, candidates = [], []
        rules = source.get("ruleSearch") or {}
        if isinstance(rules, str):
            rules = json.loads(rules)
        query = rules.get("checkKeyWord") or "三国演义"
        if source.get("searchUrl"):
            try:
                rows = await web_book.search_book(source, query, 1)
                candidates = [b for b in rows if b.get("bookUrl") and b.get("name")]
                candidates.sort(key=lambda b: b.get("name") != query)
                attempts.append(
                    {"method": "search", "keyword": query, "count": len(rows)}
                )
            except Exception as exc:
                attempts.append({"method": "search", **failure(exc)})
        if not candidates and source.get("exploreUrl"):
            try:
                kinds = await asyncio.to_thread(web_book.explore_kinds, source)
                kind = next(
                    (k for k in kinds if k.get("type") == "url" and k.get("url")), None
                )
                if kind:
                    rows = await web_book.explore_book(source, kind["url"], 1)
                    candidates = [b for b in rows if b.get("bookUrl") and b.get("name")]
                    attempts.append({"method": "explore", "count": len(rows)})
            except Exception as exc:
                attempts.append({"method": "explore", **failure(exc)})
        stage(
            "catalog", status="pass" if candidates else "unconfirmed", attempts=attempts
        )
        if not candidates:
            result["status"] = (
                "challenge_or_login"
                if result.get("challengeObserved")
                else next(
                    (a["failure"] for a in attempts if a.get("failure")),
                    "catalog_empty",
                )
            )
            return
        book = dict(candidates[0])
        result["sample"] = book.get("name", "")
        emit("detail")
        try:
            book.update(await web_book.book_info(source, book))
            stage("detail", status="pass")
        except Exception as exc:
            stage("detail", **failure(exc))
        emit("toc")
        toc = await web_book.get_toc(
            source, book, book.get("tocUrl") or book["bookUrl"]
        )
        readable = [
            dict(ch)
            for ch in toc
            if not web_book._is_true(ch.get("isVolume"))
            and not web_book._is_true(ch.get("isVip"))
            and not web_book._is_true(ch.get("isPay"))
        ]
        stage(
            "toc",
            status="pass" if readable else "unconfirmed",
            count=len(toc),
            unlocked=len(readable),
        )
        if not readable:
            result["status"] = "locked_or_empty_toc"
            return
        verified, attempts = [], []
        for idx, chapter in enumerate(readable[:2]):
            emit("content")
            book["durChapterIndex"] = chapter.get("index", idx)
            try:
                text = await web_book.get_content(
                    source,
                    book,
                    chapter,
                    readable[idx + 1].get("url") if idx + 1 < len(readable) else None,
                )
                length = len(re.sub(r"\s", "", text))
                gated = bool(
                    re.search(
                        r"请先登录|请登录后阅读|Access Denied|Just a moment|Checking your browser",
                        text,
                        re.I,
                    )
                )
                attempts.append(
                    {"index": chapter.get("index"), "characters": length, "gate": gated}
                )
                if length >= 200 and not gated:
                    verified.append(
                        {
                            "index": chapter.get("index"),
                            "characters": length,
                            "sha256": hashlib.sha256(text.encode()).hexdigest(),
                        }
                    )
            except Exception as exc:
                attempts.append(failure(exc))
        stage(
            "content",
            status="pass" if len(verified) == min(2, len(readable)) else "unconfirmed",
            verified=verified,
            attempts=attempts,
        )
        if len(verified) == min(2, len(readable)):
            result["status"] = (
                "readable"
                if result["stages"]["detail"]["status"] == "pass"
                else "readable_with_detail_error"
            )
            if len({v["sha256"] for v in verified}) != len(verified):
                result["status"] = "repeated_content"
        else:
            result["status"] = (
                "partially_readable"
                if verified
                else next(
                    (a["failure"] for a in attempts if a.get("failure")),
                    "short_or_gated_content",
                )
            )

    async def resource_sample(resource, kind):
        from PIL import Image

        from app.plugins.media import proxy

        current = resource["url"]
        requests = []
        for depth in range(5):
            response = client = None
            try:
                response, client = await proxy.open_upstream(
                    url=current,
                    headers=resource.get("headers"),
                    range_header=None
                    if kind == "comic" or ".m3u8" in current
                    else "bytes=0-65535",
                )
                if not response.is_success:
                    raise RuntimeError(f"HTTP {response.status_code}")
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 8 * 1024 * 1024:
                        raise ValueError("Resource sample exceeds 8 MiB")
                    if kind != "comic" and len(data) >= 65536:
                        break
                requests.append(
                    {
                        "http": response.status_code,
                        "bytes": len(data),
                        "mime": response.headers.get("content-type", ""),
                    }
                )
                if kind == "comic":
                    image = Image.open(BytesIO(data))
                    image.verify()
                    return {
                        "status": "pass",
                        "format": image.format,
                        "requests": requests,
                        "verified": "image",
                    }
                if data.lstrip().startswith(b"#EXTM3U"):
                    links = [
                        line.strip()
                        for line in data.decode("utf-8-sig").splitlines()
                        if line.strip() and not line.startswith("#")
                    ]
                    if not links:
                        raise ValueError("HLS playlist has no child resource")
                    current = urljoin(str(response.url), links[0])
                    continue
                head = bytes(data[:64])
                signature = (
                    head.startswith((b"ID3", b"OggS", b"fLaC", b"RIFF"))
                    or (len(head) > 1 and head[0] == 255 and head[1] & 224 == 224)
                    or b"ftyp" in head
                )
                if depth:
                    return {
                        "status": "pass" if data else "unconfirmed",
                        "requests": requests,
                        "verified": "hls_segment_bytes",
                    }
                return {
                    "status": "pass" if data and signature else "unconfirmed",
                    "requests": requests,
                    "verified": "media_signature" if signature else "bytes_only",
                }
            finally:
                if response is not None:
                    await response.aclose()
                if client is not None:
                    await client.aclose()
        return {
            "status": "unconfirmed",
            "requests": requests,
            "verified": "playlist_only",
        }

    async def media(source):
        from app.plugins.media.adapters import adapter_for

        adapter = adapter_for(source)
        emit("catalog")
        sorts = await asyncio.to_thread(adapter.list_sorts)
        attempts, items = [], []
        if source.get("exploreUrl"):
            for sort in [s for s in sorts if s.url][:2]:
                page = await adapter.list_items(sort.to_dict(), 1)
                attempts.append(
                    {
                        "method": "explore",
                        "count": len(page.items),
                        **(
                            {
                                "failure": classify(page.warning),
                                "error": re.sub(
                                    r"https?://[^\s]+", "[URL]", page.warning
                                )[:500],
                            }
                            if page.warning
                            else {}
                        ),
                    }
                )
                items = [i for i in page.items if i.item_url and i.title]
                if items:
                    break
        if not items and source.get("searchUrl"):
            page = await adapter.search_items(
                "剑" if result["kind"] == "comic" else "三国", 1
            )
            attempts.append(
                {
                    "method": "search",
                    "count": len(page.items),
                    **(
                        {
                            "failure": classify(page.warning),
                            "error": re.sub(r"https?://[^\s]+", "[URL]", page.warning)[
                                :500
                            ],
                        }
                        if page.warning
                        else {}
                    ),
                }
            )
            items = [i for i in page.items if i.item_url and i.title]
        stage("catalog", status="pass" if items else "unconfirmed", attempts=attempts)
        if not items:
            result["status"] = next(
                (a["failure"] for a in attempts if a.get("failure")), "catalog_empty"
            )
            return
        item = items[0].to_dict()
        result["sample"] = item["title"]
        emit("toc")
        units = await adapter.get_units(item)
        readable = [u for u in units if not u.locked]
        stage(
            "toc",
            status="pass" if readable else "unconfirmed",
            count=len(units),
            unlocked=len(readable),
        )
        if not readable:
            result["status"] = "locked_or_empty_toc"
            return
        unit = readable[0]
        emit("content")
        resolved = await adapter.resolve_unit(
            item,
            {
                "locator": unit.locator,
                "title": unit.title,
                "index": unit.index,
                "rule_data": unit.rule_data,
            },
        )
        resources = resolved.images if result["kind"] == "comic" else resolved.streams
        stage(
            "content",
            status="pass" if resources else "unconfirmed",
            count=len(resources),
            warning=re.sub(r"https?://[^\s]+", "[URL]", resolved.warning)[:500],
        )
        if not resources:
            result["status"] = (
                classify(resolved.warning) if resolved.warning else "resources_empty"
            )
            return
        emit("resource")
        checked = await resource_sample(resources[0], result["kind"])
        stage("resource", **checked)
        result["status"] = (
            "resource_verified"
            if checked["status"] == "pass"
            else "resource_unconfirmed"
        )

    try:
        source = json.loads(task["raw_json"])
        if not isinstance(source, dict):
            raise ValueError("Source JSON is not an object")
        if task["family"] == "media":
            source.update(
                mediaKind=task["media_kind"], _sourceFormat=task["source_format"]
            )
        emit()
        asyncio.run(books(source) if task["family"] == "book" else media(source))
    except Exception as exc:
        stage(result["phase"], **failure(exc))
        result["status"] = classify(exc)
    finally:
        asyncio.run(webview_service.shutdown())
        result["javaBridge"] = {
            "backend": "python-quickjs",
            "jvm": False,
            "calls": dict(bridge_calls),
            "errors": dict(bridge_errors),
        }
        emit("done")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / ".tmp-source-audit-20261008")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--budget", type=int, default=120)
    parser.add_argument("--keys", nargs="*")
    parser.add_argument("--worker")
    parser.add_argument(
        "--sources",
        type=Path,
        help="Public BookSource JSON corpus; bypasses the production database",
    )
    parser.add_argument(
        "--no-proxy",
        action="store_true",
        help="Force HTTP and Chromium direct connections, including source proxy options",
    )
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    logging.disable(logging.CRITICAL)
    if args.worker:
        worker(out, args.worker, args.no_proxy)
        return
    tasks = snapshot(out, args.sources)
    if args.keys:
        tasks = [t for t in tasks if t["key"] in args.keys]

    def check(task):
        key = task["key"]
        path = out / f"result-{key}.json"
        if path.exists():
            path.unlink()
        with (out / f"stderr-{key}.log").open("w", encoding="utf-8") as log:
            command = [
                sys.executable,
                str(Path(__file__).resolve()),
                "--out",
                str(out),
                "--worker",
                key,
            ]
            if args.no_proxy:
                command.append("--no-proxy")
            proc = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=log)
            try:
                proc.wait(timeout=args.budget)
            except subprocess.TimeoutExpired:
                subprocess.run(
                    ["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                proc.wait()
                result = (
                    json.loads(path.read_text(encoding="utf-8"))
                    if path.exists()
                    else {
                        "key": key,
                        "id": task["id"],
                        "family": task["family"],
                        "name": task["source_name"],
                    }
                )
                result.update(
                    status="audit_budget_timeout",
                    timedOutAt=result.get("phase"),
                    phase="done",
                    seconds=args.budget,
                )
                save(path, result)
        if (
            not path.exists()
            or json.loads(path.read_text(encoding="utf-8")).get("status") == "running"
        ):
            save(
                path,
                {
                    "key": key,
                    "id": task["id"],
                    "family": task["family"],
                    "name": task["source_name"],
                    "status": "worker_failed",
                    "exitCode": proc.returncode,
                },
            )
        return json.loads(path.read_text(encoding="utf-8"))

    results = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for future in as_completed([pool.submit(check, task) for task in tasks]):
            result = future.result()
            results.append(result)
            print(
                json.dumps(
                    {
                        "completed": len(results),
                        "total": len(tasks),
                        "key": result["key"],
                        "status": result["status"],
                    }
                ),
                flush=True,
            )
    summary = {
        "sourceCount": len(tasks),
        "workers": args.workers,
        "budgetSeconds": args.budget,
        "networkMode": "direct" if args.no_proxy else "source-configured",
        "tocPageLimit": 2,
        "contentPageLimit": 2,
        "counts": dict(Counter(r["status"] for r in results)),
        "results": sorted(results, key=lambda r: (r["family"], r["id"])),
    }
    save(out / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}), flush=True)


if __name__ == "__main__":
    main()
