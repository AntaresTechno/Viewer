"""Source-independent implementations registered with the Java calling bridge."""

from __future__ import annotations

import base64
import codecs
import gzip
import hashlib
import hmac
import platform
import re
import secrets
import zlib

from .java_primitives import MAX_BYTES, hash_name, invoke, signed_bytes
from .java_runtime import JavaClass, JavaError, JavaObject, ScriptObject
from .java_runtime import overload as ov
from .symmetric_crypto import coerce_bytes


def text(value):
    if value is None:
        return "null"
    if isinstance(value, JavaObject) and value.class_name == "java.lang.String":
        return value.value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def charset(name="UTF-8"):
    name = text(name).replace("_", "-").upper()
    # Java UTF-16 writes a big-endian BOM, independently of host endianness.
    aliases = {
        "UTF-16": "utf-16-be",
        "UTF-16LE": "utf-16-le",
        "UTF-16BE": "utf-16-be",
        "UTF-8": "utf-8",
        "US-ASCII": "ascii",
        "ISO-8859-1": "latin-1",
    }
    try:
        return codecs.lookup(aliases.get(name, name)).name
    except LookupError as exc:
        raise JavaError("java.io.UnsupportedEncodingException", text(name)) from exc


def encoded(value, name="UTF-8"):
    output = text(value).encode(charset(name), errors="replace")
    return b"\xfe\xff" + output if text(name).upper() == "UTF-16" else output


def decoded(data, name="UTF-8"):
    raw = coerce_bytes(data)
    if text(name).upper() == "UTF-16" and raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    return raw.decode(charset(name), errors="replace")


def bounds(data, offset, length):
    if offset < 0 or length < 0 or offset + length > len(data):
        raise JavaError(
            "IndexOutOfBoundsException", "Array offset/length out of bounds"
        )
    return data[offset : offset + length]


def same(left, right):
    if isinstance(left, JavaObject) and left.class_name == "java.lang.String":
        left = left.value
    if isinstance(right, JavaObject) and right.class_name == "java.lang.String":
        right = right.value
    if isinstance(left, ScriptObject) or isinstance(right, ScriptObject):
        return left is right
    if isinstance(left, JavaObject) or isinstance(right, JavaObject):
        return left is right
    if isinstance(left, list) or isinstance(right, list):
        return left is right
    return type(left) is type(right) and left == right


def require(value):
    if value is None:
        raise JavaError("NullPointerException", "Null Java argument")
    return value


def utf16(value):
    raw = value.encode("utf-16-be", errors="surrogatepass")
    return [int.from_bytes(raw[i : i + 2], "big") for i in range(0, len(raw), 2)]


def from_utf16(units):
    return b"".join(unit.to_bytes(2, "big") for unit in units).decode(
        "utf-16-be", errors="surrogatepass"
    )


def register_classes(rt):
    rt.register(
        JavaClass(
            "java.lang.Object",
            constructors=[ov("", lambda r: JavaObject("java.lang.Object"))],
            parents=(),
            methods={
                "getClass": [ov("", lambda r, o: r.class_object(o.class_name))],
                "equals": [ov("Object", lambda r, o, other: same(o, other))],
                "hashCode": [ov("", lambda r, o: id(o) % (2**31))],
                "toString": [
                    ov("", lambda r, o: o.class_name + "@" + format(id(o) % 2**32, "x"))
                ],
            },
        )
    )
    rt.register(
        JavaClass(
            "java.lang.Class",
            methods={
                "getName": [ov("", lambda r, o: o.value)],
                "getSimpleName": [ov("", lambda r, o: o.value.rsplit(".", 1)[-1])],
                "isInstance": [
                    ov(
                        "Object",
                        lambda r, o, value: (
                            isinstance(value, (JavaObject, ScriptObject))
                            and value.class_name is not None
                            and r.assignable(value.class_name, o.value)
                        ),
                    )
                ],
                "toString": [ov("", lambda r, o: "class " + o.value)],
            },
            statics={
                "forName": [ov("String", lambda r, name: r.class_object(require(name)))]
            },
        )
    )
    register_strings(rt)
    register_collections(rt)
    register_streams(rt)
    register_crypto(rt)
    from .java_security import register_security

    register_security(rt)
    rt.register(
        JavaClass(
            "android.text.TextUtils",
            statics={
                "isEmpty": [
                    ov(
                        "String",
                        lambda r, value: value is None or len(utf16(value)) == 0,
                    )
                ],
                "equals": [ov("String String", lambda r, a, b: a == b)],
                "getTrimmedLength": [
                    ov(
                        "String",
                        lambda r, value: len(
                            utf16(
                                require(value).strip("".join(chr(i) for i in range(33)))
                            )
                        ),
                    )
                ],
            },
        )
    )
    register_buffers(rt)
    register_encodings(rt)
    register_hutool(rt)
    from .hutool_crypto import register_hutool_crypto

    register_hutool_crypto(rt)
    from .jsoup_entities import unescape_entities

    rt.register(
        JavaClass(
            "org.jsoup.parser.Parser",
            statics={
                "unescapeEntities": [
                    ov(
                        "String boolean",
                        lambda r, value, attr: unescape_entities(require(value), attr),
                    )
                ],
            },
        )
    )
    # Explicit host identity: SDK_INT=0 means this is not an Android runtime.
    rt.register(
        JavaClass(
            "android.os.Build",
            constants={
                "BRAND": "viewer",
                "MODEL": platform.machine(),
                "DISPLAY": platform.platform(),
                "PRODUCT": "viewer",
            },
        )
    )
    rt.register(
        JavaClass(
            "android.os.Build.VERSION",
            constants={
                "SDK_INT": 0,
                "RELEASE": platform.release(),
                "CODENAME": "HOST",
                "INCREMENTAL": "",
            },
        )
    )
    rt.register(
        JavaClass(
            "java.lang.Thread",
            statics={
                "sleep": [
                    ov("long", lambda r, ms: invoke("sleep", {"milliseconds": ms}))
                ]
            },
        )
    )


