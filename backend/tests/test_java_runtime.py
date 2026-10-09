"""Contracts for the no-JVM bridge, including identity and output parameters."""

import json

import pytest

from app.legado_rule.java_runtime import JavaClass, JavaObject, JavaRuntime, overload
from app.legado_rule.js_bridge import JsEvaluator, RuleJSError, eval_js


def run(script):
    return eval_js(script, {})


def test_import_class_inner_class_and_alias_identity():
    result = run("""
    importClass(Packages.java.util.HashMap);
    var map=new HashMap();map.put('a',1);
    var imported=new JavaImporter(Packages.java.lang.String,Packages.java.util);
    var result;with(imported){result=String(new String('test'))+new ArrayList().size();}
    ({same:Java.type('java.util.HashMap')===HashMap,
      inner:Java.type('okhttp3.Request.Builder')===Packages.okhttp3.Request.Builder,
      count:map.size(),result:result,isMap:map instanceof HashMap,
      isObject:map instanceof Packages.java.lang.Object,
      className:map.getClass().getName(),classIdentity:map.getClass()===map.getClass()});
    """)
    assert result == {
        "same": True,
        "inner": True,
        "count": 1,
        "result": "test0",
        "isMap": True,
        "isObject": True,
        "className": "java.util.HashMap",
        "classIdentity": True,
    }


def test_maps_keep_key_types_and_script_object_identity():
    result = run("""
    var M=Packages.java.util.HashMap,S=Packages.java.lang.String;
    var map=new M(),a={},b={},array=[];
    map.put(1,'number');map.put('1','string');map.put(a,b);map.put(b,a);map.put(null,'null');
    map.put(new S('same'),'wrapped');map.put('same','native');map.put(array,a);
    ({size:map.size(),number:map.get(1),string:map.get('1'),identity:map.get(a)===b,
      separate:map.get({})===null,arrayIdentity:map.get(array)===a,
      sameKey:map.get(new S('same')),old:map.put(a,array)===b,returned:map.get(a)===array});
    """)
    assert result == {
        "size": 7,
        "number": "number",
        "string": "string",
        "identity": True,
        "separate": True,
        "arrayIdentity": True,
        "sameKey": "native",
        "old": True,
        "returned": True,
    }


def test_list_overloads_identity_iteration_and_mutation():
    result = run("""
    var List=Packages.java.util.ArrayList;var obj={name:'book'},list=new List();
    list.add(obj);list.add('a');list.add(1,'b');
    var items=Array.from(list),old=list.set(1,obj),removed=list.remove(2);
    var error;try{list.get(99);}catch(e){error=[e.name,e.className];}
    ({identity:list.get(0)===obj && list[1]===obj && items[0]===obj,
      old:old,removed:removed,removedObject:list.remove(obj),size:list.size(),error:error});
    """)
    assert result == {
        "identity": True,
        "old": "b",
        "removed": "a",
        "removedObject": True,
        "size": 1,
        "error": ["IndexOutOfBoundsException", "java.lang.IndexOutOfBoundsException"],
    }


def test_bytebuffer_backing_array_is_live_across_both_sides():
    result = run("""
    var B=Packages.java.nio.ByteBuffer,bytes=[0,0,0,0],buffer=B.wrap(bytes);
    var identity=buffer.array()===bytes;
    bytes[3]=7;var first=buffer.getInt();buffer.rewind();
    var fluent=buffer.putInt(9)===buffer;buffer.rewind();
    buffer.array()[3]=12;var last=buffer.getInt();
    var err;try{buffer.get();}catch(e){err=e.className;}
    ({identity:identity,first:first,last:last,bytes:bytes,fluent:fluent,error:err});
    """)
    assert result == {
        "identity": True,
        "first": 7,
        "last": 12,
        "bytes": [0, 0, 0, 12],
        "fluent": True,
        "error": "java.nio.BufferUnderflowException",
    }


def test_array_output_parameters_and_typed_arrays():
    result = run("""
    var target=new Int8Array(8),random=new Packages.java.security.SecureRandom();random.nextBytes(target);
    var filled=[1,2,3,4];Packages.java.util.Arrays.fill(filled,1,3,9);
    ({changed:Array.from(target).some(v=>v!==0),size:target.length,filled:filled});
    """)
    assert result == {"changed": True, "size": 8, "filled": [1, 9, 9, 4]}


