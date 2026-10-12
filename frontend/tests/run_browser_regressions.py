"""Start an isolated frontend server and run fixture UI checks in a chosen engine."""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--browser",
        choices=("chromium", "firefox", "webkit", "chrome", "msedge"),
        default="chromium",
    )
    parser.add_argument("--device", choices=("Pixel 5", "iPhone 13"))
    args = parser.parse_args()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    from stream_fixture import start

    command = [
        shutil.which("pnpm"),
        "run",
        "dev",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--strictPort",
    ]
    if command[0] is None:
        raise RuntimeError("pnpm is required")
    if os.name == "nt":
        command = [
            os.environ.get("COMSPEC", "cmd.exe"),
            "/d",
            "/s",
            "/c",
            subprocess.list2cmdline(command),
        ]
    fixture = start()
    output = (
        ROOT
        / "frontend/.tmp-ui-regressions"
        / (args.browser + "-" + (args.device or "desktop").replace(" ", "-"))
    )
    env = {
        **os.environ,
        "UI_BASE_URL": f"http://127.0.0.1:{port}",
        "UI_BROWSER": args.browser
        if args.browser not in ("chrome", "msedge")
        else "chromium",
        "UI_BROWSER_CHANNEL": args.browser
        if args.browser in ("chrome", "msedge")
        else "",
        "UI_DEVICE": args.device or "",
        "UI_STREAM_FIXTURE": "1",
        "UI_OUTPUT": str(output),
    }
    output.mkdir(parents=True, exist_ok=True)
    with (output / "vite.log").open("w", encoding="utf-8") as log:
        server = subprocess.Popen(
            command,
            cwd=ROOT / "frontend",
            stdout=log,
            stderr=subprocess.STDOUT,
            env={
                **os.environ,
                "VIEWER_BACKEND_URL": f"http://127.0.0.1:{fixture.server_port}",
            },
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            deadline = time.monotonic() + 45
            while True:
                if server.poll() is not None:
                    raise RuntimeError(
                        "Vite exited; see frontend/.tmp-ui-regressions/vite.log"
                    )
                try:
                    with urlopen(env["UI_BASE_URL"], timeout=1) as response:
                        if response.status == 200:
                            break
                except (OSError, URLError):
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Vite startup timed out") from None
                    time.sleep(0.1)
            result = subprocess.run(
                [sys.executable, ROOT / "frontend/tests/ui_regressions.py"],
                env=env,
                check=False,
                timeout=240,
            )
            return result.returncode
        finally:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/pid", str(server.pid), "/t", "/f"],
                    capture_output=True,
                    check=False,
                )
            else:
                server.terminate()
            server.wait(timeout=15)
            fixture.shutdown()
            fixture.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
