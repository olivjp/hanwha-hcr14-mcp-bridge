/* Cinemática do Hanwha HCR-14 para visualização (JS puro, sem dependências).
 *
 * Topologia e zero das juntas: idênticos ao padrão UR (DH standard
 *   a = [0, -a2, -a3, 0, 0, 0], d = [d1, 0, 0, d4, d5, d6], alpha = [π/2, 0, 0, π/2, -π/2, 0]).
 * Evidência: com as juntas lidas no robô real (J = [61.1, -117.8, -91.6, -61.4, 90.2, 110.8]°),
 * a orientação do TCP reproduz a pose medida (Rx, Ry, Rz) = (-179.8, -0.9, -139.6)° com 0.17° de erro.
 *
 * Comprimentos: proporções UR10e com escala separada braço/punho + bico, ajustados para a mesma
 * amostra (erro de posição 0.06 mm). O alcance resultante (1425 mm) bate com a ficha (1422 mm),
 * que não foi usada no ajuste. É um MODELO DE VISUALIZAÇÃO calibrado com 1 amostra: não use para
 * decidir colisão/alcance crítico sem validar com mais poses reais.
 */
(function (root) {
  "use strict";

  const DEFAULT_MODEL = { d1: 202.8, a2: 687.8, a3: 641.6, d4: 139.3, d5: 95.9, d6: 93.2, tool: 415.4 };
  // Postura real medida na bancada (usada como semente da IK: cotovelo para cima, punho para baixo)
  const SEED_DEG = [61.1, -117.8, -91.6, -61.4, 90.2, 110.8];
  const D2R = Math.PI / 180;

  function matMul(A, B) {
    const C = new Array(16);
    for (let i = 0; i < 4; i++) for (let j = 0; j < 4; j++) {
      C[i * 4 + j] = A[i * 4] * B[j] + A[i * 4 + 1] * B[4 + j] + A[i * 4 + 2] * B[8 + j] + A[i * 4 + 3] * B[12 + j];
    }
    return C;
  }
  function dh(a, alpha, d, th) {
    const ca = Math.cos(alpha), sa = Math.sin(alpha), ct = Math.cos(th), st = Math.sin(th);
    return [ct, -st * ca, st * sa, a * ct, st, ct * ca, -ct * sa, a * st, 0, sa, ca, d, 0, 0, 0, 1];
  }

  /** Cinemática direta. q em rad. Retorna {frames:[T0..T6], tcp: T(4x4 row-major)}. */
  function fk(model, q) {
    const A = [0, -model.a2, -model.a3, 0, 0, 0];
    const D = [model.d1, 0, 0, model.d4, model.d5, model.d6];
    const AL = [Math.PI / 2, 0, 0, Math.PI / 2, -Math.PI / 2, 0];
    let T = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
    const frames = [T];
    for (let i = 0; i < 6; i++) {
      T = matMul(T, dh(A[i], AL[i], D[i], q[i]));
      frames.push(T);
    }
    const tcp = matMul(T, [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, model.tool, 0, 0, 0, 1]);
    return { frames, tcp };
  }
  const pos = (T) => [T[3], T[7], T[11]];
  const rotOf = (T) => [[T[0], T[1], T[2]], [T[4], T[5], T[6]], [T[8], T[9], T[10]]];

  function rotZYX(rx, ry, rz) {
    const a = rx * D2R, b = ry * D2R, c = rz * D2R;
    const cx = Math.cos(a), sx = Math.sin(a), cy = Math.cos(b), sy = Math.sin(b), cz = Math.cos(c), sz = Math.sin(c);
    return [
      [cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx],
      [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx],
      [-sy, cy * sx, cy * cx],
    ];
  }
  function m3mul(A, B) {
    const C = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
    for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) C[i][j] = A[i][0] * B[0][j] + A[i][1] * B[1][j] + A[i][2] * B[2][j];
    return C;
  }
  const m3T = (A) => [[A[0][0], A[1][0], A[2][0]], [A[0][1], A[1][1], A[2][1]], [A[0][2], A[1][2], A[2][2]]];
  /** Vetor de rotação (rad) de R (log map). */
  function rotvec(R) {
    const c = Math.max(-1, Math.min(1, (R[0][0] + R[1][1] + R[2][2] - 1) / 2));
    const th = Math.acos(c);
    const v = [R[2][1] - R[1][2], R[0][2] - R[2][0], R[1][0] - R[0][1]];
    if (th < 1e-6) return [v[0] / 2, v[1] / 2, v[2] / 2];
    if (Math.PI - th < 1e-4) {
      // perto de 180°: eixo pela diagonal
      const ax = [Math.sqrt(Math.max(0, (R[0][0] + 1) / 2)), Math.sqrt(Math.max(0, (R[1][1] + 1) / 2)), Math.sqrt(Math.max(0, (R[2][2] + 1) / 2))];
      if (R[0][1] < 0) ax[1] = -ax[1];
      if (R[0][2] < 0) ax[2] = -ax[2];
      return [ax[0] * th, ax[1] * th, ax[2] * th];
    }
    const k = th / (2 * Math.sin(th));
    return [v[0] * k, v[1] * k, v[2] * k];
  }

  function solve6(M, b) {
    // Eliminação gaussiana com pivotamento parcial (6x6)
    const n = 6;
    const A = M.map((r, i) => [...r, b[i]]);
    for (let c = 0; c < n; c++) {
      let p = c;
      for (let r = c + 1; r < n; r++) if (Math.abs(A[r][c]) > Math.abs(A[p][c])) p = r;
      [A[c], A[p]] = [A[p], A[c]];
      const piv = A[c][c] || 1e-12;
      for (let r = c + 1; r < n; r++) {
        const f = A[r][c] / piv;
        for (let k = c; k <= n; k++) A[r][k] -= f * A[c][k];
      }
    }
    const x = new Array(n).fill(0);
    for (let r = n - 1; r >= 0; r--) {
      let s = A[r][n];
      for (let k = r + 1; k < n; k++) s -= A[r][k] * x[k];
      x[r] = s / (A[r][r] || 1e-12);
    }
    return x;
  }

  const ROT_W = 200; // mm por rad: equilibra erro de posição e de orientação

  function poseError(model, q, pT, RT) {
    const T = fk(model, q).tcp;
    const p = pos(T);
    const ep = [pT[0] - p[0], pT[1] - p[1], pT[2] - p[2]];
    const er = rotvec(m3mul(RT, m3T(rotOf(T))));
    return { e: [ep[0], ep[1], ep[2], er[0] * ROT_W, er[1] * ROT_W, er[2] * ROT_W], posErr: Math.hypot(...ep), rotErr: Math.hypot(...er) };
  }

  /**
   * IK numérica (mínimos quadrados amortecidos) com partida quente: a solução segue
   * continuamente a anterior, então o braço não "pula" de configuração durante a animação.
   * @returns {{q:number[], posErr:number, rotErr:number, ok:boolean}}
   */
  function ik(model, pT, RT, qSeed, maxIter = 40) {
    let q = qSeed.slice();
    let cur = poseError(model, q, pT, RT);
    const h = 1e-4;
    for (let it = 0; it < maxIter && (cur.posErr > 0.02 || cur.rotErr > 2e-4); it++) {
      const J = [[], [], [], [], [], []];
      for (let k = 0; k < 6; k++) {
        const qk = q.slice();
        qk[k] += h;
        const ek = poseError(model, qk, pT, RT).e;
        for (let r = 0; r < 6; r++) J[r][k] = -(ek[r] - cur.e[r]) / h; // d(pose)/dq
      }
      const lambda2 = 25;
      const JtJ = [0, 1, 2, 3, 4, 5].map((i) => [0, 1, 2, 3, 4, 5].map((j) => {
        let s = 0;
        for (let r = 0; r < 6; r++) s += J[r][i] * J[r][j];
        return s + (i === j ? lambda2 : 0);
      }));
      const Jte = [0, 1, 2, 3, 4, 5].map((i) => { let s = 0; for (let r = 0; r < 6; r++) s += J[r][i] * cur.e[r]; return s; });
      let dq = solve6(JtJ, Jte);
      const mx = Math.max(...dq.map(Math.abs));
      if (mx > 0.25) dq = dq.map((v) => (v * 0.25) / mx);
      const qn = q.map((v, i) => v + dq[i]);
      const nxt = poseError(model, qn, pT, RT);
      if (nxt.posErr + nxt.rotErr * ROT_W > cur.posErr + cur.rotErr * ROT_W && it > 3) break;
      q = qn;
      cur = nxt;
    }
    return { q, posErr: cur.posErr, rotErr: cur.rotErr, ok: cur.posErr < 1.0 && cur.rotErr < 0.01 };
  }

  /** Centros das juntas/elos para desenho: base, ombro, cotovelo, punho1..3, flange, TCP. */
  function skeleton(model, q) {
    const { frames, tcp } = fk(model, q);
    return { joints: frames.map(pos), tcp: pos(tcp), toolAxis: [tcp[2], tcp[6], tcp[10]], flangeFrame: frames[6] };
  }

  const api = { DEFAULT_MODEL, SEED_DEG, fk, ik, skeleton, rotZYX, rotvec, pos, rotOf, m3mul };
  root.HCR14Kin = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