def test_java_string_utf16_char_units_hash_and_encoding():
    result = run("""
    var S=Packages.java.lang.String,s=new S('A😀B');
    ({length:s.length(),substring:s.substring(1,3),hash:new S('abc').hashCode(),
      utf16:new S('A').getBytes('UTF-16'),
      text:String(new S([-2,-1,0,65],'UTF-16')),
      ascii:new S('é').getBytes('US-ASCII')});
    """)
    assert result == {
        "length": 4,
        "substring": "😀",
        "hash": 96354,
        "utf16": [-2, -1, 0, 65],
        "text": "A",
        "ascii": [63],
    }


def test_stream_overloads_and_defensive_key_copy():
    result = run("""
    var stream=new Packages.java.io.ByteArrayOutputStream(10);
    stream.write([0,65,66,0],1,2);stream.write(67);stream.close();stream.write(68);
    var data=[1,2,3],key=new Packages.javax.crypto.spec.SecretKeySpec(data,'AES');
    data[0]=9;var copy=key.getEncoded();copy[1]=8;
    ({text:stream.toString('UTF-8'),size:stream.size(),key:key.getEncoded(),algorithm:key.getAlgorithm()});
    """)
    assert result == {"text": "ABCD", "size": 4, "key": [1, 2, 3], "algorithm": "AES"}


def test_unsupported_classes_members_and_providers_are_explicit():
    result = run("""
    var errors=[];
    for(var action of [()=>Java.type('java.math.BigInteger'),
      ()=>Packages.java.lang.Unknown,()=>new Packages.java.util.ArrayList().unknown(),
      ()=>Packages.cn.hutool.core.util.ZipUtil.unzip([1]),
      ()=>Packages.java.security.SecureRandom.getInstance('SHA1PRNG')]){
      try{action();}catch(e){errors.push([e.name,e.className,e.getMessage().length>0]);}
    }errors;
    """)
    assert result == [
        ["ClassNotFoundException", "java.lang.ClassNotFoundException", True],
        ["NoClassDefFoundError", "java.lang.NoClassDefFoundError", True],
        ["NoSuchMethodException", "java.lang.NoSuchMethodException", True],
        ["NoSuchMethodException", "java.lang.NoSuchMethodException", True],
        ["NoSuchAlgorithmException", "java.security.NoSuchAlgorithmException", True],
    ]


def test_android_base64_flags_and_hutool_binary_gzip():
    result = run("""
    var B=Packages.android.util.Base64,H=Packages.cn.hutool.core.codec.Base64,Z=Packages.cn.hutool.core.util.ZipUtil;
    var compressed=Z.gzip('章节正文');
    ({wrapped:B.encodeToString([65],B.DEFAULT),nowrap:B.encodeToString([-1],B.NO_WRAP|B.URL_SAFE|B.NO_PADDING),
      decode:B.decode('_w',B.URL_SAFE),crlf:B.encodeToString([65],B.CRLF),
      binary:Array.isArray(H.decode('QQ==')),gzip:Array.isArray(compressed),text:Z.unGzip(compressed,'UTF-8')});
    """)
    assert result == {
        "wrapped": "QQ==\n",
        "nowrap": "_w",
        "decode": [-1],
        "crlf": "QQ==\r\n",
        "binary": True,
        "gzip": True,
        "text": "章节正文",
    }


def test_build_describes_host_instead_of_fabricated_android_device():
    result = run(
        "({brand:Packages.android.os.Build.BRAND,sdk:Packages.android.os.Build.VERSION.SDK_INT,model:Packages.android.os.Build.MODEL})"
    )
    assert result["brand"] == "viewer" and result["sdk"] == 0 and result["model"]


