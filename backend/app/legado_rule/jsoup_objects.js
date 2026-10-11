/* Jsoup facades backed by a shared session DOM, never independent HTML copies. */
(function (G) {
  "use strict";
  var Map = G.Map, Array = G.Array, Object = G.Object, String = G.String, Number = G.Number, JSON = G.JSON;
  var nodes = new Map();
  function dom(operation, args) { return G.java.jsoupDom(operation, args); }
  function list(values) {
    Object.defineProperties(values, {
      size: {value:function () {return values.length;}},
      get: {value:function (i) {return values[i];}},
      toArray: {value:function () {return values.slice();}}
    });
    return values;
  }
  function node(id, document) {
    if (id == null) return null;
    if (nodes.has(id)) return nodes.get(id);
    var o = {
      select:function (css) {return elements(dom("select", [[id], String(css)]));},
      children:function () {return elements(dom("children", [id]));},
      parent:function () {return node(dom("parent", [id]));},
      text:function () {return dom("text", [id]);},
      ownText:function () {return dom("ownText", [id]);},
      html:function () {return dom("html", [id]);},
      outerHtml:function () {return dom("outerHtml", [id]);},
      attr:function (name, value) {
        if (arguments.length === 1) return dom("attr", [id, String(name)]);
        dom("attrSet", [id, String(name), String(value)]); return o;
      },
      hasClass:function (name) {return dom("hasClass", [id, String(name)]);},
      remove:function () {dom("remove", [id]);},
      empty:function () {dom("empty", [id]);return o;},
      appendText:function (text) {dom("appendText", [id, String(text)]);return o;},
      appendChild:function (child) {dom("appendChild", [id, child.__jsoupNodeId]);return o;},
      replaceWith:function (replacement) {dom("replaceWith", [id, replacement.__jsoupNodeId]);},
      toJSON:function () {return o.outerHtml();},
      toString:function () {return o.outerHtml();}
    };
    if (document) o.createElement = function (tag) {return node(dom("createElement", [id, String(tag)]));};
    Object.defineProperty(o, "__jsoupNodeId", {value:id});
    nodes.set(id, o);
    return o;
  }
  function elements(ids) {
    var indexed = 0, coll = {};
    function sync() {
      for (var i = 0; i < indexed; i++) delete coll[i];
      for (var j = 0; j < ids.length; j++) (function (index) {
        Object.defineProperty(coll, index, {enumerable:true, configurable:true, get:function () {return node(ids[index]);}});
      })(j);
      indexed = ids.length;
    }
    Object.defineProperty(coll, "length", {get:function () {return ids.length;}});
    Object.defineProperty(coll, "__jsoupNodeIds", {get:function () {return ids.slice();}});
    var methods = {
      size:function () {return ids.length;},
      isEmpty:function () {return ids.length === 0;},
      get:function (i) {
        if (!Number.isInteger(i) || i < 0 || i >= ids.length) throw new RangeError("Jsoup index out of bounds");
        return node(ids[i]);
      },
      first:function () {return ids.length ? node(ids[0]) : null;},
      last:function () {return ids.length ? node(ids[ids.length - 1]) : null;},
      select:function (css) {return elements(dom("select", [ids, String(css)]));},
      text:function () {return ids.map(function (id) {return node(id).text();}).filter(Boolean).join(" ");},
      ownText:function () {return ids.map(function (id) {return node(id).ownText();}).join(" ");},
      eachText:function () {return list(ids.map(function (id) {return node(id).text();}).filter(Boolean));},
      eachAttr:function (name) {return list(ids.map(function (id) {return node(id).attr(name);}));},
      attr:function (name, value) {
        if (arguments.length === 1) return ids.length ? node(ids[0]).attr(name) : "";
        ids.forEach(function (id) {node(id).attr(name, value);}); return coll;
      },
      html:function () {return ids.map(function (id) {return node(id).html();}).join("\n");},
      outerHtml:function () {return ids.map(function (id) {return node(id).outerHtml();}).join("\n");},
      remove:function () {ids.forEach(function (id) {node(id).remove();});return coll;},
      empty:function () {ids.forEach(function (id) {node(id).empty();});return coll;},
      clear:function () {ids.splice(0);sync();},
      sort:function (comparator) {ids.sort(function (a,b) {return comparator(node(a),node(b));});sync();},
      toArray:function () {return ids.map(node);},
      subList:function (start,end) {
        if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end < start || end > ids.length)
          throw new RangeError("Jsoup subList bounds");
        var count=end-start;
        return {size:function () {return count;},get:function (i) {
          if (i < 0 || i >= count) throw new RangeError("Jsoup subList index");return node(ids[start+i]);
        },clear:function () {ids.splice(start,count);count=0;sync();},
          toArray:function () {return ids.slice(start,start+count).map(node);}};
      },
      toJSON:function () {return ids.map(function (id) {return node(id).outerHtml();});},
      toString:function () {return coll.outerHtml();}
    };
    Object.keys(methods).forEach(function (name) {Object.defineProperty(coll,name,{value:methods[name],configurable:true});});
    ["forEach","map","filter","find","some","every","slice","join"].forEach(function (name) {
      Object.defineProperty(coll,name,{configurable:true,value:function () {return Array.prototype[name].apply(coll,arguments);}});
    });
    sync(); return coll;
  }
  G.Packages.org = G.Packages.org || {};
  G.Packages.org.jsoup = {Jsoup:{parse:function (markup) {return node(dom("parse",[String(markup),true]),true);}}};
  G.org = G.Packages.org;
  G.__vJsoupElement = function (markup) {return node(dom("parse",[String(markup),false]));};
  G.__vJsoupElements = function (values) {
    if (typeof values === "string") values=JSON.parse(values);
    return elements(values.map(function (value) {return value && value.__jsoupNodeId || dom("parse",[String(value),false]);}));
  };
})(globalThis);
