# -*- coding: utf-8 -*-
"""Legado JS 文件工具（MD3 JsExtensions 文件操作契约）。

契约来源（只读参考 `legado-with-MD3-main`）：
- ``getFile(path)``：相对 externalCache 拼路径（``/`` 开头按根拼），越界
  抛 SecurityException；
- ``cacheFile(url[, saveTime])``：CacheManager(md5Encode16(url)) 存路径 +
  TTL，命中读文件，未命中 downloadFile 后回填；
- ``downloadFile(url)``：下载到缓存根 ``md5Encode16(url).<type>``，返回
  相对路径（缓存根以下部分）；type 取 URL options 或后缀；
- ``readFile/readTxtFile/deleteFile/getTxtInFolder/un*File/
  getZip|Rar|7zString|ByteArrayContent``：同 MD3 语义（getTxtInFolder
  读完删除文件夹、归档内容按内部路径精确匹配、来源可为 URL 或 hex 串）。

沙箱：Viewer 无 Android externalCache，单一沙箱根映射到
``DATA_DIR/legado_files``，下载/缓存/解压/读写全部位于其下，
越界路径显式拒绝。
"""
from __future__ import annotations

import hashlib
import io
import shutil
import zipfile
from pathlib import Path

from ..core.config import DATA_DIR

FILES_ROOT = DATA_DIR / "legado_files"

try:  # 7z 支持（py7zr 为可选依赖，未安装显式报错）
    import py7zr  # type: ignore

    _PY7ZR_AVAILABLE = True
except Exception:  # noqa: BLE001
    _PY7ZR_AVAILABLE = False

try:  # RAR 支持（rarfile 依赖外部 unrar/unar/bsdtar 可执行文件）
    import rarfile  # type: ignore

    _RARFILE_AVAILABLE = True
except Exception:  # noqa: BLE001
    _RARFILE_AVAILABLE = False

_PY7ZR_HINT = "7z 解压需要 py7zr：请在 backend 环境安装 uv pip install py7zr"
_RAR_HINT = (
    "RAR 解压需要 rarfile 与外部 unrar 工具（unrar/unar/bsdtar 之一）："
    "请安装 rarfile 并将 unrar 加入 PATH"
)


