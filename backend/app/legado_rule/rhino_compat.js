/*
 * Third-party JS adapters for the no-JVM Legado runtime.
 * OkHttp request builders use the existing HTTP host; Jsoup uses the HTML
 * selector host. java_runtime.js owns Packages, JavaImporter, importClass and
 * importPackage. These adapters are registered there, never auto-loaded.
 */

/* eslint-disable */

(function () {
  var G =
    (typeof globalThis !== "undefined" && globalThis) ||
    (typeof self !== "undefined" && self) ||
    (typeof window !== "undefined" && window) ||
    this;
  var String = G.String, Array = G.Array, Object = G.Object, JSON = G.JSON;

  // 安全访问 java 全局（不同引擎里可能由外部桥接注入，也可能不存在）。
  function _java() {
    return typeof java !== "undefined" ? java : null;
  }
  function _javaFn(name) {
    var j = _java();
    return j && typeof j[name] === "function" ? j[name] : null;
  }

  // ---------------------------------------------------------------- Pack 树
  // 允许脚本直接写 `Packages.okhttp3.Request...` 等作为对象树访问；也允许
  // importPackage(Packages.xxx) 把该包下的短类名拷贝进 with 作用域。
  if (!G.Packages) G.Packages = {};

  var _okhttp3 = (G.Packages.okhttp3 = G.Packages.okhttp3 || {});
  // ------------------------------------------------------------ okhttp3 桥
  // 把 okhttp 式链式调用翻译成一个真实 HTTP 请求（经 java._http 回到 Python）。
  _okhttp3.MediaType = {
    parse: function (s) {
      var t = String(s);
      return { _type: t, toString: function () { return t; } };
    },
  };

  _okhttp3.RequestBody = {
    create: function (content, contentType) {
      return { _content: content, _contentType: contentType };
    },
  };

  _okhttp3.Request = {
    Builder: function () {
      this._url = null;
      this._method = "GET";
      this._headers = [];
      this._body = null;
    },
  };
  _okhttp3.Request.Builder.prototype.url = function (u) {
    this._url = String(u);
    return this;
  };
  _okhttp3.Request.Builder.prototype.get = function () {
    this._method = "GET";
    this._body = null;
    return this;
  };
  _okhttp3.Request.Builder.prototype.post = function (body) {
    this._method = "POST";
    this._body = body && body._content !== undefined ? body._content : body;
    return this;
  };
  _okhttp3.Request.Builder.prototype.addHeader = function (n, v) {
    this._headers.push([String(n), String(v)]);
    return this;
  };
  _okhttp3.Request.Builder.prototype.header = _okhttp3.Request.Builder.prototype.addHeader;
  _okhttp3.Request.Builder.prototype.build = function () {
    return {
      url: this._url,
      method: this._method,
      headers: this._headers,
      body: this._body,
    };
  };

  function _okhttpExecute(request) {
    var j = _java();
    var httpFn = j && typeof j.httpRequest === "function"
      ? j.httpRequest
      : (j && typeof j._http === "function" ? j._http : null);
    if (httpFn) {
      var headers = {};
      for (var i = 0; i < request.headers.length; i++) {
        var h = request.headers[i];
        headers[h[0]] = h[1];
      }
      var raw = null;
      try {
        raw = httpFn.call(
          j,
          request.method || "GET",
          String(request.url || ""),
          headers,
          request.body
        );
      } catch (e) { raw = null; }
      // httpRequest 桥返回 JSON 字符串（自带 code/body），避免各引擎对 dict
      // 通过 JSON 字符串跨越 QuickJS/Python 边界，避免对象转换差异。
      var res = raw;
      if (typeof raw === "string") {
        try { res = JSON.parse(raw); } catch (e) { res = { body: raw, code: 0 }; }
      }
      if (res && typeof res === "object") {
        var bodyText = res.body !== undefined ? String(res.body) : "";
        var code = res.code !== undefined ? parseInt(res.code, 10) : 200;
        return {
          code: function () { return code; },
          message: function () { return code >= 400 ? "HTTP " + code : "OK"; },
          body: function () {
            var strBytes = j && typeof j.strBytes === "function"
              ? j.strBytes
              : (j && typeof j._strBytes === "function" ? j._strBytes : null);
            return {
              string: function () { return bodyText; },
              bytes: function () { return strBytes ? strBytes(bodyText) : []; },
            };
          },
          headers: function () {
            return res.headers || {};
          },
        };
      }
    }
    return {
      code: function () { return -1; },
      message: function () { return "okhttp unavailable"; },
      body: function () {
        return { string: function () { return ""; }, bytes: function () { return []; } };
      },
      headers: function () { return {}; },
    };
  }

  _okhttp3.OkHttpClient = function () {};
  _okhttp3.OkHttpClient.prototype.newCall = function (request) {
    return { execute: function () { return _okhttpExecute(request); } };
  };

  // ----------------------------------------------------------------- hutool
  // ------------------------------------------------------------------- jsoup
  // 部分书源直接调用 `org.jsoup.Jsoup.parse(html)`（没有 Packages 前缀）。
  // Python 的 lxml 解析器经 java.jsoup 桥执行 CSS 查询；JS 侧保留 Jsoup 的
  // Element / Elements 常用外形，避免把 Python DOM 对象跨 QuickJS 边界。
  var _org = (G.Packages.org = G.Packages.org || {});
  _org.jsoup = _org.jsoup || {};
  G.org = _org;

  function _jsoupCall(markup, operation, argument) {
    var fn = _javaFn("jsoup");
    if (!fn) return operation === "select" ? "[]" : "";
    try { return fn(String(markup == null ? "" : markup), operation, argument); }
    catch (e) { return operation === "select" ? "[]" : ""; }
  }
  function _jsoupElement(markup) {
    var html = String(markup == null ? "" : markup);
    return {
      select: function (selector) {
        return _jsoupElements(_jsoupCall(html, "select", String(selector)));
      },
      text: function () { return String(_jsoupCall(html, "text", "") || ""); },
      ownText: function () {
        return String(_jsoupCall(html, "ownText", "") || "");
      },
      attr: function (name, value) {
        if (arguments.length > 1) {
          html = String(_jsoupCall(html, "attrSet", JSON.stringify([name, value])) || html);
          return this;
        }
        return String(_jsoupCall(html, "attr", String(name)) || "");
      },
      hasClass: function (name) {
        return _jsoupCall(html, "hasClass", String(name)) === true;
      },
      html: function () {
        return String(_jsoupCall(html, "html", "") || "");
      },
      children: function () {
        return _jsoupElements(_jsoupCall(html, "children", ""));
      },
      outerHtml: function () { return html; },
      // 跨 QuickJS 边界（js_unwrap → JSON.stringify）时还原为外层 HTML，
      // 与旧 JSON 数组通道行为一致；JS 侧仍保留完整方法面。
      toJSON: function () { return html; },
      toString: function () { return html; }
    };
  }
  function _jsoupElements(raw) {
    var values = raw;
    if (typeof values === "string") {
      try { values = JSON.parse(values); } catch (e) { values = []; }
    }
    if (!Array.isArray(values)) values = [];
    var items = [];
    for (var i = 0; i < values.length; i++) {
      var item = values[i];
      items.push(item && typeof item === "object" ? item : _jsoupElement(item));
    }
    // Jsoup Elements 是集合：既保留 `.size()/.get()/.first()` 方法面，
    // 也直铺成数组外形（`list[0]` / `.length`）—— 两类书源写法都要能用。
    var coll = {
      size: function () { return items.length; },
      get: function (index) {
        index = Number(index);
        return index >= 0 && index < items.length ? items[index] : null;
      },
      first: function () { return items.length ? items[0] : null; },
      last: function () { return items.length ? items[items.length - 1] : null; },
      text: function () {
        var texts = [];
        for (var j = 0; j < items.length; j++) {
          var value = items[j].text();
          if (value) texts.push(value);
        }
        return texts.join(" ");
      },
      eachText: function () {
        var texts = [];
        for (var j = 0; j < items.length; j++) {
          var value = items[j].text();
          if (value) texts.push(value);
        }
        return texts;
      },
      attr: function (name) {
        return items.length ? items[0].attr(name) : "";
      },
      html: function () {
        return items.length ? items[0].html() : "";
      },
      ownText: function () {
        return items.length ? items[0].ownText() : "";
      },
      toArray: function () { return items.slice(); },
      select: function (selector) {
        var selected = [];
        for (var j = 0; j < items.length; j++) {
          selected = selected.concat(items[j].select(selector).toArray());
        }
        return _jsoupElements(selected);
      },
      // 跨边界还原为外层 HTML 数组（与旧 JSON 数组通道一致）。
      toJSON: function () {
        var out = [];
        for (var j = 0; j < items.length; j++) {
          var item = items[j];
          out.push(item && typeof item.toJSON === "function"
            ? item.toJSON() : String(item));
        }
        return out;
      }
    };
    for (var k = 0; k < items.length; k++) coll[k] = items[k];
    coll.length = items.length;
    ["forEach", "map", "filter", "find", "some", "every", "slice", "join"].forEach(function (name) {
      coll[name] = function () { return Array.prototype[name].apply(coll, arguments); };
    });
    // Only collection indices should be visited by source for..in loops.
    Object.keys(coll).forEach(function (name) {
      if (name === "length" || typeof coll[name] === "function") {
        Object.defineProperty(coll, name, {enumerable: false});
      }
    });
    return coll;
  }
  _org.jsoup.Jsoup = _org.jsoup.Jsoup || {};
  _org.jsoup.Jsoup.parse = function (markup) { return _jsoupElement(markup); };
  // 宿主在更新 `result` 等绑定时，用它把 lxml 元素恢复为 Jsoup Element
  // 外观。名称刻意私有，书源仍只看到标准的 result.select(...) 用法。
  G.__vJsoupElement = _jsoupElement;
  // java.getElements 的还原面：既可下标访问又是 Elements 方法集合。
  G.__vJsoupElements = _jsoupElements;

  // JavaImporter and class registration are supplied by java_runtime.js.
  G._rhinoCompatLoaded = true;
})();
