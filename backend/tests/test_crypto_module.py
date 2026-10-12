# -*- coding: utf-8 -*-
"""T5 加密契约测试：已知向量 + 桥对象 API + JS 门面端到端。

向量来源：
- AES-128-ECB/CBC：NIST SP 800-38A F.1.1/F.2.1；
- DES：经典向量 key=0E329232EA6D0D73, PT=8787878787878787 → 00000000...；
- SHA-256("abc")：FIPS 180 发布向量；
- HMAC-SHA256：RFC 4231 Test Case 1；
- MD5("WORLDT!")：legado 社区广泛引用向量（与 T1 测试一致）。
DES/3DES 的模式/填充/密钥截断管线另与 pycryptodome 原语直比对。
"""

import base64
import gzip as gzip_mod
import zlib

import pytest

from app.legado_rule.js_bridge import JavaBridge, eval_js
from app.legado_rule.symmetric_crypto import (
    SymmetricCrypto,
    _key_algorithm_of,
    asym_decrypt,
    asym_encrypt,
    asym_set_key,
    base64_to_bytes,
    coerce_bytes,
    create_asymmetric,
    create_sign,
    digest_base64,
    digest_hex,
    hmac_base64,
    hmac_hex,
    sign_data,
    sign_set_key,
    sign_verify,
)

AES_KEY = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")


def _bridge_js(code: str):
    return eval_js(code, {"__bridge__": JavaBridge()})


# ------------------------------------------------------------- 对称：向量
def test_aes_ecb_nist_vector():
    crypto = SymmetricCrypto("AES/ECB/PKCS5Padding", AES_KEY)
    out = crypto.encrypt(bytes.fromhex("6bc1bee22e409f96e93d7e117393172a"))
    assert out[:16].hex() == "3ad77bb40d7a3660a89ecaf32466ef97"


def test_aes_cbc_nist_vector():
    crypto = SymmetricCrypto("AES/CBC/PKCS5Padding", AES_KEY)
    crypto.set_iv(bytes.fromhex("000102030405060708090a0b0c0d0e0f"))
    out = crypto.encrypt(bytes.fromhex("6bc1bee22e409f96e93d7e117393172a"))
    assert out[:16].hex() == "7649abac8119b246cee98e9b12e9197d"


def test_des_classic_vector():
    crypto = SymmetricCrypto("DES/ECB/PKCS5Padding", bytes.fromhex("0E329232EA6D0D73"))
    out = crypto.encrypt(bytes.fromhex("8787878787878787"))
    assert out[:8].hex() == "0000000000000000"


def test_des_cbc_matches_pycryptodome():
    from Crypto.Cipher import DES

    key = bytes.fromhex("0E329232EA6D0D73")
    iv = b"\x11" * 8
    payload = b"DES/CBC data!"
    crypto = SymmetricCrypto("DES/CBC/PKCS5Padding", key)
    crypto.set_iv(iv)
    assert crypto.encrypt(payload) == DES.new(key, DES.MODE_CBC, iv=iv).encrypt(
        payload + bytes([3]) * 3
    )


def test_tripledes_key_truncation_and_roundtrip():
    # MD3：DESede key>24 截 24
    crypto = SymmetricCrypto("DESede/ECB/PKCS5Padding", b"K" * 32)
    assert len(crypto.key) == 24
    assert crypto.decrypt(crypto.encrypt("三重 DES 中文")) == "三重 DES 中文".encode(
        "utf-8"
    )


def test_decrypt_str_auto_hex_then_base64():
    crypto = SymmetricCrypto("AES/ECB/PKCS5Padding", AES_KEY)
    token = crypto.encrypt_base64("自动识别明文")
    # hex 判定优先（偶长全 hex 才算 hex）
    assert crypto.decrypt_str(crypto.encrypt_hex("hello")).endswith("hello")
    assert crypto.decrypt_str(token) == "自动识别明文"
    # UrlSafe Base64 兼容
    urlsafe = (
        base64.urlsafe_b64encode(crypto.encrypt("urlsafe明文"))
        .decode()
        .replace("=", "")
    )
    assert crypto.decrypt_str(urlsafe) == "urlsafe明文"


