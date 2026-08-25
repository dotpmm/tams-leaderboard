(function () {
  "use strict";

  var RBits = window.RBits || (window.RBits = {});

  function getGL(canvas) {
    var attrs = {
      alpha: true, antialias: false, depth: false, stencil: false,
      preserveDrawingBuffer: false, powerPreference: "high-performance"
    };
    try {
      return canvas.getContext("webgl2", attrs) || canvas.getContext("webgl", attrs) || canvas.getContext("experimental-webgl", attrs);
    } catch (e) {
      return null;
    }
  }

  function compileShader(gl, type, src) {
    var sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      var log = gl.getShaderInfoLog(sh) || "shader error";
      gl.deleteShader(sh);
      throw new Error(log);
    }
    return sh;
  }

  function createProgram(gl, vs, fs) {
    var p = gl.createProgram();
    gl.attachShader(p, compileShader(gl, gl.VERTEX_SHADER, vs));
    gl.attachShader(p, compileShader(gl, gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
      var log = gl.getProgramInfoLog(p) || "link error";
      gl.deleteProgram(p);
      throw new Error(log);
    }
    return p;
  }

  var FULL_TRI = new Float32Array([-1, -1, 3, -1, -1, 3]);

  var FULL_VERT = "attribute vec2 position; void main() { gl_Position = vec4(position, 0.0, 1.0); }";

  function makeTri(gl) {
    var buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, FULL_TRI, gl.STATIC_DRAW);
    return buf;
  }

  function bindTri(gl, p, buf) {
    var loc = gl.getAttribLocation(p, "position");
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
  }

  function makeProg(gl, vs, fs, names) {
    var p = createProgram(gl, vs, fs);
    var locs = {};
    for (var i = 0; i < names.length; i++) locs[names[i]] = gl.getUniformLocation(p, names[i]);
    return { p: p, locs: locs };
  }

  function hexToRgb(hex) {
    var m = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex || "");
    return m ? [parseInt(m[1], 16) / 255, parseInt(m[2], 16) / 255, parseInt(m[3], 16) / 255] : [0.6, 0.6, 0.7];
  }

  function setFallback(el, opts) {
    var accent = hexToRgb(opts && opts.accent);
    var r = Math.round(accent[0] * 255), g = Math.round(accent[1] * 255), b = Math.round(accent[2] * 255);
    var div = document.createElement("div");
    div.className = "rb-fallback";
    div.setAttribute("aria-hidden", "true");
    div.style.cssText =
      "position:absolute;inset:0;width:100%;height:100%;" +
      "background:" +
        "radial-gradient(ellipse 90% 70% at 50% 0%, rgba(" + r + "," + g + "," + b + ",0.28), transparent 60%)," +
        "radial-gradient(ellipse 70% 60% at 85% 100%, rgba(" + r + "," + g + "," + b + ",0.18), transparent 60%)," +
        "radial-gradient(ellipse 60% 60% at 10% 80%, rgba(" + r + "," + g + "," + b + ",0.14), transparent 55%)," +
        "#06070c;";
    el.insertBefore(div, el.firstChild);
  }

  var sessions = new WeakMap();

  function stop(el) {
    var s = sessions.get(el);
    if (!s) return;
    sessions.delete(el);
    if (s.raf) cancelAnimationFrame(s.raf);
    s.running = false;
    if (s.io) { try { s.io.disconnect(); } catch (e) {} }
    window.removeEventListener("resize", s.onResize);
    document.removeEventListener("visibilitychange", s.onVis);
    if (s.effect && s.effect.dispose) { try { s.effect.dispose(); } catch (e) {} }
    if (s.canvas && s.canvas.parentNode) s.canvas.parentNode.removeChild(s.canvas);
  }

  function start(el, name, opts) {
    if (!el) return null;
    opts = opts || {};
    var existing = sessions.get(el);
    if (existing && existing.name === name) {
      if (existing.effect && existing.effect.updateOpts) {
        try { existing.effect.updateOpts(opts); } catch (e) {}
      }
      return existing;
    }
    stop(el);
    var def = DEFS[name];
    if (!def) { setFallback(el, opts); return null; }
    if (opts.reducedMotion) { setFallback(el, opts); return null; }

    var canvas = document.createElement("canvas");
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;display:block;pointer-events:none;";
    el.insertBefore(canvas, el.firstChild);

    var gl = getGL(canvas);
    if (!gl || (def.webgl2 && !(gl instanceof WebGL2RenderingContext))) {
      canvas.remove();
      setFallback(el, opts);
      return null;
    }

    var effect;
    try {
      effect = def.create(gl, canvas, opts);
    } catch (err) {
      try { var ext = gl.getExtension("WEBGL_lose_context"); if (ext) ext.loseContext(); } catch (e2) {}
      canvas.remove();
      setFallback(el, opts);
      return null;
    }

    var s = {
      el: el, name: name, canvas: canvas, gl: gl, effect: effect,
      raf: 0, running: false, last: 0, io: null
    };
    sessions.set(el, s);

    function loop(now) {
      if (!s.running) return;
      var t = now * 0.001;
      var dt = Math.min(0.05, (now - s.last) / 1000);
      s.last = now;
      try { effect.frame(t, dt); } catch (e) {}
      s.raf = requestAnimationFrame(loop);
    }
    function resume() {
      if (s.running) return;
      s.running = true;
      s.last = performance.now();
      s.raf = requestAnimationFrame(loop);
    }
    function pause() {
      s.running = false;
      if (s.raf) { cancelAnimationFrame(s.raf); s.raf = 0; }
    }
    function onVis() {
      if (document.hidden) pause(); else resume();
    }
    s.onResize = function () { if (effect.resize) effect.resize(); };
    s.onVis = onVis;

    window.addEventListener("resize", s.onResize);
    document.addEventListener("visibilitychange", s.onVis);
    if (typeof ResizeObserver !== "undefined") {
      s.io = new ResizeObserver(function () { if (effect.resize) effect.resize(); });
      s.io.observe(el);
    }
    try { effect.resize(); } catch (e) {}
    resume();
    return s;
  }

  RBits.start = start;
  RBits.stop = stop;

  /* PRISM — raymarched iridescent prism (WebGL1, auto-rotation) */
  var PRISM_FRAG = [
    "precision highp float;",
    "uniform vec2 iResolution;",
    "uniform float iTime;",
    "uniform float uHeight;",
    "uniform float uBaseHalf;",
    "uniform mat3 uRot;",
    "uniform float uGlow;",
    "uniform vec2 uOffsetPx;",
    "uniform float uNoise;",
    "uniform float uSaturation;",
    "uniform float uScale;",
    "uniform float uHueShift;",
    "uniform float uColorFreq;",
    "uniform float uBloom;",
    "uniform float uCenterShift;",
    "uniform float uInvBaseHalf;",
    "uniform float uInvHeight;",
    "uniform float uMinAxis;",
    "uniform float uPxScale;",
    "uniform float uTimeScale;",
    "uniform vec3 uC0;",
    "uniform vec3 uC1;",
    "uniform vec3 uC2;",
    "uniform vec3 uC3;",
    "vec4 tanh4(vec4 x){ vec4 e2x = exp(2.0 * x); return (e2x - 1.0) / (e2x + 1.0); }",
    "float rand(vec2 co){ return fract(sin(dot(co, vec2(12.9898, 78.233))) * 43758.5453123); }",
    "float sdOctaAnisoInv(vec3 p){",
    "  vec3 q = vec3(abs(p.x) * uInvBaseHalf, abs(p.y) * uInvHeight, abs(p.z) * uInvBaseHalf);",
    "  float m = q.x + q.y + q.z - 1.0;",
    "  return m * uMinAxis * 0.5773502691896258;",
    "}",
    "float sdPyramidUpInv(vec3 p){",
    "  float oct = sdOctaAnisoInv(p);",
    "  float halfSpace = -p.y;",
    "  return max(oct, halfSpace);",
    "}",
    "mat3 hueRotation(float a){",
    "  float c = cos(a), s = sin(a);",
    "  mat3 W = mat3(0.299, 0.587, 0.114, 0.299, 0.587, 0.114, 0.299, 0.587, 0.114);",
    "  mat3 U = mat3(0.701, -0.587, -0.114, -0.299, 0.413, -0.114, -0.300, -0.588, 0.886);",
    "  mat3 V = mat3(0.168, -0.331, 0.500, 0.328, 0.035, -0.500, -0.497, 0.296, 0.201);",
    "  return W + U * c + V * s;",
    "}",
    "void main(){",
    "  vec2 f = (gl_FragCoord.xy - 0.5 * iResolution.xy - uOffsetPx) * uPxScale;",
    "  float z = 5.0;",
    "  float d = 0.0;",
    "  vec3 p;",
    "  vec4 o = vec4(0.0);",
    "  float centerShift = uCenterShift;",
    "  float cf = uColorFreq;",
    "  mat2 wob = mat2(1.0);",
    "  float t = iTime * uTimeScale;",
    "  float c0 = cos(t + 0.0);",
    "  float c1 = cos(t + 33.0);",
    "  float c2 = cos(t + 11.0);",
    "  wob = mat2(c0, c1, c2, c0);",
    "  const int STEPS = 100;",
    "  for (int i = 0; i < STEPS; i++) {",
    "    p = vec3(f, z);",
    "    p.xz = p.xz * wob;",
    "    p = uRot * p;",
    "    vec3 q = p;",
    "    q.y += centerShift;",
    "    d = 0.1 + 0.2 * abs(sdPyramidUpInv(q));",
    "    z -= d;",
    "    float ph = (p.y + z) * cf + sin(p.x * 0.7) * 0.35;",
    "    o += vec4((sin(ph) + 1.0) / d);",
    "  }",
    "  o = tanh4(o * o * (uGlow * uBloom) / 1e5);",
    "  float tI = clamp(o.r, 0.0, 1.0);",
    "  vec3 pal = mix(uC0, uC1, smoothstep(0.04, 0.38, tI));",
    "  pal = mix(pal, uC2, smoothstep(0.38, 0.72, tI));",
    "  pal = mix(pal, uC3, smoothstep(0.72, 0.96, tI));",
    "  vec3 col = pal * 0.78;",
    "  float n = rand(gl_FragCoord.xy + vec2(iTime));",
    "  col += (n - 0.5) * uNoise;",
    "  col = clamp(col, 0.0, 1.0);",
    "  float L = dot(col, vec3(0.2126, 0.7152, 0.0722));",
    "  col = clamp(mix(vec3(L), col, uSaturation), 0.0, 1.0);",
    "  if (abs(uHueShift) > 0.0001){",
    "    col = clamp(hueRotation(uHueShift) * col, 0.0, 1.0);",
    "  }",
    "  gl_FragColor = vec4(col, 1.0);",
    "}"
  ].join("\n");

  function setMat3FromEuler(yawY, pitchX, rollZ, out) {
    var cy = Math.cos(yawY), sy = Math.sin(yawY);
    var cx = Math.cos(pitchX), sx = Math.sin(pitchX);
    var cz = Math.cos(rollZ), sz = Math.sin(rollZ);
    out[0] = cy * cz + sy * sx * sz;
    out[1] = cx * sz;
    out[2] = -sy * cz + cy * sx * sz;
    out[3] = -cy * sz + sy * sx * cz;
    out[4] = cx * cz;
    out[5] = sy * sz + cy * sx * cz;
    out[6] = sy * cx;
    out[7] = -sx;
    out[8] = cy * cx;
  }

  var prism = {
    webgl2: false,
    create: function (gl, canvas, opts) {
      var prog = makeProg(gl, FULL_VERT, PRISM_FRAG, ["iResolution", "iTime", "uHeight", "uBaseHalf", "uRot", "uGlow", "uOffsetPx", "uNoise", "uSaturation", "uScale", "uHueShift", "uColorFreq", "uBloom", "uCenterShift", "uInvBaseHalf", "uInvHeight", "uMinAxis", "uPxScale", "uTimeScale", "uC0", "uC1", "uC2", "uC3"]);
      var tri = makeTri(gl);
      var H = 3.5, BW = 5.5, GLOW = 0.55, NOISE = 0.04, SAT = 1.5, SCALE = 3.6, CFREQ = 1, BLOOM = 0.8, TS = 0.28;
      var palette = (opts && opts.colors && opts.colors.length >= 4 ? opts.colors : ["#000000", "#FF6015", "#FFD446", "#EDEDED"]).map(hexToRgb);
      var rotBuf = new Float32Array(9);
      var wY = 0.3 + Math.random() * 0.6;
      var wX = 0.2 + Math.random() * 0.7;
      var wZ = 0.1 + Math.random() * 0.5;
      var phX = Math.random() * Math.PI * 2;
      var phZ = Math.random() * Math.PI * 2;

      gl.useProgram(prog.p);
      gl.uniform1f(prog.locs.uHeight, H);
      gl.uniform1f(prog.locs.uBaseHalf, BW * 0.5);
      gl.uniform1f(prog.locs.uGlow, GLOW);
      gl.uniform2f(prog.locs.uOffsetPx, 0, 0);
      gl.uniform1f(prog.locs.uNoise, NOISE);
      gl.uniform1f(prog.locs.uSaturation, SAT);
      gl.uniform1f(prog.locs.uScale, SCALE);
      gl.uniform1f(prog.locs.uHueShift, 0);
      gl.uniform1f(prog.locs.uColorFreq, CFREQ);
      gl.uniform1f(prog.locs.uBloom, BLOOM);
      gl.uniform1f(prog.locs.uCenterShift, H * 0.25);
      gl.uniform1f(prog.locs.uInvBaseHalf, 1 / (BW * 0.5));
      gl.uniform1f(prog.locs.uInvHeight, 1 / H);
      gl.uniform1f(prog.locs.uMinAxis, Math.min(BW * 0.5, H));
      gl.uniform1f(prog.locs.uTimeScale, TS);
      gl.uniformMatrix3fv(prog.locs.uRot, false, rotBuf);
      for (var pi = 0; pi < 4; pi++) {
        var pc = palette[pi];
        gl.uniform3f(prog.locs["uC" + pi], pc[0], pc[1], pc[2]);
      }

      return {
        updateOpts: function () {},
        resize: function () {
          gl.useProgram(prog.p);
          var rect = canvas.getBoundingClientRect();
          var w = Math.max(1, Math.floor(rect.width));
          var h = Math.max(1, Math.floor(rect.height));
          var scale = opts.mobile ? 0.7 : 1;
          var dpr = Math.min(window.devicePixelRatio || 1, opts.mobile ? 1 : 1.25) * scale;
          canvas.width = Math.floor(w * dpr);
          canvas.height = Math.floor(h * dpr);
          gl.viewport(0, 0, canvas.width, canvas.height);
          gl.uniform2f(prog.locs.iResolution, canvas.width, canvas.height);
          gl.uniform1f(prog.locs.uPxScale, 1 / ((canvas.height || 1) * 0.1 * SCALE));
        },
        frame: function (t) {
          gl.useProgram(prog.p);
          gl.uniform1f(prog.locs.iTime, t);
          var ts = t * TS;
          var yaw = ts * wY;
          var pitch = Math.sin(ts * wX + phX) * 0.6;
          var roll = Math.sin(ts * wZ + phZ) * 0.5;
          setMat3FromEuler(yaw, pitch, roll, rotBuf);
          gl.uniformMatrix3fv(prog.locs.uRot, false, rotBuf);
          bindTri(gl, prog.p, tri);
          gl.drawArrays(gl.TRIANGLES, 0, 3);
        },
        dispose: function () {
          gl.deleteProgram(prog.p);
          gl.deleteBuffer(tri);
        }
      };
    }
  };

  var DEFS = {
    "prism": prism
  };

  RBits.DEFS = DEFS;
})();