def register_strings(rt):
    name = "java.lang.String"

    def make(r, value=""):
        return JavaObject(name, text(require(value)))

    def substring(r, o, start, end=None):
        units = utf16(o.value)
        end = len(units) if end is None else end
        if start < 0 or end < start or end > len(units):
            raise JavaError("StringIndexOutOfBoundsException", "String bounds")
        return from_utf16(units[start:end])

    def char_at(r, o, index):
        units = utf16(o.value)
        if index < 0 or index >= len(units):
            raise JavaError("StringIndexOutOfBoundsException", "String index")
        return from_utf16([units[index]])

    def hash_code(r, o):
        value = 0
        for unit in utf16(o.value):
            value = (31 * value + unit) & 0xFFFFFFFF
        return value if value < 2**31 else value - 2**32

    rt.register(
        JavaClass(
            name,
            constructors=[
                ov("", lambda r: JavaObject(name, "")),
                ov("String", make),
                ov("byte[]", lambda r, data: make(r, decoded(require(data)))),
                ov(
                    "byte[] String",
                    lambda r, data, cs: make(r, decoded(require(data), require(cs))),
                ),
                ov(
                    "byte[] int int",
                    lambda r, data, start, count: make(
                        r, decoded(bounds(require(data), start, count))
                    ),
                ),
                ov(
                    "byte[] int int String",
                    lambda r, data, start, count, cs: make(
                        r, decoded(bounds(require(data), start, count), require(cs))
                    ),
                ),
            ],
            methods={
                "toString": [ov("", lambda r, o: o.value)],
                "getBytes": [
                    ov("", lambda r, o: r.array(signed_bytes(encoded(o.value)))),
                    ov(
                        "String",
                        lambda r, o, cs: r.array(
                            signed_bytes(encoded(o.value, require(cs)))
                        ),
                    ),
                ],
                "length": [ov("", lambda r, o: len(utf16(o.value)))],
                "isEmpty": [ov("", lambda r, o: not o.value)],
                "charAt": [ov("int", char_at)],
                "substring": [ov("int", substring), ov("int int", substring)],
                "equals": [ov("Object", lambda r, o, value: same(o, value))],
                "equalsIgnoreCase": [
                    ov(
                        "String",
                        lambda r, o, value: (
                            value is not None and o.value.casefold() == value.casefold()
                        ),
                    )
                ],
                "hashCode": [ov("", hash_code)],
                "contains": [
                    ov("String", lambda r, o, value: require(value) in o.value)
                ],
                "startsWith": [
                    ov("String", lambda r, o, value: o.value.startswith(require(value)))
                ],
                "endsWith": [
                    ov("String", lambda r, o, value: o.value.endswith(require(value)))
                ],
                "trim": [
                    ov(
                        "",
                        lambda r, o: o.value.strip("".join(chr(i) for i in range(33))),
                    )
                ],
                "toLowerCase": [ov("", lambda r, o: o.value.lower())],
                "toUpperCase": [ov("", lambda r, o: o.value.upper())],
                "concat": [ov("String", lambda r, o, value: o.value + require(value))],
                "replace": [
                    ov(
                        "String String",
                        lambda r, o, old, new: o.value.replace(
                            require(old), require(new)
                        ),
                    )
                ],
            },
            statics={"valueOf": [ov("Object", lambda r, value: text(value))]},
        )
    )


