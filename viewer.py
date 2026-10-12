"""Cross-platform launcher. Uses only the Python standard library until sync completes."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
CACHE = ROOT / ".cache"
PYTHON = BACKEND / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PNPM_VERSION = "11.24.0"


def command(args, *, cwd=ROOT, capture=False, timeout=None):
    args = [str(arg) for arg in args]
    executable = shutil.which(args[0])
    if executable:
        args[0] = executable
    if os.name == "nt" and args[0].lower().endswith((".cmd", ".bat")):
        args = [
            os.environ.get("COMSPEC", "cmd.exe"),
            "/d",
            "/s",
            "/c",
            subprocess.list2cmdline(args),
        ]
    result = subprocess.run(
        args, cwd=cwd, check=True, text=True, capture_output=capture, timeout=timeout
    )
    return result.stdout.strip() if capture else ""


def fingerprint(paths):
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(str(path.relative_to(ROOT)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def read_state(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temporary.replace(path)


def marker_applies(marker):
    """Evaluate the comparison/boolean grammar used by our universal locks."""
    values = {
        "sys_platform": sys.platform,
        "platform_python_implementation": platform.python_implementation(),
    }

    def evaluate(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name) and node.id in values:
            return values[node.id]
        if isinstance(node, ast.BoolOp):
            terms = [evaluate(term) for term in node.values]
            return all(terms) if isinstance(node.op, ast.And) else any(terms)
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            left, right = evaluate(node.left), evaluate(node.comparators[0])
            if isinstance(node.ops[0], ast.Eq):
                return left == right
            if isinstance(node.ops[0], ast.NotEq):
                return left != right
        raise ValueError(f"Unsupported lock marker: {marker}")

    return bool(evaluate(ast.parse(marker, mode="eval").body))


def locked_versions(path):
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(
            r"^([A-Za-z0-9_.-]+)==([^ ;\\]+)(?:\s*;\s*(.*?))?\s*\\?$", line
        )
        if match and (not match[3] or marker_applies(match[3].rstrip(" \\"))):
            result[re.sub(r"[-_.]+", "-", match[1]).lower()] = match[2]
    return result


def backend_complete(lock):
    if not PYTHON.is_file():
        return False
    try:
        code = (
            "import importlib.metadata as m,json,sys; "
            "print(json.dumps({'python':list(sys.version_info[:2]),'packages':"
            "{d.metadata['Name'].lower().replace('_','-'):d.version for d in m.distributions()}}))"
        )
        installed = json.loads(command([PYTHON, "-c", code], capture=True))
        return installed["python"] == [3, 12] and all(
            installed["packages"].get(name) == version
            for name, version in locked_versions(lock).items()
        )
    except (subprocess.SubprocessError, ValueError, OSError):
        return False


def sync_backend(dev=False):
    if not shutil.which("uv"):
        raise RuntimeError("uv is required in PATH")
    state_path = CACHE / "backend-sync.json"
    state = read_state(state_path)
    # Keep an already installed development environment when starting production.
    dev = dev or state.get("profile") == "dev"
    lock = BACKEND / ("requirements-dev.lock.txt" if dev else "requirements.lock.txt")
    stamp = fingerprint(
        [lock, BACKEND / "requirements.txt", BACKEND / "requirements-dev.txt"]
    )
    if state.get("fingerprint") == stamp and backend_complete(lock):
        return
    if not PYTHON.is_file():
        command(["uv", "venv", "--python", "3.12", BACKEND / ".venv"])
    if json.loads(
        command(
            [
                PYTHON,
                "-c",
                "import sys,json;print(json.dumps(list(sys.version_info[:2])))",
            ],
            capture=True,
        )
    ) != [3, 12]:
        raise RuntimeError(
            "backend/.venv must use Python 3.12; recreate that environment before syncing"
        )
    command(["uv", "pip", "sync", "--python", PYTHON, "--require-hashes", lock])
    command(["uv", "pip", "check", "--python", PYTHON])
    if not backend_complete(lock):
        raise RuntimeError("Backend dependency verification failed")
    write_state(
        state_path, {"profile": "dev" if dev else "runtime", "fingerprint": stamp}
    )


def frontend_tools():
    if not shutil.which("node") or not shutil.which("pnpm"):
        raise RuntimeError("Node.js >=22 and pnpm 11.24.0 are required in PATH")
    version = command(["pnpm", "--version"], capture=True)
    if version != PNPM_VERSION:
        raise RuntimeError(f"pnpm {PNPM_VERSION} required; found {version}")
    major = int(command(["node", "--version"], capture=True).lstrip("v").split(".")[0])
    if major < 22:
        raise RuntimeError("Node.js >=22 required")


def sync_frontend():
    frontend_tools()
    paths = [
        FRONTEND / name
        for name in ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", ".npmrc")
    ]
    stamp = fingerprint(paths)
    state_path = CACHE / "frontend-sync.json"
    state = read_state(state_path)
    manifest = FRONTEND / "node_modules/.modules.yaml"
    complete = state.get("files") and all(
        (FRONTEND / file).is_file() for file in state["files"]
    )
    if (
        state.get("fingerprint") == stamp
        and complete
        and manifest.is_file()
        and state.get("modules") == hashlib.sha256(manifest.read_bytes()).hexdigest()
    ):
        return
    command(["pnpm", "install", "--frozen-lockfile", "--force"], cwd=FRONTEND)
    files = [
        path.relative_to(FRONTEND).as_posix()
        for path in (FRONTEND / "node_modules/.pnpm").glob(
            "*/node_modules/**/package.json"
        )
    ]
    packages = read_state(FRONTEND / "package.json")
    files += [
        f"node_modules/{name}/package.json"
        for name in {**packages["dependencies"], **packages["devDependencies"]}
    ]
    if not files or not all((FRONTEND / file).is_file() for file in files):
        raise RuntimeError("Frontend dependency verification failed")
    write_state(
        state_path,
        {
            "fingerprint": stamp,
            "files": files,
            "modules": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        },
    )


def build_fingerprint():
    sources = [
        path
        for folder in ("src", "public")
        for path in (FRONTEND / folder).rglob("*")
        if path.is_file()
    ]
    configs = [
        path
        for path in FRONTEND.iterdir()
        if path.is_file() and path.suffix in (".ts", ".json", ".yaml", ".html")
    ]
    return fingerprint([*sources, *configs, FRONTEND / ".npmrc"])


def build():
    sync_frontend()
    command(["pnpm", "run", "build"], cwd=FRONTEND)
    if not (FRONTEND / "dist/index.html").is_file():
        raise RuntimeError("Build completed without dist/index.html")
    write_state(
        FRONTEND / "dist/.viewer-build.json", {"fingerprint": build_fingerprint()}
    )


def start(dev=False, host="0.0.0.0", port=8000, rebuild=False):
    sync_backend(dev)
    vite = None
    try:
        if dev:
            sync_frontend()
            args = [shutil.which("pnpm"), "run", "dev"]
            if os.name == "nt":
                args = [
                    os.environ.get("COMSPEC", "cmd.exe"),
                    "/d",
                    "/s",
                    "/c",
                    subprocess.list2cmdline(args),
                ]
            env = {**os.environ, "VIEWER_BACKEND_URL": f"http://127.0.0.1:{port}"}
            vite = subprocess.Popen(
                args,
                cwd=FRONTEND,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        else:
            if rebuild or not (FRONTEND / "dist/index.html").is_file():
                build()
            elif (
                read_state(FRONTEND / "dist/.viewer-build.json").get("fingerprint")
                != build_fingerprint()
            ):
                print(
                    "[build] Frontend sources changed; run build.bat / sh build.sh before deploying.",
                    flush=True,
                )
        print(
            f"[start] http://127.0.0.1:{5173 if dev else port}/ (Ctrl+C to stop)",
            flush=True,
        )
        command(
            [
                PYTHON,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                host,
                "--port",
                str(port),
                *(["--reload"] if dev else []),
            ],
            cwd=BACKEND,
        )
    finally:
        if vite is not None and vite.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/pid", str(vite.pid), "/t", "/f"],
                    capture_output=True,
                    check=False,
                )
            else:
                vite.terminate()
            vite.wait(timeout=15)


def environment_settings():
    result = {}
    path = BACKEND / ".env"
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and not line.lstrip().startswith("#"):
                result[key.strip()] = value.strip().strip('"').strip("'")
    return {**result, **os.environ}


def browser_version(browser):
    if os.name != "nt":
        return command([browser, "--version"], capture=True, timeout=10)
    # Chromium on Windows does not reliably implement --version. Read PE
    # metadata instead of launching a browser during a read-only diagnostic.
    import ctypes
    from ctypes import wintypes

    library = ctypes.WinDLL("version", use_last_error=True)
    library.GetFileVersionInfoSizeW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    library.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    library.GetFileVersionInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
    ]
    library.VerQueryValueW.argtypes = [
        wintypes.LPVOID,
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_uint),
    ]
    size = library.GetFileVersionInfoSizeW(str(browser), None)
    if not size:
        return "version metadata unavailable"
    buffer = ctypes.create_string_buffer(size)
    if not library.GetFileVersionInfoW(str(browser), 0, size, buffer):
        return "version metadata unavailable"
    pointer, length = ctypes.c_void_p(), ctypes.c_uint()
    if not library.VerQueryValueW(
        buffer, "\\", ctypes.byref(pointer), ctypes.byref(length)
    ):
        return "version metadata unavailable"
    words = ctypes.cast(pointer, ctypes.POINTER(wintypes.DWORD))
    return ".".join(
        str(value)
        for value in (
            words[2] >> 16,
            words[2] & 65535,
            words[3] >> 16,
            words[3] & 65535,
        )
    )


def doctor(port=8000):
    """Read-only: no installs, directory creation, browser downloads or DB access."""
    report = {
        "platform": f"{platform.system()} {platform.machine()}",
        "tools": {},
        "paths": {},
        "ports": {},
    }
    for tool in ("uv", "node", "pnpm"):
        try:
            report["tools"][tool] = command(
                [tool, "--version"], capture=True, timeout=10
            )
        except (OSError, subprocess.SubprocessError) as exc:
            report["tools"][tool] = f"unavailable: {type(exc).__name__}"
    report["tools"]["expected"] = {
        "python": "3.12",
        "node": ">=22",
        "pnpm": PNPM_VERSION,
    }
    for path in (BACKEND / "data", CACHE, FRONTEND / "dist", PYTHON):
        parent = path if path.exists() else next(p for p in path.parents if p.exists())
        report["paths"][str(path.relative_to(ROOT))] = {
            "exists": path.exists(),
            "writable_parent": os.access(parent, os.W_OK),
        }
    for target in (port, 5173):
        with socket.socket() as probe:
            probe.settimeout(0.2)
            report["ports"][str(target)] = (
                "in_use"
                if probe.connect_ex(("127.0.0.1", target)) == 0
                else "available"
            )
    env = environment_settings()
    layouts = {
        ("Windows", "amd64"): ("Win_x64", "chrome-win/chrome.exe"),
        ("Windows", "arm64"): ("Win_Arm64", "chrome-win/chrome.exe"),
        ("Linux", "x86_64"): ("Linux_x64", "chrome-linux/chrome"),
        ("Darwin", "x86_64"): (
            "Mac",
            "chrome-mac/Chromium.app/Contents/MacOS/Chromium",
        ),
        ("Darwin", "arm64"): (
            "Mac_Arm",
            "chrome-mac/Chromium.app/Contents/MacOS/Chromium",
        ),
    }
    folder, relative = layouts.get(
        (platform.system(), platform.machine().lower()), ("unsupported", "")
    )
    browser = (
        Path(env["VIEWER_BROWSER_EXECUTABLE_PATH"]).expanduser()
        if env.get("VIEWER_BROWSER_EXECUTABLE_PATH")
        else None
    )
    if browser is not None and not browser.is_absolute():
        browser = BACKEND / browser
    revision = env.get("VIEWER_BROWSER_REVISION", "")
    cache = BACKEND / "data/chromium" / folder
    if browser is None and cache.is_dir():
        builds = sorted(
            (
                p
                for p in cache.iterdir()
                if p.name.isdecimal() and (not revision or p.name == revision)
            ),
            key=lambda p: int(p.name),
            reverse=True,
        )
        browser = next(
            (
                p / relative
                for p in builds
                if (p / ".complete").is_file() and (p / relative).is_file()
            ),
            None,
        )
    report["chromium"] = {
        "platform": folder,
        "requested_revision": revision or "cached/latest",
        "path": str(browser) if browser else None,
        "exists": bool(browser and browser.is_file()),
    }
    if browser and browser.is_file():
        try:
            report["chromium"]["version"] = browser_version(browser)
        except (OSError, subprocess.SubprocessError) as exc:
            report["chromium"]["version"] = f"unavailable: {type(exc).__name__}"
        if platform.system() == "Linux":
            try:
                report["chromium"]["system_libraries"] = command(
                    ["ldd", browser], capture=True, timeout=10
                )
            except (OSError, subprocess.SubprocessError) as exc:
                report["chromium"]["system_libraries"] = (
                    f"unavailable: {type(exc).__name__}"
                )
    lock = BACKEND / "requirements.lock.txt"
    report["backend_complete"] = backend_complete(lock)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def lock_dependencies():
    """Refresh hashes while retaining the previously validated resolved versions."""
    CACHE.mkdir(exist_ok=True)
    generated = []
    for name in ("requirements", "requirements-dev"):
        target = BACKEND / f"{name}.lock.txt"
        temporary = CACHE / f"{name}.lock.txt"
        command(
            [
                "uv",
                "pip",
                "compile",
                f"backend/{name}.txt",
                "--constraint",
                "backend/requirements-dev.lock.txt",
                "--universal",
                "--python-version",
                "3.12",
                "--generate-hashes",
                "--output-file",
                temporary.relative_to(ROOT),
            ]
        )
        generated.append((temporary, target))
    for temporary, target in generated:
        temporary.replace(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "build", "sync", "doctor", "lock"))
    parser.add_argument("mode", nargs="?", choices=("dev",))
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--rebuild", action="store_true")
    args = parser.parse_args()
    if args.action == "doctor":
        doctor(args.port)
        return
    os.environ.setdefault("UV_CACHE_DIR", str(CACHE / "uv"))
    os.environ.setdefault("UV_PYTHON_INSTALL_DIR", str(CACHE / "uv/python"))
    if args.action == "start":
        start(args.mode == "dev", args.host, args.port, args.rebuild)
    elif args.action == "build":
        sync_backend()
        build()
    elif args.action == "sync":
        sync_backend(args.mode == "dev")
        sync_frontend()
    else:
        lock_dependencies()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"[error] {error}", file=sys.stderr)
        raise SystemExit(1) from None
