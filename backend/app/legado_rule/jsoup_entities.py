"""Entity decoding for Parser.unescapeEntities, targeting Jsoup 1.16.2.

Unlike html.unescape, this version preserves unknown named references and
numeric controls/noncharacters. Attribute context also rejects ambiguous
semicolon-less names. The HTML5 entity table is the standard library's table.
"""

from html.entities import html5


def _letter(char: str) -> bool:
    # Jsoup's CharacterReader examines Java UTF-16 chars, not code points.
    return ord(char) <= 0xFFFF and char.isalpha()


def unescape_entities(value: str, in_attribute: bool) -> str:
    chunks = []
    position = 0
    while position < len(value):
        amp = value.find("&", position)
        if amp < 0:
            chunks.append(value[position:])
            break
        chunks.append(value[position:amp])
        end = amp + 1
        replacement = None
        if value[end : end + 1] == "#":
            end += 1
            hexadecimal = value[end : end + 1] in ("x", "X")
            if hexadecimal:
                end += 1
            start = end
            digits = "0123456789abcdefABCDEF" if hexadecimal else "0123456789"
            while end < len(value) and value[end] in digits:
                end += 1
            if end > start:
                significant = value[start:end].lstrip("0") or "0"
                # Avoid Python's big-integer input limit on malicious rules.
                codepoint = (
                    int(significant, 16 if hexadecimal else 10)
                    if len(significant) <= 8
                    else 0x110000
                )
                if codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
                    replacement = "\ufffd"
                elif 0x80 <= codepoint <= 0x9F:
                    try:
                        replacement = bytes([codepoint]).decode("cp1252")
                    except UnicodeDecodeError:
                        replacement = chr(codepoint)
                else:
                    replacement = chr(codepoint)
                if value[end : end + 1] == ";":
                    end += 1
        else:
            start = end
            while end < len(value) and _letter(value[end]):
                end += 1
            while end < len(value) and value[end] in "0123456789":
                end += 1
            name = value[start:end]
            semicolon = value[end : end + 1] == ";"
            replacement = html5.get(name + ";" if semicolon else name)
            if replacement is not None:
                if (
                    not semicolon
                    and in_attribute
                    and end < len(value)
                    and (_letter(value[end]) or value[end] in "0123456789=-_")
                ):
                    replacement = None
                elif semicolon:
                    end += 1
        if replacement is None:
            chunks.append("&")
            position = amp + 1
        else:
            chunks.append(replacement)
            position = end
    return "".join(chunks)
