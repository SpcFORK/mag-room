// pack.js -- fast typed-array decoder and texture loader for the Unity-derived
// asset pack. Kept as plain JS so base64/geometry/JPEG decoding runs in native
// browser code rather than in per-byte Oak loops.
(function (root) {
  function bytes(b64) {
    var raw = atob(b64);
    var out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }

  var WHITE_RECT = [0.999, 0.999, 0.0005, 0.0005];

  // Expands 6-float dynamic vertices [x,y,z,r,g,b] into the 14-float textured
  // vertex layout, using a white patch of the atlas so colour comes from tint.
  function expandDynamic(data) {
    var n = (data.length / 6) | 0;
    var out = new Float32Array(n * 14);
    for (var i = 0; i < n; i++) {
      var s = i * 6;
      var o = i * 14;
      out[o] = data[s]; out[o + 1] = data[s + 1]; out[o + 2] = data[s + 2];
      out[o + 3] = data[s + 3]; out[o + 4] = data[s + 4]; out[o + 5] = data[s + 5];
      out[o + 6] = 0; out[o + 7] = 0;
      out[o + 8] = WHITE_RECT[0]; out[o + 9] = WHITE_RECT[1];
      out[o + 10] = WHITE_RECT[2]; out[o + 11] = WHITE_RECT[3];
      out[o + 12] = 0.999; out[o + 13] = 0.999;
    }
    return out;
  }

  // 14 floats per vertex:
  // [x,y,z, r,g,b, uv0.x,uv0.y, rect.u,rect.v,rect.w,rect.h, uv1.x,uv1.y]
  function decodeAsset(data, scale) {
    var chunks = [];
    for (var k = 0; k < data.chunks.length; k++) {
      var ch = data.chunks[k];
      var p = new Int16Array(bytes(ch.p).buffer);
      var c = bytes(ch.c);
      var u = new Uint16Array(bytes(ch.u).buffer);
      var m = bytes(ch.m);
      var l = new Uint16Array(bytes(ch.l).buffer);
      var idx = new Uint16Array(bytes(ch.i).buffer);
      var rects = ch.rects || [WHITE_RECT];
      var nverts = m.length;
      var out = new Float32Array(idx.length * 14);
      var o = 0;
      for (var t = 0; t < idx.length; t += 3) {
        for (var v = 0; v < 3; v++) {
          var id = idx[t + v];
          var p3 = id * 3;
          var u2 = id * 2;
          var r = rects[m[id]] || WHITE_RECT;
          out[o++] = p[p3] / scale;
          out[o++] = p[p3 + 1] / scale;
          out[o++] = p[p3 + 2] / scale;
          out[o++] = c[p3] / 255;
          out[o++] = c[p3 + 1] / 255;
          out[o++] = c[p3 + 2] / 255;
          out[o++] = u[u2] / 1000;
          out[o++] = u[u2 + 1] / 1000;
          out[o++] = r[0]; out[o++] = r[1]; out[o++] = r[2]; out[o++] = r[3];
          out[o++] = l[u2] / 65535;
          out[o++] = l[u2 + 1] / 65535;
        }
      }
      chunks.push(out);
    }
    return {
      chunks: chunks,
      sky: data.sky,
      fog: data.fog,
      atlas: data.atlas || null,
      lightmap: data.lightmap || null
    };
  }

  function makeWhiteTexture(gl) {
    var t = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE,
      new Uint8Array([255, 255, 255, 255]));
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    return t;
  }

  function loadTexture(gl, b64) {
    if (!b64 || typeof Image === 'undefined') return Promise.resolve(null);
    return new Promise(function (resolve) {
      var img = new Image();
      img.onload = function () {
        var t = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, t);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, 0);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, img);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        resolve(t);
      };
      img.onerror = function () { resolve(null); };
      img.src = 'data:image/jpeg;base64,' + b64;
    });
  }

  // Diagnostic ablation switch (?ablate=1 no lightmap, 2 no diffuse, 3 flat tint).
  function ablation() {
    if (typeof location === 'undefined' || !location.search) return 0;
    var m = /[?&]ablate=(\d+)/.exec(location.search);
    return m ? Number(m[1]) : 0;
  }

  root.RecPack = {
    bytes: bytes,
    decodeAsset: decodeAsset,
    expandDynamic: expandDynamic,
    makeWhiteTexture: makeWhiteTexture,
    loadTexture: loadTexture,
    ablation: ablation
  };
})(typeof window !== 'undefined' ? window : globalThis);
