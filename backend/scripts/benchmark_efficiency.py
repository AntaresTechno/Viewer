"""Controlled local comparison against 3b64860; no real sources or production DB."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sqlite3
import subprocess
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aY9sAAAAASUVORK5CYII="
)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        self.connections = 0
        super().__init__(("127.0.0.1", 0), Handler)

    def get_request(self):
        pair = super().get_request()
        self.connections += 1
        return pair


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(PIXEL)))
        self.end_headers()
        self.wfile.write(PIXEL)


def baseline_image_cache():
    code = subprocess.check_output(
        ["git", "show", "3b64860:backend/app/services/image_cache.py"],
        cwd=ROOT.parent,
        text=True,
        encoding="utf-8",
    )
    module = types.ModuleType("app.services._benchmark_baseline")
    module.__package__ = "app.services"
    module.__file__ = str(ROOT / "app/services/image_cache.py")
    exec(compile(code, module.__file__, "exec"), module.__dict__)
    return module


async def search_measure():
    from types import SimpleNamespace

    from app.services import background, search

    rows = [
        {
            "raw": json.dumps({"delay": delay}),
            "engine": "legado",
            "url": str(i),
            "name": str(i),
        }
        for i, delay in enumerate((0.25, 0.015, 0.08, 0.15))
    ]

    async def find(source, key, page):
        await asyncio.sleep(source["delay"])
        return [{"name": "result"}]

    started = time.perf_counter()
    await asyncio.gather(*(find(json.loads(row["raw"]), "key", 1) for row in rows))
    original = (time.perf_counter() - started) * 1000
    first = None
    started = time.perf_counter()
    async for event, _ in search.events(
        rows, {"sourceCount": 4}, "key", 1, lambda _: SimpleNamespace(search_book=find)
    ):
        if event == "source" and first is None:
            first = (time.perf_counter() - started) * 1000
    await background.shutdown()
    background.start()
    return {
        "baseline_first_result_ms": round(original, 2),
        "current_first_result_ms": round(first, 2),
    }


async def image_measure(module, directory):
    from app.services import background, image_cache

    module.CACHE_DIR = directory
    scans = 0
    original_scan = module._evict_locked

    def scan():
        nonlocal scans
        scans += 1
        # Fixed filesystem scanning cost makes batching comparable across hosts.
        time.sleep(0.005)
        original_scan()

    server = Server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    urls = [f"http://127.0.0.1:{server.server_port}/{i}.png" for i in range(24)]
    lag = []
    stop = False

    async def ticker():
        target = asyncio.get_running_loop().time()
        while not stop:
            target += 0.002
            await asyncio.sleep(max(0, target - asyncio.get_running_loop().time()))
            lag.append(max(0, asyncio.get_running_loop().time() - target) * 1000)

    timer = asyncio.create_task(ticker())
    await asyncio.sleep(0)
    original_read = Path.read_bytes

    def read(path):
        if path.is_relative_to(directory):
            time.sleep(0.004)  # fixed disk read cost; not a real disk benchmark
        return original_read(path)

    try:
        with (
            patch.object(module, "_evict_locked", scan),
            patch.object(Path, "read_bytes", read),
        ):
            started = time.perf_counter()
            # Parallel bursts represent covers appearing together.
            await asyncio.gather(*(module.get_image(url) for url in urls))
            cold = (time.perf_counter() - started) * 1000
            await asyncio.gather(
                *(module.get_image(url.replace(".png", "-second.png")) for url in urls)
            )
            await asyncio.gather(*(module.get_image(url) for url in urls))
            if module is image_cache:
                state = image_cache._state()
                if state.eviction:
                    await state.eviction
            await asyncio.sleep(0.01)
        return {
            "connections": server.connections,
            "eviction_scans": scans,
            "max_loop_lag_ms": round(max(lag, default=0), 2),
            "cold_burst_ms": round(cold, 2),
        }
    finally:
        stop = True
        await timer
        if module is image_cache:
            await background.shutdown()
            await image_cache.close_clients()
            background.start()
        await asyncio.to_thread(server.shutdown)
        server.server_close()


def shelf_measure():
    with sqlite3.connect(":memory:") as connection:
        connection.execute(
            "CREATE TABLE chapters (source TEXT, book TEXT, idx INTEGER)"
        )
        connection.executemany(
            "INSERT INTO chapters VALUES (?,?,?)",
            (
                ("s", f"b{book}", chapter)
                for book in range(500)
                for chapter in range(40)
            ),
        )
        full = connection.execute(
            "SELECT source,book,count(*) FROM chapters GROUP BY source,book"
        ).fetchall()
        scoped = connection.execute(
            "SELECT source,book,count(*) FROM chapters WHERE (source,book) IN "
            "((?,?),(?,?),(?,?),(?,?),(?,?)) GROUP BY source,book",
            tuple(value for book in range(5) for value in ("s", f"b{book}")),
        ).fetchall()
        return {
            "database_chapters": 20000,
            "shelf_books": 5,
            "baseline_groups_returned": len(full),
            "current_groups_returned": len(scoped),
            "note": "No index added; groups returned are not a claim about physical rows scanned.",
        }


async def measure():
    from app.services import background, image_cache

    background.start()
    with TemporaryDirectory(prefix="viewer-benchmark-") as temporary:
        return {
            "baseline": "3b64860",
            "load": {
                "covers_per_burst": 24,
                "cold_bursts": 2,
                "read_delay_ms": 4,
                "scan_delay_ms": 5,
                "search_delays_ms": [250, 15, 80, 150],
            },
            "search": await search_measure(),
            "images": {
                "baseline": await image_measure(
                    baseline_image_cache(), Path(temporary) / "before"
                ),
                "current": await image_measure(image_cache, Path(temporary) / "after"),
            },
            "shelf": shelf_measure(),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = asyncio.run(measure())
    result["platform"] = sys.platform
    result["python"] = sys.version.split()[0]
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