def register_collections(rt):
    map_name, list_name = "java.util.HashMap", "java.util.ArrayList"
    for interface in (
        "java.util.Map",
        "java.util.Collection",
        "java.util.List",
        "java.util.Set",
        "java.util.Iterator",
    ):
        rt.register(JavaClass(interface))

    def map_new(r, value=None):
        if isinstance(value, int):
            if value < 0:
                raise JavaError("IllegalArgumentException", "Negative initial capacity")
            value = None
        if isinstance(value, JavaObject):
            entries = list(value.value)
        else:
            data = value.value if isinstance(value, ScriptObject) else value
            entries = list((data or {}).items())
        return JavaObject(map_name, entries)

    def locate(o, key):
        return next(
            (i for i, (existing, _) in enumerate(o.value) if same(existing, key)), -1
        )

    def put(r, o, key, value):
        index = locate(o, key)
        old = o.value[index][1] if index >= 0 else None
        if index >= 0:
            o.value[index] = (key, value)
        else:
            o.value.append((key, value))
        return old

    def remove(r, o, key):
        index = locate(o, key)
        return o.value.pop(index)[1] if index >= 0 else None

    rt.register(
        JavaClass(
            map_name,
            constructors=[
                ov("", map_new),
                ov("int", map_new),
                ov("java.util.Map", map_new),
                ov("Object", map_new),
            ],
            parents=("java.util.Map",),
            methods={
                "get": [
                    ov(
                        "Object",
                        lambda r, o, key: (
                            o.value[locate(o, key)][1] if locate(o, key) >= 0 else None
                        ),
                    )
                ],
                "put": [ov("Object Object", put)],
                "remove": [ov("Object", remove)],
                "containsKey": [ov("Object", lambda r, o, key: locate(o, key) >= 0)],
                "containsValue": [
                    ov(
                        "Object",
                        lambda r, o, value: any(
                            same(item, value) for _, item in o.value
                        ),
                    )
                ],
                "size": [ov("", lambda r, o: len(o.value))],
                "isEmpty": [ov("", lambda r, o: not o.value)],
                "clear": [ov("", lambda r, o: o.value.clear())],
                "keySet": [
                    ov(
                        "",
                        lambda r, o: JavaObject(
                            "java.util.LinkedHashSet", [key for key, _ in o.value]
                        ),
                    )
                ],
                "values": [
                    ov(
                        "",
                        lambda r, o: JavaObject(
                            list_name, [value for _, value in o.value]
                        ),
                    )
                ],
                "toJSON": [
                    ov("", lambda r, o: {text(key): value for key, value in o.value})
                ],
                "toString": [
                    ov(
                        "",
                        lambda r, o: (
                            "{"
                            + ", ".join(text(k) + "=" + text(v) for k, v in o.value)
                            + "}"
                        ),
                    )
                ],
            },
        )
    )

    def list_new(r, value=None):
        if isinstance(value, int):
            if value < 0:
                raise JavaError("IllegalArgumentException", "Negative initial capacity")
            value = []
        if isinstance(value, JavaObject):
            value = value.value
        return JavaObject(list_name, list(value or []))

    def index(o, value, end=False):
        if value < 0 or value >= len(o.value) + int(end):
            raise JavaError("IndexOutOfBoundsException", "List index")
        return value

    def set_item(r, o, i, value):
        i = index(o, i)
        old = o.value[i]
        o.value[i] = value
        return old

    def append(r, o, value):
        o.value.append(value)
        return True

    def remove_value(r, o, value):
        for i, item in enumerate(o.value):
            if same(item, value):
                o.value.pop(i)
                return True
        return False

    methods = {
        "size": [ov("", lambda r, o: len(o.value))],
        "isEmpty": [ov("", lambda r, o: not o.value)],
        "get": [ov("int", lambda r, o, i: o.value[index(o, i)])],
        "set": [ov("int Object", set_item)],
        "add": [
            ov("Object", append),
            ov(
                "int Object",
                lambda r, o, i, value: o.value.insert(index(o, i, True), value),
            ),
        ],
        "remove": [
            ov("int", lambda r, o, i: o.value.pop(index(o, i))),
            ov("Object", remove_value),
        ],
        "clear": [ov("", lambda r, o: o.value.clear())],
        "contains": [
            ov("Object", lambda r, o, value: any(same(value, item) for item in o.value))
        ],
        "indexOf": [
            ov(
                "Object",
                lambda r, o, value: next(
                    (i for i, item in enumerate(o.value) if same(item, value)), -1
                ),
            )
        ],
        "toArray": [ov("", lambda r, o: r.array(o.value))],
        "toJSON": [ov("", lambda r, o: o.value)],
        "iterator": [
            ov(
                "",
                lambda r, o: JavaObject(
                    "viewer.java.Iterator", {"list": o, "index": 0}
                ),
            )
        ],
        "toString": [
            ov("", lambda r, o: "[" + ", ".join(text(item) for item in o.value) + "]")
        ],
    }
    rt.register(
        JavaClass(
            list_name,
            constructors=[
                ov("", list_new),
                ov("int", list_new),
                ov("java.util.Collection", list_new),
                ov("Object[]", list_new),
            ],
            methods=methods,
            parents=("java.util.List", "java.util.Collection"),
            sequence=True,
        )
    )
    rt.register(
        JavaClass(
            "java.util.LinkedHashSet",
            methods={
                key: value
                for key, value in methods.items()
                if key
                in (
                    "size",
                    "isEmpty",
                    "contains",
                    "toArray",
                    "toJSON",
                    "iterator",
                    "toString",
                )
            },
            parents=("java.util.Set", "java.util.Collection"),
            sequence=True,
        )
    )

    def next_item(r, o):
        state = o.value
        if state["index"] >= len(state["list"].value):
            raise JavaError("java.util.NoSuchElementException", "Iterator exhausted")
        value = state["list"].value[state["index"]]
        state["index"] += 1
        return value

    rt.register(
        JavaClass(
            "viewer.java.Iterator",
            parents=("java.util.Iterator",),
            methods={
                "hasNext": [
                    ov("", lambda r, o: o.value["index"] < len(o.value["list"].value))
                ],
                "next": [ov("", next_item)],
            },
        )
    )

    def copy_range(r, data, start, end):
        require(data)
        if start < 0 or start > len(data) or end < start or end - start > MAX_BYTES:
            raise JavaError("ArrayIndexOutOfBoundsException", "Array copy bounds")
        fill = (
            0
            if all(
                isinstance(item, (int, float)) and not isinstance(item, bool)
                for item in data
            )
            else None
        )
        return r.array(data[start:end] + [fill] * max(0, end - len(data)))

    def fill(r, data, *args):
        start, end, value = (0, len(data), args[0]) if len(args) == 1 else args
        bounds(data, start, end - start)
        data[start:end] = [value] * (end - start)

    rt.register(
        JavaClass(
            "java.util.Arrays",
            statics={
                "asList": [
                    ov("Object[]", lambda r, items: list_new(r, items)),
                    ov("Object", lambda r, *items: list_new(r, items), varargs=True),
                ],
                "copyOf": [
                    ov(
                        "Object[] int",
                        lambda r, items, size: copy_range(r, items, 0, size),
                    )
                ],
                "copyOfRange": [ov("Object[] int int", copy_range)],
                "equals": [
                    ov(
                        "Object[] Object[]",
                        lambda r, a, b: (
                            a is b
                            or (
                                a is not None
                                and b is not None
                                and len(a) == len(b)
                                and all(same(x, y) for x, y in zip(a, b))
                            )
                        ),
                    )
                ],
                "fill": [
                    ov("Object[] Object", fill),
                    ov("Object[] int int Object", fill),
                ],
                "toString": [
                    ov(
                        "Object[]",
                        lambda r, items: (
                            "null"
                            if items is None
                            else "[" + ", ".join(text(x) for x in items) + "]"
                        ),
                    )
                ],
            },
        )
    )


def register_streams(rt):
    register_input_stream(rt)

    def make(r, capacity=32):
        if capacity < 0 or capacity > MAX_BYTES:
            raise JavaError("IllegalArgumentException", "Invalid stream capacity")
        return JavaObject("java.io.ByteArrayOutputStream", bytearray())

    def write(r, o, data, start=None, count=None):
        raw = (
            bytes([data & 255])
            if isinstance(data, int)
            else coerce_bytes(require(data))
        )
        if start is not None:
            raw = bounds(raw, start, count)
        if len(o.value) + len(raw) > MAX_BYTES:
            raise JavaError("OutOfMemoryError", "Stream exceeds host limit")
        o.value.extend(raw)

    rt.register(
        JavaClass(
            "java.io.ByteArrayOutputStream",
            constructors=[ov("", make), ov("int", make)],
            methods={
                "write": [
                    ov("int", write),
                    ov("byte[]", write),
                    ov("byte[] int int", write),
                ],
                "toByteArray": [
                    ov("", lambda r, o: r.array(signed_bytes(bytes(o.value))))
                ],
                "size": [ov("", lambda r, o: len(o.value))],
                "reset": [ov("", lambda r, o: o.value.clear())],
                "close": [ov("", lambda r, o: None)],
                "toString": [
                    ov("", lambda r, o: decoded(o.value)),
                    ov("String", lambda r, o, cs: decoded(o.value, cs)),
                ],
            },
        )
    )


