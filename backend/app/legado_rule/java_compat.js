/* Java standard-library facades. All byte arrays contain signed Java bytes. */
(function (G) {
  var J = G.Packages.java;
  function primitive(operation, parameters) {
    var response = JSON.parse(G.java._javaPrimitive(operation, JSON.stringify(parameters)));
    if (response.error !== undefined) throw new Error(response.error);
    return response.value;
  }
  function bytes(value, offset, length) {
    var out = typeof value === "number" ? [value] : Array.from(value || []);
    offset = offset === undefined ? 0 : Number(offset);
    length = length === undefined ? out.length - offset : Number(length);
    if (offset < 0 || length < 0 || offset + length > out.length) throw new RangeError("Byte array bounds");
    return out.slice(offset, offset + length).map(function (v) { v = Number(v) & 255; return v < 128 ? v : v - 256; });
  }
  J.lang.Thread = {sleep:function(milliseconds){primitive("sleep",{milliseconds:milliseconds});}};
  J.util.HashMap = function(input) {
    var data=Object.assign(Object.create(null),input&&typeof input.toJSON==='function'?input.toJSON():input||{});
    return {get:function(key){return Object.prototype.hasOwnProperty.call(data,String(key))?data[String(key)]:null;},
      put:function(key,value){var old=this.get(key);data[String(key)]=value;return old;},
      containsKey:function(key){return Object.prototype.hasOwnProperty.call(data,String(key));},
      size:function(){return Object.keys(data).length;},isEmpty:function(){return !Object.keys(data).length;},
      remove:function(key){var old=this.get(key);delete data[String(key)];return old;},clear:function(){data=Object.create(null);},
      keySet:function(){return G.__vJavaList(Object.keys(data));},values:function(){return G.__vJavaList(Object.values(data));},
      toJSON:function(){return data;}};
  };
  J.security = J.security || {};
  J.security.MessageDigest = {
    getInstance: function (algorithm) {
      var data = [];
      // Validate at construction, as MessageDigest.getInstance does.
      primitive("digest", {algorithm:algorithm,data:[]});
      return {
        update: function (value, offset, length) { data = data.concat(bytes(value,offset,length)); },
        digest: function (value) {
          if (arguments.length) data = data.concat(bytes(value));
          var out = primitive("digest", {algorithm:algorithm,data:data});
          data = []; return out;
        },
        reset: function () { data = []; },
        getAlgorithm: function () { return String(algorithm); },
        getDigestLength: function () { return primitive("digest", {algorithm:algorithm,data:[]}).length; }
      };
    },
    isEqual: function (a,b) { return J.util.Arrays.equals(a,b); }
  };
  J.security.SecureRandom = function () {};
  J.security.SecureRandom.prototype.nextInt = function (bound) { return primitive("randomInt", {bound:bound}); };
  J.security.SecureRandom.prototype.nextBytes = function (target) {
    var generated = primitive("randomBytes", {length:target.length});
    generated.forEach(function (value,index) { target[index] = value; });
  };
  J.security.SecureRandom.prototype.generateSeed = function (length) { return primitive("randomBytes", {length:length}); };
  J.security.SecureRandom.getInstance = function (algorithm) {
    if (String(algorithm) !== "SHA1PRNG") throw new Error("Unsupported SecureRandom algorithm: " + algorithm);
    return new J.security.SecureRandom();
  };
  J.util.Arrays = {
    asList:function(){return G.__vJavaList(arguments.length===1&&Array.isArray(arguments[0])?arguments[0].slice():Array.from(arguments));},
    copyOf: function (input,length) { return this.copyOfRange(input,0,length); },
    copyOfRange: function (input,start,end) {
      if (start < 0 || start > input.length || end < start) throw new RangeError("Array bounds");
      return Array.from({length:end-start}, function (_,i) { return start+i < input.length ? input[start+i] : 0; });
    },
    equals: function (a,b) { return a === b || (!!a && !!b && a.length === b.length && a.every(function (v,i) { return v === b[i]; })); },
    fill: function (target,start,end,value) {
      if (arguments.length === 2) { value = start; start = 0; end = target.length; }
      if (start < 0 || end > target.length || end < start) throw new RangeError("Array bounds");
      target.fill(value,start,end);
    },
    toString: function (value) { return value == null ? "null" : "[" + Array.from(value).join(", ") + "]"; }
  };
  J.util.ArrayList = function(input) { return G.__vJavaList(Array.from(typeof input === "number" ? [] : input || [])); };
  function encoder(urlSafe,padding) {
    return {
      encodeToString: function (input) {
        var encoded = G.java._bytesBase64Encode(bytes(input));
        if (urlSafe) encoded = encoded.replace(/\+/g,"-").replace(/\//g,"_");
        return padding ? encoded : encoded.replace(/=+$/,"");
      },
      encode: function (input) { return bytes(Array.from(this.encodeToString(input),function(c){return c.charCodeAt(0);})); },
      withoutPadding: function () { return encoder(urlSafe,false); }
    };
  }
  function decoder(urlSafe) {
    return {decode:function(value) {
      var text = typeof value === "string" ? value : G.java.bytesToStr(bytes(value),"US-ASCII");
      if (urlSafe) text = text.replace(/-/g,"+").replace(/_/g,"/");
      if (!/^[A-Za-z0-9+/]*={0,2}$/.test(text) || text.replace(/=+$/,"").length % 4 === 1) throw new Error("Invalid Base64 input");
      return bytes(G.java.base64DecodeToByteArray(text));
    }};
  }
  J.util.Base64 = {getEncoder:function(){return encoder(false,true);},getUrlEncoder:function(){return encoder(true,true);},
    getDecoder:function(){return decoder(false);},getUrlDecoder:function(){return decoder(true);}};
  var Base64 = G.Packages.android.util.Base64;
  Base64.decode = function(value,flags) { return decoder((Number(flags)&8)!==0).decode(typeof value === "string" ? value.replace(/\s/g,"") : value); };
  Base64.encodeToString = function(value,flags) { return encoder((Number(flags)&8)!==0,(Number(flags)&1)===0).encodeToString(value); };
  var C = G.Packages.javax.crypto;
  C.Mac = {getInstance:function(algorithm) {
    primitive("digest",{algorithm:algorithm,data:[]});
    var key, data = [];
    return {init:function(secret){key=bytes(secret.bytes);data=[];},
      update:function(value,offset,length){data=data.concat(bytes(value,offset,length));},
      doFinal:function(value){if (!key) throw new Error("Mac is not initialized"); if(arguments.length)data=data.concat(bytes(value));
        var out=primitive("hmac",{algorithm:algorithm,key:key,data:data});data=[];return out;},
      reset:function(){data=[];},getMacLength:function(){return primitive("digest",{algorithm:algorithm,data:[]}).length;}};
  }};
  C.Cipher = {ENCRYPT_MODE:1,DECRYPT_MODE:2,getInstance:function(algorithm) {
    if (!/^(?:AES|DES|DESede)(?:\/(?:ECB|CBC|CTR|CFB|OFB)\/(?:NoPadding|PKCS5Padding|PKCS7Padding))?$|^AES\/GCM\/NoPadding$|^ChaCha20-Poly1305$/i.test(algorithm)) throw new Error("Unsupported Cipher transformation: " + algorithm);
    var options, data = [];
    return {init:function(mode,key,params){options={algorithm:algorithm,mode:mode,key:bytes(key.bytes),iv:bytes(params && params.iv),tagBits:params && params.bits || 128,aad:[]};data=[];},
      update:function(value,offset,length){if(!options)throw new Error("Cipher is not initialized");data=data.concat(bytes(value,offset,length));return null;},
      updateAAD:function(value,offset,length){if(!options)throw new Error("Cipher is not initialized");options.aad=options.aad.concat(bytes(value,offset,length));},
      doFinal:function(value,offset,length){if(!options)throw new Error("Cipher is not initialized");if(arguments.length)data=data.concat(bytes(value,offset,length));options.data=data;
        var out=primitive("cipher",options);data=[];return out;},getAlgorithm:function(){return String(algorithm);}};
  }};
  J.nio = J.nio || {};
  J.nio.ByteOrder = {BIG_ENDIAN:"BIG_ENDIAN",LITTLE_ENDIAN:"LITTLE_ENDIAN"};
  J.nio.ByteBuffer = {allocate:function(length) {
    if (!Number.isInteger(length) || length < 0) throw new RangeError("Invalid buffer capacity");
    var data=Array(length).fill(0),position=0,limit=length,little=false;
    function check(n){if(position+n>limit)throw new RangeError("Buffer overflow/underflow");}
    return {putInt:function(value){check(4);for(var i=0;i<4;i++){var x=(value>>>(little?i*8:(3-i)*8))&255;data[position++]=x<128?x:x-256;}return this;},
      getInt:function(){check(4);var value=0;for(var i=0;i<4;i++)value|=(data[position++]&255)<<(little?i*8:(3-i)*8);return value;},
      put:function(value,offset,size){var input=bytes(value,offset,size);check(input.length);input.forEach(function(v){data[position++]=v;});return this;},
      get:function(){check(1);return data[position++];},array:function(){return data;},
      flip:function(){limit=position;position=0;return this;},clear:function(){position=0;limit=length;return this;},
      rewind:function(){position=0;return this;},remaining:function(){return limit-position;},
      position:function(value){if(!arguments.length)return position;if(value<0||value>limit)throw new RangeError("Invalid buffer position");position=value;return this;},
      order:function(value){if(!arguments.length)return little?J.nio.ByteOrder.LITTLE_ENDIAN:J.nio.ByteOrder.BIG_ENDIAN;if(value!==J.nio.ByteOrder.LITTLE_ENDIAN&&value!==J.nio.ByteOrder.BIG_ENDIAN)throw new Error("Invalid byte order");little=value===J.nio.ByteOrder.LITTLE_ENDIAN;return this;}};
  }};
  J.util.zip=J.util.zip||{};
  J.util.zip.Inflater=function(nowrap){this.nowrap=!!nowrap;this.input=[];this.output=[];this.offset=0;this.complete=false;};
  J.util.zip.Inflater.prototype.setInput=function(value,offset,length){this.input=this.input.concat(bytes(value,offset,length));var result=primitive("inflate",{nowrap:this.nowrap,data:this.input});this.output=result.bytes;this.complete=result.finished;};
  J.util.zip.Inflater.prototype.inflate=function(target,offset,length){offset=offset===undefined?0:offset;length=length===undefined?target.length-offset:length;if(offset<0||length<0||offset+length>target.length)throw new RangeError("Inflater output bounds");var n=Math.min(length,this.output.length-this.offset);for(var i=0;i<n;i++)target[offset+i]=this.output[this.offset++];return n;};
  J.util.zip.Inflater.prototype.finished=function(){return this.complete&&this.offset===this.output.length;};
  J.util.zip.Inflater.prototype.needsInput=function(){return !this.complete&&this.offset===this.output.length;};
  J.util.zip.Inflater.prototype.reset=function(){this.input=[];this.output=[];this.offset=0;this.complete=false;};
  J.util.zip.Inflater.prototype.end=function(){this.reset();};
  G.java.security=J.security;G.java.nio=J.nio;G.java.util=J.util;
})(globalThis);
