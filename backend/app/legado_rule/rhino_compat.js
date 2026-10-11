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

  // Jsoup session DOM facades are installed by jsoup_objects.js.
  G._rhinoCompatLoaded = true;
})();
