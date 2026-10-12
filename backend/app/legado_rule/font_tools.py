# -*- coding: utf-8 -*-
"""Legado 字体反混淆（MD3 ``model/analyzeRule/QueryTTF.java`` 移植）。

语义对齐参考实现（不重新发明格式）：
- sfnt 文件头 + 表目录；head.indexToLocFormat 决定 loca 宽度（short×2 /
  long）；maxp.numGlyphs 决定轮廓数量；
- cmap 子表 format 0/4/6 建立 unicode→glyphId（跳过 glyphId=0，即
  「指向保留索引 0」的字符）；
- glyf 简单字形解析 flags/x/y 相对坐标；复合字形解析组件引用与缩放；
- 轮廓数据键：简单字形 = ``"x,y|x,y|..."``；复合字形 =
  ``"[{flags:..,glyphIndex:..,arg1:..,arg2:..,xScale:..,scale01:..,
  scale10:..,yScale:..}]"``——与 MD3 getGlyfById 字符串完全一致，
  保证两个字体间的轮廓反查可互通；
- ``unicodeToGlyphId / unicodeToGlyph / glyphToUnicode`` 三张映射与
  ``getGlyfIdByUnicode / getGlyfByUnicode / getUnicodeByGlyf /
  isBlankUnicode`` 方法面与参考一致。

queryTTF 的注册表：同进程内复用句柄；跨进程由桥层缓存 handle 字符串，
句柄失效时由桥层按输入重新解析。
"""

from __future__ import annotations

import binascii
import hashlib
import struct
import threading


class TtfParseError(ValueError):
    """非 TTF/解析失败（显式错误，不伪造结果）。"""


class _Reader:
    __slots__ = ("_buf", "_pos")

    def __init__(self, buf: bytes, pos: int = 0) -> None:
        self._buf = buf
        self._pos = pos

    def position(self) -> int:
        return self._pos

    def set_position(self, index: int) -> None:
        self._pos = index

    def read_uint8(self) -> int:
        value = self._buf[self._pos]
        self._pos += 1
        return value

    def read_int8(self) -> int:
        value = struct.unpack_from(">b", self._buf, self._pos)[0]
        self._pos += 1
        return value

    def read_uint16(self) -> int:
        value = struct.unpack_from(">H", self._buf, self._pos)[0]
        self._pos += 2
        return value

    def read_int16(self) -> int:
        value = struct.unpack_from(">h", self._buf, self._pos)[0]
        self._pos += 2
        return value

    def read_uint32(self) -> int:
        value = struct.unpack_from(">I", self._buf, self._pos)[0]
        self._pos += 4
        return value

    def read_bytes(self, length: int) -> bytes:
        data = self._buf[self._pos : self._pos + length]
        self._pos += length
        return data

    def read_uint8_array(self, length: int) -> list[int]:
        return list(self.read_bytes(length))

    def read_uint16_array(self, length: int) -> list[int]:
        return [self.read_uint16() for _ in range(length)]

    def read_int16_array(self, length: int) -> list[int]:
        return [self.read_int16() for _ in range(length)]


_BLANK_UNICODE = frozenset(
    {
        0x0009,
        0x0020,
        0x00A0,
        0x2002,
        0x2003,
        0x2007,
        0x200A,
        0x200B,
        0x200C,
        0x200D,
        0x202F,
        0x205F,
    }
)