def register_input_stream(rt):
    name = "java.io.ByteArrayInputStream"
    rt.register(JavaClass("java.io.InputStream"))

    def make(r, data, start=0, count=None):
        raw = coerce_bytes(require(data))
        if start < 0 or start > len(raw) or (count is not None and count < 0):
            raise JavaError("IndexOutOfBoundsException", "InputStream bounds")
        end = len(raw) if count is None else min(len(raw), start + count)
        return JavaObject(
            name, {"bytes": raw, "position": start, "limit": end, "mark": start}
        )

    def read(r, o, target=None, start=0, count=None):
        state = o.value
        remaining = state["limit"] - state["position"]
        if target is None:
            if not remaining:
                return -1
            value = state["bytes"][state["position"]]
            state["position"] += 1
            return value
        count = len(target) - start if count is None else count
        bounds(target, start, count)
        if not count:
            return 0
        if not remaining:
            return -1
        count = min(count, remaining)
        position = state["position"]
        target[start : start + count] = signed_bytes(
            state["bytes"][position : position + count]
        )
        state["position"] += count
        return count

    def read_bytes(r, o, count=None):
        if count is not None and count < 0:
            raise JavaError("IllegalArgumentException", "Negative read length")
        state = o.value
        position = state["position"]
        end = state["limit"] if count is None else min(state["limit"], position + count)
        state["position"] = end
        return r.array(signed_bytes(state["bytes"][position:end]))

    def skip(r, o, count):
        size = min(max(0, count), o.value["limit"] - o.value["position"])
        o.value["position"] += size
        return size

    rt.register(
        JavaClass(
            name,
            parents=("java.io.InputStream",),
            constructors=[ov("byte[]", make), ov("byte[] int int", make)],
            methods={
                "read": [
                    ov("", read),
                    ov("byte[]", lambda r, o, target: read(r, o, require(target))),
                    ov(
                        "byte[] int int",
                        lambda r, o, target, start, count: read(
                            r, o, require(target), start, count
                        ),
                    ),
                ],
                "readAllBytes": [ov("", read_bytes)],
                "readNBytes": [ov("int", read_bytes)],
                "available": [
                    ov("", lambda r, o: o.value["limit"] - o.value["position"])
                ],
                "skip": [ov("long", skip)],
                "close": [ov("", lambda r, o: None)],
                "markSupported": [ov("", lambda r, o: True)],
                "mark": [
                    ov(
                        "int",
                        lambda r, o, limit: o.value.update(mark=o.value["position"]),
                    )
                ],
                "reset": [
                    ov("", lambda r, o: o.value.update(position=o.value["mark"]))
                ],
                # Existing ImageUtils extension, returning a defensive copy.
                "bytes": [ov("", lambda r, o: r.array(signed_bytes(o.value["bytes"])))],
            },
        )
    )


