"""First-launch Chromium installation must be reusable and recover from failures."""

import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from app.core.config import settings
from app.services import chromium_runtime as runtime


def archive_bytes(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return stream.getvalue()


@pytest.fixture
def downloads(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "DATA_DIR", tmp_path)
    monkeypatch.setattr(
        runtime,
        "snapshot_platform",
        lambda: ("Win_x64", "chrome-win.zip", "chrome-win/chrome.exe"),
    )
    monkeypatch.setattr(settings, "browser_executable_path", "")
    monkeypatch.setattr(settings, "browser_revision", "")
    monkeypatch.setattr(settings, "browser_download_timeout", 600)
    monkeypatch.setattr(settings, "browser_download_base_url", "https://chromium.test")
    state = {
        "requests": [],
        "zip": archive_bytes(
            {
                "chrome-win/chrome.exe": b"browser",
                "chrome-win/resources.pak": b"resources",
            }
        ),
    }

    def handle(request):
        state["requests"].append(request.url.path)
        if request.url.path.endswith("LAST_CHANGE"):
            return httpx.Response(200, text="1234567\n")
        return httpx.Response(state.get("status", 200), content=state["zip"])

    client = httpx.Client
    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(
        runtime.httpx, "Client", lambda **kwargs: client(transport=transport, **kwargs)
    )
    return state, tmp_path


def test_first_launch_downloads_once_and_reuses_complete_cache(downloads):
    state, root = downloads
    with ThreadPoolExecutor(max_workers=4) as pool:
        paths = list(pool.map(lambda _: runtime.chromium_path(), range(4)))
    assert len(set(paths)) == 1
    assert paths[0] == str(root / "chromium/Win_x64/1234567/chrome-win/chrome.exe")
    assert state["requests"] == [
        "/Win_x64/LAST_CHANGE",
        "/Win_x64/1234567/chrome-win.zip",
    ]
    assert (
        root / "chromium/Win_x64/1234567/chrome-win/resources.pak"
    ).read_bytes() == b"resources"
    assert runtime.chromium_path() == paths[0]
    assert len(state["requests"]) == 2


def test_transient_cache_publish_lock_does_not_redownload(downloads, monkeypatch):
    state, _root = downloads
    original = Path.rename
    attempts = []

    def locked_once(path, target):
        if path.name == "unpacked":
            attempts.append(target)
            if len(attempts) < 3:
                raise PermissionError("temporary directory lock")
        return original(path, target)

    monkeypatch.setattr(Path, "rename", locked_once)
    assert Path(runtime.chromium_path()).is_file()
    assert len(attempts) >= 3
    assert len(state["requests"]) == 2


def test_permanent_publish_lock_still_fails_and_cleans_staging(downloads, monkeypatch):
    _state, root = downloads
    original = Path.rename

    def locked(path, target):
        if path.name == "unpacked":
            raise PermissionError("permanent directory lock")
        return original(path, target)

    monkeypatch.setattr(Path, "rename", locked)
    with pytest.raises(runtime.ChromiumInstallError, match="permanent directory lock"):
        runtime.chromium_path()
    assert not list(root.rglob(".complete"))
    assert not list(root.rglob(".install-*"))


@pytest.mark.parametrize("failure", ["network", "corrupt", "missing", "traversal"])
def test_failed_download_leaves_no_cache_and_next_launch_retries(downloads, failure):
    state, root = downloads
    good = state["zip"]
    if failure == "network":
        state["status"] = 503
    elif failure == "corrupt":
        state["zip"] = b"not a zip"
    elif failure == "missing":
        state["zip"] = archive_bytes({"chrome-win/resources.pak": b"resources"})
    else:
        state["zip"] = archive_bytes({"../../outside.txt": b"invalid"})
    with pytest.raises(runtime.ChromiumInstallError):
        runtime.chromium_path()
    assert not list(root.rglob(".complete"))
    assert not list(root.rglob(".install-*"))
    assert not (root / "outside.txt").exists()
    state["status"], state["zip"] = 200, good
    assert runtime.chromium_path().endswith("chrome.exe")


def test_download_timeout_is_retryable(downloads, monkeypatch):
    state, root = downloads
    monkeypatch.setattr(settings, "browser_download_timeout", -1)
    with pytest.raises(runtime.ChromiumInstallError, match="下载超时"):
        runtime.chromium_path()
    assert not list(root.rglob(".complete"))


def test_explicit_path_skips_download_and_validates_file(downloads, monkeypatch):
    state, root = downloads
    executable = root / "custom.exe"
    executable.write_bytes(b"custom")
    monkeypatch.setattr(settings, "browser_executable_path", str(executable))
    assert runtime.chromium_path() == str(executable)
    executable.unlink()
    with pytest.raises(runtime.ChromiumInstallError, match="不存在"):
        runtime.chromium_path()
    assert state["requests"] == []


def test_pinned_build_never_uses_other_cached_build(downloads, monkeypatch):
    state, root = downloads
    runtime.chromium_path()
    state["requests"].clear()
    monkeypatch.setattr(settings, "browser_revision", "7654321")
    assert runtime.chromium_path() == str(
        root / "chromium/Win_x64/7654321/chrome-win/chrome.exe"
    )
    assert state["requests"] == ["/Win_x64/7654321/chrome-win.zip"]


def test_missing_pinned_build_errors_without_fallback(downloads, monkeypatch):
    state, _ = downloads
    runtime.chromium_path()
    state["requests"].clear()
    state["status"] = 404
    monkeypatch.setattr(settings, "browser_revision", "7654321")
    with pytest.raises(runtime.ChromiumInstallError, match="404"):
        runtime.chromium_path()
    assert state["requests"] == ["/Win_x64/7654321/chrome-win.zip"]


@pytest.mark.parametrize(
    "system,machine,expected",
    [
        ("Windows", "AMD64", "Win_x64"),
        ("Windows", "ARM64", "Win_Arm64"),
        ("Darwin", "x86_64", "Mac"),
        ("Darwin", "arm64", "Mac_Arm"),
        ("Linux", "x86_64", "Linux_x64"),
    ],
)
def test_platform_matches_official_snapshot_layout(
    monkeypatch, system, machine, expected
):
    monkeypatch.setattr(runtime.platform, "system", lambda: system)
    monkeypatch.setattr(runtime.platform, "machine", lambda: machine)
    assert runtime.snapshot_platform()[0] == expected


def test_unsupported_platform_requires_override(monkeypatch):
    monkeypatch.setattr(runtime.platform, "system", lambda: "Linux")
    monkeypatch.setattr(runtime.platform, "machine", lambda: "aarch64")
    with pytest.raises(runtime.ChromiumInstallError, match="此平台"):
        runtime.snapshot_platform()


def test_normal_ua_preserves_os_and_actual_browser_version():
    original = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/153.0.8010.12 Safari/537.36"
    expected = original.replace("HeadlessChrome/", "Chrome/")
    assert runtime.normal_user_agent(original) == expected
    assert runtime.normal_user_agent(expected) == expected
