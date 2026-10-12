# -*- coding: utf-8 -*-
"""Legado 对称/非对称加密桥（MD3 `help/crypto` 契约）。

契约来源（只读参考 `legado-with-MD3-main`）：
- ``SymmetricCryptoAndroid.kt``：transformation 不含 ``/`` 时补
  ``/ECB/PKCS5Padding``；DES key>8 截 8、DESede key>24 截 24；
  ``decrypt(String)`` 先按 isHex+偶长判 hex、否则按 Base64（含 UrlSafe
  回退）；encrypt/decrypt/encryptBase64/encryptHex/encryptStr/
  decryptStr/decryptHex/decryptBase64 全方法面。
- ``JsEncodeUtils.kt``：createSymmetricCrypto 四种重载（key/iv 均可为
  String 或字节数组）、digestHex/digestBase64Str/HMacHex/HMacBase64、
  createAsymmetricCrypto/createSign、aes*/des*/tripleDES* 直呼旧方法。
- ``AsymmetricCrypto.kt``/``Sign.kt``：RSA 按块切分（密钥长度-11 /
  OAEP 按 hash 尺寸收缩）、key 算法名取 ``with`` 后缀、ECDSA→EC。

JS 边界：字节数组统一以 JSON 数字数组跨桥（JS 门面还原为真数组），
实例经 handle 注册表复用（同一 transformation/key/iv 幂等）。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac as _hmac
import json
import re
import threading

try:  # pycryptodome（backend/requirements.txt 已声明）
    from Crypto.Cipher import AES, DES, DES3, PKCS1_OAEP, PKCS1_v1_5
    from Crypto.Hash import MD5, SHA1, SHA224, SHA256, SHA384, SHA512
    from Crypto.PublicKey import ECC, RSA
    from Crypto.Signature import DSS, pkcs1_15

    _CRYPTO_AVAILABLE = True
except Exception:  # noqa: BLE001 - 显式能力缺失
    _CRYPTO_AVAILABLE = False

_CRYPTO_HINT = (
    "后端缺少 pycryptodome，加密能力不可用；请在 backend 环境安装："
    "uv pip install pycryptodome（或 pip install pycryptodome）"
)


def _require_crypto():
    if not _CRYPTO_AVAILABLE:
        raise RuntimeError(_CRYPTO_HINT)


_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")


def coerce_bytes(value, *, name: str = "data") -> bytes:
    """key/iv/data 统一转字节：bytes 原样；list/tuple 按无符号字节；
    str 按 UTF-8（MD3 ``encodeToByteArray`` 语义）。"""
    if value is None:
        return b""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, (list, tuple)):
        try:
            return bytes(int(b) & 0xFF for b in value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name} 不是合法字节数组: {exc}") from exc
    return str(value).encode("utf-8")


def base64_to_bytes(data: str) -> bytes:
    """MD3 ``String.base64ToByteArray``：去空白，标准库失败回退 UrlSafe。"""
    normalized = re.sub(r"\s", "", data)
    padded = normalized + "=" * (-len(normalized) % 4)
    try:
        return base64.b64decode(padded)
    except (binascii.Error, ValueError):
        return base64.urlsafe_b64decode(padded)


def looks_hex(data: str) -> bool:
    return bool(data) and len(data) % 2 == 0 and bool(_HEX_RE.fullmatch(data))


class SymmetricCrypto:
    """JCA transformation 对称加密（AES/DES/DESede；ECB/CBC/CTR/CFB/OFB）。

    padding 仅支持 PKCS5/PKCS7（块尺寸按算法）与 NoPadding；其余显式报错。
    """

    _ALGORITHMS = ("AES", "DES", "DESede")

    def __init__(self, transformation: str, key=None) -> None:
        _require_crypto()
        self.transformation = str(transformation or "").strip() or "AES"
        head = self.transformation.split("/")[0].upper()
        alias = {"DESEDE": "DESede", "TRIPLEDES": "DESede", "3DES": "DESede"}
        self.key_algorithm = alias.get(head, head)
        if self.key_algorithm not in self._ALGORITHMS:
            raise ValueError(
                f"不支持的对称加密算法：{transformation}（支持 AES/DES/DESede）"
            )
        parts = self.transformation.split("/")
        self.mode = parts[1].upper() if len(parts) > 1 else "ECB"
        self.padding = (parts[2] if len(parts) > 2 else "PKCS5Padding").upper()
        self.key = self._normalized_key(coerce_bytes(key, name="key"))
        self.iv: bytes | None = None
        self._block = 16 if self.key_algorithm == "AES" else 8
        self._cipher_module = {"AES": AES, "DES": DES, "DESede": DES3}[
            self.key_algorithm
        ]
        self._new_cipher(1)  # 算法/模式/密钥长度校验前移

    # ------------------------------------------------------------- key/iv
    def _normalized_key(self, key: bytes) -> bytes:
        # MD3 SymmetricCryptoAndroid.normalizedKey
        if self.key_algorithm == "DES" and len(key) > 8:
            return key[:8]
        if self.key_algorithm == "DESede" and len(key) > 24:
            return key[:24]
        return key

    def set_iv(self, iv) -> "SymmetricCrypto":
        data = coerce_bytes(iv, name="iv")
        self.iv = data or None
        return self

    # ------------------------------------------------------------ cipher
    def _mode_kwargs(self):
        mod = self._cipher_module
        if self.mode == "ECB":
            return {}
        iv = self.iv if self.iv is not None else b"\x00" * mod.block_size
        if self.mode in {"CBC", "CFB", "OFB"}:
            return {"iv": iv}
        if self.mode == "CTR":
            if self.iv is not None:
                return {"nonce": b"", "initial_value": int.from_bytes(iv, "big")}
            return {"nonce": b"\x00" * (mod.block_size - 1)}
        raise ValueError(f"不支持的对称加密模式：{self.mode}")

    def _new_cipher(self, op: int):
        try:
            return self._cipher_module.new(
                self.key,
                getattr(self._cipher_module, f"MODE_{self.mode}"),
                **self._mode_kwargs(),
            )
        except ValueError as exc:
            # Java JCA 接受退化 3DES（K1=K2=K3，等效单重 DES）；
            # pycryptodome 拒绝——按 Java 行为回退单重 DES。
            if self.key_algorithm == "DESede" and "degenerate" in str(exc):
                return DES.new(
                    self.key[:8],
                    getattr(DES, f"MODE_{self.mode}"),
                    **self._mode_kwargs(),
                )
            raise

    # ---------------------------------------------------------- padding
    def _pad(self, data: bytes) -> bytes:
        if self.padding in {"PKCS5PADDING", "PKCS7PADDING"}:
            pad = self._block - len(data) % self._block
            return data + bytes([pad]) * pad
        if self.padding in {"NOPADDING", ""}:
            if len(data) % self._block:
                raise ValueError(
                    f"{self.key_algorithm} NoPadding 输入必须是 {self._block} 的倍数"
                )
            return data
        raise ValueError(f"不支持的填充方式：{self.padding}")

    def _unpad(self, data: bytes) -> bytes:
        if self.padding in {"PKCS5PADDING", "PKCS7PADDING"} and data:
            pad = data[-1]
            if 1 <= pad <= len(data) and data[-pad:] == bytes([pad]) * pad:
                return data[:-pad]
            raise ValueError("PKCS#5/#7 去填充失败（密钥或数据错误）")
        return data

    # ------------------------------------------------------------ public
    def encrypt(self, data) -> bytes:
        cipher = self._new_cipher(1)
        return cipher.encrypt(self._pad(coerce_bytes(data)))

    def decrypt(self, data) -> bytes:
        cipher = self._new_cipher(2)
        return self._unpad(cipher.decrypt(coerce_bytes(data)))

    def decrypt_str_auto(self, data: str) -> bytes:
        """MD3 decrypt(String)：hex 优先识别，否则 Base64。"""
        s = str(data)
        if looks_hex(s):
            return self.decrypt(bytes.fromhex(s))
        return self.decrypt(base64_to_bytes(s))

    def encrypt_hex(self, data) -> str:
        return self.encrypt(data).hex()

    def encrypt_base64(self, data) -> str:
        return base64.b64encode(self.encrypt(data)).decode("ascii")

    def decrypt_str(self, data) -> str:
        raw = (
            self.decrypt_str_auto(data) if isinstance(data, str) else self.decrypt(data)
        )
        return raw.decode("utf-8", "replace")


# ------------------------------------------------------------------ 注册表
_HANDLE_LOCK = threading.Lock()
_SYMMETRIC: dict[str, SymmetricCrypto] = {}
_ASYMMETRIC: dict[str, dict] = {}
_SIGN: dict[str, dict] = {}
_HANDLE_CAP = 128


def _register(registry: dict, value, key_material: str) -> str:
    handle = hashlib.sha256(key_material.encode("utf-8")).hexdigest()[:16]
    with _HANDLE_LOCK:
        registry[handle] = value
        while len(registry) > _HANDLE_CAP:
            registry.pop(next(iter(registry)))
    return handle


def create_symmetric(transformation, key, iv=None) -> str:
    """createSymmetricCrypto：key/iv 为 None 时随机密钥（MD3 语义）。"""
    _require_crypto()
    key_bytes = coerce_bytes(key) if key is not None else None
    if key_bytes is None:
        if "DES" in str(transformation).upper():
            key_bytes = DES.get_random_bytes(8)
        else:
            key_bytes = AES.get_random_bytes(16)
    crypto = SymmetricCrypto(transformation, key_bytes)
    if iv:
        crypto.set_iv(coerce_bytes(iv))
    material = json.dumps(
        [
            crypto.transformation,
            key_bytes.hex(),
            crypto.iv.hex() if crypto.iv is not None else "",
        ],
        ensure_ascii=False,
    )
    return _register(_SYMMETRIC, crypto, material)


def get_symmetric(handle: str) -> SymmetricCrypto:
    crypto = _SYMMETRIC.get(str(handle))
    if crypto is None:
        raise RuntimeError(f"对称加密句柄失效：{handle}")
    return crypto


def set_symmetric_iv(handle: str, iv) -> None:
    get_symmetric(handle).set_iv(coerce_bytes(iv))


def _data_bytes(data, charset=None) -> bytes:
    if isinstance(data, (list, tuple)):
        return bytes(int(b) & 0xFF for b in data)
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    text = str(data)
    stripped = text.lstrip()
    if stripped.startswith("[") and stripped.endswith("]"):
        # JS 门面把字节数组跨桥成 JSON 串（quickjs 参数边界）
        try:
            parsed = json.loads(stripped)
        except ValueError:
            parsed = None
        if isinstance(parsed, list):
            return bytes(int(b) & 0xFF for b in parsed)
    if charset:
        try:
            return text.encode(str(charset))
        except (LookupError, UnicodeError):
            return text.encode("utf-8")
    return text.encode("utf-8")


# --------------------------------------------------------------- digest/hmac
def _hash_name(algorithm: str) -> str:
    name = str(algorithm or "MD5").replace("-", "").replace("/", "").lower()
    if name not in {"md5", "sha1", "sha224", "sha256", "sha384", "sha512"}:
        raise ValueError(f"不支持的摘要算法：{algorithm}")
    return name


def digest_hex(data, algorithm: str = "MD5") -> str:
    return hashlib.new(_hash_name(algorithm), coerce_bytes(data)).hexdigest()


def digest_base64(data, algorithm: str = "MD5") -> str:
    return base64.b64encode(
        hashlib.new(_hash_name(algorithm), coerce_bytes(data)).digest()
    ).decode("ascii")


def hmac_hex(data, algorithm: str, key) -> str:
    return _hmac.new(
        coerce_bytes(key, name="key"), coerce_bytes(data), _hash_name(algorithm)
    ).hexdigest()


def hmac_base64(data, algorithm: str, key) -> str:
    return base64.b64encode(
        _hmac.new(
            coerce_bytes(key, name="key"), coerce_bytes(data), _hash_name(algorithm)
        ).digest()
    ).decode("ascii")


# ------------------------------------------------------------- RSA/EC 与签名
def _key_algorithm_of(transformation: str) -> str:
    # MD3：key 算法名取 transformation 末个 "with" 之后（ECDSA→EC）
    name = str(transformation).split("/")[0]
    sep = name.lower().rfind("with")
    key_name = name[sep + 4 :] if sep >= 0 else name
    return "EC" if key_name.upper() == "ECDSA" else key_name.upper()


def _decode_key_text(key) -> bytes:
    """String key：hex（偶长全 hex）或 Base64（含 UrlSafe）→ DER；
    字节数组直接按 DER。MD3 走 encodeToByteArray，但社区书源普遍传
    Base64 串，hutool 历史契约也是自动识别——两者都兼容。"""
    if isinstance(key, (list, tuple, bytes, bytearray)):
        return coerce_bytes(key)
    text = re.sub(r"\s", "", str(key))
    if looks_hex(text):
        return bytes.fromhex(text)
    return base64_to_bytes(text.replace("-", "+").replace("_", "/"))


def _oaep_hash(transformation: str):
    up = transformation.upper()
    for token, mod in (
        ("SHA-512", SHA512),
        ("SHA512", SHA512),
        ("SHA-384", SHA384),
        ("SHA384", SHA384),
        ("SHA-224", SHA224),
        ("SHA224", SHA224),
        ("SHA-256", SHA256),
        ("SHA256", SHA256),
        ("SHA-1", SHA1),
        ("SHA1", SHA1),
    ):
        if token in up:
            return mod
    return SHA1


def create_asymmetric(transformation: str) -> str:
    """createAsymmetricCrypto：构造时生成随机密钥对（MD3 init 语义）。"""
    _require_crypto()
    key_alg = _key_algorithm_of(transformation)
    if key_alg == "RSA":
        pair = RSA.generate(2048)
        state = {
            "alg": str(transformation),
            "private": pair,
            "public": pair.publickey(),
        }
    elif key_alg == "EC":
        pair = ECC.generate(curve="P-256")
        state = {
            "alg": str(transformation),
            "private": pair,
            "public": pair.public_key(),
        }
    else:
        raise ValueError(f"不支持的非对称算法：{transformation}（支持 RSA/EC）")
    return _register(_ASYMMETRIC, state, repr(state["private"]))


def get_asymmetric(handle: str) -> dict:
    state = _ASYMMETRIC.get(str(handle))
    if state is None:
        raise RuntimeError(f"非对称加密句柄失效：{handle}")
    return state


def asym_set_key(handle: str, key, private: bool) -> None:
    state = get_asymmetric(handle)
    key_alg = _key_algorithm_of(state["alg"])
    der = _decode_key_text(key)
    if key_alg == "RSA":
        loaded = RSA.import_key(der)
        if private:
            state["private"] = loaded
        else:
            state["public"] = loaded
    else:
        loaded = ECC.import_key(der)
        if private:
            state["private"] = loaded
        else:
            state["public"] = loaded


def asym_encrypt(handle: str, data, use_public: bool = True) -> bytes:
    state = get_asymmetric(handle)
    if _key_algorithm_of(state["alg"]) != "RSA":
        raise ValueError("EC 不支持加密（JCA EC 仅签名）；显式能力缺失")
    key = state["public" if use_public else "private"]
    key_size = (key.size_in_bits() + 7) // 8
    up = state["alg"].upper()
    if "OAEP" in up:
        h = _oaep_hash(state["alg"])
        block = key_size - 2 * h.digest_size - 2
        cipher = PKCS1_OAEP.new(
            key, hashAlgo=h, mgfunc=lambda x, y: PKCS1_OAEP.MGF1(x, y, h)
        )
        pad = lambda chunk: chunk  # noqa: E731 - OAEP 自带填充
    elif "NOPADDING" in up:
        block = key_size
        cipher = PKCS1_v1_5.new(key)
        pad = lambda chunk: chunk.rjust(key_size, b"\x00")  # noqa: E731
    else:
        block = key_size - 11  # PKCS#1 v1.5 负载上限（MD3 rsaEncryptBlockSize）
        cipher = PKCS1_v1_5.new(key)
        pad = lambda chunk: chunk  # noqa: E731
    raw = _data_bytes(data)
    out = bytearray()
    offset = 0
    while offset < len(raw):
        out.extend(cipher.encrypt(pad(raw[offset : offset + block])))
        offset += block
    return bytes(out)


def asym_decrypt(handle: str, data, use_public: bool = False) -> bytes:
    state = get_asymmetric(handle)
    if _key_algorithm_of(state["alg"]) != "RSA":
        raise ValueError("EC 不支持解密；显式能力缺失")
    if isinstance(data, str):
        raw = bytes.fromhex(data) if looks_hex(data) else base64_to_bytes(data)
    else:
        raw = coerce_bytes(data)
    key = state["public" if use_public else "private"]
    key_size = (key.size_in_bits() + 7) // 8
    up = state["alg"].upper()
    out = bytearray()
    offset = 0
    if "OAEP" in up:
        h = _oaep_hash(state["alg"])
        cipher = PKCS1_OAEP.new(
            key, hashAlgo=h, mgfunc=lambda x, y: PKCS1_OAEP.MGF1(x, y, h)
        )
        while offset < len(raw):
            out.extend(cipher.decrypt(raw[offset : offset + key_size]))
            offset += key_size
        return bytes(out)
    cipher = PKCS1_v1_5.new(key)
    while offset < len(raw):
        part = cipher.decrypt(raw[offset : offset + key_size], sentinel=None)
        if part is None:
            raise ValueError("RSA 解密失败（密钥或密文错误）")
        out.extend(part)
        offset += key_size
    return bytes(out)


def create_sign(algorithm: str) -> str:
    _require_crypto()
    if _key_algorithm_of(algorithm) not in {"RSA", "EC"}:
        raise ValueError(f"不支持的签名算法：{algorithm}")
    return _register(
        _SIGN, {"alg": str(algorithm), "private": None, "public": None}, str(algorithm)
    )


def get_sign(handle: str) -> dict:
    state = _SIGN.get(str(handle))
    if state is None:
        raise RuntimeError(f"签名句柄失效：{handle}")
    return state


def sign_set_key(handle: str, key, private: bool) -> None:
    state = get_sign(handle)
    der = _decode_key_text(key)
    if _key_algorithm_of(state["alg"]) == "RSA":
        loaded = RSA.import_key(der)
    else:
        loaded = ECC.import_key(der)
    state["private" if private else "public"] = loaded


def _sign_hash(algorithm: str):
    name = _hash_name(re.sub(r"with.*$", "", algorithm, flags=re.IGNORECASE))
    return {
        "md5": MD5,
        "sha1": SHA1,
        "sha224": SHA224,
        "sha256": SHA256,
        "sha384": SHA384,
        "sha512": SHA512,
    }[name]


def sign_data(handle: str, data) -> bytes:
    state = get_sign(handle)
    raw = _data_bytes(data)
    if state["private"] is None:
        raise RuntimeError("签名需要私钥（setPrivateKey）")
    digest = _sign_hash(state["alg"]).new(raw)
    if _key_algorithm_of(state["alg"]) == "RSA":
        return pkcs1_15.new(state["private"]).sign(digest)
    return DSS.new(state["private"], "fips-186-3", encoding="der").sign(digest)


def sign_verify(handle: str, data, signature) -> bool:
    state = get_sign(handle)
    raw = _data_bytes(data)
    if isinstance(signature, str):
        sig = (
            bytes.fromhex(signature)
            if looks_hex(signature)
            else base64_to_bytes(signature)
        )
    else:
        sig = coerce_bytes(signature)
    if state["public"] is None:
        raise RuntimeError("验签需要公钥（setPublicKey）")
    try:
        digest = _sign_hash(state["alg"]).new(raw)
        if _key_algorithm_of(state["alg"]) == "RSA":
            pkcs1_15.new(state["public"]).verify(digest, sig)
        else:
            DSS.new(state["public"], "fips-186-3", encoding="der").verify(digest, sig)
        return True
    except (ValueError, TypeError):
        return False