def register_crypto(rt):
    key_class = "javax.crypto.spec.SecretKeySpec"

    def key_new(r, data, *args):
        if len(args) == 1:
            algorithm, raw = require(args[0]), coerce_bytes(require(data))
        else:
            start, length, algorithm = args
            raw = coerce_bytes(bounds(require(data), start, length))
        if not raw or not algorithm:
            raise JavaError("IllegalArgumentException", "Empty secret key or algorithm")
        return JavaObject(key_class, {"bytes": raw, "algorithm": algorithm})

    rt.register(JavaClass("java.security.Key"))
    rt.register(JavaClass("javax.crypto.SecretKey", parents=("java.security.Key",)))
    rt.register(
        JavaClass(
            key_class,
            constructors=[
                ov("byte[] String", key_new),
                ov("byte[] int int String", key_new),
            ],
            parents=("javax.crypto.SecretKey",),
            fields={
                "bytes": lambda r, o: signed_bytes(o.value["bytes"]),
                "algorithm": lambda r, o: o.value["algorithm"],
            },
            methods={
                "getEncoded": [
                    ov("", lambda r, o: r.array(signed_bytes(o.value["bytes"])))
                ],
                "getAlgorithm": [ov("", lambda r, o: o.value["algorithm"])],
                "getFormat": [ov("", lambda r, o: "RAW")],
            },
        )
    )

    def iv_new(r, data, start=0, count=None):
        raw = coerce_bytes(require(data))
        return JavaObject(
            "javax.crypto.spec.IvParameterSpec",
            {"iv": bounds(raw, start, len(raw) - start if count is None else count)},
        )

    def gcm_new(r, bits, data):
        if bits < 0:
            raise JavaError("IllegalArgumentException", "Negative GCM tag length")
        return JavaObject(
            "javax.crypto.spec.GCMParameterSpec",
            {"bits": bits, "iv": coerce_bytes(require(data))},
        )

    for name, constructors in (
        (
            "javax.crypto.spec.IvParameterSpec",
            [ov("byte[]", iv_new), ov("byte[] int int", iv_new)],
        ),
        ("javax.crypto.spec.GCMParameterSpec", [ov("int byte[]", gcm_new)]),
    ):
        fields = {"iv": lambda r, o: signed_bytes(o.value["iv"])}
        methods = {"getIV": [ov("", lambda r, o: r.array(signed_bytes(o.value["iv"])))]}
        if "GCM" in name:
            fields["bits"] = lambda r, o: o.value["bits"]
            methods["getTLen"] = [ov("", lambda r, o: o.value["bits"])]
        rt.register(
            JavaClass(name, constructors=constructors, fields=fields, methods=methods)
        )

    def digest_new(r, algorithm):
        try:
            engine = hashlib.new(hash_name(require(algorithm)))
        except ValueError as exc:
            raise JavaError(
                "java.security.NoSuchAlgorithmException", text(algorithm)
            ) from exc
        return JavaObject(
            "java.security.MessageDigest", {"algorithm": algorithm, "engine": engine}
        )

    def update(r, o, value, offset=None, length=None):
        raw = (
            bytes([value & 255])
            if isinstance(value, int)
            else coerce_bytes(require(value))
        )
        if offset is not None:
            raw = bounds(raw, offset, length)
        if len(o.value.get("data", b"")) + len(raw) > MAX_BYTES:
            raise JavaError("OutOfMemoryError", "Crypto input exceeds host limit")
        if "engine" in o.value:
            o.value["engine"].update(raw)
        else:
            o.value["data"] += raw

    update_methods = [
        ov("byte", update),
        ov("byte[]", update),
        ov("byte[] int int", update),
    ]

    def digest_reset(r, o):
        o.value["engine"] = hashlib.new(hash_name(o.value["algorithm"]))

    def digest_final(r, o, data=None):
        if data is not None:
            update(r, o, data)
        output = r.array(signed_bytes(o.value["engine"].digest()))
        digest_reset(r, o)
        return output

    rt.register(
        JavaClass(
            "java.security.MessageDigest",
            statics={
                "getInstance": [ov("String", digest_new)],
                "isEqual": [
                    ov(
                        "byte[] byte[]",
                        lambda r, a, b: (
                            a is b
                            or (
                                a is not None
                                and b is not None
                                and hmac.compare_digest(
                                    coerce_bytes(a), coerce_bytes(b)
                                )
                            )
                        ),
                    )
                ],
            },
            methods={
                "update": update_methods,
                "digest": [ov("", digest_final), ov("byte[]", digest_final)],
                "reset": [ov("", digest_reset)],
                "getAlgorithm": [ov("", lambda r, o: o.value["algorithm"])],
                "getDigestLength": [ov("", lambda r, o: o.value["engine"].digest_size)],
            },
        )
    )

    def mac_new(r, algorithm):
        if not require(algorithm).lower().startswith("hmac"):
            raise JavaError("java.security.NoSuchAlgorithmException", algorithm)
        hash_name(algorithm)
        return JavaObject(
            "javax.crypto.Mac", {"algorithm": algorithm, "key": None, "data": b""}
        )

    def mac_init(r, o, key):
        o.value.update(key=require(key).value["bytes"], data=b"")

    def mac_final(r, o, data=None):
        if o.value["key"] is None:
            raise JavaError("IllegalStateException", "Mac is not initialized")
        if data is not None:
            update(r, o, data)
        output = hmac.digest(
            o.value["key"], o.value["data"], hash_name(o.value["algorithm"])
        )
        o.value["data"] = b""
        return r.array(signed_bytes(output))

    rt.register(
        JavaClass(
            "javax.crypto.Mac",
            statics={"getInstance": [ov("String", mac_new)]},
            methods={
                "init": [ov("java.security.Key", mac_init)],
                "update": update_methods,
                "doFinal": [ov("", mac_final), ov("byte[]", mac_final)],
                "reset": [ov("", lambda r, o: o.value.update(data=b""))],
                "getAlgorithm": [ov("", lambda r, o: o.value["algorithm"])],
                "getMacLength": [
                    ov(
                        "",
                        lambda r, o: (
                            hashlib.new(hash_name(o.value["algorithm"])).digest_size
                        ),
                    )
                ],
            },
        )
    )

    def cipher_new(r, algorithm):
        if not re.fullmatch(
            r"(?:AES|DES|DESede)(?:/(?:ECB|CBC|CTR|CFB|OFB)/(?:NoPadding|PKCS5Padding|PKCS7Padding))?|AES/GCM/NoPadding|ChaCha20-Poly1305",
            require(algorithm),
            re.I,
        ):
            raise JavaError("java.security.NoSuchAlgorithmException", algorithm)
        return JavaObject(
            "javax.crypto.Cipher",
            {"algorithm": algorithm, "options": None, "data": b""},
        )

    def cipher_init(r, o, mode, key, params=None):
        if mode not in (1, 2):
            raise JavaError(
                "IllegalArgumentException", "Unsupported Cipher operation mode"
            )
        require(key)
        p = params.value if params is not None else {}
        o.value.update(
            data=b"",
            options={
                "algorithm": o.value["algorithm"],
                "mode": mode,
                "key": list(key.value["bytes"]),
                "iv": list(p.get("iv", b"")),
                "tagBits": p.get("bits", 128),
                "aad": [],
            },
        )

    def cipher_update(r, o, value, offset=None, length=None):
        if o.value["options"] is None:
            raise JavaError("IllegalStateException", "Cipher is not initialized")
        update(r, o, value, offset, length)
        return None

    def cipher_final(r, o, value=None, offset=None, length=None):
        if o.value["options"] is None:
            raise JavaError("IllegalStateException", "Cipher is not initialized")
        if value is not None:
            update(r, o, value, offset, length)
        options = {**o.value["options"], "data": list(o.value["data"])}
        try:
            output = invoke("cipher", options)
        except ValueError as exc:
            raise JavaError("javax.crypto.BadPaddingException", str(exc)) from exc
        o.value["data"] = b""
        return r.array(output)

    def aad(r, o, value, start=0, length=None):
        if o.value["options"] is None:
            raise JavaError("IllegalStateException", "Cipher is not initialized")
        o.value["options"]["aad"].extend(
            bounds(
                require(value), start, len(value) - start if length is None else length
            )
        )

    rt.register(
        JavaClass(
            "javax.crypto.Cipher",
            constants={"ENCRYPT_MODE": 1, "DECRYPT_MODE": 2},
            statics={"getInstance": [ov("String", cipher_new)]},
            methods={
                "init": [
                    ov("int java.security.Key", cipher_init),
                    ov(
                        "int java.security.Key javax.crypto.spec.IvParameterSpec",
                        cipher_init,
                    ),
                    ov(
                        "int java.security.Key javax.crypto.spec.GCMParameterSpec",
                        cipher_init,
                    ),
                ],
                "update": [
                    ov("byte[]", cipher_update),
                    ov("byte[] int int", cipher_update),
                ],
                "updateAAD": [ov("byte[]", aad), ov("byte[] int int", aad)],
                "doFinal": [
                    ov("", cipher_final),
                    ov("byte[]", cipher_final),
                    ov("byte[] int int", cipher_final),
                ],
                "getAlgorithm": [ov("", lambda r, o: o.value["algorithm"])],
                "getIV": [
                    ov(
                        "",
                        lambda r, o: (
                            None
                            if o.value["options"] is None
                            else r.array(o.value["options"]["iv"])
                        ),
                    )
                ],
            },
        )
    )
    rt.register(
        JavaClass(
            "java.security.SecureRandom",
            constructors=[ov("", lambda r: JavaObject("java.security.SecureRandom"))],
            methods={
                "nextInt": [
                    ov("", lambda r, o: invoke("randomInt", {})),
                    ov(
                        "int", lambda r, o, bound: invoke("randomInt", {"bound": bound})
                    ),
                ],
                "nextBytes": [
                    ov(
                        "byte[]",
                        lambda r, o, data: data.__setitem__(
                            slice(None),
                            invoke("randomBytes", {"length": len(require(data))}),
                        ),
                    )
                ],
                "generateSeed": [
                    ov(
                        "int",
                        lambda r, o, size: r.array(
                            invoke("randomBytes", {"length": size})
                        ),
                    )
                ],
            },
            statics={
                "getInstance": [
                    ov("String", lambda r, algorithm: random_instance(algorithm))
                ]
            },
        )
    )


