"""Independent contracts for the capabilities found by the 200-source audit."""

import base64
import hashlib
import json

import pytest
from Crypto.PublicKey import RSA

from app.legado_rule import browser_host, net, web_book
from app.legado_rule.analyze_rule import AnalyzeRule
from app.legado_rule.analyze_url import AnalyzeUrl, get_absolute_url
from app.legado_rule.exceptions import RuleError
from app.legado_rule.js_bridge import JavaBridge, JsEvaluator, RuleJSError
from app.services.legado_browser_host import ViewerBrowserHost


def run(code):
    return JsEvaluator({}).eval(code)


@pytest.fixture(scope="module")
def rsa_key():
    return RSA.generate(1024)


def key_script(key):
    private = base64.b64encode(key.export_key(format="DER", pkcs=8)).decode()
    public = base64.b64encode(key.public_key().export_key(format="DER")).decode()
    return f"""
    var scope=new JavaImporter(Packages.java.security,Packages.java.security.spec,Packages.java.util);
    var privateData=Packages.java.util.Base64.getDecoder().decode({json.dumps(private)});
    var publicData=Packages.java.util.Base64.getDecoder().decode({json.dumps(public)});
    var factory=Packages.java.security.KeyFactory.getInstance('RSA');
    var privateKey=factory.generatePrivate(new Packages.java.security.spec.PKCS8EncodedKeySpec(privateData));
    var publicKey=factory.generatePublic(new Packages.java.security.spec.X509EncodedKeySpec(publicData));
    """


@pytest.mark.parametrize(
    "algorithm,prefix,hash_",
    [
        ("SHA1withRSA", "3021300906052b0e03021a05000414", hashlib.sha1),
        ("SHA256withRSA", "3031300d060960864801650304020105000420", hashlib.sha256),
    ],
)
def test_rsa_signatures_have_independently_checked_pkcs1_encoding(
    rsa_key, algorithm, prefix, hash_
):
    script = (
        key_script(rsa_key)
        + f"""
    var s=Packages.java.security.Signature.getInstance({json.dumps(algorithm)});
    s.initSign(privateKey);s.update([0,65,66,67,0],1,3);
    var first=s.sign(),empty=s.sign();
    s.initVerify(publicKey);s.update([65,66,67]);var valid=s.verify(first);
    s.update([65,66,68]);var invalid=s.verify(first);
    ({{first:first,empty:empty,valid:valid,invalid:invalid,
      encoded:privateKey.getEncoded(),format:privateKey.getFormat(),algorithm:factory.getAlgorithm()}});
    """
    )
    got = run(script)
    for field, message in [("first", b"ABC"), ("empty", b"")]:
        signature = bytes(n & 255 for n in got[field])
        decoded = pow(int.from_bytes(signature, "big"), rsa_key.e, rsa_key.n).to_bytes(
            128, "big"
        )
        digest_info = bytes.fromhex(prefix) + hash_(message).digest()
        expected = (
            b"\x00\x01" + b"\xff" * (128 - len(digest_info) - 3) + b"\x00" + digest_info
        )
        assert decoded == expected
    assert got["valid"] is True and got["invalid"] is False
    assert bytes(n & 255 for n in got["encoded"]) == rsa_key.export_key(
        format="DER", pkcs=8
    )
    assert got["format"] == "PKCS#8" and got["algorithm"] == "RSA"


def test_rsa_requires_initialization_and_defensively_copies_specs(rsa_key):
    got = run(
        key_script(rsa_key)
        + """
    var copy=new Packages.java.security.spec.PKCS8EncodedKeySpec(privateData);
    privateData[0]=0;var out=copy.getEncoded();out[0]=0;
    var errors=[];
    try{Packages.java.security.Signature.getInstance('SHA256withRSA').sign()}catch(e){errors.push(e.className)}
    try{factory.generatePrivate(new Packages.java.security.spec.PKCS8EncodedKeySpec([1,2]))}catch(e){errors.push(e.className)}
    try{Packages.java.security.Signature.getInstance('SHA256withECDSA')}catch(e){errors.push(e.className)}
    ({byte:copy.getEncoded()[0],errors:errors});
    """
    )
    assert got == {
        "byte": 48,
        "errors": [
            "java.security.SignatureException",
            "java.security.spec.InvalidKeySpecException",
            "java.security.NoSuchAlgorithmException",
        ],
    }


def test_rsa_output_parameter_and_failed_sign_preserve_state(rsa_key):
    got = run(
        key_script(rsa_key)
        + """
    var s=Packages.java.security.Signature.getInstance('SHA256withRSA');s.initSign(privateKey);s.update([65]);
    var error;try{s.sign([0],0,1)}catch(e){error=e.className}
    var out=Array(130).fill(0),count=s.sign(out,1,128);
    s.initVerify(publicKey);s.update([65]);
    ({count:count,valid:s.verify(out,1,128),ends:[out[0],out[129]],error:error});
    """
    )
    assert got == {
        "count": 128,
        "valid": True,
        "ends": [0, 0],
        "error": "java.security.SignatureException",
    }


