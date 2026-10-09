"""Explicit RSA key and signature contracts, independent of source/site state."""

from Crypto.Hash import MD5, SHA1, SHA224, SHA256, SHA384, SHA512
from Crypto.IO import PKCS8
from Crypto.PublicKey import RSA
from Crypto.Signature import pkcs1_15
from Crypto.Util.asn1 import DerSequence

from .java_primitives import MAX_BYTES, signed_bytes
from .java_runtime import JavaClass, JavaError, JavaObject
from .java_runtime import overload as ov
from .symmetric_crypto import coerce_bytes


def register_security(rt):
    from .java_classes import bounds, require

    rt.register(JavaClass("java.security.spec.KeySpec"))
    rt.register(
        JavaClass(
            "java.security.spec.EncodedKeySpec",
            parents=("java.security.spec.KeySpec",),
            methods={
                "getEncoded": [
                    ov("", lambda r, o: r.array(signed_bytes(o.value["encoded"])))
                ],
                "getFormat": [ov("", lambda r, o: o.value["format"])],
            },
        )
    )
    for name, fmt in (
        ("PKCS8EncodedKeySpec", "PKCS#8"),
        ("X509EncodedKeySpec", "X.509"),
    ):
        full = "java.security.spec." + name
        rt.register(
            JavaClass(
                full,
                parents=("java.security.spec.EncodedKeySpec",),
                constructors=[
                    ov(
                        "byte[]",
                        lambda r, data, cls=full, format_=fmt: JavaObject(
                            cls,
                            {"encoded": coerce_bytes(require(data)), "format": format_},
                        ),
                    )
                ],
            )
        )

    for interface in ("PrivateKey", "PublicKey"):
        rt.register(
            JavaClass("java.security." + interface, parents=("java.security.Key",))
        )
        rt.register(
            JavaClass(
                "viewer.java.RSA" + interface,
                parents=("java.security." + interface,),
                methods={
                    "getAlgorithm": [ov("", lambda r, o: "RSA")],
                    "getFormat": [
                        ov(
                            "",
                            lambda r, o: "PKCS#8" if o.value.has_private() else "X.509",
                        )
                    ],
                    "getEncoded": [
                        ov(
                            "",
                            lambda r, o: r.array(
                                signed_bytes(o.value.export_key(format="DER", pkcs=8))
                            ),
                        )
                    ],
                },
            )
        )

    def factory(r, algorithm):
        if require(algorithm).upper() != "RSA":
            raise JavaError("java.security.NoSuchAlgorithmException", algorithm)
        return JavaObject("java.security.KeyFactory", "RSA")

    def key(r, o, spec, private):
        data = require(spec).value["encoded"]
        try:
            if private:
                oid, _, _ = PKCS8.unwrap(data)
                if oid != "1.2.840.113549.1.1.1":
                    raise ValueError("Not an RSA PKCS#8 key")
            else:
                structure = DerSequence().decode(data)
                if len(structure) != 2 or not isinstance(structure[0], bytes):
                    raise ValueError("Not an X.509 SubjectPublicKeyInfo")
            parsed = RSA.import_key(data)
            if parsed.has_private() != private:
                raise ValueError("Wrong RSA key kind")
        except (ValueError, TypeError, IndexError) as exc:
            raise JavaError(
                "java.security.spec.InvalidKeySpecException", "Invalid RSA key encoding"
            ) from exc
        return JavaObject(
            "viewer.java.RSAPrivateKey" if private else "viewer.java.RSAPublicKey",
            parsed,
        )

    rt.register(
        JavaClass(
            "java.security.KeyFactory",
            statics={"getInstance": [ov("String", factory)]},
            methods={
                "getAlgorithm": [ov("", lambda r, o: o.value)],
                "generatePrivate": [
                    ov(
                        "java.security.spec.PKCS8EncodedKeySpec",
                        lambda r, o, s: key(r, o, s, True),
                    )
                ],
                "generatePublic": [
                    ov(
                        "java.security.spec.X509EncodedKeySpec",
                        lambda r, o, s: key(r, o, s, False),
                    )
                ],
            },
        )
    )

    hashes = {
        "MD5": MD5,
        "SHA1": SHA1,
        "SHA224": SHA224,
        "SHA256": SHA256,
        "SHA384": SHA384,
        "SHA512": SHA512,
    }

    def signature(r, algorithm):
        name = require(algorithm).upper()
        digest = hashes.get(name[:-7]) if name.endswith("WITHRSA") else None
        if digest is None:
            raise JavaError("java.security.NoSuchAlgorithmException", algorithm)
        return JavaObject(
            "java.security.Signature",
            {
                "algorithm": algorithm,
                "hash": digest,
                "key": None,
                "mode": None,
                "data": bytearray(),
            },
        )

    def init(r, o, key_, mode):
        key_ = require(key_)
        expected = (
            "viewer.java.RSAPrivateKey"
            if mode == "sign"
            else "viewer.java.RSAPublicKey"
        )
        if key_.class_name != expected:
            raise JavaError(
                "java.security.InvalidKeyException", "Unsupported signature key"
            )
        o.value.update(key=key_.value, mode=mode, data=bytearray())

    def check(o, mode=None):
        if o.value["mode"] is None or (mode is not None and o.value["mode"] != mode):
            raise JavaError(
                "java.security.SignatureException",
                "Signature is not initialized for this operation",
            )

    def update(r, o, data, offset=0, length=None):
        check(o)
        raw = (
            bytes([data & 255])
            if isinstance(data, int)
            else coerce_bytes(require(data))
        )
        raw = bounds(raw, offset, len(raw) - offset if length is None else length)
        if len(raw) + len(o.value["data"]) > MAX_BYTES:
            raise JavaError("OutOfMemoryError", "Signature input exceeds host limit")
        o.value["data"].extend(raw)

    def sign(r, o, output=None, offset=0, length=None):
        check(o, "sign")
        try:
            value = pkcs1_15.new(o.value["key"]).sign(
                o.value["hash"].new(bytes(o.value["data"]))
            )
        except ValueError as exc:
            raise JavaError(
                "java.security.SignatureException", "RSA key too short for digest"
            ) from exc
        if output is not None:
            bounds(output, offset, length)
            if length < len(value):
                raise JavaError(
                    "java.security.SignatureException", "Output buffer is too small"
                )
            output[offset : offset + len(value)] = signed_bytes(value)
        o.value["data"].clear()
        return len(value) if output is not None else r.array(signed_bytes(value))

    def verify(r, o, data, offset=0, length=None):
        check(o, "verify")
        raw = coerce_bytes(require(data))
        raw = bounds(raw, offset, len(raw) - offset if length is None else length)
        digest = o.value["hash"].new(bytes(o.value["data"]))
        o.value["data"].clear()
        try:
            pkcs1_15.new(o.value["key"]).verify(digest, raw)
            return True
        except (ValueError, TypeError):
            return False

    rt.register(
        JavaClass(
            "java.security.Signature",
            statics={"getInstance": [ov("String", signature)]},
            methods={
                "getAlgorithm": [ov("", lambda r, o: o.value["algorithm"])],
                "initSign": [
                    ov(
                        "java.security.PrivateKey",
                        lambda r, o, k: init(r, o, k, "sign"),
                    )
                ],
                "initVerify": [
                    ov(
                        "java.security.PublicKey",
                        lambda r, o, k: init(r, o, k, "verify"),
                    )
                ],
                "update": [
                    ov("byte", update),
                    ov("byte[]", update),
                    ov("byte[] int int", update),
                ],
                "sign": [
                    ov("", sign),
                    ov(
                        "byte[] int int",
                        lambda r, o, a, start, n: sign(r, o, require(a), start, n),
                    ),
                ],
                "verify": [ov("byte[]", verify), ov("byte[] int int", verify)],
            },
        )
    )