def random_instance(algorithm):
    # A named deterministic Java provider must not silently become OS randomness.
    if algorithm not in ("NativePRNG", "NativePRNGNonBlocking"):
        raise JavaError(
            "java.security.NoSuchAlgorithmException",
            "Unsupported SecureRandom provider: " + text(algorithm),
        )
    return JavaObject("java.security.SecureRandom")


def register_encodings(rt):
    def encoder(r, url=False, padding=True, mime=False):
        return JavaObject(
            "java.util.Base64.Encoder", {"url": url, "padding": padding, "mime": mime}
        )

    def encode(r, o, data):
        raw = coerce_bytes(require(data))
        output = (
            base64.urlsafe_b64encode(raw) if o.value["url"] else base64.b64encode(raw)
        ).decode("ascii")
        if not o.value["padding"]:
            output = output.rstrip("=")
        if o.value["mime"]:
            output = "\r\n".join(output[i : i + 76] for i in range(0, len(output), 76))
        return output

    def decode(r, o, value):
        value = value.value if isinstance(value, JavaObject) else value
        value = (
            value
            if isinstance(value, str)
            else coerce_bytes(require(value)).decode("ascii")
        )
        alphabet = r"A-Za-z0-9_\-" if o.value["url"] else "A-Za-z0-9+/"
        if o.value["mime"]:
            value = re.sub("[^" + alphabet + "=]", "", value)
        if (
            not re.fullmatch("[" + alphabet + "]*={0,2}", value)
            or len(value.rstrip("=")) % 4 == 1
        ):
            raise JavaError("IllegalArgumentException", "Invalid Base64 input")
        if "=" in value and len(value) % 4:
            raise JavaError("IllegalArgumentException", "Invalid Base64 padding")
        output = base64.b64decode(
            value + "=" * (-len(value) % 4),
            altchars=b"-_" if o.value["url"] else None,
            validate=True,
        )
        return r.array(signed_bytes(output))

    rt.register(
        JavaClass(
            "java.util.Base64.Encoder",
            methods={
                "encodeToString": [ov("byte[]", encode)],
                "encode": [
                    ov(
                        "byte[]",
                        lambda r, o, value: r.array(
                            list(encode(r, o, value).encode("ascii"))
                        ),
                    )
                ],
                "withoutPadding": [
                    ov(
                        "",
                        lambda r, o: encoder(r, o.value["url"], False, o.value["mime"]),
                    )
                ],
            },
        )
    )
    rt.register(
        JavaClass(
            "java.util.Base64.Decoder",
            methods={"decode": [ov("String", decode), ov("byte[]", decode)]},
        )
    )
    rt.register(
        JavaClass(
            "java.util.Base64",
            statics={
                "getEncoder": [ov("", encoder)],
                "getUrlEncoder": [ov("", lambda r: encoder(r, True))],
                "getMimeEncoder": [ov("", lambda r: encoder(r, mime=True))],
                "getDecoder": [
                    ov(
                        "",
                        lambda r: JavaObject(
                            "java.util.Base64.Decoder", {"url": False, "mime": False}
                        ),
                    )
                ],
                "getUrlDecoder": [
                    ov(
                        "",
                        lambda r: JavaObject(
                            "java.util.Base64.Decoder", {"url": True, "mime": False}
                        ),
                    )
                ],
                "getMimeDecoder": [
                    ov(
                        "",
                        lambda r: JavaObject(
                            "java.util.Base64.Decoder", {"url": False, "mime": True}
                        ),
                    )
                ],
            },
        )
    )

    def android_encode(r, data, flags):
        output = encode(r, encoder(r, bool(flags & 8), not bool(flags & 1)), data)
        if output and not flags & 2:
            newline = "\r\n" if flags & 4 else "\n"
            output = (
                newline.join(output[i : i + 76] for i in range(0, len(output), 76))
                + newline
            )
        return output

    def android_decode(r, data, flags):
        if isinstance(data, list):
            data = coerce_bytes(data).decode("ascii")
        return decode(
            r,
            JavaObject(
                "java.util.Base64.Decoder", {"url": bool(flags & 8), "mime": True}
            ),
            data,
        )

    rt.register(
        JavaClass(
            "android.util.Base64",
            constants={
                "DEFAULT": 0,
                "NO_PADDING": 1,
                "NO_WRAP": 2,
                "CRLF": 4,
                "URL_SAFE": 8,
            },
            statics={
                "decode": [
                    ov("String int", android_decode),
                    ov("byte[] int", android_decode),
                ],
                "encodeToString": [ov("byte[] int", android_encode)],
                "encode": [
                    ov(
                        "byte[] int",
                        lambda r, data, flags: r.array(
                            list(android_encode(r, data, flags).encode("ascii"))
                        ),
                    )
                ],
            },
        )
    )