def test_textutils_handles_null_and_java_trim_boundaries():
    assert run("""
    var T=Packages.android.text.TextUtils;
    ({nullEmpty:T.isEmpty(null),empty:T.isEmpty(''),space:T.isEmpty(' '),
      equals:T.equals(null,null),length:T.getTrimmedLength('\\u0000 😀 \\u0020'),
      nbsp:T.getTrimmedLength('\\u00a0')});
    """) == {
        "nullEmpty": True,
        "empty": True,
        "space": False,
        "equals": True,
        "length": 2,
        "nbsp": 1,
    }


def test_jsoup_removal_and_attribute_edits_are_visible_to_root_and_other_handles():
    assert run("""
    var root=org.jsoup.Jsoup.parse('<div>before<p id="ad">ad</p>tail<b>x</b></div>');
    var selected=root.select('p'),kept=selected.first();selected.remove();
    root.select('b').first().attr('id','new');
    ({count:root.select('p').size(),detached:kept.text(),tail:root.select('div').first().ownText(),
      attr:root.select('#new').text(),same:root.select('b').get(0)===root.select('b')[0],
      parent:root.select('b').first().parent()===root.select('div').first()});
    """) == {
        "count": 0,
        "detached": "ad",
        "tail": "beforetail",
        "attr": "x",
        "same": True,
        "parent": True,
    }


def test_jsoup_collection_sort_sublist_and_text_list_keep_list_contract():
    assert run("""
    var root=org.jsoup.Jsoup.parse('<div><a n="3">C</a><a n="1">A</a><a n="2">B</a></div>');
    var items=root.select('a');items.sort((a,b)=>+a.attr('n')-+b.attr('n'));
    var before=items.eachText().get(0);items.subList(1,2).clear();
    ({before:before,text:items.text(),size:items.size(),dom:root.select('a').size(),
      texts:items.eachText().size(),same:items.toArray()[0]===items.get(0),keys:Object.keys(items)});
    """) == {
        "before": "A",
        "text": "A C",
        "size": 2,
        "dom": 3,
        "texts": 2,
        "same": True,
        "keys": ["0", "1"],
    }


def test_jsoup_html_preserves_text_tail_and_entities():
    assert (
        run(
            "org.jsoup.Jsoup.parse('<div>&lt;&amp;<b>X</b>tail</div>').select('div').first().html()"
        )
        == "&lt;&amp;<b>X</b>tail"
    )


def test_jsoup_select_includes_scope_and_nested_predicates_without_leaking_markers():
    ar = AnalyzeRule().set_content(
        '<ol><li n="2"><a href="/book/22">B</a></li><li n="1"><a href="/book/11">A</a></li></ol>'
    )
    assert ar.get_elements("li<js>result.select('li').size()</js>") == [2]
    assert run("""
    var d=org.jsoup.Jsoup.parse('<div><p class="foot">ad</p><a href="/book/22"><b>分类</b></a><a href="/book/11">Keep</a></div>');
    d.select('p[class~=^foot],a:has(>:last-child:matchesOwn(^分类$))').remove();
    ({text:d.select('a:not([href~=22$],.missing)').text(),self:d.select('div').select('div').size(),html:String(d)});
    """) == {
        "text": "Keep",
        "self": 1,
        "html": '<html><body><div><a href="/book/11">Keep</a></div></body></html>',
    }


def test_rule_cache_tracks_content_type_and_html_collection_is_not_json():
    ar = AnalyzeRule().set_content('{"name":"json"}')
    assert ar.get_string("name") == "json"
    ar.set_content('<div class="name">html</div>')
    assert ar.get_string("name") == ""
    element = ar.get_element("div")
    ar.set_content(element)
    assert ar.is_json is False
    assert ar.get_string("class.name@text") == "html"


def test_timeformatutc_uses_milliseconds_for_time_and_raw_timezone_offset():
    bridge = JavaBridge()
    assert (
        bridge.timeFormatUTC(0, "yyyy-MM-dd HH:mm:ss", 8 * 3600 * 1000)
        == "1970-01-01 08:00:00"
    )
    assert (
        bridge.timeFormatUTC(-1000, "yyyy-MM-dd HH:mm:ss", 0) == "1969-12-31 23:59:59"
    )
    assert bridge.timeFormatUTC(1000000000, "yyyy-MM-dd", 0) == "1970-01-12"
    assert bridge.timeFormatUTC(0, "yyyy-MM-dd HH:mm:ss", 12) == "1970-01-01 00:00:00"
    far_future = 946684800000 + 25 * 146097 * 86400000
    assert (
        bridge.timeFormatUTC(far_future, "yyyy-MM-dd HH:mm:ss", 0)
        == "12000-01-01 00:00:00"
    )
    assert (
        bridge.timeFormatUTC(far_future + 59 * 86400000, "yyyy-MM-dd", 0)
        == "12000-02-29"
    )


