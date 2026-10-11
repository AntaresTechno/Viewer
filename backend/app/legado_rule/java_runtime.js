/* Java calling convention. No JVM, source-domain checks, or result fixtures. */
(function (G) {
  "use strict";
  // Source libraries commonly declare Map/String or import java.util.*.
  // Keep engine intrinsics in this closure, independent of the script scope.
  var Map = G.Map, Set = G.Set, WeakMap = G.WeakMap, Array = G.Array;
  var ArrayBuffer = G.ArrayBuffer, Object = G.Object, JSON = G.JSON;
  var String = G.String, Number = G.Number, BigInt = G.BigInt, Reflect = G.Reflect, Error = G.Error;
  var specs = new Map(), classes = new Map(), javaObjects = new Map();
  var objectRefs = new WeakMap(), arrayRefs = new WeakMap(), scriptRefs = new WeakMap();
  var arrays = new Map(), scripts = new Map(), localRefs = new WeakMap(), localObjects = new WeakMap();
  var arrayTargets = new Map(), dirtyArrays = new Set(), nativeArrays = new Set();
  var objectTypes = new WeakMap();
  var nextId = 0;
  function error(className, message) {
    var e = new Error(message);
    e.name = className.slice(className.lastIndexOf(".") + 1);
    e.className = className;
    e.getMessage = function () { return message; };
    throw e;
  }
  function scriptToken(value) {
    var token = scriptRefs.get(value);
    if (!token) { token = "js:" + (++nextId); scriptRefs.set(value, token); scripts.set(token, value); }
    return token;
  }
  function encode(value, visiting, forceArray) {
    if (value === undefined || value === null) return null;
    if (typeof value === "bigint") return {$long:String(value)};
    if (typeof value === "number" && !Number.isFinite(value)) return {$number:String(value).toLowerCase()};
    if (typeof value !== "object" && typeof value !== "function") return value;
    if (objectRefs.has(value)) return {$java:objectRefs.get(value)};
    if (localRefs.has(value)) return {$script:scriptToken(value), class:localRefs.get(value).name};
    visiting = visiting || new Set();
    if (Array.isArray(value) || ArrayBuffer.isView(value)) {
      var token = arrayRefs.get(value);
      if (!token) {
        token = "js:" + (++nextId); arrayRefs.set(value, token); arrays.set(token, value);
        arrayTargets.set(token, value); nativeArrays.add(token);
      }
      if (!forceArray && token.indexOf("host:") === 0) return {$arrayRef:token};
      if (visiting.has(value)) error("java.lang.IllegalArgumentException", "Cyclic Java array argument");
      visiting.add(value);
      var out = {$array:Array.from(value, function (item) { return encode(item, visiting); }), token:token};
      visiting.delete(value);
      return out;
    }
    var id = scriptToken(value);
    if (visiting.has(value)) return {$script:id};
    visiting.add(value);
    var fields = Object.create(null);
    Object.keys(value).forEach(function (key) {
      if (typeof value[key] !== "function") fields[key] = encode(value[key], visiting);
    });
    visiting.delete(value);
    return {$script:id, value:fields};
  }
  function decode(value) {
    if (!value || typeof value !== "object") return value;
    if (value.$java) return instance(value.class, value.$java);
    if (value.$script) {
      if (!scripts.has(value.$script)) error("java.lang.IllegalArgumentException", "Unknown JavaScript object reference");
      return scripts.get(value.$script);
    }
    if (value.$long !== undefined) return BigInt(value.$long);
    if (value.$number !== undefined) return Number(value.$number);
    if (value.$arrayRef) {
      if (!arrays.has(value.$arrayRef)) error("java.lang.IllegalArgumentException", "Unknown Java array reference");
      return arrays.get(value.$arrayRef);
    }
    if (value.$array) {
      var target = arrays.get(value.token);
      if (!target) {
        var raw = [];
        target = trackedArray(raw, value.token);
        arrays.set(value.token, target); arrayRefs.set(target, value.token); arrayTargets.set(value.token, raw);
      }
      var items = value.$array.map(decode);
      var destination = arrayTargets.get(value.token);
      if (Array.isArray(destination)) { destination.length = items.length; }
      for (var i = 0; i < items.length; i++) destination[i] = items[i];
      dirtyArrays.delete(value.token);
      return target;
    }
    if (Array.isArray(value)) return value.map(decode);
    var result = Object.create(null);
    Object.keys(value).forEach(function (key) { result[key] = decode(value[key]); });
    return result;
  }
  function trackedArray(raw, token) {
    return new Proxy(raw, {set:function (object, key, item) {
      object[key] = item; dirtyArrays.add(token); return true;
    },deleteProperty:function (object, key) {
      delete object[key]; dirtyArrays.add(token); return true;
    }});
  }
  function call(action, name, method, receiver, args) {
    var request = {action:action, class:name, method:method, args:Array.from(args || [], function (value) { return encode(value); })};
    if (receiver) request.object = {$java:receiver};
    // Synchronize exposed backing arrays before a call. The returned snapshots
    // also carry writes to Java output parameters, including typed JS arrays.
    // Returned host arrays are proxies which mark writes. Original JS arrays
    // cannot be replaced, so their shared backing data is synchronized explicitly.
    var changed = new Set(dirtyArrays);
    nativeArrays.forEach(function (token) { changed.add(token); });
    request.arrays = Array.from(changed, function (token) { return encode(arrays.get(token), undefined, true); });
    var result = JSON.parse(__py_java_dispatch(JSON.stringify(request)));
    if (result.error) error(result.error.className, result.error.message);
    (result.arrays || []).forEach(decode);
    changed.forEach(function (token) { dirtyArrays.delete(token); });
    return decode(result.value);
  }
  function methodNames(name) {
    var spec = specs.get(name), names = new Set(Object.keys(spec.methods || {}));
    (spec.parents || []).forEach(function (parent) {
      if (specs.has(parent)) methodNames(parent).forEach(function (key) { names.add(key); });
    });
    return names;
  }
  function instance(name, token) {
    if (javaObjects.has(token)) return javaObjects.get(token);
    var spec = specs.get(name), methods = methodNames(name), functions = new Map();
    var target = Object.create(null);
    var object = new Proxy(target, {
      get: function (_, key) {
        if (key === Symbol.toPrimitive) return function () { return call("call", name, "toString", token, []); };
        if (key === Symbol.toStringTag) return name;
        if (key === Symbol.iterator && spec.sequence) return function () {
          var iterator = call("call", name, "iterator", token, []);
          return {next:function () { return iterator.hasNext() ? {value:iterator.next(), done:false} : {done:true}; }};
        };
        if (key === "length" && spec.sequence) return call("call", name, "size", token, []);
        if (spec.sequence && typeof key === "string" && /^(0|[1-9]\d*)$/.test(key)) {
          var index = Number(key);
          if (index >= call("call", name, "size", token, [])) return undefined;
          if (methods.has("get")) return call("call", name, "get", token, [index]);
          return call("call", name, "toArray", token, [])[index];
        }
        if ((spec.fields || []).indexOf(key) >= 0) return call("get", name, key, token, []);
        if (methods.has(key)) {
          if (!functions.has(key)) functions.set(key, function () {
            // JSON.stringify supplies a property-name argument to toJSON.
            // This transport helper is not a Java method overload.
            return call("call", name, key, token, key === "toJSON" ? [] : arguments);
          });
          return functions.get(key);
        }
        if (key === "then" || typeof key === "symbol" || key === "toJSON") return undefined;
        // Method references remain callable so unsupported members report the
        // class/member path, rather than a misleading "undefined is not a function".
        return function () { return call("call", name, key, token, arguments); };
      },
      set: function (_, key) { error("java.lang.UnsupportedOperationException", "Unsupported Java field write: " + name + "." + String(key)); }
    });
    objectRefs.set(object, token);
    objectTypes.set(object, name);
    javaObjects.set(token, object);
    return object;
  }
  function isInstance(object, name) {
    var token = objectRefs.get(object), local = localRefs.get(object);
    var actual;
    if (token) { actual = object.getClass().getName(); }
    else if (local) actual = local.name;
    if (!actual) return false;
    function matches(current) {
      return current === name || name === "java.lang.Object" ||
        (specs.get(current).parents || []).some(matches);
    }
    return matches(actual);
  }
  function installClass(spec) {
    specs.set(spec.name, spec);
    var construct = function () {
      if (spec.local) observeAdapter(spec.name, "<init>");
      return spec.local ? wrapLocal(spec.name, Reflect.construct(spec.local, Array.from(arguments, unwrapLocal))) :
        call("construct", spec.name, "", null, arguments);
    };
    Object.defineProperty(construct, Symbol.hasInstance, {value:function (object) { return isInstance(object, spec.name); }});
    Object.defineProperty(construct, "__javaClassName", {value:spec.name});
    var proxy = new Proxy(construct, {
      get:function (target, key) {
        if (key in target || typeof key === "symbol") return target[key];
        if (spec.localStatics && key in spec.localStatics) return spec.localStatics[key];
        if (spec.statics && key in spec.statics) return function () { return call("static", spec.name, key, null, arguments); };
        if (spec.constants && key in spec.constants) return decode(spec.constants[key]);
        if (key === "then") return undefined;
        var inner = classes.get(spec.name + "." + key);
        if (inner) return inner;
        return function () { error("java.lang.NoSuchMethodException", "Unsupported Java static member: " + spec.name + "." + key); };
      }
    });
    classes.set(spec.name, proxy);
    return proxy;
  }
  function unwrapLocal(value) {
    return localRefs.has(value) ? localRefs.get(value).value : value;
  }
  function observeAdapter(name, method) {
    // The host catalogue records adapter calls without moving live JS objects
    // across the boundary. Execution stays in its explicitly registered adapter.
    var response = JSON.parse(__py_java_dispatch(JSON.stringify({action:"adapter", class:name, method:method})));
    if (response.error) error(response.error.className, response.error.message);
  }
  var localReturnTypes = {
    "okhttp3.MediaType.parse":"okhttp3.MediaType", "okhttp3.RequestBody.create":"okhttp3.RequestBody",
    "okhttp3.Request.Builder.build":"okhttp3.Request", "okhttp3.OkHttpClient.newCall":"okhttp3.Call",
    "okhttp3.Call.execute":"okhttp3.Response", "okhttp3.Response.body":"okhttp3.ResponseBody",
    "org.jsoup.Jsoup.parse":"org.jsoup.nodes.Document",
    "org.jsoup.nodes.Document.createElement":"org.jsoup.nodes.Element",
    "org.jsoup.nodes.Element.select":"org.jsoup.select.Elements", "org.jsoup.nodes.Element.children":"org.jsoup.select.Elements",
    "org.jsoup.nodes.Element.parent":"org.jsoup.nodes.Element", "org.jsoup.select.Elements.toArray":"org.jsoup.nodes.Element[]",
    "org.jsoup.select.Elements.get":"org.jsoup.nodes.Element", "org.jsoup.select.Elements.first":"org.jsoup.nodes.Element",
    "org.jsoup.select.Elements.last":"org.jsoup.nodes.Element"
  };
  function wrapLocal(name, value) {
    if (value == null || (typeof value !== "object" && typeof value !== "function")) return value;
    if (localObjects.has(value)) return localObjects.get(value);
    var functions = new Map();
    var proxy = new Proxy(value, {get:function (target, key) {
      if (key === "getClass" && !(key in target)) return function () {
        return call("static", "java.lang.Class", "forName", null, [name]);
      };
      if (key === "equals" && !(key in target)) return function (other) { return proxy === other; };
      var member = target[key];
      if (typeof member !== "function") return name === "org.jsoup.select.Elements" && typeof key === "string" && /^\d+$/.test(key) ? wrapLocal("org.jsoup.nodes.Element", member) : member;
      if (!functions.has(key)) functions.set(key, function () {
        if (typeof key === "string") observeAdapter(name, key);
        var args = Array.from(arguments, unwrapLocal);
        if (name === "org.jsoup.select.Elements" && typeof args[0] === "function") {
          var callback = args[0];
          args[0] = function () {
            return callback.apply(this, Array.from(arguments, function (item) {
              if (item && typeof item === "object" && item.__jsoupNodeId)
                return wrapLocal("org.jsoup.nodes.Element", item);
              return item === target ? proxy : item;
            }));
          };
        }
        var out = member.apply(target, args);
        if (out === target) return proxy;
        var returnType = localReturnTypes[name + "." + key] ||
          (name === "org.jsoup.nodes.Document" ? localReturnTypes["org.jsoup.nodes.Element." + key] : undefined);
        if (returnType === "org.jsoup.nodes.Element[]") return out.map(function (item) {return wrapLocal("org.jsoup.nodes.Element",item);});
        return returnType ? wrapLocal(returnType, out) : out;
      });
      return functions.get(key);
    }, set:function (target, key, value) { target[key] = unwrapLocal(value); return true; }});
    localRefs.set(proxy, {name:name, value:value}); localObjects.set(value, proxy);
    return proxy;
  }
  function registerLocal(name, original, options) {
    options = options || {};
    var statics = Object.create(null);
    Object.keys(original || {}).forEach(function (key) {
      var member = original[key];
      if (typeof member === "function" && key !== "Builder") statics[key] = function () {
        observeAdapter(name, key);
        var out = member.apply(original, Array.from(arguments, unwrapLocal));
        var returnType = localReturnTypes[name + "." + key];
        return returnType ? wrapLocal(returnType, out) : out;
      };
      else if (typeof member !== "function") statics[key] = member;
    });
    var methods = Object.create(null);
    if (original && original.prototype) Object.getOwnPropertyNames(original.prototype).forEach(function (key) {
      if (key !== "constructor" && typeof original.prototype[key] === "function") methods[key] = [];
    });
    return installClass({name:name, methods:methods, statics:Object.fromEntries(Object.keys(statics).map(function (key) {return [key,[]];})),
      local:typeof original === "function" ? original : function () {
      error("java.lang.NoSuchMethodException", "No registered constructor: " + name);
    }, localStatics:statics, parents:options.parents || ["java.lang.Object"], adapter:"javascript"});
  }
  function packageTree() {
    var root = Object.create(null);
    classes.forEach(function (cls, name) {
      var parts = name.split("."), node = root;
      for (var i = 0; i < parts.length - 1; i++) {
        // Inner classes are installed on their parent class through its proxy.
        var prefix = parts.slice(0, i + 1).join(".");
        if (classes.has(prefix)) { node = null; break; }
        if (!node[parts[i]]) node[parts[i]] = Object.create(null);
        node = node[parts[i]];
      }
      if (node) node[parts[parts.length - 1]] = cls;
    });
    function seal(node, prefix) {
      Object.keys(node).forEach(function (key) {
        if (typeof node[key] !== "function") node[key] = seal(node[key], prefix ? prefix + "." + key : key);
      });
      return new Proxy(node, {get:function (target, key) {
        if (key in target || typeof key === "symbol" || key === "then") return target[key];
        error("java.lang.NoClassDefFoundError", "Unsupported Java class/package: " + (prefix ? prefix + "." : "") + key);
      }});
    }
    return seal(root, "");
  }
  function importClass(scope, cls) {
    if (!cls || !cls.__javaClassName) error("java.lang.IllegalArgumentException", "importClass requires a registered Java class");
    var shortName = cls.__javaClassName.split(".").pop();
    if (Object.prototype.hasOwnProperty.call(scope, shortName) && scope[shortName] !== cls)
      error("java.lang.IllegalArgumentException", "Conflicting imported Java class: " + shortName);
    scope[shortName] = cls;
  }
  function importPackage(scope, pkg) {
    Object.keys(pkg).forEach(function (key) {
      if (typeof pkg[key] === "function" && pkg[key].__javaClassName) {
        // Rhino resolves imported packages after existing scope properties.
        // Native Map/Set and source-defined identifiers keep precedence.
        if (Object.prototype.hasOwnProperty.call(scope, key)) return;
        importClass(scope, pkg[key]);
      }
    });
  }
  G.__installJavaRuntime = function (manifest) {
    var old = G.Packages;
    var localNames = ["okhttp3.MediaType", "okhttp3.RequestBody", "okhttp3.Request", "okhttp3.Request.Builder",
      "okhttp3.OkHttpClient", "org.jsoup.Jsoup"];
    localNames.forEach(function (name) {
      var value = name.split(".").reduce(function (node, key) { return node && node[key]; }, old);
      registerLocal(name, value);
    });
    ["okhttp3.Call", "okhttp3.Response", "okhttp3.ResponseBody", "org.jsoup.nodes.Element", "org.jsoup.select.Elements"].forEach(function (name) { registerLocal(name, null); });
    registerLocal("org.jsoup.nodes.Document", null, {parents:["org.jsoup.nodes.Element"]});
    manifest.forEach(function (spec) { if (spec.adapter !== "javascript") installClass(spec); });
    G.Packages = packageTree();
    Object.keys(G.Packages.java).forEach(function (key) { G.java[key] = G.Packages.java[key]; });
    G.javax = G.Packages.javax; G.org = G.Packages.org; G.android = G.Packages.android;
    G.okhttp3 = G.Packages.okhttp3; G.cn = G.Packages.cn;
    var element = G.__vJsoupElement, elements = G.__vJsoupElements;
    G.__vJsoupElement = function (markup) { return wrapLocal("org.jsoup.nodes.Element", element(markup)); };
    G.__vJsoupElements = function (items) { return wrapLocal("org.jsoup.select.Elements", elements(items)); };
    G.__vByteInput = function (bytes) { return new G.Packages.java.io.ByteArrayInputStream(bytes); };
    G.Java = {type:function (name) {
      if (!classes.has(name)) error("java.lang.ClassNotFoundException", "Unsupported Java class: " + name);
      return classes.get(name);
    }};
    G.importClass = function () { Array.from(arguments).forEach(function (cls) { importClass(G, cls); }); };
    G.importPackage = function () { Array.from(arguments).forEach(function (pkg) { importPackage(G, pkg); }); };
    G.JavaImporter = function () {
      var scope = Object.create(null);
      Object.defineProperties(scope, {
        importClass:{value:function () { Array.from(arguments).forEach(function (cls) { importClass(scope, cls); }); return scope; }},
        importPackage:{value:function () { Array.from(arguments).forEach(function (pkg) { importPackage(scope, pkg); }); return scope; }}
      });
      Array.from(arguments).forEach(function (value) {
        if (typeof value === "function") importClass(scope, value); else importPackage(scope, value);
      });
      return scope;
    };
    // Public diagnostics describe compatibility scope; they do not expose handles.
    G.__javaCompatibility = function () {
      return Array.from(specs.values(), function (spec) { return {name:spec.name, backend:spec.adapter || "python",
        constructors:spec.constructors || [], methods:spec.methods || {}, statics:spec.statics || {}, fields:spec.fields || []}; });
    };
    G.__javaToHost = function (value) {
      if (value && objectRefs.has(value)) {
        var name = objectTypes.get(value), spec = specs.get(name);
        if (name === "java.lang.String") return value.toString();
        if (methodNames(name).has("toJSON")) return value.toJSON();
        if ((spec.fields || []).length) {
          var fields = Object.create(null);
          spec.fields.forEach(function (key) { fields[key] = value[key]; });
          return fields;
        }
        error("java.lang.IllegalArgumentException", "Cannot transfer Java object to Legado host: " + name);
      }
      if (ArrayBuffer.isView(value)) return Array.from(value);
      return value;
    };
    G.__javaRuleResult = function (value) {
      function localRef(item) {
        return item && (localRefs.get(item) || localRefs.get(localObjects.get(item)));
      }
      var ref = localRef(value);
      if (ref && (ref.name === "org.jsoup.nodes.Element" || ref.name === "org.jsoup.nodes.Document"))
        return JSON.stringify({type:"htmlElement",value:ref.value.__jsoupNodeId});
      if (ref && ref.name === "org.jsoup.select.Elements")
        return JSON.stringify({type:"htmlElements",value:ref.value.__jsoupNodeIds});
      if (Array.isArray(value) && value.length && value.every(function (item) {
        var element = localRef(item); return element && element.name === "org.jsoup.nodes.Element";
      })) return JSON.stringify({type:"htmlElements",value:value.map(function (item) {return localRef(item).value.__jsoupNodeId;})});
      var type = typeof value;
      if (type === "undefined" || type === "function" || type === "symbol") return '{"type":"null","value":null}';
      if (type === "bigint") value = String(value);
      else if (type === "number") {
        if (!Number.isFinite(value)) { type = "numberSpecial"; value = String(value); }
        else if (Number.isInteger(value) && value >= -2147483648 && value <= 2147483647) type = "int";
      }
      // Serialize before returning from Context.eval: Object.json() does not
      // establish the native callback state required by a Java object's toJSON.
      return JSON.stringify({type:type,value:value}, function (key, item) {
        if (typeof item === "bigint") return String(item);
        return G.__javaToHost(item);
      });
    };
  };
})(globalThis);