def register_buffers(rt):
    buffer_name = "java.nio.ByteBuffer"

    def allocate(r, size):
        if not 0 <= size <= MAX_BYTES:
            raise JavaError("IllegalArgumentException", "Invalid ByteBuffer capacity")
        return JavaObject(
            buffer_name,
            {
                "array": r.array([0] * size),
                "position": 0,
                "limit": size,
                "order": "BIG_ENDIAN",
                "mark": None,
            },
        )

    def check(o, size, writing=False):
        state = o.value
        if state["position"] + size > state["limit"]:
            raise JavaError(
                "java.nio.BufferOverflowException"
                if writing
                else "java.nio.BufferUnderflowException",
                "Buffer bounds",
            )
        position = state["position"]
        state["position"] += size
        return position

    def put(r, o, data, start=0, size=None):
        raw = (
            [((data + 128) % 256) - 128]
            if isinstance(data, int)
            else signed_bytes(
                coerce_bytes(
                    bounds(
                        require(data),
                        start,
                        len(data) - start if size is None else size,
                    )
                )
            )
        )
        pos = check(o, len(raw), True)
        o.value["array"][pos : pos + len(raw)] = raw
        return o

    def put_int(r, o, value):
        raw = value.to_bytes(
            4, "little" if o.value["order"] == "LITTLE_ENDIAN" else "big", signed=True
        )
        return put(r, o, list(raw))

    def get_int(r, o):
        pos = check(o, 4)
        return int.from_bytes(
            coerce_bytes(o.value["array"][pos : pos + 4]),
            "little" if o.value["order"] == "LITTLE_ENDIAN" else "big",
            signed=True,
        )

    def get(r, o):
        return o.value["array"][check(o, 1)]

    def position(r, o, value):
        if not 0 <= value <= o.value["limit"]:
            raise JavaError("IllegalArgumentException", "Invalid buffer position")
        o.value["position"] = value
        if o.value["mark"] is not None and o.value["mark"] > value:
            o.value["mark"] = None
        return o

    def limit(r, o, value):
        if not 0 <= value <= len(o.value["array"]):
            raise JavaError("IllegalArgumentException", "Invalid buffer limit")
        o.value["limit"] = value
        position(r, o, min(value, o.value["position"]))
        return o

    def order(r, o, value):
        if value not in ("BIG_ENDIAN", "LITTLE_ENDIAN"):
            raise JavaError("IllegalArgumentException", "Invalid byte order")
        o.value["order"] = value
        return o

    def reset(r, o):
        if o.value["mark"] is None:
            raise JavaError("java.nio.InvalidMarkException", "Buffer mark not set")
        return position(r, o, o.value["mark"])

    def wrap(r, data):
        require(data)
        obj = allocate(r, 0)
        obj.value.update(array=data, limit=len(data))
        return obj

    rt.register(
        JavaClass(
            "java.nio.ByteOrder",
            constants={"BIG_ENDIAN": "BIG_ENDIAN", "LITTLE_ENDIAN": "LITTLE_ENDIAN"},
        )
    )
    rt.register(
        JavaClass(
            buffer_name,
            statics={"allocate": [ov("int", allocate)], "wrap": [ov("byte[]", wrap)]},
            methods={
                "putInt": [ov("int", put_int)],
                "getInt": [ov("", get_int)],
                "put": [ov("byte", put), ov("byte[]", put), ov("byte[] int int", put)],
                "get": [ov("", get)],
                "array": [ov("", lambda r, o: o.value["array"])],
                "capacity": [ov("", lambda r, o: len(o.value["array"]))],
                "remaining": [
                    ov("", lambda r, o: o.value["limit"] - o.value["position"])
                ],
                "hasRemaining": [
                    ov("", lambda r, o: o.value["limit"] > o.value["position"])
                ],
                "position": [
                    ov("", lambda r, o: o.value["position"]),
                    ov("int", position),
                ],
                "limit": [ov("", lambda r, o: o.value["limit"]), ov("int", limit)],
                "order": [ov("", lambda r, o: o.value["order"]), ov("String", order)],
                "mark": [
                    ov(
                        "",
                        lambda r, o: (o.value.update(mark=o.value["position"]), o)[1],
                    )
                ],
                "reset": [ov("", reset)],
                "flip": [
                    ov(
                        "",
                        lambda r, o: (
                            o.value.update(
                                limit=o.value["position"], position=0, mark=None
                            ),
                            o,
                        )[1],
                    )
                ],
                "clear": [
                    ov(
                        "",
                        lambda r, o: (
                            o.value.update(
                                limit=len(o.value["array"]), position=0, mark=None
                            ),
                            o,
                        )[1],
                    )
                ],
                "rewind": [
                    ov("", lambda r, o: (o.value.update(position=0, mark=None), o)[1])
                ],
            },
        )
    )

    def inflater(r, nowrap=False):
        return JavaObject(
            "java.util.zip.Inflater",
            {
                "engine": zlib.decompressobj(-15 if nowrap else 15),
                "nowrap": nowrap,
                "input": b"",
                "output": bytearray(),
                "ended": False,
            },
        )

    def active(o):
        if o.value["ended"]:
            raise JavaError("IllegalStateException", "Inflater has ended")
        return o.value

    def set_input(r, o, data, start=0, size=None):
        state = active(o)
        if state["input"]:
            raise JavaError(
                "IllegalStateException", "Inflater still has unconsumed input"
            )
        state["input"] = coerce_bytes(
            bounds(require(data), start, len(data) - start if size is None else size)
        )

    def inflate(r, o, target, start=0, size=None):
        state = active(o)
        size = len(require(target)) - start if size is None else size
        bounds(target, start, size)
        if size == 0:
            return 0
        try:
            output = state["engine"].decompress(state["input"], size)
        except zlib.error as exc:
            raise JavaError("java.util.zip.DataFormatException", str(exc)) from exc
        state["input"] = state["engine"].unconsumed_tail
        target[start : start + len(output)] = signed_bytes(output)
        return len(output)

    def inflater_reset(r, o):
        active(o)
        o.value = inflater(r, o.value["nowrap"]).value

    rt.register(
        JavaClass(
            "java.util.zip.Inflater",
            constructors=[ov("", inflater), ov("boolean", inflater)],
            methods={
                "setInput": [ov("byte[]", set_input), ov("byte[] int int", set_input)],
                "inflate": [ov("byte[]", inflate), ov("byte[] int int", inflate)],
                "finished": [ov("", lambda r, o: active(o)["engine"].eof)],
                "needsInput": [ov("", lambda r, o: not active(o)["input"])],
                "getRemaining": [
                    ov(
                        "",
                        lambda r, o: (
                            len(active(o)["input"])
                            + len(active(o)["engine"].unused_data)
                        ),
                    )
                ],
                "reset": [ov("", inflater_reset)],
                "end": [ov("", lambda r, o: o.value.update(ended=True))],
            },
        )
    )


