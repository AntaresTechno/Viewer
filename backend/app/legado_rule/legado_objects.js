/*
 * legado_objects.js — JS-side wrappers restoring the *object* shapes legado
 * exposes to rule scripts (StrResponse, login-info Map).
 *
 * Why this file exists: the Python<->JS bridges can only cross the boundary as
 * scalars (quickjs raises "Can not convert Python result to JS" for a Python
 * list/dict). legado book sources, however, expect real objects:
 *
 *   java.ajaxAll(urls)       -> Array<StrResponse>  (item.body())
 *   java.connect(url)        -> StrResponse         (.raw().request().url())
 *   source.getLoginInfoMap() -> java.util.Map       (.get(key))
 *
 * The Python side therefore returns JSON *strings*, and this prelude turns them
 * back into objects. Injected after rhino_compat.js and before the source
 * jsLib in QuickJS.
 */
/* eslint-disable */

(function () {
  var G =
    (typeof globalThis !== "undefined" && globalThis) ||
    (typeof self !== "undefined" && self) ||
    this;
  var String = G.String, Array = G.Array, Object = G.Object, JSON = G.JSON, Number = G.Number;

  function toObject(raw) {
    var o = raw;
    if (typeof raw === "string") {
      try {
        o = JSON.parse(raw);
      } catch (e) {
        o = {};
      }
    }
    return o && typeof o === "object" ? o : {};
  }

  function toArray(raw) {
    var arr = raw;
    if (typeof raw === "string") {
      try {
        arr = JSON.parse(raw);
      } catch (e) {
        arr = [];
      }
    }
    if (arr === null || arr === undefined) return [];
    return Array.isArray(arr) ? arr : [arr];
  }

  // Rhino exposes Java List methods alongside indexed access and iteration.
  function javaList(raw) {
    var items = toArray(raw);
    function check(index, allowEnd) {
      if (!Number.isInteger(index) || index < 0 || index >= items.length + (allowEnd ? 1 : 0))
        throw new RangeError("List index out of bounds");
    }
    var methods = {
      size:function(){return items.length;}, isEmpty:function(){return !items.length;},
      get:function(index){check(index,false);return items[index];},
      set:function(index,value){check(index,false);var old=items[index];items[index]=value;return old;},
      add:function(index,value){if(arguments.length===1){items.push(index);return true;}check(index,true);items.splice(index,0,value);},
      clear:function(){items.length=0;}, contains:function(value){return items.indexOf(value)>=0;},
      toArray:function(){return items.slice();},
      iterator:function(){var index=0;return {hasNext:function(){return index<items.length;},
        next:function(){if(index>=items.length)throw new Error("No such element");return items[index++];}};}
    };
    for(var key in methods) Object.defineProperty(items,key,{value:methods[key],configurable:true});
    return items;
  }
  G.__vJavaList = javaList;

  if (typeof java.toURL === "function") {
    var toURL = java.toURL;
    java.toURL = function() {
      var value = JSON.parse(toURL.apply(java, arguments));
      if (value.searchParams !== null) value.searchParams = mkMap(value.searchParams);
      return value;
    };
  }

  // Mirrors io.legado.app.help.http.StrResponse: body()/url()/code()/raw()
  // plus the `.raw().request().url()` chain sources use to read a final
  // (post-redirect) URL.
  function mkResponse(raw) {
    var o = toObject(raw);
    var body = o.body !== undefined && o.body !== null ? String(o.body) : "";
    var url = o.url !== undefined && o.url !== null ? String(o.url) : "";
    var code = o.code !== undefined ? parseInt(o.code, 10) : 0;
    if (isNaN(code)) code = 0;
    var message = o.message !== undefined ? String(o.message) : "";
    var headers = o.headers && typeof o.headers === "object" ? o.headers : {};
    var method = o.method !== undefined ? String(o.method) : "GET";
    function headerValues(name) {
      var wanted = String(name == null ? "" : name).toLowerCase();
      var keys = Object.keys(headers);
      for (var i = 0; i < keys.length; i++) {
        if (String(keys[i]).toLowerCase() === wanted) {
          var value = headers[keys[i]];
          return Array.isArray(value) ? value : [String(value)];
        }
      }
      return [];
    }

    var request = {
      url: function () {
        return url;
      },
      method: function () {
        return method;
      },
      headers: function (name) {
        return arguments.length ? headerValues(name) : headers;
      },
    };
    var rawResp = {
      request: function () {
        return request;
      },
      code: function () {
        return code;
      },
      statusCode: function () {
        return code;
      },
      message: function () {
        return message;
      },
      headers: function (name) {
        return arguments.length ? headerValues(name) : headers;
      },
      isSuccessful: function () {
        return code >= 200 && code < 400;
      },
    };

    return {
      body: function () {
        return body;
      },
      url: function () {
        return url;
      },
      code: function () {
        return code;
      },
      statusCode: function () {
        return code;
      },
      message: function () {
        return message;
      },
      headers: function (name) {
        return arguments.length ? headerValues(name) : headers;
      },
      header: function (name) {
        var wanted = String(name == null ? "" : name).toLowerCase();
        var keys = Object.keys(headers);
        for (var i = 0; i < keys.length; i++) {
          if (String(keys[i]).toLowerCase() === wanted) return headers[keys[i]];
        }
        return null;
      },
      raw: function () {
        return rawResp;
      },
      isSuccessful: function () {
        return code >= 200 && code < 400;
      },
      callTime: function () {
        return 0;
      },
      errorBody: function () {
        return null;
      },
      toString: function () {
        return body;
      },
    };
  }

  // A java.util.Map-alike. legado hands rule scripts a MutableMap and sources
  // call `.get(key)` on it; a plain JS object has no `.get`. Deliberately NOT
  // named `Map` — book sources routinely shadow that identifier with their own
  // helper function (e.g. the 番茄 source's `function Map(e) {...}`).
  // Data keys are also mirrored as own properties so `map['key']` index reads
  // work like Java map access in Rhino.
  function mkMap(raw, keepTypes) {
    var data = toObject(raw);
    var map = {
      get: function (k) {
        var v = data[k];
        return v === undefined || v === null ? null : (keepTypes ? v : String(v));
      },
      put: function (k, v) {
        data[k] = v;
        if (!(k in map) || typeof map[k] !== "function") map[k] = v;
        return v;
      },
      // legado 的 InfoMap.set 有两种用法，都要支持：
      //   infoMap.set(newMap)   —— 整体替换（MutableMap.set(map)）
      //   infoMap.set(k, v)     —— 单个键（两参形式）
      set: function (k, v) {
        if (arguments.length === 1) {
          var obj = toObject(k);
          Object.keys(data).forEach(function (key) {
            delete data[key];
          });
          Object.keys(obj).forEach(function (key) {
            data[key] = obj[key];
          });
          rebind();
          return data;
        }
        data[k] = v;
        if (!(k in map) || typeof map[k] !== "function") map[k] = v;
        return v;
      },
      // InfoMap.save(time, need)：写盘。持久化由 bridge 在 put/set 时落盘，
      // 这里只需是可调用对象 —— 书源 saveKeys() 会显式调用它。
      save: function (time, need) {
        return true;
      },
      remove: function (k) {
        delete data[k];
        if (!(k in map) || typeof map[k] !== "function") delete map[k];
      },
      containsKey: function (k) {
        return Object.prototype.hasOwnProperty.call(data, String(k));
      },
      isEmpty: function () {
        return Object.keys(data).length === 0;
      },
      size: function () {
        return Object.keys(data).length;
      },
      keySet: function () {
        return Object.keys(data);
      },
      values: function () {
        return Object.keys(data).map(function (k) {
          return data[k];
        });
      },
      forEach: function (fn) {
        Object.keys(data).forEach(function (k) {
          fn(data[k], k);
        });
      },
      toJSON: function () {
        return data;
      },
      toString: function () {
        return JSON.stringify(data);
      },
    };
    // 数据键直铺为自身属性（键名与方法冲突时以方法为准），
    // `map['key']` 下标读法与 Java Map 语义一致。
    function rebind() {
      Object.keys(data).forEach(function (k) {
        if (!(k in map) || typeof map[k] !== "function") map[k] = data[k];
      });
    }
    rebind();
    return map;
  }

  G.__vMkMap = mkMap;

  if (typeof java !== "undefined" && java) {
    // Python QuickJS callbacks can only return scalar values.  getElement(s)
    // therefore crosses the boundary as JSON and is restored to real
    // Jsoup Element facades (select/attr/text/... callable on items).
    var _getElements = java.getElements;
    java.getElements = function (rule) {
      if (!_getElements) return [];
      var items;
      try { items = toArray(_getElements.apply(java, arguments)); }
      catch (e) { return []; }
      var mkElement = G.__vJsoupElement;
      var mkElements = G.__vJsoupElements;
      var facades = items.map(function (item) {
        if (item === null || item === undefined) return null;
        if (typeof item === "object") return item;
        return typeof mkElement === "function" ? mkElement(item) : item;
      });
      // Elements 兼容面：`.size()/.get()/.first()/.text()` 与 `[0]`/`.length`
      // 两类书源写法都要可用（java.util.List / JS 数组双外形）。
      if (typeof mkElements === "function") return mkElements(facades);
      return facades;
    };
    var _getElement = java.getElement;
    java.getElement = function (rule) {
      if (!_getElement) return null;
      var mkElement = G.__vJsoupElement;
      var mkElements = G.__vJsoupElements;
      try {
        var rawElement = _getElement.apply(java, arguments);
        var parsed = rawElement;
        if (typeof parsed === "string") {
          try { parsed = JSON.parse(parsed); } catch (e) { /* keep raw */ }
        }
        if (parsed === null || parsed === undefined) return null;
        if (typeof mkElements === "function" && typeof mkElement === "function") {
          if (Array.isArray(parsed)) {
            // legado：CSS 规则的 getElement 返回 Elements 集合，
            // .attr/.html 等集合方法取首个元素。
            return mkElements(parsed);
          }
          if (typeof parsed !== "object") return mkElement(parsed);
          return parsed;
        }
        return parsed;
      } catch (e) { return null; }
    };

    // java.getStringList crosses as a JSON string and is restored to a real
    // JS Array (sources rely on .length / index access / .map).
    var _getStringList = java.getStringList;
    java.getStringList = function (rule) {
      if (!_getStringList) return [];
      try { return javaList(_getStringList.apply(java, arguments)); }
      catch (e) { return []; }
    };

    // java.strBytes returns a JSON byte array; restore to a JS number array.
    var _strBytes = java.strBytes;
    java.strBytes = function (s) {
      if (!_strBytes) return [];
      try { return toArray(_strBytes.apply(java, arguments)); }
      catch (e) { return []; }
    };

    var _get = java.get;
    java.get = function (target) {
      if (!_get) return mkResponse({});
      var raw = _get.apply(java, arguments);
      return /^https?:\/\//i.test(String(target || "")) ? mkResponse(raw) : raw;
    };

    // ByteArray APIs must return native arrays before being passed to another
    // bridge method (e.g. strToBytes -> bytesToStr, readFile -> queryTTF).
    ["strToBytes", "readFile", "hexDecodeToByteArray",
     "getZipByteArrayContent", "getRarByteArrayContent", "get7zByteArrayContent"].forEach(function (name) {
      var method = java[name];
      if (typeof method === "function") java[name] = function () {
        return toArray(method.apply(java, arguments));
      };
    });

    if (java.getFileHandle) java.getFile = function (path) {
      var handle = java.getFileHandle(path);
      return {
        exists: function () { return java.fileExists(handle); },
        length: function () { return java.fileLength(handle); },
        getPath: function () { return java.filePath(handle); },
        getAbsolutePath: function () { return java.filePath(handle); },
        toString: function () { return java.filePath(handle); },
      };
    };

    if (java.queryTTF) {
      var _queryTTF = java.queryTTF;
      var _queryBase64TTF = java.queryBase64TTF;
      function fontObject(handle) {
        if (handle == null) return null;
        return {
          getGlyfIdByUnicode: function (code) { return java.ttfGetGlyfIdByUnicode(handle, code); },
          getGlyfByUnicode: function (code) { return java.ttfGetGlyfByUnicode(handle, code); },
          getUnicodeByGlyf: function (glyph) { return java.ttfGetUnicodeByGlyf(handle, glyph); },
          getGlyfById: function (id) { return java.ttfGetGlyfById(handle, id); },
          isBlankUnicode: function (code) { return java.ttfIsBlankUnicode(handle, code); },
          unicodeToGlyphId: mkMap(java.ttfGetMap(handle, "unicodeToGlyphId"), true),
          unicodeToGlyph: mkMap(java.ttfGetMap(handle, "unicodeToGlyph"), true),
          glyphToUnicode: mkMap(java.ttfGetMap(handle, "glyphToUnicode"), true),
          toJSON: function () { return handle; },
        };
      }
      java.queryTTF = function () { return fontObject(_queryTTF.apply(java, arguments)); };
      java.queryBase64TTF = function () { return fontObject(_queryBase64TTF.apply(java, arguments)); };
    }

    var _post = java.post;
    if (java.startBrowserAwait) {
      var _startBrowserAwait = java.startBrowserAwait;
      java.startBrowserAwait = function () {return mkResponse(_startBrowserAwait.apply(java,arguments));};
    }
    java.post = function () {
      return mkResponse(_post ? _post.apply(java, arguments) : {});
    };

    var _ajaxAll = java.ajaxAll;
    java.ajaxAll = function (urls) {
      if (!_ajaxAll) return [];
      var raw;
      try {
        raw = _ajaxAll.apply(java, arguments);
      } catch (e) {
        return [];
      }
      return toArray(raw).map(function (item) {
        return mkResponse(item);
      });
    };
    if (java.ajaxTestAll) {
      var _ajaxTestAll = java.ajaxTestAll;
      java.ajaxTestAll = function () {
        return toArray(_ajaxTestAll.apply(java, arguments)).map(mkResponse);
      };
    }

    var _connect = java.connect;
    java.connect = function (urlStr) {
      if (!_connect) return mkResponse({});
      var raw;
      try {
        raw = _connect.apply(java, arguments);
      } catch (e) {
        return mkResponse({});
      }
      return mkResponse(raw);
    };

    var _head = java.head;
    java.head = function (urlStr) {
      if (!_head) return mkResponse({});
      var raw;
      try {
        raw = _head.apply(java, arguments);
      } catch (e) {
        return mkResponse({});
      }
      return mkResponse(raw);
    };

    // Android's createSymmetricCrypto returns a Crypto object.  Python 侧
    // 生成 handle（同 transformation/key/iv 幂等复用），这里闭包还原对象
    // 外形；decrypt 字节数组以 JSON 数字数组跨桥并还原为真数组。
    if (java.createSymmetricCrypto) {
      var _createSym = java.createSymmetricCrypto;
      java.createSymmetricCrypto = function (transformation, key, iv) {
        if (java.symEncrypt == null) {
          // 老桥无 T5 方法面：退回 AES-only 垫片
          return {
            decryptStr: function (data) {
              return java.aesBase64DecodeToString(
                data, key, transformation || "AES/ECB/PKCS7Padding", iv || ""
              );
            },
          };
        }
        var handle = _createSym(transformation || "AES/ECB/PKCS5Padding", key, iv);
        var obj = {
          setIv: function (iv2) {
            java.symSetIv(handle, iv2);
            return obj;
          },
          encrypt: function (data, charset) {
            return toArray(java.symEncrypt(handle, data, charset));
          },
          encryptBase64: function (data, charset) {
            return java.symEncryptBase64(handle, data, charset);
          },
          encryptHex: function (data, charset) {
            return java.symEncryptHex(handle, data, charset);
          },
          encryptStr: function (data, charset) {
            return java.symEncryptStr(handle, data, charset);
          },
          decrypt: function (data) {
            return toArray(java.symDecrypt(handle, data));
          },
          decryptStr: function (data) {
            return java.symDecryptStr(handle, data);
          },
          decryptHex: function (data) {
            return toArray(java.symDecryptHex(handle, data));
          },
          decryptBase64: function (data) {
            return toArray(java.symDecryptBase64(handle, data));
          },
        };
        return obj;
      };
    }

    // createAsymmetricCrypto / createSign：同 handle + 门面模式。
    if (java.createAsymmetricCrypto) {
      var _createAsym = java.createAsymmetricCrypto;
      java.createAsymmetricCrypto = function (transformation) {
        var handle = _createAsym(transformation);
        var obj = {
          setPrivateKey: function (key) {
            java.asymSetPrivateKey(handle, key);
            return obj;
          },
          setPublicKey: function (key) {
            java.asymSetPublicKey(handle, key);
            return obj;
          },
          encrypt: function (data, usePublicKey) {
            return toArray(java.asymEncrypt(handle, data, usePublicKey !== false));
          },
          encryptBase64: function (data, usePublicKey) {
            return java.asymEncryptBase64(handle, data, usePublicKey !== false);
          },
          encryptHex: function (data, usePublicKey) {
            return java.asymEncryptHex(handle, data, usePublicKey !== false);
          },
          decrypt: function (data, usePublicKey) {
            return toArray(java.asymDecrypt(handle, data, usePublicKey === true));
          },
          decryptStr: function (data, usePublicKey) {
            return java.asymDecryptStr(handle, data, usePublicKey === true);
          },
          decryptBase64: function (data, usePublicKey) {
            return toArray(java.asymDecryptBase64(handle, data, usePublicKey === true));
          },
          decryptHex: function (data, usePublicKey) {
            return toArray(java.asymDecryptHex(handle, data, usePublicKey === true));
          },
        };
        return obj;
      };
    }
    if (java.createSign) {
      var _createSign = java.createSign;
      java.createSign = function (algorithm) {
        var handle = _createSign(algorithm);
        var obj = {
          setPrivateKey: function (key) {
            java.signSetPrivateKey(handle, key);
            return obj;
          },
          setPublicKey: function (key) {
            java.signSetPublicKey(handle, key);
            return obj;
          },
          sign: function (data) {
            return toArray(java.signSign(handle, data));
          },
          signHex: function (data) {
            return java.signSignHex(handle, data);
          },
          signBase64: function (data) {
            return java.signSignBase64(handle, data);
          },
          verify: function (data, signature) {
            return java.signVerify(handle, data, signature);
          },
        };
        return obj;
      };
    }
  }

  // infoMap（发现页输入）桥 → MutableMap 形态。
  //
  // legado 的 `InfoMap : MutableMap<String, String>`，书源**两种取法都用**：
  //   infoMap['关键词：']     ← 下标（番茄书源通篇这个写法）
  //   infoMap.get('关键词：') ← 方法
  // 但桥对象只有方法、没有数据字段，下标读出来是 undefined，番茄的每条
  // action 都会静默拿到空值。这里把桥包一层：优先透传数据键，键名撞上
  // 桥方法名时（极罕见）以方法为准，其余方法照旧。
  if (typeof infoMap !== "undefined" && infoMap) {
    var _infoMapBridge = infoMap;
    var _infoMapGet = typeof infoMap.get === "function" ? infoMap.get : null;
    var _infoMapPut = typeof infoMap.put === "function" ? infoMap.put : null;
    if (_infoMapGet) {
      var _infoMapData = toObject(
        typeof infoMap.toJSON === "function" ? infoMap.toJSON() : {}
      );
      var _infoMapProxy = {};
      // 数据键（不存在于桥方法集合里时才铺开，避免覆盖 get/put/save…）
      Object.keys(_infoMapData).forEach(function (key) {
        if (!(key in _infoMapBridge)) _infoMapProxy[key] = _infoMapData[key];
      });
      // 桥方法：读写都落到桥（持久化由桥负责）
      Object.keys(_infoMapBridge).forEach(function (name) {
        if (typeof _infoMapBridge[name] !== "function") return;
        _infoMapProxy[name] = _infoMapBridge[name].bind(_infoMapBridge);
      });

      // 序列化：书源会把 infoMap 整体传回 Python 桥（番茄的
      // `saveKeys(infoMap)` → `infoMap.set(infoMap)`）。Python 侧
      // `_unwrap_arg` 靠 `.json()` 取内容；若这里返回空串，它会原样保留
      // JS 对象，quickjs 转换 Proxy 时直接 abort。所以必须给出数据快照。
      var _snapshot = function () {
        var out = {};
        Object.keys(_infoMapProxy).forEach(function (key) {
          if (typeof _infoMapProxy[key] === "function") return;
          out[key] = _infoMapProxy[key];
        });
        return out;
      };
      _infoMapProxy.json = function () {
        return JSON.stringify(_snapshot());
      };
      _infoMapProxy.toJSON = function () {
        return _snapshot();
      };
      _infoMapProxy.toString = function () {
        return JSON.stringify(_snapshot());
      };

      // 写：下标赋值要落盘，不能只改本地副本
      var _infoMapHandler = {
        get: function (target, prop) {
          if (typeof prop === "string" && !(prop in target)) {
            // 未缓存的键：临时向桥查询（桥可能刚被 JS 别处写入）
            var v = _infoMapGet.call(_infoMapBridge, prop);
            if (v !== null && v !== undefined && v !== "") return String(v);
          }
          return target[prop];
        },
        set: function (target, prop, value) {
          target[prop] = value;
          if (_infoMapPut && typeof prop === "string") {
            try {
              _infoMapPut.call(_infoMapBridge, prop, String(value));
            } catch (e) {}
          }
          return true;
        },
        has: function (target, prop) {
          return prop in target || _infoMapGet.call(_infoMapBridge, prop) !== "";
        },
        ownKeys: function (target) {
          return Object.keys(_snapshot());
        },
      };
      try {
        infoMap = new Proxy(_infoMapProxy, _infoMapHandler);
      } catch (e) {
        // 旧 QuickJS 不支持 Proxy 时退回「数据 + 方法」的
        // 平铺对象：下标读取能用，只是新增键不落盘。
        infoMap = _infoMapProxy;
      }
    }
  }

  // AnalyzeUrl.headerMap is a live request map; mutations must reach the
  // request owner rather than a detached JSON snapshot.
  if (typeof java !== "undefined" && java &&
      typeof java.getHeaderMap === "function" && typeof java.putHeader === "function") {
    var _getHeaderMap = java.getHeaderMap;
    java.getHeaderMap = function () {
      var map = mkMap(_getHeaderMap.call(java));
      var put = map.put, remove = map.remove;
      map.get = function (key) { return mkMap(_getHeaderMap.call(java)).get(key); };
      map.put = function (key, value) {
        var previous = java.putHeader(String(key), String(value));
        put.call(map, key, value);
        return previous;
      };
      map.remove = function (key) {
        var previous = java.removeHeader(String(key));
        remove.call(map, key);
        return previous;
      };
      return map;
    };
  }

  if (
    typeof source !== "undefined" &&
    source &&
    typeof source.getLoginInfoMap === "function"
  ) {
    var _getLoginInfoMap = source.getLoginInfoMap;
    source.getLoginInfoMap = function () {
      var raw;
      try {
        raw = _getLoginInfoMap.apply(source, arguments);
      } catch (e) {
        return mkMap({});
      }
      return mkMap(raw);
    };
  }

  // CookieStore.cookieToMap crosses as JSON; restore to a real Map-alike so
  // `.get(key)` and `map['key']` reads both work (java.util.Map surface).
  if (
    typeof cookie !== "undefined" &&
    cookie &&
    typeof cookie.cookieToMap === "function"
  ) {
    var _cookieToMap = cookie.cookieToMap;
    cookie.cookieToMap = function () {
      var raw;
      try {
        raw = _cookieToMap.apply(cookie, arguments);
      } catch (e) {
        return mkMap({});
      }
      return mkMap(raw);
    };
    // mapToCookie 接收 Map/对象/JSON 串，统一转成纯数据对象再过桥
    //（桥对象带方法，quickjs 转换会带上函数键，Python 侧再过滤一次）。
    var _mapToCookie = cookie.mapToCookie;
    if (typeof _mapToCookie === "function") {
      cookie.mapToCookie = function (m) {
        if (m === null || m === undefined) return _mapToCookie.call(cookie, {});
        if (typeof m === "string") {
          try { m = JSON.parse(m); } catch (e) { m = {}; }
        }
        if (typeof m === "object") {
          m = JSON.parse(JSON.stringify(m));
        }
        return _mapToCookie.call(cookie, m);
      };
    }
  }

  G._legadoObjectsLoaded = true;
})();