def md5_16(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[8:-8]


def resolve_file_path(path: str) -> Path:
    """MD3 getFile 语义：路径规范化后必须仍位于沙箱根内。"""
    base = FILES_ROOT.resolve()
    text = str(path or "")
    if not text:
        raise ValueError("文件路径为空")
    candidate = (base / text.lstrip("/\\")).resolve() \
        if text.startswith(("/", "\\")) else (base / text).resolve()
    if not candidate.is_relative_to(base):
        raise ValueError(f"非法路径（越界）：{path}")
    return candidate


def _decode_text(raw: bytes, charset: str | None = None) -> str:
    # EncodingDetect 近似：显式 charset > UTF-8 严格 > GB18030 > 替换解码
    if charset:
        try:
            return raw.decode(charset)
        except (LookupError, UnicodeError):
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        try:
            return raw.decode("gb18030")
        except UnicodeError:
            return raw.decode("utf-8", "replace")


def read_bytes_resolved(path: str) -> bytes | None:
    target = resolve_file_path(path)
    if not target.exists() or not target.is_file():
        return None
    return target.read_bytes()


def delete_path(path: str) -> bool:
    target = resolve_file_path(path)
    if not target.exists():
        return False
    if target.is_dir():
        shutil.rmtree(target, ignore_errors=True)
        return True
    target.unlink(missing_ok=True)
    return True


def get_txt_in_folder(path: str) -> str:
    """MD3 语义：拼接文件夹内文本（换行连接）后**删除该文件夹**。"""
    if not path:
        return ""
    folder = resolve_file_path(path)
    if not folder.is_dir():
        return ""
    parts: list[str] = []
    for item in sorted(folder.iterdir()):
        if item.is_file():
            parts.append(_decode_text(item.read_bytes()))
    shutil.rmtree(folder, ignore_errors=True)
    return "\n".join(parts)


# ------------------------------------------------------------- 下载/缓存
def url_suffix(url: str) -> str:
    tail = str(url).split("?")[0].split("#")[0].rsplit(".", 1)
    if len(tail) == 2 and 0 < len(tail[1]) <= 8:
        return tail[1].lower()
    return "cache"


def fetch_url_bytes(bridge, url: str) -> bytes:
    """AnalyzeUrl 全语义下载（cookie/限速/charset/proxy），hex 往返取字节。"""
    from .analyze_url import AnalyzeUrl
    from .net import fetch_sync_ex

    aurl = AnalyzeUrl(
        bridge._expand_js_url(url),                     # noqa: SLF001
        base_url=bridge.base_url or url.split(",")[0],  # noqa: SLF001
        source=bridge._owner_source(),                  # noqa: SLF001
    )
    spec = aurl.spec()
    resp = fetch_sync_ex(
        spec.url,
        method=spec.method,
        headers=spec.headers,
        body=spec.body,
        charset=spec.charset,
        timeout=30.0,
        retries=spec.retry,
        cookie_jar=spec.cookie_jar,
        proxy=spec.proxy,
        rate_key=spec.source_key or None,
        rate=spec.concurrent_rate,
        resp_type="hex",
    )
    return bytes.fromhex(resp.body or "")


def content_bytes(bridge, url: str) -> bytes:
    """MD3：归档内容来源可为 URL 或十六进制字符串。"""
    text = str(url or "")
    if text.startswith(("http://", "https://")):
        return fetch_url_bytes(bridge, text)
    try:
        return bytes.fromhex(text)
    except ValueError as exc:
        raise ValueError(
            f"归档内容来源既非 URL 也非十六进制串：{text[:64]}") from exc


def download_file(bridge, url: str) -> str:
    """MD3 downloadFile：沙箱根下 md5_16(url).<type>，返回相对路径。"""
    raw = fetch_url_bytes(bridge, url)
    FILES_ROOT.mkdir(parents=True, exist_ok=True)
    suffix = url_suffix(url)
    name = f"{md5_16(url)}.{suffix}"
    (FILES_ROOT / name).write_bytes(raw)
    return name


def cache_file(bridge, url: str, save_time: int = 0) -> str:
    """MD3 cacheFile：CacheManager(md5_16(url), TTL) 存相对路径。"""
    from .source_state import cache_get, cache_put

    key = f"cacheFile_{md5_16(url)}"
    cached = cache_get(key)
    if cached:
        target = FILES_ROOT / str(cached)
        if target.exists():
            return _decode_text(target.read_bytes())
    name = download_file(bridge, url)
    cache_put(key, name, int(save_time or 0))
    return _decode_text((FILES_ROOT / name).read_bytes())


def download_file_hex(bridge, content: str, url: str) -> str:
    """MD3 旧版 downloadFile(content, url)：hex 字符串落文件。"""
    from .analyze_url import AnalyzeUrl

    spec = AnalyzeUrl(str(url or "")).spec()
    if not spec.type:
        return ""
    raw = bytes.fromhex(str(content or "")) if str(content or "") else b""
    FILES_ROOT.mkdir(parents=True, exist_ok=True)
    name = f"{md5_16(url)}.{spec.type}"
    (FILES_ROOT / name).write_bytes(raw)
    return name


# ------------------------------------------------------------- 归档内容
def _entry_bytes_zip(data: bytes, path: str) -> bytes | None:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            if name == path:
                return zf.read(name)
    return None


def _entry_bytes_7z(data: bytes, path: str) -> bytes | None:
    if not _PY7ZR_AVAILABLE:
        raise RuntimeError(_PY7ZR_HINT)
    with py7zr.SevenZipFile(io.BytesIO(data)) as zf:
        if path not in zf.getnames():
            return None
        extracted = zf.read([path])
        blob = extracted.get(path)
        return None if blob is None else bytes(blob)


def _entry_bytes_rar(data: bytes, path: str) -> bytes | None:
    if not _RARFILE_AVAILABLE:
        raise RuntimeError(_RAR_HINT)
    try:
        with rarfile.RarFile(io.BytesIO(data)) as rf:
            return rf.read(path)
    except rarfile.RarCannotExec as exc:  # 外部 unrar 缺失
        raise RuntimeError(_RAR_HINT) from exc
    except (KeyError, rarfile.BadRarFile, EOFError):
        return None


def archive_entry_bytes(bridge, url: str, path: str, kind: str) -> bytes | None:
    data = content_bytes(bridge, url)
    if kind == "zip":
        return _entry_bytes_zip(data, path)
    if kind == "rar":
        return _entry_bytes_rar(data, path)
    if kind == "7z":
        return _entry_bytes_7z(data, path)
    raise ValueError(f"未知归档类型：{kind}")


def un_archive_file(zip_path: str, kind: str) -> str:
    """MD3 unArchiveFile：解压到沙箱根下 extracted/md5_16(name) 并返回
    相对路径（与 MD3 返回值结构一致：``TEMP_FOLDER_NAME/md5``）。"""
    if not zip_path:
        return ""
    source = resolve_file_path(zip_path)
    if not source.exists():
        return ""
    dest = FILES_ROOT / "extracted" / md5_16(source.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = source.read_bytes()
    if kind == "zip":
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            _safe_extract_zip(zf, dest)
    elif kind == "7z":
        if not _PY7ZR_AVAILABLE:
            raise RuntimeError(_PY7ZR_HINT)
        with py7zr.SevenZipFile(io.BytesIO(data)) as zf:
            zf.extractall(dest)
    elif kind == "rar":
        if not _RARFILE_AVAILABLE:
            raise RuntimeError(_RAR_HINT)
        try:
            with rarfile.RarFile(io.BytesIO(data)) as rf:
                rf.extractall(dest)
        except rarfile.RarCannotExec as exc:
            raise RuntimeError(_RAR_HINT) from exc
    else:
        raise ValueError(f"未知归档类型：{kind}")
    return f"extracted/{md5_16(source.name)}"


def _safe_extract_zip(zf: zipfile.ZipFile, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    base = str(dest.resolve())
    for info in zf.infolist():
        target = (dest / info.filename).resolve()
        if not str(target).startswith(base):
            raise ValueError(f"压缩包内非法路径：{info.filename}")
    zf.extractall(dest)
