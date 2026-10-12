"""Java standard-library primitives used by Rhino source scripts.

This module implements operations on byte arrays, independent of source URLs,
response schemas, plugins and the application database.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import zlib

from .symmetric_crypto import SymmetricCrypto, coerce_bytes

MAX_BYTES = 16 * 1024 * 1024


def signed_bytes(data: bytes) -> list[int]:
    return [value if value < 128 else value - 256 for value in data]


def hash_name(value: str) -> str:
    name = str(value).lower().removeprefix("hmac")
    sha3 = name.startswith(("sha3-", "sha3_"))
    name = name.replace("-", "")
    if sha3:
        name = "sha3_" + name[4:].lstrip("_")
    if name not in {
        "md5",
        "sha1",
        "sha224",
        "sha256",
        "sha384",
        "sha512",
        "sha3_224",
        "sha3_256",
        "sha3_384",
        "sha3_512",
    }:
        raise ValueError(f"Unsupported MessageDigest/Mac algorithm: {value}")
    return name


def cipher(parameters: dict) -> bytes:
    from Crypto.Cipher import AES, ChaCha20_Poly1305

    transformation = str(parameters["algorithm"])
    mode = int(parameters["mode"])
    if mode not in (1, 2):
        raise ValueError("Cipher requires ENCRYPT_MODE or DECRYPT_MODE")
    key = coerce_bytes(parameters["key"])
    data = coerce_bytes(parameters["data"])
    iv = coerce_bytes(parameters.get("iv"))
    aad = coerce_bytes(parameters.get("aad"))
    authenticated = transformation.upper() in {"AES/GCM/NOPADDING", "CHACHA20-POLY1305"}
    if authenticated:
        bits = int(parameters.get("tagBits", 128))
        if bits % 8 or not 32 <= bits <= 128:
            raise ValueError("Invalid authentication tag length")
        tag_length = bits // 8
        if transformation.upper() == "AES/GCM/NOPADDING":
            engine = AES.new(key, AES.MODE_GCM, nonce=iv, mac_len=tag_length)
        else:
            if tag_length != 16:
                raise ValueError("ChaCha20-Poly1305 requires a 128-bit tag")
            engine = ChaCha20_Poly1305.new(key=key, nonce=iv)
        engine.update(aad)
        if mode == 1:
            ciphertext, tag = engine.encrypt_and_digest(data)
            return ciphertext + tag
        if len(data) < tag_length:
            raise ValueError("Ciphertext is shorter than the authentication tag")
        return engine.decrypt_and_verify(data[:-tag_length], data[-tag_length:])

    algorithm = transformation.split("/")[0].upper()
    lengths = {"AES": {16, 24, 32}, "DES": {8}, "DESEDE": {16, 24}}
    if algorithm not in lengths or len(key) not in lengths[algorithm]:
        raise ValueError("Invalid SecretKeySpec algorithm or key length")
    engine = SymmetricCrypto(transformation, key)
    engine.set_iv(iv)
    return engine.encrypt(data) if mode == 1 else engine.decrypt(data)


def invoke(operation: str, parameters: dict):
    """Return scalar data or signed Java bytes for the JS transport."""
    if operation == "digest":
        return signed_bytes(
            hashlib.new(
                hash_name(parameters["algorithm"]), coerce_bytes(parameters.get("data"))
            ).digest()
        )
    if operation == "hmac":
        return signed_bytes(
            hmac.digest(
                coerce_bytes(parameters["key"]),
                coerce_bytes(parameters.get("data")),
                hash_name(parameters["algorithm"]),
            )
        )
    if operation == "randomBytes":
        length = int(parameters["length"])
        if not 0 <= length <= MAX_BYTES:
            raise ValueError("Invalid SecureRandom byte count")
        return signed_bytes(secrets.token_bytes(length))
    if operation == "randomInt":
        bound = parameters.get("bound")
        if bound is None:
            value = secrets.randbits(32)
            return value if value < 2**31 else value - 2**32
        bound = int(bound)
        if not 0 < bound <= 2**31 - 1:
            raise ValueError("SecureRandom.nextInt bound must be positive")
        return secrets.randbelow(bound)
    if operation == "cipher":
        return signed_bytes(cipher(parameters))
    if operation == "sleep":
        milliseconds = float(parameters["milliseconds"])
        if not 0 <= milliseconds <= 45000:
            raise ValueError("Thread.sleep exceeds the host wait limit (45000 ms)")
        time.sleep(milliseconds / 1000)
        return None
    if operation == "inflate":
        engine = zlib.decompressobj(
            -zlib.MAX_WBITS if parameters.get("nowrap") else zlib.MAX_WBITS
        )
        output = engine.decompress(coerce_bytes(parameters["data"]), MAX_BYTES + 1)
        if len(output) > MAX_BYTES or engine.unconsumed_tail:
            raise ValueError("Inflater output exceeds the configured memory limit")
        return {"bytes": signed_bytes(output), "finished": engine.eof}
    raise ValueError(f"Unsupported Java primitive operation: {operation}")
