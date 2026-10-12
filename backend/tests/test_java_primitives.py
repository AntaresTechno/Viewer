"""Standard-library contracts, using digest and NIST cipher vectors."""

import hashlib
import json
import zlib

import pytest

from app.legado_rule.js_bridge import JavaBridge, JsEvaluator, RuleJSError, eval_js
from app.legado_rule.source_bridge import bridges_for


def run(code):
    return eval_js(code, {"__bridge__": JavaBridge()})


@pytest.mark.parametrize("algorithm", ["MD5", "SHA-1", "SHA-256", "SHA-384", "SHA-512"])
def test_digest_signed_bytes_incremental_and_reset(algorithm):
    code = f"""
    var digest=Packages.java.security.MessageDigest.getInstance({json.dumps(algorithm)});
    digest.update(new Packages.java.lang.String('a').getBytes('UTF-8'));
    digest.update([0,98,99,0],1,2);
    var out=digest.digest();
    JSON.stringify([out,digest.digest(),digest.getDigestLength()]);
    """
    result = json.loads(run(code))
    assert (
        bytes(value & 255 for value in result[0])
        == hashlib.new(algorithm.replace("-", "").lower(), b"abc").digest()
    )
    assert (
        bytes(value & 255 for value in result[1])
        == hashlib.new(algorithm.replace("-", "").lower(), b"").digest()
    )
    assert result[2] == len(result[0])
    assert all(-128 <= value <= 127 for value in result[0])


def test_hmac_rfc4231_vector():
    result = run("""
    var mac=Packages.javax.crypto.Mac.getInstance('HmacSHA256');
    mac.init(new Packages.javax.crypto.spec.SecretKeySpec(Array(20).fill(11),'HmacSHA256'));
    mac.update(new Packages.java.lang.String('Hi ').getBytes('UTF-8'));
    JSON.stringify(mac.doFinal(new Packages.java.lang.String('There').getBytes('UTF-8')));
    """)
    assert (
        bytes(value & 255 for value in json.loads(result)).hex()
        == "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"
    )


def test_aes_nist_vector_and_gcm_tag_verification():
    result = json.loads(
        run("""
    var C=Packages.javax.crypto.Cipher,S=Packages.javax.crypto.spec;
    var cipher=C.getInstance('AES/ECB/NoPadding');
    cipher.init(C.ENCRYPT_MODE,new S.SecretKeySpec(Array.from({length:16},function(_,i){return i;}),'AES'));
    var encrypted=cipher.doFinal(Array.from({length:16},function(_,i){return i*17;}));
    var gcm=C.getInstance('AES/GCM/NoPadding');
    gcm.init(C.ENCRYPT_MODE,new S.SecretKeySpec(Array(16).fill(0),'AES'),new S.GCMParameterSpec(128,Array(12).fill(0)));
    var tag=gcm.doFinal([]);
    gcm.init(C.DECRYPT_MODE,new S.SecretKeySpec(Array(16).fill(0),'AES'),new S.GCMParameterSpec(128,Array(12).fill(0)));
    var clear=gcm.doFinal(tag);
    tag[0]^=1;var rejected=false;try{gcm.doFinal(tag);}catch(e){rejected=true;}
    JSON.stringify([encrypted,tag,clear,rejected]);
    """)
    )
    assert (
        bytes(value & 255 for value in result[0]).hex()
        == "69c4e0d86a7b0430d8cdb78070b4c55a"
    )
    result[1][0] ^= 1
    assert (
        bytes(value & 255 for value in result[1]).hex()
        == "58e2fccefa7e3061367f1d57a4e7455a"
    )
    assert result[2] == [] and result[3] is True


def test_secure_random_bounds_and_array_mutation():
    result = json.loads(
        run("""
    var random=new Packages.java.security.SecureRandom(),data=Array(64).fill(0),values=[];
    random.nextBytes(data);
    for(var i=0;i<100;i++)values.push(random.nextInt(7));
    var rejected=false;try{random.nextInt(0);}catch(e){rejected=true;}
    JSON.stringify([data,values,rejected]);
    """)
    )
    assert len(result[0]) == 64 and all(-128 <= value <= 127 for value in result[0])
    assert any(result[0])
    assert all(0 <= value < 7 for value in result[1]) and result[2]


def test_arrays_base64_string_slice_and_bytebuffer():
    result = json.loads(
        run("""
    var A=Packages.java.util.Arrays,B=Packages.java.util.Base64;
    var buffer=Packages.java.nio.ByteBuffer.allocate(8);
    buffer.putInt(0x7fffffff).order(Packages.java.nio.ByteOrder.LITTLE_ENDIAN).putInt(-2).flip();
    var data=buffer.array().slice();
    var first=buffer.order(Packages.java.nio.ByteOrder.BIG_ENDIAN).getInt();
    var second=buffer.order(Packages.java.nio.ByteOrder.LITTLE_ENDIAN).getInt();
    JSON.stringify([A.copyOfRange([1,2,3],1,5),B.getUrlEncoder().withoutPadding().encodeToString([-1,-2]),
      B.getUrlDecoder().decode('__4'),String(new Packages.java.lang.String([65,66,67,68],1,2,'UTF-8')),data,first,second]);
    """)
    )
    assert result == [
        [2, 3, 0, 0],
        "__4",
        [-1, -2],
        "BC",
        [127, -1, -1, -1, -2, -1, -1, -1],
        2**31 - 1,
        -2,
    ]


def test_inflater_raw_deflate_partial_output():
    data = "章节正文".encode() * 40
    compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    compressed = compressor.compress(data) + compressor.flush()
    result = json.loads(
        run(f"""
    var inflater=new Packages.java.util.zip.Inflater(true),out=[],finished;
    inflater.setInput({list(compressed)});
    while(!inflater.finished()){{var buffer=Array(17).fill(0);var n=inflater.inflate(buffer);out=out.concat(buffer.slice(0,n));}}
    finished=inflater.finished();inflater.end();JSON.stringify([out,finished]);
    """)
    )
    assert bytes(value & 255 for value in result[0]) == data and result[1]


def test_library_sees_complete_rule_scope_and_errors_are_rule_errors():
    source = {
        "bookSourceUrl": "https://rules.example",
        "jsLib": "var initialized=source.bookSourceUrl+'|'+book.name+'|'+result;",
    }
    evaluator = JsEvaluator(
        {
            "source": source,
            "book": {"name": "Book"},
            "result": "body",
            "__ns__": bridges_for(source),
            "__bridge__": JavaBridge(source=source),
        }
    )
    assert evaluator.eval("initialized") == "https://rules.example|Book|body"
    with pytest.raises(RuleJSError, match="jsLib"):
        JsEvaluator({"source": {"jsLib": "throw new Error('library failed');"}})
