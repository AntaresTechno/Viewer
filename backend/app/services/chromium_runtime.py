"""Download and cache standalone open-source Chromium snapshots on first launch."""

from __future__ import annotations

import logging
import os
import platform
import re
import stat
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import httpx

from ..core.config import DATA_DIR, settings

log = logging.getLogger(__name__)
_INSTALL_LOCK = threading.Lock()


class ChromiumInstallError(ValueError):
    pass


def snapshot_platform() -> tuple[str, str, str]:
    system, machine = platform.system(), platform.machine().lower()
    if system == "Windows" and machine in ("amd64", "x86_64", "arm64", "aarch64"):
        folder = "Win_Arm64" if machine in ("arm64", "aarch64") else "Win_x64"
        return folder, "chrome-win.zip", "chrome-win/chrome.exe"
    if system == "Darwin" and machine in ("x86_64", "arm64", "aarch64"):
        folder = "Mac_Arm" if machine in ("arm64", "aarch64") else "Mac"
        return (
            folder,
            "chrome-mac.zip",
            "chrome-mac/Chromium.app/Contents/MacOS/Chromium",
        )
    if system == "Linux" and machine in ("x86_64", "amd64"):
        return "Linux_x64", "chrome-linux.zip", "chrome-linux/chrome"
    raise ChromiumInstallError(
        "此平台没有可自动下载的 Chromium 构建，请配置 VIEWER_BROWSER_EXECUTABLE_PATH"
    )


def _extract(archive: Path, destination: Path):
    with zipfile.ZipFile(archive) as package:
        root = destination.resolve()
        links = []
        for entry in package.infolist():
            target = (root / entry.filename).resolve()
            if not target.is_relative_to(root):
                raise ChromiumInstallError("Chromium 压缩包含有非法路径")
            if stat.S_ISLNK(entry.external_attr >> 16):
                links.append((target, package.read(entry).decode("utf-8")))
                continue
            package.extract(entry, root)
            # ZipFile does not restore executable bits on Linux/macOS.
            mode = (entry.external_attr >> 16) & 0o777
            if os.name != "nt" and mode:
                target.chmod(mode)
        # macOS app bundles include relative framework symlinks.
        for target, link in links:
            resolved = (target.parent / link).resolve()
            if not resolved.is_relative_to(root):
                raise ChromiumInstallError("Chromium 压缩包含有非法符号链接")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(link, target_is_directory=resolved.is_dir())


def chromium_path() -> str:
    """Use an explicit override or a complete cached snapshot, never system Chrome."""
    if settings.browser_executable_path:
        path = Path(settings.browser_executable_path).expanduser()
        if not path.is_file():
            raise ChromiumInstallError(
                "VIEWER_BROWSER_EXECUTABLE_PATH 指向的浏览器不存在"
            )
        return str(path)

    folder, archive_name, executable = snapshot_platform()
    cache = DATA_DIR / "chromium" / folder
    with _INSTALL_LOCK:
        cache.mkdir(parents=True, exist_ok=True)
        pinned = settings.browser_revision
        installed = sorted(
            (
                p
                for p in cache.iterdir()
                if p.is_dir()
                and p.name.isdecimal()
                and (not pinned or p.name == pinned)
            ),
            key=lambda p: int(p.name),
            reverse=True,
        )
        for build in installed:
            if (build / ".complete").is_file() and (build / executable).is_file():
                return str(build / executable)

        deadline = time.monotonic() + settings.browser_download_timeout
        base = settings.browser_download_base_url.rstrip("/")
        log.info("首次启动：正在下载开源 Chromium（%s）", folder)
        try:
            with httpx.Client(
                follow_redirects=True, timeout=httpx.Timeout(30, connect=15)
            ) as client:
                revision = pinned
                if not revision:
                    response = client.get(f"{base}/{folder}/LAST_CHANGE")
                    response.raise_for_status()
                    revision = response.text.strip()
                if not re.fullmatch(r"[0-9]+", revision):
                    raise ChromiumInstallError("Chromium 下载源返回了无效构建编号")
                with tempfile.TemporaryDirectory(
                    prefix=".install-", dir=cache
                ) as temporary:
                    staging = Path(temporary)
                    archive = staging / "chromium.zip"
                    with client.stream(
                        "GET", f"{base}/{folder}/{revision}/{archive_name}"
                    ) as download:
                        download.raise_for_status()
                        total = int(download.headers.get("content-length") or 0)
                        received, progress = 0, 0
                        with archive.open("wb") as output:
                            for chunk in download.iter_bytes(64 * 1024):
                                if time.monotonic() > deadline:
                                    raise ChromiumInstallError(
                                        "Chromium 下载超时，请检查网络后重试"
                                    )
                                output.write(chunk)
                                received += len(chunk)
                                if total and received * 100 // total >= progress + 10:
                                    progress = received * 100 // total
                                    log.info("Chromium 下载进度：%s%%", progress)
                    unpacked = staging / "unpacked"
                    _extract(archive, unpacked)
                    binary = unpacked / executable
                    if not binary.is_file():
                        raise ChromiumInstallError("Chromium 下载包中缺少浏览器程序")
                    if os.name != "nt":
                        binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
                    (unpacked / ".complete").touch()
                    build = cache / revision
                    # Another backend process may have finished the same download.
                    if not (
                        (build / ".complete").is_file()
                        and (build / executable).is_file()
                    ):
                        if build.exists():
                            raise ChromiumInstallError(
                                f"Chromium 缓存不完整，请移走 {build} 后重试"
                            )
                        cache_root = cache.resolve()
                        if not unpacked.resolve().is_relative_to(
                            cache_root
                        ) or not build.resolve().is_relative_to(cache_root):
                            raise ChromiumInstallError("Chromium 缓存路径超出安装目录")
                        for attempt in range(6):
                            try:
                                unpacked.rename(build)
                                break
                            except OSError as exc:
                                if (build / ".complete").is_file() and (
                                    build / executable
                                ).is_file():
                                    break
                                # Antivirus/indexers may briefly deny directory moves.
                                if not isinstance(exc, PermissionError) or attempt == 5:
                                    raise
                                time.sleep(0.05 * 2**attempt)
                    log.info("Chromium 已缓存：%s", build)
                    return str(build / executable)
        except ChromiumInstallError:
            raise
        except (httpx.HTTPError, OSError, zipfile.BadZipFile) as exc:
            raise ChromiumInstallError(
                f"开源 Chromium 下载失败，请检查网络或配置下载镜像后重试：{exc}"
            ) from exc


def normal_user_agent(value: str) -> str:
    """Keep the actual browser's OS/version while using the normal Chrome UA token."""
    return re.sub(r"(?:HeadlessChrome|Chromium)/", "Chrome/", value)
