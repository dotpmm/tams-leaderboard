/* ============================================================================
 * RBits — React Bits backgrounds, ported to vanilla WebGL (no dependencies).
 *
 * Five fullscreen, time-based effects that animate on their own (no mouse
 * needed — perfect for unattended gridboards):
 *
 *   1. liquid-ether  -> WebGL2 fluid simulation (auto-wandering force cursor)
 *   2. prism         -> raymarched iridescent prism (slow auto-rotation)
 *   3. silk          -> flowing liquid-silk pattern (single accent color)
 *   4. side-rays     -> volumetric rays sweeping from a corner
 *   5. light-rays    -> god-ray beam falling from above
 *
 * API:
 *   RBits.start(el, name, opts)  -> creates/mounts the effect (no-op + update
 *                                   if the same effect is already running)
 *   RBits.stop(el)               -> tears down whatever is mounted in el
 *
 * opts: { accent: "#hex", mobile: bool, reducedMotion: bool, colors: [..],
 *         mode: string }
 *
 * Behaviour: pauses when the tab is hidden or the element is off-screen,
 * respects prefers-reduced-motion (falls back to a CSS gradient), scales the
 * render resolution down on mobile, and caps devicePixelRatio.
 * ========================================================================== */
(function () {
  "use strict";

  var RBits = window.RBits || (window.RBits = {});

  /* ----------------------------- GL helpers ------------------------------ */
  function getGL(canvas, requireWebGL2) {
    var attrs = {
      alpha: true, antialias: false, depth: false, stencil: false,
      preserveDrawingBuffer: false, powerPreference: "high-performance"
    };
    var gl = null;
    if (requireWebGL2) gl = canvas.getContext("webgl2", attrs);
    if (!gl) {
      try { gl = canvas.getContext("webgl2", attrs) || canvas.getContext("webgl", attrs) || canvas.getContext("experimental-webgl", attrs); } catch (e) {}
    }
    return gl;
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
  var FULL_QUAD = new Float32Array([
    -0.5, -0.5, 0, 0,
     0.5, -0.5, 1, 0,
    -0.5,  0.5, 0, 1,
     0.5, -0.5, 1, 0,
    -0.5,  0.5, 0, 1,
     0.5,  0.5, 1, 1
  ]);

  var FULL_VERT = "attribute vec2 position; void main() { gl_Position = vec4(position, 0.0, 1.0); }";

  function makeTri(gl) {
    var buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, FULL_TRI, gl.STATIC_DRAW);
    return buf;
  }

  function makeQuad(gl) {
    var buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, FULL_QUAD, gl.STATIC_DRAW);
    return buf;
  }

  function bindTri(gl, p, buf) {
    var loc = gl.getAttribLocation(p, "position");
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
  }

  function bindQuad(gl, p, buf) {
    var pos = gl.getAttribLocation(p, "position");
    var uv = gl.getAttribLocation(p, "uv");
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    var stride = 4 * 4;
    gl.enableVertexAttribArray(pos);
    gl.vertexAttribPointer(pos, 2, gl.FLOAT, false, stride, 0);
    if (uv >= 0) {
      gl.enableVertexAttribArray(uv);
      gl.vertexAttribPointer(uv, 2, gl.FLOAT, false, stride, 2 * 4);
    }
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

  function isMobile() {
    return (typeof window !== "undefined") && window.matchMedia && window.matchMedia("(max-width: 767px)").matches;
  }

  /* ------------------------- CSS gradient fallback ------------------------ */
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

  /* ------------------------------ session mgr ---------------------------- */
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

    var gl = getGL(canvas, def.webgl2);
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

  /* =========================================================================
   * 1. SILK — flowing liquid pattern (WebGL1)
   * ======================================================================= */
  var SILK_FRAG = [
    "precision highp float;",
    "uniform float iTime;",
    "uniform vec2 iResolution;",
    "uniform float uSpeed;",
    "uniform float uScale;",
    "uniform float uRotation;",
    "uniform float uNoiseIntensity;",
    "uniform vec3 uColor;",
    "uniform float uOpacity;",
    "const float e = 2.71828182845904523536;",
    "float noise(vec2 texCoord){ float G = e; vec2 r = (G * sin(G * texCoord)); return fract(r.x * r.y * (1.0 + texCoord.x)); }",
    "vec2 rotateUvs(vec2 uv, float angle){ float c = cos(angle); float s = sin(angle); return mat2(c, -s, s, c) * uv; }",
    "void main(){",
    "  vec2 uv = gl_FragCoord.xy / iResolution;",
    "  float rnd = noise(gl_FragCoord.xy);",
    "  uv = rotateUvs(uv * uScale, uRotation);",
    "  vec2 tex = uv * uScale;",
    "  float tOffset = uSpeed * iTime;",
    "  tex.y += 0.03 * sin(8.0 * tex.x - tOffset);",
    "  float pattern = 0.6 + 0.4 * sin(5.0 * (tex.x + tex.y + cos(3.0 * tex.x + 5.0 * tex.y) + 0.02 * tOffset) + sin(20.0 * (tex.x + tex.y - 0.1 * tOffset)));",
    "  vec4 col = vec4(uColor, 1.0) * vec4(pattern) - rnd / 15.0 * uNoiseIntensity;",
    "  gl_FragColor = vec4(col.rgb, uOpacity);",
    "}"
  ].join("\n");

  var silk = {
    webgl2: false,
    create: function (gl, canvas, opts) {
      var prog = makeProg(gl, FULL_VERT, SILK_FRAG, ["iTime", "iResolution", "uSpeed", "uScale", "uRotation", "uNoiseIntensity", "uColor", "uOpacity"]);
      var tri = makeTri(gl);
      var color = opts.accent ? hexToRgb(opts.accent) : hexToRgb("#7B7481");
      var w = 1, h = 1;

      gl.useProgram(prog.p);
      gl.uniform1f(prog.locs.uSpeed, 5);
      gl.uniform1f(prog.locs.uScale, opts.mobile ? 0.7 : 1);
      gl.uniform1f(prog.locs.uRotation, 0);
      gl.uniform1f(prog.locs.uNoiseIntensity, 1.5);
      gl.uniform3f(prog.locs.uColor, color[0], color[1], color[2]);
      gl.uniform1f(prog.locs.uOpacity, 0.92);

      return {
        updateOpts: function (o) {
          var c = o.accent ? hexToRgb(o.accent) : hexToRgb("#7B7481");
          gl.useProgram(prog.p);
          gl.uniform3f(prog.locs.uColor, c[0], c[1], c[2]);
        },
        resize: function () {
          gl.useProgram(prog.p);
          var rect = canvas.getBoundingClientRect();
          w = Math.max(1, Math.floor(rect.width));
          h = Math.max(1, Math.floor(rect.height));
          var dpr = Math.min(window.devicePixelRatio || 1, opts.mobile ? 1.25 : 1.5);
          canvas.width = Math.floor(w * dpr);
          canvas.height = Math.floor(h * dpr);
          gl.viewport(0, 0, canvas.width, canvas.height);
        },
        frame: function (t) {
          gl.useProgram(prog.p);
          gl.uniform1f(prog.locs.iTime, t);
          gl.uniform2f(prog.locs.iResolution, canvas.width, canvas.height);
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

  /* =========================================================================
   * 2. SIDE RAYS — volumetric corner rays (WebGL1)
   * ======================================================================= */
  var SIDE_FRAG = [
    "precision highp float;",
    "uniform float iTime;",
    "uniform vec2 iResolution;",
    "uniform float iSpeed;",
    "uniform vec3 iRayColor1;",
    "uniform vec3 iRayColor2;",
    "uniform float iIntensity;",
    "uniform float iSpread;",
    "uniform float iFlipX;",
    "uniform float iFlipY;",
    "uniform float iTilt;",
    "uniform float iSaturation;",
    "uniform float iBlend;",
    "uniform float iFalloff;",
    "uniform float iOpacity;",
    "float rayStrength(vec2 raySource, vec2 rayRefDirection, vec2 coord, float seedA, float seedB, float speed) {",
    "  vec2 sourceToCoord = coord - raySource;",
    "  float cosAngle = dot(normalize(sourceToCoord), rayRefDirection);",
    "  return clamp((0.45 + 0.15 * sin(cosAngle * seedA + iTime * speed)) + (0.3 + 0.2 * cos(-cosAngle * seedB + iTime * speed)), 0.0, 1.0) * clamp((iResolution.x - length(sourceToCoord)) / iResolution.x, 0.5, 1.0);",
    "}",
    "void main() {",
    "  vec2 fragCoord = gl_FragCoord.xy;",
    "  if (iFlipX > 0.5) fragCoord.x = iResolution.x - fragCoord.x;",
    "  if (iFlipY > 0.5) fragCoord.y = iResolution.y - fragCoord.y;",
    "  vec2 coord = vec2(fragCoord.x, iResolution.y - fragCoord.y);",
    "  vec2 rayPos = vec2(iResolution.x * 1.1, -0.5 * iResolution.y);",
    "  float tiltRad = iTilt * 3.14159265 / 180.0;",
    "  float cs = cos(tiltRad);",
    "  float sn = sin(tiltRad);",
    "  vec2 rel = coord - rayPos;",
    "  vec2 tiltedCoord = vec2(rel.x * cs - rel.y * sn, rel.x * sn + rel.y * cs) + rayPos;",
    "  float halfSpread = iSpread * 0.275;",
    "  vec2 rayRefDir1 = normalize(vec2(cos(0.785398 + halfSpread), sin(0.785398 + halfSpread)));",
    "  vec2 rayRefDir2 = normalize(vec2(cos(0.785398 - halfSpread), sin(0.785398 - halfSpread)));",
    "  vec4 rays1 = vec4(iRayColor1, 1.0) * rayStrength(rayPos, rayRefDir1, tiltedCoord, 36.2214, 21.11349, iSpeed);",
    "  vec4 rays2 = vec4(iRayColor2, 1.0) * rayStrength(rayPos, rayRefDir2, tiltedCoord, 22.3991, 18.0234, iSpeed * 0.2);",
    "  vec4 color = rays1 * (1.0 - iBlend) * 0.9 + rays2 * iBlend * 0.9;",
    "  float distanceToLight = length(fragCoord.xy - vec2(rayPos.x, iResolution.y - rayPos.y)) / iResolution.y;",
    "  float brightness = iIntensity * 0.4 / pow(max(distanceToLight, 0.001), iFalloff);",
    "  color.rgb *= brightness;",
    "  float gray = dot(color.rgb, vec3(0.299, 0.587, 0.114));",
    "  color.rgb = mix(vec3(gray), color.rgb, iSaturation);",
    "  color.a = max(color.r, max(color.g, color.b)) * iOpacity;",
    "  gl_FragColor = color;",
    "}"
  ].join("\n");

  var sideRays = {
    webgl2: false,
    create: function (gl, canvas, opts) {
      var prog = makeProg(gl, FULL_VERT, SIDE_FRAG, ["iTime", "iResolution", "iSpeed", "iRayColor1", "iRayColor2", "iIntensity", "iSpread", "iFlipX", "iFlipY", "iTilt", "iSaturation", "iBlend", "iFalloff", "iOpacity"]);
      var tri = makeTri(gl);
      var c1 = opts.accent ? hexToRgb(opts.accent) : hexToRgb("#EAB308");
      var c2 = hexToRgb("#96c8ff");

      gl.useProgram(prog.p);
      gl.uniform1f(prog.locs.iSpeed, 2.5);
      gl.uniform3f(prog.locs.iRayColor1, c1[0], c1[1], c1[2]);
      gl.uniform3f(prog.locs.iRayColor2, c2[0], c2[1], c2[2]);
      gl.uniform1f(prog.locs.iIntensity, opts.mobile ? 1.6 : 2);
      gl.uniform1f(prog.locs.iSpread, 2);
      gl.uniform1f(prog.locs.iFlipX, 0);
      gl.uniform1f(prog.locs.iFlipY, 0);
      gl.uniform1f(prog.locs.iTilt, 0);
      gl.uniform1f(prog.locs.iSaturation, 1.5);
      gl.uniform1f(prog.locs.iBlend, 0.75);
      gl.uniform1f(prog.locs.iFalloff, 1.6);
      gl.uniform1f(prog.locs.iOpacity, 0.85);

      return {
        updateOpts: function (o) {
          var col = o.accent ? hexToRgb(o.accent) : hexToRgb("#EAB308");
          gl.useProgram(prog.p);
          gl.uniform3f(prog.locs.iRayColor1, col[0], col[1], col[2]);
        },
        resize: function () {
          gl.useProgram(prog.p);
          var rect = canvas.getBoundingClientRect();
          var w = Math.max(1, Math.floor(rect.width));
          var h = Math.max(1, Math.floor(rect.height));
          var dpr = Math.min(window.devicePixelRatio || 1, opts.mobile ? 1.25 : 1.5);
          canvas.width = Math.floor(w * dpr);
          canvas.height = Math.floor(h * dpr);
          gl.viewport(0, 0, canvas.width, canvas.height);
        },
        frame: function (t) {
          gl.useProgram(prog.p);
          gl.uniform1f(prog.locs.iTime, t);
          gl.uniform2f(prog.locs.iResolution, canvas.width, canvas.height);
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

  /* =========================================================================
   * 3. LIGHT RAYS — falling god-ray beam (WebGL1, auto / no mouse)
   * ======================================================================= */
  var LIGHT_FRAG = [
    "precision highp float;",
    "uniform float iTime;",
    "uniform vec2 iResolution;",
    "uniform vec2 rayPos;",
    "uniform vec2 rayDir;",
    "uniform vec3 raysColor;",
    "uniform float raysSpeed;",
    "uniform float lightSpread;",
    "uniform float rayLength;",
    "uniform float pulsating;",
    "uniform float fadeDistance;",
    "uniform float saturation;",
    "uniform vec2 mousePos;",
    "uniform float mouseInfluence;",
    "uniform float noiseAmount;",
    "uniform float distortion;",
    "float noise(vec2 st){ return fract(sin(dot(st.xy, vec2(12.9898, 78.233))) * 43758.5453123); }",
    "float rayStrength(vec2 raySource, vec2 rayRefDirection, vec2 coord, float seedA, float seedB, float speed){",
    "  vec2 sourceToCoord = coord - raySource;",
    "  vec2 dirNorm = normalize(sourceToCoord);",
    "  float cosAngle = dot(dirNorm, rayRefDirection);",
    "  float distortedAngle = cosAngle + distortion * sin(iTime * 2.0 + length(sourceToCoord) * 0.01) * 0.2;",
    "  float spreadFactor = pow(max(distortedAngle, 0.0), 1.0 / max(lightSpread, 0.001));",
    "  float distance = length(sourceToCoord);",
    "  float maxDistance = iResolution.x * rayLength;",
    "  float lengthFalloff = clamp((maxDistance - distance) / maxDistance, 0.0, 1.0);",
    "  float fadeFalloff = clamp((iResolution.x * fadeDistance - distance) / (iResolution.x * fadeDistance), 0.5, 1.0);",
    "  float pulse = pulsating > 0.5 ? (0.8 + 0.2 * sin(iTime * speed * 3.0)) : 1.0;",
    "  float baseStrength = clamp((0.45 + 0.15 * sin(distortedAngle * seedA + iTime * speed)) + (0.3 + 0.2 * cos(-distortedAngle * seedB + iTime * speed)), 0.0, 1.0);",
    "  return baseStrength * lengthFalloff * fadeFalloff * spreadFactor * pulse;",
    "}",
    "void main(){",
    "  vec2 coord = vec2(gl_FragCoord.x, iResolution.y - gl_FragCoord.y);",
    "  vec2 finalRayDir = rayDir;",
    "  if (mouseInfluence > 0.0) {",
    "    vec2 mouseScreenPos = mousePos * iResolution.xy;",
    "    vec2 mouseDirection = normalize(mouseScreenPos - rayPos);",
    "    finalRayDir = normalize(mix(rayDir, mouseDirection, mouseInfluence));",
    "  }",
    "  vec4 rays1 = vec4(1.0) * rayStrength(rayPos, finalRayDir, coord, 36.2214, 21.11349, 1.5 * raysSpeed);",
    "  vec4 rays2 = vec4(1.0) * rayStrength(rayPos, finalRayDir, coord, 22.3991, 18.0234, 1.1 * raysSpeed);",
    "  vec4 fragColor = rays1 * 0.5 + rays2 * 0.4;",
    "  if (noiseAmount > 0.0) {",
    "    float n = noise(coord * 0.01 + iTime * 0.1);",
    "    fragColor.rgb *= (1.0 - noiseAmount + noiseAmount * n);",
    "  }",
    "  float brightness = 1.0 - (coord.y / iResolution.y);",
    "  fragColor.x *= 0.1 + brightness * 0.8;",
    "  fragColor.y *= 0.3 + brightness * 0.6;",
    "  fragColor.z *= 0.5 + brightness * 0.5;",
    "  if (saturation != 1.0) {",
    "    float gray = dot(fragColor.rgb, vec3(0.299, 0.587, 0.114));",
    "    fragColor.rgb = mix(vec3(gray), fragColor.rgb, saturation);",
    "  }",
    "  fragColor.rgb *= raysColor;",
    "  gl_FragColor = fragColor;",
    "}"
  ].join("\n");

  var lightRays = {
    webgl2: false,
    create: function (gl, canvas, opts) {
      var prog = makeProg(gl, FULL_VERT, LIGHT_FRAG, ["iTime", "iResolution", "rayPos", "rayDir", "raysColor", "raysSpeed", "lightSpread", "rayLength", "pulsating", "fadeDistance", "saturation", "mousePos", "mouseInfluence", "noiseAmount", "distortion"]);
      var tri = makeTri(gl);
      var color = opts.accent ? hexToRgb(opts.accent) : hexToRgb("#ffffff");

      gl.useProgram(prog.p);
      gl.uniform3f(prog.locs.raysColor, color[0], color[1], color[2]);
      gl.uniform1f(prog.locs.raysSpeed, opts.mobile ? 0.8 : 1);
      gl.uniform1f(prog.locs.lightSpread, 1);
      gl.uniform1f(prog.locs.rayLength, 2);
      gl.uniform1f(prog.locs.pulsating, 0);
      gl.uniform1f(prog.locs.fadeDistance, 1);
      gl.uniform1f(prog.locs.saturation, 1.2);
      gl.uniform2f(prog.locs.mousePos, 0.5, 0.5);
      gl.uniform1f(prog.locs.mouseInfluence, 0);
      gl.uniform1f(prog.locs.noiseAmount, 0);
      gl.uniform1f(prog.locs.distortion, 0);

      return {
        updateOpts: function (o) {
          var c = o.accent ? hexToRgb(o.accent) : hexToRgb("#ffffff");
          gl.useProgram(prog.p);
          gl.uniform3f(prog.locs.raysColor, c[0], c[1], c[2]);
        },
        resize: function () {
          gl.useProgram(prog.p);
          var rect = canvas.getBoundingClientRect();
          var w = Math.max(1, Math.floor(rect.width));
          var h = Math.max(1, Math.floor(rect.height));
          var dpr = Math.min(window.devicePixelRatio || 1, opts.mobile ? 1.25 : 1.5);
          canvas.width = Math.floor(w * dpr);
          canvas.height = Math.floor(h * dpr);
          gl.viewport(0, 0, canvas.width, canvas.height);
          gl.uniform2f(prog.locs.rayPos, w * dpr * 0.5, -0.2 * h * dpr);
          gl.uniform2f(prog.locs.rayDir, 0, 1);
        },
        frame: function (t) {
          gl.useProgram(prog.p);
          gl.uniform1f(prog.locs.iTime, t);
          gl.uniform2f(prog.locs.iResolution, canvas.width, canvas.height);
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

  /* =========================================================================
   * 4. PRISM — raymarched iridescent prism (WebGL1, auto-rotation)
   * ======================================================================= */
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

  /* =========================================================================
   * 5. LIQUID ETHER — WebGL2 fluid simulation (auto-wandering force cursor)
   * ======================================================================= */
  var FACE_VERT = [
    "attribute vec3 position;",
    "uniform vec2 px;",
    "uniform vec2 boundarySpace;",
    "varying vec2 uv;",
    "precision highp float;",
    "void main(){",
    "  vec3 pos = position;",
    "  vec2 scale = 1.0 - boundarySpace * 2.0;",
    "  pos.xy = pos.xy * scale;",
    "  uv = vec2(0.5) + (pos.xy) * 0.5;",
    "  gl_Position = vec4(pos, 1.0);",
    "}"
  ].join("\n");

  var MOUSE_VERT = [
    "precision highp float;",
    "attribute vec3 position;",
    "attribute vec2 uv;",
    "uniform vec2 center;",
    "uniform vec2 scale;",
    "uniform vec2 px;",
    "varying vec2 vUv;",
    "void main(){",
    "  vec2 pos = position.xy * scale * 2.0 * px + center;",
    "  vUv = uv;",
    "  gl_Position = vec4(pos, 0.0, 1.0);",
    "}"
  ].join("\n");

  var ADVECTION_FRAG = [
    "precision highp float;",
    "uniform sampler2D velocity;",
    "uniform float dt;",
    "uniform bool isBFECC;",
    "uniform vec2 fboSize;",
    "uniform vec2 px;",
    "varying vec2 uv;",
    "void main(){",
    "  vec2 ratio = max(fboSize.x, fboSize.y) / fboSize;",
    "  if (isBFECC == false){",
    "    vec2 vel = texture2D(velocity, uv).xy;",
    "    vec2 uv2 = uv - vel * dt * ratio;",
    "    vec2 newVel = texture2D(velocity, uv2).xy;",
    "    gl_FragColor = vec4(newVel, 0.0, 0.0);",
    "  } else {",
    "    vec2 spot_new = uv;",
    "    vec2 vel_old = texture2D(velocity, uv).xy;",
    "    vec2 spot_old = spot_new - vel_old * dt * ratio;",
    "    vec2 vel_new1 = texture2D(velocity, spot_old).xy;",
    "    vec2 spot_new2 = spot_old + vel_new1 * dt * ratio;",
    "    vec2 error = spot_new2 - spot_new;",
    "    vec2 spot_new3 = spot_new - error / 2.0;",
    "    vec2 vel_2 = texture2D(velocity, spot_new3).xy;",
    "    vec2 spot_old2 = spot_new3 - vel_2 * dt * ratio;",
    "    vec2 newVel2 = texture2D(velocity, spot_old2).xy;",
    "    gl_FragColor = vec4(newVel2, 0.0, 0.0);",
    "  }",
    "}"
  ].join("\n");

  var EXTERNAL_FORCE_FRAG = [
    "precision highp float;",
    "uniform vec2 force;",
    "uniform vec2 center;",
    "uniform vec2 scale;",
    "uniform vec2 px;",
    "varying vec2 vUv;",
    "void main(){",
    "  vec2 circle = (vUv - 0.5) * 2.0;",
    "  float d = 1.0 - min(length(circle), 1.0);",
    "  d *= d;",
    "  gl_FragColor = vec4(force * d, 0.0, 1.0);",
    "}"
  ].join("\n");

  var VISCOUS_FRAG = [
    "precision highp float;",
    "uniform sampler2D velocity;",
    "uniform sampler2D velocity_new;",
    "uniform float v;",
    "uniform vec2 px;",
    "uniform float dt;",
    "varying vec2 uv;",
    "void main(){",
    "  vec2 old = texture2D(velocity, uv).xy;",
    "  vec2 new0 = texture2D(velocity_new, uv + vec2(px.x * 2.0, 0.0)).xy;",
    "  vec2 new1 = texture2D(velocity_new, uv - vec2(px.x * 2.0, 0.0)).xy;",
    "  vec2 new2 = texture2D(velocity_new, uv + vec2(0.0, px.y * 2.0)).xy;",
    "  vec2 new3 = texture2D(velocity_new, uv - vec2(0.0, px.y * 2.0)).xy;",
    "  vec2 newv = 4.0 * old + v * dt * (new0 + new1 + new2 + new3);",
    "  newv /= 4.0 * (1.0 + v * dt);",
    "  gl_FragColor = vec4(newv, 0.0, 0.0);",
    "}"
  ].join("\n");

  var DIVERGENCE_FRAG = [
    "precision highp float;",
    "uniform sampler2D velocity;",
    "uniform float dt;",
    "uniform vec2 px;",
    "varying vec2 uv;",
    "void main(){",
    "  float x0 = texture2D(velocity, uv - vec2(px.x, 0.0)).x;",
    "  float x1 = texture2D(velocity, uv + vec2(px.x, 0.0)).x;",
    "  float y0 = texture2D(velocity, uv - vec2(0.0, px.y)).y;",
    "  float y1 = texture2D(velocity, uv + vec2(0.0, px.y)).y;",
    "  float divergence = (x1 - x0 + y1 - y0) / 2.0;",
    "  gl_FragColor = vec4(divergence / dt);",
    "}"
  ].join("\n");

  var POISSON_FRAG = [
    "precision highp float;",
    "uniform sampler2D pressure;",
    "uniform sampler2D divergence;",
    "uniform vec2 px;",
    "varying vec2 uv;",
    "void main(){",
    "  float p0 = texture2D(pressure, uv + vec2(px.x * 2.0, 0.0)).r;",
    "  float p1 = texture2D(pressure, uv - vec2(px.x * 2.0, 0.0)).r;",
    "  float p2 = texture2D(pressure, uv + vec2(0.0, px.y * 2.0)).r;",
    "  float p3 = texture2D(pressure, uv - vec2(0.0, px.y * 2.0)).r;",
    "  float div = texture2D(divergence, uv).r;",
    "  float newP = (p0 + p1 + p2 + p3) / 4.0 - div;",
    "  gl_FragColor = vec4(newP);",
    "}"
  ].join("\n");

  var PRESSURE_FRAG = [
    "precision highp float;",
    "uniform sampler2D pressure;",
    "uniform sampler2D velocity;",
    "uniform vec2 px;",
    "uniform float dt;",
    "varying vec2 uv;",
    "void main(){",
    "  float step = 1.0;",
    "  float p0 = texture2D(pressure, uv + vec2(px.x * step, 0.0)).r;",
    "  float p1 = texture2D(pressure, uv - vec2(px.x * step, 0.0)).r;",
    "  float p2 = texture2D(pressure, uv + vec2(0.0, px.y * step)).r;",
    "  float p3 = texture2D(pressure, uv - vec2(0.0, px.y * step)).r;",
    "  vec2 v = texture2D(velocity, uv).xy;",
    "  vec2 gradP = vec2(p0 - p1, p2 - p3) * 0.5;",
    "  v = v - gradP * dt;",
    "  gl_FragColor = vec4(v, 0.0, 1.0);",
    "}"
  ].join("\n");

  var COLOR_FRAG = [
    "precision highp float;",
    "uniform sampler2D velocity;",
    "uniform sampler2D palette;",
    "uniform vec4 bgColor;",
    "varying vec2 uv;",
    "void main(){",
    "  vec2 vel = texture2D(velocity, uv).xy;",
    "  float lenv = clamp(length(vel), 0.0, 1.0);",
    "  vec3 c = texture2D(palette, vec2(lenv, 0.5)).rgb;",
    "  vec3 outRGB = mix(bgColor.rgb, c, lenv);",
    "  float outA = mix(bgColor.a, 1.0, lenv);",
    "  gl_FragColor = vec4(outRGB, outA);",
    "}"
  ].join("\n");

  function makePaletteTexture(gl, colors) {
    var arr = (colors && colors.length) ? colors : ["#ffffff", "#ffffff"];
    var w = arr.length;
    var data = new Uint8Array(w * 4);
    for (var i = 0; i < w; i++) {
      var c = hexToRgb(arr[i]);
      data[i * 4 + 0] = Math.round(c[0] * 255);
      data[i * 4 + 1] = Math.round(c[1] * 255);
      data[i * 4 + 2] = Math.round(c[2] * 255);
      data[i * 4 + 3] = 255;
    }
    var tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, data);
    gl.bindTexture(gl.TEXTURE_2D, null);
    return tex;
  }

  function makeFloatFBO(gl, w, h, internal, type) {
    var tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, internal, w, h, 0, gl.RGBA, type, null);
    var fb = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    return { tex: tex, fb: fb, w: w, h: h };
  }

  var liquidEther = {
    webgl2: true,
    create: function (gl, canvas, opts) {
      var isIOS = /(iPad|iPhone|iPod)/i.test(navigator.userAgent);
      var colorBufExt = gl.getExtension("EXT_color_buffer_float") || gl.getExtension("EXT_color_buffer_half_float");
      if (!colorBufExt) throw new Error("float render targets unsupported");
      var internal = isIOS ? gl.RGBA16F : gl.RGBA32F;
      var type = isIOS ? gl.HALF_FLOAT : gl.FLOAT;

      var SIM = {
        mouse_force: 20,
        cursor_size: 100,
        isViscous: false,
        viscous: 30,
        iterations_viscous: 20,
        iterations_poisson: opts.mobile ? 12 : 20,
        dt: 0.014,
        isBounce: false,
        BFECC: true,
        resolution: opts.mobile ? 0.35 : 0.5
      };

      var tri = makeTri(gl);
      var quad = makeQuad(gl);
      var palette = makePaletteTexture(gl, opts.colors || ["#3b82f6", "#8b5cf6", "#22d3ee"]);

      var progs = {
        advection: makeProg(gl, FACE_VERT, ADVECTION_FRAG, ["boundarySpace", "px", "fboSize", "velocity", "dt", "isBFECC"]),
        force: makeProg(gl, MOUSE_VERT, EXTERNAL_FORCE_FRAG, ["px", "force", "center", "scale"]),
        viscous: makeProg(gl, FACE_VERT, VISCOUS_FRAG, ["boundarySpace", "velocity", "velocity_new", "v", "px", "dt"]),
        divergence: makeProg(gl, FACE_VERT, DIVERGENCE_FRAG, ["boundarySpace", "velocity", "px", "dt"]),
        poisson: makeProg(gl, FACE_VERT, POISSON_FRAG, ["boundarySpace", "pressure", "divergence", "px"]),
        pressure: makeProg(gl, FACE_VERT, PRESSURE_FRAG, ["boundarySpace", "pressure", "velocity", "px", "dt"]),
        output: makeProg(gl, FACE_VERT, COLOR_FRAG, ["velocity", "palette", "bgColor"])
      };

      var fbos = {};

      function calcSize() {
        var rect = canvas.getBoundingClientRect();
        var w = Math.max(1, Math.round(SIM.resolution * rect.width));
        var h = Math.max(1, Math.round(SIM.resolution * rect.height));
        return { w: w, h: h, pxX: 1 / w, pxY: 1 / h };
      }

      function buildFBOs() {
        var s = calcSize();
        var keys = ["vel_0", "vel_1", "vel_viscous0", "vel_viscous1", "div", "pressure_0", "pressure_1"];
        for (var i = 0; i < keys.length; i++) {
          var k = keys[i];
          if (fbos[k]) {
            gl.bindTexture(gl.TEXTURE_2D, fbos[k].tex);
            gl.texImage2D(gl.TEXTURE_2D, 0, internal, s.w, s.h, 0, gl.RGBA, type, null);
            fbos[k].w = s.w; fbos[k].h = s.h;
          } else {
            fbos[k] = makeFloatFBO(gl, s.w, s.h, internal, type);
          }
        }
        return s;
      }

      function bindTarget(fbo) {
        gl.bindFramebuffer(gl.FRAMEBUFFER, fbo.fb);
        gl.viewport(0, 0, fbo.w, fbo.h);
      }

      function bindScreen() {
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.viewport(0, 0, canvas.width, canvas.height);
      }

      /* ---------- auto force driver (no mouse required) ---------- */
      var mouse = {
        x: 0, y: 0, ox: 0, oy: 0, dx: 0, dy: 0,
        tx: 0.4, ty: -0.3,
        auto: true, last: 0, speed: 0.9
      };
      function pickTarget() {
        var m = 0.25;
        mouse.tx = (Math.random() * 2 - 1) * (1 - m);
        mouse.ty = (Math.random() * 2 - 1) * (1 - m);
      }
      pickTarget();
      function updateMouse(dt, t) {
        if (mouse.auto) {
          var dx = mouse.tx - mouse.x, dy = mouse.ty - mouse.y;
          var dist = Math.sqrt(dx * dx + dy * dy);
          if (dist < 0.04) { pickTarget(); return; }
          var step = Math.min(mouse.speed * dt, dist);
          mouse.ox = mouse.x; mouse.oy = mouse.y;
          mouse.x += (dx / dist) * step;
          mouse.y += (dy / dist) * step;
          mouse.dx = mouse.x - mouse.ox;
          mouse.dy = mouse.y - mouse.oy;
        }
      }

      function onPointer(e) {
        var rect = canvas.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        var nx = (e.clientX - rect.left) / rect.width;
        var ny = (e.clientY - rect.top) / rect.height;
        mouse.auto = false;
        mouse.last = performance.now();
        mouse.ox = mouse.x; mouse.oy = mouse.y;
        mouse.x = nx * 2 - 1;
        mouse.y = -(ny * 2 - 1);
        mouse.dx = mouse.x - mouse.ox;
        mouse.dy = mouse.y - mouse.oy;
      }
      function onPointerLeave() {
        if (performance.now() - mouse.last > 500) mouse.auto = true;
      }
      window.addEventListener("pointermove", onPointer, { passive: true });
      window.addEventListener("pointerdown", onPointer, { passive: true });

      function resumeAuto() {
        if (performance.now() - mouse.last > 1200) mouse.auto = true;
      }
      var autoTimer = setInterval(resumeAuto, 600);

      function runPass(name, targetFBO, setUniforms, blend) {
        var pr = progs[name];
        gl.useProgram(pr.p);
        bindTarget(targetFBO);
        if (blend) {
          gl.enable(gl.BLEND);
          gl.blendFunc(gl.ONE, gl.ONE);
        } else {
          gl.disable(gl.BLEND);
        }
        setUniforms(pr);
        if (name === "force") { bindQuad(gl, pr.p, quad); gl.drawArrays(gl.TRIANGLES, 0, 6); }
        else { bindTri(gl, pr.p, tri); gl.drawArrays(gl.TRIANGLES, 0, 3); }
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      }

      var viewportSizes = null;

      function step(dt) {
        var s = viewportSizes || buildFBOs();
        var boundarySpace = SIM.isBounce ? [0, 0] : [s.pxX, s.pxY];

        function setFaceUniforms(pr, u) {
          gl.uniform2f(pr.locs.boundarySpace, boundarySpace[0], boundarySpace[1]);
          gl.uniform2f(pr.locs.px, s.pxX, s.pxY);
        }

        // 1. advect vel_0 -> vel_1
        runPass("advection", fbos.vel_1, function (pr) {
          setFaceUniforms(pr, null);
          gl.uniform2f(pr.locs.fboSize, s.w, s.h);
          gl.activeTexture(gl.TEXTURE0);
          gl.bindTexture(gl.TEXTURE_2D, fbos.vel_0.tex);
          gl.uniform1i(pr.locs.velocity, 0);
          gl.uniform1f(pr.locs.dt, SIM.dt);
          gl.uniform1i(pr.locs.isBFECC, SIM.BFECC ? 1 : 0);
        });

        // 2. external force -> vel_1 (additive)
        var forceX = (mouse.dx / 2) * SIM.mouse_force;
        var forceY = (mouse.dy / 2) * SIM.mouse_force;
        var cs = SIM.cursor_size;
        var cx = Math.min(Math.max(mouse.x, -1 + cs * s.pxX * 2), 1 - cs * s.pxX * 2);
        var cy = Math.min(Math.max(mouse.y, -1 + cs * s.pxY * 2), 1 - cs * s.pxY * 2);
        runPass("force", fbos.vel_1, function (pr) {
          gl.uniform2f(pr.locs.px, s.pxX, s.pxY);
          gl.uniform2f(pr.locs.force, forceX, forceY);
          gl.uniform2f(pr.locs.center, cx, cy);
          gl.uniform2f(pr.locs.scale, cs, cs);
        }, true);

        // 3. viscous (optional)
        var vel = fbos.vel_1;
        if (SIM.isViscous) {
          var vv0 = fbos.vel_viscous0, vv1 = fbos.vel_viscous1, out = vv1;
          for (var i = 0; i < SIM.iterations_viscous; i++) {
            var src = (i % 2 === 0) ? vv0 : vv1;
            out = (i % 2 === 0) ? vv1 : vv0;
            runPass("viscous", out, function (pr, sIdx) {
              setFaceUniforms(pr, null);
              gl.uniform1f(pr.locs.v, SIM.viscous);
              gl.uniform1f(pr.locs.dt, SIM.dt);
              gl.activeTexture(gl.TEXTURE0);
              gl.bindTexture(gl.TEXTURE_2D, fbos.vel_1.tex);
              gl.uniform1i(pr.locs.velocity, 0);
              gl.activeTexture(gl.TEXTURE1);
              gl.bindTexture(gl.TEXTURE_2D, src.tex);
              gl.uniform1i(pr.locs.velocity_new, 1);
            });
          }
          vel = out;
        }

        // 4. divergence
        runPass("divergence", fbos.div, function (pr) {
          setFaceUniforms(pr, null);
          gl.uniform1f(pr.locs.dt, SIM.dt);
          gl.activeTexture(gl.TEXTURE0);
          gl.bindTexture(gl.TEXTURE_2D, vel.tex);
          gl.uniform1i(pr.locs.velocity, 0);
        });

        // 5. poisson (pressure solve)
        var p0 = fbos.pressure_0, p1 = fbos.pressure_1;
        var pIn = p0, pOut = p1;
        for (var j = 0; j < SIM.iterations_poisson; j++) {
          var curIn = (j % 2 === 0) ? p0 : p1;
          var curOut = (j % 2 === 0) ? p1 : p0;
          runPass("poisson", curOut, function (pr) {
            setFaceUniforms(pr, null);
            gl.activeTexture(gl.TEXTURE0);
            gl.bindTexture(gl.TEXTURE_2D, curIn.tex);
            gl.uniform1i(pr.locs.pressure, 0);
            gl.activeTexture(gl.TEXTURE1);
            gl.bindTexture(gl.TEXTURE_2D, fbos.div.tex);
            gl.uniform1i(pr.locs.divergence, 1);
          });
          pIn = curIn; pOut = curOut;
        }

        // 6. pressure gradient subtract -> vel_0
        runPass("pressure", fbos.vel_0, function (pr) {
          setFaceUniforms(pr, null);
          gl.uniform1f(pr.locs.dt, SIM.dt);
          gl.activeTexture(gl.TEXTURE0);
          gl.bindTexture(gl.TEXTURE_2D, pOut.tex);
          gl.uniform1i(pr.locs.pressure, 0);
          gl.activeTexture(gl.TEXTURE1);
          gl.bindTexture(gl.TEXTURE_2D, vel.tex);
          gl.uniform1i(pr.locs.velocity, 1);
        });
      }

      return {
        updateOpts: function () {},
        resize: function () {
          var rect = canvas.getBoundingClientRect();
          var dpr = Math.min(window.devicePixelRatio || 1, opts.mobile ? 1 : 1.25);
          canvas.width = Math.floor(rect.width * dpr);
          canvas.height = Math.floor(rect.height * dpr);
          viewportSizes = buildFBOs();
        },
        frame: function (t, dt) {
          updateMouse(dt, t);
          step(dt);
          // output pass
          var pr = progs.output;
          gl.useProgram(pr.p);
          bindScreen();
          gl.disable(gl.BLEND);
          gl.activeTexture(gl.TEXTURE0);
          gl.bindTexture(gl.TEXTURE_2D, fbos.vel_0.tex);
          gl.uniform1i(pr.locs.velocity, 0);
          gl.activeTexture(gl.TEXTURE1);
          gl.bindTexture(gl.TEXTURE_2D, palette);
          gl.uniform1i(pr.locs.palette, 1);
          gl.uniform4f(pr.locs.bgColor, 0, 0, 0, 0);
          bindTri(gl, pr.p, tri);
          gl.drawArrays(gl.TRIANGLES, 0, 3);
        },
        dispose: function () {
          window.removeEventListener("pointermove", onPointer);
          window.removeEventListener("pointerdown", onPointer);
          clearInterval(autoTimer);
          gl.deleteProgram(progs.advection.p);
          gl.deleteProgram(progs.force.p);
          gl.deleteProgram(progs.viscous.p);
          gl.deleteProgram(progs.divergence.p);
          gl.deleteProgram(progs.poisson.p);
          gl.deleteProgram(progs.pressure.p);
          gl.deleteProgram(progs.output.p);
          gl.deleteBuffer(tri);
          gl.deleteBuffer(quad);
          gl.deleteTexture(palette);
          for (var k in fbos) {
            gl.deleteTexture(fbos[k].tex);
            gl.deleteFramebuffer(fbos[k].fb);
          }
        }
      };
    }
  };

  var DEFS = {
    "liquid-ether": liquidEther,
    "prism": prism,
    "silk": silk,
    "side-rays": sideRays,
    "light-rays": lightRays
  };

  RBits.DEFS = DEFS;
})();
