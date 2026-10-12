"""Registered Hutool symmetric crypto members backed by existing cipher primitives.

No source names, URLs, application state, or response shapes participate here.
Only the declared byte/string methods and constructors are supported; missing
stream/provider/enum APIs continue to fail explicitly through the Java runtime.
"""

import base64
import secrets

from .java_primitives import MAX_BYTES, cipher, signed_bytes
from .java_runtime import JavaClass, JavaError, JavaObject
from .java_runtime import overload as ov
from .symmetric_crypto import SymmetricCrypto, base64_to_bytes, coerce_bytes, looks_hex


def register_hutool_crypto(rt):
    from .java_classes import decoded, encoded, require

    base = "cn.hutool.crypto.symmetric.SymmetricCrypto"
    des = "cn.hutool.crypto.symmetric.DES"

    def crypto_error(exc):
        return JavaError("cn.hutool.crypto.CryptoException", str(exc))

    def construct(r, name, algorithm, key=None, iv=None):
        try:
            algorithm = require(algorithm)
            head, *tail = algorithm.split("/")
            head = {"AES": "AES", "DES": "DES", "DESEDE": "DESede"}.get(
                head.upper(), head
            )
            algorithm = "/".join([head, *tail])
            lengths = {"AES": 16, "DES": 8, "DESede": 24}
            if head not in lengths:
                raise ValueError("Unsupported Hutool symmetric algorithm: " + head)
            if isinstance(key, JavaObject):
                key_object = key
                raw = key.value["bytes"]
                if key.value["algorithm"].upper() != head.upper():
                    raise ValueError("SecretKey algorithm does not match cipher")
            else:
                raw = (
                    secrets.token_bytes(lengths[head])
                    if key is None
                    else coerce_bytes(key)
                )
                if head in ("DES", "DESede"):
                    if len(raw) < lengths[head]:
                        raise ValueError("DES key is too short")
                    # DESKeySpec + SecretKeyFactory take the first key bytes
                    # and normalize odd parity, unlike SecretKeySpec input.
                    raw = bytes(
                        (b & 0xFE) | (1 ^ ((b & 0xFE).bit_count() & 1))
                        for b in raw[: lengths[head]]
                    )
                key_object = JavaObject(
                    "javax.crypto.spec.SecretKeySpec", {"bytes": raw, "algorithm": head}
                )
            transformation = (
                algorithm if "/" in algorithm else algorithm + "/ECB/PKCS5Padding"
            )
            zero_padding = transformation.endswith("/ZeroPadding")
            effective = transformation.replace("/ZeroPadding", "/NoPadding")
            SymmetricCrypto(effective, raw)  # Validate before publishing a handle.
            if isinstance(iv, JavaObject):
                iv = iv.value["iv"]
            raw_iv = None if iv is None else coerce_bytes(iv)
            return JavaObject(
                name,
                {
                    "algorithm": effective,
                    "key": key_object,
                    "iv": raw_iv,
                    "zeroPadding": zero_padding,
                },
            )
        except JavaError:
            raise
        except (ValueError, TypeError, KeyError) as exc:
            raise crypto_error(exc) from exc

    def run(o, value, mode, charset="UTF-8"):
        require(value)
        try:
            if isinstance(value, str):
                raw = (
                    encoded(value, charset)
                    if mode == 1
                    else (
                        bytes.fromhex(value)
                        if looks_hex(value)
                        else base64_to_bytes(value)
                    )
                )
            else:
                raw = coerce_bytes(value)
            if len(raw) > MAX_BYTES:
                raise JavaError("OutOfMemoryError", "Crypto input exceeds host limit")
            state = o.value
            block = 16 if state["key"].value["algorithm"] == "AES" else 8
            iv = state["iv"]
            if state["algorithm"].split("/")[1].upper() != "ECB" and iv is None:
                if mode == 2:
                    raise ValueError("Decrypt requires explicit IV parameters")
                iv = secrets.token_bytes(block)
            if state["zeroPadding"] and mode == 1:
                raw += b"\x00" * (-len(raw) % block)
            output = cipher(
                {
                    "algorithm": state["algorithm"],
                    "mode": mode,
                    "key": state["key"].value["bytes"],
                    "iv": iv,
                    "data": raw,
                }
            )
            return (
                output.rstrip(b"\x00") if state["zeroPadding"] and mode == 2 else output
            )
        except JavaError:
            raise
        except (ValueError, TypeError) as exc:
            raise crypto_error(exc) from exc

    def set_iv(r, o, value):
        value = require(value)
        o.value["iv"] = (
            value.value["iv"] if isinstance(value, JavaObject) else coerce_bytes(value)
        )
        return o

    methods = {}
    for name, convert in (
        ("encrypt", lambda r, data: r.array(signed_bytes(data))),
        ("encryptHex", lambda r, data: data.hex()),
        ("encryptBase64", lambda r, data: base64.b64encode(data).decode("ascii")),
    ):

        def encrypt(r, o, value, charset="UTF-8", _convert=convert):
            return _convert(r, run(o, value, 1, charset))

        methods[name] = [
            ov("byte[]", encrypt),
            ov("String", encrypt),
            ov("String String", encrypt),
        ]
    methods.update(
        {
            "decrypt": [
                ov(
                    "byte[]",
                    lambda r, o, value: r.array(signed_bytes(run(o, value, 2))),
                ),
                ov(
                    "String",
                    lambda r, o, value: r.array(signed_bytes(run(o, value, 2))),
                ),
            ],
            "decryptStr": [
                ov("byte[]", lambda r, o, value: decoded(run(o, value, 2))),
                ov("String", lambda r, o, value: decoded(run(o, value, 2))),
            ],
            "getSecretKey": [ov("", lambda r, o: o.value["key"])],
            "setIv": [
                ov("byte[]", set_iv),
                ov("javax.crypto.spec.IvParameterSpec", set_iv),
            ],
            "setParams": [ov("javax.crypto.spec.IvParameterSpec", set_iv)],
        }
    )
    rt.register(
        JavaClass(
            base,
            methods=methods,
            constructors=[
                ov("String", lambda r, algorithm: construct(r, base, algorithm)),
                ov(
                    "String byte[]",
                    lambda r, algorithm, key: construct(r, base, algorithm, key),
                ),
                ov(
                    "String javax.crypto.SecretKey",
                    lambda r, algorithm, key: construct(r, base, algorithm, key),
                ),
                ov(
                    "String javax.crypto.SecretKey javax.crypto.spec.IvParameterSpec",
                    lambda r, algorithm, key, iv: construct(
                        r, base, algorithm, key, iv
                    ),
                ),
            ],
        )
    )
    rt.register(
        JavaClass(
            des,
            parents=(base,),
            constructors=[
                ov("", lambda r: construct(r, des, "DES")),
                ov("byte[]", lambda r, key: construct(r, des, "DES", key)),
                ov(
                    "String String",
                    lambda r, mode, padding: construct(r, des, f"DES/{mode}/{padding}"),
                ),
                ov(
                    "String String byte[]",
                    lambda r, mode, padding, key: construct(
                        r, des, f"DES/{mode}/{padding}", key
                    ),
                ),
                ov(
                    "String String byte[] byte[]",
                    lambda r, mode, padding, key, iv: construct(
                        r, des, f"DES/{mode}/{padding}", key, iv
                    ),
                ),
                ov(
                    "String String javax.crypto.SecretKey",
                    lambda r, mode, padding, key: construct(
                        r, des, f"DES/{mode}/{padding}", key
                    ),
                ),
                ov(
                    "String String javax.crypto.SecretKey javax.crypto.spec.IvParameterSpec",
                    lambda r, mode, padding, key, iv: construct(
                        r, des, f"DES/{mode}/{padding}", key, iv
                    ),
                ),
            ],
        )
    )