class QueryTTF:
    """TTF 解析 + Unicode↔轮廓 双向映射（MD3 QueryTTF 移植）。"""

    _CMAP_PRIORITY = ((3, 10), (0, 4), (3, 1), (1, 0), (0, 3), (0, 1))

    def __init__(self, buffer: bytes) -> None:
        if not buffer or len(buffer) < 12:
            raise TtfParseError("字体数据为空或过短")
        if buffer[:4] not in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
            raise TtfParseError(f"非 TTF 字体数据（sfnt 标识 {buffer[:4].hex()}）")
        self._buf = buffer
        self._directories: dict[str, tuple[int, int]] = {}
        self._loca: list[int] = []
        self._num_glyphs = 0
        self.unicode_to_glyph_id: dict[int, int] = {}
        self.unicode_to_glyph: dict[int, str | None] = {}
        self.glyph_to_unicode: dict[str, int] = {}
        self._parse()

    # ------------------------------------------------------------- tables
    def _table(self, tag: str) -> tuple[int, int] | None:
        return self._directories.get(tag)

    def _parse(self) -> None:
        reader = _Reader(self._buf)
        reader.read_uint32()  # sfntVersion
        num_tables = reader.read_uint16()
        reader.read_uint16()  # searchRange
        reader.read_uint16()  # entrySelector
        reader.read_uint16()  # rangeShift
        for _ in range(num_tables):
            tag = reader.read_bytes(4).decode("ascii", "replace")
            reader.read_uint32()  # checkSum
            offset = reader.read_uint32()
            length = reader.read_uint32()
            self._directories[tag] = (offset, length)

        for required in ("head", "cmap", "maxp"):
            if self._table(required) is None:
                raise TtfParseError(f"缺少必需的字体表：{required}")

        # head：只取 indexToLocFormat（表尾 4 字节：int16 + int16）
        head_offset, _ = self._table("head")
        reader.set_position(head_offset + 50)
        index_to_loc_format = reader.read_int16()

        # loca
        loca_table = self._table("loca")
        if loca_table is None:
            raise TtfParseError("缺少必需的字体表：loca")
        offset, length = loca_table
        reader.set_position(offset)
        if index_to_loc_format == 0:
            self._loca = [v * 2 for v in reader.read_uint16_array(length // 2)]
        else:
            self._loca = [
                struct.unpack_from(">I", self._buf, offset + i * 4)[0]
                for i in range(length // 4)
            ]

        # maxp：numGlyphs
        maxp_offset, _ = self._table("maxp")
        reader.set_position(maxp_offset + 4)
        self._num_glyphs = reader.read_uint16()

        self._read_cmap()
        self._read_glyf()

        # 建立 Unicode↔轮廓映射（与 MD3 构造尾部一致）
        for code, glyf_id in self.unicode_to_glyph_id.items():
            if glyf_id >= self._num_glyphs:
                continue
            glyph_string = self.get_glyf_by_id(glyf_id)
            self.unicode_to_glyph[code] = glyph_string
            if glyph_string is None:
                continue
            self.glyph_to_unicode.setdefault(glyph_string, code)

    def _read_cmap(self) -> None:
        cmap_offset, _ = self._table("cmap")
        reader = _Reader(self._buf, cmap_offset)
        reader.read_uint16()  # version
        num_tables = reader.read_uint16()
        records: list[tuple[int, int, int]] = []
        for _ in range(num_tables):
            platform_id = reader.read_uint16()
            encoding_id = reader.read_uint16()
            sub_offset = reader.read_uint32()
            records.append((platform_id, encoding_id, sub_offset))

        # MD3：按文件顺序处理记录，同一子表偏移只解析一次
        seen_offsets: set[int] = set()
        for platform_id, encoding_id, sub_offset in records:
            if sub_offset in seen_offsets:
                continue
            seen_offsets.add(sub_offset)
            reader.set_position(cmap_offset + sub_offset)
            fmt = reader.read_uint16()
            length = reader.read_uint16()
            reader.read_uint16()  # language
            if fmt == 0:
                glyph_ids = reader.read_uint8_array(length - 6)
                for unicode, gid in enumerate(glyph_ids):
                    if gid:
                        self.unicode_to_glyph_id[unicode] = gid
            elif fmt == 4:
                seg_count_x2 = reader.read_uint16()
                seg_count = seg_count_x2 // 2
                reader.read_uint16()  # searchRange
                reader.read_uint16()  # entrySelector
                reader.read_uint16()  # rangeShift
                end_code = reader.read_uint16_array(seg_count)
                reader.read_uint16()  # reservedPad
                start_code = reader.read_uint16_array(seg_count)
                id_delta = reader.read_int16_array(seg_count)
                id_range_offsets = reader.read_uint16_array(seg_count)
                glyph_array_len = (length - 16 - seg_count * 8) // 2
                glyph_ids = reader.read_uint16_array(glyph_array_len)
                for seg in range(seg_count):
                    for unicode in range(start_code[seg], end_code[seg] + 1):
                        if id_range_offsets[seg] == 0:
                            gid = (unicode + id_delta[seg]) & 0xFFFF
                        else:
                            g_index = (
                                (id_range_offsets[seg] // 2)
                                + unicode
                                - start_code[seg]
                                + seg
                                - seg_count
                            )
                            if g_index < glyph_array_len:
                                gid = glyph_ids[g_index] + id_delta[seg]
                            else:
                                gid = 0
                        if gid:
                            self.unicode_to_glyph_id[unicode] = gid
            elif fmt == 6:
                first_code = reader.read_uint16()
                entry_count = reader.read_uint16()
                glyph_ids = reader.read_uint16_array(entry_count)
                for g_index, gid in enumerate(glyph_ids):
                    if gid:
                        self.unicode_to_glyph_id[first_code + g_index] = gid
            # 其余 format（2/10/12...）按参考 default 分支忽略

    # ------------------------------------------------------------ glyf
    def _read_glyf(self) -> None:
        glyf_table = self._table("glyf")
        if glyf_table is None:
            raise TtfParseError("缺少必需的字体表：glyf")
        table_offset, _ = glyf_table
        self._glyf_table_offset = table_offset

    def _glyph_data(self, glyf_id: int) -> bytes | None:
        if glyf_id < 0 or glyf_id + 1 >= len(self._loca):
            return None
        start, end = self._loca[glyf_id], self._loca[glyf_id + 1]
        if start == end:
            return None
        return self._buf[
            self._glyf_table_offset + start : self._glyf_table_offset + end
        ]

    def get_glyf_by_id(self, glyf_id: int) -> str | None:
        """MD3 getGlyfById：轮廓数据字符串键；不存在返回 None。"""
        if glyf_id < 0 or glyf_id >= self._num_glyphs:
            return None
        data = self._glyph_data(glyf_id)
        if data is None:
            return None
        reader = _Reader(data)
        number_of_contours = reader.read_int16()
        if number_of_contours == 0:
            return None
        reader.read_int16()  # xMin
        reader.read_int16()  # yMin
        reader.read_int16()  # xMax
        reader.read_int16()  # yMax
        if number_of_contours > 0:
            # 简单字形：与 MD3 一致，键 = "x,y|x,y|..."
            end_points = reader.read_uint16_array(number_of_contours)
            instruction_length = reader.read_uint16()
            reader.read_bytes(instruction_length)
            flag_length = end_points[-1] + 1
            flags: list[int] = []
            while len(flags) < flag_length:
                flag = reader.read_uint8()
                flags.append(flag)
                if flag & 0x08:
                    flags.extend([flag] * reader.read_uint8())
            flags = flags[:flag_length]
            xs: list[int] = []
            for flag in flags:
                kind = flag & 0x12
                if kind == 0x02:
                    xs.append(-1 * reader.read_uint8())
                elif kind == 0x12:
                    xs.append(reader.read_uint8())
                elif kind == 0x10:
                    xs.append(0)
                else:
                    xs.append(reader.read_int16())
            ys: list[int] = []
            for flag in flags:
                kind = flag & 0x24
                if kind == 0x04:
                    ys.append(-1 * reader.read_uint8())
                elif kind == 0x24:
                    ys.append(reader.read_uint8())
                elif kind == 0x20:
                    ys.append(0)
                else:
                    ys.append(reader.read_int16())
            return "|".join(f"{x},{y}" for x, y in zip(xs, ys))
        # 复合字形
        parts: list[str] = []
        while True:
            flags = reader.read_uint16()
            glyph_index = reader.read_uint16()
            kind = flags & 0b11
            if kind == 0b00:
                arg1, arg2 = reader.read_uint8(), reader.read_uint8()
            elif kind == 0b10:
                arg1, arg2 = reader.read_int8(), reader.read_int8()
            elif kind == 0b01:
                arg1, arg2 = reader.read_uint16(), reader.read_uint16()
            else:
                arg1, arg2 = reader.read_int16(), reader.read_int16()
            x_scale = scale01 = scale10 = y_scale = 1.0
            scale_kind = flags & 0b11001000
            if scale_kind == 0b00001000:
                x_scale = y_scale = reader.read_uint16() / 16384.0
            elif scale_kind == 0b01000000:
                x_scale = reader.read_uint16() / 16384.0
                y_scale = reader.read_uint16() / 16384.0
            elif scale_kind == 0b10000000:
                x_scale = reader.read_uint16() / 16384.0
                scale01 = reader.read_uint16() / 16384.0
                scale10 = reader.read_uint16() / 16384.0
                y_scale = reader.read_uint16() / 16384.0
            parts.append(
                f"{{flags:{flags},glyphIndex:{glyph_index},"
                f"arg1:{arg1},arg2:{arg2},xScale:{x_scale},"
                f"scale01:{scale01},scale10:{scale10},yScale:{y_scale}}}"
            )
            if not flags & 0x20:
                break
        return "[" + ",".join(parts) + "]"

    # ---------------------------------------------------------- method 面
    def get_glyf_id_by_unicode(self, unicode: int) -> int:
        return self.unicode_to_glyph_id.get(unicode, 0)

    def get_glyf_by_unicode(self, unicode: int) -> str | None:
        return self.unicode_to_glyph.get(unicode)

    def get_unicode_by_glyf(self, glyph: str) -> int:
        return self.glyph_to_unicode.get(glyph, 0)

    @staticmethod
    def is_blank_unicode(unicode: int) -> bool:
        return unicode in _BLANK_UNICODE


# ------------------------------------------------------------------ 注册表
_HANDLE_LOCK = threading.Lock()
_TTF: dict[str, QueryTTF] = {}
_TTF_CAP = 64


def _register(buffer: bytes, key_seed: str) -> str:
    import hashlib

    handle = hashlib.sha256(key_seed.encode("utf-8")).hexdigest()[:16]
    with _HANDLE_LOCK:
        _TTF[handle] = QueryTTF(buffer)
        while len(_TTF) > _TTF_CAP:
            _TTF.pop(next(iter(_TTF)))
    return handle


def register_ttf(buffer: bytes, key_seed: str | None = None) -> str:
    return _register(buffer, key_seed or hashlib.sha256(buffer).hexdigest())


def get_ttf(handle: str) -> QueryTTF | None:
    return _TTF.get(str(handle))


def resolve_ttf(bridge, data, use_cache: bool = True) -> str | None:
    """MD3 queryTTF(Any)：url / base64 / 字节数组 自动判断 + 缓存。

    缓存键 = sha256(输入的稳定表示)；缓存放的是 handle 字符串
    （Viewer cachePut 语义），句柄可能因进程重启失效——失效则重新解析。
    """
    import base64 as _b64

    from .source_state import cache_get, cache_put

    if data is None:
        return None
    if isinstance(data, (list, tuple)):
        buffer = bytes(int(b) & 0xFF for b in data)
        key = hashlib.sha256(buffer).hexdigest()
    else:
        text = str(data)
        if text.startswith(("http://", "https://")):
            buffer = _fetch_font_bytes(bridge, text)
            key = hashlib.sha256(text.encode("utf-8")).hexdigest()
        else:
            normalized = "".join(text.split())
            normalized += "=" * (-len(normalized) % 4)
            try:
                buffer = _b64.b64decode(normalized)
            except (binascii.Error, ValueError):
                return None
            key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    cache_key = f"queryTTF_{key}"
    if use_cache:
        cached = cache_get(cache_key)
        if cached and get_ttf(str(cached)) is not None:
            return str(cached)
    try:
        handle = register_ttf(buffer, key)
    except (TtfParseError, ValueError):
        return None
    if use_cache:
        cache_put(cache_key, handle)
    return handle


def _fetch_font_bytes(bridge, url: str) -> bytes:
    from .file_tools import fetch_url_bytes

    return fetch_url_bytes(bridge, url)


def replace_font(
    text: str,
    error_ttf: QueryTTF | None,
    correct_ttf: QueryTTF | None,
    do_filter: bool = False,
) -> str:
    """MD3 replaceFont：错字体轮廓 → 正字体反查 Unicode；空白忽略；
    filter=True 删除错字体中无轮廓的字符。Python str 逐字符即码点迭代，
    等价参考的 toStringArray 语义。"""
    if error_ttf is None or correct_ttf is None:
        return text
    out: list[str] = []
    for ch in str(text):
        old_code = ord(ch)
        if error_ttf.is_blank_unicode(old_code):
            out.append(ch)
            continue
        glyf = error_ttf.get_glyf_by_unicode(old_code)
        if error_ttf.get_glyf_id_by_unicode(old_code) == 0:
            glyf = None
        if do_filter and glyf is None:
            continue
        code = correct_ttf.get_unicode_by_glyf(glyf) if glyf is not None else 0
        out.append(chr(code) if code else ch)
    return "".join(out)