def register_hutool(rt):
    rt.register(
        JavaClass(
            "cn.hutool.core.util.StrUtil",
            statics={
                "reverse": [ov("String", lambda r, value: require(value)[::-1])],
                "isEmpty": [
                    ov("String", lambda r, value: value is None or value == "")
                ],
                "isNotEmpty": [
                    ov("String", lambda r, value: value is not None and value != "")
                ],
                "isBlank": [
                    ov("String", lambda r, value: value is None or not value.strip())
                ],
                "trim": [
                    ov(
                        "String",
                        lambda r, value: None if value is None else value.strip(),
                    )
                ],
            },
        )
    )

    def random_int(r, *args):
        low, high = (
            (0, 2**31) if not args else ((0, args[0]) if len(args) == 1 else args)
        )
        if high <= low:
            raise JavaError(
                "IllegalArgumentException", "Random interval must be non-empty"
            )
        return low + secrets.randbelow(high - low)

    def letters(r, count):
        if not 0 <= count <= MAX_BYTES:
            raise JavaError("IllegalArgumentException", "Invalid random string length")
        return "".join(
            secrets.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(count)
        )

    rt.register(
        JavaClass(
            "cn.hutool.core.util.RandomUtil",
            statics={
                "randomInt": [
                    ov("", random_int),
                    ov("int", random_int),
                    ov("int int", random_int),
                ],
                "randomLetter": [ov("int", letters)],
            },
        )
    )

    def character(value):
        return chr(value) if isinstance(value, int) else require(value)

    tests = {
        "isAscii": lambda c: ord(c) < 128,
        "isAsciiPrintable": lambda c: 32 <= ord(c) < 127,
        "isAsciiControl": lambda c: ord(c) < 32 or ord(c) == 127,
        "isAsciiLetter": lambda c: "a" <= c <= "z" or "A" <= c <= "Z",
        "isAsciiLetterUpper": lambda c: "A" <= c <= "Z",
        "isAsciiLetterLower": lambda c: "a" <= c <= "z",
        "isAsciiNumber": lambda c: "0" <= c <= "9",
        "isBlankChar": lambda c: c.isspace() or c in "\ufeff\u200b\u0000",
    }

    def char_test(predicate):
        def call(r, value):
            value = character(value)
            if len(utf16(value)) != 1:
                raise JavaError("IllegalArgumentException", "Expected one Java char")
            return predicate(value)

        return call

    rt.register(
        JavaClass(
            "cn.hutool.core.util.CharUtil",
            statics={
                name: [
                    ov("char", char_test(predicate)),
                    ov("String", char_test(predicate)),
                ]
                for name, predicate in tests.items()
            },
        )
    )

    def digest(algorithm):
        def call(r, value):
            raw = (
                encoded(require(value))
                if isinstance(value, str)
                else coerce_bytes(require(value))
            )
            return hashlib.new(algorithm, raw).hexdigest()

        return call

    rt.register(
        JavaClass(
            "cn.hutool.crypto.digest.DigestUtil",
            statics={
                name + "Hex": [ov("String", digest(name)), ov("byte[]", digest(name))]
                for name in ("md5", "sha1", "sha256", "sha512")
            },
        )
    )

    def b64_encode(r, value):
        raw = (
            encoded(require(value))
            if isinstance(value, str)
            else coerce_bytes(require(value))
        )
        return base64.b64encode(raw).decode("ascii")

    def b64_decode(r, value):
        if isinstance(value, list):
            value = coerce_bytes(value).decode("ascii")
        try:
            return r.array(
                signed_bytes(base64.b64decode(require(value) + "=" * (-len(value) % 4)))
            )
        except ValueError as exc:
            raise JavaError("IllegalArgumentException", "Invalid Base64 input") from exc

    rt.register(
        JavaClass(
            "cn.hutool.core.codec.Base64",
            statics={
                "encode": [ov("String", b64_encode), ov("byte[]", b64_encode)],
                "encodeToString": [ov("byte[]", b64_encode)],
                "decode": [ov("String", b64_decode), ov("byte[]", b64_decode)],
                "decodeStr": [
                    ov("String", lambda r, value: decoded(b64_decode(r, value)))
                ],
            },
        )
    )

    def unzip_gzip(r, value):
        engine = zlib.decompressobj(16 + zlib.MAX_WBITS)
        data = engine.decompress(coerce_bytes(require(value)), MAX_BYTES + 1)
        if len(data) > MAX_BYTES or not engine.eof:
            raise JavaError("java.io.IOException", "Invalid or oversized gzip data")
        return r.array(signed_bytes(data))

    rt.register(
        JavaClass(
            "cn.hutool.core.util.ZipUtil",
            statics={
                "gzip": [
                    ov(
                        "String",
                        lambda r, value: r.array(
                            signed_bytes(
                                gzip.compress(encoded(require(value)), mtime=0)
                            )
                        ),
                    ),
                    ov(
                        "byte[]",
                        lambda r, value: r.array(
                            signed_bytes(
                                gzip.compress(coerce_bytes(require(value)), mtime=0)
                            )
                        ),
                    ),
                ],
                "unGzip": [
                    ov("byte[]", unzip_gzip),
                    ov(
                        "byte[] String",
                        lambda r, value, cs: decoded(unzip_gzip(r, value), require(cs)),
                    ),
                ],
            },
        )
    )
