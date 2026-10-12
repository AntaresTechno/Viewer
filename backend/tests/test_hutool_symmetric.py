"""Source-independent Hutool crypto contracts, including a published DES vector."""

import pytest

from app.legado_rule.js_bridge import eval_js


def test_des_known_vector_and_inherited_methods():
    result = eval_js(
        """
    var C=Packages.cn.hutool.crypto.symmetric;
    var key=[0x13,0x34,0x57,0x79,0x9b,0xbc,0xdf,0xf1];
    var d=new C.DES('ECB','NoPadding',key);
    var ct=d.encryptHex([1,0x23,0x45,0x67,0x89,0xab,0xcd,0xef]);
    ({cipher:ct,plain:Array.from(d.decrypt(ct)),base:d instanceof C.SymmetricCrypto,
      keyType:d.getSecretKey() instanceof Packages.javax.crypto.SecretKey})
    """,
        {},
    )
    assert result == {
        "cipher": "85e813540f0ab405",
        "plain": [1, 35, 69, 103, -119, -85, -51, -17],
        "base": True,
        "keyType": True,
    }


@pytest.mark.parametrize("padding", ["PKCS5Padding", "ZeroPadding"])
def test_des_string_byte_key_and_iv_overloads(padding):
    result = eval_js(
        """
    var C=Packages.cn.hutool.crypto.symmetric;
    var key=new Packages.java.lang.String('12345678').getBytes();
    var iv=new Packages.java.lang.String('87654321').getBytes();
    var d=C.DES('CBC','PADDING',key,iv);
    var keyObject=new Packages.javax.crypto.spec.SecretKeySpec(key,'DES');
    var ivObject=new Packages.javax.crypto.spec.IvParameterSpec(iv);
    var other=new C.DES('CBC','PADDING',keyObject,ivObject);
    var encrypted=d.encryptBase64('中文 test');
    ({plain:other.decryptStr(encrypted),same:d.setIv(iv)===d,
      repeat:d.encryptBase64('中文 test')===encrypted})
    """.replace("PADDING", padding),
        {},
    )
    assert result == {"plain": "中文 test", "same": True, "repeat": True}


def test_symmetric_crypto_accepts_java_byte_arrays_and_explicit_text_charset():
    assert (
        eval_js(
            """
    var C=Packages.cn.hutool.crypto.symmetric.SymmetricCrypto;
    var key=new Packages.java.lang.String('1234567890123456').getBytes();
    var a=new C('AES',key);
    var ct=a.encryptHex('abc','US-ASCII');
    a.decryptStr(ct)
    """,
            {},
        )
        == "abc"
    )


def test_invalid_key_and_missing_decrypt_iv_are_visible_crypto_errors():
    assert (
        eval_js(
            """
    var DES=Packages.cn.hutool.crypto.symmetric.DES;
    var errors=[];
    try{new DES([1,2])}catch(e){errors.push(e.className)}
    try{new DES('CBC','PKCS5Padding',[1,2,3,4,5,6,7,8]).decrypt([1,2,3,4,5,6,7,8])}
    catch(e){errors.push(e.className)}
    errors
    """,
            {},
        )
        == ["cn.hutool.crypto.CryptoException"] * 2
    )