def test_lenient_url_options_keep_quoted_content_and_never_execute_calls():
    request = AnalyzeUrl(
        "https://example.test,{method:'POST',webView:true,headers:{X:'a\"b'},body:'x=it\\'s',retry:1}"
    )
    assert request.spec().headers["X"] == 'a"b'
    assert request.spec().body == "x=it%27s"
    assert request.use_web_view is True
    # Gson accepts this as an unquoted string; it must remain inert data.
    assert (
        AnalyzeUrl("https://example.test,{body:__import__('os').getcwd()}").body
        == "__import__('os').getcwd()"
    )
    for value, enabled in [
        ("“true”", True),
        ("0", True),
        ('"False"', True),
        ('"false"', False),
        ("false", False),
        ("null", False),
        ('""', False),
    ]:
        assert (
            AnalyzeUrl("https://example.test,{webView:" + value + "}").use_web_view
            is enabled
        )
    from app.legado_rule.lenient_options import parse_options

    assert parse_options(
        "{/*comment*/method=POST;X-Header:'it\\'s',arr:[1,,TRUE,]}"
    ) == {"method": "POST", "X-Header": "it's", "arr": [1, None, True, None]}
    with pytest.raises(RuleError):
        AnalyzeUrl('https://example.test,{"webView":true}"')


def test_url_newlines_are_removed_from_address_but_preserved_in_option_body():
    request = AnalyzeUrl(
        'https://example.test/a\nb\tc\r,{"method":"POST","headers":{"Content-Type":"text/plain"},"body":"line1\\nline2"}'
    )
    assert request.spec().url == "https://example.test/abc"
    assert request.spec().body == "line1\nline2"
    suffix = ',{body:"line1\nline2\t",headers:{X:"x"}}'
    assert get_absolute_url("https://example.test/dir/", "a\nb" + suffix) == (
        "https://example.test/dir/ab" + suffix
    )
    assert get_absolute_url(None, "https://example.test/a,b" + suffix) == (
        "https://example.test/a,b" + suffix
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse", [False, True])
async def test_book_reverse_toc_methods_control_final_chapter_order(
    monkeypatch, reverse
):
    async def fetch(request):
        return net.StrResponse(
            request.spec().url,
            '<a href="/a">A</a><a href="/b">B</a>',
            200,
            {},
        )

    monkeypatch.setattr(web_book, "fetch_str", fetch)
    book = {}
    source = {
        "bookSourceUrl": "https://example.test",
        "ruleToc": {
            "chapterList": f"<js>book.setReverseToc({str(reverse).lower()});java.getElements('a')</js>",
            "chapterName": "text",
            "chapterUrl": "href",
        },
    }
    chapters = await web_book.get_toc(source, book, "https://example.test/toc")
    assert [chapter["title"] for chapter in chapters] == (
        ["B", "A"] if reverse else ["A", "B"]
    )
    ar = AnalyzeRule(book=book)
    assert ar.eval_js("book.getReverseToc()") is reverse


def test_jsoup_results_retain_node_types_and_callback_identity():
    ar = AnalyzeRule().set_content('<a href="/a">A</a><a href="/b">B</a>')
    elements = ar.get_elements("a<js>result.toArray()</js>")
    ar.set_content(elements[0])
    assert ar.get_string("href") == "/a"
    assert (
        ar.eval_js(
            "var list=java.getElements('a');list.every(function(el,i,all){return el===list.get(i)&&all===list&&el.getClass().getName()==='org.jsoup.nodes.Element';})"
        )
        is True
    )


def test_get_response_statuscode_alias(monkeypatch):
    monkeypatch.setattr(
        net,
        "fetch_sync_ex",
        lambda *a, **k: net.StrResponse(
            "https://example.test", "ok", 302, {"Location": "/next"}
        ),
    )
    assert run(
        "var r=java.get('https://example.test',{});({code:r.statusCode(),location:r.header('location')})"
    ) == {"code": 302, "location": "/next"}


def test_browser_verification_is_an_explicit_host_request(monkeypatch):
    calls = []

    class Host:
        def request_verification(self, url, title, **options):
            calls.append((url, title, options))
            return net.StrResponse(url, "verified", 200, {})

    monkeypatch.setattr(browser_host, "_host", Host())
    evaluator = JsEvaluator({"source": {"bookSourceUrl": "https://example.test"}})
    assert (
        evaluator.eval(
            "java.startBrowser('https://example.test','Verify','<p>x</p>');java.startBrowserAwait('https://example.test','Verify',false).body()"
        )
        == "verified"
    )
    assert calls[0][2]["wait"] is False and calls[0][2]["html"] == "<p>x</p>"
    assert calls[1][2]["wait"] is True and calls[1][2]["refetch"] is False
    monkeypatch.setattr(browser_host, "_host", ViewerBrowserHost())
    with pytest.raises(RuleJSError, match="需要书源登录验证"):
        evaluator.eval("java.startBrowser('https://example.test','Verify')")
