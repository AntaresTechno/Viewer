"""Plain-text formatting from MD3 HtmlFormatter.format (without display heuristics)."""

import re


def format_html(raw: str) -> str:
    text = re.sub(r"(&nbsp;)+", " ", raw)
    text = re.sub(r"(&ensp;|&emsp;)", " ", text)
    text = re.sub(r"(&thinsp;|&zwnj;|&zwj;|\u2009|\u200c|\u200d)", "", text)
    text = re.sub(r"</?(?:div|p|br|hr|h\d|article|dd|dl)[^>]*>", "\n", text)
    text = re.sub(r"<!--[^>]*-->", "", text)
    text = re.sub(r"</?[a-zA-Z]+(?=[ >])[^<>]*>", "", text)
    text = re.sub(r"\s*\n+\s*", "\n　　", text)
    text = re.sub(r"^[\n\s]+", "　　", text)
    return re.sub(r"[\n\s]+$", "", text)
