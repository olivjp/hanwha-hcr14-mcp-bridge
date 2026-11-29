/* Renderizador WebGL 3D com Z-buffer para Célula Robótica, Montagens CAD e Foto de Visão.
 * Zero dependências externas (CSP script-src 'self'). Sincroniza câmera pixel a pixel com app.js.
 */
(function (root) {
  "use strict";

  const VS_LIT = `
    attribute vec3 aPos;
    attribute vec3 aNorm;
    attribute vec3 aCol;
    uniform mat4 uMVP;
    uniform mat4 uModel;
    varying vec3 vNorm;
    varying vec3 vCol;
    varying vec3 vWorldPos;
    void main() {
      vec4 wp = uModel * vec4(aPos, 1.0);
      vWorldPos = wp.xyz;
      vNorm = normalize(mat3(uModel[0].xyz, uModel[1].xyz, uModel[2].xyz) * aNorm);
      vCol = aCol;
      gl_Position = uMVP * wp;
    }
  `;

  const FS_LIT = `
    precision mediump float;
    varying vec3 vNorm;
    varying vec3 vCol;
    varying vec3 vWorldPos;
    uniform vec3 uEye;
    uniform float uAlpha;
    uniform vec3 uTint;
    uniform float uGloss;
    void main() {
      vec3 N = normalize(vNorm);
      vec3 V = normalize(uEye - vWorldPos);
      if (!gl_FrontFacing) N = -N;
      vec3 L1 = normalize(vec3(0.45, -0.55, 0.85));
      vec3 L2 = normalize(vec3(-0.65, 0.45, 0.35));
      float hemi = 0.5 + 0.5 * N.z;
      float d1 = max(dot(N, L1), 0.0);
      float d2 = max(dot(N, L2), 0.0);
      vec3 H = normalize(L1 + V);
      float spec = pow(max(dot(N, H), 0.0), 28.0) * uGloss;
      float fresnel = pow(1.0 - max(dot(N, V), 0.0), 3.0) * 0.08;
      float light = 0.36 + 0.14 * hemi + 0.52 * d1 + 0.20 * d2;
      vec3 col = vCol * light + vec3(spec) + vec3(fresnel * 0.5) + uTint;
      gl_FragColor = vec4(clamp(col, 0.0, 1.0), uAlpha);
    }
  `;

  const VS_LINE = `
    attribute vec3 aPos;
    uniform mat4 uMVP;
    uniform mat4 uModel;
    void main() {
      gl_Position = uMVP * (uModel * vec4(aPos, 1.0));
    }
  `;

  const FS_LINE = `
    precision mediump float;
    uniform vec4 uColor;
    void main() {
      gl_FragColor = uColor;
    }
  `;

  const VS_TEX = `
    attribute vec3 aPos;
    attribute vec2 aUV;
    uniform mat4 uMVP;
    uniform mat4 uModel;
    varying vec2 vUV;
    void main() {
      vUV = aUV;
      gl_Position = uMVP * (uModel * vec4(aPos, 1.0));
    }
  `;

  const FS_TEX = `
    precision mediump float;
    varying vec2 vUV;
    uniform sampler2D uTex;
    void main() {
      gl_FragColor = texture2D(uTex, vUV);
    }
  `;

  function compileShader(gl, type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      const msg = gl.getShaderInfoLog(sh);
      gl.deleteShader(sh);
      throw new Error("WebGL shader error: " + msg);
    }
    return sh;
  }

  function linkProgram(gl, vsSrc, fsSrc, attribs = []) {
    const pr = gl.createProgram();
    gl.attachShader(pr, compileShader(gl, gl.VERTEX_SHADER, vsSrc));
    gl.attachShader(pr, compileShader(gl, gl.FRAGMENT_SHADER, fsSrc));
    for (const [loc, name] of attribs) gl.bindAttribLocation(pr, loc, name);
    gl.linkProgram(pr);
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) {
      throw new Error("WebGL link error: " + gl.getProgramInfoLog(pr));
    }
    return pr;
  }

  function makeMVP(b, dist) {
    const d = Math.max(120.0, dist || 800.0);
    const n = Math.max(15.0, d * 0.08);
    const f = Math.max(4000.0, d * 6.0);
    const A = (f + n) / (f - n);
    const B = (-2.0 * f * n) / (f - n);
    const sx = (2.0 * b.focal) / Math.max(1, b.W);
    const sy = (2.0 * b.focal) / Math.max(1, b.H);
    const er = b.eye[0] * b.r[0] + b.eye[1] * b.r[1] + b.eye[2] * b.r[2];
    const eu = b.eye[0] * b.u[0] + b.eye[1] * b.u[1] + b.eye[2] * b.u[2];
    const ef = b.eye[0] * b.f[0] + b.eye[1] * b.f[1] + b.eye[2] * b.f[2];
    return new Float32Array([
      sx * b.r[0], sy * b.u[0], A * b.f[0], b.f[0],
      sx * b.r[1], sy * b.u[1], A * b.f[1], b.f[1],
      sx * b.r[2], sy * b.u[2], A * b.f[2], b.f[2],
      -sx * er, -sy * eu, -A * ef + B, -ef,
    ]);
  }

  const IDENTITY_M4 = new Float32Array([
    1, 0, 0, 0,
    0, 1, 0, 0,
    0, 0, 1, 0,
    0, 0, 0, 1,
  ]);

  function frameModelMatrix(fr) {
    if (!fr || fr.mode === "base") {
      const z = fr ? fr.o[2] : 0;
      return new Float32Array([
        1, 0, 0, 0,
        0, 1, 0, 0,
        0, 0, 1, 0,
        0, 0, z, 1,
      ]);
    }
    const R = fr.R, o = fr.o;
    return new Float32Array([
      R[0][0], R[1][0], R[2][0], 0,
      R[0][1], R[1][1], R[2][1], 0,
      R[0][2], R[1][2], R[2][2], 0,
      o[0], o[1], o[2], 1,
    ]);
  }

  function buildFlatPartBuffers(gl, part) {
    const V = part.vertices, F = part.faces;
    const c = part.color || [140, 160, 180];
    const cr = c[0] / 255, cg = c[1] / 255, cb = c[2] / 255;
    const nTri = Math.floor(F.length / 3);
    const pos = new Float32Array(nTri * 9);
    const nrm = new Float32Array(nTri * 9);
    const col = new Float32Array(nTri * 9);

    for (let t = 0; t < nTri; t++) {
      const i0 = F[t * 3] * 3, i1 = F[t * 3 + 1] * 3, i2 = F[t * 3 + 2] * 3;
      const ax = V[i0], ay = V[i0 + 1], az = V[i0 + 2];
      const bx = V[i1], by = V[i1 + 1], bz = V[i1 + 2];
      const cx = V[i2], cy = V[i2 + 1], cz = V[i2 + 2];
      const ux = bx - ax, uy = by - ay, uz = bz - az;
      const vx = cx - ax, vy = cy - ay, vz = cz - az;
      let nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
      const nl = Math.hypot(nx, ny, nz) || 1;
      nx /= nl; ny /= nl; nz /= nl;

      const base = t * 9;
      pos[base] = ax; pos[base + 1] = ay; pos[base + 2] = az;
      pos[base + 3] = bx; pos[base + 4] = by; pos[base + 5] = bz;
      pos[base + 6] = cx; pos[base + 7] = cy; pos[base + 8] = cz;
      for (let k = 0; k < 3; k++) {
        nrm[base + k * 3] = nx; nrm[base + k * 3 + 1] = ny; nrm[base + k * 3 + 2] = nz;
        col[base + k * 3] = cr; col[base + k * 3 + 1] = cg; col[base + k * 3 + 2] = cb;
      }
    }

    const posBuf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, posBuf);
    gl.bufferData(gl.ARRAY_BUFFER, pos, gl.STATIC_DRAW);

    const nrmBuf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, nrmBuf);
    gl.bufferData(gl.ARRAY_BUFFER, nrm, gl.STATIC_DRAW);

    const colBuf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, colBuf);
    gl.bufferData(gl.ARRAY_BUFFER, col, gl.STATIC_DRAW);

    let edgeBuf = null, edgeCount = 0;
    if (part.crease_edges && part.crease_edges.length >= 6) {
      edgeBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, edgeBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(part.crease_edges), gl.STATIC_DRAW);
      edgeCount = Math.floor(part.crease_edges.length / 3);
    }

    return { posBuf, nrmBuf, colBuf, vertCount: nTri * 3, edgeBuf, edgeCount };
  }

  function addBox(posArr, nrmArr, colArr, x0, y0, z0, x1, y1, z1, rgb) {
    const v = [
      [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
      [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ];
    const quads = [
      [[0, 3, 2, 1], [0, 0, -1]],
      [[4, 5, 6, 7], [0, 0, 1]],
      [[0, 1, 5, 4], [0, -1, 0]],
      [[2, 3, 7, 6], [0, 1, 0]],
      [[1, 2, 6, 5], [1, 0, 0]],
      [[3, 0, 4, 7], [-1, 0, 0]],
    ];
    const r = rgb[0] / 255, g = rgb[1] / 255, b = rgb[2] / 255;
    for (const [q, n] of quads) {
      for (const tri of [[q[0], q[1], q[2]], [q[0], q[2], q[3]]]) {
        for (const idx of tri) {
          posArr.push(v[idx][0], v[idx][1], v[idx][2]);
          nrmArr.push(n[0], n[1], n[2]);
          colArr.push(r, g, b);
        }
      }
    }
  }

  function createRenderer(canvasEl) {
    const gl = canvasEl ? (canvasEl.getContext("webgl", { alpha: true, antialias: true, preserveDrawingBuffer: false })
      || canvasEl.getContext("experimental-webgl", { alpha: true, antialias: true })) : null;
    if (!gl) return { isReady: () => false, resize: () => {}, render: () => {}, disposeScene: () => {} };

    const lit = linkProgram(gl, VS_LIT, FS_LIT, [[0, "aPos"], [1, "aNorm"], [2, "aCol"]]);
    const lineProg = linkProgram(gl, VS_LINE, FS_LINE, [[0, "aPos"]]);
    const texProg = linkProgram(gl, VS_TEX, FS_TEX, [[0, "aPos"], [1, "aUV"]]);

    const litLoc = {
      aPos: gl.getAttribLocation(lit, "aPos"),
      aNorm: gl.getAttribLocation(lit, "aNorm"),
      aCol: gl.getAttribLocation(lit, "aCol"),
      uMVP: gl.getUniformLocation(lit, "uMVP"),
      uModel: gl.getUniformLocation(lit, "uModel"),
      uEye: gl.getUniformLocation(lit, "uEye"),
      uAlpha: gl.getUniformLocation(lit, "uAlpha"),
      uTint: gl.getUniformLocation(lit, "uTint"),
      uGloss: gl.getUniformLocation(lit, "uGloss"),
    };
    const lineLoc = {
      aPos: gl.getAttribLocation(lineProg, "aPos"),
      uMVP: gl.getUniformLocation(lineProg, "uMVP"),
      uModel: gl.getUniformLocation(lineProg, "uModel"),
      uColor: gl.getUniformLocation(lineProg, "uColor"),
    };
    const texLoc = {
      aPos: gl.getAttribLocation(texProg, "aPos"),
      aUV: gl.getAttribLocation(texProg, "aUV"),
      uMVP: gl.getUniformLocation(texProg, "uMVP"),
      uModel: gl.getUniformLocation(texProg, "uModel"),
      uTex: gl.getUniformLocation(texProg, "uTex"),
    };

    // Buffer dinâmico reutilizável para robô e bancada
    const dynPos = gl.createBuffer();
    const dynNrm = gl.createBuffer();
    const dynCol = gl.createBuffer();
    const texPos = gl.createBuffer();
    const texUV = gl.createBuffer();

    // Bancada industrial dinâmica ajustada ao tamanho da cena (com grade 20 mm com depth test)
    let cachedBenchKey = "";
    let benchVertCount = 0;
    let benchGridCount = 0;
    const benchPosBuf = gl.createBuffer();
    const benchNrmBuf = gl.createBuffer();
    const benchColBuf = gl.createBuffer();
    const benchGridBuf = gl.createBuffer();

    function ensureBench(scene) {
      let x0 = -240, x1 = 240, y0 = -170, y1 = 170;
      if (scene && scene.bounds) {
        const mn = scene.bounds.min, mx = scene.bounds.max;
        x0 = Math.min(x0, Math.floor((mn[0] - 40) / 20) * 20);
        x1 = Math.max(x1, Math.ceil((mx[0] + 40) / 20) * 20);
        y0 = Math.min(y0, Math.floor((mn[1] - 40) / 20) * 20);
        y1 = Math.max(y1, Math.ceil((mx[1] + 40) / 20) * 20);
      }
      const key = `${Math.round(x0)},${Math.round(x1)},${Math.round(y0)},${Math.round(y1)}`;
      if (key === cachedBenchKey) return;
      cachedBenchKey = key;
      const benchPos = [], benchNrm = [], benchCol = [];
      addBox(benchPos, benchNrm, benchCol, x0, y0, -18, x1, y1, -0.4, [228, 234, 241]);
      addBox(benchPos, benchNrm, benchCol, x0 - 10, y0 - 10, -34, x1 + 10, y1 + 10, -18, [96, 108, 122]);
      benchVertCount = Math.floor(benchPos.length / 3);
      gl.bindBuffer(gl.ARRAY_BUFFER, benchPosBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(benchPos), gl.STATIC_DRAW);
      gl.bindBuffer(gl.ARRAY_BUFFER, benchNrmBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(benchNrm), gl.STATIC_DRAW);
      gl.bindBuffer(gl.ARRAY_BUFFER, benchColBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(benchCol), gl.STATIC_DRAW);

      const gLines = [];
      for (let x = x0; x <= x1; x += 40) gLines.push(x, y0, -0.15, x, y1, -0.15);
      for (let y = y0; y <= y1; y += 40) gLines.push(x0, y, -0.15, x1, y, -0.15);
      benchGridCount = Math.floor(gLines.length / 3);
      gl.bindBuffer(gl.ARRAY_BUFFER, benchGridBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(gLines), gl.STATIC_DRAW);
    }

    // Pedestal da Base do robô em (0, 0, 0)
    const pedPos = [], pedNrm = [], pedCol = [];
    addBox(pedPos, pedNrm, pedCol, -135, -135, -36, 135, 135, -2, [78, 86, 98]);
    const pedVertCount = Math.floor(pedPos.length / 3);
    const pedPosBuf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, pedPosBuf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(pedPos), gl.STATIC_DRAW);
    const pedNrmBuf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, pedNrmBuf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(pedNrm), gl.STATIC_DRAW);
    const pedColBuf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, pedColBuf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(pedCol), gl.STATIC_DRAW);

    let cachedSceneId = null;
    let partCache = new Map();
    let visionTex = null;
    let visionTexUrl = "";

    function disposeScene() {
      for (const b of partCache.values()) {
        gl.deleteBuffer(b.posBuf);
        gl.deleteBuffer(b.nrmBuf);
        gl.deleteBuffer(b.colBuf);
        if (b.edgeBuf) gl.deleteBuffer(b.edgeBuf);
      }
      partCache.clear();
      cachedSceneId = null;
      if (visionTex) { gl.deleteTexture(visionTex); visionTex = null; visionTexUrl = ""; }
    }

    function ensureScene(scene) {
      if (!scene) {
        if (cachedSceneId !== null) disposeScene();
        return;
      }
      const key = `${scene.id}:${JSON.stringify(scene.transform || {})}:${(scene.parts || []).length}`;
      if (key !== cachedSceneId) {
        disposeScene();
        cachedSceneId = key;
        for (const p of scene.parts || []) {
          partCache.set(p.id, buildFlatPartBuffers(gl, p));
        }
      }
      if (scene.source === "vision_image" && scene.image_data_url && scene.image_data_url !== visionTexUrl) {
        visionTexUrl = scene.image_data_url;
        const img = new Image();
        img.onload = () => {
          if (visionTex) gl.deleteTexture(visionTex);
          const tex = gl.createTexture();
          gl.bindTexture(gl.TEXTURE_2D, tex);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
          gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
          visionTex = tex;
          if (typeof root.requestRenderExternal === "function") root.requestRenderExternal();
        };
        img.src = visionTexUrl;
      }
    }

    function drawLitBuffers(posBuf, nrmBuf, colBuf, vertCount, mvp, model, eye, alpha, tint, gloss) {
      if (!vertCount) return;
      gl.useProgram(lit);
      gl.uniformMatrix4fv(litLoc.uMVP, false, mvp);
      gl.uniformMatrix4fv(litLoc.uModel, false, model);
      gl.uniform3f(litLoc.uEye, eye[0], eye[1], eye[2]);
      gl.uniform1f(litLoc.uAlpha, alpha);
      gl.uniform3f(litLoc.uTint, tint[0], tint[1], tint[2]);
      gl.uniform1f(litLoc.uGloss, gloss);

      gl.bindBuffer(gl.ARRAY_BUFFER, posBuf);
      gl.enableVertexAttribArray(litLoc.aPos);
      gl.vertexAttribPointer(litLoc.aPos, 3, gl.FLOAT, false, 0, 0);

      gl.bindBuffer(gl.ARRAY_BUFFER, nrmBuf);
      gl.enableVertexAttribArray(litLoc.aNorm);
      gl.vertexAttribPointer(litLoc.aNorm, 3, gl.FLOAT, false, 0, 0);

      gl.bindBuffer(gl.ARRAY_BUFFER, colBuf);
      gl.enableVertexAttribArray(litLoc.aCol);
      gl.vertexAttribPointer(litLoc.aCol, 3, gl.FLOAT, false, 0, 0);

      gl.drawArrays(gl.TRIANGLES, 0, vertCount);
    }

    function drawPolysDynamic(polys, mvp, eye, { ghost = false, bad = false } = {}) {
      if (!polys || !polys.length) return;
      const posArr = [], nrmArr = [], colArr = [];
      for (const p of polys) {
        const pts = p.pts, m = pts.length;
        if (m < 3) continue;
        let c = p.color;
        if (bad) c = [Math.min(255, c[0] * 0.5 + 130), c[1] * 0.45, c[2] * 0.45];
        if (ghost) c = [c[0] * 0.35 + 110, c[1] * 0.4 + 125, c[2] * 0.45 + 145];
        const r = c[0] / 255, g = c[1] / 255, b = c[2] / 255;
        const n = p.n;
        for (let i = 1; i < m - 1; i++) {
          for (const v of [pts[0], pts[i], pts[i + 1]]) {
            posArr.push(v[0], v[1], v[2]);
            nrmArr.push(n[0], n[1], n[2]);
            colArr.push(r, g, b);
          }
        }
      }
      if (!posArr.length) return;
      gl.bindBuffer(gl.ARRAY_BUFFER, dynPos);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(posArr), gl.DYNAMIC_DRAW);
      gl.bindBuffer(gl.ARRAY_BUFFER, dynNrm);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(nrmArr), gl.DYNAMIC_DRAW);
      gl.bindBuffer(gl.ARRAY_BUFFER, dynCol);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(colArr), gl.DYNAMIC_DRAW);
      drawLitBuffers(dynPos, dynNrm, dynCol, Math.floor(posArr.length / 3), mvp, IDENTITY_M4, eye, ghost ? 0.32 : 1.0, [0, 0, 0], 0.38);
    }

    function resize(w, h) {
      if (canvasEl.width !== w || canvasEl.height !== h) {
        canvasEl.width = w;
        canvasEl.height = h;
      }
      gl.viewport(0, 0, w, h);
    }

    function render(camBasis, { frameJS, scene, partState, xrayAll, showBench, showPedestal, robotPolys, ghostPolys, camDist, highlightPartIds }) {
      if (!camBasis || !camBasis.W || !camBasis.H) return;
      ensureScene(scene);

      gl.clearColor(0, 0, 0, 0);
      gl.clearDepth(1.0);
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LEQUAL);
      gl.depthMask(true);
      gl.disable(gl.BLEND);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

      const mvp = makeMVP(camBasis, camDist);
      const modelFr = frameModelMatrix(frameJS);
      const eye = camBasis.eye;

      // 1. Bancada da célula e pedestal (se habilitados)
      if (showPedestal) {
        drawLitBuffers(pedPosBuf, pedNrmBuf, pedColBuf, pedVertCount, mvp, IDENTITY_M4, eye, 1.0, [0, 0, 0], 0.2);
      }
      if (showBench) {
        ensureBench(scene);
        gl.enable(gl.POLYGON_OFFSET_FILL);
        gl.polygonOffset(1.2, 1.5);
        drawLitBuffers(benchPosBuf, benchNrmBuf, benchColBuf, benchVertCount, mvp, modelFr, eye, 1.0, [0, 0, 0], 0.08);
        gl.disable(gl.POLYGON_OFFSET_FILL);
        if (benchGridCount > 0) {
          gl.enable(gl.BLEND);
          gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
          gl.useProgram(lineProg);
          gl.disableVertexAttribArray(1);
          gl.disableVertexAttribArray(2);
          gl.uniformMatrix4fv(lineLoc.uMVP, false, mvp);
          gl.uniformMatrix4fv(lineLoc.uModel, false, modelFr);
          gl.uniform4f(lineLoc.uColor, 0.55, 0.62, 0.70, 0.30);
          gl.bindBuffer(gl.ARRAY_BUFFER, benchGridBuf);
          gl.enableVertexAttribArray(lineLoc.aPos);
          gl.vertexAttribPointer(lineLoc.aPos, 3, gl.FLOAT, false, 0, 0);
          gl.drawArrays(gl.LINES, 0, benchGridCount);
          gl.disable(gl.BLEND);
        }
      }

      // 2. Foto da bancada texturizada no modo Visão
      if (scene && scene.source === "vision_image" && visionTex && (scene.plate_quad_local || scene.plate_bounds_local)) {
        let qPos;
        if (scene.plate_quad_local) {
          const q = scene.plate_quad_local;
          qPos = new Float32Array([
            q.bl[0], q.bl[1], 0.15,
            q.br[0], q.br[1], 0.15,
            q.tr[0], q.tr[1], 0.15,
            q.bl[0], q.bl[1], 0.15,
            q.tr[0], q.tr[1], 0.15,
            q.tl[0], q.tl[1], 0.15,
          ]);
        } else {
          const pb = scene.plate_bounds_local;
          qPos = new Float32Array([
            pb.xmin, pb.ymin, 0.15,
            pb.xmax, pb.ymin, 0.15,
            pb.xmax, pb.ymax, 0.15,
            pb.xmin, pb.ymin, 0.15,
            pb.xmax, pb.ymax, 0.15,
            pb.xmin, pb.ymax, 0.15,
          ]);
        }
        const qUV = new Float32Array([0, 1, 1, 1, 1, 0, 0, 1, 1, 0, 0, 0]);
        gl.useProgram(texProg);
        gl.disableVertexAttribArray(2);
        gl.uniformMatrix4fv(texLoc.uMVP, false, mvp);
        gl.uniformMatrix4fv(texLoc.uModel, false, modelFr);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, visionTex);
        gl.uniform1i(texLoc.uTex, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, texPos);
        gl.bufferData(gl.ARRAY_BUFFER, qPos, gl.DYNAMIC_DRAW);
        gl.enableVertexAttribArray(texLoc.aPos);
        gl.vertexAttribPointer(texLoc.aPos, 3, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, texUV);
        gl.bufferData(gl.ARRAY_BUFFER, qUV, gl.DYNAMIC_DRAW);
        gl.enableVertexAttribArray(texLoc.aUV);
        gl.vertexAttribPointer(texLoc.aUV, 2, gl.FLOAT, false, 0, 0);
        gl.drawArrays(gl.TRIANGLES, 0, 6);
      }

      // 2b. Plaquinha fiducial ArUco DICT_4X4_50 ID=0 (50 mm + zona branca) na origem (0,0,0)
      if (scene && scene.fiducial && scene.fiducial.detected) {
        const L = Number(scene.fiducial.marker_size_mm) || 50;
        const c = Array.isArray(scene.fiducial.corners_local) && scene.fiducial.corners_local.length === 4
          ? scene.fiducial.corners_local
          : [[0, 0], [L, 0], [L, -L], [0, -L]];
        const fPos = [], fNrm = [], fCol = [];
        const pushQuad = (pts, z, rgb) => {
          const r = rgb[0] / 255, g = rgb[1] / 255, b = rgb[2] / 255;
          for (const idx of [0, 2, 1, 0, 3, 2]) {
            fPos.push(pts[idx][0], pts[idx][1], z);
            fNrm.push(0, 0, 1);
            fCol.push(r, g, b);
          }
        };
        const bilerp = (u, v) => {
          const x0 = c[0][0] + (c[1][0] - c[0][0]) * u;
          const y0 = c[0][1] + (c[1][1] - c[0][1]) * u;
          const x1 = c[3][0] + (c[2][0] - c[3][0]) * u;
          const y1 = c[3][1] + (c[2][1] - c[3][1]) * u;
          return [x0 + (x1 - x0) * v, y0 + (y1 - y0) * v];
        };
        // Borda discreta e zona branca de 10 mm ao redor do marcador 50x50 mm
        const borderPts = [bilerp(-0.24, -0.24), bilerp(1.24, -0.24), bilerp(1.24, 1.24), bilerp(-0.24, 1.24)];
        pushQuad(borderPts, 0.20, [148, 163, 184]);
        const padPts = [bilerp(-0.2, -0.2), bilerp(1.2, -0.2), bilerp(1.2, 1.2), bilerp(-0.2, 1.2)];
        pushQuad(padPts, 0.26, [246, 248, 250]);
        // Grade binária 6x6 exata do ArUco DICT_4X4_50 ID=0
        const ARUCO_ID0 = [
          [0, 0, 0, 0, 0, 0],
          [0, 1, 0, 1, 1, 0],
          [0, 0, 1, 0, 1, 0],
          [0, 0, 0, 1, 1, 0],
          [0, 0, 0, 1, 0, 0],
          [0, 0, 0, 0, 0, 0],
        ];
        for (let r = 0; r < 6; r++) {
          for (let col = 0; col < 6; col++) {
            const u0 = col / 6, u1 = (col + 1) / 6;
            const v0 = r / 6, v1 = (r + 1) / 6;
            const rgb = ARUCO_ID0[r][col] ? [248, 250, 252] : [20, 24, 30];
            pushQuad([bilerp(u0, v0), bilerp(u1, v0), bilerp(u1, v1), bilerp(u0, v1)], 0.34, rgb);
          }
        }
        // Pino discreto da origem C0 (0,0,0)
        pushQuad([bilerp(-0.04, -0.04), bilerp(0.08, -0.04), bilerp(0.08, 0.08), bilerp(-0.04, 0.08)], 0.44, [14, 165, 233]);

        gl.bindBuffer(gl.ARRAY_BUFFER, dynPos);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(fPos), gl.DYNAMIC_DRAW);
        gl.bindBuffer(gl.ARRAY_BUFFER, dynNrm);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(fNrm), gl.DYNAMIC_DRAW);
        gl.bindBuffer(gl.ARRAY_BUFFER, dynCol);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(fCol), gl.DYNAMIC_DRAW);
        drawLitBuffers(dynPos, dynNrm, dynCol, Math.floor(fPos.length / 3), mvp, modelFr, eye, 0.98, [0, 0, 0], 0.06);
      }

      // 3. Peças CAD e Perfilômetro 3D sólidas + arestas vivas
      const xrayQueue = [];
      if (scene && scene.parts && scene.source !== "vision_image") {
        for (const p of scene.parts) {
          const st = (partState && partState[p.id]) || { visible: true, xray: false };
          if (st.visible === false) continue;
          const buf = partCache.get(p.id);
          if (!buf) continue;
          const isXray = xrayAll || st.xray;
          if (isXray) {
            xrayQueue.push(buf);
            continue;
          }
          const isHl = !!(highlightPartIds && highlightPartIds.has(p.id));
          gl.enable(gl.POLYGON_OFFSET_FILL);
          gl.polygonOffset(1.2, 1.5);
          drawLitBuffers(
            buf.posBuf,
            buf.nrmBuf,
            buf.colBuf,
            buf.vertCount,
            mvp,
            modelFr,
            eye,
            1.0,
            isHl ? [0.09, 0.14, 0.19] : [0, 0, 0],
            isHl ? 0.45 : 0.34,
          );
          gl.disable(gl.POLYGON_OFFSET_FILL);
          if (buf.edgeBuf && buf.edgeCount > 0) {
            gl.enable(gl.BLEND);
            gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
            gl.useProgram(lineProg);
            gl.disableVertexAttribArray(1);
            gl.disableVertexAttribArray(2);
            gl.uniformMatrix4fv(lineLoc.uMVP, false, mvp);
            gl.uniformMatrix4fv(lineLoc.uModel, false, modelFr);
            gl.uniform4f(lineLoc.uColor, 0.10, 0.16, 0.24, 0.65);
            gl.bindBuffer(gl.ARRAY_BUFFER, buf.edgeBuf);
            gl.enableVertexAttribArray(lineLoc.aPos);
            gl.vertexAttribPointer(lineLoc.aPos, 3, gl.FLOAT, false, 0, 0);
            gl.drawArrays(gl.LINES, 0, buf.edgeCount);
            gl.disable(gl.BLEND);
          }
        }
      }

      // 4. Braço HCR-14 sólido no mesmo Z-buffer
      if (robotPolys && robotPolys.length) {
        drawPolysDynamic(robotPolys, mvp, eye, { ghost: false });
      }

      // 5. Passagem translúcida (Raio-X + braço fantasma)
      if (xrayQueue.length || (ghostPolys && ghostPolys.length)) {
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
        gl.depthMask(false);
        for (const buf of xrayQueue) {
          drawLitBuffers(buf.posBuf, buf.nrmBuf, buf.colBuf, buf.vertCount, mvp, modelFr, eye, 0.28, [0.02, 0.06, 0.10], 0.15);
          if (buf.edgeBuf && buf.edgeCount > 0) {
            gl.useProgram(lineProg);
            gl.uniformMatrix4fv(lineLoc.uMVP, false, mvp);
            gl.uniformMatrix4fv(lineLoc.uModel, false, modelFr);
            gl.uniform4f(lineLoc.uColor, 0.08, 0.30, 0.48, 0.45);
            gl.bindBuffer(gl.ARRAY_BUFFER, buf.edgeBuf);
            gl.enableVertexAttribArray(lineLoc.aPos);
            gl.vertexAttribPointer(lineLoc.aPos, 3, gl.FLOAT, false, 0, 0);
            gl.drawArrays(gl.LINES, 0, buf.edgeCount);
          }
        }
        if (ghostPolys && ghostPolys.length) {
          drawPolysDynamic(ghostPolys, mvp, eye, { ghost: true });
        }
        gl.depthMask(true);
        gl.disable(gl.BLEND);
      }
    }

    return { isReady: () => true, resize, render, disposeScene };
  }

  root.HCR14MeshGL = { createRenderer };
})(typeof window !== "undefined" ? window : globalThis);