def test_no_padding_requires_block_multiple():
    crypto = SymmetricCrypto("AES/ECB/NoPadding", AES_KEY)
    with pytest.raises(ValueError, match="倍数"):
        crypto.encrypt(b"short")


def test_unsupported_algorithm_is_explicit():
    with pytest.raises(ValueError, match="不支持"):
        SymmetricCrypto("SM4/ECB/PKCS5Padding", b"0" * 16)


# ------------------------------------------------------------ 摘要与 HMAC
def test_digest_known_vectors():
    assert digest_hex("abc", "SHA-256") == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
    assert digest_hex("WORLDT!", "MD5") == ("29ad45f7758c2b5da137d5da6a106462")
    assert (
        digest_base64("abc", "SHA-256")
        == base64.b64encode(
            bytes.fromhex(
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
            )
        ).decode()
    )


def test_hmac_rfc4231_case1():
    key = bytes([0x0B] * 20)
    assert hmac_hex("Hi There", "SHA-256", key) == (
        "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"
    )
    assert (
        hmac_base64("Hi There", "SHA-256", key)
        == base64.b64encode(
            bytes.fromhex(
                "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"
            )
        ).decode()
    )


# ------------------------------------------------------------- JS 门面
def test_js_symmetric_facade_roundtrip():
    code = """
    var c = java.createSymmetricCrypto('AES/ECB/PKCS5Padding', '0123456789abcdef');
    var hex = c.encryptHex('hello bridge');
    var arr = c.encrypt('x');
    (arr instanceof Array) + '|' + hex + '|' + c.decryptStr(hex)
    """
    out = _bridge_js(code)
    assert out.startswith("true|")
    assert out.endswith("|hello bridge")


def test_js_symmetric_cbc_iv_and_byte_data():
    # MD3 契约：String key/iv 取 UTF-8 字节（iv 须 16 字符）；
    # 字节数组经 strBytes → encrypt → decrypt 往返无损
    code = """
    var c = java.createSymmetricCrypto('AES/CBC/PKCS5Padding', '0123456789abcdef');
    c.setIv('0123456789abcdef');
    var data = java.strBytes('字节输入');
    var ct = c.encryptHex(data);
    var back = c.decrypt(ct);
    var same = back.length === data.length;
    for (var i = 0; i < data.length && same; i++) {
      if ((back[i] & 0xff) !== (data[i] & 0xff)) same = false;
    }
    same + '|' + (ct.length === 32)
    """
    assert _bridge_js(code) == "true|true"


def test_js_legacy_aes_des_helpers():
    code = """
    var key = 'aes-key-16-bytes';
    var ct = java.aesEncodeToBase64String('旧接口明文', key, 'AES/ECB/PKCS5Padding', '');
    var r1 = java.aesDecodeToString(ct, key, 'AES/ECB/PKCS5Padding', '');
    var dkey = 'des-key!';
    var dt = java.desEncodeToBase64String('DES旧接口', dkey, 'DES/ECB/PKCS5Padding', '');
    var r2 = java.desDecodeToString(dt, dkey, 'DES/ECB/PKCS5Padding', '');
    var tkey = '1234567890abcdefghijklmn';
    var tt = java.tripleDESEncodeBase64Str('3DES旧接口', tkey, 'ECB', 'PKCS5Padding', '');
    var r3 = java.tripleDESDecodeStr(tt, tkey, 'ECB', 'PKCS5Padding', '');
    r1 + '|' + r2 + '|' + r3
    """
    assert _bridge_js(code) == "旧接口明文|DES旧接口|3DES旧接口"


def test_js_digest_hmac_bridge():
    code = """
    java.digestHex('abc','SHA-256') + '|' + java.HMacHex('Hi There','SHA-256',
      java.strBytes('\\u000b'.repeat(20)))
    """
    assert _bridge_js(code) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad|"
        "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"
    )


# ------------------------------------------------------------- RSA/EC
def _rsa_keypair_b64():
    from Crypto.PublicKey import RSA

    key = RSA.generate(2048)
    return (
        base64.b64encode(key.export_key(format="DER")).decode(),
        base64.b64encode(key.publickey().export_key(format="DER")).decode(),
    )


