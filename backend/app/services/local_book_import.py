"""Import local TXT/EPUB books into the existing chapter cache and shelf."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import io
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from urllib.parse import unquote

from bs4 import BeautifulSoup, NavigableString
from fastapi import HTTPException
from lxml import etree
from sqlalchemy import delete, select

from ..models import BookAsset, BookChapter, BookChapterContent, BookRef, ShelfItem

MAX_FILE_SIZE = 50 * 1024 * 1024
_locks: dict[int, asyncio.Lock] = {}
_IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/avif"}


class LocalBookError(ValueError):
    pass


def is_local(value: str) -> bool:
    return value.startswith("local://")


def check_local_access(current, *values: str) -> None:
    user, _ = current
    prefix = f"local://{user.id}"
    for value in values:
        if is_local(value) and value != prefix and not value.startswith(prefix + "/"):
            raise HTTPException(404, "本地书籍不存在")


@dataclass
class ParsedBook:
    name: str
    author: str = ""
    intro: str = ""
    chapters: list[tuple[str, str]] = field(default_factory=list)
    cover: tuple[bytes, str] | None = None


def _txt(data: bytes, name: str) -> ParsedBook:
    encodings = (
        ["utf-16"]
        if data.startswith((b"\xff\xfe", b"\xfe\xff"))
        else ["utf-8-sig", "gb18030"]
    )
    for encoding in encodings:
        try:
            text = (
                data.decode(encoding).replace("\r\n", "\n").replace("\r", "\n").strip()
            )
            break
        except UnicodeError:
            continue
    else:
        raise LocalBookError("无法识别 TXT 编码，请另存为 UTF-8 后重试")
    if not text or "\x00" in text:
        raise LocalBookError("TXT 文件为空或不是有效的文本")
    headings = list(
        re.finditer(
            r"(?m)^[ \t]*(?:第[零〇一二三四五六七八九十百千万两\d]+[章回节卷部篇][^\n]{0,80}|chapter[ \t]+\d+[^\n]{0,80}|序章|序言|前言|楔子|尾声|后记)[ \t]*$",
            text,
            re.I,
        )
    )
    chunks = []
    if headings:
        if text[: headings[0].start()].strip():
            chunks.append(("前言", text[: headings[0].start()]))
        for index, match in enumerate(headings):
            end = (
                headings[index + 1].start() if index + 1 < len(headings) else len(text)
            )
            chunks.append(
                (
                    match.group().strip(),
                    text[match.end() : end].strip() or match.group().strip(),
                )
            )
    else:
        # 没有章节标题时按段落分段，避免把大文件整本塞进一次正文响应。
        current = []
        size = 0
        for paragraph in text.split("\n"):
            if size >= 12000 and current:
                chunks.append((f"第 {len(chunks) + 1} 部分", "\n".join(current)))
                current, size = [], 0
            # 单个超长段落也要分段。
            for offset in range(0, max(1, len(paragraph)), 12000):
                if size >= 12000 and current:
                    chunks.append((f"第 {len(chunks) + 1} 部分", "\n".join(current)))
                    current, size = [], 0
                part = paragraph[offset : offset + 12000]
                current.append(part)
                size += len(part) + 1
        if current:
            chunks.append(
                (
                    "正文" if not chunks else f"第 {len(chunks) + 1} 部分",
                    "\n".join(current),
                )
            )
    return ParsedBook(
        name=name,
        chapters=[(title, html.escape(content.strip())) for title, content in chunks],
    )


def _xml(data: bytes):
    if b"<!DOCTYPE" in data.upper():
        raise LocalBookError("EPUB 描述文件包含不支持的 DTD")
    return etree.fromstring(
        data, parser=etree.XMLParser(resolve_entities=False, no_network=True)
    )


def _epub(data: bytes, filename: str) -> ParsedBook:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if (
            len(entries) > 5000
            or sum(entry.file_size for entry in entries) > 150 * 1024 * 1024
        ):
            raise LocalBookError("EPUB 解压后过大")
        sizes = {entry.filename: entry.file_size for entry in entries}

        def read(path: str) -> bytes:
            if path not in sizes or sizes[path] > 20 * 1024 * 1024:
                raise LocalBookError("EPUB 引用的文件缺失或过大")
            return archive.read(path)

        container = _xml(read("META-INF/container.xml"))
        roots = container.xpath("//*[local-name()='rootfile']/@full-path")
        if not roots:
            raise LocalBookError("EPUB 缺少书籍描述文件")
        package_path = roots[0]
        package = _xml(read(package_path))
        base = posixpath.dirname(package_path)

        def resolve(directory: str, href: str) -> str:
            path = posixpath.normpath(
                posixpath.join(directory, unquote(href.split("#", 1)[0]))
            )
            if path.startswith(("../", "/")) or ":" in path:
                raise LocalBookError("EPUB 包含无效的内部文件地址")
            return path

        def metadata(key: str) -> str:
            return " ".join(
                package.xpath(
                    f"//*[local-name()='metadata']/*[local-name()='{key}']/text()"
                )
            ).strip()

        book = ParsedBook(
            name=metadata("title") or filename,
            author=metadata("creator"),
            intro=BeautifulSoup(metadata("description"), "html.parser").get_text(
                " ", strip=True
            ),
        )
        manifest = {
            item.get("id"): item
            for item in package.xpath(
                "//*[local-name()='manifest']/*[local-name()='item']"
            )
        }

        def image(path: str, mime: str) -> tuple[bytes, str] | None:
            if mime not in _IMAGE_TYPES or sizes.get(path, 0) > 5 * 1024 * 1024:
                return None
            return read(path), mime

        cover_ids = package.xpath("//*[local-name()='meta'][@name='cover']/@content")
        images = {}
        for item_id, item in manifest.items():
            mime = item.get("media-type", "")
            if mime in _IMAGE_TYPES:
                path = resolve(base, item.get("href", ""))
                images[path] = mime
                if (
                    "cover-image" in item.get("properties", "").split()
                    or item_id in cover_ids
                ):
                    book.cover = image(path, mime)

        # 阅读器按换行渲染段落。只输出转义文本和安全的包内图片，不执行 EPUB 的 HTML/JS。
        for ref in package.xpath("//*[local-name()='spine']/*[local-name()='itemref']"):
            if ref.get("linear") == "no":
                continue
            item = manifest.get(ref.get("idref"))
            if item is None:
                raise LocalBookError("EPUB 阅读顺序引用了不存在的章节")
            if item.get("media-type") not in ("application/xhtml+xml", "text/html"):
                continue
            path = resolve(base, item.get("href", ""))
            soup = BeautifulSoup(read(path), "lxml")
            title_node = soup.find(["h1", "h2", "h3"]) or soup.title
            title = (
                title_node.get_text(" ", strip=True)
                if title_node
                else f"第 {len(book.chapters) + 1} 章"
            )
            for tag in soup.find_all(
                ["script", "style", "iframe", "object", "noscript"]
            ):
                tag.decompose()
            body = soup.body or soup
            output = []
            paragraph = []
            blocks = {
                "p",
                "div",
                "section",
                "article",
                "h1",
                "h2",
                "h3",
                "h4",
                "h5",
                "h6",
                "li",
                "blockquote",
                "pre",
                "tr",
            }

            def flush(paragraph=paragraph, output=output):
                value = "".join(paragraph).strip()
                if value:
                    output.append(value)
                paragraph.clear()

            def visit(
                node,
                paragraph=paragraph,
                output=output,
                path=path,
                blocks=blocks,
                flush=flush,
            ):
                if isinstance(node, NavigableString):
                    paragraph.append(html.escape(re.sub(r"\s+", " ", str(node))))
                    return
                if node.name == "br":
                    flush()
                elif node.name == "img":
                    src = node.get("src", "")
                    if not src or re.match(r"(?:[a-z]+:|//)", src, re.I):
                        return
                    image_path = resolve(posixpath.dirname(path), src)
                    picture = image(image_path, images.get(image_path, ""))
                    if picture:
                        flush()
                        blob, mime = picture
                        output.append(
                            f'<img src="data:{mime};base64,{base64.b64encode(blob).decode()}" alt="">'
                        )
                else:
                    if node.name in blocks:
                        flush()
                    for child in node.children:
                        visit(child)
                    if node.name in blocks:
                        flush()

            visit(body)
            flush()
            if output:
                book.chapters.append(
                    (title or f"第 {len(book.chapters) + 1} 章", "\n".join(output))
                )
        if not book.chapters:
            raise LocalBookError("EPUB 中没有可阅读的章节")
        return book


def parse_local_book(data: bytes, filename: str) -> ParsedBook:
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    if not data:
        raise LocalBookError("文件为空")
    if len(data) > MAX_FILE_SIZE:
        raise LocalBookError("单个文件不能超过 50 MB")
    suffix = name.rsplit(".", 1)[-1].lower()
    title = name.rsplit(".", 1)[0].strip() or "未命名书籍"
    if suffix == "txt":
        return _txt(data, title)
    if suffix == "epub":
        try:
            return _epub(data, title)
        except LocalBookError:
            raise
        except (
            zipfile.BadZipFile,
            KeyError,
            etree.XMLSyntaxError,
            RuntimeError,
            ValueError,
        ) as exc:
            raise LocalBookError("EPUB 文件损坏、加密或缺少必要文件") from exc
    raise LocalBookError("请选择 TXT 或 EPUB 文件")


async def import_local_book(db, user_id: int, data: bytes, filename: str) -> dict:
    book = await asyncio.to_thread(parse_local_book, data, filename)
    source_url = f"local://{user_id}"
    book_url = source_url + "/" + hashlib.sha256(data).hexdigest()
    async with _locks.setdefault(user_id, asyncio.Lock()):
        ref = await db.scalar(
            select(BookRef).where(
                BookRef.source_url == source_url, BookRef.book_url == book_url
            )
        )
        existed = ref is not None
        if ref is None:
            ref = BookRef(
                source_url=source_url,
                book_url=book_url,
                name=book.name[:256],
                author=book.author[:128],
                intro=book.intro,
                kind=filename.rsplit(".", 1)[-1].upper(),
                toc_url=book_url,
                last_chapter=book.chapters[-1][0][:256],
            )
            db.add(ref)
        if book.cover:
            asset_url = book_url + "/cover"
            asset = await db.scalar(select(BookAsset).where(BookAsset.url == asset_url))
            if asset is None:
                db.add(
                    BookAsset(
                        url=asset_url,
                        kind="cover",
                        blob=book.cover[0],
                        mime=book.cover[1],
                    )
                )
            ref.cover_url = asset_url
        # 同一文件使用稳定地址；重导入恢复缓存，不新增重复书籍，也不清除阅读进度。
        for model in (BookChapter, BookChapterContent):
            await db.execute(
                delete(model).where(
                    model.source_url == source_url, model.book_url == book_url
                )
            )
        for index, (title, content) in enumerate(book.chapters):
            url = book_url + f"/chapter/{index}"
            db.add(
                BookChapter(
                    source_url=source_url,
                    book_url=book_url,
                    idx=index,
                    title=title[:256],
                    url=url,
                    base_url=book_url,
                )
            )
            db.add(
                BookChapterContent(
                    source_url=source_url,
                    book_url=book_url,
                    title=title[:256],
                    url=url,
                    content=content,
                )
            )
        shelf = await db.scalar(
            select(ShelfItem).where(
                ShelfItem.user_id == user_id, ShelfItem.book_url == book_url
            )
        )
        if shelf is None:
            shelf = ShelfItem(
                user_id=user_id,
                source_url=source_url,
                book_url=book_url,
                toc_url=book_url,
                name=ref.name,
                author=ref.author,
                cover_url=ref.cover_url or "",
                intro=ref.intro,
                last_chapter=ref.last_chapter,
            )
            db.add(shelf)
        try:
            await db.commit()
            await db.refresh(ref)
        except Exception:
            await db.rollback()
            raise
    return {
        "id": ref.id,
        "name": ref.name,
        "author": ref.author,
        "sourceUrl": source_url,
        "bookUrl": book_url,
        "chapters": len(book.chapters),
        "existed": existed,
    }