def test_session_objects_do_not_leak_to_other_evaluators():
    first, second = JsEvaluator({}), JsEvaluator({})
    assert (
        first.eval(
            "var list=new Packages.java.util.ArrayList();list.add('a');list.size()"
        )
        == 1
    )
    assert second.eval("typeof list") == "undefined"
    reference = next(
        token
        for token, obj in first.java_runtime.objects.items()
        if obj.class_name == "java.util.ArrayList"
    )
    result = json.loads(
        second.java_runtime.dispatch(
            json.dumps(
                {
                    "action": "call",
                    "class": "java.util.ArrayList",
                    "method": "size",
                    "object": {"$java": reference},
                }
            )
        )
    )
    assert result["error"]["name"] == "IllegalArgumentException"


def test_overload_resolution_rejects_ambiguous_and_wrong_types_without_execution():
    runtime = JavaRuntime()
    seen = []
    runtime.register(
        JavaClass(
            "test.Counter",
            constructors=[overload("", lambda r: JavaObject("test.Counter"))],
            statics={
                "pick": [
                    overload("int", lambda r, value: (seen.append("int"), "int")[1]),
                    overload(
                        "double", lambda r, value: (seen.append("double"), "double")[1]
                    ),
                ],
                "ambiguous": [
                    overload("String", lambda r, value: seen.append("string")),
                    overload("byte[]", lambda r, value: seen.append("bytes")),
                ],
                "long": [overload("long", lambda r, value: value)],
            },
        )
    )

    def call(name, args):
        return json.loads(
            runtime.dispatch(
                json.dumps(
                    {
                        "action": "static",
                        "class": "test.Counter",
                        "method": name,
                        "args": args,
                    }
                )
            )
        )

    assert call("pick", [1])["value"] == "int"
    assert call("pick", [1.5])["value"] == "double"
    assert call("pick", [True])["error"]["name"] == "NoSuchMethodException"
    assert call("ambiguous", [None])["error"]["name"] == "IllegalArgumentException"
    assert call("long", [{"$long": str(2**63 - 1)}])["value"] == {
        "$long": str(2**63 - 1)
    }
    assert (
        call("long", [{"$long": str(2**63)}])["error"]["name"]
        == "NoSuchMethodException"
    )
    assert seen == ["int", "double"]


def test_registry_metadata_distinguishes_host_classes_from_js_adapters():
    result = run("__javaCompatibility().map(c=>({name:c.name,backend:c.backend}));")
    entries = {entry["name"]: entry["backend"] for entry in result}
    assert entries["java.lang.String"] == "python"
    assert entries["java.security.MessageDigest"] == "python"
    assert entries["okhttp3.OkHttpClient"] == "javascript"
    assert entries["org.jsoup.Jsoup"] == "javascript"


def test_adapter_classes_share_class_lookup_and_returned_object_types():
    result = run("""
    var builder=new Packages.okhttp3.Request.Builder();
    var C=Packages.java.lang.Class.forName('okhttp3.Request.Builder');
    var element=org.jsoup.Jsoup.parse('<b>A</b>'),items=element.select('b');
    ({name:builder.getClass().getName(),same:builder.getClass()===C,
      type:C.isInstance(builder),fluent:builder.url('https://example.test')===builder,
      element:element.getClass().getName(),items:items.getClass().getName(),
      first:items.first().getClass().getName(),text:items.first().text()});
    """)
    assert result == {
        "name": "okhttp3.Request.Builder",
        "same": True,
        "type": True,
        "fluent": True,
        "element": "org.jsoup.nodes.Document",
        "items": "org.jsoup.select.Elements",
        "first": "org.jsoup.nodes.Element",
        "text": "A",
    }


def test_rule_errors_preserve_java_diagnostics():
    with pytest.raises(RuleJSError, match="NoSuchMethodException.*java.lang.String"):
        run("new Packages.java.lang.String('a').unknown()")


def test_java_values_serialize_before_entering_legacy_host_callback():
    from app.legado_rule.js_bridge import JavaBridge

    captured = []

    class CaptureBridge(JavaBridge):
        def capture(self, value):
            captured.append(value)
            return value

    evaluator = JsEvaluator({"__bridge__": CaptureBridge()})
    result = evaluator.eval("""
    var map=new Packages.java.util.HashMap();map.put('book','name');
    var converted={toJSON:function(){return map.toJSON();}};
    java.capture({wrapped:converted,map:map,string:new Packages.java.lang.String('text'),typed:new Int8Array([1,-1])});
    """)
    assert result == {
        "wrapped": {"book": "name"},
        "map": {"book": "name"},
        "string": "text",
        "typed": [1, -1],
    }
    assert captured == [result]