def test_key_algorithm_extraction():
    assert _key_algorithm_of("SHA256withRSA") == "RSA"
    assert _key_algorithm_of("SHA256withECDSA") == "EC"
    assert _key_algorithm_of("RSA/ECB/PKCS1Padding") == "RSA"


def test_rsa_sign_verify_cross_checked():
    from Crypto.Hash import SHA256
    from Crypto.PublicKey import RSA
    from Crypto.Signature import pkcs1_15

    private_b64, public_b64 = _rsa_keypair_b64()
    handle = create_sign("SHA256withRSA")
    sign_set_key(handle, private_b64, private=True)
    sign_set_key(handle, public_b64, private=False)
    sig = sign_data(handle, "sign me")
    # 与 pycryptodome 原语互验
    pub = RSA.import_key(base64.b64decode(public_b64))
    pkcs1_15.new(pub).verify(SHA256.new(b"sign me"), sig)
    assert sign_verify(handle, "sign me", sig) is True
    assert sign_verify(handle, "sign me!", sig.hex()) is False


def test_rsa_asymmetric_roundtrip_cross_checked():
    from Crypto.Cipher import PKCS1_v1_5
    from Crypto.PublicKey import RSA

    private_b64, public_b64 = _rsa_keypair_b64()
    handle = create_asymmetric("RSA/ECB/PKCS1Padding")
    asym_set_key(handle, public_b64, private=False)
    asym_set_key(handle, private_b64, private=True)
    long_text = "RSA 长明文需要分块 " * 40
    cipher = asym_encrypt(handle, long_text, use_public=True)
    # 与 pycryptodome 原语互通（标准 PKCS#1 v1.5）；块内按字节比对避免
    # 分块边界切开多字节字符
    priv = RSA.import_key(base64.b64decode(private_b64))
    raw = PKCS1_v1_5.new(priv).decrypt(cipher[:256], sentinel=None)
    assert long_text.encode("utf-8")[:20] in raw
    assert (
        asym_decrypt(handle, cipher.hex(), use_public=False).decode("utf-8")
        == long_text
    )


def test_ecdsa_sign_verify():
    from Crypto.PublicKey import ECC

    pair = ECC.generate(curve="P-256")
    private_b64 = base64.b64encode(pair.export_key(format="DER")).decode()
    public_b64 = base64.b64encode(pair.public_key().export_key(format="DER")).decode()
    handle = create_sign("SHA256withECDSA")
    sign_set_key(handle, private_b64, private=True)
    sign_set_key(handle, public_b64, private=False)
    sig = sign_data(handle, "ec msg")
    assert sign_verify(handle, "ec msg", base64.b64encode(sig).decode()) is True


# ------------------------------------------------------------- gzip
def test_gzip_output_is_standard_gzip():
    bridge = JavaBridge()
    payload = "gzip 互解测试 " * 50
    encoded = bridge.gzip(payload)
    raw = base64.b64decode(encoded)
    assert raw[:2] == b"\x1f\x8b"  # RFC 1952 魔数
    assert gzip_mod.decompress(raw).decode("utf-8") == payload
    assert bridge.ungzip(encoded) == payload


def test_ungzip_accepts_legacy_zlib_payload():
    bridge = JavaBridge()
    legacy = base64.b64encode(zlib.compress("旧 zlib 数据".encode("utf-8"))).decode()
    assert bridge.ungzip(legacy) == "旧 zlib 数据"


def test_gzip_js_bridge_roundtrip():
    assert (
        _bridge_js("java.ungzip(java.gzip('js gzip roundtrip'))") == "js gzip roundtrip"
    )


# ------------------------------------------------------------- 杂项工具
def test_coerce_bytes_semantics():
    assert coerce_bytes([0x89, 0xFF]) == b"\x89\xff"
    assert coerce_bytes("§".encode("utf-8")) == "§".encode("utf-8")
    assert base64_to_bytes("aGVsbG8=") == b"hello"
    assert base64_to_bytes("aGVsbG8") == b"hello"  # 缺省补齐
    assert base64_to_bytes("aGVsbG 8=\n") == b"hello"  # 空白剥离
