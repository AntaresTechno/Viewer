"""Session DOM handles for Jsoup facades, with shared node mutations."""

from __future__ import annotations

import secrets
from html import escape

from lxml import etree

from .analyzer_css import _outer_html, _text, parse_doc
from .jsoup_select import JsoupSelector


class JsoupDom:
    MAX_NODES = 8192

    def __init__(self):
        self.prefix = secrets.token_hex(12)
        self.nodes = {}
        self.identities = {}

    def handle(self, node):
        identity = id(node)
        if identity not in self.identities:
            if len(self.nodes) >= self.MAX_NODES:
                raise ValueError("Jsoup DOM handle limit exceeded")
            token = f"{self.prefix}:{len(self.nodes) + 1}"
            self.identities[identity] = token
            self.nodes[token] = node
        return self.identities[identity]

    def node(self, token):
        if token not in self.nodes:
            raise ValueError("Unknown or foreign Jsoup DOM handle")
        return self.nodes[token]

    def create(self, markup, document=False):
        root = parse_doc(markup)
        if not document and root.tag == "html":
            children = root.xpath("./head/* | ./body/*")
            if len(children) == 1:
                root = children[0]
        return self.handle(root)

    def invoke(self, operation, args):
        if operation == "parse":
            return self.create(args[0], bool(args[1]))
        if operation == "select":
            selected, seen = [], set()
            selector = JsoupSelector()
            for token in args[0]:
                for node in selector.select(self.node(token), str(args[1])):
                    handle = self.handle(node)
                    if handle not in seen:
                        selected.append(handle)
                        seen.add(handle)
            return selected
        if operation == "children":
            return [
                self.handle(child)
                for child in self.node(args[0])
                if isinstance(child.tag, str)
            ]
        if operation == "parent":
            parent = self.node(args[0]).getparent()
            return None if parent is None else self.handle(parent)
        node = self.node(args[0])
        if operation == "outerHtml":
            return _outer_html(node)
        if operation == "text":
            return _text(node)
        if operation == "ownText":
            return " ".join(
                str(t).strip() for t in node.xpath("./text()") if str(t).strip()
            )
        if operation == "html":
            return escape(node.text or "", quote=False) + "".join(
                etree.tostring(child, encoding="unicode", method="html", with_tail=True)
                for child in node
            )
        if operation == "attr":
            return node.get(str(args[1]), "")
        if operation == "attrSet":
            node.set(str(args[1]), str(args[2]))
            return None
        if operation == "hasClass":
            return str(args[1]) in node.get("class", "").split()
        if operation == "remove":
            parent = node.getparent()
            if parent is not None:
                # Jsoup's tail text is a sibling TextNode, not part of Element.
                if node.tail:
                    previous = node.getprevious()
                    if previous is None:
                        parent.text = (parent.text or "") + node.tail
                    else:
                        previous.tail = (previous.tail or "") + node.tail
                    node.tail = None
                parent.remove(node)
            return None
        if operation == "empty":
            node.text = None
            for child in list(node):
                node.remove(child)
            return None
        raise ValueError("Unsupported Jsoup DOM operation: " + str(operation))