def test_return_java_objects_serializes_inside_js_eval():
    assert run("var map=new Packages.java.util.HashMap();map.put('a',1);map") == {
        "a": 1
    }
    assert run("new Packages.java.lang.String('book')") == "book"
    assert run("var list=new Packages.java.util.ArrayList();list.add('a');list") == [
        "a"
    ]
    assert run("({value:new Packages.java.lang.String('nested')})") == {
        "value": "nested"
    }
    assert run("9223372036854775807n") == 9223372036854775807


def test_input_stream_read_consumption_unsigned_single_byte_and_mark():
    result = run("""
    var stream=new Packages.java.io.ByteArrayInputStream([-1,65,66]);
    var first=stream.read();stream.mark(10);var out=[0,0,0,0],n=stream.read(out,1,2);
    var eof=stream.read();stream.reset();var restored=stream.readAllBytes();stream.close();
    ({first:first,n:n,out:out,eof:eof,restored:restored,available:stream.available(),
      isStream:stream instanceof Packages.java.io.InputStream});
    """)
    assert result == {
        "first": 255,
        "n": 2,
        "out": [0, 65, 66, 0],
        "eof": -1,
        "restored": [65, 66],
        "available": 0,
        "isStream": True,
    }
    assert run("""
    var stream=new Packages.java.io.ByteArrayInputStream([65]);
    var errors=[];
    for(var args of [[null],[null,0,1]]){
      try{stream.read.apply(stream,args)}catch(e){errors.push(e.className)}
    }
    ({errors:errors,available:stream.available()});
    """) == {"errors": ["java.lang.NullPointerException"] * 2, "available": 1}


def test_utf16_surrogate_can_cross_host_transport_without_native_error():
    from app.legado_rule.js_bridge import JavaBridge

    class EchoBridge(JavaBridge):
        def echo(self, value):
            return value

    result = JsEvaluator({"__bridge__": EchoBridge()}).eval(
        "java.echo(new Packages.java.lang.String('😀').charAt(0))"
    )
    assert result == "\ud83d"


def test_source_map_shadowing_and_package_import_do_not_replace_engine_intrinsics():
    evaluator = JsEvaluator(
        {"source": {"jsLib": "function Map(){throw new Error('source Map');}"}}
    )
    assert (
        evaluator.eval(
            "var list=new Packages.java.util.ArrayList();list.add('a');list.get(0)"
        )
        == "a"
    )
    result = run("""
    var NativeMap=Map;importPackage(Packages.java.util);
    var list=new ArrayList();list.add('a');
    ({size:list.size(),same:list.getClass()===list.getClass(),
      encoded:Packages.java.util.Base64.getEncoder().encodeToString([65]),
      string:new Packages.java.lang.String('text').toString(),nativeMap:Map===NativeMap});
    """)
    assert result == {
        "size": 1,
        "same": True,
        "encoded": "QQ==",
        "string": "text",
        "nativeMap": True,
    }


def test_large_host_arrays_are_referenced_until_modified():
    evaluator = JsEvaluator({})
    sizes = []
    original = evaluator.java_runtime.dispatch

    def measured(payload):
        result = original(payload)
        sizes.append((len(payload), len(result)))
        return result

    evaluator._quickjs_ctx.add_callable("__py_java_dispatch", measured)
    result = evaluator.eval("""
    var buffer=Packages.java.nio.ByteBuffer.allocate(50000),data=buffer.array();
    data[49999]=9;
    var first=buffer.position(49999).get();
    var digest=Packages.java.security.MessageDigest.getInstance('SHA-256');
    digest.update(data);
    for(var i=0;i<20;i++)digest.getDigestLength();
    ({first:first,length:data.length,size:digest.digest().length});
    """)
    assert result == {"first": 9, "length": 50000, "size": 32}
    assert max(sent for sent, _ in sizes) > 50000  # The one dirty backing-array write.
    assert all(sent < 1000 and received < 1000 for sent, received in sizes[-20:])
