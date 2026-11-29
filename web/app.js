/* HCR-14 Motion Studio — sequência + vista 3D animada + inspetor contextual (JS puro, sem dependências).
 *
 * Regras de segurança da UI:
 * - Nenhum dado de receita/servidor entra em innerHTML: tudo via textContent/createElement
 *   (receitas JSON compartilhadas não executam código numa página que pode armar o robô).
 * - Ícones SVG vêm só de constantes deste arquivo.
 * - Sem estilos inline em atributos (CSP style-src 'self'); só CSSOM mínimo para valores dinâmicos.
 */
(() => {
  "use strict";

  // =====================================================================================
  // Catálogo de formas e ações (paleta CAD de alto contraste WCAG AA >= 5:1 com texto branco, zero violeta/magenta)
  // =====================================================================================
  const PALETTE = ["#0369a1", "#0f766e", "#1d4ed8", "#15803d", "#92400e", "#475569", "#0e7490", "#713f12"];

  const ICONS = {
    line: '<svg viewBox="0 0 24 24" aria-hidden="true"><line x1="4" y1="18" x2="20" y2="6" stroke="currentColor" stroke-width="2"/><circle cx="4" cy="18" r="2.2" fill="currentColor"/><circle cx="20" cy="6" r="2.2" fill="currentColor"/></svg>',
    circle: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="12" r="1.6" fill="currentColor"/></svg>',
    arc: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4.5 17A9 9 0 0 1 19.5 8" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><circle cx="12" cy="17" r="1.6" fill="currentColor"/></svg>',
    ellipse: '<svg viewBox="0 0 24 24" aria-hidden="true"><ellipse cx="12" cy="12" rx="9" ry="5" transform="rotate(-18 12 12)" fill="none" stroke="currentColor" stroke-width="2"/></svg>',
    rectangle: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="6" width="17" height="12" rx="2.5" fill="none" stroke="currentColor" stroke-width="2"/></svg>',
    sine_wave: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2.5 12c2.4-7 4.8-7 7.2 0s4.8 7 7.2 0 2.4-5 4.6-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
    spiral: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 12c0-1.4 1.8-1.8 2.4-.6.9 1.8-1 3.8-3 3.6-2.9-.3-4.4-3.2-3.6-6 1.1-3.6 5.2-5.2 8.6-3.6 3.8 1.7 5.2 6.6 3 10.2" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
    zigzag: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16L4 12h16L4 18h16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round" stroke-linecap="round"/></svg>',
    polyline_spline: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 18C6 6 13 17 21 6" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="3" cy="18" r="2" fill="currentColor"/><circle cx="12" cy="12.5" r="2" fill="currentColor"/><circle cx="21" cy="6" r="2" fill="currentColor"/></svg>',
    seam_3d: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 17L10 9l5 4 5-7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/><circle cx="4" cy="17" r="2" fill="currentColor"/><circle cx="20" cy="6" r="2" fill="currentColor"/></svg>',
    makita: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9h10l3-2v10l-3-2H4z" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/><path d="M18.5 10.5h2.5M18.5 13.5h2.5" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
    wait: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="13" r="7.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="M12 9v4.5l3 2M9.5 3h5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
    move_pose: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v18M3 12h18" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/><circle cx="12" cy="12" r="4.2" fill="none" stroke="currentColor" stroke-width="2"/></svg>',
    move_joints: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 19l5-6 4 2 5-9" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/><circle cx="10" cy="13" r="2" fill="currentColor"/><circle cx="14" cy="15" r="2" fill="currentColor"/></svg>',
    eye: '<svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true"><path d="M1.8 10S5 4.5 10 4.5 18.2 10 18.2 10 15 15.5 10 15.5 1.8 10 1.8 10z" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="10" cy="10" r="2.4" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>',
    eyeOff: '<svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true"><path d="M3 3l14 14M8 5a8.6 8.6 0 0 1 2-.5c5 0 8.2 5.5 8.2 5.5a14 14 0 0 1-2.4 3M5.2 6.6A13.6 13.6 0 0 0 1.8 10S5 15.5 10 15.5a7.6 7.6 0 0 0 3.2-.7" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>',
    dup: '<svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true"><rect x="6.5" y="6.5" width="10" height="10" rx="2" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M13.5 3.5h-8a2 2 0 0 0-2 2v8" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>',
    del: '<svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true"><path d="M5 5l10 10M15 5L5 15" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
    up: '<svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true"><path d="M5 12l5-5 5 5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    down: '<svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true"><path d="M5 8l5 5 5-5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    repeat: '<svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true"><path d="M4 9a6 6 0 0 1 10.5-4M16 11a6 6 0 0 1-10.5 4M14.5 2v3h-3M5.5 18v-3h3" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    play: '<path d="M4 2.5l9 5.5-9 5.5z" fill="currentColor"/>',
    pause: '<path d="M4 2.5h3v11H4zM9 2.5h3v11H9z" fill="currentColor"/>',
  };

  // F: campo numérico (min/max para range; nmin/nmax para validação no <input type="number">)
  const F = (k, l, min = -400, max = 400, step = 1, u = "mm", nmin = null, nmax = null) => ({ k, l, min, max, step, u, nmin, nmax });
  const A = (k, l, min = -180, max = 360, step = 5) => ({ k, l, min, max, step, u: "°", nmin: -360, nmax: 360 });
  const fmt = (v, d = 0) => (Number.isFinite(+v) ? (+v).toFixed(d).replace(/\.0+$/, "") : "–");

  const TYPES = {
    circle: {
      label: "Círculo", desc: "Contorno fechado redondo", geo: true,
      make: () => ({ type: "circle", cx: 0, cy: 0, radius: 40, start_deg: 0, ccw: true }),
      fields: [{ pair: [F("cx", "Centro X"), F("cy", "Centro Y")] }, F("radius", "Raio", 2, 250, 1, "mm", 0.5, 1000)],
      more: [A("start_deg", "Começa no ângulo")],
      chips: ["ccw"],
      moreChips: ["native"],
      summary: (o) => `R ${fmt(o.radius)} mm`,
    },
    rectangle: {
      label: "Retângulo", desc: "Contorno com cantos retos ou arredondados", geo: true,
      make: () => ({ type: "rectangle", cx: 0, cy: 0, width: 120, height: 70, corner_radius: 8, angle_deg: 0 }),
      fields: [
        { pair: [F("cx", "Centro X"), F("cy", "Centro Y")] },
        { pair: [F("width", "Largura", 5, 500, 1, "mm", 1, 1500), F("height", "Altura", 5, 500, 1, "mm", 1, 1500)] },
        F("corner_radius", "Cantos", 0, 80, 1, "mm", 0, 500),
      ],
      more: [A("angle_deg", "Girar", -180, 180, 1)],
      summary: (o) => `${fmt(o.width)} × ${fmt(o.height)} mm`,
    },
    ellipse: {
      label: "Elipse", desc: "Oval com dois semi-eixos", geo: true,
      make: () => ({ type: "ellipse", cx: 0, cy: 0, rx: 70, ry: 35, angle_deg: 0, start_deg: 0, end_deg: 360, ccw: true }),
      fields: [
        { pair: [F("cx", "Centro X"), F("cy", "Centro Y")] },
        { pair: [F("rx", "Meia-larg. a", 2, 250, 1, "mm", 0.5, 1000), F("ry", "Meia-alt. b", 2, 250, 1, "mm", 0.5, 1000)] },
      ],
      more: [A("angle_deg", "Girar", -180, 180, 1), A("start_deg", "Ângulo inicial", 0, 360), A("end_deg", "Ângulo final", 0, 360)],
      chips: ["ccw"],
      summary: (o) => `${fmt(o.rx)} × ${fmt(o.ry)} mm`,
    },
    arc: {
      label: "Arco", desc: "Pedaço de círculo", geo: true,
      make: () => ({ type: "arc", cx: 0, cy: 0, radius: 55, start_deg: 0, end_deg: 120, ccw: true, use_move_arc: false }),
      fields: [
        { pair: [F("cx", "Centro X"), F("cy", "Centro Y")] },
        F("radius", "Raio", 2, 250, 1, "mm", 0.5, 1000),
        { pair: [A("start_deg", "De"), A("end_deg", "Até")] },
      ],
      chips: ["ccw"],
      moreChips: ["native"],
      summary: (o) => `R ${fmt(o.radius)} mm · ${fmt(o.start_deg)}°→${fmt(o.end_deg)}°${o.z_offset_mm ? ` · Z ${fmt(o.z_offset_mm, 1)}` : ""}`,
    },
    line: {
      label: "Reta", desc: "Linha reta entre dois pontos", geo: true,
      make: () => ({ type: "line", x1: -60, y1: 0, x2: 60, y2: 0 }),
      fields: [{ pair: [F("x1", "Início X"), F("y1", "Início Y")] }, { pair: [F("x2", "Fim X"), F("y2", "Fim Y")] }],
      summary: (o) => `${fmt(Math.hypot(o.x2 - o.x1, o.y2 - o.y1))} mm${o.z_offset_mm ? ` · Z ${fmt(o.z_offset_mm, 1)}` : ""}`,
    },
    sine_wave: {
      label: "Onda", desc: "Senoide (cordão ondulado)", geo: true,
      make: () => ({ type: "sine_wave", x0: -70, y0: 0, length: 140, amplitude: 15, cycles: 2, angle_deg: 0, phase_deg: 0 }),
      fields: [
        { pair: [F("x0", "Início X"), F("y0", "Início Y")] },
        F("length", "Comprimento", 10, 500, 2, "mm", 1, 2000),
        { pair: [F("amplitude", "Amplitude", -100, 100, 1, "mm", -500, 500), F("cycles", "Nº ondas", 0.5, 12, 0.5, "", 0.1, 100)] },
      ],
      more: [A("angle_deg", "Girar", -180, 180, 1), A("phase_deg", "Fase", 0, 360, 15)],
      summary: (o) => `${fmt(o.cycles, 1)} ondas · A ${fmt(o.amplitude)} mm`,
    },
    spiral: {
      label: "Espiral", desc: "Do centro para fora", geo: true,
      make: () => ({ type: "spiral", cx: 0, cy: 0, r_start: 8, r_end: 45, turns: 2.5, start_deg: 0, ccw: true }),
      fields: [
        { pair: [F("cx", "Centro X"), F("cy", "Centro Y")] },
        { pair: [F("r_start", "Raio inic.", 0, 200, 1, "mm", 0, 1000), F("r_end", "Raio final", 1, 250, 1, "mm", 0.5, 1000)] },
        F("turns", "Voltas", 0.5, 10, 0.25, "", 0.1, 50),
      ],
      more: [A("start_deg", "Começa no ângulo")],
      chips: ["ccw"],
      summary: (o) => `${fmt(o.turns, 2)} voltas · R${fmt(o.r_end)}`,
    },
    zigzag: {
      label: "Zigue-zague", desc: "Preenche uma área em passadas", geo: true,
      make: () => ({ type: "zigzag", x0: -60, y0: -30, width: 120, height: 60, pitch: 15, angle_deg: 0 }),
      fields: [
        { pair: [F("x0", "Canto X"), F("y0", "Canto Y")] },
        { pair: [F("width", "Largura", 5, 500, 1, "mm", 1, 1500), F("height", "Altura", 5, 500, 1, "mm", 1, 1500)] },
        F("pitch", "Passo", 2, 80, 1, "mm", 0.5, 500),
      ],
      more: [A("angle_deg", "Girar", -180, 180, 1)],
      summary: (o) => `${fmt(o.width)} × ${fmt(o.height)} mm`,
    },
    polyline_spline: {
      label: "Caminho livre", desc: "Pontos ligados (curva suave ou reta)", geo: true,
      make: () => ({ type: "polyline_spline", points: [[-70, -20], [-25, 30], [25, -25], [70, 20]], smooth: true, closed: false }),
      fields: [],
      chips: ["smooth", "closed"],
      summary: (o) => `${(o.points || []).length} pts`,
    },
    seam_3d: {
      label: "Junta 3D (CAM)", desc: "Trajetória extraída de CAD ou Visão", geo: true,
      make: () => ({ type: "seam_3d", points: [[-40, 0, 0], [40, 0, 0]], reversed: false, trim_start_mm: 0, trim_end_mm: 0, z_standoff_mm: 0 }),
      fields: [
        F("z_standoff_mm", "Folga Z (standoff)", -10, 50, 0.5, "mm", -50, 100),
        { pair: [F("trim_start_mm", "Recuo início", 0, 40, 0.5, "mm", 0, 200), F("trim_end_mm", "Recuo fim", 0, 40, 0.5, "mm", 0, 200)] },
      ],
      chips: ["reversed"],
      summary: (o) => {
        const n = (o.points || []).length;
        const tag = o.source === "vision_image" ? "Visão" : (o.seam_type === "interface_butt" ? "Topo" : o.seam_type === "interface_fillet" ? "Filete" : o.seam_type === "concave_groove" ? "Canal" : "CAD");
        return `${tag} · ${n} pts${o.reversed ? " · ↺" : ""}`;
      },
    },
    makita: {
      label: "Pistola", desc: "Liga/desliga a Makita manualmente",
      // pin omitido: herda process.makita_pin definido em Configuração
      make: () => ({ type: "makita", state: true, wait_s: 0.25 }),
      fields: [F("wait_s", "Esperar depois", 0, 5, 0.05, "s", 0, 30)],
      chips: ["state"],
      summary: (o) => `${o.state ? "LIGAR" : "DESLIGAR"} pistola${o.wait_s > 0 ? ` · ${fmt(o.wait_s, 2)} s` : ""}`,
    },
    wait: {
      label: "Pausa", desc: "Esperar alguns segundos",
      make: () => ({ type: "wait", seconds: 0.5 }),
      fields: [F("seconds", "Segundos", 0, 10, 0.1, "s", 0, 60)],
      summary: (o) => `Esperar ${fmt(o.seconds, 1)} s`,
    },
    move_pose: {
      label: "Ir para ponto", desc: "Move o bico até um ponto",
      make: () => ({ type: "move_pose", in_base: false, pose: { x: 0, y: 0, z: 60 } }),
      fields: [],
      summary: (o) => {
        const p = o.pose || {};
        return `(${fmt(p.x)}, ${fmt(p.y)}, ${fmt(p.z)}) mm ${o.in_base ? "Base" : "plano"}`;
      },
    },
    move_joints: {
      label: "Juntas", desc: "Postura por ângulos de junta (avançado)",
      make: () => ({ type: "move_joints", joints: [0, -90, 90, -90, 90, 0], vel_pct: 20, acc_pct: 20 }),
      fields: [],
      summary: (o) => `J = [${(o.joints || []).map((j) => fmt(j)).join(", ")}]°`,
    },
  };
  const SHAPE_ORDER = ["circle", "rectangle", "ellipse", "arc", "line", "sine_wave", "spiral", "zigzag", "polyline_spline"];
  const ACTION_ORDER = ["makita", "wait", "move_pose", "move_joints"];

  // Exemplos prontos (dados locais, nada vem do servidor)
  const EXAMPLES = [
    {
      title: "Duas formas em sequência", sub: "Círculo e depois retângulo",
      recipe: { name: "Duas formas em sequência", objects: [
        { type: "circle", name: "Círculo", cx: -70, cy: 0, radius: 35, start_deg: 0, ccw: true },
        { type: "rectangle", name: "Retângulo", cx: 60, cy: 0, width: 90, height: 60, corner_radius: 8, angle_deg: 0 },
      ] },
    },
    {
      title: "Fileira de 4 círculos", sub: "1 forma repetida 4× a cada 45 mm",
      recipe: { name: "Fileira de círculos", objects: [
        { type: "circle", name: "Círculo", cx: -70, cy: 0, radius: 18, start_deg: 0, ccw: true, repeat: { count: 4, dx: 45, dy: 0, dz: 0, rot_deg: 0 } },
      ] },
    },
    {
      title: "Contorno em 3 camadas", sub: "Retângulo + elipse, sequência ×3 subindo 2 mm",
      recipe: { name: "Contorno em camadas", loop: { count: 3, dx: 0, dy: 0, dz: 2 }, objects: [
        { type: "rectangle", name: "Borda", cx: 0, cy: 0, width: 140, height: 80, corner_radius: 10, angle_deg: 0 },
        { type: "ellipse", name: "Miolo", cx: 0, cy: 0, rx: 40, ry: 20, angle_deg: 0, start_deg: 0, end_deg: 360, ccw: true },
      ] },
    },
    {
      title: "Padrão polar", sub: "Arco girado 6× em torno do centro",
      recipe: { name: "Padrão polar", objects: [
        { type: "arc", name: "Pétala", cx: 0, cy: 0, radius: 60, start_deg: -15, end_deg: 15, ccw: true, repeat: { count: 6, dx: 0, dy: 0, dz: 0, rot_deg: 60 } },
      ] },
    },
    {
      title: "Junta ondulada com selante", sub: "Onda com depósito contínuo de selante",
      recipe: { name: "Junta ondulada", process: { use_makita: true }, objects: [
        { type: "sine_wave", name: "Junta", x0: -80, y0: 0, length: 160, amplitude: 12, cycles: 3, angle_deg: 0, phase_deg: 0 },
      ] },
    },
  ];

  // Especificações oficiais das 6 juntas do Hanwha HCR-14 (Manual do Fabricante)
  const HCR14_JOINT_SPECS = [
    { id: "J1", name: "Base",     min: -360, max: 360, maxVel: 155 },
    { id: "J2", name: "Ombro",    min: -360, max: 360, maxVel: 155 },
    { id: "J3", name: "Cotovelo", min: -165, max: 165, maxVel: 230 },
    { id: "J4", name: "Punho 1",  min: -360, max: 360, maxVel: 270 },
    { id: "J5", name: "Punho 2",  min: -360, max: 360, maxVel: 270 },
    { id: "J6", name: "Flange",   min: -360, max: 360, maxVel: 270 },
  ];

  const DEFAULT_FRAME = { mode: "local_2d", x: 350.0, y: 0.0, z: -13.7, rx: 0.0, ry: 0.0, rz: 0.0, tcp_rx: 180.0, tcp_ry: 0.0, tcp_rz: 0.0, rotate_tcp_with_frame: false };
  const DEFAULT_PROCESS = {
    vel_mm_s: 35.0, acc_mm_s2: 200.0, approach_vel_mm_s: 80.0, approach_acc_mm_s2: 300.0, chord_tol_mm: 0.25,
    blend_mm: null, auto_approach_exit: true, approach_z_mm: 50.0, exit_z_mm: 50.0, use_makita: false,
    makita_pin: 0, pre_press_s: 0.25, cutoff_pct: 100.0,
  };

  // =====================================================================================
  // Estado
  // =====================================================================================
  const $ = (id) => document.getElementById(id);
  let idCounter = 1;
  let fieldUid = 1;
  const newId = () => `o${Date.now().toString(36)}${(idCounter++).toString(36)}`;

  const state = {
    token: (() => { try { return sessionStorage.getItem("hcr14_token") || ""; } catch { return ""; } })(),
    recipe: null,
    selectedId: null,
    compiled: null,
    compileError: null,
    status: null,
    history: [],
    histIdx: -1,
    snap: true,
    showAxes: true,
    showPoints: false,
    inspectorTab: "props", // "props" | "points"
    leftCollapsed: false,
    inspectorCollapsed: false,
    leftW: null,
    rightW: null,
    moreOpenIds: new Set(),
    cfgTab: "frame",       // "frame" | "tool" | "speed" | "bridge" | "json"
    rtDirty: false,
    drawing: null,         // true enquanto modo desenho está ativo
    drawStrokes: [],       // [{ points: [[x,y], ...], closed: false, freehand: false, finished: false }]
    drawRestore: null,     // { view, robotVisible } ao entrar no modo desenho
    cam: { tx: 350, ty: 0, tz: -13.7, yaw: -55, pitch: 32, dist: 1400, fov: 20 },
    view: "3d",
    hover: null,
    hoverPartIds: new Set(),
    drag: null,
    sim: { playing: false, t: 0, keys: [], total: 0, lastTs: 0, watched: false },
    tcpTrail: [],
    hlPoint: null,
    runningObjId: null,
    robotVisible: true,
    showJoints: false,
    palTab: "presets",     // "presets" | "shapes" | "actions"
    presetKind: "line",    // "line" | "arc"
    savedPlanes: [],
    activePlaneSlug: "__base__",
    plane3pt: { o: null, x: null, y: null },
    waitCustomOpen: false,
    waitUsingCustom: false,
    telemetryLog: [],
    telemetryT0: null,
    telemetryRecording: true,
    telemetryMetric: "temp",
    kin: { track: null, rig: null, liveQ: null, modelErr: null },
    leftTab: "seq",        // "cam" | "seq"
    mode: "manual",        // "manual" | "cad" | "vision" | "profilometer" (modo global de trabalho)
    camSource: "cad",      // "cad" | "vision" | "profilometer"
    showCandidates: true,
    showTravel: false,
    dismissedSeamIds: new Set(),
    scene: null,           // { id, source, title, parts, partState, bounds, transform, candidateSeams, image_data_url, plate_bounds_local, calibration, fiducial }
    lastVisionImgB64: null,
    fiducialConfig: null,
    lastFiducialDelta: null,
  };

  function normalizeRecipe(r) {
    const out = JSON.parse(JSON.stringify(r || {}));
    out.name = String(out.name || "Ensaio");
    out.frame = { ...DEFAULT_FRAME, ...(out.frame || {}) };
    out.process = { ...DEFAULT_PROCESS, ...(out.process || {}) };
    out.loop = { count: 1, dx: 0, dy: 0, dz: 0, ...(out.loop || {}) };
    const raw = Array.isArray(out.objects) ? out.objects : [];
    raw.forEach((o) => {
      if (o && (o.type === "spline" || o.type === "polyline")) { o.smooth = o.type === "spline" ? o.smooth !== false : !!o.smooth; o.type = "polyline_spline"; }
    });
    out.objects = raw.filter((o) => o && typeof o === "object" && TYPES[String(o.type)]);
    out.objects.forEach((o) => {
      if (typeof o.id !== "string" || !/^[\w-]{1,40}$/.test(o.id)) o.id = newId();
      if (typeof o.name !== "string" || !o.name.trim()) o.name = TYPES[o.type].label;
      o.name = o.name.slice(0, 60);
    });
    const seen = new Set();
    out.objects.forEach((o) => { if (seen.has(o.id)) o.id = newId(); seen.add(o.id); });
    return out;
  }

  // =====================================================================================
  // API (com timeout opcional via AbortController)
  // =====================================================================================
  async function api(method, path, body = null, { timeoutMs = 0 } = {}) {
    const headers = {};
    if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
    if (body !== null) headers["Content-Type"] = "application/json";
    const ctrl = timeoutMs > 0 ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
    let resp;
    try {
      resp = await fetch(path, {
        method, headers, credentials: "same-origin",
        body: body !== null ? JSON.stringify(body) : undefined,
        signal: ctrl ? ctrl.signal : undefined,
      });
    } finally {
      if (timer) clearTimeout(timer);
    }
    if (resp.status === 401) {
      $("auth-modal").hidden = false;
      setTimeout(() => $("auth-token-input").focus(), 30);
      throw new Error("Autenticação necessária.");
    }
    let data;
    try { data = await resp.json(); } catch { throw new Error(`HTTP ${resp.status}`); }
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  }

  function toast(msg, isErr = false, ms = 3200) {
    const elT = $("toast");
    elT.textContent = msg;
    elT.className = "toast" + (isErr ? " err" : "");
    elT.hidden = false;
    clearTimeout(elT._t);
    elT._t = setTimeout(() => { elT.hidden = true; }, ms);
  }

  // DOM helper seguro (texto sempre via textContent; botões default type="button")
  function el(tag, opts = {}, children = []) {
    const e = document.createElement(tag);
    if (tag === "button" && (!opts.attrs || !("type" in opts.attrs))) e.type = "button";
    if (opts.cls) e.className = opts.cls;
    if (opts.text !== undefined) e.textContent = opts.text;
    if (opts.title) e.title = opts.title;
    if (opts.attrs) for (const [k, v] of Object.entries(opts.attrs)) e.setAttribute(k, v);
    if (opts.on) for (const [k, v] of Object.entries(opts.on)) e.addEventListener(k, v);
    for (const c of children) if (c) e.appendChild(c);
    return e;
  }
  function icon(name, cls = "") {
    const s = document.createElement("span");
    s.className = cls;
    s.innerHTML = ICONS[name] || ""; // constante local, nunca dado externo
    return s;
  }

  // =====================================================================================
  // Histórico (desfazer / refazer)
  // =====================================================================================
  let histTimer = null;
  function pushHistoryNow() {
    const snap = JSON.stringify(state.recipe);
    if (state.history[state.histIdx] === snap) return;
    state.history = state.history.slice(0, state.histIdx + 1);
    state.history.push(snap);
    if (state.history.length > 120) state.history.shift();
    state.histIdx = state.history.length - 1;
    updateUndoButtons();
  }
  function resetSimWatched() {
    state.sim.watched = false;
    $("btn-sim").classList.remove("done");
  }
  function changed({ rerender = false, immediate = false } = {}) {
    clearTimeout(histTimer);
    histTimer = setTimeout(pushHistoryNow, 350);
    resetSimWatched();
    if (rerender) {
      renderSequence();
      renderInspector();
    } else {
      refreshCardSummaries();
    }
    syncJsonEditorIfOpen();
    scheduleCompile(immediate);
    if ($("recipe-name") && document.activeElement !== $("recipe-name")) $("recipe-name").value = state.recipe.name;
  }
  function undo() {
    pushHistoryNow();
    if (state.histIdx <= 0) return;
    state.histIdx -= 1;
    restoreHistory();
  }
  function redo() {
    if (state.histIdx >= state.history.length - 1) return;
    state.histIdx += 1;
    restoreHistory();
  }
  function restoreHistory() {
    state.recipe = normalizeRecipe(JSON.parse(state.history[state.histIdx]));
    if (!state.recipe.objects.some((o) => o.id === state.selectedId)) state.selectedId = null;
    resetSimWatched();
    syncAllFromState();
    renderCamPanel();
    scheduleCompile(true);
    updateUndoButtons();
  }
  function updateUndoButtons() {
    $("btn-undo").disabled = state.histIdx <= 0;
    $("btn-redo").disabled = state.histIdx >= state.history.length - 1;
  }

  // =====================================================================================
  // Frame de trabalho (espelho de geometry.WorkFrame)
  // =====================================================================================
  function rotZYX(rx, ry, rz) {
    const [a, b, c] = [rx, ry, rz].map((d) => (d * Math.PI) / 180);
    const cx = Math.cos(a), sx = Math.sin(a), cy = Math.cos(b), sy = Math.sin(b), cz = Math.cos(c), sz = Math.sin(c);
    return [
      [cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx],
      [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx],
      [-sy, cy * sx, cy * cx],
    ];
  }
  function frameJS() {
    const f = state.recipe.frame;
    const mode = f.mode;
    const R = mode === "plane_6d" ? rotZYX(+f.rx || 0, +f.ry || 0, +f.rz || 0)
      : mode === "local_2d" ? rotZYX(0, 0, +f.rz || 0) : [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
    const o = [mode === "base" ? 0 : +f.x || 0, mode === "base" ? 0 : +f.y || 0, +f.z || 0];
    return {
      mode, R, o,
      toBase(x, y, z = 0) {
        if (mode === "base") return [x, y, o[2] + z];
        return [o[0] + R[0][0] * x + R[0][1] * y + R[0][2] * z, o[1] + R[1][0] * x + R[1][1] * y + R[1][2] * z, o[2] + R[2][0] * x + R[2][1] * y + R[2][2] * z];
      },
      toLocal(b) {
        if (mode === "base") return [b[0], b[1], b[2] - o[2]];
        const d = [b[0] - o[0], b[1] - o[1], b[2] - o[2]];
        return [R[0][0] * d[0] + R[1][0] * d[1] + R[2][0] * d[2], R[0][1] * d[0] + R[1][1] * d[1] + R[2][1] * d[2], R[0][2] * d[0] + R[1][2] * d[1] + R[2][2] * d[2]];
      },
      normal() { return mode === "base" ? [0, 0, 1] : [R[0][2], R[1][2], R[2][2]]; },
    };
  }

  // =====================================================================================
  // Câmera 3D (órbita, Z para cima) e projeção perspectiva
  // =====================================================================================
  const canvas = $("view3d");
  const ctx = canvas.getContext("2d");
  const glCanvas = $("view3d-gl");
  const meshGL = (window.HCR14MeshGL && glCanvas) ? window.HCR14MeshGL.createRenderer(glCanvas) : null;
  window.requestRenderExternal = () => requestRender();
  const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
  const mul = (a, s) => [a[0] * s, a[1] * s, a[2] * s];
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const norm = (a) => { const l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };

  let camBasis = null;
  function updateCamera() {
    const c = state.cam;
    const yaw = (c.yaw * Math.PI) / 180, pitch = (Math.max(-89.5, Math.min(89.5, c.pitch)) * Math.PI) / 180;
    const T = [c.tx, c.ty, c.tz];
    const eye = add(T, mul([Math.cos(pitch) * Math.cos(yaw), Math.cos(pitch) * Math.sin(yaw), Math.sin(pitch)], c.dist));
    const f = norm(sub(T, eye));
    const r = norm(cross(f, [0, 0, 1]));
    const u = cross(r, f);
    const W = canvas.clientWidth, H = canvas.clientHeight;
    const focal = (H / 2) / Math.tan(((c.fov * Math.PI) / 180) / 2);
    camBasis = { eye, f, r, u, W, H, focal };
  }
  function project(p) {
    const b = camBasis;
    if (!b || !b.W || !b.H) return null;
    const d = sub(p, b.eye);
    const zc = dot(d, b.f);
    if (zc < 1) return null;
    return [b.W / 2 + (b.focal * dot(d, b.r)) / zc, b.H / 2 - (b.focal * dot(d, b.u)) / zc, zc];
  }
  function screenRay(sx, sy) {
    const b = camBasis;
    const dir = norm(add(b.f, add(mul(b.r, (sx - b.W / 2) / b.focal), mul(b.u, (b.H / 2 - sy) / b.focal))));
    return { o: b.eye, d: dir };
  }
  function pickLocal(sx, sy, zLocal = 0) {
    const fr = frameJS();
    const ray = screenRay(sx, sy);
    const n = fr.normal();
    const p0 = fr.toBase(0, 0, zLocal);
    const den = dot(ray.d, n);
    if (Math.abs(den) < 1e-6) return null;
    const t = dot(sub(p0, ray.o), n) / den;
    if (t < 0) return null;
    const l = fr.toLocal(add(ray.o, mul(ray.d, t)));
    return [l[0], l[1]];
  }

  function resizeCanvas(sync = false) {
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(0, Math.round(canvas.clientWidth * dpr));
    const h = Math.max(0, Math.round(canvas.clientHeight * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    if (meshGL && meshGL.isReady()) meshGL.resize(w, h);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (sync) render();
    else requestRender();
  }

  function setView(v) {
    state.view = v;
    ["3d", "top", "side"].forEach((k) => {
      const b = $(`v-${k}`);
      b.classList.toggle("active", k === v);
      b.setAttribute("aria-pressed", String(k === v));
    });
    if (v === "top") { state.cam.pitch = 89.5; state.cam.yaw = -90; }
    else if (v === "side") { state.cam.pitch = 3; state.cam.yaw = -90; }
    else { state.cam.pitch = 32; state.cam.yaw = -55; }
    fitView(true);
  }

  function contentBounds() {
    const { R, origin, fwd, side, k, halfD, halfW } = cellFrameBasis();
    const pts = [];
    if (state.drawing) {
      // No modo desenho, centraliza exclusivamente na area util do tampo da Bancada de Selagem
      for (const sx of [-halfD, halfD]) {
        for (const sy of [-halfW, halfW]) {
          pts.push(add(add(origin, mul(fwd, sx)), mul(side, sy)));
        }
      }
      const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
      for (const p of pts) for (let i = 0; i < 3; i++) { lo[i] = Math.min(lo[i], p[i]); hi[i] = Math.max(hi[i], p[i]); }
      return { lo, hi };
    }
    for (const s of state.compiled?.segments || []) for (const p of s.points_base) pts.push(p);
    if (state.scene && state.scene.bounds) {
      const fr = frameJS();
      const b = state.scene.bounds;
      for (const x of [b.min[0], b.max[0]]) for (const y of [b.min[1], b.max[1]]) for (const z of [b.min[2], b.max[2]]) {
        pts.push(fr.toBase(x, y, z));
      }
    }
    if (!pts.length) {
      const fr = frameJS();
      pts.push(fr.toBase(-120, -80, 0), fr.toBase(120, 80, 0));
    }
    for (const sx of [-halfD, halfD]) {
      for (const sy of [-halfW * 0.85, halfW * 0.85]) {
        const c = add(add(origin, mul(fwd, sx)), mul(side, sy));
        pts.push(c);
        if (robotOn()) pts.push([c[0], c[1], c[2] - 580 * k]);
      }
    }
    if (robotOn()) {
      pts.push(R.B, [R.B[0], R.B[1], R.B[2] + 0.62 * R.reach], [R.B[0], R.B[1], R.B[2] - 780 * k]);
    }
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    for (const p of pts) for (let i = 0; i < 3; i++) { lo[i] = Math.min(lo[i], p[i]); hi[i] = Math.max(hi[i], p[i]); }
    return { lo, hi };
  }
  function fitView(redraw = true) {
    const { lo, hi } = contentBounds();
    const c = state.cam;
    c.tx = (lo[0] + hi[0]) / 2; c.ty = (lo[1] + hi[1]) / 2; c.tz = (lo[2] + hi[2]) / 2;
    const ext = Math.max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2], 80);
    c.dist = ext / Math.tan(((c.fov * Math.PI) / 180) / 2);
    const corners = [];
    for (const x of [lo[0], hi[0]]) for (const y of [lo[1], hi[1]]) for (const z of [lo[2], hi[2]]) corners.push([x, y, z]);
    for (let it = 0; it < 12; it++) {
      updateCamera();
      const { W, H } = camBasis;
      if (!W || !H) break;
      let m = 0;
      for (const k of corners) {
        const sp = project(k);
        if (!sp) { m = 2; break; }
        m = Math.max(m, Math.abs(sp[0] - W / 2) / (W / 2), Math.abs(sp[1] - H / 2) / (H / 2));
      }
      const f = m / 0.82;
      if (Math.abs(f - 1) < 0.02) break;
      c.dist = Math.max(80, Math.min(20000, c.dist * f));
    }
    if (redraw) requestRender();
  }

  // =====================================================================================
  // Alças de edição (arrastar no plano)
  // =====================================================================================
  const rad = (d) => (d * Math.PI) / 180;
  const deg = (r) => (r * 180) / Math.PI;
  const rot = (x, y, a) => [x * Math.cos(rad(a)) - y * Math.sin(rad(a)), x * Math.sin(rad(a)) + y * Math.cos(rad(a))];

  function moveObject(o, dx, dy) {
    if ("cx" in o) { o.cx += dx; o.cy += dy; }
    else if ("x0" in o) { o.x0 += dx; o.y0 += dy; }
    else if (o.type === "line") { o.x1 += dx; o.y1 += dy; o.x2 += dx; o.y2 += dy; }
    else if (o.points) o.points = o.points.map((p) => [p[0] + dx, p[1] + dy]);
    else if (o.type === "move_pose" && !o.in_base) { o.pose.x += dx; o.pose.y += dy; }
  }

  function objectCenterLocal(o) {
    if ("cx" in o) return [o.cx, o.cy];
    if ("x0" in o) return [o.x0, o.y0];
    if (o.type === "line") return [(o.x1 + o.x2) / 2, (o.y1 + o.y2) / 2];
    if (o.points && o.points.length) {
      const sx = o.points.reduce((a, p) => a + p[0], 0) / o.points.length;
      const sy = o.points.reduce((a, p) => a + p[1], 0) / o.points.length;
      return [sx, sy];
    }
    if (o.type === "move_pose" && o.pose) return [o.pose.x, o.pose.y];
    return [0, 0];
  }

  function handlesFor(o) {
    const H = [];
    const center = (x, y, label = "Mover") => H.push({ id: "c", p: [x, y], move: true, label });
    switch (o.type) {
      case "line":
        H.push({ id: "p1", p: [o.x1, o.y1], label: "Início", set: (ob, x, y, L) => { ob.x1 = L(x); ob.y1 = L(y); } });
        H.push({ id: "p2", p: [o.x2, o.y2], label: `Fim · ${fmt(Math.hypot(o.x2 - o.x1, o.y2 - o.y1))} mm`, set: (ob, x, y, L) => { ob.x2 = L(x); ob.y2 = L(y); } });
        break;
      case "circle": {
        center(o.cx, o.cy);
        const [hx, hy] = rot(o.radius, 0, o.start_deg || 0);
        H.push({ id: "r", p: [o.cx + hx, o.cy + hy], label: `R ${fmt(o.radius)} mm`, set: (ob, x, y, L) => { ob.radius = Math.max(1, L(Math.hypot(x - ob.cx, y - ob.cy))); } });
        break;
      }
      case "arc": {
        center(o.cx, o.cy);
        const [sx, sy] = rot(o.radius, 0, o.start_deg);
        const [ex, ey] = rot(o.radius, 0, o.end_deg);
        H.push({ id: "s", p: [o.cx + sx, o.cy + sy], label: `de ${fmt(o.start_deg)}° · R ${fmt(o.radius)}`, set: (ob, x, y, L, Ag) => { ob.start_deg = Ag(deg(Math.atan2(y - ob.cy, x - ob.cx))); ob.radius = Math.max(1, L(Math.hypot(x - ob.cx, y - ob.cy))); } });
        H.push({ id: "e", p: [o.cx + ex, o.cy + ey], label: `até ${fmt(o.end_deg)}°`, set: (ob, x, y, L, Ag) => { ob.end_deg = Ag(deg(Math.atan2(y - ob.cy, x - ob.cx))); } });
        break;
      }
      case "ellipse": {
        center(o.cx, o.cy);
        const [ax, ay] = rot(o.rx, 0, o.angle_deg || 0);
        const [bx, by] = rot(0, o.ry, o.angle_deg || 0);
        H.push({ id: "a", p: [o.cx + ax, o.cy + ay], label: `a ${fmt(o.rx)} · ${fmt(o.angle_deg)}°`, set: (ob, x, y, L, Ag) => { ob.rx = Math.max(1, L(Math.hypot(x - ob.cx, y - ob.cy))); ob.angle_deg = Ag(deg(Math.atan2(y - ob.cy, x - ob.cx))); } });
        H.push({ id: "b", p: [o.cx + bx, o.cy + by], label: `b ${fmt(o.ry)}`, set: (ob, x, y, L) => { const a = rad(ob.angle_deg || 0); ob.ry = Math.max(1, L(Math.abs(-(x - ob.cx) * Math.sin(a) + (y - ob.cy) * Math.cos(a)))); } });
        break;
      }
      case "rectangle": {
        center(o.cx, o.cy);
        const [kx, ky] = rot(o.width / 2, o.height / 2, o.angle_deg || 0);
        const [qx, qy] = rot(0, o.height / 2 + 22, o.angle_deg || 0);
        H.push({ id: "k", p: [o.cx + kx, o.cy + ky], label: `${fmt(o.width)} × ${fmt(o.height)}`, set: (ob, x, y, L) => { const [u, v] = rot(x - ob.cx, y - ob.cy, -(ob.angle_deg || 0)); ob.width = Math.max(5, L(2 * Math.abs(u))); ob.height = Math.max(5, L(2 * Math.abs(v))); ob.corner_radius = Math.min(ob.corner_radius || 0, 0.5 * Math.min(ob.width, ob.height) - 0.5); } });
        H.push({ id: "q", p: [o.cx + qx, o.cy + qy], label: `girar ${fmt(o.angle_deg)}°`, rot: true, set: (ob, x, y, L, Ag) => { ob.angle_deg = Ag(deg(Math.atan2(y - ob.cy, x - ob.cx)) - 90); } });
        break;
      }
      case "sine_wave": {
        center(o.x0, o.y0, "Início");
        const [ex, ey] = rot(o.length, 0, o.angle_deg || 0);
        const crest = o.length / (4 * Math.max(0.25, o.cycles || 1));
        const [ax, ay] = rot(crest, o.amplitude, o.angle_deg || 0);
        H.push({ id: "e", p: [o.x0 + ex, o.y0 + ey], label: `${fmt(o.length)} mm · ${fmt(o.angle_deg)}°`, set: (ob, x, y, L, Ag) => { ob.length = Math.max(5, L(Math.hypot(x - ob.x0, y - ob.y0))); ob.angle_deg = Ag(deg(Math.atan2(y - ob.y0, x - ob.x0))); } });
        H.push({ id: "a", p: [o.x0 + ax, o.y0 + ay], label: `altura ${fmt(o.amplitude)}`, set: (ob, x, y, L) => { const [, v] = rot(x - ob.x0, y - ob.y0, -(ob.angle_deg || 0)); ob.amplitude = L(v); } });
        break;
      }
      case "spiral": {
        center(o.cx, o.cy);
        const th = (o.start_deg || 0) + (o.ccw === false ? -1 : 1) * 360 * (o.turns || 1);
        const [rx, ry] = rot(o.r_end, 0, th);
        H.push({ id: "r", p: [o.cx + rx, o.cy + ry], label: `R final ${fmt(o.r_end)}`, set: (ob, x, y, L) => { ob.r_end = Math.max(1, L(Math.hypot(x - ob.cx, y - ob.cy))); } });
        break;
      }
      case "zigzag": {
        center(o.x0, o.y0, "Canto");
        const [kx, ky] = rot(o.width, o.height, o.angle_deg || 0);
        H.push({ id: "k", p: [o.x0 + kx, o.y0 + ky], label: `${fmt(o.width)} × ${fmt(o.height)}`, set: (ob, x, y, L) => { const [u, v] = rot(x - ob.x0, y - ob.y0, -(ob.angle_deg || 0)); ob.width = Math.max(5, L(u)); ob.height = Math.max(5, L(v)); } });
        break;
      }
      case "polyline_spline": {
        const [cx, cy] = objectCenterLocal(o);
        center(cx, cy, "Mover");
        break;
      }
      case "move_pose":
        if (!o.in_base) H.push({ id: "p", p: [o.pose.x, o.pose.y], label: `Z ${fmt(o.pose.z)}`, set: (ob, x, y, L) => { ob.pose.x = L(x); ob.pose.y = L(y); } });
        break;
      default:
    }
    return H;
  }

  // =====================================================================================
  // Compilação (servidor) com debounce
  // =====================================================================================
  let compileTimer = null;
  let compileSeq = 0;
  function scheduleCompile(immediate = false) {
    clearTimeout(compileTimer);
    compileTimer = setTimeout(compileNow, immediate ? 0 : 110);
  }
  let lastCompiledKey = "";
  async function compileNow(force = false) {
    clearTimeout(compileTimer);
    const key = JSON.stringify(state.recipe);
    if (!force && key === lastCompiledKey && state.compiled) return;
    lastCompiledKey = key;
    const my = ++compileSeq;
    try {
      const res = await api("POST", "/geometry/compile", { recipe: state.recipe });
      if (my !== compileSeq) return;
      state.compiled = res;
      state.compileError = null;
      if (res.safety_limits) applySafetyLimits(res.safety_limits);
    } catch (err) {
      if (my !== compileSeq) return;
      state.compileError = err.message;
    }
    rebuildTimeline();
    updateMetrics();
    refreshCardSummaries();
    renderPointsPanel();
    requestRender();
  }

  function applySafetyLimits(L) {
    if (!L) return;
    if (Number.isFinite(L.max_linear_vel_mm_s)) {
      $("p-vel").max = String(L.max_linear_vel_mm_s);
      $("p-appr-vel").max = String(L.max_linear_vel_mm_s);
    }
    if (Number.isFinite(L.max_linear_acc_mm_s2)) {
      $("p-acc").max = String(L.max_linear_acc_mm_s2);
      // Garante approach_acc_mm_s2 <= max_linear_acc_mm_s2 para não falhar validação sem campo dedicado
      if (state.recipe?.process && state.recipe.process.approach_acc_mm_s2 > L.max_linear_acc_mm_s2) {
        state.recipe.process.approach_acc_mm_s2 = L.max_linear_acc_mm_s2;
      }
    }
    if (Number.isFinite(L.max_wait_s)) {
      $("p-prepress").max = String(Math.max(1000, L.max_wait_s));
    }
    const pins = Array.isArray(L.allowed_do_pins) ? L.allowed_do_pins : null;
    if (pins && pins.length) {
      $("p-pin").min = String(Math.min(...pins));
      $("p-pin").max = String(Math.max(...pins));
      updatePinHint(pins);
    }
  }

  function updatePinHint(pins = null) {
    const allowed = pins || state.status?.safety_limits?.allowed_do_pins || state.compiled?.safety_limits?.allowed_do_pins;
    const elH = $("p-pin-hint");
    if (!elH) return;
    if (!Array.isArray(allowed) || !allowed.length) {
      elH.textContent = "";
      elH.className = "hint";
      return;
    }
    const cur = parseInt($("p-pin").value, 10);
    const ok = allowed.includes(cur);
    elH.textContent = ok
      ? `Pinos DO liberados pela segurança: ${allowed.join(", ")}.`
      : `⚠ Pino DO ${Number.isFinite(cur) ? cur : "?"} bloqueado. Pinos liberados: ${allowed.join(", ")}.`;
    elH.className = ok ? "hint" : "hint warn";
  }

  // =====================================================================================
  // Sequência (painel esquerdo) + Inspetor Contextual (painel direito)
  // =====================================================================================
  const objIndex = (id) => state.recipe.objects.findIndex((o) => o.id === id);
  const objColor = (id) => PALETTE[Math.max(0, objIndex(id)) % PALETTE.length];
  const selected = () => state.recipe.objects.find((o) => o.id === state.selectedId) || null;
  const isGeo = (o) => !!(o && TYPES[o.type] && TYPES[o.type].geo);
  const makitaFor = (o) => (o.use_makita === undefined || o.use_makita === null ? !!state.recipe.process.use_makita : !!o.use_makita);

  function renderSequence() {
    const list = $("seq-list");
    list.replaceChildren();
    const objs = state.recipe.objects;
    const seqBadge = $("ltab-seq-badge");
    if (seqBadge) {
      seqBadge.textContent = String(objs.length);
      seqBadge.hidden = objs.length === 0;
    }
    if (!objs.length && state.mode !== "manual") {
      const m = MODES[state.mode];
      const go = el("button", { cls: "chip", text: state.scene ? `Escolher juntas na aba ${m.tab}` : `Carregar ${m.tab.toLowerCase()}`, on: { click: () => setLeftTab("cam") } });
      list.appendChild(el("div", { cls: "empty" }, [
        el("strong", { text: state.scene ? "Nenhuma junta na sequência" : "Sequência vazia" }),
        el("span", { text: state.scene ? "Marque as juntas que o robô deve selar; elas aparecem aqui na ordem de execução." : `Comece carregando ${m.noun}.` }),
        el("div", { cls: "ex-row" }, [go]),
      ]));
      return;
    }
    if (!objs.length) {
      const exRow = el("div", { cls: "ex-row" }, EXAMPLES.slice(0, 3).map((ex) => el("button", { cls: "chip", text: ex.title, on: { click: () => loadRecipe(ex.recipe, true) } })));
      list.appendChild(el("div", { cls: "empty" }, [
        el("strong", { text: "Comece adicionando uma forma" }),
        el("span", { text: "Use o botão abaixo, desenhe no plano ou abra um exemplo:" }),
        exRow,
      ]));
      return;
    }
    objs.forEach((o, i) => list.appendChild(buildCard(o, i)));
  }

  function buildCard(o, i) {
    const spec = TYPES[o.type];
    const isSel = o.id === state.selectedId;
    const card = el("div", { cls: "card" + (isSel ? " sel" : "") + (o.enabled === false ? " off" : ""), attrs: { "data-id": o.id } });

    const num = el("span", { cls: "num", text: String(i + 1) });
    num.style.background = o.enabled === false ? "#64748b" : PALETTE[i % PALETTE.length];
    const grip = el("span", { cls: "drag-grip", text: "⋮⋮", title: "Arraste para reordenar", attrs: { draggable: "true", "aria-hidden": "true" } });
    const meta = el("div", { cls: "card-meta" }, [
      el("div", { cls: "card-name", text: o.name || spec.label }),
      el("div", { cls: "card-desc", text: spec.summary(o) }),
      el("div", { cls: "badges" }),
    ]);
    const acts = el("div", { cls: "card-acts" });
    const actBtn = (ic, title, fn, danger = false) => {
      const b = el("button", { cls: "act" + (danger ? " danger" : ""), title, attrs: { "aria-label": title } });
      b.appendChild(icon(ic));
      b.addEventListener("click", (e) => { e.stopPropagation(); fn(); });
      return b;
    };
    acts.append(
      actBtn("up", "Subir na sequência", () => moveCard(i, -1)),
      actBtn("down", "Descer na sequência", () => moveCard(i, 1)),
      actBtn(o.enabled === false ? "eyeOff" : "eye", o.enabled === false ? "Reativar etapa" : "Pular esta etapa", () => { o.enabled = o.enabled === false; changed({ rerender: true, immediate: true }); }),
      actBtn("dup", "Duplicar (Ctrl+D)", () => duplicate(o.id)),
      actBtn("del", "Remover (Del)", () => removeObj(o.id), true),
    );
    const head = el("div", { cls: "card-head", attrs: { tabindex: "0", role: "button", "aria-pressed": String(isSel) } }, [grip, num, icon(o.type, "card-ico"), meta, acts]);
    card.addEventListener("click", (e) => {
      if (e.target.closest(".card-acts")) return;
      select(isSel ? null : o.id);
    });
    head.addEventListener("keydown", (e) => {
      if (e.target !== head) return;
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(isSel ? null : o.id); }
    });
    card.appendChild(head);

    grip.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/plain", o.id); e.dataTransfer.effectAllowed = "move"; });
    card.addEventListener("dragover", (e) => { e.preventDefault(); card.classList.add("drop-before"); });
    card.addEventListener("dragleave", () => card.classList.remove("drop-before"));
    card.addEventListener("drop", (e) => {
      e.preventDefault();
      card.classList.remove("drop-before");
      const fromId = e.dataTransfer.getData("text/plain");
      const from = objIndex(fromId);
      const to = objIndex(o.id);
      if (from < 0 || to < 0 || from === to) return;
      const [it] = state.recipe.objects.splice(from, 1);
      state.recipe.objects.splice(from < to ? to - 1 : to, 0, it);
      changed({ rerender: true, immediate: true });
    });

    fillBadges(card, o);
    return card;
  }

  function fillBadges(card, o) {
    const box = card.querySelector(".badges");
    if (!box) return;
    box.replaceChildren();
    const s = (state.compiled?.objects_summary || []).filter((x) => x.id === o.id);
    const len = isGeo(o) ? s.reduce((a, x) => a + (x.length_mm || 0), 0) : 0;
    const descEl = card.querySelector(".card-desc");
    if (descEl) {
      const baseSummary = TYPES[o.type].summary(o);
      descEl.textContent = isGeo(o) && o.type !== "line" && len > 0 ? `${baseSummary} · ${fmt(len)} mm` : baseSummary;
    }
    if (isGeo(o) && makitaFor(o)) box.appendChild(el("span", { cls: "badge mk", text: "selante" }));
    const rc = +(o.repeat?.count || 1);
    if (rc > 1) box.appendChild(el("span", { cls: "badge rep", text: `×${rc}` }));
    if ((state.compiled?.violating_object_ids || []).includes(o.id)) {
      box.appendChild(el("span", { cls: "badge bad", text: "fora da área segura" }));
      card.classList.add("bad");
    } else card.classList.remove("bad");
    card.classList.toggle("running", state.runningObjId === o.id);
  }

  function refreshCardSummaries() {
    document.querySelectorAll("#seq-list .card").forEach((card) => {
      const o = state.recipe.objects.find((x) => x.id === card.dataset.id);
      if (!o) return;
      const n = card.querySelector(".card-name");
      if (n) n.textContent = o.name || TYPES[o.type].label;
      fillBadges(card, o);
    });
  }

  // =====================================================================================
  // Painéis laterais redimensionáveis e recolhíveis (esquerdo + direito)
  // =====================================================================================
  const LAYOUT_KEY = "hcr14_layout_v4";
  const LEFT_MIN = 200, LEFT_MAX = 420;
  const RIGHT_MIN = 220, RIGHT_MAX = 460;
  const CENTER_MIN = 360;
  const defaultLeftW = () => (window.innerWidth <= 1180 ? 232 : 256);
  const defaultRightW = () => (window.innerWidth <= 1180 ? 264 : 300);

  function loadLayoutPrefs() {
    try {
      const raw = localStorage.getItem(LAYOUT_KEY);
      if (raw) {
        const d = JSON.parse(raw);
        if (Number.isFinite(d.leftW)) state.leftW = Math.max(LEFT_MIN, Math.min(LEFT_MAX, Math.round(d.leftW)));
        if (Number.isFinite(d.rightW)) state.rightW = Math.max(RIGHT_MIN, Math.min(RIGHT_MAX, Math.round(d.rightW)));
        if (typeof d.leftCollapsed === "boolean") state.leftCollapsed = d.leftCollapsed;
        if (typeof d.rightCollapsed === "boolean") state.inspectorCollapsed = d.rightCollapsed;
        if (typeof d.showAxes === "boolean") state.showAxes = d.showAxes;
        if (typeof d.showTravel === "boolean") state.showTravel = d.showTravel;
      }
    } catch { /* storage indisponível */ }
    if (!Number.isFinite(state.leftW)) state.leftW = defaultLeftW();
    if (!Number.isFinite(state.rightW)) state.rightW = defaultRightW();
  }

  function saveLayoutPrefs() {
    try {
      localStorage.setItem(LAYOUT_KEY, JSON.stringify({
        leftW: state.leftW,
        rightW: state.rightW,
        leftCollapsed: state.leftCollapsed,
        rightCollapsed: state.inspectorCollapsed,
        showAxes: state.showAxes,
        showTravel: state.showTravel,
      }));
    } catch { /* ignore */ }
  }

  function computeEffectiveWidths(activeSide = null) {
    const vw = window.innerWidth || 1440;
    const overlayRight = vw <= 900;
    let l = Math.max(LEFT_MIN, Math.min(LEFT_MAX, Math.round(state.leftW || defaultLeftW())));
    let r = Math.max(RIGHT_MIN, Math.min(RIGHT_MAX, Math.round(state.rightW || defaultRightW())));
    const lOpen = !state.leftCollapsed;
    const rOpen = !state.inspectorCollapsed && !overlayRight;

    const lMaxNow = Math.max(LEFT_MIN, Math.min(LEFT_MAX, vw - CENTER_MIN - (rOpen ? r : 0)));
    const rMaxNow = Math.max(RIGHT_MIN, Math.min(RIGHT_MAX, vw - CENTER_MIN - (lOpen ? l : 0)));

    if (activeSide === "left") {
      l = Math.min(l, lMaxNow);
    } else if (activeSide === "right") {
      r = Math.min(r, rMaxNow);
    } else if (lOpen && rOpen && l + r > vw - CENTER_MIN) {
      const avail = Math.max(LEFT_MIN + RIGHT_MIN, vw - CENTER_MIN);
      const excess = l + r - avail;
      const lRoom = Math.max(0, l - LEFT_MIN);
      const rRoom = Math.max(0, r - RIGHT_MIN);
      const totalRoom = lRoom + rRoom;
      if (totalRoom > 0) {
        const cutL = Math.min(lRoom, Math.round(excess * (lRoom / totalRoom)));
        const cutR = Math.min(rRoom, excess - cutL);
        l -= cutL;
        r -= cutR;
      } else {
        l = LEFT_MIN;
        r = RIGHT_MIN;
      }
    } else if (lOpen && !rOpen) {
      l = Math.min(l, Math.max(LEFT_MIN, Math.min(LEFT_MAX, vw - CENTER_MIN)));
    } else if (!lOpen && rOpen) {
      r = Math.min(r, Math.max(RIGHT_MIN, Math.min(RIGHT_MAX, vw - CENTER_MIN)));
    }
    return {
      l, r,
      lMaxNow: Math.max(LEFT_MIN, Math.min(LEFT_MAX, vw - CENTER_MIN - (rOpen ? r : 0))),
      rMaxNow: Math.max(RIGHT_MIN, Math.min(RIGHT_MAX, vw - CENTER_MIN - (lOpen ? l : 0))),
    };
  }

  function applyLayout({ save = false, syncCanvas = false, activeSide = null } = {}) {
    const { l, r, lMaxNow, rMaxNow } = computeEffectiveWidths(activeSide);
    if (activeSide === "left") state.leftW = l;
    if (activeSide === "right") state.rightW = r;

    document.documentElement.style.setProperty("--left-w", `${l}px`);
    document.documentElement.style.setProperty("--right-w", `${r}px`);

    const ws = $("workspace");
    ws.classList.toggle("left-collapsed", state.leftCollapsed);
    ws.classList.toggle("inspector-collapsed", state.inspectorCollapsed);
    $("left-reopen").hidden = !state.leftCollapsed;
    $("inspector-reopen").hidden = !state.inspectorCollapsed;

    const rl = $("resizer-left");
    if (rl) {
      rl.setAttribute("aria-valuenow", String(l));
      rl.setAttribute("aria-valuemax", String(lMaxNow));
    }
    const rr = $("resizer-right");
    if (rr) {
      rr.setAttribute("aria-valuenow", String(r));
      rr.setAttribute("aria-valuemax", String(rMaxNow));
    }
    if (save) saveLayoutPrefs();
    resizeCanvas(syncCanvas);
  }

  function setLeftCollapsed(collapsed) {
    state.leftCollapsed = !!collapsed;
    applyLayout({ save: true, syncCanvas: true });
  }

  function setInspectorCollapsed(collapsed) {
    state.inspectorCollapsed = !!collapsed;
    applyLayout({ save: true, syncCanvas: true });
  }

  function bindResizers() {
    const wire = (id, side, minW, maxW, getDefault) => {
      const handle = $(id);
      if (!handle) return;
      let drag = null;

      handle.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        handle.setPointerCapture(e.pointerId);
        const eff = computeEffectiveWidths();
        state.leftW = eff.l;
        state.rightW = eff.r;
        drag = {
          pointerId: e.pointerId,
          startX: e.clientX,
          startW: side === "left" ? eff.l : eff.r,
        };
        handle.classList.add("dragging");
        document.body.classList.add("col-resizing");
      });

      handle.addEventListener("pointermove", (e) => {
        if (!drag || e.pointerId !== drag.pointerId) return;
        const delta = side === "left" ? (e.clientX - drag.startX) : (drag.startX - e.clientX);
        const next = Math.max(minW, Math.min(maxW, Math.round(drag.startW + delta)));
        if (side === "left") state.leftW = next;
        else state.rightW = next;
        applyLayout({ save: false, syncCanvas: true, activeSide: side });
      });

      const finish = (e) => {
        if (!drag || (e && e.pointerId !== drag.pointerId)) return;
        drag = null;
        handle.classList.remove("dragging");
        document.body.classList.remove("col-resizing");
        applyLayout({ save: true, syncCanvas: true, activeSide: side });
      };
      handle.addEventListener("pointerup", finish);
      handle.addEventListener("pointercancel", finish);

      handle.addEventListener("dblclick", () => {
        if (side === "left") state.leftW = getDefault();
        else state.rightW = getDefault();
        applyLayout({ save: true, syncCanvas: true, activeSide: side });
      });

      handle.addEventListener("keydown", (e) => {
        const step = e.shiftKey ? 40 : 16;
        const eff = computeEffectiveWidths();
        state.leftW = eff.l;
        state.rightW = eff.r;
        const cur = side === "left" ? eff.l : eff.r;
        const maxNow = side === "left" ? eff.lMaxNow : eff.rMaxNow;
        let next = null;
        if (e.key === "ArrowLeft") next = side === "left" ? cur - step : cur + step;
        else if (e.key === "ArrowRight") next = side === "left" ? cur + step : cur - step;
        else if (e.key === "Home") next = minW;
        else if (e.key === "End") next = maxNow;
        else if (e.key === "Enter" || e.key === "0") next = getDefault();
        if (next === null) return;
        e.preventDefault();
        next = Math.max(minW, Math.min(maxNow, Math.round(next)));
        if (side === "left") state.leftW = next;
        else state.rightW = next;
        applyLayout({ save: true, syncCanvas: true, activeSide: side });
      });
    };

    wire("resizer-left", "left", LEFT_MIN, LEFT_MAX, defaultLeftW);
    wire("resizer-right", "right", RIGHT_MIN, RIGHT_MAX, defaultRightW);
  }

  function setInspectorTab(tab) {
    state.inspectorTab = tab;
    const isProps = tab === "props";
    const isPoints = tab === "points";
    const isTelem = tab === "telemetry";
    $("tab-props").classList.toggle("active", isProps);
    $("tab-props").setAttribute("aria-selected", String(isProps));
    $("tab-points").classList.toggle("active", isPoints);
    $("tab-points").setAttribute("aria-selected", String(isPoints));
    if ($("tab-telemetry")) {
      $("tab-telemetry").classList.toggle("active", isTelem);
      $("tab-telemetry").setAttribute("aria-selected", String(isTelem));
    }
    $("pane-props").hidden = !isProps;
    $("pane-points").hidden = !isPoints;
    if ($("pane-telemetry")) $("pane-telemetry").hidden = !isTelem;
    if (isPoints) {
      if (!state.showPoints) {
        state.showPoints = true;
        $("v-points").classList.add("active");
        $("v-points").setAttribute("aria-pressed", "true");
        requestRender();
      }
      renderPointsPanel();
    } else if (isTelem) {
      renderTelemetryPanel();
    }
  }

  function renderInspector() {
    const host = $("inspector-body");
    host.replaceChildren();
    const o = selected();
    if (!o) {
      host.dataset.id = "";
      const dl = el("dl", { cls: "kbd-list" });
      const row = (k, d) => dl.append(el("dt", {}, [el("kbd", { text: k })]), el("dd", { text: d }));
      row("Espaço", "Simular / pausar");
      row("F", "Enquadrar cena 3D");
      row("T", "Vista de cima");
      if (state.mode === "manual") row("Alt", "Arraste livre (sem ímã)");
      row("Ctrl+Z", "Desfazer");
      if (state.mode === "manual") row("Ctrl+D", "Duplicar forma");
      row("Del", "Remover selecionada");

      host.appendChild(el("div", { cls: "insp-empty" }, [
        el("div", { cls: "insp-empty-card" }, [
          el("strong", { text: "Nenhuma etapa selecionada" }),
          el("p", { text: "Clique em uma etapa à esquerda ou na trajetória 3D para ajustar medidas." }),
        ]),
        el("div", { cls: "insp-empty-card" }, [
          el("strong", { text: "Atalhos" }),
          dl,
        ]),
      ]));
      return;
    }

    host.dataset.id = o.id;
    const idx = objIndex(o.id);
    const spec = TYPES[o.type];
    const num = el("span", { cls: "num", text: String(idx + 1) });
    num.style.background = o.enabled === false ? "#64748b" : PALETTE[Math.max(0, idx) % PALETTE.length];

    const nameUid = `name-${fieldUid++}`;
    const nameIn = el("input", { cls: "f-name", attrs: { id: nameUid, type: "text", maxlength: "60", "aria-label": "Nome da etapa" } });
    nameIn.value = o.name || "";
    nameIn.addEventListener("input", () => { o.name = nameIn.value.slice(0, 60); changed(); });

    const actBtn = (ic, title, fn, danger = false) => {
      const b = el("button", { cls: "act" + (danger ? " danger" : ""), title, attrs: { "aria-label": title } });
      b.appendChild(icon(ic));
      b.addEventListener("click", fn);
      return b;
    };

    const objHead = el("div", { cls: "insp-obj-head" }, [
      num,
      el("div", { cls: "insp-obj-meta" }, [
        nameIn,
        el("div", { cls: "insp-obj-type", text: spec.label }),
      ]),
      el("div", { cls: "insp-obj-acts" }, [
        actBtn(o.enabled === false ? "eyeOff" : "eye", o.enabled === false ? "Reativar etapa" : "Pular etapa", () => { o.enabled = o.enabled === false; changed({ rerender: true, immediate: true }); }),
        actBtn("dup", "Duplicar etapa", () => duplicate(o.id)),
        actBtn("del", "Remover etapa", () => removeObj(o.id), true),
      ]),
    ]);

    host.append(objHead, buildEditor(o));
  }

  function numField(o, sp, path = null) {
    const target = path ? o[path] : o;
    const wrap = el("div", { cls: "field" });
    const uid = `nf-${fieldUid++}`;
    const lbl = el("label", { cls: "lbl", text: sp.l, attrs: { for: uid } });

    const numAttrs = { id: uid, type: "number", step: "any" };
    if (sp.nmin !== null && sp.nmin !== undefined) numAttrs.min = String(sp.nmin);
    if (sp.nmax !== null && sp.nmax !== undefined) numAttrs.max = String(sp.nmax);
    const num = el("input", { attrs: numAttrs });
    const numBox = el("span", { cls: "num-wrap" }, [
      num,
      sp.u ? el("span", { cls: "num-unit", text: sp.u }) : null,
    ]);

    const rng = el("input", {
      attrs: {
        type: "range",
        min: String(sp.min),
        max: String(sp.max),
        step: String(sp.step),
        "aria-label": sp.l + (sp.u ? ` (${sp.u})` : ""),
      },
    });

    const v0 = Number(target[sp.k] ?? 0);
    num.value = String(v0);
    rng.value = String(Math.max(sp.min, Math.min(sp.max, v0)));
    const apply = (raw, from) => {
      const n = parseFloat(raw);
      if (!Number.isFinite(n)) return;
      if (sp.nmin !== null && sp.nmin !== undefined && n < sp.nmin) return;
      if (sp.nmax !== null && sp.nmax !== undefined && n > sp.nmax) return;
      target[sp.k] = n;
      if (from !== num) num.value = String(n);
      if (from !== rng) rng.value = String(Math.max(sp.min, Math.min(sp.max, n)));
      changed();
    };
    num.addEventListener("input", () => apply(num.value, num));
    rng.addEventListener("input", () => apply(rng.value, rng));
    wrap.dataset.key = sp.k;
    // Ordem preservada: input[type="number"] primeiro, input[type="range"] segundo
    wrap.append(lbl, numBox, rng);
    return wrap;
  }

  function fieldsBlock(o, specs, path = null) {
    const box = el("div", { cls: "fields" });
    for (const sp of specs) {
      if (sp.pair) box.appendChild(el("div", { cls: "pair" }, sp.pair.map((p) => numField(o, p, path))));
      else box.appendChild(numField(o, sp, path));
    }
    return box;
  }

  function chip(label, on, fn, extra = "") {
    const c = el("button", {
      cls: `chip${on ? " on" : ""}${extra ? " " + extra : ""}`,
      text: label,
      attrs: { "aria-pressed": String(!!on) },
    });
    c.addEventListener("click", (e) => { e.preventDefault(); fn(); });
    return c;
  }

  function hasCustomizedMore(o) {
    if ((o.repeat?.count || 1) > 1) return true;
    if (o.use_move_arc) return true;
    if (o.vel_mm_s !== undefined && o.vel_mm_s !== null) return true;
    if (o.z_offset_mm !== undefined && o.z_offset_mm !== null && Number(o.z_offset_mm) !== 0) return true;
    if (["rectangle", "ellipse", "sine_wave", "zigzag"].includes(o.type) && Number(o.angle_deg || 0) !== 0) return true;
    if (["circle", "spiral"].includes(o.type) && Number(o.start_deg || 0) !== 0) return true;
    if (o.type === "ellipse" && (Number(o.start_deg || 0) !== 0 || Number(o.end_deg ?? 360) !== 360)) return true;
    if (o.type === "sine_wave" && Number(o.phase_deg || 0) !== 0) return true;
    return false;
  }

  function buildEditor(o) {
    const spec = TYPES[o.type];
    const body = el("div", { cls: "card-body" });

    if (spec.fields.length) body.appendChild(fieldsBlock(o, spec.fields));

    if (o.type === "polyline_spline") body.appendChild(pointsEditor(o));
    if (o.type === "move_pose") {
      o.pose = o.pose || { x: 0, y: 0, z: 60 };
      const xyMin = o.in_base ? -800 : -400;
      const xyMax = o.in_base ? 800 : 400;
      const zMin = o.in_base ? -100 : -20;
      const zMax = o.in_base ? 600 : 400;
      body.appendChild(fieldsBlock(o, [
        { pair: [F("x", "X", xyMin, xyMax), F("y", "Y", xyMin, xyMax)] },
        F("z", "Altura Z", zMin, zMax),
      ], "pose"));
      if (o.in_base) {
        body.appendChild(el("p", { cls: "hint", text: "Coordenadas na Base do robô (mm). Evite X=0, Y=0 próximo à coluna do HCR-14." }));
      }
    }
    if (o.type === "move_joints") {
      o.joints = o.joints || [0, -90, 90, -90, 90, 0];
      const g = el("div", { cls: "grid-3" });
      o.joints.forEach((j, ji) => {
        const jid = `j-${fieldUid++}`;
        const inp = el("input", { attrs: { id: jid, type: "number", min: "-360", max: "360", step: "any" } });
        inp.value = String(j);
        inp.addEventListener("input", () => {
          const n = parseFloat(inp.value);
          if (Number.isFinite(n) && n >= -360 && n <= 360) { o.joints[ji] = n; changed(); }
        });
        g.appendChild(el("label", { text: `J${ji + 1}`, attrs: { for: jid } }, [
          el("span", { cls: "num-wrap" }, [inp, el("span", { cls: "num-unit", text: "°" })]),
        ]));
      });
      body.appendChild(g);
    }

    if (o.type === "seam_3d") {
      const pts = o.points || [];
      const zs = pts.map((p) => +(p[2] || 0));
      const zMin = zs.length ? Math.min(...zs) : 0;
      const zMax = zs.length ? Math.max(...zs) : 0;
      const src = o.source === "vision_image" ? "Câmera / Visão" : "Montagem CAD";
      const partsLbl = Array.isArray(o.part_names) && o.part_names.length ? ` · ${o.part_names.join(" ↔ ")}` : "";
      body.appendChild(el("div", {
        cls: "seam-info-box",
        text: `${src}${partsLbl} · ${pts.length} pontos · Z [${fmt(zMin, 1)} .. ${fmt(zMax, 1)}] mm${o.closed ? " · fechada" : ""}`,
      }));
    }

    // Chips primários (intuitivos)
    const chips = el("div", { cls: "toggle-row" });
    for (const c of spec.chips || []) {
      if (c === "ccw") chips.appendChild(chip(o.ccw === false ? "Sentido: horário ↻" : "Sentido: anti-horário ↺", true, () => { o.ccw = o.ccw === false; changed({ rerender: true }); }));
      if (c === "reversed") chips.appendChild(chip(o.reversed ? "Sentido: B → A (invertido)" : "Sentido: A → B", !!o.reversed, () => { o.reversed = !o.reversed; changed({ rerender: true }); renderCamPanel(); }));
      if (c === "smooth") chips.appendChild(chip(o.smooth === false ? "Ligar com retas" : "Curva suave", true, () => { o.smooth = o.smooth === false; changed({ rerender: true }); }));
      if (c === "closed") chips.appendChild(chip("Fechar contorno", !!o.closed, () => { o.closed = !o.closed; changed({ rerender: true }); }));
      if (c === "state") chips.appendChild(chip(o.state ? "Ligar pistola" : "Desligar pistola", !!o.state, () => { o.state = !o.state; changed({ rerender: true }); }, "mk"));
    }
    if (o.type === "move_pose") {
      chips.appendChild(chip("Coordenadas da Base", !!o.in_base, () => {
        o.in_base = !o.in_base;
        // Ao alternar de local (0,0) para Base, sugere origem do plano para não mirar na coluna do robô
        if (o.in_base && o.pose && o.pose.x === 0 && o.pose.y === 0) {
          o.pose.x = Math.round(state.recipe.frame.x || 350);
          o.pose.y = Math.round(state.recipe.frame.y || 0);
        }
        changed({ rerender: true });
      }));
    }
    if (isGeo(o)) {
      const custom = !(o.use_makita === undefined || o.use_makita === null);
      chips.appendChild(chip(`Selante: ${makitaFor(o) ? "sim" : "não"}${custom ? "" : " (geral)"}`, makitaFor(o), () => { o.use_makita = !makitaFor(o); changed({ rerender: true }); }, "mk"));
      if (custom) {
        chips.appendChild(chip("Usar geral", false, () => { delete o.use_makita; changed({ rerender: true }); }, "subtle"));
      }
    }
    if (chips.childNodes.length) body.appendChild(chips);

    // Opções secundárias/técnicas agrupadas em "Mais opções" (auto-expande se customizado)
    const hasMore = isGeo(o) || (spec.more && spec.more.length) || (spec.moreChips && spec.moreChips.length);
    if (hasMore) {
      const det = el("details", { cls: "more" }, [el("summary", { text: "Mais opções" })]);
      if (state.moreOpenIds.has(o.id) || hasCustomizedMore(o)) det.open = true;
      det.addEventListener("toggle", () => {
        if (det.open) state.moreOpenIds.add(o.id);
        else state.moreOpenIds.delete(o.id);
      });
      const holder = el("div", { cls: "more-holder" });

      if (spec.moreChips && spec.moreChips.length) {
        const mChips = el("div", { cls: "toggle-row" });
        for (const c of spec.moreChips) {
          if (c === "native") {
            mChips.appendChild(chip("Arco nativo (MOVE_ARC)", !!o.use_move_arc, () => {
              state.moreOpenIds.add(o.id);
              o.use_move_arc = !o.use_move_arc;
              changed({ rerender: true });
            }));
          }
        }
        if (mChips.childNodes.length) holder.appendChild(mChips);
        if (o.use_move_arc && isGeo(o) && makitaFor(o) && (state.recipe.process.cutoff_pct ?? 100) < 100) {
          holder.appendChild(el("p", {
            cls: "hint warn",
            text: `⚠ Com corte de selante em ${fmt(state.recipe.process.cutoff_pct)}% (< 100%), o compilador converte MOVE_ARC para segmentos MOVE_L para desligar a pistola no ponto exato.`,
          }));
        }
      }

      if (spec.more && spec.more.length) holder.appendChild(fieldsBlock(o, spec.more));
      if (isGeo(o)) holder.appendChild(repeatBlock(o));

      if (isGeo(o)) {
        const g = el("div", { cls: "grid-2" });
        const maxVel = state.status?.safety_limits?.max_linear_vel_mm_s || state.compiled?.safety_limits?.max_linear_vel_mm_s || 250;
        const optNum = (key, label, ph, step, unit, minV = null, maxV = null) => {
          const oid = `opt-${fieldUid++}`;
          const attrs = { id: oid, type: "number", step: "any", placeholder: ph };
          if (minV !== null) attrs.min = String(minV);
          if (maxV !== null) attrs.max = String(maxV);
          const inp = el("input", { attrs });
          if (o[key] !== undefined && o[key] !== null) inp.value = String(o[key]);
          inp.addEventListener("input", () => {
            const n = parseFloat(inp.value);
            if (inp.value.trim() === "") delete o[key];
            else if (Number.isFinite(n) && (minV === null || n >= minV) && (maxV === null || n <= maxV)) o[key] = n;
            changed();
          });
          return el("label", { text: label, attrs: { for: oid } }, [
            el("span", { cls: "num-wrap" }, [inp, el("span", { cls: "num-unit", text: unit })]),
          ]);
        };
        g.append(
          optNum("vel_mm_s", "Velocidade própria", `${state.recipe.process.vel_mm_s}`, 5, "mm/s", 1, maxVel),
          optNum("z_offset_mm", "Altura extra Z", "0", 0.5, "mm", -200, 300),
        );
        holder.appendChild(g);
      }
      det.appendChild(holder);
      body.appendChild(det);
    }
    return body;
  }

  function repeatBlock(o) {
    const rep = o.repeat || { count: 1, dx: 0, dy: 0, dz: 0, rot_deg: 0 };
    const box = el("div", { cls: "sub" });
    const countId = `rep-${fieldUid++}`;
    const countIn = el("input", { attrs: { id: countId, type: "number", min: "1", max: "100", step: "1", "aria-label": "Quantidade de repetições desta forma" } });
    countIn.value = String(rep.count || 1);
    const setCount = (n) => {
      n = Math.max(1, Math.min(100, Math.round(n) || 1));
      o.repeat = { ...rep, ...(o.repeat || {}), count: n };
      if (n > 1 && !(o.repeat.dx || o.repeat.dy || o.repeat.dz || o.repeat.rot_deg)) {
        o.repeat.dx = Math.round(shapeWidth(o) + 15);
      }
      changed({ rerender: true });
    };
    countIn.addEventListener("change", () => setCount(parseFloat(countIn.value)));
    const stepper = el("div", { cls: "stepper" }, [
      el("button", { text: "−", attrs: { "aria-label": "Diminuir repetições da forma" }, on: { click: (e) => { e.preventDefault(); setCount((o.repeat?.count || 1) - 1); } } }),
      countIn,
      el("button", { text: "+", attrs: { "aria-label": "Aumentar repetições da forma" }, on: { click: (e) => { e.preventDefault(); setCount((o.repeat?.count || 1) + 1); } } }),
    ]);
    box.appendChild(el("div", { cls: "sub-title" }, [
      icon("repeat"),
      el("label", { text: "Repetir forma", attrs: { for: countId } }),
      stepper,
      el("span", { text: "×", attrs: { "aria-hidden": "true" } }),
    ]));
    if ((rep.count || 1) > 1) {
      const g = el("div", { cls: "grid-4" });
      const mk = (key, label, step, minV = null, maxV = null) => {
        const rid = `rp-${fieldUid++}`;
        const attrs = { id: rid, type: "number", step: "any" };
        if (minV !== null) attrs.min = String(minV);
        if (maxV !== null) attrs.max = String(maxV);
        const inp = el("input", { attrs });
        inp.value = String(rep[key] || 0);
        inp.addEventListener("input", () => {
          const n = parseFloat(inp.value);
          if (!Number.isFinite(n)) return;
          o.repeat[key] = n;
          sentence.textContent = repeatSentence(o.repeat);
          changed();
        });
        return el("label", { text: label, attrs: { for: rid } }, [inp]);
      };
      g.append(mk("dx", "→ X", 1), mk("dy", "↑ Y", 1), mk("dz", "Z mm", 0.5), mk("rot_deg", "Gira °", 5, -360, 360));
      const sentence = el("div", { cls: "sentence", text: repeatSentence(rep) });
      box.append(g, sentence);
    }
    return box;
  }
  function repeatSentence(r) {
    const parts = [];
    if (r.dx || r.dy) parts.push(`move ${fmt(Math.hypot(r.dx || 0, r.dy || 0))} mm (${fmt(r.dx || 0)}, ${fmt(r.dy || 0)})`);
    if (r.dz) parts.push(`${r.dz > 0 ? "sobe" : "desce"} ${fmt(Math.abs(r.dz), 1)} mm`);
    if (r.rot_deg) parts.push(`gira ${fmt(r.rot_deg)}° em torno da origem`);
    return `${r.count}× no total; a cada cópia ${parts.length ? parts.join(", ") : "passa no mesmo lugar"}.`;
  }
  function shapeWidth(o) {
    switch (o.type) {
      case "circle": return 2 * o.radius;
      case "arc": return 2 * o.radius;
      case "ellipse": return 2 * Math.max(o.rx, o.ry);
      case "rectangle": return o.width;
      case "sine_wave": return o.length;
      case "spiral": return 2 * Math.max(o.r_end, o.r_start);
      case "zigzag": return o.width;
      case "line": return Math.abs(o.x2 - o.x1) || 40;
      default: return 40;
    }
  }

  function pointsEditor(o) {
    const box = el("div", { cls: "pts-editor" });
    const pts = o.points || [];
    const canDel = pts.length > 2;
    pts.forEach((p, i) => {
      const xi = el("input", { attrs: { type: "number", step: "any", "aria-label": `Ponto ${i + 1} X (mm)` } });
      const yi = el("input", { attrs: { type: "number", step: "any", "aria-label": `Ponto ${i + 1} Y (mm)` } });
      xi.value = String(p[0]); yi.value = String(p[1]);
      const upd = () => { const x = parseFloat(xi.value), y = parseFloat(yi.value); if (Number.isFinite(x) && Number.isFinite(y)) { o.points[i] = [x, y]; changed(); } };
      xi.addEventListener("input", upd); yi.addEventListener("input", upd);
      const del = el("button", {
        cls: "act danger",
        title: canDel ? `Remover ponto ${i + 1}` : "Mínimo de 2 pontos",
        attrs: { "aria-label": `Remover ponto ${i + 1}` },
      });
      del.disabled = !canDel;
      del.appendChild(icon("del"));
      del.addEventListener("click", (e) => { e.preventDefault(); if (o.points.length > 2) { o.points.splice(i, 1); changed({ rerender: true }); } });
      box.appendChild(el("div", { cls: "pt-row" }, [
        el("span", { cls: "idx", text: String(i + 1) }),
        el("span", { cls: "num-wrap" }, [xi]),
        el("span", { cls: "num-wrap" }, [yi]),
        del,
      ]));
    });
    const addBtn = el("button", { cls: "chip", text: "+ Adicionar ponto" });
    addBtn.addEventListener("click", (e) => {
      e.preventDefault();
      const last = o.points[o.points.length - 1] || [0, 0];
      o.points.push([last[0] + 30, last[1]]);
      changed({ rerender: true });
    });
    box.appendChild(addBtn);
    return box;
  }

  function select(id) {
    state.selectedId = id;
    renderSequence();
    renderInspector();
    renderPointsPanel();
    requestRender();
    if (id) {
      const card = document.querySelector(`#seq-list .card[data-id="${CSS.escape(id)}"]`);
      if (card) card.scrollIntoView({ block: "nearest" });
    }
  }
  function moveCard(i, d) {
    const arr = state.recipe.objects;
    const j = i + d;
    if (j < 0 || j >= arr.length) return;
    [arr[i], arr[j]] = [arr[j], arr[i]];
    changed({ rerender: true, immediate: true });
  }
  function duplicate(id) {
    const i = objIndex(id);
    if (i < 0) return;
    const c = JSON.parse(JSON.stringify(state.recipe.objects[i]));
    c.id = newId();
    c.name = `${c.name || TYPES[c.type].label} (cópia)`;
    if (isGeo(c)) moveObject(c, Math.round(shapeWidth(c) + 15), 0);
    state.recipe.objects.splice(i + 1, 0, c);
    state.selectedId = c.id;
    changed({ rerender: true, immediate: true });
  }
  function removeObj(id) {
    const i = objIndex(id);
    if (i < 0) return;
    state.recipe.objects.splice(i, 1);
    if (state.selectedId === id) state.selectedId = null;
    changed({ rerender: true, immediate: true });
    renderCamPanel();
  }
  function addObject(type, custom = null) {
    const spec = TYPES[type];
    if (!spec) return;
    const o = custom ? { ...custom } : spec.make();
    o.type = type;
    o.id = newId();
    const sameType = state.recipe.objects.filter((x) => x.type === type).length;
    o.name = o.name || `${spec.label}${sameType ? " " + (sameType + 1) : ""}`;
    if (!custom && spec.geo && state.recipe.objects.some(isGeo) && state.compiled?.segments?.length) {
      let maxX = -Infinity;
      for (const s of state.compiled.segments) for (const p of s.points_local) maxX = Math.max(maxX, p[0]);
      const tmp = { ...o };
      const w = shapeWidth(tmp);
      const anchorX = "cx" in tmp ? tmp.cx : "x0" in tmp ? tmp.x0 : 0;
      const leftEdge = "cx" in tmp ? anchorX - w / 2 : anchorX;
      if (Number.isFinite(maxX)) moveObject(o, Math.round(maxX + 25 - leftEdge), 0);
    }
    state.recipe.objects.push(o);
    state.selectedId = o.id;
    if (state.inspectorCollapsed) setInspectorCollapsed(false);
    setInspectorTab("props");
    changed({ rerender: true, immediate: true });
    setTimeout(() => fitView(), 160);
  }

  function addBatchObjects(objs) {
    if (!Array.isArray(objs) || !objs.length) return;
    let firstId = null;
    for (const raw of objs) {
      const spec = TYPES[raw.type];
      if (!spec) continue;
      const o = { ...raw, id: newId() };
      if (!firstId) firstId = o.id;
      state.recipe.objects.push(o);
    }
    if (!firstId) return;
    state.selectedId = firstId;
    if (state.inspectorCollapsed) setInspectorCollapsed(false);
    setInspectorTab("props");
    changed({ rerender: true, immediate: true });
    setTimeout(() => fitView(), 160);
  }

  // =====================================================================================
  // Paleta, Trajetórias Prontas, exemplos e receitas
  // =====================================================================================
  function setPaletteTab(tab) {
    state.palTab = ["presets", "shapes", "actions"].includes(tab) ? tab : "presets";
    document.querySelectorAll(".pal-tab").forEach((b) => {
      const on = b.dataset.palTab === state.palTab;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    });
    ["presets", "shapes", "actions"].forEach((k) => {
      const p = $(`pal-pane-${k}`);
      if (p) p.hidden = k !== state.palTab;
    });
  }

  function setPresetKind(kind) {
    state.presetKind = kind === "arc" ? "arc" : "line";
    $("preset-form-line").hidden = state.presetKind !== "line";
    $("preset-form-arc").hidden = state.presetKind !== "arc";
    $("preset-kind-seg").querySelectorAll("button").forEach((b) => {
      const on = b.dataset.preset === state.presetKind;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", String(on));
    });
  }

  function computeLinearBeads() {
    const count = Math.max(1, Math.min(50, Math.round(parseFloat($("pr-line-count")?.value || "3") || 1)));
    const len = Math.max(1, parseFloat($("pr-line-len")?.value || "100") || 100);
    const spacing = parseFloat($("pr-line-spacing")?.value || "25");
    const sp = Number.isFinite(spacing) ? spacing : 25;
    const axis = $("pr-line-axis")?.value === "y" ? "y" : "x";
    const x0 = parseFloat($("pr-line-x")?.value || "0");
    const y0 = parseFloat($("pr-line-y")?.value || "0");
    const z0 = parseFloat($("pr-line-z")?.value || "0");
    const sx = Number.isFinite(x0) ? x0 : 0;
    const sy = Number.isFinite(y0) ? y0 : 0;
    const sz = Number.isFinite(z0) ? z0 : 0;
    const items = [];
    for (let i = 0; i < count; i++) {
      const x1 = axis === "x" ? sx : sx + i * sp;
      const y1 = axis === "x" ? sy + i * sp : sy;
      const x2 = axis === "x" ? x1 + len : x1;
      const y2 = axis === "x" ? y1 : y1 + len;
      items.push({
        type: "line",
        name: count > 1 ? `Cordão Retilíneo ${i + 1}/${count}` : "Cordão Retilíneo",
        x1: +x1.toFixed(2),
        y1: +y1.toFixed(2),
        x2: +x2.toFixed(2),
        y2: +y2.toFixed(2),
        z_offset_mm: +sz.toFixed(2),
      });
    }
    return items;
  }

  function computeArcBeads() {
    const count = Math.max(1, Math.min(50, Math.round(parseFloat($("pr-arc-count")?.value || "3") || 1)));
    const radius = Math.max(1, parseFloat($("pr-arc-radius")?.value || "45") || 45);
    const spacing = parseFloat($("pr-arc-spacing")?.value || "25");
    const sp = Number.isFinite(spacing) ? spacing : 25;
    const dir = $("pr-arc-dir")?.value || "y";
    const sDeg = parseFloat($("pr-arc-start")?.value ?? "0");
    const eDeg = parseFloat($("pr-arc-end")?.value ?? "180");
    const startDeg = Number.isFinite(sDeg) ? sDeg : 0;
    const endDeg = Number.isFinite(eDeg) ? eDeg : 180;
    const x0 = parseFloat($("pr-arc-x")?.value || "0");
    const y0 = parseFloat($("pr-arc-y")?.value || "0");
    const z0 = parseFloat($("pr-arc-z")?.value || "0");
    const sx = Number.isFinite(x0) ? x0 : 0;
    const sy = Number.isFinite(y0) ? y0 : 0;
    const sz = Number.isFinite(z0) ? z0 : 0;
    const items = [];
    for (let i = 0; i < count; i++) {
      const cx = dir === "x" ? sx + i * sp : sx;
      const cy = dir === "y" ? sy + i * sp : sy;
      const r = dir === "radial" ? Math.max(2, radius + i * sp) : radius;
      items.push({
        type: "arc",
        name: count > 1 ? `Cordão em Arco ${i + 1}/${count}` : "Cordão em Arco",
        cx: +cx.toFixed(2),
        cy: +cy.toFixed(2),
        radius: +r.toFixed(2),
        start_deg: startDeg,
        end_deg: endDeg,
        ccw: true,
        use_move_arc: false,
        z_offset_mm: +sz.toFixed(2),
      });
    }
    return items;
  }

  function updatePresetPreviews() {
    const lp = $("pr-line-preview");
    if (lp) {
      const lines = computeLinearBeads();
      lp.replaceChildren(...lines.map((o, idx) => el("div", { cls: "preset-preview-row" }, [
        el("b", { text: `Filete ${idx + 1}` }),
        el("span", { text: `(${fmt(o.x1, 1)}, ${fmt(o.y1, 1)}, ${fmt(o.z_offset_mm, 1)}) → (${fmt(o.x2, 1)}, ${fmt(o.y2, 1)}, ${fmt(o.z_offset_mm, 1)}) mm` }),
      ])));
    }
    const ap = $("pr-arc-preview");
    if (ap) {
      const arcs = computeArcBeads();
      ap.replaceChildren(...arcs.map((o, idx) => el("div", { cls: "preset-preview-row" }, [
        el("b", { text: `Arco ${idx + 1}` }),
        el("span", { text: `Centro (${fmt(o.cx, 1)}, ${fmt(o.cy, 1)}, ${fmt(o.z_offset_mm, 1)}) · R ${fmt(o.radius, 1)} mm · ${fmt(o.start_deg)}°→${fmt(o.end_deg)}°` }),
      ])));
    }
  }

  function buildPalette() {
    const mkTile = (type, isAction = false) => {
      const t = TYPES[type];
      const cls = isAction ? (type === "makita" ? "tile action action-mk" : "tile action") : "tile";
      const b = el("button", { cls }, [icon(type, "tile-ico"), el("strong", { text: t.label }), el("small", { text: t.desc })]);
      b.addEventListener("click", () => { $("palette").hidden = true; addObject(type); });
      return b;
    };
    $("pal-shapes").replaceChildren(...SHAPE_ORDER.map((type) => mkTile(type, false)));
    $("pal-actions").replaceChildren(...ACTION_ORDER.map((type) => mkTile(type, true)));

    document.querySelectorAll(".pal-tab").forEach((b) => {
      b.addEventListener("click", () => setPaletteTab(b.dataset.palTab));
    });
    $("preset-kind-seg").querySelectorAll("button").forEach((b) => {
      b.addEventListener("click", () => setPresetKind(b.dataset.preset));
    });
    ["pr-line-count", "pr-line-len", "pr-line-spacing", "pr-line-axis", "pr-line-x", "pr-line-y", "pr-line-z",
      "pr-arc-count", "pr-arc-radius", "pr-arc-spacing", "pr-arc-dir", "pr-arc-start", "pr-arc-end", "pr-arc-x", "pr-arc-y", "pr-arc-z"
    ].forEach((id) => {
      const elIn = $(id);
      if (elIn) elIn.addEventListener("input", updatePresetPreviews);
      if (elIn && elIn.tagName === "SELECT") elIn.addEventListener("change", updatePresetPreviews);
    });
    $("pr-line-add").addEventListener("click", () => {
      const items = computeLinearBeads();
      $("palette").hidden = true;
      addBatchObjects(items);
      toast(`${items.length} cordão(ões) retilíneo(s) adicionado(s) à sequência.`);
    });
    $("pr-arc-add").addEventListener("click", () => {
      const items = computeArcBeads();
      $("palette").hidden = true;
      addBatchObjects(items);
      toast(`${items.length} cordão(ões) em arco adicionado(s) à sequência.`);
    });
    setPaletteTab(state.palTab);
    setPresetKind(state.presetKind);
    updatePresetPreviews();
  }

  function loadRecipe(r, fit = true) {
    state.recipe = normalizeRecipe(r);
    state.selectedId = state.recipe.objects[0]?.id || null;
    state.moreOpenIds.clear();
    resetSimWatched();
    syncAllFromState();
    pushHistoryNow();
    scheduleCompile(true);
    if (fit) setTimeout(() => fitView(), 180);
  }

  async function openRecipeDialog() {
    let saved = [];
    try { saved = (await api("GET", "/recipes")).recipes || []; } catch { /* sem auth ainda */ }
    const body = el("div");
    body.appendChild(el("div", { cls: "list-head", text: "Exemplos" }));
    const exList = el("div", { cls: "list-pick" });
    EXAMPLES.forEach((ex) => exList.appendChild(el("button", {
      on: { click: () => { closeModal(); loadRecipe(ex.recipe); toast(`Exemplo “${ex.title}” carregado.`); } },
    }, [el("span", { text: ex.title }), el("small", { text: ex.sub })])));
    body.appendChild(exList);
    body.appendChild(el("div", { cls: "list-head", text: `Salvas em recipes/ (${saved.length})` }));
    const svList = el("div", { cls: "list-pick" });
    if (!saved.length) svList.appendChild(el("p", { cls: "hint", text: "Nenhuma receita salva ainda." }));
    saved.forEach((r) => svList.appendChild(el("button", {
      on: {
        click: async () => {
          closeModal();
          try {
            const res = await api("GET", `/recipes/${encodeURIComponent(r.slug)}`);
            loadRecipe(res.recipe);
            toast(`Receita “${state.recipe.name}” carregada.`);
          } catch (err) { toast(err.message, true); }
        },
      },
    }, [el("span", { text: r.name }), el("small", { text: `${r.objects_count} itens · ${r.updated_at}` })])));
    body.appendChild(svList);
    openModal({ title: "Abrir receita", body, okText: null });
  }

  async function saveRecipeDialog() {
    const inp = el("input", { attrs: { type: "text", maxlength: "64", "aria-label": "Nome do arquivo da receita" } });
    inp.value = state.recipe.name || "ensaio";
    const body = el("div", {}, [el("p", { text: "Nome do arquivo (letras, números, _ e -):" }), inp]);
    const ok = await openModal({ title: "Salvar receita", body, okText: "Salvar" });
    if (!ok) return;
    const name = inp.value.trim();
    if (!name) return;
    state.recipe.name = name;
    if ($("recipe-name")) $("recipe-name").value = name;
    try {
      const res = await api("POST", "/recipes", { name, recipe: state.recipe });
      toast(`Salvo em recipes/${res.slug}.json`);
    } catch (err) { toast(err.message, true); }
  }

  // Modal genérico (Promise<boolean>)
  let modalResolve = null;
  function openModal({ title, body, okText = "OK", danger = false, okEnabled = true }) {
    $("modal-title").textContent = title;
    $("modal-body").replaceChildren(body);
    const ok = $("modal-ok");
    ok.hidden = okText === null;
    ok.textContent = okText || "OK";
    ok.className = "primary-btn" + (danger ? " danger" : "");
    ok.disabled = !okEnabled;
    $("modal-cancel").textContent = okText === null ? "Fechar" : "Cancelar";
    $("modal").hidden = false;
    setTimeout(() => (body.querySelector("input") || ok).focus(), 30);
    return new Promise((res) => { modalResolve = res; });
  }
  function closeModal(result = false) {
    $("modal").hidden = true;
    if (modalResolve) { const r = modalResolve; modalResolve = null; r(result); }
  }

  // =====================================================================================
  // Configuração (drawer com 5 abas)
  // =====================================================================================
  const FRAME_HINTS = {
    local_2d: "Mesa plana: as formas são desenhadas a partir da origem (X, Y, Z) medida na Base do robô.",
    plane_6d: "Peça inclinada: além da origem, informe a inclinação Rx/Ry do plano.",
    base: "Sem plano: X/Y das formas já são coordenadas da Base; apenas Altura Z define a mesa.",
  };
  const FRAME_BIND = { "f-x": "x", "f-y": "y", "f-z": "z", "f-rx": "rx", "f-ry": "ry", "f-rz": "rz", "f-tcprx": "tcp_rx", "f-tcpry": "tcp_ry", "f-tcprz": "tcp_rz" };
  const PROC_BIND = { "p-vel": "vel_mm_s", "p-acc": "acc_mm_s2", "p-appr-vel": "approach_vel_mm_s", "p-prepress": "pre_press_s", "p-cutoff": "cutoff_pct" };

  function setSettingsOpen(open) {
    $("settings").hidden = !open;
    $("settings-backdrop").hidden = !open;
    $("btn-settings").setAttribute("aria-expanded", String(!!open));
    $("btn-settings").classList.toggle("active", !!open);
    if (open) {
      syncSettings();
      syncJsonEditorIfOpen();
    }
  }

  function setConfigTab(tab) {
    if (tab === "sensor" && !isSensorMode()) tab = "frame";
    state.cfgTab = tab;
    document.querySelectorAll(".cfg-tab").forEach((b) => {
      const on = b.dataset.cfgTab === tab;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    });
    ["frame", "sensor", "tool", "speed", "bridge", "json"].forEach((k) => {
      const pane = $(`cfg-pane-${k}`);
      if (pane) pane.hidden = k !== tab;
    });
    if (tab === "sensor") syncFiducialForm();
    if (tab === "json") syncJsonEditorIfOpen(true);
  }

  function syncJsonEditorIfOpen(force = false) {
    if ($("settings").hidden || state.cfgTab !== "json") return;
    if (!force && document.activeElement === $("json-editor")) return;
    $("json-editor").value = JSON.stringify(state.recipe, null, 2);
  }

  function setRtDirty(dirty) {
    state.rtDirty = !!dirty;
    $("rt-dirty-hint").hidden = !state.rtDirty;
    $("btn-apply-rt").classList.toggle("btn-dirty", state.rtDirty);
  }

  function syncSettings() {
    const f = state.recipe.frame, p = state.recipe.process;
    for (const [id, k] of Object.entries(FRAME_BIND)) if (document.activeElement !== $(id)) $(id).value = String(f[k] ?? 0);
    for (const [id, k] of Object.entries(PROC_BIND)) if (document.activeElement !== $(id)) $(id).value = String(p[k] ?? "");
    if (document.activeElement !== $("p-pin")) $("p-pin").value = String(p.makita_pin ?? 0);
    updatePinHint();
    renderPlaneSelect();
    $("f-rottcp").checked = !!f.rotate_tcp_with_frame;
    if (document.activeElement !== $("f-tool")) $("f-tool").value = String(kinModel().tool);
    if (document.activeElement !== $("p-blend")) $("p-blend").value = p.blend_mm === null || p.blend_mm === undefined ? "" : String(p.blend_mm);
    if (document.activeElement !== $("p-chord")) $("p-chord").value = String(p.chord_tol_mm);
    $("p-chord-val").textContent = `${fmt(p.chord_tol_mm, 2)} mm`;
    $("p-auto-z").checked = !!p.auto_approach_exit;
    if (document.activeElement !== $("p-appr-z")) $("p-appr-z").value = String(p.approach_z_mm);
    $("p-appr-z").disabled = !p.auto_approach_exit;
    document.querySelectorAll("#frame-mode button").forEach((b) => {
      const on = b.dataset.mode === f.mode;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", String(on));
    });
    $("settings").querySelector(".drawer-body").className = `drawer-body frame-${f.mode}`;
    $("frame-hint").textContent = FRAME_HINTS[f.mode] || "";
  }

  function eulerZYXFromBasis(ux, uy, uz) {
    // R = [ux, uy, uz] (colunas): extrai Rx, Ry, Rz em graus (R = Rz·Ry·Rx)
    const sy = Math.max(-1, Math.min(1, -ux[2]));
    const cy = Math.hypot(ux[0], ux[1]);
    let rx, ry, rz;
    if (cy > 1e-7) {
      rx = Math.atan2(uy[2], uz[2]);
      ry = Math.atan2(sy, cy);
      rz = Math.atan2(ux[1], ux[0]);
    } else {
      rx = 0;
      ry = Math.sign(sy || 1) * (Math.PI / 2);
      rz = Math.atan2(-uy[0], uy[1]);
    }
    const wrap = (d) => {
      const a = ((((d * 180) / Math.PI) + 180) % 360 + 360) % 360 - 180;
      return Math.abs(a + 180) < 1e-4 ? 180 : +a.toFixed(2);
    };
    return [wrap(rx), wrap(ry), wrap(rz)];
  }

  function frameMatchesPlane(f, p) {
    const eq = (a, b) => Math.abs((+a || 0) - (+b || 0)) < 0.05;
    if (p.mode === "base") return f.mode === "base" && eq(f.z, p.z);
    return f.mode === p.mode && eq(f.x, p.x) && eq(f.y, p.y) && eq(f.z, p.z)
      && eq(f.rx, p.rx) && eq(f.ry, p.ry) && eq(f.rz, p.rz);
  }

  function builtinPlanes() {
    return [
      { slug: "__base__", name: "Plano da Base", mode: "base", x: 0, y: 0, z: -13.7, rx: 0, ry: 0, rz: 0, builtin: true },
    ];
  }

  function renderPlaneSelect() {
    const sel = $("plane-select");
    if (!sel || !state.recipe) return;
    const f = state.recipe.frame;
    const all = [...builtinPlanes(), ...(state.savedPlanes || [])];
    const matched = all.find((p) => frameMatchesPlane(f, p));
    sel.replaceChildren();
    for (const p of all) {
      const coords = p.mode === "base"
        ? `Z ${fmt(p.z, 1)} mm`
        : `${fmt(p.x, 1)}, ${fmt(p.y, 1)}, ${fmt(p.z, 1)} mm`;
      sel.appendChild(el("option", { text: `${p.name} (${coords})`, attrs: { value: p.slug } }));
    }
    if (!matched) {
      sel.appendChild(el("option", { text: "Personalizado (atual)", attrs: { value: "__custom__" } }));
      sel.value = "__custom__";
    } else {
      sel.value = matched.slug;
    }
    const delBtn = $("btn-plane-del");
    if (delBtn) delBtn.disabled = !matched || !!matched.builtin;
    const hint = $("plane-active-hint");
    if (hint) {
      hint.textContent = matched
        ? `Ativo: ${matched.name}${matched.builtin ? "" : " (salvo)"}`
        : "Ativo: coordenadas personalizadas nos campos abaixo.";
    }
  }

  async function loadSavedPlanes() {
    try {
      const res = await api("GET", "/planes");
      state.savedPlanes = Array.isArray(res.planes) ? res.planes : [];
    } catch {
      state.savedPlanes = [];
    }
    renderPlaneSelect();
  }

  function syncFiducialForm() {
    const c = state.fiducialConfig;
    if (!c) return;
    if ($("fid-mount-mode")) $("fid-mount-mode").value = c.mount_mode || "eye_in_hand";
    if ($("fid-dict")) $("fid-dict").value = c.dictionary || "DICT_4X4_50";
    if ($("fid-anchor")) $("fid-anchor").value = c.origin_anchor || "c0";
    if ($("fid-id")) $("fid-id").value = String(c.marker_id ?? 0);
    if ($("fid-size")) $("fid-size").value = String(c.marker_size_mm ?? 50);
    if ($("fid-planar-lock")) $("fid-planar-lock").checked = c.planar_lock !== false;
    if ($("fid-lock-z")) $("fid-lock-z").checked = c.lock_z !== false;
    if ($("fid-table-z")) $("fid-table-z").value = String(c.table_z_mm ?? -13.7);
    if ($("fid-max-shift")) $("fid-max-shift").value = String(c.max_shift_mm ?? 250);
    const sp = c.sensor_pose || {};
    if ($("fid-sx")) $("fid-sx").value = String(sp.x ?? -100);
    if ($("fid-sy")) $("fid-sy").value = String(sp.y ?? 0);
    if ($("fid-sz")) $("fid-sz").value = String(sp.z ?? -62);
    if ($("fid-srx")) $("fid-srx").value = String(sp.rx ?? 0);
    if ($("fid-sry")) $("fid-sry").value = String(sp.ry ?? 0);
    if ($("fid-srz")) $("fid-srz").value = String(sp.rz ?? 0);
    if ($("vis-aruco-mm") && c.marker_size_mm) $("vis-aruco-mm").value = String(c.marker_size_mm);
    if ($("vis-origin-anchor") && c.origin_anchor) $("vis-origin-anchor").value = c.origin_anchor;
  }

  async function loadFiducialConfig() {
    try {
      const res = await api("GET", "/fiducial/config");
      state.fiducialConfig = res.config || null;
      syncFiducialForm();
    } catch {
      state.fiducialConfig = null;
    }
  }

  async function saveFiducialConfig() {
    try {
      const payload = {
        mount_mode: $("fid-mount-mode")?.value || "eye_in_hand",
        dictionary: $("fid-dict")?.value || "DICT_4X4_50",
        origin_anchor: $("fid-anchor")?.value || "c0",
        marker_id: parseInt($("fid-id")?.value || "0", 10) || 0,
        marker_size_mm: parseFloat($("fid-size")?.value || "50") || 50,
        planar_lock: !!$("fid-planar-lock")?.checked,
        lock_z: !!$("fid-lock-z")?.checked,
        table_z_mm: parseFloat($("fid-table-z")?.value || "-13.7"),
        max_shift_mm: parseFloat($("fid-max-shift")?.value || "250") || 250,
        sensor_pose: {
          x: parseFloat($("fid-sx")?.value || "0") || 0,
          y: parseFloat($("fid-sy")?.value || "0") || 0,
          z: parseFloat($("fid-sz")?.value || "0") || 0,
          rx: parseFloat($("fid-srx")?.value || "0") || 0,
          ry: parseFloat($("fid-sry")?.value || "0") || 0,
          rz: parseFloat($("fid-srz")?.value || "0") || 0,
        },
      };
      const res = await api("POST", "/fiducial/config", payload);
      state.fiducialConfig = res.config;
      syncFiducialForm();
      if ($("fid-cfg-status")) $("fid-cfg-status").textContent = "Calibração do sensor salva.";
      toast("Calibração do sensor salva.");
    } catch (err) {
      if ($("fid-cfg-status")) $("fid-cfg-status").textContent = err.message;
      toast(err.message, true);
    }
  }

  async function syncPlaneFromFiducial(opts = {}) {
    try {
      const res = await api("POST", "/fiducial/sync-plane", opts);
      await loadSavedPlanes();
      if (res.plane) {
        applyPlaneObject(res.plane);
      }
      state.lastFiducialDelta = res.delta || null;
      const d = res.delta;
      const deltaTxt = d
        ? `Plano "${res.plane.name}" sincronizado · ΔX ${fmt(d.dx, 1)}, ΔY ${fmt(d.dy, 1)} mm, ΔRz ${fmt(d.drz, 1)}°`
        : `Plano "${res.plane?.name || "ArUco"}" sincronizado (${res.mount_mode})`;
      if ($("fiducial-delta-lbl")) {
        $("fiducial-delta-lbl").textContent = deltaTxt;
        $("fiducial-delta-lbl").hidden = false;
      }
      if ($("fid-cfg-status")) $("fid-cfg-status").textContent = deltaTxt;
      toast(deltaTxt);
      return res;
    } catch (err) {
      if ($("fiducial-delta-lbl")) {
        $("fiducial-delta-lbl").textContent = err.message;
        $("fiducial-delta-lbl").hidden = false;
      }
      toast(err.message, true, 5000);
      return null;
    }
  }

  function applyPlaneObject(p) {
    if (!p || !state.recipe) return;
    state.recipe.frame.mode = p.mode || "plane_6d";
    state.recipe.frame.x = Number(p.x) || 0;
    state.recipe.frame.y = Number(p.y) || 0;
    state.recipe.frame.z = Number(p.z) || 0;
    state.recipe.frame.rx = Number(p.rx) || 0;
    state.recipe.frame.ry = Number(p.ry) || 0;
    state.recipe.frame.rz = Number(p.rz) || 0;
    syncSettings();
    changed({ immediate: true });
    setTimeout(() => fitView(), 160);
  }

  function bindSettings() {
    document.querySelectorAll(".cfg-tab").forEach((b) => {
      b.addEventListener("click", () => setConfigTab(b.dataset.cfgTab));
    });
    $("settings-backdrop").addEventListener("click", () => setSettingsOpen(false));

    const fillPlaneAddFields = (pose) => {
      if (!pose) return;
      $("pa-x").value = String(+(Number(pose.x || 0).toFixed(2)));
      $("pa-y").value = String(+(Number(pose.y || 0).toFixed(2)));
      $("pa-z").value = String(+(Number(pose.z || 0).toFixed(2)));
      $("pa-rx").value = String(+(Number(pose.rx || 0).toFixed(2)));
      $("pa-ry").value = String(+(Number(pose.ry || 0).toFixed(2)));
      $("pa-rz").value = String(+(Number(pose.rz || 0).toFixed(2)));
    };
    const update3PtStatus = () => {
      const { o, x, y } = state.plane3pt;
      $("btn-p3-o").classList.toggle("captured", !!o);
      $("btn-p3-x").classList.toggle("captured", !!x);
      $("btn-p3-y").classList.toggle("captured", !!y);
      const pts = [o ? "O ✓" : "O", x ? "+X ✓" : "+X", y ? "+Y ✓" : "+Y"].join(" · ");
      $("plane-3pt-status").textContent = `Pontos capturados: ${pts}`;
      if (o && x && y) {
        const vx = sub(x, o), vy0 = sub(y, o);
        if (Math.hypot(...vx) < 1 || Math.hypot(...vy0) < 1) {
          $("plane-extract-status").className = "hint warn";
          $("plane-extract-status").textContent = "Pontos muito próximos (< 1 mm) para calibrar o plano.";
          return;
        }
        const ux = norm(vx);
        const uzRaw = cross(ux, vy0);
        if (Math.hypot(...uzRaw) < 1e-4) {
          $("plane-extract-status").className = "hint warn";
          $("plane-extract-status").textContent = "Os 3 pontos estão colineares; escolha um ponto +Y fora da reta O→+X.";
          return;
        }
        const uz = norm(uzRaw);
        const uy = cross(uz, ux);
        const [rx, ry, rz] = eulerZYXFromBasis(ux, uy, uz);
        fillPlaneAddFields({ x: o[0], y: o[1], z: o[2], rx, ry, rz });
        $("plane-extract-status").className = "hint";
        $("plane-extract-status").textContent = `Plano calibrado pelos 3 pontos do manipulador (Rx ${rx}°, Ry ${ry}°, Rz ${rz}°).`;
      }
    };

    $("plane-select").addEventListener("change", () => {
      const slug = $("plane-select").value;
      if (slug === "__custom__") return;
      const all = [...builtinPlanes(), ...(state.savedPlanes || [])];
      const found = all.find((p) => p.slug === slug);
      if (found) {
        applyPlaneObject(found);
        toast(`Plano ativo: ${found.name}`);
      }
    });
    $("btn-plane-del").addEventListener("click", async () => {
      const slug = $("plane-select").value;
      if (!slug || slug.startsWith("__")) return;
      try {
        await api("DELETE", `/planes/${encodeURIComponent(slug)}`);
        await loadSavedPlanes();
        toast("Plano removido.");
      } catch (err) { toast(err.message, true); }
    });
    $("btn-plane-add").addEventListener("click", () => {
      const box = $("plane-add-box");
      const opening = box.hidden;
      box.hidden = !opening;
      if (opening) {
        $("plane-add-name").value = "";
        $("plane-extract-status").className = "hint";
        $("plane-extract-status").textContent = "Informe o nome do plano e extraia do manipulador ou preencha as coordenadas.";
        fillPlaneAddFields(state.recipe.frame);
        state.plane3pt = { o: null, x: null, y: null };
        $("plane-3pt-box").hidden = true;
        $("btn-plane-3pt-toggle").setAttribute("aria-expanded", "false");
        update3PtStatus();
        setTimeout(() => $("plane-add-name").focus(), 20);
      }
    });
    $("btn-plane-cancel").addEventListener("click", () => { $("plane-add-box").hidden = true; });
    $("btn-plane-3pt-toggle").addEventListener("click", () => {
      const box = $("plane-3pt-box");
      box.hidden = !box.hidden;
      $("btn-plane-3pt-toggle").setAttribute("aria-expanded", String(!box.hidden));
      update3PtStatus();
    });
    const capturePt = (slot) => {
      const p = state.status?.live_pose;
      if (!p) { toast("Sem pose do manipulador no momento.", true); return; }
      state.plane3pt[slot] = [p.x, p.y, p.z];
      update3PtStatus();
    };
    $("btn-p3-o").addEventListener("click", () => capturePt("o"));
    $("btn-p3-x").addEventListener("click", () => capturePt("x"));
    $("btn-p3-y").addEventListener("click", () => capturePt("y"));
    $("btn-plane-extract").addEventListener("click", async () => {
      const name = $("plane-add-name").value.trim();
      if (!name) {
        toast("Digite o nome do plano antes de extrair.", true);
        $("plane-add-name").focus();
        return;
      }
      try {
        const res = await api("POST", "/planes/extract", { name });
        const stEl = $("plane-extract-status");
        if (res.found_by_name && res.plane) {
          fillPlaneAddFields(res.plane);
          stEl.className = "hint";
          stEl.textContent = res.message;
        } else if (res.live_pose) {
          fillPlaneAddFields(res.live_pose);
          stEl.className = "hint warn";
          stEl.textContent = res.message;
        } else {
          stEl.className = "hint warn";
          stEl.textContent = res.message;
        }
      } catch (err) { toast(err.message, true); }
    });
    $("btn-plane-save").addEventListener("click", async () => {
      const name = $("plane-add-name").value.trim();
      if (!name) {
        toast("Informe o nome do plano.", true);
        $("plane-add-name").focus();
        return;
      }
      const x = parseFloat($("pa-x").value) || 0;
      const y = parseFloat($("pa-y").value) || 0;
      const z = parseFloat($("pa-z").value) || 0;
      const rx = parseFloat($("pa-rx").value) || 0;
      const ry = parseFloat($("pa-ry").value) || 0;
      const rz = parseFloat($("pa-rz").value) || 0;
      const mode = Math.abs(rx) > 0.01 || Math.abs(ry) > 0.01 ? "plane_6d" : "local_2d";
      try {
        const res = await api("POST", "/planes", { name, mode, x, y, z, rx, ry, rz, source: "studio" });
        await loadSavedPlanes();
        applyPlaneObject(res.plane);
        $("plane-add-box").hidden = true;
        toast(`Plano “${res.plane.name}” salvo e ativado.`);
      } catch (err) { toast(err.message, true); }
    });

    if ($("btn-fid-save")) $("btn-fid-save").addEventListener("click", saveFiducialConfig);
    if ($("btn-fid-sim-shift")) {
      $("btn-fid-sim-shift").addEventListener("click", () => {
        syncPlaneFromFiducial({ simulate_table_shift: { dx: 35, dy: -15, dz: 0, drz: 4 } });
      });
    }

    for (const [id, k] of Object.entries(FRAME_BIND)) {
      $(id).addEventListener("input", () => {
        const n = parseFloat($(id).value);
        if (!Number.isFinite(n)) return;
        state.recipe.frame[k] = n;
        changed();
      });
    }
    for (const [id, k] of Object.entries(PROC_BIND)) {
      $(id).addEventListener("input", () => {
        const n = parseFloat($(id).value);
        if (!Number.isFinite(n)) return;
        state.recipe.process[k] = n;
        if (k === "acc_mm_s2") {
          const maxAcc = state.status?.safety_limits?.max_linear_acc_mm_s2 || state.compiled?.safety_limits?.max_linear_acc_mm_s2 || 500;
          state.recipe.process.approach_acc_mm_s2 = Math.min(state.recipe.process.approach_acc_mm_s2 || 300, maxAcc);
        }
        if (k === "pre_press_s") syncDepositionControls();
        if (k === "makita_pin") updateMakitaOutputPill();
        changed({ rerender: k === "cutoff_pct" });
      });
    }
    $("p-pin").addEventListener("input", () => {
      const n = parseInt($("p-pin").value, 10);
      if (Number.isInteger(n) && n >= 0 && n <= 15) {
        state.recipe.process.makita_pin = n;
        updateMakitaOutputPill();
        changed();
      }
      updatePinHint();
    });
    $("f-rottcp").addEventListener("change", () => { state.recipe.frame.rotate_tcp_with_frame = $("f-rottcp").checked; changed(); });
    $("f-tool").addEventListener("input", () => {
      const n = parseFloat($("f-tool").value);
      if (!Number.isFinite(n) || n < 0 || n > 800) return;
      state.recipe.robot_model = { ...(state.recipe.robot_model || {}), tool_length_mm: n };
      state.kin.rig = null;
      state.kin.track = null;
      lastLiveKey = "";
      if (state.status) { try { updateLiveArm(state.status); } catch { /* ignore */ } }
      syncJsonEditorIfOpen();
      requestRender();
    });
    $("p-blend").addEventListener("input", () => {
      const v = $("p-blend").value.trim();
      if (v === "") {
        state.recipe.process.blend_mm = null;
        changed();
        return;
      }
      const n = parseFloat(v);
      if (!Number.isFinite(n) || n < 0) return;
      state.recipe.process.blend_mm = n;
      changed();
    });
    $("p-chord").addEventListener("input", () => {
      const n = parseFloat($("p-chord").value);
      if (!Number.isFinite(n)) return;
      state.recipe.process.chord_tol_mm = n;
      $("p-chord-val").textContent = `${fmt(n, 2)} mm`;
      changed();
    });
    $("p-auto-z").addEventListener("change", () => {
      state.recipe.process.auto_approach_exit = $("p-auto-z").checked;
      $("p-appr-z").disabled = !state.recipe.process.auto_approach_exit;
      changed();
    });
    $("p-appr-z").addEventListener("input", () => {
      const n = parseFloat($("p-appr-z").value);
      if (!Number.isFinite(n) || n < 0) return;
      state.recipe.process.approach_z_mm = n;
      state.recipe.process.exit_z_mm = n;
      changed();
    });
    document.querySelectorAll("#frame-mode button").forEach((b) => {
      b.addEventListener("click", () => {
        state.recipe.frame.mode = b.dataset.mode;
        syncSettings();
        changed();
        setTimeout(() => fitView(), 160);
      });
    });
    $("btn-capture-tcp").addEventListener("click", () => {
      const p = state.status?.live_pose;
      if (!p) { toast("Sem pose do robô no momento.", true); return; }
      if (state.recipe.frame.mode === "base") {
        state.recipe.frame.z = +p.z.toFixed(1);
        syncSettings(); changed();
        toast(`Altura Z da mesa = TCP atual (${p.z.toFixed(1)} mm)`);
      } else {
        Object.assign(state.recipe.frame, { x: +p.x.toFixed(1), y: +p.y.toFixed(1), z: +p.z.toFixed(1) });
        syncSettings(); changed();
        toast(`Origem = TCP atual (${p.x.toFixed(1)}, ${p.y.toFixed(1)}, ${p.z.toFixed(1)})`);
      }
    });

    // Ponte & Teach Pendant (com dirty tracking e validação cliente antes do POST /config)
    $("rt-speed").addEventListener("input", () => setRtDirty(true));
    $("rt-batch").addEventListener("input", () => setRtDirty(true));
    $("btn-apply-rt").addEventListener("click", async () => {
      const speedRaw = $("rt-speed").value.trim();
      const batchRaw = $("rt-batch").value.trim();
      const speed = parseFloat(speedRaw);
      const batch = Number(batchRaw);
      if (!speedRaw || !Number.isFinite(speed) || speed < 1 || speed > 100) {
        toast("Speed do Pendant deve estar entre 1 e 100%.", true);
        $("rt-speed").focus();
        return;
      }
      if (!batchRaw || !Number.isInteger(batch) || !(batch === 0 || (batch >= 2 && batch <= 16))) {
        toast("Poses por lote deve ser 0 (sem lote) ou inteiro entre 2 e 16.", true);
        $("rt-batch").focus();
        return;
      }
      try {
        const res = await api("POST", "/config", { speed_override_pct: speed, modbus_batch_max_poses: batch });
        setRtDirty(false);
        toast(`Ponte atualizada: Speed ${res.speed_override_pct}% · lote ${res.batch_max_poses}`);
        await pollStatus();
        compileNow(true);
      } catch (err) { toast(err.message, true); }
    });

    $("btn-apply-json").addEventListener("click", () => {
      try {
        const parsed = JSON.parse($("json-editor").value);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("O JSON deve ser um objeto com 'objects'.");
        loadRecipe(parsed, true);
        $("json-status").textContent = "Aplicado.";
      } catch (err) { $("json-status").textContent = `Erro: ${err.message}`; }
    });
  }

  function syncLoop() {
    const L = state.recipe.loop;
    for (const [id, k] of [["loop-count", "count"], ["loop-dx", "dx"], ["loop-dy", "dy"], ["loop-dz", "dz"]]) {
      if (document.activeElement !== $(id)) $(id).value = String(L[k] ?? 0);
    }
    const cnt = +(L.count || 1);
    const badge = $("rail-more-badge");
    if (badge) {
      badge.textContent = `×${cnt}`;
      badge.hidden = cnt <= 1;
    }
    if (cnt > 1 && $("rail-more")) $("rail-more").open = true;
  }
  function bindLoop() {
    const setCount = (n) => { state.recipe.loop.count = Math.max(1, Math.min(100, Math.round(n) || 1)); syncLoop(); changed(); };
    document.querySelectorAll("[data-loop]").forEach((b) => b.addEventListener("click", () => setCount((state.recipe.loop.count || 1) + parseInt(b.dataset.loop, 10))));
    $("loop-count").addEventListener("change", () => setCount(parseFloat($("loop-count").value)));
    for (const [id, k] of [["loop-dx", "dx"], ["loop-dy", "dy"], ["loop-dz", "dz"]]) {
      $(id).addEventListener("input", () => { const n = parseFloat($(id).value); if (Number.isFinite(n)) { state.recipe.loop[k] = n; changed(); } });
    }
  }

  const WAIT_PRESETS = [0, 0.1, 0.25, 0.5, 1, 1.5, 2, 3, 5];
  const fmtWait = (v) => String(Math.round(Number(v) * 1000) / 1000).replace(".", ",");

  function syncDepositionControls() {
    if (!state.recipe) return;
    const proc = state.recipe.process || {};
    const on = !!proc.use_makita;
    $("makita-master").checked = on;
    const box = $("deposition-box");
    if (box) box.classList.toggle("active", on);
    const sub = $("makita-master-sub");
    if (sub) {
      sub.textContent = on
        ? "Liga no 1º ponto, ativa Wait e desliga no fim"
        : "Não depositar — apenas movimentar o robô";
    }
    const waitRow = $("deposition-wait-row");
    if (waitRow) waitRow.classList.toggle("disabled", !on);

    const wVal = Math.max(0, Math.min(1000, Number(proc.pre_press_s ?? 0.25)));
    const sel = $("makita-wait-select");
    const custOpt = $("makita-wait-custom-opt");
    const custWrap = $("makita-wait-custom-wrap");
    const custIn = $("makita-wait-custom");
    const editBtn = $("makita-wait-edit");
    const applyBtn = $("makita-wait-apply");
    const match = WAIT_PRESETS.find((v) => Math.abs(v - wVal) < 1e-4);
    const useCustom = state.waitCustomOpen || state.waitUsingCustom || match === undefined;

    if (custOpt) {
      custOpt.textContent = useCustom ? `${fmtWait(wVal)} s (Outro)` : "Outro…";
    }
    if (sel) {
      sel.disabled = !on;
      sel.value = useCustom ? "custom" : String(match);
    }
    if (custWrap) custWrap.hidden = !state.waitCustomOpen;
    if (editBtn) {
      editBtn.hidden = state.waitCustomOpen || !useCustom;
      editBtn.disabled = !on;
    }
    if (applyBtn) applyBtn.disabled = !on;
    if (custIn) {
      custIn.disabled = !on;
      if (!state.waitCustomOpen && document.activeElement !== custIn) custIn.value = String(wVal);
    }
  }

  function updateMakitaOutputPill() {
    const pill = $("makita-do-pill");
    const txt = $("makita-do-text");
    if (!pill || !txt) return;
    const pin = state.recipe?.process?.makita_pin ?? 0;
    let on = false;
    let phase = "";
    if (simActive()) {
      const smp = simSample(state.sim.t);
      on = !!(smp && smp.s && smp.s.makita_on);
      if (on) phase = smp.s.kind === "dwell" ? " · Wait" : " · Dep.";
    } else {
      on = !!state.status?.makita_on;
    }
    pill.className = `makita-do-pill ${on ? "on" : "off"}`;
    txt.textContent = `Makita ${on ? "ON" : "OFF"}${phase}`;
    pill.title = `Saída digital (DO ${pin}) da pistola Makita: ${on ? "ATIVA" : "DESATIVADA"}${phase}`;
  }

  function syncAllFromState() {
    if ($("recipe-name")) $("recipe-name").value = state.recipe.name;
    syncDepositionControls();
    updateMakitaOutputPill();
    syncSettings();
    syncLoop();
    renderSequence();
    renderInspector();
    syncJsonEditorIfOpen();
  }

  // =====================================================================================
  // Linha do tempo (simulação)
  // =====================================================================================
  const KIND_TEXT = {
    travel: "deslocando pelo ar", approach: "descendo até o início", exit: "subindo",
    seal: "percorrendo a forma", arc: "percorrendo o arco", tail: "final com a pistola já desligada", dwell: "pausa",
  };
  function rebuildTimeline() {
    const keys = [];
    let t = 0;
    for (const s of state.compiled?.segments || []) {
      const pts = s.points_base;
      if (!pts.length) continue;
      if (s.kind === "dwell") {
        keys.push({ t, p: pts[0], s });
        t += s.duration_s || 0;
        keys.push({ t, p: pts[0], s });
        continue;
      }
      const v = Math.max(1, s.vel_mm_s || 30);
      for (let i = 0; i < pts.length; i++) {
        if (i > 0) t += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1], pts[i][2] - pts[i - 1][2]) / v;
        keys.push({ t, p: pts[i], s });
      }
    }
    const sim = state.sim;
    sim.keys = keys;
    sim.total = t;
    sim.t = Math.min(sim.t, t);
    if (!keys.length) sim.playing = false;
    state.kin.track = null;
    const prevRig = state.kin.rig;
    const nextRig = computeRig();
    state.kin.rig = nextRig;
    if (!sameRig(prevRig, nextRig)) {
      lastLiveKey = "";
      if (state.status) { try { updateLiveArm(state.status); } catch { /* ignore */ } }
    }
    updateTimelineUI();
  }

  // =====================================================================================
  // Braço HCR-14 (modelo cinemático em kinematics.js)
  // =====================================================================================
  const KIN = window.HCR14Kin;
  function kinModel() {
    const tool = +(state.recipe.robot_model?.tool_length_mm ?? KIN.DEFAULT_MODEL.tool);
    return { ...KIN.DEFAULT_MODEL, tool: Number.isFinite(tool) ? tool : KIN.DEFAULT_MODEL.tool };
  }
  function targetRot() {
    const f = state.recipe.frame;
    const Rtcp = KIN.rotZYX(+f.tcp_rx || 0, +f.tcp_ry || 0, +f.tcp_rz || 0);
    if (!f.rotate_tcp_with_frame || f.mode === "base") return Rtcp;
    return KIN.m3mul(frameJS().R, Rtcp);
  }
  // Escala fixa canônica da célula HCR-14 + Bancada de Selagem (710 × 1580 mm CAD -> 511,2 × 1137,6 mm em cena).
  // Garante que robô, pedestal e bancada mantenham tamanho e proporções invariantes entre Trajeto, CAD, Câmera e Perfilômetro.
  const CELL_FIXED_SCALE = 0.72;
  // Deslocamento do centro da bancada em relação ao canto fiducial ArUco C0=(0,0,0) no frame {M}:
  // ancora C0 no canto superior-esquerdo da área útil do tampo (+X na profundidade, -Y ao longo do comprimento),
  // mantendo as placas metálicas e fendas (X > 0, Y < 0) centradas na mesa.
  const FIDUCIAL_CORNER_OFFSET = { fwd: 185, side: -435 };

  function isFiducialCornerScene() {
    const fid = state.scene?.fiducial;
    if (!fid || !fid.detected) return false;
    return String(fid.origin_mode || "fiducial").toLowerCase() !== "image_center";
  }

  function fiducialBenchOffset(fid) {
    const anc = String(fid?.origin_anchor || "c0").toLowerCase() === "center"
      ? 0.5 * (Number(fid?.marker_size_mm) || 50)
      : 0;
    return { fwd: FIDUCIAL_CORNER_OFFSET.fwd - anc, side: FIDUCIAL_CORNER_OFFSET.side + anc };
  }

  function computeRig() {
    const real = kinModel();
    const fr = frameJS();
    const origin = fr.toBase(0, 0, 0);
    const S = CELL_FIXED_SCALE;
    const reach = 1425 * S;
    // Respeita real.tool para que editar #f-tool reflita no desenho e no diagnóstico
    const model = { d1: real.d1 * S, a2: real.a2 * S, a3: real.a3 * S, d4: real.d4 * S, d5: real.d5 * S, d6: real.d6 * S, tool: Math.max(60, real.tool) * S };

    let benchCenter = origin;
    let dx, dy;
    if (isFiducialCornerScene()) {
      const fx = fr.mode === "base" ? 1 : fr.R[0][0];
      const fy = fr.mode === "base" ? 0 : fr.R[1][0];
      const fl = Math.hypot(fx, fy) || 1;
      const fwd = [fx / fl, fy / fl];
      const side = [-fwd[1], fwd[0]];
      const off = fiducialBenchOffset(state.scene.fiducial);
      benchCenter = [
        origin[0] + fwd[0] * off.fwd + side[0] * off.side,
        origin[1] + fwd[1] * off.fwd + side[1] * off.side,
        origin[2],
      ];
      dx = -fwd[0];
      dy = -fwd[1];
    } else {
      dx = -origin[0];
      dy = -origin[1];
      const L = Math.hypot(dx, dy);
      if (L < 1) { dx = -1; dy = 0; } else { dx /= L; dy /= L; }
    }
    const B = [benchCenter[0] + dx * 0.55 * reach, benchCenter[1] + dy * 0.55 * reach, benchCenter[2]];
    const seed = KIN.SEED_DEG.map((v) => (v * Math.PI) / 180);
    seed[0] = Math.atan2(-dy, -dx) + (8 * Math.PI) / 180;
    return { S, B, model, reach, seed, benchCenter };
  }
  function sameRig(a, b) {
    if (!a || !b) return false;
    const ac = a.benchCenter || a.B, bc = b.benchCenter || b.B;
    return Math.abs(a.S - b.S) < 1e-9
      && Math.abs(a.model.tool - b.model.tool) < 1e-9
      && Math.abs(a.B[0] - b.B[0]) < 1e-6
      && Math.abs(a.B[1] - b.B[1]) < 1e-6
      && Math.abs(a.B[2] - b.B[2]) < 1e-6
      && Math.abs(ac[0] - bc[0]) < 1e-6
      && Math.abs(ac[1] - bc[1]) < 1e-6
      && Math.abs(ac[2] - bc[2]) < 1e-6;
  }
  function visRig() {
    if (!state.kin.rig) state.kin.rig = computeRig();
    return state.kin.rig;
  }
  function ikRig(p, RT, q, iters) {
    const R = visRig();
    return KIN.ik(R.model, [p[0] - R.B[0], p[1] - R.B[1], p[2] - R.B[2]], RT, q, iters);
  }

  function jointTrack() {
    if (state.kin.track) return state.kin.track;
    const RT = targetRot();
    const out = [];
    let q = visRig().seed.slice();
    let bad = 0;
    const keys = state.sim.keys;
    const push = (t, p, s) => {
      const r = ikRig(p, RT, q, out.length ? 25 : 150);
      q = r.q;
      if (!r.ok) bad += 1;
      out.push({ t, q: r.q, ok: r.ok, s });
    };
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      if (i > 0) {
        const a = keys[i - 1];
        const d = Math.hypot(k.p[0] - a.p[0], k.p[1] - a.p[1], k.p[2] - a.p[2]);
        const n = Math.min(60, Math.floor(d / 8));
        for (let j = 1; j <= n; j++) {
          const u = j / (n + 1);
          push(a.t + (k.t - a.t) * u, [a.p[0] + (k.p[0] - a.p[0]) * u, a.p[1] + (k.p[1] - a.p[1]) * u, a.p[2] + (k.p[2] - a.p[2]) * u], k.s);
        }
      }
      push(k.t, k.p, k.s);
    }
    state.kin.track = { pts: out, bad };
    return state.kin.track;
  }
  function simJoints(t) {
    const tr = jointTrack().pts;
    if (!tr.length) return null;
    if (t <= tr[0].t) return { q: tr[0].q, ok: tr[0].ok };
    let lo = 0, hi = tr.length - 1;
    if (t >= tr[hi].t) return { q: tr[hi].q, ok: tr[hi].ok };
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (tr[m].t <= t) lo = m; else hi = m; }
    const a = tr[lo], b = tr[hi];
    const u = b.t > a.t ? (t - a.t) / (b.t - a.t) : 1;
    return { q: a.q.map((v, i) => v + (b.q[i] - v) * u), ok: a.ok && b.ok };
  }

  const HCR_COLORS = {
    black: [54, 57, 64], darkCap: [34, 36, 42], orange: [242, 108, 26], ring: [24, 25, 28], accent: [242, 108, 26],
    steel: [184, 190, 198], steelDark: [122, 128, 138], led: [52, 211, 120],
    redHead: [210, 34, 38], redDark: [158, 22, 26],
    makita: [0, 138, 148], makitaDark: [0, 96, 104], rubber: [38, 41, 46],
    clear: [224, 231, 238], tube: [164, 172, 180], nozzle: [240, 244, 248],
    camBody: [42, 46, 54], camBezel: [26, 30, 36], camLens: [22, 25, 30], camGlass: [16, 56, 88], camAccent: [0, 122, 184],
  };
  const ghostCanvas = document.createElement("canvas");
  const trigCache = new Map();
  function trig(n) {
    let t = trigCache.get(n);
    if (!t) {
      t = [[], []];
      for (let i = 0; i < n; i++) { t[0].push(Math.cos((2 * Math.PI * i) / n)); t[1].push(Math.sin((2 * Math.PI * i) / n)); }
      trigCache.set(n, t);
    }
    return t;
  }
  const shade = (c, k) => c.map((v) => Math.round(v * k));
  function basisFor(axis) {
    const a = norm(axis);
    const t = Math.abs(a[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
    const u = norm(cross(a, t));
    return [a, u, cross(a, u)];
  }
  function lodSegments(p0, p1, r) {
    const b = camBasis;
    const mid = [(p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2, (p0[2] + p1[2]) / 2];
    const z = dot(sub(mid, b.eye), b.f);
    if (z < 1) return 8;
    const px = (r * b.focal) / z;
    return Math.max(8, Math.min(24, Math.round(px / 2) * 2));
  }
  function cylinderPolys(out, p0, p1, r0, r1, color, opts = {}) {
    const ax = sub(p1, p0);
    const len = Math.hypot(ax[0], ax[1], ax[2]);
    if (len < 1e-6) return;
    const [a, u, v] = basisFor(ax);
    const n = opts.seg || lodSegments(p0, p1, Math.max(r0, r1));
    const [cs, sn] = trig(n);
    const ringA = new Array(n), ringB = new Array(n), dirs = new Array(n);
    for (let i = 0; i < n; i++) {
      const d = [u[0] * cs[i] + v[0] * sn[i], u[1] * cs[i] + v[1] * sn[i], u[2] * cs[i] + v[2] * sn[i]];
      dirs[i] = d;
      ringA[i] = [p0[0] + d[0] * r0, p0[1] + d[1] * r0, p0[2] + d[2] * r0];
      ringB[i] = [p1[0] + d[0] * r1, p1[1] + d[1] * r1, p1[2] + d[2] * r1];
    }
    const slope = (r0 - r1) / len;
    const gloss = opts.gloss ?? 0.35, alpha = opts.alpha ?? 1;
    for (let i = 0; i < n; i++) {
      const j = (i + 1) % n;
      const dm = norm(add(dirs[i], dirs[j]));
      out.push({ pts: [ringA[i], ringA[j], ringB[j], ringB[i]], n: norm(add(dm, mul(a, slope))), color, gloss, alpha });
    }
    if (opts.cap0 !== false) out.push({ pts: ringA.slice().reverse(), n: mul(a, -1), color: opts.capColor || color, gloss: 0.2, alpha });
    if (opts.cap1 !== false) out.push({ pts: ringB, n: a, color: opts.capColor || color, gloss: 0.2, alpha });
  }
  function _pushOrientedPoly(out, pts, n, color, gloss, alpha) {
    const e1 = sub(pts[1], pts[0]), e2 = sub(pts[2], pts[0]);
    const cr = cross(e1, e2);
    const oriented = dot(cr, n) >= 0 ? pts : pts.slice().reverse();
    out.push({ pts: oriented, n, color, gloss, alpha });
  }
  function boxPolys(out, origin, ux, uy, uz, x0, x1, y0, y1, z0, z1, color, opts = {}) {
    const [xa, xb] = x0 <= x1 ? [x0, x1] : [x1, x0];
    const [ya, yb] = y0 <= y1 ? [y0, y1] : [y1, y0];
    const [za, zb] = z0 <= z1 ? [z0, z1] : [z1, z0];
    const pt = (x, y, z) => [
      origin[0] + ux[0] * x + uy[0] * y + uz[0] * z,
      origin[1] + ux[1] * x + uy[1] * y + uz[1] * z,
      origin[2] + ux[2] * x + uy[2] * y + uz[2] * z,
    ];
    const p000 = pt(xa, ya, za), p100 = pt(xb, ya, za), p110 = pt(xb, yb, za), p010 = pt(xa, yb, za);
    const p001 = pt(xa, ya, zb), p101 = pt(xb, ya, zb), p111 = pt(xb, yb, zb), p011 = pt(xa, yb, zb);
    const gloss = opts.gloss ?? 0.35, alpha = opts.alpha ?? 1;
    const capC = opts.capColor || color;
    const faces = [
      [[p000, p010, p110, p100], mul(uz, -1), capC],
      [[p001, p101, p111, p011], uz, capC],
      [[p000, p100, p101, p001], mul(uy, -1), color],
      [[p010, p011, p111, p110], uy, color],
      [[p000, p001, p011, p010], mul(ux, -1), color],
      [[p100, p110, p111, p101], ux, color],
    ];
    for (const [pts, n, c] of faces) _pushOrientedPoly(out, pts, n, c, gloss, alpha);
  }
  function jointHousing(out, center, axis, from, to, r, color, ringColor) {
    const a = norm(axis);
    const p0 = add(center, mul(a, from)), p1 = add(center, mul(a, to));
    const ch = Math.min(10, r * 0.18, (to - from) * 0.22);
    const capColor = shade(color, 0.72);
    cylinderPolys(out, p0, add(p0, mul(a, ch)), r - ch, r, color, { cap1: false, capColor, gloss: 0.5 });
    cylinderPolys(out, add(p0, mul(a, ch)), add(p1, mul(a, -ch)), r, r, color, { cap0: false, cap1: false, gloss: 0.55 });
    cylinderPolys(out, add(p1, mul(a, -ch)), p1, r, r - ch, color, { cap0: false, capColor, gloss: 0.5 });
    // Tampas centrais escuras com acabamento metalico nas extremidades das juntas Hanwha
    cylinderPolys(out, add(p0, mul(a, -2.5)), p0, (r - ch) * 0.72, (r - ch) * 0.78, HCR_COLORS.darkCap, { cap1: false, gloss: 0.65 });
    cylinderPolys(out, p1, add(p1, mul(a, 2.5)), (r - ch) * 0.78, (r - ch) * 0.72, HCR_COLORS.darkCap, { cap0: false, gloss: 0.65 });
    const w = Math.min(8, (to - from) * 0.085);
    cylinderPolys(out, add(p0, mul(a, ch * 0.55)), add(p0, mul(a, ch * 0.55 + w)), r + 1.1, r + 1.1, ringColor, { cap0: false, cap1: false, gloss: 0.25 });
    cylinderPolys(out, add(p1, mul(a, -ch * 0.55 - w)), add(p1, mul(a, -ch * 0.55)), r + 1.1, r + 1.1, ringColor, { cap0: false, cap1: false, gloss: 0.25 });
  }
  function hcr14Mesh(q, makitaOn) {
    const R = visRig();
    const model = R.model, k = R.S;
    const { frames } = KIN.fk(model, q);
    const O = frames.map((T) => [T[3] + R.B[0], T[7] + R.B[1], T[11] + R.B[2]]);
    const X = frames.map((T) => [T[0], T[4], T[8]]);
    const Y = frames.map((T) => [T[1], T[5], T[9]]);
    const Z = frames.map((T) => [T[2], T[6], T[10]]);
    const C = HCR_COLORS;
    const n = Z[1];
    const offUpper = 1.02 * model.d4, offFore = 0.24 * model.d4;
    const P = [];
    // ---- Base HCR-14 (Body HCR14 AREA R02: base Ø190 mm, altura J2 207 mm, caixa traseira de cabo) ----
    const base = (z) => [R.B[0], R.B[1], R.B[2] + z];
    cylinderPolys(P, base(0), base(14 * k), 98 * k, 96 * k, C.ring, { gloss: 0.25 });
    cylinderPolys(P, base(14 * k), base(26 * k), 96 * k, 84 * k, C.darkCap, { cap0: false, gloss: 0.4 });
    cylinderPolys(P, base(26 * k), base(model.d1 - 36 * k), 80 * k, 75 * k, C.black, { gloss: 0.45 });
    cylinderPolys(P, base(54 * k), base(62 * k), 81.5 * k, 81.5 * k, C.accent, { cap0: false, cap1: false, gloss: 0.35 });
    cylinderPolys(P, base(model.d1 - 44 * k), base(model.d1 - 36 * k), 76.5 * k, 76.5 * k, C.ring, { cap0: false, cap1: false });
    // Caixa traseira de entrada de cabos na base
    boxPolys(P, R.B, [1, 0, 0], [0, 1, 0], [0, 0, 1], -116 * k, -72 * k, -26 * k, 26 * k, 4 * k, 46 * k, C.darkCap, { gloss: 0.3 });
    // ---- J1/J2 (Ombro) + Braco Inferior (730 mm) ----
    jointHousing(P, O[1], n, -78 * k, offUpper + 64 * k, 80 * k, C.black, C.accent);
    const u0 = add(O[1], mul(n, offUpper)), u1 = add(O[2], mul(n, offUpper));
    const uDir = norm(sub(u1, u0));
    cylinderPolys(P, u0, add(u0, mul(uDir, 45 * k)), 60 * k, 54 * k, C.black, { cap0: false, cap1: false, gloss: 0.5 });
    cylinderPolys(P, add(u0, mul(uDir, 45 * k)), add(u1, mul(uDir, -45 * k)), 54 * k, 50 * k, C.black, { cap0: false, cap1: false, gloss: 0.5 });
    cylinderPolys(P, add(u1, mul(uDir, -45 * k)), u1, 50 * k, 54 * k, C.black, { cap0: false, cap1: false, gloss: 0.5 });
    // ---- J3 (Cotovelo) + Antebraco Laranja Hanwha (690 mm) ----
    jointHousing(P, O[2], n, offFore - 58 * k, offUpper + 58 * k, 64 * k, C.black, C.accent);
    const f0 = add(O[2], mul(n, offFore)), f1 = add(O[3], mul(n, offFore));
    const fDir = norm(sub(f1, f0));
    cylinderPolys(P, f0, add(f0, mul(fDir, 40 * k)), 48 * k, 44 * k, C.orange, { cap0: false, cap1: false, gloss: 0.55 });
    cylinderPolys(P, add(f0, mul(fDir, 40 * k)), add(f1, mul(fDir, -38 * k)), 44 * k, 40 * k, C.orange, { cap0: false, cap1: false, gloss: 0.58 });
    cylinderPolys(P, add(f1, mul(fDir, -38 * k)), f1, 40 * k, 44 * k, C.orange, { cap0: false, cap1: false, gloss: 0.55 });
    // ---- Punho J4, J5, J6 + Anel LED + Flange ISO Ø63 ----
    jointHousing(P, O[3], Z[3], offFore - 48 * k, model.d4 + 44 * k, 47 * k, C.orange, C.ring);
    jointHousing(P, O[4], Z[4], -46 * k, model.d5 - 4 * k, 46 * k, C.orange, C.ring);
    jointHousing(P, O[5], Z[5], -44 * k, model.d6 - 16 * k, 45 * k, C.orange, C.ring);
    const x6 = X[6], y6 = Y[6], z6 = Z[6];
    cylinderPolys(P, add(O[6], mul(z6, -16 * k)), add(O[6], mul(z6, -7 * k)), 44 * k, 44 * k, C.led, { cap0: false, cap1: false, gloss: 0.7 });
    cylinderPolys(P, add(O[6], mul(z6, -7 * k)), O[6], 40 * k, 32 * k, C.steel, { gloss: 0.85 });

    // ---- Efetuador Vermelho (CAD MONTAGEM DO EFETUADOR MENOR) + Pistola Makita DCG180 ----
    // Mantem ponta exata do bico em O[6] + z6 * L (= TCP) para preservar 100% da cinematica e colisoes
    const L = model.tool;
    const sT = Math.min(1.18, Math.max(0.45, L / (415.4 * k)));
    const u = k * sT;
    const pt = (dx, dy, dz) => [
      O[6][0] + x6[0] * dx + y6[0] * dy + z6[0] * dz,
      O[6][1] + x6[1] * dx + y6[1] * dy + z6[1] * dz,
      O[6][2] + x6[2] * dx + y6[2] * dy + z6[2] * dz,
    ];
    const nzLen = Math.min(92 * u, L * 0.32);
    const tubeEnd = Math.max(68 * u, L - nzLen);
    const tubeStart = Math.min(54 * u, tubeEnd * 0.25);

    // 1. Cabecote Vermelho — Efetuador N1 (Efetuador_n1.STL: tambor J6 + placa de ligacao 100 x 115 mm)
    cylinderPolys(P, pt(0, 0, 0), pt(0, 0, 8 * u), 36 * u, 36 * u, C.ring, { gloss: 0.3, seg: 16 });
    cylinderPolys(P, pt(0, 0, 8 * u), pt(0, 0, 62 * u), 45 * u, 44 * u, C.redHead, { gloss: 0.55, capColor: C.redDark, seg: 18 });
    // Corpo lateral de N1 conectando o flange J6 ao bloco N2 (x6=-60..-25, y6=-50..50, z6=0..115)
    boxPolys(P, O[6], x6, y6, z6, -60 * u, 28 * u, -42 * u, 42 * u, 8 * u, 74 * u, C.redHead, { gloss: 0.45, capColor: C.redDark });
    boxPolys(P, O[6], x6, y6, z6, -60 * u, -25 * u, -50 * u, 50 * u, 60 * u, 115 * u, C.redHead, { gloss: 0.48, capColor: C.redDark });

    // 2. Efetuador N2 modificado sem nervura (efetuador_stl_(2)_(3).STL: coluna 100 x 193 mm com furos da camera em x6=-65)
    const n2Start = Math.min(115 * u, tubeEnd * 0.45);
    const n2End = Math.min(tubeEnd - 15 * u, 308 * u);
    boxPolys(P, O[6], x6, y6, z6, -65 * u, -30 * u, -50 * u, 50 * u, n2Start, n2End, C.redHead, { gloss: 0.48, capColor: C.redDark });
    // Chapa de reforco de aluminio interna (3.2 mm) visivel na ranhura de acoplamento N1-N2
    boxPolys(P, O[6], x6, y6, z6, -46.6 * u, -43.4 * u, -50.6 * u, 50.6 * u, 72 * u, n2End - 10 * u, C.steel, { gloss: 0.8 });

    // 3. Camera Industrial Baumer VAX-32C.I.NVN (70 x 70 x 120.4 mm) montada nos furos frontais de N2 (no lugar da nervura)
    const camEnd = Math.min(tubeEnd + 1 * u, 324.4 * u);
    const camStart = Math.max(n2Start - 10 * u, camEnd - 120.4 * u);
    const camHoles = [camEnd - 22.3 * u, camEnd - 86.3 * u];
    for (const zh of camHoles) {
      for (const yh of [-13 * u, 13 * u]) {
        cylinderPolys(P, pt(-67 * u, yh, zh), pt(-63 * u, yh, zh), 2.8 * u, 2.8 * u, C.steel, { gloss: 0.75, seg: 8 });
      }
    }
    // Corpo aluminio anodizado escuro (70 x 70 x 120.4 mm, centro optico em x6=-100*u, y6=0)
    boxPolys(P, O[6], x6, y6, z6, -135 * u, -65 * u, -35 * u, 35 * u, camStart, camEnd, C.camBody, { gloss: 0.42, capColor: C.camBezel });
    boxPolys(P, O[6], x6, y6, z6, -133 * u, -67 * u, -33 * u, 33 * u, camEnd, camEnd + 3 * u, C.camBezel, { gloss: 0.35 });
    // Faixa de identificacao azul Baumer no frontal do corpo
    boxPolys(P, O[6], x6, y6, z6, -135.6 * u, -64.4 * u, -35.6 * u, 35.6 * u, camEnd - 14 * u, camEnd - 7 * u, C.camAccent, { gloss: 0.5 });
    // Lente C-mount apontando em +Z6 na direcao da peca (Ø40 -> Ø38 mm, protrusao ~42 mm)
    const lensEnd = Math.min(L - 36 * u, camEnd + 42 * u);
    cylinderPolys(P, pt(-100 * u, 0, camEnd + 3 * u), pt(-100 * u, 0, camEnd + 22 * u), 20 * u, 19.5 * u, C.camLens, { gloss: 0.45, capColor: C.camBezel, seg: 16 });
    cylinderPolys(P, pt(-100 * u, 0, camEnd + 22 * u), pt(-100 * u, 0, lensEnd), 19 * u, 18.5 * u, C.camBezel, { gloss: 0.38, capColor: C.camGlass, seg: 16 });
    // Conectores industriais M12 traseiros
    cylinderPolys(P, pt(-100 * u, 16 * u, camStart - 16 * u), pt(-100 * u, 16 * u, camStart), 7.5 * u, 7.5 * u, C.steelDark, { gloss: 0.7, seg: 10 });
    cylinderPolys(P, pt(-100 * u, -16 * u, camStart - 13 * u), pt(-100 * u, -16 * u, camStart), 6.5 * u, 6.5 * u, C.steel, { gloss: 0.75, seg: 10 });

    // 4. Duas Abracadeiras / Berços de N2 (y6=-50..50, x6=-30..0) prendendo o tubo da pistola
    const clampZ1 = n2Start + 18 * u;
    const clampZ2 = n2End - 15 * u;
    for (const cz of [clampZ1, clampZ2]) {
      cylinderPolys(P, pt(0, 0, cz - 12 * u), pt(0, 0, cz + 12 * u), 29 * u, 29 * u, C.redDark, { gloss: 0.42, seg: 16 });
      boxPolys(P, O[6], x6, y6, z6, -30 * u, 4 * u, -50 * u, 50 * u, cz - 14 * u, cz + 14 * u, C.redHead, { gloss: 0.42 });
    }

    // 4. Tubo Porta-Cartucho + Bisnaga Tekbond + Porca Frontal + Bico Conico no TCP exato
    cylinderPolys(P, pt(0, 0, tubeStart), pt(0, 0, tubeEnd - 18 * u), 26 * u, 26 * u, C.tube, { gloss: 0.65, capColor: C.steelDark, seg: 16 });
    // Janela lateral destacando a bisnaga Tekbond branca no interior
    boxPolys(P, O[6], x6, y6, z6, -4 * u, 27.5 * u, -10 * u, 10 * u, tubeStart + 22 * u, tubeEnd - 30 * u, C.clear, { gloss: 0.7 });
    // Colarinho/porca frontal preta do aplicador
    cylinderPolys(P, pt(0, 0, tubeEnd - 18 * u), pt(0, 0, tubeEnd), 27.5 * u, 20 * u, C.rubber, { gloss: 0.35, seg: 14 });
    // Bico conico apontando exatamente no TCP O[6] + z6 * L
    cylinderPolys(P, pt(0, 0, tubeEnd), pt(0, 0, L), 10.5 * u, 2.5 * u, makitaOn ? [234, 88, 12] : C.nozzle, { cap1: false, gloss: 0.65, seg: 12 });

    // 5. Corpo Lateral da Pistola Makita DCG180 (verde-petroleo + empunhadura + gatilho + bateria 18V)
    boxPolys(P, O[6], x6, y6, z6, 20 * u, 88 * u, -24 * u, 24 * u, 36 * u, 110 * u, C.makita, { gloss: 0.52, capColor: C.makitaDark });
    // Detalhe emborrachado preto no topo/lateral do motor Makita
    boxPolys(P, O[6], x6, y6, z6, 26 * u, 82 * u, -25.5 * u, 25.5 * u, 56 * u, 92 * u, C.rubber, { gloss: 0.25 });
    // Cabo/empunhadura lateral da Makita + gatilho
    boxPolys(P, O[6], x6, y6, z6, 86 * u, 162 * u, -14 * u, 14 * u, 58 * u, 92 * u, C.makita, { gloss: 0.48, capColor: C.rubber });
    boxPolys(P, O[6], x6, y6, z6, 94 * u, 118 * u, -7 * u, 7 * u, 90 * u, 106 * u, C.rubber, { gloss: 0.25 });
    // Bateria 18V Makita LXT preta na ponta do cabo
    boxPolys(P, O[6], x6, y6, z6, 156 * u, 206 * u, -27 * u, 27 * u, 42 * u, 114 * u, C.rubber, { gloss: 0.38, capColor: C.darkCap });
    boxPolys(P, O[6], x6, y6, z6, 152 * u, 160 * u, -24 * u, 24 * u, 48 * u, 108 * u, C.makitaDark, { gloss: 0.4 });

    // 6. Cremalheira metalica do pistao + pegador em T preto saindo para cima (-Z6)
    const rodTop = -135 * u;
    cylinderPolys(P, pt(0, 0, rodTop), pt(0, 0, tubeStart), 4.2 * u, 4.2 * u, C.steel, { gloss: 0.85, seg: 10 });
    boxPolys(P, O[6], x6, y6, z6, -24 * u, 24 * u, -8 * u, 8 * u, rodTop - 12 * u, rodTop + 2 * u, C.rubber, { gloss: 0.3 });

    return P;
  }

  function cellFrameBasis() {
    const R = visRig();
    const origin = R.benchCenter || frameJS().toBase(0, 0, 0);
    const dx = origin[0] - R.B[0], dy = origin[1] - R.B[1];
    const len = Math.hypot(dx, dy);
    const fwd = len > 1e-3 ? [dx / len, dy / len, 0] : [1, 0, 0];
    const side = [-fwd[1], fwd[0], 0];
    const up = [0, 0, 1];
    const k = R.S;
    const bk = R.S;
    return { R, origin, fwd, side, up, k, bk, halfD: 355 * bk, halfW: 790 * bk };
  }

  // Celula industrial do LEA/AMARC: Pedestal/suporte sob o HCR-14 + Bancada de Selagem (1580 x 710 mm)
  // disposta a frente do robo com o lado maior (1580 mm) paralelo a frente do robo e topo alinhado ao plano de deposicao.
  function cellEnvironmentMesh({ includePedestal = true } = {}) {
    const { R, origin, fwd, side, up, k, halfD, halfW } = cellFrameBasis();
    const P = [];
    const H = 780 * k; // Altura do piso ate o topo da bancada / base do robo (~780 mm)

    const COL = {
      pedPlate: [58, 65, 76],
      pedBody: [76, 84, 96],
      pedDoor: [50, 56, 66],
      pedBase: [48, 54, 64],
      pedAccent: [234, 88, 12],
      aluTop: [196, 204, 214],
      aluRail: [174, 182, 192],
      aluGroove: [92, 102, 114],
      sidePanel: [38, 42, 48],
      casterSteel: [122, 130, 140],
      casterWheel: [34, 38, 44],
      casterHub: [214, 118, 38],
      footPad: [36, 40, 46],
    };

    // -------------------------------------------------------------------------
    // 1. Suporte / Pedestal Estrutural sob a Base do Robo HCR-14 (R.B)
    // -------------------------------------------------------------------------
    if (includePedestal) {
      const pTop = -1.5 * k;
      const pPlateBot = -26 * k;
      const pColBot = -H + 40 * k;
      const pBaseBot = -H + 16 * k;

      // Chapa superior de fixacao da base do HCR-14 (320 x 320 mm)
      boxPolys(P, R.B, fwd, side, up, -160 * k, 160 * k, -160 * k, 160 * k, pPlateBot, pTop, COL.pedPlate, { gloss: 0.45 });
      // Coluna/gabinete principal do suporte (270 x 270 mm)
      boxPolys(P, R.B, fwd, side, up, -135 * k, 135 * k, -135 * k, 135 * k, pColBot, pPlateBot, COL.pedBody, { gloss: 0.32 });
      // Faixa laranja sutil no topo da coluna (identidade HCR-14)
      boxPolys(P, R.B, fwd, side, up, -138 * k, 138 * k, -138 * k, 138 * k, pPlateBot - 22 * k, pPlateBot - 6 * k, COL.pedAccent, { gloss: 0.45 });
      // Painel frontal/traseiro do gabinete do controlador
      boxPolys(P, R.B, fwd, side, up, 133 * k, 140 * k, -104 * k, 104 * k, pColBot + 60 * k, pPlateBot - 55 * k, COL.pedDoor, { gloss: 0.25 });
      boxPolys(P, R.B, fwd, side, up, -140 * k, -133 * k, -104 * k, 104 * k, pColBot + 60 * k, pPlateBot - 55 * k, COL.pedDoor, { gloss: 0.25 });
      // Flange/base inferior reforçada (420 x 420 mm)
      boxPolys(P, R.B, fwd, side, up, -210 * k, 210 * k, -210 * k, 210 * k, pBaseBot, pColBot, COL.pedBase, { gloss: 0.35 });
      // 4 sapatas niveladoras apoiadas no piso (z = -H)
      for (const sx of [-175 * k, 175 * k]) {
        for (const sy of [-175 * k, 175 * k]) {
          const footTop = add(add(add(R.B, mul(fwd, sx)), mul(side, sy)), [0, 0, pBaseBot]);
          const footBot = add(add(add(R.B, mul(fwd, sx)), mul(side, sy)), [0, 0, -H]);
          cylinderPolys(P, footBot, footTop, 26 * k, 22 * k, COL.footPad, { gloss: 0.25, seg: 10 });
        }
      }
    }

    // -------------------------------------------------------------------------
    // 2. Bancada de Selagem (CAD: 1580 mm x 710 mm, lado maior voltado ao robo)
    //    Topo alinhado em z = origin[2] - 1.5*k para que o plano de deposicao fique sobre ela
    // -------------------------------------------------------------------------
    const topZ = -1.5 * k;
    const topBotZ = -31.5 * k;   // Perfil 30 x 150
    const apronBotZ = -71.5 * k; // Travessas superiores 40 x 40
    const legBotZ = -H + 100 * k; // Base das pernas 40 x 40 (~670 mm) acima dos rodizios 4"
    const lowRailTopZ = legBotZ + 40 * k;
    const prof = 40 * k;

    // Moldura perimetral do tampo (bordas frontal/traseira e laterais)
    boxPolys(P, origin, fwd, side, up, -halfD, -halfD + prof, -halfW, halfW, topBotZ, topZ, COL.aluRail, { gloss: 0.55 });
    boxPolys(P, origin, fwd, side, up, halfD - prof, halfD, -halfW, halfW, topBotZ, topZ, COL.aluRail, { gloss: 0.55 });
    boxPolys(P, origin, fwd, side, up, -halfD + prof, halfD - prof, -halfW, -halfW + prof, topBotZ, topZ, COL.aluRail, { gloss: 0.55 });
    boxPolys(P, origin, fwd, side, up, -halfD + prof, halfD - prof, halfW - prof, halfW, topBotZ, topZ, COL.aluRail, { gloss: 0.55 });

    // 4 ripas de perfil extrudado 30x150 correndo ao longo do comprimento maior (1580 mm)
    const innerD = (halfD - prof) * 2;
    const slatCount = 4;
    const groove = 6 * k;
    const slatD = (innerD - groove * (slatCount + 1)) / slatCount;
    // Fundo escuro dos canais T-slot sob as ripas
    boxPolys(P, origin, fwd, side, up, -halfD + prof, halfD - prof, -halfW + prof, halfW - prof, topBotZ, topZ - 6 * k, COL.aluGroove, { gloss: 0.25 });
    for (let i = 0; i < slatCount; i++) {
      const x0 = -halfD + prof + groove + i * (slatD + groove);
      const x1 = x0 + slatD;
      boxPolys(P, origin, fwd, side, up, x0, x1, -halfW + prof, halfW - prof, topZ - 6 * k, topZ, COL.aluTop, { gloss: 0.58 });
    }

    // 4 pernas verticais de perfil 40x40
    const legXs = [[-halfD, -halfD + prof], [halfD - prof, halfD]];
    const legYs = [[-halfW, -halfW + prof], [halfW - prof, halfW]];
    for (const [lx0, lx1] of legXs) {
      for (const [ly0, ly1] of legYs) {
        boxPolys(P, origin, fwd, side, up, lx0, lx1, ly0, ly1, legBotZ, topBotZ, COL.aluRail, { gloss: 0.52 });
      }
    }

    // Travessas horizontais superiores e inferiores (40x40)
    // Longarinas frontal e traseira (ao longo dos 1580 mm)
    boxPolys(P, origin, fwd, side, up, -halfD, -halfD + prof, -halfW + prof, halfW - prof, apronBotZ, topBotZ, COL.aluRail, { gloss: 0.48 });
    boxPolys(P, origin, fwd, side, up, halfD - prof, halfD, -halfW + prof, halfW - prof, apronBotZ, topBotZ, COL.aluRail, { gloss: 0.48 });
    boxPolys(P, origin, fwd, side, up, -halfD, -halfD + prof, -halfW + prof, halfW - prof, legBotZ, lowRailTopZ, COL.aluRail, { gloss: 0.48 });
    boxPolys(P, origin, fwd, side, up, halfD - prof, halfD, -halfW + prof, halfW - prof, legBotZ, lowRailTopZ, COL.aluRail, { gloss: 0.48 });
    // Travessas curtas laterais (710 mm)
    boxPolys(P, origin, fwd, side, up, -halfD + prof, halfD - prof, -halfW, -halfW + prof, apronBotZ, topBotZ, COL.aluRail, { gloss: 0.48 });
    boxPolys(P, origin, fwd, side, up, -halfD + prof, halfD - prof, halfW - prof, halfW, apronBotZ, topBotZ, COL.aluRail, { gloss: 0.48 });
    boxPolys(P, origin, fwd, side, up, -halfD + prof, halfD - prof, -halfW, -halfW + prof, legBotZ, lowRailTopZ, COL.aluRail, { gloss: 0.48 });
    boxPolys(P, origin, fwd, side, up, -halfD + prof, halfD - prof, halfW - prof, halfW, legBotZ, lowRailTopZ, COL.aluRail, { gloss: 0.48 });

    // Chapas laterais pretas nas duas extremidades curtas (como no CAD Bancada de Selagem)
    boxPolys(P, origin, fwd, side, up, -halfD + prof, halfD - prof, -halfW + 10 * k, -halfW + 24 * k, lowRailTopZ, apronBotZ, COL.sidePanel, { gloss: 0.24 });
    boxPolys(P, origin, fwd, side, up, -halfD + prof, halfD - prof, halfW - 24 * k, halfW - 10 * k, lowRailTopZ, apronBotZ, COL.sidePanel, { gloss: 0.24 });

    // 4 rodizios giratorios 4" com trava (SW_Rodizio 4 Polegadas Com Trava) nos cantos inferiores
    const wheelR = 42 * k;
    const wheelCenterZ = -H + wheelR;
    for (const cx of [-halfD + 22 * k, halfD - 22 * k]) {
      for (const cy of [-halfW + 22 * k, halfW - 22 * k]) {
        // Placa de montagem + garfo metalico do rodizio
        boxPolys(P, origin, fwd, side, up, cx - 26 * k, cx + 26 * k, cy - 26 * k, cy + 26 * k, legBotZ - 14 * k, legBotZ, COL.casterSteel, { gloss: 0.55 });
        boxPolys(P, origin, fwd, side, up, cx - 18 * k, cx + 18 * k, cy - 22 * k, cy + 22 * k, wheelCenterZ, legBotZ - 14 * k, COL.casterSteel, { gloss: 0.5 });
        // Roda cilindrica apoiada exatamente no piso (-H)
        const wA = add(add(add(origin, mul(fwd, cx)), mul(side, cy - 16 * k)), [0, 0, wheelCenterZ]);
        const wB = add(add(add(origin, mul(fwd, cx)), mul(side, cy + 16 * k)), [0, 0, wheelCenterZ]);
        cylinderPolys(P, wA, wB, wheelR, wheelR, COL.casterWheel, { capColor: COL.casterHub, gloss: 0.3, seg: 12 });
      }
    }

    return P;
  }

  function drawArm(q, { ghost = false, makitaOn = false, bad = false } = {}) {
    const b = camBasis;
    const armPolys = robotOn() && q ? hcr14Mesh(q, makitaOn) : [];
    const polys = ghost ? armPolys : [...cellEnvironmentMesh({ includePedestal: !state.drawing }), ...armPolys];
    const L = norm(add(add(mul(b.r, -0.45), mul(b.u, 0.75)), mul(b.f, -0.5)));
    const H = norm(add(L, mul(b.f, -1)));
    const drawn = [];
    for (const p of polys) {
      const pts = p.pts, m = pts.length;
      let cx = 0, cy = 0, cz = 0;
      for (let i = 0; i < m; i++) { cx += pts[i][0]; cy += pts[i][1]; cz += pts[i][2]; }
      cx /= m; cy /= m; cz /= m;
      const ex = b.eye[0] - cx, ey = b.eye[1] - cy, ez = b.eye[2] - cz;
      if (p.n[0] * ex + p.n[1] * ey + p.n[2] * ez <= 0) continue;
      const sp = new Array(m);
      let ok = true;
      for (let i = 0; i < m; i++) { const s = project(pts[i]); if (!s) { ok = false; break; } sp[i] = s; }
      if (!ok) continue;
      drawn.push({ sp, z: -(ex * b.f[0] + ey * b.f[1] + ez * b.f[2]), p });
    }
    drawn.sort((u, v) => v.z - u.z);
    let g = ctx;
    if (ghost) {
      if (ghostCanvas.width !== canvas.width || ghostCanvas.height !== canvas.height) {
        ghostCanvas.width = canvas.width; ghostCanvas.height = canvas.height;
      }
      g = ghostCanvas.getContext("2d");
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.clearRect(0, 0, ghostCanvas.width, ghostCanvas.height);
      const dpr = window.devicePixelRatio || 1;
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    g.save();
    g.lineJoin = "round";
    g.lineWidth = 0.8;
    for (const d of drawn) {
      const p = d.p;
      const nl = p.n[0] * L[0] + p.n[1] * L[1] + p.n[2] * L[2];
      const nh = p.n[0] * H[0] + p.n[1] * H[1] + p.n[2] * H[2];
      const nf = p.n[0] * b.f[0] + p.n[1] * b.f[1] + p.n[2] * b.f[2];
      const spec = Math.pow(Math.max(0, nh), 14) * p.gloss * 0.8;
      const rim = Math.pow(1 - Math.max(0, -nf), 3) * 0.12;
      let col = p.color;
      if (bad) col = [Math.min(255, col[0] * 0.5 + 130), col[1] * 0.45, col[2] * 0.45];
      // Tom neutro azul-ardósia para o braço fantasma (zero violeta)
      if (ghost) col = [col[0] * 0.35 + 110, col[1] * 0.4 + 125, col[2] * 0.45 + 145];
      const k = 0.42 + 0.78 * Math.max(0, nl) - rim;
      const r = Math.max(0, Math.min(255, Math.round(col[0] * k + 255 * spec)));
      const gg = Math.max(0, Math.min(255, Math.round(col[1] * k + 255 * spec)));
      const bb = Math.max(0, Math.min(255, Math.round(col[2] * k + 255 * spec)));
      const css = `rgb(${r},${gg},${bb})`;
      g.globalAlpha = p.alpha;
      g.fillStyle = css;
      g.beginPath();
      g.moveTo(d.sp[0][0], d.sp[0][1]);
      for (let i = 1; i < d.sp.length; i++) g.lineTo(d.sp[i][0], d.sp[i][1]);
      g.closePath();
      g.fill();
      if (p.alpha >= 1) { g.strokeStyle = css; g.stroke(); }
    }
    g.restore();
    if (ghost) {
      ctx.save();
      ctx.globalAlpha = 0.32;
      ctx.drawImage(ghostCanvas, 0, 0, canvas.clientWidth, canvas.clientHeight);
      ctx.restore();
    }
  }

  function simSample(t) {
    const k = state.sim.keys;
    if (!k.length) return null;
    if (t <= k[0].t) return { p: k[0].p, s: k[0].s, i: 0 };
    let lo = 0, hi = k.length - 1;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (k[m].t <= t) lo = m; else hi = m; }
    const a = k[lo], b = k[hi];
    const u = b.t > a.t ? Math.min(1, (t - a.t) / (b.t - a.t)) : 1;
    return { p: [a.p[0] + (b.p[0] - a.p[0]) * u, a.p[1] + (b.p[1] - a.p[1]) * u, a.p[2] + (b.p[2] - a.p[2]) * u], s: b.s, i: lo };
  }
  function captionFor(s) {
    if (!s) return "";
    const i = objIndex(s.object_id);
    const o = state.recipe.objects[i];
    const name = o ? o.name : "";
    const rc = o?.repeat?.count || 1;
    const lc = state.recipe.loop.count || 1;
    const extra = [];
    if (rc > 1) extra.push(`cópia ${s.repeat_index + 1}/${rc}`);
    if (lc > 1) extra.push(`volta ${s.loop_index + 1}/${lc}`);
    let what = KIND_TEXT[s.kind] || s.kind;
    if ((s.kind === "seal" || s.kind === "arc") && s.makita_on) what = "aplicando selante";
    if (s.kind === "dwell" && s.makita_on) what = "pré-pressão da pistola";
    return { num: i + 1, name, extra: extra.join(" · "), what };
  }
  function updateTimelineUI() {
    const sim = state.sim;
    $("tl-time").textContent = `${sim.t.toFixed(1)} / ${sim.total.toFixed(1)} s`;
    if (document.activeElement !== $("tl-scrub")) $("tl-scrub").value = String(sim.total > 0 ? Math.round((sim.t / sim.total) * 1000) : 0);
    $("tl-play-ico").innerHTML = sim.playing ? ICONS.pause : ICONS.play;
    const cap = $("tl-caption");
    cap.replaceChildren();
    if (sim.t > 0 || sim.playing) {
      const smp = simSample(sim.t);
      const c = smp && captionFor(smp.s);
      if (c) cap.append(el("b", { text: `${c.num}. ${c.name}` }), document.createTextNode(` — ${c.what}${c.extra ? ` (${c.extra})` : ""}`));
    } else cap.textContent = "Pressione ▶ para simular";
    updateMakitaOutputPill();
    if (state.showJoints) renderJointsHud();
  }
  function play(toggle = true) {
    const sim = state.sim;
    if (!sim.keys.length) { toast("Nada para simular ainda.", true); return; }
    if (toggle && sim.playing) { sim.playing = false; updateTimelineUI(); return; }
    if (sim.t >= sim.total) sim.t = 0;
    sim.playing = true;
    sim.lastTs = performance.now();
    requestAnimationFrame(tick);
    updateTimelineUI();
  }
  function tick(ts) {
    const sim = state.sim;
    if (!sim.playing) return;
    const dt = Math.min(0.1, (ts - sim.lastTs) / 1000);
    sim.lastTs = ts;
    sim.t += dt * parseFloat($("tl-speed").value || "1");
    if (sim.t >= sim.total) {
      sim.t = sim.total;
      sim.playing = false;
      sim.watched = true;
      $("btn-sim").classList.add("done");
    }
    updateTimelineUI();
    render();
    if (sim.playing) requestAnimationFrame(tick);
  }

  // =====================================================================================
  // Renderização 3D
  // =====================================================================================
  function strokePath(pts, close = false) {
    let started = false;
    ctx.beginPath();
    for (const p of pts) {
      const s = project(p);
      if (!s) { started = false; continue; }
      if (!started) { ctx.moveTo(s[0], s[1]); started = true; } else ctx.lineTo(s[0], s[1]);
    }
    if (close) ctx.closePath();
    ctx.stroke();
  }

  function drawPillLabel(x, y, text, { bg = "rgba(255,255,255,0.94)", border = "#cbd5e1", fg = "#0f172a" } = {}) {
    ctx.font = "600 11px Segoe UI, sans-serif";
    const padX = 6;
    const w = ctx.measureText(text).width + padX * 2;
    const h = 18;
    const rx = Math.round(x);
    const ry = Math.round(y - h / 2);
    ctx.save();
    ctx.fillStyle = bg;
    ctx.strokeStyle = border;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(rx, ry, w, h, 4);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = fg;
    ctx.textBaseline = "middle";
    ctx.fillText(text, rx + padX, ry + h / 2 + 0.5);
    ctx.restore();
  }

  function drawGrid(fr) {
    const segs = state.compiled?.segments || [];
    let lo = [-150, -100], hi = [150, 100];
    for (const s of segs) for (const p of s.points_local) { lo = [Math.min(lo[0], p[0]), Math.min(lo[1], p[1])]; hi = [Math.max(hi[0], p[0]), Math.max(hi[1], p[1])]; }

    const hasWebGLScene = !!(state.scene && meshGL && meshGL.isReady());
    const has3DBench = true;
    const bench = cellFrameBasis();
    const isHorizontalBench = !!(bench && Math.abs(fr.normal()[2]) > 0.99);
    let benchCorners3D = null;
    if (isHorizontalBench) {
      const m = 4 * bench.k;
      const d = Math.max(20, bench.halfD - m);
      const w = Math.max(20, bench.halfW - m);
      benchCorners3D = [
        add(add(bench.origin, mul(bench.fwd, -d)), mul(bench.side, -w)),
        add(add(bench.origin, mul(bench.fwd, d)), mul(bench.side, -w)),
        add(add(bench.origin, mul(bench.fwd, d)), mul(bench.side, w)),
        add(add(bench.origin, mul(bench.fwd, -d)), mul(bench.side, w)),
      ];
      for (const c3 of benchCorners3D) {
        const cl = fr.toLocal(c3);
        lo = [Math.min(lo[0], cl[0]), Math.min(lo[1], cl[1])];
        hi = [Math.max(hi[0], cl[0]), Math.max(hi[1], cl[1])];
      }
    }

    const span = Math.max(hi[0] - lo[0], hi[1] - lo[1]);
    const minor = span > 900 ? 50 : span > 300 ? 20 : 10;
    const major = minor * 5;
    const pad = major;
    const x0 = Math.floor((lo[0] - pad) / major) * major, x1 = Math.ceil((hi[0] + pad) / major) * major;
    const y0 = Math.floor((lo[1] - pad) / major) * major, y1 = Math.ceil((hi[1] + pad) / major) * major;

    if (!hasWebGLScene) {
      const benchScreenPts = benchCorners3D ? benchCorners3D.map((p) => project(p)).filter(Boolean) : null;
      ctx.save();
      if (benchScreenPts && benchScreenPts.length === 4) {
        // Preenche todo o tampo da bancada como plano de deposição ativo e recorta a grade nas bordas
        ctx.beginPath();
        benchScreenPts.forEach((s, i) => (i ? ctx.lineTo(s[0], s[1]) : ctx.moveTo(s[0], s[1])));
        ctx.closePath();
        ctx.fillStyle = "rgba(255, 255, 255, 0.26)";
        ctx.fill();
        ctx.clip();
      } else {
        ctx.fillStyle = "rgba(255, 255, 255, 0.52)";
        ctx.beginPath();
        [[x0, y0], [x1, y0], [x1, y1], [x0, y1]].forEach((q, i) => { const s = project(fr.toBase(q[0], q[1], 0)); if (s) (i ? ctx.lineTo(s[0], s[1]) : ctx.moveTo(s[0], s[1])); });
        ctx.closePath(); ctx.fill();
      }

      for (let x = x0; x <= x1 + 1e-6; x += minor) {
        ctx.strokeStyle = x % major === 0 ? (isHorizontalBench ? "rgba(30, 41, 59, 0.26)" : "rgba(71, 85, 105, 0.18)") : (isHorizontalBench ? "rgba(30, 41, 59, 0.09)" : "rgba(71, 85, 105, 0.065)");
        ctx.lineWidth = 1; strokePath([fr.toBase(x, y0, 0), fr.toBase(x, y1, 0)]);
      }
      for (let y = y0; y <= y1 + 1e-6; y += minor) {
        ctx.strokeStyle = y % major === 0 ? (isHorizontalBench ? "rgba(30, 41, 59, 0.26)" : "rgba(71, 85, 105, 0.18)") : (isHorizontalBench ? "rgba(30, 41, 59, 0.09)" : "rgba(71, 85, 105, 0.065)");
        ctx.lineWidth = 1; strokePath([fr.toBase(x0, y, 0), fr.toBase(x1, y, 0)]);
      }
      ctx.restore();

      if (benchScreenPts && benchScreenPts.length === 4) {
        ctx.save();
        ctx.beginPath();
        benchScreenPts.forEach((s, i) => (i ? ctx.lineTo(s[0], s[1]) : ctx.moveTo(s[0], s[1])));
        ctx.closePath();
        ctx.strokeStyle = "rgba(2, 132, 199, 0.36)";
        ctx.lineWidth = 1.4;
        ctx.stroke();
        ctx.restore();
      }
    }

    // Eixos do plano (base ortonormal X, Y, Z + rótulo Origem)
    const originBase = fr.toBase(0, 0, 0);
    const so = project(originBase);
    const sx = project(fr.toBase(major, 0, 0));
    const sy = project(fr.toBase(0, major, 0));
    if (state.showAxes) {
      const axis = (v, color, label) => {
        ctx.strokeStyle = color; ctx.lineWidth = 2;
        const b = fr.toBase(v[0], v[1], v[2]);
        strokePath([originBase, b]);
        const s = project(b);
        if (s && so) {
          const dx = s[0] - so[0], dy = s[1] - so[1];
          const l = Math.hypot(dx, dy) || 1;
          ctx.fillStyle = color; ctx.font = "700 11px Segoe UI, sans-serif";
          ctx.fillText(label, s[0] + (dx / l) * 8 - 3, s[1] + (dy / l) * 8 + 3);
        }
      };
      axis([major, 0, 0], "#dc2626", "X");
      axis([0, major, 0], "#15803d", "Y");
      axis([0, 0, major * 0.8], "#0369a1", "Z");

      // Rótulo compacto "Origem" ou "ArUco (0,0,0)" deslocado no quadrante oposto aos eixos X/Y
      const fidDetected = !!(state.scene && state.scene.fiducial && state.scene.fiducial.detected);
      if (so && (!hasWebGLScene || fidDetected)) {
        let ox = -1, oy = 1;
        if (sx && sy) {
          const vx = (sx[0] - so[0]) + (sy[0] - so[0]);
          const vy = (sx[1] - so[1]) + (sy[1] - so[1]);
          const vl = Math.hypot(vx, vy) || 1;
          ox = -vx / vl;
          oy = -vy / vl;
        }
        const labelTxt = fidDetected ? "ArUco (0,0,0)" : "Origem";
        const lx = so[0] + ox * 14 - (ox < 0 ? (fidDetected ? 84 : 48) : 0);
        const ly = so[1] + oy * 16 + (Math.abs(oy) < 0.25 ? 14 : 0);
        drawPillLabel(
          lx,
          ly,
          labelTxt,
          fidDetected
            ? { bg: "rgba(255,247,237,0.94)", border: "#fdba74", fg: "#9a3412" }
            : { bg: "rgba(240,244,248,0.88)", border: "#cbd5e1", fg: "#475569" }
        );
      }
    }

    // Escala deslocada perpendicularmente ao eixo X (omitida sobre peças CAD 3D)
    if (so && sx && !hasWebGLScene) {
      const dx = sx[0] - so[0], dy = sx[1] - so[1];
      const l = Math.hypot(dx, dy) || 1;
      const nx = -dy / l, ny = dx / l;
      const sign = ny >= 0 ? 1 : -1;
      ctx.fillStyle = "#64748b";
      ctx.font = "600 10px Cascadia Mono, Consolas, monospace";
      ctx.fillText(`${major} mm`, (so[0] + sx[0]) / 2 + nx * 13 * sign - 14, (so[1] + sx[1]) / 2 + ny * 13 * sign + 4);
    }
  }

  function drawEnvelope() {
    const L = state.compiled?.safety_limits;
    const hasViolation = !!(state.compiled && !state.compiled.valid);
    if (L && (!state.scene || hasViolation)) {
      ctx.save();
      ctx.setLineDash([6, 5]);
      ctx.strokeStyle = hasViolation ? "rgba(220, 38, 38, 0.72)" : "rgba(220, 38, 38, 0.32)";
      ctx.lineWidth = 1.3;
      const z = L.z_min_mm;
      strokePath([[L.x_min_mm, L.y_min_mm, z], [L.x_max_mm, L.y_min_mm, z], [L.x_max_mm, L.y_max_mm, z], [L.x_min_mm, L.y_max_mm, z]], true);
      ctx.restore();
    }
  }

  let renderQueued = false;
  function requestRender() {
    if (renderQueued) return;
    renderQueued = true;
    requestAnimationFrame(() => { renderQueued = false; render(); });
  }

  function render() {
    if (!state.recipe) return;
    updateCamera();
    const W = canvas.clientWidth, H = canvas.clientHeight;
    if (!W || !H) return;
    ctx.clearRect(0, 0, W, H);
    const fr = frameJS();

    const useGL = !!(meshGL && meshGL.isReady());
    const armState = robotOn() ? currentArmState() : null;
    if (useGL) {
      const cellPolys = cellEnvironmentMesh({ includePedestal: !state.drawing });
      let robotPolys = cellPolys;
      let ghostPolys = null;
      if (armState && armState.q) {
        robotPolys = [...cellPolys, ...hcr14Mesh(armState.q, armState.makitaOn)];
      }
      meshGL.render(camBasis, {
        frameJS: fr,
        scene: state.scene,
        partState: state.scene?.partState,
        xrayAll: false,
        showBench: false,
        showPedestal: false,
        robotPolys,
        ghostPolys,
        camDist: state.cam.dist,
        highlightPartIds: state.hoverPartIds,
      });
    }

    drawEnvelope();
    drawGrid(fr);
    if (!useGL) drawRobots();
    drawCandidateSeams(fr);

    const segs = state.compiled?.segments || [];
    const bad = new Set(state.compiled?.violating_object_ids || []);
    const sel = state.selectedId;
    const hoverObj = state.hover?.type === "seg" ? state.hover.objectId : null;

    if (state.showTravel) {
      // Sombras dos trechos aéreos na mesa
      ctx.strokeStyle = "rgba(71, 85, 105, 0.16)"; ctx.lineWidth = 1;
      for (const s of segs) {
        if (!["travel", "approach", "exit"].includes(s.kind)) continue;
        strokePath(s.points_local.map((p) => fr.toBase(p[0], p[1], 0)));
      }
      // Ar
      ctx.save(); ctx.setLineDash([5, 5]);
      for (const s of segs) {
        if (!["travel", "approach", "exit"].includes(s.kind)) continue;
        ctx.strokeStyle = "rgba(100, 116, 139, 0.78)"; ctx.lineWidth = 1.4;
        strokePath(s.points_base);
      }
      ctx.restore();
    }
    // Aplicação
    for (const s of segs) {
      if (!["seal", "arc", "tail"].includes(s.kind)) continue;
      const isSel = s.object_id === sel || s.object_id === hoverObj;
      const faded = sel && s.object_id !== sel && !hoverObj;
      const color = bad.has(s.object_id) ? "#dc2626" : objColor(s.object_id);
      ctx.save();
      ctx.lineJoin = "round"; ctx.lineCap = "round";
      if (isSel && s.kind !== "tail") {
        ctx.globalAlpha = 0.24;
        ctx.strokeStyle = color;
        ctx.lineWidth = 10;
        strokePath(s.points_base);
      }
      ctx.globalAlpha = faded ? 0.36 : 1;
      if (s.makita_on) { ctx.strokeStyle = "rgba(234, 88, 12, 0.34)"; ctx.lineWidth = 9; strokePath(s.points_base); }
      ctx.strokeStyle = color;
      ctx.lineWidth = isSel ? 4.0 : 2.5;
      if (s.kind === "tail") ctx.setLineDash([3, 4]);
      strokePath(s.points_base);
      ctx.restore();
    }
    drawArrows(segs);
    drawStartMarkers(segs);
    if (state.showPoints) drawPoints(segs);
    drawHandles(fr);
    drawDraft(fr);
    drawLiveTcp();
    drawSimTool();
    if (state.showJoints && armState && armState.q && !state.drawing) drawJointsOverlay(armState.q);
    updateMakitaOutputPill();
  }

  function visibleCandidateSeams() {
    const all = state.scene?.candidateSeams || [];
    return all.filter((s) => !state.dismissedSeamIds.has(s.id));
  }

  function drawCandidateSeams(fr) {
    if (!state.scene || !state.showCandidates) return;
    const selectedSeamIds = new Set(
      (state.recipe?.objects || []).filter((o) => o.type === "seam_3d" && o.seam_id).map((o) => o.seam_id)
    );
    const hoverCandId = state.hover?.type === "cand" ? state.hover.seamId : null;
    ctx.save();
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    for (const seam of visibleCandidateSeams()) {
      if (selectedSeamIds.has(seam.id)) continue;
      const ptsBase = (seam.points_local || []).map((p) => fr.toBase(p[0], p[1], p[2] || 0));
      if (ptsBase.length < 2) continue;
      const isHot = hoverCandId === seam.id;
      const acc = seam.accessible_top !== false;
      if (isHot) {
        ctx.setLineDash([]);
        ctx.strokeStyle = "rgba(2, 132, 199, 0.25)";
        ctx.lineWidth = 7.0;
        strokePath(ptsBase);
      }
      ctx.setLineDash(isHot ? [] : [6, 4]);
      ctx.strokeStyle = isHot ? "#0284c7" : (acc ? "rgba(8, 145, 178, 0.78)" : "rgba(180, 83, 9, 0.55)");
      ctx.lineWidth = isHot ? 3.8 : 2.2;
      strokePath(ptsBase);

      if (isHot) {
        const s0 = project(ptsBase[0]);
        if (s0) {
          ctx.fillStyle = "#0284c7";
          ctx.beginPath();
          ctx.arc(s0[0], s0[1], 4.5, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }
    ctx.restore();
  }

  function drawArrows(segs) {
    ctx.fillStyle = "rgba(15, 23, 42, 0.78)";
    for (const s of segs) {
      if (!["seal", "arc"].includes(s.kind) || s.points_base.length < 2) continue;
      const step = Math.max(14, Math.min(70, s.length_mm / 6));
      let acc = step / 2;
      const P = s.points_base;
      for (let i = 1; i < P.length; i++) {
        const segLen = Math.hypot(P[i][0] - P[i - 1][0], P[i][1] - P[i - 1][1], P[i][2] - P[i - 1][2]);
        while (acc <= segLen && segLen > 0) {
          const u = acc / segLen;
          const m = [P[i - 1][0] + (P[i][0] - P[i - 1][0]) * u, P[i - 1][1] + (P[i][1] - P[i - 1][1]) * u, P[i - 1][2] + (P[i][2] - P[i - 1][2]) * u];
          const a = project(P[i - 1]), b = project(P[i]), c = project(m);
          if (a && b && c) {
            const ang = Math.atan2(b[1] - a[1], b[0] - a[0]);
            ctx.save(); ctx.translate(c[0], c[1]); ctx.rotate(ang);
            ctx.beginPath(); ctx.moveTo(5, 0); ctx.lineTo(-4, -3.5); ctx.lineTo(-2, 0); ctx.lineTo(-4, 3.5); ctx.closePath(); ctx.fill();
            ctx.restore();
          }
          acc += step;
        }
        acc -= segLen;
      }
    }
  }

  function drawStartMarkers(segs) {
    const seen = new Set();
    ctx.font = "700 11px Segoe UI, sans-serif";
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    for (const s of segs) {
      if (!["seal", "arc"].includes(s.kind)) continue;
      const key = `${s.object_id}|${s.repeat_index}|${s.loop_index}`;
      if (seen.has(key)) continue;
      seen.add(key);
      const p = project(s.points_base[0]);
      if (!p) continue;
      const i = objIndex(s.object_id);
      const first = s.repeat_index === 0 && s.loop_index === 0;
      const r = first ? 8 : 6;
      const col = PALETTE[Math.max(0, i) % PALETTE.length];
      ctx.fillStyle = first ? col : "#ffffff";
      ctx.strokeStyle = col; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(p[0], p[1], r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      ctx.fillStyle = first ? "#ffffff" : col;
      ctx.fillText(first ? String(i + 1) : String(s.repeat_index + 1), p[0], p[1] + 0.5);
      const e = project(s.points_base[s.points_base.length - 1]);
      if (e && first) { ctx.fillStyle = col; ctx.fillRect(e[0] - 3, e[1] - 3, 6, 6); }
    }
    ctx.textAlign = "start"; ctx.textBaseline = "alphabetic";
  }

  function drawPoints(segs) {
    for (const s of segs) {
      if (!["seal", "arc", "tail"].includes(s.kind)) continue;
      if (state.selectedId && s.object_id !== state.selectedId) continue;
      ctx.fillStyle = objColor(s.object_id);
      for (const p of s.points_base) {
        const q = project(p);
        if (!q) continue;
        ctx.beginPath(); ctx.arc(q[0], q[1], 2.4, 0, Math.PI * 2); ctx.fill();
      }
    }
    const h = state.hlPoint;
    if (h) {
      const q = project(h);
      if (q) { ctx.strokeStyle = "#0f172a"; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(q[0], q[1], 6, 0, Math.PI * 2); ctx.stroke(); }
    }
  }

  function selectedHandles() {
    const o = selected();
    if (!o || o.enabled === false) return [];
    const fr = frameJS();
    const z = +(o.z_offset_mm || 0);
    return handlesFor(o).map((h) => ({ ...h, base: fr.toBase(h.p[0], h.p[1], o.type === "move_pose" ? +(o.pose?.z || 0) : z) }));
  }

  function drawHandles(fr) {
    const o = selected();
    if (!o) return;
    const color = objColor(o.id);
    const hs = selectedHandles();
    const cLocal = objectCenterLocal(o);
    const cScreen = project(fr.toBase(cLocal[0], cLocal[1], +(o.z_offset_mm || 0)));

    for (const h of hs) {
      const s = project(h.base);
      if (!s) continue;
      const hot = (state.hover?.type === "handle" && state.hover.id === h.id) || state.drag?.handle?.id === h.id;
      ctx.fillStyle = h.move ? color : "#ffffff";
      ctx.strokeStyle = color; ctx.lineWidth = 2.2;
      ctx.beginPath();
      if (h.move) ctx.rect(s[0] - (hot ? 7 : 5.5), s[1] - (hot ? 7 : 5.5), hot ? 14 : 11, hot ? 14 : 11);
      else ctx.arc(s[0], s[1], hot ? 8 : 6, 0, Math.PI * 2);
      ctx.fill(); ctx.stroke();
      if (h.rot) { ctx.beginPath(); ctx.arc(s[0], s[1], 11, -2.3, 0.6); ctx.stroke(); }

      if (h.label && hot) {
        // Desloca rótulo radialmente para fora do centro da forma durante hover/arraste
        let dx = 14, dy = -16;
        if (cScreen && !h.move) {
          const vx = s[0] - cScreen[0], vy = s[1] - cScreen[1];
          const vl = Math.hypot(vx, vy);
          if (vl > 4) {
            const ux = vx / vl, uy = vy / vl;
            ctx.font = "600 11px Segoe UI, sans-serif";
            const lw = ctx.measureText(h.label).width + 12;
            dx = ux >= 0 ? ux * 16 + 6 : ux * 16 - lw - 6;
            dy = uy * 18 + (Math.abs(uy) < 0.35 ? -16 : 0);
          }
        }
        drawPillLabel(s[0] + dx, s[1] + dy, h.label, { bg: "rgba(255,255,255,0.96)", border: "#94a3b8", fg: "#0f172a" });
      }
    }
  }

  function drawDraft(fr) {
    if (!state.drawing) return;
    const strokes = state.drawStrokes || [];
    const active = activeDrawStroke();
    const hov = state.hover?.type === "draft" ? state.hover : null;
    const hBase = hov ? fr.toBase(hov.p[0], hov.p[1], 0) : null;

    ctx.save();
    ctx.lineJoin = "round";
    ctx.lineCap = "round";

    for (const st of strokes) {
      const ptsLocal = st.points;
      const ptsBase = ptsLocal.map((p) => fr.toBase(p[0], p[1], 0));
      const isCurrent = st === active && !st.finished;

      if (ptsBase.length >= 2) {
        ctx.strokeStyle = "rgba(2, 132, 199, 0.18)";
        ctx.lineWidth = 9;
        strokePath(ptsBase);
        ctx.strokeStyle = "#0284c7";
        ctx.lineWidth = 2.8;
        strokePath(ptsBase);
      }

      if (st.closed && ptsBase.length >= 3) {
        ctx.setLineDash(isCurrent ? [4, 4] : []);
        ctx.strokeStyle = isCurrent ? "rgba(2, 132, 199, 0.72)" : "#0284c7";
        ctx.lineWidth = 2.4;
        strokePath([ptsBase[ptsBase.length - 1], ptsBase[0]]);
        ctx.setLineDash([]);
      }

      if (isCurrent && ptsBase.length >= 1 && hBase && !st.freehand) {
        ctx.setLineDash([5, 4]);
        ctx.strokeStyle = hov.closeHit ? "#16a34a" : "rgba(2, 132, 199, 0.78)";
        ctx.lineWidth = 2;
        strokePath([ptsBase[ptsBase.length - 1], hBase]);
        ctx.setLineDash([]);
      }

      const step = st.freehand && ptsLocal.length > 25 ? Math.ceil(ptsLocal.length / 20) : 1;
      for (let i = 0; i < ptsBase.length; i++) {
        if (i > 0 && i < ptsBase.length - 1 && i % step !== 0) continue;
        const s = project(ptsBase[i]);
        if (!s) continue;
        const isStart = i === 0;
        const closeReady = isCurrent && isStart && hov?.closeHit;
        ctx.beginPath();
        ctx.arc(s[0], s[1], closeReady ? 7.5 : isStart ? 5.5 : 3.8, 0, Math.PI * 2);
        ctx.fillStyle = closeReady ? "#16a34a" : isStart ? "#ffffff" : "#0284c7";
        ctx.fill();
        ctx.lineWidth = 2;
        ctx.strokeStyle = closeReady ? "#ffffff" : "#0284c7";
        ctx.stroke();
      }
    }

    // Mira do ponteiro e placa de coordenadas / distância em tempo real
    if (hBase) {
      const sh = project(hBase);
      if (sh) {
        ctx.beginPath();
        ctx.arc(sh[0], sh[1], hov.closeHit ? 8 : 5, 0, Math.PI * 2);
        ctx.strokeStyle = hov.closeHit ? "#16a34a" : "#0284c7";
        ctx.lineWidth = 1.6;
        ctx.stroke();
        let label = `${fmt(hov.p[0], 0)}, ${fmt(hov.p[1], 0)} mm`;
        const openPts = active && !active.finished && !active.freehand ? active.points : null;
        if (hov.closeHit) label = "Clique para fechar contorno";
        else if (openPts && openPts.length >= 1) {
          const prev = openPts[openPts.length - 1];
          const segLen = Math.hypot(hov.p[0] - prev[0], hov.p[1] - prev[1]);
          if (segLen >= 1) label += ` · ${fmt(segLen, 0)} mm`;
        }
        drawPillLabel(sh[0] + 12, sh[1] - 14, label, {
          bg: hov.closeHit ? "rgba(240, 253, 244, 0.96)" : "rgba(255, 255, 255, 0.95)",
          border: hov.closeHit ? "#86efac" : "#7dd3fc",
          fg: hov.closeHit ? "#166534" : "#075985",
        });
      }
    }
    ctx.restore();
  }

  const simActive = () => state.sim.playing || (state.sim.t > 0 && state.sim.t < state.sim.total);
  const robotOn = () => state.robotVisible;

  function currentArmState() {
    const R = visRig();
    if (simActive()) {
      const smp = simSample(state.sim.t);
      const sj = smp && simJoints(state.sim.t);
      return { q: sj ? sj.q : R.seed, makitaOn: !!(smp && smp.s && smp.s.makita_on), source: "Simulação" };
    }
    const realJ = Array.isArray(state.status?.live_joints) && state.status.live_joints.length === 6 && !state.status?.simulation;
    if (realJ) {
      return { q: state.status.live_joints.map((v) => (v * Math.PI) / 180), makitaOn: !!state.status?.makita_on, source: "Robô real" };
    }
    if (state.kin.liveQ) {
      return { q: state.kin.liveQ, makitaOn: !!state.status?.makita_on, source: "IK (atual)" };
    }
    return { q: R.seed, makitaOn: !!state.status?.makita_on, source: "Postura padrão" };
  }

  let jointHudRows = null;
  function ensureJointsHudRows() {
    if (jointHudRows) return jointHudRows;
    const host = $("joints-hud-list");
    if (!host) return null;
    host.replaceChildren();
    jointHudRows = HCR14_JOINT_SPECS.map((sp) => {
      const val = el("span", { cls: "jh-val", text: "0.0°" });
      const fill = el("div", { cls: "jh-fill" });
      const bar = el("div", { cls: "jh-bar" }, [fill]);
      const row = el("div", { cls: "jh-row" }, [
        el("div", { cls: "jh-row-top" }, [
          el("span", { cls: "jh-name" }, [document.createTextNode(sp.id), el("span", { text: sp.name })]),
          val,
        ]),
        bar,
        el("div", { cls: "jh-meta" }, [
          el("span", { text: `Faixa ${sp.min}° .. +${sp.max}°` }),
          el("span", { text: `Máx ${sp.maxVel}°/s` }),
        ]),
      ]);
      host.appendChild(row);
      return { row, val, fill, sp };
    });
    return jointHudRows;
  }

  function renderJointsHud() {
    const hud = $("joints-hud");
    if (!hud) return;
    const vis = !!(state.showJoints && !state.drawing);
    hud.hidden = !vis;
    if (!vis) return;
    const rows = ensureJointsHudRows();
    if (!rows) return;
    const arm = currentArmState();
    const srcEl = $("joints-hud-src");
    if (srcEl) srcEl.textContent = arm.source;
    rows.forEach(({ row, val, fill, sp }, idx) => {
      const degVal = ((arm.q[idx] ?? 0) * 180) / Math.PI;
      const absMax = Math.max(Math.abs(sp.min), Math.abs(sp.max));
      const ratio = absMax > 0 ? Math.abs(degVal) / absMax : 0;
      const outOfRange = degVal < sp.min || degVal > sp.max;
      row.className = "jh-row" + (outOfRange ? " err" : ratio >= 0.85 ? " warn" : "");
      val.textContent = `${degVal >= 0 ? "+" : ""}${degVal.toFixed(1)}°`;
      const pct = Math.min(50, (Math.abs(degVal) / absMax) * 50);
      if (degVal >= 0) {
        fill.style.left = "50%";
        fill.style.width = `${pct.toFixed(1)}%`;
      } else {
        fill.style.left = `${(50 - pct).toFixed(1)}%`;
        fill.style.width = `${pct.toFixed(1)}%`;
      }
    });
  }

  function drawJointsOverlay(q) {
    const R = visRig();
    const { frames } = KIN.fk(R.model, q);
    const k = R.S;
    ctx.save();
    for (let i = 0; i < 6; i++) {
      const T = frames[i];
      const o = i === 0
        ? [R.B[0], R.B[1], R.B[2] + 38 * k]
        : [T[3] + R.B[0], T[7] + R.B[1], T[11] + R.B[2]];
      const zAx = [T[2], T[6], T[10]];
      const pA = add(o, mul(zAx, -55 * k));
      const pB = add(o, mul(zAx, 55 * k));
      const sp = HCR14_JOINT_SPECS[i];
      const degVal = ((q[i] ?? 0) * 180) / Math.PI;
      const outOfRange = degVal < sp.min || degVal > sp.max;
      const nearLimit = !outOfRange && Math.abs(degVal) >= 0.85 * sp.max;
      const strokeCol = outOfRange ? "#dc2626" : nearLimit ? "#d97706" : "#0369a1";

      ctx.strokeStyle = strokeCol;
      ctx.lineWidth = 2.2;
      strokePath([pA, pB]);

      const sc = project(o);
      const sb = project(pB);
      if (sb) {
        ctx.fillStyle = strokeCol;
        ctx.beginPath();
        ctx.arc(sb[0], sb[1], 3.2, 0, Math.PI * 2);
        ctx.fill();
      }
      if (sc) {
        ctx.fillStyle = "#ffffff";
        ctx.strokeStyle = strokeCol;
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        ctx.arc(sc[0], sc[1], 5, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();

        const offX = i % 2 === 0 ? 12 : -76;
        const offY = i === 4 ? -18 : i === 5 ? 16 : -6;
        drawPillLabel(sc[0] + offX, sc[1] + offY, `${sp.id} ${degVal.toFixed(0)}°`, {
          bg: outOfRange ? "rgba(254, 242, 242, 0.95)" : nearLimit ? "rgba(255, 251, 235, 0.95)" : "rgba(255, 255, 255, 0.94)",
          border: strokeCol,
          fg: outOfRange ? "#b91c1c" : nearLimit ? "#92400e" : "#075985",
        });
      }
    }
    ctx.restore();
  }

  function drawRobots() {
    if (!robotOn()) { drawArm(null); return; }
    const arm = currentArmState();
    drawArm(arm.q, { makitaOn: arm.makitaOn });
  }

  function drawLiveTcp() {
    if (state.drawing) return;
    const tr = state.tcpTrail;
    if (tr.length > 1) { ctx.strokeStyle = "rgba(2, 132, 199, 0.55)"; ctx.lineWidth = 2; strokePath(tr); }
    if (simActive() && !state.status?.motion_busy) return;
    const p = state.status?.live_pose;
    if (!p) return;
    if (!robotOn() || !state.kin.liveQ) drawNozzle([p.x, p.y, p.z], "#0284c7", !!state.status?.makita_on, "robô");
    const tip = project([p.x, p.y, p.z]);
    if (tip) {
      ctx.save();
      ctx.fillStyle = "#0284c7";
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(tip[0], tip[1], 4.5, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      ctx.restore();
      if (!simActive() && (!robotOn() || !state.kin.liveQ)) {
        drawPillLabel(tip[0] + 10, tip[1] - 12, "robô agora", { bg: "rgba(240,249,255,0.95)", border: "#7dd3fc", fg: "#075985" });
      }
    }
  }

  let lastLiveKey = "";
  function updateLiveArm(st) {
    const p = st.live_pose;
    if (!p) return false;
    const key = `${p.x},${p.y},${p.z},${p.rx},${p.ry},${p.rz},${(st.live_joints || []).join(",")},${kinModel().tool}`;
    if (key === lastLiveKey && state.kin.liveQ) return false;
    lastLiveKey = key;
    const RT = KIN.rotZYX(p.rx ?? 180, p.ry ?? 0, p.rz ?? 0);
    const r = ikRig([p.x, p.y, p.z], RT, state.kin.liveQ || visRig().seed, state.kin.liveQ ? 30 : 150);
    state.kin.liveQ = r.ok ? r.q : null;
    const realJ = Array.isArray(st.live_joints) && st.live_joints.length === 6 && !st.simulation;
    if (realJ) {
      const t = KIN.pos(KIN.fk(kinModel(), st.live_joints.map((v) => (v * Math.PI) / 180)).tcp);
      state.kin.modelErr = Math.hypot(t[0] - p.x, t[1] - p.y, t[2] - p.z);
    } else state.kin.modelErr = null;
    const hint = $("kin-hint");
    if (hint) {
      hint.textContent = state.kin.modelErr === null
        ? "Ajusta o comprimento do bico no desenho 3D (braço ilustrativo) e no diagnóstico do modelo cinemático real."
        : `Modelo real vs robô agora: ${state.kin.modelErr.toFixed(1)} mm. Acima de ~10 mm, ajuste o comprimento do bico.`;
    }
    return true;
  }

  function drawNozzle(p, color, makitaOn, label) {
    const tip = project(p), top = project([p[0], p[1], p[2] + 80]);
    if (!tip || !top) return;
    ctx.strokeStyle = "rgba(15, 23, 42, 0.78)"; ctx.lineWidth = 5; ctx.lineCap = "round";
    ctx.beginPath(); ctx.moveTo(top[0], top[1]); ctx.lineTo(tip[0], tip[1]); ctx.stroke();
    ctx.fillStyle = makitaOn ? "#ea580c" : color;
    ctx.beginPath(); ctx.arc(tip[0], tip[1], makitaOn ? 7 : 5.5, 0, Math.PI * 2); ctx.fill();
    if (makitaOn) { ctx.strokeStyle = "rgba(234, 88, 12, 0.35)"; ctx.lineWidth = 6; ctx.beginPath(); ctx.arc(tip[0], tip[1], 12, 0, Math.PI * 2); ctx.stroke(); }
    if (label) drawPillLabel(top[0] + 8, top[1], label, { bg: "rgba(240,249,255,0.95)", border: "#7dd3fc", fg: "#075985" });
  }

  function drawSimTool() {
    if (state.drawing) return;
    const sim = state.sim;
    if (!(sim.playing || (sim.t > 0 && sim.t < sim.total))) return;
    const smp = simSample(sim.t);
    if (!smp) return;
    const trail = sim.keys.slice(0, smp.i + 1).map((k) => k.p);
    trail.push(smp.p);
    ctx.strokeStyle = "rgba(15, 23, 42, 0.58)"; ctx.lineWidth = 2; ctx.setLineDash([]);
    strokePath(trail);
    const mk = !!(smp.s && smp.s.makita_on);
    if (!robotOn()) drawNozzle(smp.p, "#0f172a", mk, null);
    const tip = project(smp.p);
    if (tip) {
      ctx.fillStyle = mk ? "#ea580c" : "#0f172a";
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(tip[0], tip[1], mk ? 5.5 : 4, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      if (mk) {
        ctx.strokeStyle = "rgba(234, 88, 12, 0.45)";
        ctx.lineWidth = 4;
        ctx.beginPath(); ctx.arc(tip[0], tip[1], 10, 0, Math.PI * 2); ctx.stroke();
      }
    }
  }

  // =====================================================================================
  // Interação com a vista 3D
  // =====================================================================================
  function canvasXY(e) { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }
  const snapLen = (alt) => (v) => (state.snap && !alt ? Math.round(v / 5) * 5 : Math.round(v * 10) / 10);
  const snapAng = (alt) => (v) => (state.snap && !alt ? Math.round(v / 5) * 5 : Math.round(v));

  function hitHandle(x, y) {
    let best = null;
    for (const h of selectedHandles()) {
      const s = project(h.base);
      if (!s) continue;
      const d = Math.hypot(s[0] - x, s[1] - y);
      if (d < 12 && (!best || d < best.d)) best = { d, h };
    }
    return best?.h || null;
  }
  function hitSegment(x, y) {
    let best = null;
    for (const s of state.compiled?.segments || []) {
      if (!["seal", "arc", "tail"].includes(s.kind)) continue;
      const P = s.points_base;
      for (let i = 1; i < P.length; i++) {
        const a = project(P[i - 1]), b = project(P[i]);
        if (!a || !b) continue;
        const dx = b[0] - a[0], dy = b[1] - a[1];
        const l2 = dx * dx + dy * dy || 1;
        const u = Math.max(0, Math.min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / l2));
        const d = Math.hypot(x - (a[0] + u * dx), y - (a[1] + u * dy));
        if (d < 7 && (!best || d < best.d)) best = { d, s };
      }
    }
    return best?.s || null;
  }
  function hitCandidateSeam(x, y) {
    if (!state.scene || !state.showCandidates) return null;
    const fr = frameJS();
    const selectedSeamIds = new Set(
      (state.recipe?.objects || []).filter((o) => o.type === "seam_3d" && o.seam_id).map((o) => o.seam_id)
    );
    let best = null;
    for (const seam of visibleCandidateSeams()) {
      if (selectedSeamIds.has(seam.id)) continue;
      const P = (seam.points_local || []).map((p) => fr.toBase(p[0], p[1], p[2] || 0));
      for (let i = 1; i < P.length; i++) {
        const a = project(P[i - 1]), b = project(P[i]);
        if (!a || !b) continue;
        const dx = b[0] - a[0], dy = b[1] - a[1];
        const l2 = dx * dx + dy * dy || 1;
        const u = Math.max(0, Math.min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / l2));
        const d = Math.hypot(x - (a[0] + u * dx), y - (a[1] + u * dy));
        if (d < 9 && (!best || d < best.d)) best = { d, seam };
      }
    }
    return best?.seam || null;
  }

  function hitPoint(x, y) {
    let best = null;
    for (const s of state.compiled?.segments || []) {
      if (!["seal", "arc", "tail"].includes(s.kind)) continue;
      if (state.selectedId && s.object_id !== state.selectedId) continue;
      s.points_base.forEach((p, i) => {
        const q = project(p);
        if (!q) return;
        const d = Math.hypot(q[0] - x, q[1] - y);
        if (d < 6 && (!best || d < best.d)) best = { d, p, s, i };
      });
    }
    return best;
  }

  function showTip(x, y, text) {
    const t = $("tooltip");
    if (!text) { t.hidden = true; return; }
    t.textContent = text;
    t.style.left = `${x}px`; t.style.top = `${y}px`;
    t.hidden = false;
  }

  canvas.addEventListener("contextmenu", (e) => e.preventDefault());
  const roundHalfMm = (v) => Math.round(v * 2) / 2;
  const activeDrawStroke = () => (state.drawStrokes && state.drawStrokes.length ? state.drawStrokes[state.drawStrokes.length - 1] : null);
  const isNearDrawStart = (sx, sy) => {
    const st = activeDrawStroke();
    if (!state.drawing || !st || st.finished || st.points.length < 3) return false;
    const p0 = frameJS().toBase(st.points[0][0], st.points[0][1], 0);
    const s0 = project(p0);
    return !!(s0 && Math.hypot(sx - s0[0], sy - s0[1]) <= 14);
  };
  function rdpSimplify(pts, eps = 1.4) {
    if (pts.length <= 2) return pts.slice();
    const a = pts[0], b = pts[pts.length - 1];
    const dx = b[0] - a[0], dy = b[1] - a[1], len2 = dx * dx + dy * dy;
    let bestD = -1, idx = 0;
    for (let i = 1; i < pts.length - 1; i++) {
      const p = pts[i];
      const t = len2 > 1e-9 ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2)) : 0;
      const d = Math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy));
      if (d > bestD) { bestD = d; idx = i; }
    }
    if (bestD > eps) {
      const L = rdpSimplify(pts.slice(0, idx + 1), eps);
      const R = rdpSimplify(pts.slice(idx), eps);
      return [...L.slice(0, -1), ...R];
    }
    return [a, b];
  }
  canvas.addEventListener("pointerdown", (e) => {
    canvas.setPointerCapture(e.pointerId);
    const [x, y] = canvasXY(e);
    if (state.drawing) {
      if (e.button === 2 || e.shiftKey) {
        state.drag = { mode: "pan", x, y, cam: { ...state.cam } };
        canvas.classList.add("dragging");
        return;
      }
      if (e.button !== 0) return;
      if (isNearDrawStart(x, y)) {
        const st = activeDrawStroke();
        st.closed = true;
        st.finished = true;
        updateDrawBanner();
        requestRender();
        return;
      }
      const p = pickLocal(x, y, 0);
      if (p) {
        const L = snapLen(e.altKey);
        const pt = [L(p[0]), L(p[1])];
        let st = activeDrawStroke();
        let createdNewStroke = false;
        if (!st || st.finished || st.freehand) {
          st = { points: [], closed: false, freehand: false, finished: false };
          state.drawStrokes.push(st);
          createdNewStroke = true;
        }
        const hadBefore = st.points.length > 0;
        const last = st.points[st.points.length - 1];
        if (!last || Math.hypot(pt[0] - last[0], pt[1] - last[1]) >= 1.5) {
          st.points.push(pt);
          updateDrawBanner();
        }
        state.drag = { mode: "draw", stroke: st, createdNewStroke, startX: x, startY: y, startRaw: p, dragged: false, hadBefore };
        requestRender();
      }
      return;
    }
    if (e.button === 0 && !e.shiftKey) {
      const h = hitHandle(x, y);
      if (h) {
        const o = selected();
        const zl = o.type === "move_pose" ? +(o.pose?.z || 0) : +(o.z_offset_mm || 0);
        const start = pickLocal(x, y, zl);
        state.drag = { mode: "handle", handle: h, obj: o, zl, start, anchor: h.p.slice(), last: h.p.slice() };
        canvas.classList.add("handle");
        return;
      }
      const s = hitSegment(x, y);
      if (s) { state.drag = { mode: "click-seg", s, x, y }; return; }
      const cs = hitCandidateSeam(x, y);
      if (cs) { state.drag = { mode: "click-cand", seam: cs, x, y }; return; }
    }
    state.drag = { mode: e.button === 2 || e.shiftKey ? "pan" : "orbit", x, y, cam: { ...state.cam } };
    canvas.classList.add("dragging");
  });
  canvas.addEventListener("pointermove", (e) => {
    const [x, y] = canvasXY(e);
    const d = state.drag;
    if (d?.mode === "orbit") {
      state.cam.yaw = d.cam.yaw - (x - d.x) * 0.35;
      state.cam.pitch = Math.max(-5, Math.min(89.5, d.cam.pitch + (y - d.y) * 0.3));
      if (state.view !== "3d") {
        state.view = "3d";
        ["3d", "top", "side"].forEach((k) => {
          const b = $(`v-${k}`);
          b.classList.toggle("active", k === "3d");
          b.setAttribute("aria-pressed", String(k === "3d"));
        });
      }
      requestRender();
      return;
    }
    if (d?.mode === "pan") {
      const k = state.cam.dist / camBasis.focal;
      const b = camBasis;
      const mv = add(mul(b.r, -(x - d.x) * k), mul(b.u, (y - d.y) * k));
      state.cam.tx = d.cam.tx + mv[0]; state.cam.ty = d.cam.ty + mv[1]; state.cam.tz = d.cam.tz + mv[2];
      requestRender();
      return;
    }
    if (d?.mode === "handle") {
      const p = pickLocal(x, y, d.zl);
      if (!p || !d.start) return;
      const o = d.obj;
      if (d.handle.move) {
        const L = snapLen(e.altKey);
        const target = [L(d.anchor[0] + p[0] - d.start[0]), L(d.anchor[1] + p[1] - d.start[1])];
        moveObject(o, target[0] - d.last[0], target[1] - d.last[1]);
        d.last = target;
      } else {
        d.handle.set(o, p[0], p[1], snapLen(e.altKey), snapAng(e.altKey));
      }
      refreshEditorValues(o);
      changed();
      requestRender();
      return;
    }
    if (d?.mode === "draw" && state.drawing && d.stroke) {
      const p = pickLocal(x, y, 0);
      if (!p) return;
      const st = d.stroke;
      if (!d.dragged && Math.hypot(x - d.startX, y - d.startY) > 6) {
        d.dragged = true;
        st.freehand = true;
        if (!d.hadBefore && st.points.length === 1) {
          st.points[0] = [roundHalfMm(d.startRaw[0]), roundHalfMm(d.startRaw[1])];
        }
      }
      if (d.dragged) {
        const last = st.points[st.points.length - 1];
        if (!last || Math.hypot(p[0] - last[0], p[1] - last[1]) >= 5) {
          st.points.push([roundHalfMm(p[0]), roundHalfMm(p[1])]);
          updateDrawBanner();
        }
        state.hover = { type: "draft", p: [roundHalfMm(p[0]), roundHalfMm(p[1])], closeHit: false };
        requestRender();
      }
      return;
    }
    if (d?.mode === "click-seg" || d?.mode === "click-cand") return;
    if (state.drawing) {
      showTip(0, 0, null);
      const closeHit = isNearDrawStart(x, y);
      if (closeHit) {
        state.hover = { type: "draft", p: activeDrawStroke().points[0].slice(), closeHit: true };
      } else {
        const p = pickLocal(x, y, 0);
        state.hover = p ? { type: "draft", p: p.map(snapLen(e.altKey)), closeHit: false } : null;
      }
      requestRender();
      return;
    }
    const h = hitHandle(x, y);
    if (h) {
      state.hover = { type: "handle", id: h.id };
      canvas.classList.add("handle");
      showTip(x, y, h.move ? "Arraste para mover a forma" : `Arraste: ${h.label}`);
      requestRender();
      return;
    }
    canvas.classList.remove("handle");
    if (state.showPoints) {
      const hp = hitPoint(x, y);
      if (hp) {
        state.hlPoint = hp.p;
        const c = captionFor(hp.s);
        showTip(x, y, `${c.num}. ${c.name} · ponto ${hp.i + 1}\nX ${hp.p[0].toFixed(1)}  Y ${hp.p[1].toFixed(1)}  Z ${hp.p[2].toFixed(1)} (Base)`);
        requestRender();
        return;
      }
    }
    const s = hitSegment(x, y);
    if (s) {
      const newHover = { type: "seg", objectId: s.object_id };
      const c = captionFor(s);
      showTip(x, y, `${c.num}. ${c.name} — clique para editar`);
      if (JSON.stringify(newHover) !== JSON.stringify(state.hover) || state.hlPoint || state.hoverPartIds.size) {
        state.hover = newHover; state.hlPoint = null; state.hoverPartIds = new Set(); requestRender();
      }
      return;
    }
    const cs = hitCandidateSeam(x, y);
    const newHover = cs ? { type: "cand", seamId: cs.id } : null;
    if (cs) {
      const accTxt = cs.accessible_top === false ? " · ⚠ oculta/lateral" : "";
      const csTitle = (cs.part_names && cs.part_names.length)
        ? cs.part_names.map(prettyPartName).join(" ↔ ")
        : seamShortTitle(cs);
      showTip(x, y, `${csTitle} · ${fmt(cs.length_mm, 1)} mm${accTxt}\nClique para incluir na sequência`);
    } else {
      showTip(0, 0, null);
    }
    if (JSON.stringify(newHover) !== JSON.stringify(state.hover) || state.hlPoint) {
      state.hover = newHover;
      state.hlPoint = null;
      state.hoverPartIds = new Set(cs?.parts || []);
      requestRender();
    }
  });
  const endDrag = (e) => {
    const d = state.drag;
    state.drag = null;
    canvas.classList.remove("dragging");
    if (d?.mode === "draw" && state.drawing && d.stroke) {
      const st = d.stroke;
      if (d.dragged) {
        const [x, y] = canvasXY(e);
        const p = pickLocal(x, y, 0);
        if (p) {
          const last = st.points[st.points.length - 1];
          if (!last || Math.hypot(p[0] - last[0], p[1] - last[1]) >= 2.5) {
            st.points.push([roundHalfMm(p[0]), roundHalfMm(p[1])]);
          }
        }
        if (st.points.length >= 2) {
          st.points = rdpSimplify(st.points, 1.4);
          if (st.points.length >= 6) {
            const p0 = st.points[0], pn = st.points[st.points.length - 1];
            if (Math.hypot(pn[0] - p0[0], pn[1] - p0[1]) <= 16) {
              if (Math.hypot(pn[0] - p0[0], pn[1] - p0[1]) <= 8) st.points.pop();
              st.closed = true;
            }
          }
          st.finished = true;
        } else {
          // Arraste mínimo descartado para não poluir com ponto isolado
          const idx = state.drawStrokes.indexOf(st);
          if (idx >= 0 && st.points.length < 2) state.drawStrokes.splice(idx, 1);
        }
      }
      // Mantém a tela de desenho ativa até o operador clicar em Confirmar ou Cancelar
      updateDrawBanner();
      requestRender();
      return;
    }
    if (d?.mode === "click-seg") {
      const [x, y] = canvasXY(e);
      if (Math.hypot(x - d.x, y - d.y) < 5) select(d.s.object_id);
    } else if (d?.mode === "click-cand") {
      const [x, y] = canvasXY(e);
      if (Math.hypot(x - d.x, y - d.y) < 5) toggleCandidateSeam(d.seam, true);
    } else if (d?.mode === "handle") {
      changed({ immediate: true });
    } else if (d && (d.mode === "orbit" || d.mode === "pan")) {
      const [x, y] = canvasXY(e);
      if (Math.hypot(x - d.x, y - d.y) < 3 && state.selectedId) select(null);
    }
  };
  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointercancel", () => { state.drag = null; canvas.classList.remove("dragging"); });
  canvas.addEventListener("pointerleave", () => { if (!state.drag) showTip(0, 0, null); });
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const c = state.cam;
    const newDist = Math.max(60, Math.min(8000, c.dist * Math.pow(1.0015, e.deltaY)));
    const [x, y] = canvasXY(e);
    const hit = pickLocal(x, y, 0);
    if (hit) {
      const P = frameJS().toBase(hit[0], hit[1], 0);
      const k = 1 - newDist / c.dist;
      c.tx += (P[0] - c.tx) * k; c.ty += (P[1] - c.ty) * k; c.tz += (P[2] - c.tz) * k;
    }
    c.dist = newDist;
    requestRender();
  }, { passive: false });
  canvas.addEventListener("dblclick", () => {
    if (!state.drawing) return;
    const st = activeDrawStroke();
    if (st && st.points.length >= 2) {
      st.finished = true;
      updateDrawBanner();
      requestRender();
    }
  });

  /** Atualiza inputs do inspetor direito durante arraste no 3D (sem reconstruir o DOM). */
  function refreshEditorValues(o) {
    const host = $("inspector-body");
    if (!host || host.dataset.id !== o.id) return;
    host.querySelectorAll(".field").forEach((f) => {
      const k = f.dataset.key;
      const target = o.type === "move_pose" && ["x", "y", "z"].includes(k) ? o.pose : o;
      if (!(k in target)) return;
      const v = target[k];
      const [num, rng] = f.querySelectorAll("input");
      if (num) num.value = String(Math.round(v * 100) / 100);
      if (rng) rng.value = String(v);
    });
    if (o.type === "polyline_spline") {
      const rows = host.querySelectorAll(".pt-row");
      rows.forEach((r, i) => {
        const ins = r.querySelectorAll("input");
        if (o.points[i] && ins.length >= 2) { ins[0].value = String(o.points[i][0]); ins[1].value = String(o.points[i][1]); }
      });
    }
  }

  // desenho livre
  function totalDrawPoints() {
    let n = 0;
    for (const s of state.drawStrokes || []) n += s.points.length;
    return n;
  }
  function validDrawStrokes() {
    return (state.drawStrokes || []).filter((s) => s.points.length >= 2);
  }
  function updateDrawBanner() {
    const strokes = state.drawStrokes || [];
    const totalPts = totalDrawPoints();
    const validCnt = validDrawStrokes().length;
    const last = activeDrawStroke();
    $("draw-count").textContent = String(totalPts);
    if ($("draw-undo")) $("draw-undo").disabled = totalPts === 0;
    if ($("draw-clear")) $("draw-clear").disabled = strokes.length === 0 && totalPts === 0;
    if ($("draw-close")) {
      const canClose = !!(last && last.points.length >= 3);
      $("draw-close").disabled = !canClose;
      $("draw-close").classList.toggle("active", !!(last && last.closed));
      $("draw-close").setAttribute("aria-pressed", String(!!(last && last.closed)));
    }
    if ($("draw-finish")) $("draw-finish").disabled = validCnt === 0;
  }
  function undoDrawPoint() {
    const strokes = state.drawStrokes;
    if (!state.drawing || !strokes || !strokes.length) return;
    const last = strokes[strokes.length - 1];
    if (last.freehand || last.points.length <= 1) {
      strokes.pop();
    } else {
      last.points.pop();
      if (last.points.length < 3) last.closed = false;
      last.finished = false;
    }
    updateDrawBanner();
    requestRender();
  }
  function clearDrawStrokes() {
    if (!state.drawing) return;
    state.drawStrokes = [];
    if (state.hover?.type === "draft") state.hover.closeHit = false;
    updateDrawBanner();
    requestRender();
  }
  function startDrawing() {
    if (state.drawing) return;
    state.sim.playing = false;
    updateTimelineUI();
    state.drawRestore = { view: state.view, robotVisible: state.robotVisible };
    state.drawing = true;
    state.drawStrokes = [];
    state.selectedId = null;
    state.hover = null;
    showTip(0, 0, null);
    renderSequence();
    renderInspector();
    state.robotVisible = false;
    syncRobotButton();
    renderJointsHud();
    $("draw-banner").hidden = false;
    $("v-draw").classList.add("active");
    $("v-draw").setAttribute("aria-pressed", "true");
    canvas.classList.add("drawing");
    updateDrawBanner();
    setView("top");
    // Orienta a bancada horizontalmente e centralizada com folga sob a barra de desenho
    const { side } = cellFrameBasis();
    const benchYaw = (Math.atan2(side[0], -side[1]) * 180) / Math.PI;
    state.cam.yaw = benchYaw;
    state.cam.pitch = 89.5;
    fitView(true);
  }
  function finishDrawing() {
    const strokes = validDrawStrokes().map((s) => ({
      points: s.points.slice(),
      closed: !!s.closed,
      smooth: !!(s.freehand || s.points.length >= 3),
    }));
    stopDrawing({ restore: false });
    if (strokes.length) {
      for (const s of strokes) {
        addObject("polyline_spline", {
          type: "polyline_spline",
          name: "Caminho livre",
          points: s.points,
          smooth: s.smooth,
          closed: s.closed,
        });
      }
    } else {
      toast("Desenhe no plano (arraste ou marque 2+ pontos) antes de confirmar.", true);
    }
    state.robotVisible = true;
    syncRobotButton();
    setView("3d");
    updateTimelineUI();
    renderJointsHud();
  }
  function stopDrawing({ restore = true } = {}) {
    state.drawing = null;
    state.drawStrokes = [];
    state.drawRestore = null;
    if (state.drag?.mode === "draw") state.drag = null;
    if (state.hover?.type === "draft") state.hover = null;
    $("draw-banner").hidden = true;
    $("v-draw").classList.remove("active");
    $("v-draw").setAttribute("aria-pressed", "false");
    canvas.classList.remove("drawing");
    if (restore) {
      state.robotVisible = true;
      syncRobotButton();
      setView("3d");
      updateTimelineUI();
      renderJointsHud();
    } else {
      requestRender();
    }
  }

  // =====================================================================================
  // Painel de pontos (ancorado na aba Pontos do inspetor direito)
  // =====================================================================================
  function renderPointsPanel() {
    const body = $("pp-body");
    body.replaceChildren();
    const segs = (state.compiled?.segments || []).filter((s) => ["seal", "arc", "tail"].includes(s.kind) && s.repeat_index === 0 && s.loop_index === 0);
    const sel = selected();
    $("pp-title").textContent = sel ? `Pontos · ${objIndex(sel.id) + 1}. ${sel.name}` : "Pontos de todas as formas";
    $("pp-sub").textContent = "Coordenadas na Base (mm). Passe o mouse para destacar no 3D. ● = selante.";
    let total = 0;
    let lastObj = null;
    for (const s of segs) {
      if (sel && s.object_id !== sel.id) continue;
      if (s.object_id !== lastObj) {
        lastObj = s.object_id;
        const o = state.recipe.objects[objIndex(s.object_id)];
        if (!sel && o) body.appendChild(el("tr", { cls: "group" }, [el("td", { text: `${objIndex(o.id) + 1}. ${o.name}`, attrs: { colspan: "5" } })]));
      }
      s.points_base.forEach((p, i) => {
        if (total >= 1500) return;
        if (i === 0 && s.kind === "tail") return;
        total += 1;
        const tr = el("tr", { cls: s.makita_on ? "mk" : "" }, [
          el("td", { text: String(total) }), el("td", { text: p[0].toFixed(1) }), el("td", { text: p[1].toFixed(1) }), el("td", { text: p[2].toFixed(1) }), el("td"),
        ]);
        tr.addEventListener("mouseenter", () => { state.hlPoint = p; requestRender(); });
        tr.addEventListener("mouseleave", () => { state.hlPoint = null; requestRender(); });
        body.appendChild(tr);
      });
    }
    const badge = $("tab-points-count");
    if (badge) {
      badge.textContent = String(total);
      badge.hidden = total === 0;
    }
    if (!total) body.appendChild(el("tr", {}, [el("td", { text: "Sem pontos (adicione uma forma).", attrs: { colspan: "5" } })]));
  }

  function exportCsv() {
    const c = state.compiled;
    if (!c || !c.segments) { toast("Nada para exportar ainda.", true); return; }
    const rows = ["object_id,loop,repeat,kind,makita_on,x_local,y_local,z_local,x_base,y_base,z_base"];
    for (const s of c.segments) {
      for (let i = 0; i < s.points_local.length; i++) {
        const pl = s.points_local[i], pb = s.points_base[i];
        rows.push([s.object_id, s.loop_index, s.repeat_index, s.kind, s.makita_on ? 1 : 0, ...pl, ...pb].join(","));
      }
    }
    const blob = new Blob([rows.join("\n")], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${(state.recipe.name || "trajetoria").toLowerCase().replace(/[^a-z0-9_-]+/g, "_")}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  // =====================================================================================
  // Métricas, validação e fluxo Simular → Armar → Executar
  // =====================================================================================
  function updateMetrics() {
    const c = state.compiled;
    const pill = $("m-valid");
    if (state.compileError) {
      pill.textContent = `⚠ ${state.compileError}`;
      pill.className = "valid-pill err";
      pill.title = state.compileError;
    } else if (!c || !c.steps?.length) {
      pill.textContent = state.mode === "manual" ? "Adicione uma forma" : (state.scene ? "Marque uma junta" : "Carregue a peça");
      pill.className = "valid-pill warn";
      pill.title = "";
    } else if (!c.valid) {
      const v = (c.violations || [])[0];
      const o = v && state.recipe.objects[objIndex(v.object_id)];
      pill.textContent = `⚠ Fora da área segura${o ? `: ${objIndex(o.id) + 1}. ${o.name}` : ""}`;
      pill.className = "valid-pill err";
      pill.title = c.validation_error || "";
    } else if ((c.warnings || []).length) {
      pill.textContent = `✓ Área segura · ${c.warnings.length} aviso${c.warnings.length > 1 ? "s" : ""}`;
      pill.className = "valid-pill warn";
      pill.title = c.warnings.join("\n");
    } else {
      pill.textContent = "✓ Área segura";
      pill.className = "valid-pill ok";
      pill.title = "";
    }
    const m = c?.metrics || {};
    const plan = c?.plan || {};
    const lenEl = $("m-length");
    lenEl.textContent = c ? `${fmt(m.seal_length_mm || 0)} mm` : "";
    lenEl.title = c ? `${m.instance_count || 0} etapa${(m.instance_count || 0) === 1 ? "" : "s"} · ${fmt(m.travel_length_mm || 0)} mm no ar` : "";
    const est = plan.estimated_duration_s_at_speed_override;
    const timeEl = $("m-time");
    timeEl.textContent = est !== undefined ? `${fmt(est, 1)} s` : "";
    timeEl.title = est !== undefined ? `Tempo estimado em Speed ${fmt(plan.speed_override_pct)}%` : "";
    updateFlow();
  }

  function updateFlow() {
    const st = state.status;
    const online = !!st;
    const armed = !!st?.armed;
    const busy = !!st?.motion_busy;
    const valid = !!state.compiled?.valid && !state.compileError;
    const armBtn = $("btn-arm");
    armBtn.classList.toggle("armed", armed);
    $("btn-arm-label").textContent = armed ? "Desarmar" : "Armar";
    armBtn.disabled = !online || (busy && !armed);
    armBtn.title = !online ? "Ponte offline — reconecte para armar" : armed ? "Desarmar a ponte (bloqueia movimentos)" : "Confirmar checklist e armar a ponte";

    const run = $("btn-run");
    run.disabled = !online || !armed || !valid || busy;
    run.classList.toggle("busy", busy);
    $("btn-run-label").textContent = busy ? "Movendo…" : "Executar";
    run.title = !online
      ? "Ponte offline"
      : !valid
        ? "Corrija a trajetória (fora da área segura ou vazia)"
        : !armed
          ? "Arme a ponte primeiro (passo 2)"
          : "Executar no HCR-14";
  }

  async function armFlow() {
    if (!state.status) { toast("Ponte offline.", true); return; }
    if (state.status.armed) {
      try { await api("POST", "/disarm", {}); toast("Ponte desarmada."); } catch (err) { toast(err.message, true); }
      pollStatus();
      return;
    }
    const checks = [
      "A área de trabalho está livre (pessoas, mãos, cabos).",
      `O Speed do Teach Pendant está em ${fmt(state.status?.speed_override_pct ?? 10)}% (o mesmo da ponte).`,
      "Sei onde está o E-STOP físico e vou ficar ao alcance dele.",
    ];
    const boxes = [];
    const list = el("div", { cls: "checklist" }, checks.map((t) => {
      const cb = el("input", { attrs: { type: "checkbox" } });
      boxes.push(cb);
      cb.addEventListener("change", () => { $("modal-ok").disabled = !boxes.every((b) => b.checked); });
      return el("label", {}, [cb, el("span", { text: t })]);
    }));
    const body = el("div", {}, [el("p", { text: "Armar libera movimentos físicos do robô. Confirme:" }), list]);
    if (state.status && !state.status.simulation) body.appendChild(el("div", { cls: "warn-box", text: "⚠ Robô REAL conectado." }));
    const ok = await openModal({ title: "Armar o robô", body, okText: "Armar", okEnabled: false });
    if (!ok) return;
    try {
      await api("POST", "/arm", { armed: true, operator_confirmed: true });
      toast("Ponte armada. Revise e clique em Executar.");
    } catch (err) { toast(err.message, true); }
    pollStatus();
  }

  async function runFlow() {
    // Elimina race condition de debounce: compila a receita atual antes de abrir a confirmação
    await compileNow(true);
    const c = state.compiled;
    if (!c?.valid || state.compileError) {
      toast(state.compileError || c?.validation_error || "Trajetória inválida — corrija antes de executar.", true, 5000);
      return;
    }
    const m = c.metrics || {};
    const plan = c.plan || {};
    const usesMk = state.recipe.objects.some((o) => o.enabled !== false && ((isGeo(o) && makitaFor(o)) || (o.type === "makita" && o.state)));
    const dl = el("dl", { cls: "summary" });
    const row = (k, v) => dl.append(el("dt", { text: k }), el("dd", { text: v }));
    row("Etapas", `${m.instance_count} (${state.recipe.objects.filter((o) => o.enabled !== false).length} na lista${state.recipe.loop.count > 1 ? ` × ${state.recipe.loop.count} voltas` : ""})`);
    row("Caminho", `${fmt(m.seal_length_mm)} mm aplicando · ${fmt(m.travel_length_mm)} mm no ar`);
    row("Tempo estimado", `≈ ${fmt(plan.estimated_duration_s_at_speed_override, 1)} s (Speed ${fmt(plan.speed_override_pct)}%)`);
    row("Pistola Makita", usesMk ? "SERÁ ACIONADA" : "não usada");
    row("Altura mínima", `Z ${fmt(m.z_min_mm, 1)} mm (Base)`);
    const body = el("div", {}, [dl]);
    for (const w of c.warnings || []) body.appendChild(el("div", { cls: "warn-box", text: w }));
    if (!state.sim.watched) body.appendChild(el("div", { cls: "info-box", text: "Dica: você ainda não concluiu a simulação desta sequência (passo 1)." }));
    body.appendChild(el("div", { cls: "info-box", text: `O botão PARAR interrompe entre comandos e desliga a Makita; um lote já enviado termina (até ~${fmt(state.status?.software_stop_worst_latency_s ?? 0)} s). Parada imediata: E-STOP físico.` }));
    const ok = await openModal({ title: "Executar no HCR-14", body, okText: "Executar agora", danger: usesMk });
    if (!ok) return;
    try {
      state.tcpTrail = [];
      await api("POST", "/geometry/execute", { recipe: state.recipe, async: true });
      toast("Execução iniciada.");
    } catch (err) { toast(err.message, true); }
    pollStatus();
  }

  async function estop() {
    try {
      const res = await api("POST", "/stop", {});
      toast(res.message || "Parada registrada.", true, 6000);
    } catch (err) { toast(`Erro ao parar: ${err.message} — use o E-STOP físico!`, true, 8000); }
    pollStatus();
  }

  // =====================================================================================
  // Telemetria (com guarda monotônica pollSeq e timeout AbortController)
  // =====================================================================================
  let lastJobState = null;
  let pollSeq = 0;

  function updateEthLinkPill(st) {
    const pill = $("eth-link-pill");
    if (!pill) return;
    // Bolinha verde SOMENTE quando conectado ao robô físico; se offline ou apenas em simulação, permanece vermelha.
    const physicalConnected = !!(st && st.connected && !st.simulation);
    pill.className = `eth-pill ${physicalConnected ? "connected" : "disconnected"}`;

    if (!st) {
      pill.title = "Ethernet Modbus TCP/IP: ponte offline (sem conexão com o robô físico)";
      pill.setAttribute("aria-label", "Conexão Ethernet Modbus TCP/IP desconectada");
      return;
    }
    const cs = st.command_server || {};
    const reqCount = Number(cs.request_count || 0);
    const peerTxt = cs.last_peer || st.robot_endpoint || "192.168.1.104:502";
    if (physicalConnected) {
      const pollingTxt = cs.robot_polling_active ? "TX/RX ativo" : "aguardando Play no Rodi";
      pill.title = `Ethernet Modbus TCP/IP: conectado ao robô físico (${peerTxt}) · ${pollingTxt} · ${reqCount} frames`;
      pill.setAttribute("aria-label", `Conexão Ethernet Modbus TCP/IP ativa com o robô físico (${peerTxt})`);
    } else if (st.simulation) {
      pill.title = "Ethernet Modbus TCP/IP: desconectada do robô físico (somente simulação ativa)";
      pill.setAttribute("aria-label", "Conexão Ethernet Modbus TCP/IP desconectada do robô físico (modo simulação)");
    } else {
      pill.title = `Ethernet Modbus TCP/IP: sem conexão com o robô físico (${st.robot_endpoint || "192.168.1.104:502"})`;
      pill.setAttribute("aria-label", "Conexão Ethernet Modbus TCP/IP desconectada do robô físico");
    }
  }

  async function pollStatus() {
    if (!$("auth-modal").hidden) return; // pausa polling enquanto operador digita token
    const myPoll = ++pollSeq;
    let st;
    try {
      st = await api("GET", "/status", null, { timeoutMs: 4000 });
    } catch {
      if (myPoll !== pollSeq) return;
      state.status = null;
      state.runningObjId = null;
      $("job-banner").hidden = true;
      $("live-tcp-pill").hidden = true;
      const pill = $("robot-pill");
      pill.className = "status-pill offline";
      $("robot-pill-text").textContent = "Ponte offline";
      pill.title = "Sem resposta da ponte local.";
      updateFlow();
      updateMakitaOutputPill();
      updateEthLinkPill(null);
      if (state.showJoints) renderJointsHud();
      refreshCardSummaries();
      return;
    }
    if (myPoll !== pollSeq) return; // resposta atrasada descartada

    const prevVisKey = state.status ? visKey(state.status) : "";
    state.status = st;
    if (st.safety_limits) applySafetyLimits(st.safety_limits);

    let armChanged = false;
    try { armChanged = updateLiveArm(st) === true; } catch { /* modelo de visualização nunca derruba polling */ }

    const pill = $("robot-pill"), txt = $("robot-pill-text");
    const waitingRodi = st.connected && !st.simulation && st.command_server && st.command_server.robot_polling_active === false;
    let pillCls = "status-pill ";
    if (st.simulation) {
      pillCls += "sim";
      txt.textContent = "Simulador (virtual)";
      pill.title = "Modo simulação local (sem movimento físico).";
    } else if (waitingRodi) {
      pillCls += "warn-state";
      txt.textContent = "Telemetria OK · aguarda Play no Rodi";
      pill.title = `Modbus ${st.robot_endpoint || ""} conectado, mas o programa no Teach Pendant (Rodi) não está em Play.`;
    } else if (st.connected) {
      pillCls += "online";
      txt.textContent = "HCR-14 conectado";
      pill.title = st.robot_endpoint ? `Modbus ${st.robot_endpoint} · Rodi ativo` : "Conectado";
    } else {
      pillCls += "offline";
      txt.textContent = "Aguardando o robô";
      pill.title = st.robot_endpoint ? `Modbus ${st.robot_endpoint} sem resposta` : "";
    }
    if (st.armed) pillCls += " armed";
    if (st.motion_busy) pillCls += " running";
    pill.className = pillCls;

    // Live TCP HUD na barra superior
    const p = st.live_pose;
    const tcpPill = $("live-tcp-pill");
    if (p && Number.isFinite(p.x) && Number.isFinite(p.y) && Number.isFinite(p.z)) {
      tcpPill.hidden = false;
      tcpPill.classList.toggle("mk-on", !!st.makita_on);
      $("live-tcp-text").textContent = `X ${p.x.toFixed(1)} · Y ${p.y.toFixed(1)} · Z ${p.z.toFixed(1)}`;
    } else {
      tcpPill.hidden = true;
    }

    // Não sobrescreve #rt-speed/#rt-batch enquanto o operador tem alterações não aplicadas (rtDirty)
    if (!state.rtDirty) {
      if (document.activeElement !== $("rt-speed")) $("rt-speed").value = String(st.speed_override_pct ?? 10);
      if (document.activeElement !== $("rt-batch")) $("rt-batch").value = String(st.batch_max_poses ?? 0);
    }
    $("rt-latency").textContent = `Parada por software espera o fim do comando em voo: até ~${fmt(st.software_stop_worst_latency_s ?? 0)} s. Parada imediata = E-STOP físico.`;

    if (p && st.motion_busy) {
      const last = state.tcpTrail[state.tcpTrail.length - 1];
      if (!last || Math.hypot(p.x - last[0], p.y - last[1], p.z - last[2]) > 0.4) {
        state.tcpTrail.push([p.x, p.y, p.z]);
        if (state.tcpTrail.length > 1500) state.tcpTrail.shift();
      }
    }

    const job = st.active_job;
    const jb = $("job-banner");
    const running = job && (job.state === "running" || job.state === "stopping");
    let runId = null;
    if (running) {
      jb.hidden = false;
      const ids = job.step_object_ids || [];
      runId = ids[Math.max(0, (job.step_index || 1) - 1)] || null;
      const o = runId && state.recipe.objects[objIndex(runId)];
      $("job-text").textContent = job.state === "stopping"
        ? "Parando… aguardando o robô terminar o comando atual"
        : `Executando ${o ? `${objIndex(o.id) + 1}. ${o.name}` : job.name} · passo ${job.step_index}/${job.steps_total}`;
      $("job-progress").style.width = `${job.units_total ? Math.round((100 * job.unit_index) / job.units_total) : 0}%`;
    } else {
      jb.hidden = true;
      if ((lastJobState === "running" || lastJobState === "stopping") && job) {
        if (job.state === "done") toast(`Concluído em ${job.elapsed_s} s.`);
        else if (job.state === "error") toast(`Erro na execução: ${job.error}`, true, 7000);
        else if (job.state === "stopped") toast("Execução interrompida.", true);
      }
    }
    lastJobState = job ? job.state : null;
    if (runId !== state.runningObjId) { state.runningObjId = runId; refreshCardSummaries(); }
    updateFlow();
    updateMakitaOutputPill();
    updateEthLinkPill(st);
    recordTelemetrySample(st);
    if (state.showJoints) renderJointsHud();
    if (!state.sim.playing && (armChanged || visKey(st) !== prevVisKey)) requestRender();
  }

  function visKey(st) {
    const p = st.live_pose || {};
    return `${p.x},${p.y},${p.z},${st.makita_on},${st.motion_busy},${st.armed}`;
  }
  async function pollLoop() {
    await pollStatus();
    const busy = !!(state.status?.motion_busy || state.status?.active_job?.state === "running");
    const delay = document.hidden ? 2000 : busy ? 250 : 700;
    setTimeout(pollLoop, delay);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) requestRender(); });

  // =====================================================================================
  // Atalhos e ligações gerais
  // =====================================================================================
  function isTyping() {
    const a = document.activeElement;
    return !!(a && (a.tagName === "INPUT" || a.tagName === "TEXTAREA" || a.tagName === "SELECT" || a.isContentEditable));
  }
  function isInteractiveFocused() {
    const a = document.activeElement;
    if (!a) return false;
    return ["BUTTON", "A", "SUMMARY"].includes(a.tagName)
      || ["button", "tab", "separator"].includes(a.getAttribute("role"));
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!$("modal").hidden) { closeModal(false); return; }
      if (!$("palette").hidden) { $("palette").hidden = true; return; }
      if (state.drawing) { stopDrawing(); return; }
      if (!$("settings").hidden) { setSettingsOpen(false); return; }
      if (state.selectedId && !isTyping()) select(null);
      return;
    }
    if (e.key === "Enter" && !$("modal").hidden && !$("modal-ok").disabled && !$("modal-ok").hidden && document.activeElement?.tagName !== "BUTTON") { closeModal(true); return; }
    const mod = e.ctrlKey || e.metaKey;
    if (state.drawing && ((mod && e.key.toLowerCase() === "z") || e.key === "Backspace") && !isTyping()) {
      e.preventDefault();
      undoDrawPoint();
      return;
    }
    if (mod && e.key.toLowerCase() === "z" && !isTyping()) { e.preventDefault(); if (e.shiftKey) redo(); else undo(); return; }
    if (mod && e.key.toLowerCase() === "y" && !isTyping()) { e.preventDefault(); redo(); return; }
    if (isTyping()) return;
    if (e.key === "Enter" && state.drawing) { e.preventDefault(); finishDrawing(); return; }
    if (mod && e.key.toLowerCase() === "d" && state.selectedId) { e.preventDefault(); duplicate(state.selectedId); return; }
    // Delete remove selecionada apenas quando foco não está em botão/controle interativo (Backspace não deleta)
    if (e.key === "Delete" && state.selectedId && !isInteractiveFocused()) { e.preventDefault(); removeObj(state.selectedId); return; }
    // Espaço só dispara simulação quando foco não está em botão/aba/summary
    if (e.key === " " && !isInteractiveFocused()) { e.preventDefault(); play(); return; }
    if (e.key.toLowerCase() === "f" && !mod) { fitView(); return; }
    if (e.key.toLowerCase() === "t" && !mod) { setView("top"); return; }
  });

  $("btn-undo").addEventListener("click", undo);
  $("btn-redo").addEventListener("click", redo);
  $("btn-open").addEventListener("click", openRecipeDialog);
  $("btn-save").addEventListener("click", saveRecipeDialog);
  if ($("recipe-name")) $("recipe-name").addEventListener("input", () => { state.recipe.name = $("recipe-name").value.slice(0, 64); changed(); });
  $("btn-settings").addEventListener("click", () => setSettingsOpen($("settings").hidden));
  $("settings-close").addEventListener("click", () => setSettingsOpen(false));
  $("btn-estop").addEventListener("click", estop);
  $("btn-add").addEventListener("click", () => {
    if (state.mode !== "manual") setPaletteTab("actions");
    $("palette").hidden = false;
  });
  $("palette-close").addEventListener("click", () => { $("palette").hidden = true; });
  $("palette").addEventListener("click", (e) => { if (e.target === $("palette")) $("palette").hidden = true; });
  $("modal-ok").addEventListener("click", () => closeModal(true));
  $("modal-cancel").addEventListener("click", () => closeModal(false));
  $("modal").addEventListener("click", (e) => { if (e.target === $("modal")) closeModal(false); });
    $("btn-clear").addEventListener("click", async () => {
    if (!state.recipe.objects.length) return;
    const ok = await openModal({ title: "Limpar sequência", body: el("p", { text: "Remover todas as formas? (Ctrl+Z desfaz)" }), okText: "Limpar", danger: true });
    if (!ok) return;
    state.recipe.objects = [];
    state.selectedId = null;
    changed({ rerender: true, immediate: true });
    renderCamPanel();
  });
  $("makita-master").addEventListener("change", () => {
    const on = $("makita-master").checked;
    state.recipe.process.use_makita = on;
    // Garante aplicação uniforme da caixa de seleção a todas as trajetórias do programa
    for (const o of state.recipe.objects) {
      if (isGeo(o)) delete o.use_makita;
    }
    syncDepositionControls();
    updateMakitaOutputPill();
    changed({ rerender: true, immediate: true });
  });
  $("makita-wait-select").addEventListener("change", () => {
    const val = $("makita-wait-select").value;
    if (val === "custom") {
      state.waitCustomOpen = true;
      state.waitUsingCustom = true;
      syncDepositionControls();
      const custIn = $("makita-wait-custom");
      custIn.value = String(state.recipe.process.pre_press_s ?? 0.25);
      custIn.focus();
      custIn.select();
      return;
    }
    const n = parseFloat(val);
    if (Number.isFinite(n) && n >= 0) {
      state.waitCustomOpen = false;
      state.waitUsingCustom = false;
      state.recipe.process.pre_press_s = n;
      if ($("p-prepress") && document.activeElement !== $("p-prepress")) $("p-prepress").value = String(n);
      syncDepositionControls();
      changed({ immediate: true });
    }
  });
  const openCustomWaitEditor = () => {
    state.waitCustomOpen = true;
    state.waitUsingCustom = true;
    syncDepositionControls();
    const custIn = $("makita-wait-custom");
    custIn.value = String(state.recipe.process.pre_press_s ?? 0.25);
    custIn.focus();
    custIn.select();
  };
  const commitCustomWait = () => {
    const custIn = $("makita-wait-custom");
    const raw = (custIn.value || "").trim().replace(",", ".");
    const n = parseFloat(raw);
    if (!raw || !Number.isFinite(n) || n < 0 || n > 1000) {
      toast("Informe um Wait válido entre 0 e 1000 s.", true);
      custIn.focus();
      return;
    }
    const rounded = Math.round(n * 1000) / 1000;
    state.recipe.process.pre_press_s = rounded;
    state.waitUsingCustom = true;
    state.waitCustomOpen = false;
    if ($("p-prepress") && document.activeElement !== $("p-prepress")) $("p-prepress").value = String(rounded);
    syncDepositionControls();
    changed({ immediate: true });
    $("makita-wait-select").focus();
  };
  $("makita-wait-custom").addEventListener("input", () => {
    const raw = ($("makita-wait-custom").value || "").trim().replace(",", ".");
    const n = parseFloat(raw);
    if (raw !== "" && Number.isFinite(n) && n >= 0 && n <= 1000) {
      const rounded = Math.round(n * 1000) / 1000;
      state.recipe.process.pre_press_s = rounded;
      state.waitUsingCustom = true;
      const opt = $("makita-wait-custom-opt");
      if (opt) opt.textContent = `${fmtWait(rounded)} s (Outro)`;
      if ($("p-prepress") && document.activeElement !== $("p-prepress")) $("p-prepress").value = String(rounded);
      changed();
    }
  });
  $("makita-wait-custom").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      commitCustomWait();
    } else if (e.key === "Escape") {
      e.preventDefault();
      state.waitCustomOpen = false;
      syncDepositionControls();
      $("makita-wait-select").focus();
    }
  });
  if ($("makita-wait-apply")) $("makita-wait-apply").addEventListener("click", commitCustomWait);
  if ($("makita-wait-edit")) $("makita-wait-edit").addEventListener("click", openCustomWaitEditor);

  // =====================================================================================
  // Painel CAM (Montagens CAD + Visão + Juntas Candidatas)
  // =====================================================================================
  function setLeftTab(tab) {
    state.leftTab = tab === "cam" ? "cam" : "seq";
    const isCam = state.leftTab === "cam";
    $("ltab-cam").classList.toggle("active", isCam);
    $("ltab-cam").setAttribute("aria-selected", String(isCam));
    $("ltab-seq").classList.toggle("active", !isCam);
    $("ltab-seq").setAttribute("aria-selected", String(!isCam));
    $("lpane-cam").hidden = !isCam;
    $("lpane-seq").hidden = isCam;
  }

  function setCamSource(src) {
    state.camSource = ["vision", "profilometer"].includes(src) ? src : "cad";
    if ($("cam-cad-box")) $("cam-cad-box").hidden = state.camSource !== "cad";
    if ($("cam-vis-box")) $("cam-vis-box").hidden = state.camSource !== "vision";
    if ($("cam-prof-box")) $("cam-prof-box").hidden = state.camSource !== "profilometer";
  }

  // =====================================================================================
  // Modo global de trabalho: cada modo expõe só as suas ferramentas
  // =====================================================================================
  const MODES = {
    manual: {
      label: "Manual", title: "Trajeto manual", sub: "Formas, trajetórias prontas e desenho",
      tab: null, scene: null, addLabel: "Adicionar forma ou ação",
    },
    cad: {
      label: "CAD", title: "Peça CAD", sub: "Juntas detectadas na montagem",
      tab: "Peça", scene: "cad_assembly", noun: "a montagem CAD", addLabel: "Adicionar ação (espera, pistola…)",
    },
    vision: {
      label: "Câmera", title: "Câmera", sub: "Fendas da foto ancoradas no ArUco",
      tab: "Foto", scene: "vision_image", noun: "a foto da bancada", addLabel: "Adicionar ação (espera, pistola…)",
      sensorTab: "Câmera",
    },
    profilometer: {
      label: "Perfilômetro", title: "Perfilômetro 3D", sub: "Fendas por profundidade real (laser)",
      tab: "Nuvem 3D", scene: "profilometer_3d", noun: "a nuvem 3D", addLabel: "Adicionar ação (espera, pistola…)",
      sensorTab: "Perfilômetro",
    },
  };
  const MODE_STORE_KEY = "hcr14_studio_mode";

  function modeForSceneSource(src) {
    for (const [k, m] of Object.entries(MODES)) if (m.scene && m.scene === src) return k;
    return null;
  }

  function isSensorMode(mode = state.mode) { return mode === "vision" || mode === "profilometer"; }

  function applyMode(mode, { save = true, focusPanel = true } = {}) {
    state.mode = MODES[mode] ? mode : "manual";
    const m = MODES[state.mode];
    document.body.dataset.mode = state.mode;
    if (state.mode !== "manual") setCamSource(state.mode);
    if (state.mode !== "manual" && state.drawing) stopDrawing();

    document.querySelectorAll("#mode-seg .mode-btn").forEach((b) => {
      const on = b.dataset.mode === state.mode;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    });
    if ($("rail-title")) $("rail-title").textContent = m.title;
    if ($("rail-sub")) $("rail-sub").textContent = m.sub;
    if ($("ltab-cam-label")) $("ltab-cam-label").textContent = m.tab || "Peça";
    if ($("btn-add-label")) $("btn-add-label").textContent = m.addLabel;
    if ($("rail-more-label")) $("rail-more-label").textContent = state.mode === "manual" ? "Mais: repetir e comandos" : "Mais: repetir sequência";
    if ($("cfg-tab-sensor-label")) $("cfg-tab-sensor-label").textContent = m.sensorTab || "Sensor";
    if (state.cfgTab === "sensor" && !isSensorMode()) setConfigTab("frame");
    if (!$("palette").hidden && state.mode !== "manual") setPaletteTab("actions");

    if (focusPanel) {
      if (state.mode === "manual") setLeftTab("seq");
      else {
        const hasSeams = state.recipe && state.recipe.objects.some((o) => o.type === "seam_3d");
        setLeftTab(state.scene && hasSeams ? "seq" : "cam");
      }
      if (state.leftCollapsed) setLeftCollapsed(false);
    } else if (state.mode === "manual") {
      setLeftTab("seq");
    }
    if (save) { try { localStorage.setItem(MODE_STORE_KEY, state.mode); } catch { /* ignore */ } }
    syncCamToolButtons();
    renderSequence();
    renderCamPanel();
    if (state.recipe && !selected()) renderInspector();
    if (state.recipe) updateMetrics();
    requestRender();
  }

  async function requestMode(mode) {
    if (!MODES[mode] || mode === state.mode) return;
    const sc = state.scene;
    if (sc) {
      const seamCount = state.recipe.objects.filter((o) => o.type === "seam_3d").length;
      const cur = MODES[modeForSceneSource(sc.source) || state.mode];
      const body = el("div", {}, [
        el("p", { text: `Ao ir para ${MODES[mode].label}, ${cur.noun || "a peça carregada"} será fechada${seamCount ? ` e ${seamCount} junta(s) sairão da sequência` : ""}.` }),
        el("p", { cls: "hint", text: "Ctrl+Z não reabre a peça; você pode carregá-la de novo depois." }),
      ]);
      const ok = await openModal({ title: `Trocar para ${MODES[mode].label}?`, body, okText: "Trocar de modo" });
      if (!ok) return;
      await clearActiveScene();
    }
    // Exemplo inicial intocado (Círculo + Retângulo) não faz sentido nos modos com sensor/CAD
    const untouchedDefault = state.history.length <= 1 && state.recipe.name === EXAMPLES[0].recipe.name;
    if (mode !== "manual" && untouchedDefault && state.recipe.objects.length) {
      state.recipe.objects = [];
      state.selectedId = null;
      changed({ rerender: true, immediate: true });
    }
    applyMode(mode);
  }

  document.querySelectorAll("#mode-seg .mode-btn").forEach((b) => {
    b.addEventListener("click", () => requestMode(b.dataset.mode));
  });

  function syncCamToolButtons() {
    const bs = $("v-seams");
    if (bs) {
      bs.hidden = !state.scene;
      bs.classList.toggle("active", state.showCandidates);
      bs.setAttribute("aria-pressed", String(state.showCandidates));
    }
    const bt = $("v-travel");
    if (bt) {
      bt.classList.toggle("active", state.showTravel);
      bt.setAttribute("aria-pressed", String(state.showTravel));
    }
  }

  function currentDetectOpts() {
    return {
      gap_tol_mm: parseFloat($("det-gap")?.value || "2.5") || 2.5,
      min_length_mm: parseFloat($("det-minlen")?.value || "12") || 12,
      top_only: !$("det-show-hidden")?.checked,
    };
  }

  function arrayBufferToB64(buf) {
    const bytes = new Uint8Array(buf);
    let bin = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  }

  function prepareRecipeForNewScene(newTitle) {
    // Remove juntas CAM da cena anterior; se ainda for a receita inicial intocada, limpa as 2 formas de exemplo
    const untouchedDefault = state.history.length <= 1 && state.recipe.name === EXAMPLES[0].recipe.name;
    if (untouchedDefault) {
      state.recipe.objects = [];
      state.recipe.name = newTitle || "Selagem CAM";
    } else {
      state.recipe.objects = state.recipe.objects.filter((o) => o.type !== "seam_3d");
    }
    state.selectedId = null;
  }

  function applySceneResponse(res, { resetPreviousSeams = false } = {}) {
    if (!res || !res.scene) {
      state.scene = null;
      state.hoverPartIds = new Set();
      state.dismissedSeamIds.clear();
      if (meshGL && meshGL.isReady()) meshGL.disposeScene();
      renderCamPanel();
      syncCamToolButtons();
      requestRender();
      return;
    }
    if (resetPreviousSeams) {
      state.dismissedSeamIds.clear();
      prepareRecipeForNewScene(res.scene.title || "Selagem CAM");
      setLeftTab("cam");
    }

    const prevPartState = state.scene?.partState || {};
    const nextPartState = {};
    for (const p of res.scene.parts || []) {
      nextPartState[p.id] = prevPartState[p.id] ? { ...prevPartState[p.id] } : { visible: true, xray: false };
    }
    const seams = res.candidate_seams || [];
    state.scene = {
      ...res.scene,
      partState: nextPartState,
      candidateSeams: seams,
    };

    // Atualiza coordenadas de juntas já vinculadas na sequência (ex.: após reposicionar peça na bancada)
    const byId = new Map(seams.map((s) => [s.id, s]));
    let updatedSeq = false;
    for (const o of state.recipe.objects) {
      if (o.type === "seam_3d" && o.seam_id && byId.has(o.seam_id)) {
        const s = byId.get(o.seam_id);
        o.points = s.points_local;
        o.normals = s.normals_local;
        o.closed = !!s.closed;
        updatedSeq = true;
      }
    }
    if (resetPreviousSeams || updatedSeq) {
      changed({ rerender: true, immediate: true });
    }
    state.kin.rig = null;
    state.kin.track = null;
    lastLiveKey = "";
    if (state.status) { try { updateLiveArm(state.status); } catch { /* ignore */ } }
    syncCamToolButtons();

    const sceneMode = modeForSceneSource(res.scene.source);
    if (sceneMode && sceneMode !== state.mode) applyMode(sceneMode, { focusPanel: false });
    renderCamPanel();
    fitView();
  }

  async function loadCadDemoList() {
    try {
      const res = await api("GET", "/scene/demos");
      const host = $("cam-demo-list");
      if (!host) return;
      host.replaceChildren();
      for (const d of res.cad_demos || []) {
        const btn = el("button", { cls: "cam-demo-btn" }, [
          el("strong", { text: d.title }),
          el("small", { text: d.desc }),
        ]);
        btn.addEventListener("click", () => loadCadDemo(d.slug));
        host.appendChild(btn);
      }
    } catch { /* offline no boot */ }
  }

  async function loadCadDemo(slug) {
    try {
      const res = await api("POST", "/scene/cad", { demo: slug, detect_opts: currentDetectOpts() });
      applySceneResponse(res, { resetPreviousSeams: true });
      toast(`${res.candidate_seams.length} juntas detectadas na montagem.`);
    } catch (err) { toast(err.message, true, 5000); }
  }

  async function loadCadFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    try {
      const payloadFiles = [];
      for (const f of files) {
        const buf = await f.arrayBuffer();
        payloadFiles.push({ name: f.name, content_b64: arrayBufferToB64(buf) });
      }
      const scale = parseFloat($("cad-scale")?.value || "1") || 1;
      const res = await api("POST", "/scene/cad", {
        files: payloadFiles,
        scale,
        placement: { auto_ground_z: true, auto_center_xy: true },
        detect_opts: currentDetectOpts(),
      });
      applySceneResponse(res, { resetPreviousSeams: true });
      toast(`${res.scene.parts.length} peça(s), ${res.candidate_seams.length} junta(s) detectada(s).`);
    } catch (err) { toast(err.message, true, 6000); }
  }

  async function applySceneTransform(extra = {}) {
    try {
      const res = await api("POST", "/scene/transform", {
        dx: parseFloat($("place-dx")?.value || "0") || 0,
        dy: parseFloat($("place-dy")?.value || "0") || 0,
        dz: parseFloat($("place-dz")?.value || "0") || 0,
        rz_deg: parseFloat($("place-rz")?.value || "0") || 0,
        auto_ground_z: !!extra.auto_ground_z,
        auto_center_xy: !!extra.auto_center_xy,
      });
      applySceneResponse(res, { resetPreviousSeams: false });
      toast("Montagem reposicionada.");
    } catch (err) { toast(err.message, true); }
  }

  async function redetectCad() {
    try {
      const res = await api("POST", "/scene/redetect", currentDetectOpts());
      state.dismissedSeamIds.clear();
      applySceneResponse(res, { resetPreviousSeams: false });
      toast(`${res.candidate_seams.length} juntas detectadas.`);
    } catch (err) { toast(err.message, true); }
  }

  function visionOptsPayload() {
    return {
      aruco_size_mm: parseFloat($("vis-aruco-mm")?.value || "50") || 50,
      fallback_width_mm: parseFloat($("vis-width-mm")?.value || "300") || 300,
      threshold_c: parseFloat($("vis-thresh-c")?.value || "8") || 8,
      min_length_mm: parseFloat($("vis-min-len")?.value || "15") || 15,
      origin_mode: $("vis-origin-mode")?.value || "fiducial",
      origin_anchor: $("vis-origin-anchor")?.value || "c0",
    };
  }

  function profOptsPayload() {
    return {
      min_depth_mm: parseFloat($("prof-min-depth")?.value || "0.6") || 0.6,
      min_length_mm: parseFloat($("prof-min-len")?.value || "15") || 15,
      num_points: parseInt($("prof-npts")?.value || "60", 10) || 60,
    };
  }

  async function redetectActiveScene() {
    if (!state.scene) return;
    const isProf = state.scene.source === "profilometer_3d";
    try {
      const res = await api("POST", "/scene/redetect", isProf ? profOptsPayload() : visionOptsPayload());
      state.dismissedSeamIds.clear();
      applySceneResponse(res, { resetPreviousSeams: false });
      toast(`${res.candidate_seams.length} fenda(s) detectada(s).`);
    } catch (err) { toast(err.message, true, 5000); }
  }

  async function loadVisionDemo(demoMode = true) {
    try {
      state.lastVisionImgB64 = null;
      state.lastFiducialDelta = null;
      const res = await api("POST", "/scene/vision", {
        demo: demoMode,
        ...visionOptsPayload(),
      });
      applySceneResponse(res, { resetPreviousSeams: true });
      toast(`Visão: ${res.candidate_seams.length} fenda(s) (${res.scene.calibration}).`);
    } catch (err) { toast(err.message, true, 5000); }
  }

  async function loadVisionFile(file) {
    if (!file) return;
    try {
      const buf = await file.arrayBuffer();
      const b64 = arrayBufferToB64(buf);
      state.lastVisionImgB64 = b64;
      state.lastFiducialDelta = null;
      const res = await api("POST", "/scene/vision", {
        image_b64: b64,
        ...visionOptsPayload(),
      });
      applySceneResponse(res, { resetPreviousSeams: true });
      toast(`Foto processada: ${res.candidate_seams.length} fenda(s) (${res.scene.calibration}).`);
    } catch (err) { toast(err.message, true, 6000); }
  }

  async function loadProfilometerDemo() {
    try {
      state.lastFiducialDelta = null;
      const res = await api("POST", "/scene/profilometer", { demo: true, warp_z_mm: 2.0, ...profOptsPayload() });
      applySceneResponse(res, { resetPreviousSeams: true });
      toast(`Perfilômetro 3D: ${res.candidate_seams.length} fenda(s) no frame ArUco.`);
    } catch (err) { toast(err.message, true, 5000); }
  }

  async function loadProfilometerFile(file) {
    if (!file) return;
    try {
      const buf = await file.arrayBuffer();
      const b64 = arrayBufferToB64(buf);
      state.lastFiducialDelta = null;
      const res = await api("POST", "/scene/profilometer", {
        file_b64: b64,
        filename: file.name,
        ...profOptsPayload(),
      });
      applySceneResponse(res, { resetPreviousSeams: true });
      toast(`Perfilômetro (${file.name}): ${res.candidate_seams.length} fenda(s) detectada(s).`);
    } catch (err) { toast(err.message, true, 6000); }
  }

  async function clearActiveScene() {
    try { await api("DELETE", "/scene"); } catch { /* ignore */ }
    state.scene = null;
    state.lastVisionImgB64 = null;
    state.dismissedSeamIds.clear();
    const hadSeams = state.recipe.objects.some((o) => o.type === "seam_3d");
    if (hadSeams) {
      state.recipe.objects = state.recipe.objects.filter((o) => o.type !== "seam_3d");
      if (!state.recipe.objects.some((o) => o.id === state.selectedId)) state.selectedId = null;
      changed({ rerender: true, immediate: true });
    }
    if (meshGL && meshGL.isReady()) meshGL.disposeScene();
    state.kin.rig = null;
    state.kin.track = null;
    lastLiveKey = "";
    renderCamPanel();
    syncCamToolButtons();
    fitView();
  }

  function toggleCandidateSeam(seam, selectAfterAdd = false) {
    const idx = state.recipe.objects.findIndex((o) => o.type === "seam_3d" && o.seam_id === seam.id);
    if (idx >= 0) {
      const removed = state.recipe.objects.splice(idx, 1)[0];
      if (state.selectedId === removed.id) state.selectedId = null;
      changed({ rerender: true, immediate: true });
      renderCamPanel();
      return;
    }
    const obj = {
      type: "seam_3d",
      id: newId(),
      name: seam.label || "Junta 3D",
      seam_id: seam.id,
      source: seam.source || "cad_assembly",
      seam_type: seam.seam_type || "interface_lap",
      part_names: seam.part_names || [],
      closed: !!seam.closed,
      points: seam.points_local,
      normals: seam.normals_local,
      reversed: false,
      trim_start_mm: 0,
      trim_end_mm: 0,
      z_standoff_mm: 0,
    };
    state.recipe.objects.push(obj);
    if (selectAfterAdd) {
      state.selectedId = obj.id;
      if (state.inspectorCollapsed) setInspectorCollapsed(false);
      setInspectorTab("props");
    }
    changed({ rerender: true, immediate: true });
    renderCamPanel();
  }

  async function optimizeActiveSeamsOrder() {
    const seamObjs = state.recipe.objects.filter((o) => o.type === "seam_3d" && Array.isArray(o.points) && o.points.length >= 2);
    if (seamObjs.length < 2) {
      toast("Inclua ao menos 2 juntas na sequência para otimizar.", true);
      return;
    }
    try {
      const res = await api("POST", "/scene/optimize-order", {
        items: seamObjs.map((o) => ({ id: o.id, points: o.points, closed: !!o.closed, reversed: !!o.reversed })),
        start_xyz: [0, 0, 50],
      });
      const orderMap = new Map(res.ordered.map((x, idx) => [x.id, { idx, reversed: !!x.reversed }]));
      const others = state.recipe.objects.filter((o) => !orderMap.has(o.id));
      seamObjs.sort((a, b) => orderMap.get(a.id).idx - orderMap.get(b.id).idx);
      seamObjs.forEach((o) => { o.reversed = orderMap.get(o.id).reversed; });
      state.recipe.objects = [...seamObjs, ...others];
      changed({ rerender: true, immediate: true });
      renderCamPanel();
      toast(`Ordem otimizada: −${fmt(res.saved_travel_mm, 1)} mm no ar.`);
    } catch (err) { toast(err.message, true); }
  }

  function seamBadgeMeta(seam) {
    switch (seam.seam_type) {
      case "interface_fillet": return { cls: "fillet", text: "Filete" };
      case "interface_butt": return { cls: "butt", text: "Topo" };
      case "concave_groove": return { cls: "fillet", text: "Canal" };
      case "vision_contour": return { cls: "vision", text: "Visão" };
      case "profilometer_groove": return { cls: "vision", text: "Laser 3D" };
      default: return { cls: "lap", text: "Sobrep." };
    }
  }

  function dismissCandidateSeam(seamId) {
    state.dismissedSeamIds.add(seamId);
    const before = state.recipe.objects.length;
    state.recipe.objects = state.recipe.objects.filter((o) => !(o.type === "seam_3d" && o.seam_id === seamId));
    if (state.recipe.objects.length !== before) {
      if (!state.recipe.objects.some((o) => o.id === state.selectedId)) state.selectedId = null;
      changed({ rerender: true, immediate: true });
    }
    if (state.hover?.type === "cand" && state.hover.seamId === seamId) {
      state.hover = null;
      state.hoverPartIds = new Set();
    }
    renderCamPanel();
    requestRender();
  }

  function prettyPartName(name) {
    return String(name || "")
      .replace(/_/g, " ")
      .replace(/\bReforco\b/gi, "Reforço")
      .replace(/\bCarcaca\b/gi, "Carcaça")
      .replace(/\bVedacao\b/gi, "Vedação")
      .replace(/\bBotao\b/gi, "Botão")
      .replace(/\bConexao\b/gi, "Conexão")
      .replace(/\bCabeca\b/gi, "Cabeça")
      .replace(/\bPeca\b/gi, "Peça")
      .trim();
  }

  function seamShortTitle(seam) {
    if (seam && Array.isArray(seam.part_names) && seam.part_names.length) {
      return seam.part_names.map(prettyPartName).join(" ↔ ");
    }
    const raw = String(seam?.label || seam?.id || "Junta");
    return prettyPartName(raw.replace(/^Junta\s+\d+\s*·\s*/i, ""));
  }

  function renderCamPanel() {
    const sc = state.scene;
    const seams = visibleCandidateSeams();
    const camBadge = $("ltab-cam-badge");
    if (camBadge) {
      camBadge.textContent = String(seams.length);
      camBadge.hidden = !sc;
    }

    if ($("cam-empty-state")) $("cam-empty-state").hidden = !!sc;
    if ($("cam-loaded-state")) $("cam-loaded-state").hidden = !sc;

    if ($("cam-active-title") && sc) {
      const titleTxt = sc.source === "vision_image"
        ? (sc.title || "Foto da Bancada")
        : (sc.title || (sc.source === "profilometer_3d" ? "Perfilômetro 3D" : "Montagem CAD"));
      $("cam-active-title").textContent = titleTxt;
      $("cam-active-title").title = titleTxt;
    }
    const isCad = !!(sc && sc.source === "cad_assembly");
    const isVis = !!(sc && sc.source === "vision_image");
    const isProf = !!(sc && sc.source === "profilometer_3d");
    const hasMeshParts = isCad || isProf;
    if ($("cam-place-box")) $("cam-place-box").hidden = !isCad;
    if ($("cam-detect-box")) $("cam-detect-box").hidden = !isCad;
    if ($("cam-vis-opts-box")) $("cam-vis-opts-box").hidden = !isVis;
    if ($("cam-prof-opts-box")) $("cam-prof-opts-box").hidden = !isProf;
    const advDet = $("cam-advanced-details");
    if (advDet) {
      advDet.hidden = !(isCad || isVis || isProf);
      const sum = $("cam-advanced-summary");
      if (sum) sum.textContent = isVis ? "Ajustes da câmera" : isProf ? "Ajustes do laser 3D" : "Posição na mesa e filtros";
    }
    const setIfIdle = (id, v) => { const i = $(id); if (i && v !== undefined && v !== null && document.activeElement !== i) i.value = String(v); };
    if (isProf && sc.detect_opts) {
      setIfIdle("prof-min-depth", sc.detect_opts.min_depth_mm);
      setIfIdle("prof-min-len", sc.detect_opts.min_length_mm);
      setIfIdle("prof-npts", sc.detect_opts.num_points);
    }
    if (isVis && sc.vision_opts) {
      setIfIdle("vis-aruco-mm", sc.vision_opts.aruco_size_mm);
      setIfIdle("vis-width-mm", sc.vision_opts.fallback_width_mm);
      setIfIdle("vis-thresh-c", sc.vision_opts.threshold_c);
      setIfIdle("vis-min-len", sc.vision_opts.min_length_mm);
    }
    if ($("btn-seams-restore")) $("btn-seams-restore").hidden = !(sc && state.dismissedSeamIds.size > 0);

    const calEl = $("vis-calib-badge");
    const fidCard = $("fiducial-card");
    const showFidCard = isVis || isProf;
    if (fidCard) fidCard.hidden = !showFidCard;

    if (showFidCard) {
      const fidOk = !!(sc.fiducial && sc.fiducial.detected);
      const has6d = !!(fidOk && sc.fiducial.T_sensor_marker);
      const markerId = sc.fiducial?.marker_id ?? 0;
      if (calEl) {
        calEl.textContent = (fidOk || sc.aruco_detected) ? `ArUco ID=${markerId}` : "Escala manual";
        calEl.title = sc.calibration || (fidOk ? "Origem ancorada no ArUco (0,0,0)" : "Sem marcador ArUco detectado");
        calEl.className = "cam-calib-badge" + ((fidOk || sc.aruco_detected) ? "" : " manual");
      }
      const btnSync = $("btn-fiducial-sync");
      if (btnSync) btnSync.hidden = !has6d;
      const lbl = $("fiducial-delta-lbl");
      if (lbl) {
        if (state.lastFiducialDelta) {
          const d = state.lastFiducialDelta;
          lbl.textContent = `Sincronizado · ΔX ${fmt(d.dx, 1)}, ΔY ${fmt(d.dy, 1)} mm · ΔRz ${fmt(d.drz, 1)}°`;
          lbl.hidden = false;
        } else {
          lbl.textContent = "";
          lbl.hidden = true;
        }
      }
    }

    const partColorById = new Map();
    const partChipsById = new Map();
    const partChipsEl = $("cam-part-chips");
    if (partChipsEl) {
      partChipsEl.replaceChildren();
      if (hasMeshParts && (sc.parts || []).length) {
        partChipsEl.hidden = false;
        for (const p of sc.parts) {
          const c = p.color || [130, 150, 170];
          const rgb = `rgb(${c[0]},${c[1]},${c[2]})`;
          partColorById.set(p.id, rgb);
          const st = sc.partState[p.id] || { visible: true, xray: false };
          const pname = prettyPartName(p.name);
          const sw = el("span", { cls: "part-swatch" });
          sw.style.background = rgb;
          const chip = el("button", {
            cls: "part-chip" + (st.visible === false ? " off" : "") + (state.hoverPartIds.has(p.id) ? " hot" : ""),
            attrs: { type: "button" },
            title: `${pname} — clique para ${st.visible === false ? "exibir" : "ocultar"}`,
          }, [sw, el("span", { text: pname })]);
          chip.addEventListener("mouseenter", () => {
            state.hoverPartIds = new Set([p.id]);
            chip.classList.add("hot");
            requestRender();
          });
          chip.addEventListener("mouseleave", () => {
            state.hoverPartIds = new Set();
            chip.classList.remove("hot");
            requestRender();
          });
          chip.addEventListener("click", () => {
            st.visible = st.visible === false;
            renderCamPanel();
            requestRender();
          });
          partChipsById.set(p.id, chip);
          partChipsEl.appendChild(chip);
        }
      } else {
        partChipsEl.hidden = true;
      }
    }

    const partsSec = $("cam-parts-section");
    const partsList = $("cam-parts-list");
    if (partsSec && partsList) {
      partsList.replaceChildren();
      if (isCad && (sc.parts || []).length) {
        partsSec.hidden = false;
        for (const p of sc.parts) {
          const st = sc.partState[p.id] || { visible: true, xray: false };
          const sw = el("span", { cls: "part-swatch" });
          const c = p.color || [130, 150, 170];
          sw.style.background = `rgb(${c[0]},${c[1]},${c[2]})`;
          const pname = prettyPartName(p.name);
          const eyeBtn = el("button", { cls: "tiny-btn", text: st.visible ? "Visível" : "Oculta" });
          eyeBtn.addEventListener("click", () => { st.visible = !st.visible; renderCamPanel(); requestRender(); });
          partsList.appendChild(el("div", { cls: "part-row" }, [
            sw,
            el("span", { cls: "part-name", text: pname, title: `${pname} (${p.tri_count} tri)` }),
            eyeBtn,
          ]));
        }
      } else {
        partsSec.hidden = true;
      }
    }

    const seamsList = $("cam-seams-list");
    if (!seamsList) return;
    seamsList.replaceChildren();
    if (!sc) return;

    const linkedBySeamId = new Map();
    state.recipe.objects.forEach((o, seqIdx) => {
      if (o.type === "seam_3d" && o.seam_id) linkedBySeamId.set(o.seam_id, { obj: o, seqIdx });
    });
    const activeVisible = seams.filter((s) => linkedBySeamId.has(s.id)).length;
    if ($("cam-seams-count")) {
      $("cam-seams-count").textContent = activeVisible === 0
        ? "Nenhuma selecionada"
        : `${activeVisible} de ${seams.length} selecionadas`;
    }
    if ($("btn-seams-opt")) $("btn-seams-opt").hidden = activeVisible < 2;
    if ($("btn-cam-sim")) $("btn-cam-sim").disabled = state.recipe.objects.length === 0;

    if (!seams.length) {
      seamsList.appendChild(el("p", { cls: "hint", text: "Nenhuma junta visível. Clique em Restaurar ou ajuste os filtros." }));
      return;
    }

    // Desambigua juntas com mesmo par de peças (ex.: contorno externo vs interno)
    const groupsByBase = new Map();
    for (const s of seams) {
      const base = seamShortTitle(s);
      if (!groupsByBase.has(base)) groupsByBase.set(base, []);
      groupsByBase.get(base).push(s);
    }
    const suffixBySeamId = new Map();
    for (const group of groupsByBase.values()) {
      if (group.length === 2) {
        const sorted = [...group].sort((a, b) => (b.length_mm || 0) - (a.length_mm || 0));
        suffixBySeamId.set(sorted[0].id, "Externa");
        suffixBySeamId.set(sorted[1].id, "Interna");
      } else if (group.length > 2) {
        const sorted = [...group].sort((a, b) => (b.length_mm || 0) - (a.length_mm || 0));
        sorted.forEach((s, idx) => suffixBySeamId.set(s.id, `${idx + 1}/${sorted.length}`));
      }
    }

    for (const seam of seams) {
      const link = linkedBySeamId.get(seam.id) || null;
      const linkedObj = link ? link.obj : null;
      const active = !!linkedObj;
      const baseTitle = seamShortTitle(seam);
      const disamb = suffixBySeamId.get(seam.id) || "";
      const fullTitle = disamb ? `${baseTitle} (${disamb})` : baseTitle;

      const cb = el("input", { attrs: { type: "checkbox", "aria-label": `Incluir ${fullTitle}` } });
      cb.checked = active;
      cb.addEventListener("change", () => toggleCandidateSeam(seam, true));

      let seqNum = null;
      if (link) {
        seqNum = el("span", { cls: "seam-num", text: String(link.seqIdx + 1) });
        seqNum.style.background = PALETTE[link.seqIdx % PALETTE.length];
      }

      const bm = seamBadgeMeta(seam);
      const subText = `${fmt(seam.length_mm, 1)} mm · ${bm.text}${seam.accessible_top === false ? " · Oculta" : ""}`;

      const dots = [];
      for (const pid of (seam.parts || [])) {
        const rgb = partColorById.get(pid);
        if (!rgb) continue;
        const d = el("span", { cls: "seam-part-dot" });
        d.style.background = rgb;
        dots.push(d);
      }
      const dotsWrap = dots.length ? el("span", { cls: "seam-part-dots" }, dots) : null;
      const disambBadge = disamb ? el("span", { cls: "seam-badge " + (bm.cls || ""), text: disamb }) : null;

      const revBtn = linkedObj ? el("button", { cls: "tiny-btn seam-rev-btn", text: "⇄", title: "Inverter sentido (A↔B)" }) : null;
      if (revBtn) {
        revBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          linkedObj.reversed = !linkedObj.reversed;
          changed({ rerender: true, immediate: true });
          renderCamPanel();
        });
      }

      const delBtn = el("button", { cls: "tiny-btn seam-del-btn", text: "×", title: "Retirar esta junta" });
      delBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        dismissCandidateSeam(seam.id);
      });

      const metaBox = el("div", {
        cls: "seam-meta" + (active ? " clickable" : ""),
        title: active ? "Clique para editar no Inspetor" : "",
      }, [
        el("div", { cls: "seam-title", text: baseTitle, title: fullTitle }),
        el("div", { cls: "seam-sub" }, [
          seqNum,
          dotsWrap,
          el("span", { text: subText }),
          disambBadge,
          revBtn,
        ]),
      ]);
      if (linkedObj) {
        metaBox.addEventListener("click", () => select(linkedObj.id));
      }

      const row = el("div", { cls: "seam-row" + (active ? " active" : "") + (seam.accessible_top === false ? " inaccessible" : "") }, [
        cb,
        metaBox,
        delBtn,
      ]);
      row.addEventListener("mouseenter", () => {
        state.hover = { type: "cand", seamId: seam.id };
        state.hoverPartIds = new Set(seam.parts || []);
        for (const [pid, chip] of partChipsById.entries()) {
          chip.classList.toggle("hot", state.hoverPartIds.has(pid));
        }
        requestRender();
      });
      row.addEventListener("mouseleave", () => {
        if (state.hover?.type === "cand") state.hover = null;
        state.hoverPartIds = new Set();
        for (const chip of partChipsById.values()) chip.classList.remove("hot");
        requestRender();
      });
      seamsList.appendChild(row);
    }
  }

  $("ltab-cam").addEventListener("click", () => setLeftTab("cam"));
  $("ltab-seq").addEventListener("click", () => setLeftTab("seq"));
  $("btn-cad-import").addEventListener("click", () => $("cad-file-input").click());
  $("cad-file-input").addEventListener("change", (e) => { loadCadFiles(e.target.files); e.target.value = ""; });
  $("btn-scene-clear").addEventListener("click", clearActiveScene);
  $("btn-place-ground").addEventListener("click", () => applySceneTransform({ auto_ground_z: true }));
  $("btn-place-center").addEventListener("click", () => applySceneTransform({ auto_center_xy: true }));
  $("btn-place-apply").addEventListener("click", () => applySceneTransform());
  $("btn-redetect").addEventListener("click", redetectCad);
  $("btn-vis-import").addEventListener("click", () => $("vis-file-input").click());
  $("vis-file-input").addEventListener("change", (e) => { if (e.target.files[0]) loadVisionFile(e.target.files[0]); e.target.value = ""; });
  if ($("btn-vis-demo-plates")) $("btn-vis-demo-plates").addEventListener("click", () => loadVisionDemo("two_plates"));
  $("btn-vis-demo").addEventListener("click", () => loadVisionDemo(true));
  if ($("btn-prof-import")) $("btn-prof-import").addEventListener("click", () => $("prof-file-input").click());
  if ($("prof-file-input")) $("prof-file-input").addEventListener("change", (e) => { if (e.target.files[0]) loadProfilometerFile(e.target.files[0]); e.target.value = ""; });
  if ($("btn-prof-demo")) $("btn-prof-demo").addEventListener("click", loadProfilometerDemo);
  if ($("btn-fiducial-sync")) $("btn-fiducial-sync").addEventListener("click", () => syncPlaneFromFiducial({}));
  if ($("btn-fiducial-open-cfg")) {
    $("btn-fiducial-open-cfg").addEventListener("click", () => {
      setSettingsOpen(true);
      setConfigTab("sensor");
    });
  }
  $("btn-vis-redetect").addEventListener("click", redetectActiveScene);
  if ($("btn-prof-redetect")) $("btn-prof-redetect").addEventListener("click", redetectActiveScene);
  ["prof-min-depth", "prof-min-len", "prof-npts", "vis-aruco-mm", "vis-width-mm", "vis-thresh-c", "vis-min-len"].forEach((id) => {
    const inp = $(id);
    if (inp) inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); redetectActiveScene(); } });
  });
  $("btn-seams-all-top").addEventListener("click", () => {
    if (!state.scene) return;
    const existing = new Set(state.recipe.objects.filter((o) => o.type === "seam_3d" && o.seam_id).map((o) => o.seam_id));
    for (const s of visibleCandidateSeams()) {
      if (s.accessible_top !== false && !existing.has(s.id)) toggleCandidateSeam(s, false);
    }
  });
  $("btn-seams-none").addEventListener("click", () => {
    state.recipe.objects = state.recipe.objects.filter((o) => o.type !== "seam_3d");
    state.selectedId = null;
    changed({ rerender: true, immediate: true });
    renderCamPanel();
  });
  $("btn-seams-opt").addEventListener("click", optimizeActiveSeamsOrder);
  $("btn-seams-restore").addEventListener("click", () => {
    state.dismissedSeamIds.clear();
    renderCamPanel();
    requestRender();
  });

  $("v-seams").addEventListener("click", () => {
    state.showCandidates = !state.showCandidates;
    syncCamToolButtons();
    requestRender();
  });
  $("v-travel").addEventListener("click", () => {
    state.showTravel = !state.showTravel;
    syncCamToolButtons();
    saveLayoutPrefs();
    requestRender();
  });

  // Painéis laterais: recolher / abrir e abas do inspetor
  $("left-collapse").addEventListener("click", () => setLeftCollapsed(true));
  $("left-reopen").addEventListener("click", () => setLeftCollapsed(false));
  function recordTelemetrySample(st) {
    if (!st || !state.telemetryRecording) return;
    const hasTemps = Array.isArray(st.joint_temps_c) && st.joint_temps_c.length === 6;
    const hasCurr = Array.isArray(st.joint_currents_a) && st.joint_currents_a.length === 6;
    if (!hasTemps && !hasCurr) return;
    const now = performance.now();
    if (state.telemetryT0 === null) state.telemetryT0 = now;
    const tSec = +((now - state.telemetryT0) / 1000).toFixed(2);
    state.telemetryLog.push({
      tsIso: new Date().toISOString(),
      tSec,
      source: st.simulation ? "Simulador" : (st.connected ? "HCR-14" : "Offline"),
      temps: hasTemps ? st.joint_temps_c.slice(0, 6) : null,
      currents: hasCurr ? st.joint_currents_a.slice(0, 6) : null,
      joints: Array.isArray(st.live_joints) && st.live_joints.length === 6 ? st.live_joints.slice(0, 6) : null,
    });
    if (state.telemetryLog.length > 2000) state.telemetryLog.shift();
    const badge = $("tab-telemetry-count");
    if (badge) {
      badge.textContent = String(state.telemetryLog.length);
      badge.hidden = state.telemetryLog.length === 0;
    }
    if (state.inspectorTab === "telemetry") renderTelemetryPanel();
  }

  function renderTelemetryChart() {
    const cv = $("tm-chart");
    if (!cv) return;
    const dpr = window.devicePixelRatio || 1;
    const W = cv.clientWidth || 260;
    const H = cv.clientHeight || 132;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
    }
    const c = cv.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, W, H);

    const metric = state.telemetryMetric === "curr" ? "curr" : "temp";
    const samples = state.telemetryLog.filter((s) => (metric === "curr" ? s.currents : s.temps));
    if (!samples.length) {
      c.fillStyle = "#64748b";
      c.font = "500 11px Segoe UI, sans-serif";
      c.textAlign = "center";
      c.textBaseline = "middle";
      const msg = metric === "curr"
        ? "Corrente não mapeada no Rodi (configure abaixo no robô real)"
        : "Aguardando amostras de temperatura...";
      c.fillText(msg, W / 2, H / 2, W - 20);
      return;
    }

    const padL = 32, padR = 8, padT = 10, padB = 18;
    const pw = Math.max(20, W - padL - padR);
    const ph = Math.max(20, H - padT - padB);
    const tMin = samples[0].tSec;
    const tMax = Math.max(tMin + 1, samples[samples.length - 1].tSec);
    let yMin = Infinity, yMax = -Infinity;
    for (const s of samples) {
      const arr = metric === "curr" ? s.currents : s.temps;
      for (let i = 0; i < 6; i++) {
        const v = Number(arr[i]);
        if (Number.isFinite(v)) { yMin = Math.min(yMin, v); yMax = Math.max(yMax, v); }
      }
    }
    if (!Number.isFinite(yMin)) { yMin = 0; yMax = 1; }
    if (Math.abs(yMax - yMin) < 1e-6) { yMin -= 1; yMax += 1; }
    const padY = (yMax - yMin) * 0.12;
    yMin -= padY; yMax += padY;

    c.strokeStyle = "#e2e8f0";
    c.lineWidth = 1;
    c.fillStyle = "#64748b";
    c.font = "600 9.5px Cascadia Mono, Consolas, monospace";
    c.textAlign = "right";
    c.textBaseline = "middle";
    for (let k = 0; k <= 3; k++) {
      const frac = k / 3;
      const y = padT + ph * (1 - frac);
      const val = yMin + (yMax - yMin) * frac;
      c.beginPath(); c.moveTo(padL, y); c.lineTo(W - padR, y); c.stroke();
      c.fillText(metric === "curr" ? val.toFixed(2) : val.toFixed(0), padL - 4, y);
    }

    c.textAlign = "center";
    c.textBaseline = "top";
    c.fillText(`${tMin.toFixed(0)}s`, padL, H - padB + 4);
    c.fillText(`${tMax.toFixed(0)}s`, W - padR - 10, H - padB + 4);

    for (let j = 0; j < 6; j++) {
      c.strokeStyle = PALETTE[j % PALETTE.length];
      c.lineWidth = 1.6;
      c.beginPath();
      samples.forEach((s, idx) => {
        const arr = metric === "curr" ? s.currents : s.temps;
        const x = padL + ((s.tSec - tMin) / (tMax - tMin)) * pw;
        const y = padT + (1 - (arr[j] - yMin) / (yMax - yMin)) * ph;
        if (idx === 0) c.moveTo(x, y);
        else c.lineTo(x, y);
      });
      c.stroke();
    }
  }

  function renderTelemetryPanel() {
    if (!$("telemetry-panel")) return;
    const st = state.status;
    const latest = state.telemetryLog[state.telemetryLog.length - 1] || null;
    const temps = st?.joint_temps_c || latest?.temps || null;
    const currs = st?.joint_currents_a || latest?.currents || null;

    const srcEl = $("tm-source-lbl");
    if (srcEl) {
      const modeTxt = !st ? "Ponte offline" : st.simulation ? "Simulador (virtual)" : st.connected ? "HCR-14 conectado" : "Aguardando robô";
      srcEl.textContent = `${modeTxt} · ${state.telemetryLog.length} amostras`;
    }

    const banner = $("tm-info-banner");
    if (banner) {
      if (st?.current_regs_start && currs) {
        banner.className = "tm-info-banner";
        banner.textContent = `Temperatura (regs 330..335) e Corrente (regs ${st.current_regs_start}..${st.current_regs_start + 5}) ativas.`;
      } else {
        banner.className = "tm-info-banner warn";
        banner.textContent = "Temperaturas lidas ao vivo (regs 330..335). Correntes por junta ainda não têm registrador fixo no Rodi v3.003 — mapeie ou faça varredura abaixo no robô real.";
      }
    }

    const grid = $("tm-live-grid");
    if (grid) {
      grid.replaceChildren(...HCR14_JOINT_SPECS.map((sp, i) => {
        const tVal = Array.isArray(temps) && Number.isFinite(+temps[i]) ? `${Math.round(+temps[i])} °C` : "—";
        const cVal = Array.isArray(currs) && Number.isFinite(+currs[i]) ? `${(+currs[i]).toFixed(2)} A` : "—";
        const dot = el("span", { cls: "tm-jdot" });
        dot.style.background = PALETTE[i % PALETTE.length];
        const tHot = Array.isArray(temps) && +temps[i] >= 60;
        return el("div", { cls: "tm-jcard" }, [
          el("div", { cls: "tm-jtop" }, [
            el("span", { cls: "tm-jbadge" }, [dot, document.createTextNode(`${sp.id} ${sp.name}`)]),
          ]),
          el("div", { cls: "tm-jmetrics" }, [
            el("span", { cls: `tm-jtemp${tHot ? " hot" : ""}`, text: tVal }),
            el("span", { cls: `tm-jcurr${cVal === "—" ? " na" : ""}`, text: cVal }),
          ]),
        ]);
      }));
    }

    const leg = $("tm-legend");
    if (leg && !leg.childNodes.length) {
      leg.replaceChildren(...HCR14_JOINT_SPECS.map((sp, i) => {
        const dot = el("i");
        dot.style.background = PALETTE[i % PALETTE.length];
        return el("span", {}, [dot, document.createTextNode(sp.id)]);
      }));
    }

    if (st) {
      if ($("tm-curr-addr") && document.activeElement !== $("tm-curr-addr")) {
        $("tm-curr-addr").value = st.current_regs_start ? String(st.current_regs_start) : "0";
      }
      if ($("tm-curr-scale") && document.activeElement !== $("tm-curr-scale") && st.current_scale_a) {
        $("tm-curr-scale").value = String(st.current_scale_a);
      }
    }

    renderTelemetryChart();

    const tbody = $("tm-body");
    if (tbody) {
      const recent = state.telemetryLog.slice(-60).reverse();
      if (!recent.length) {
        tbody.replaceChildren(el("tr", {}, [el("td", { text: "Nenhuma amostra gravada ainda.", attrs: { colspan: "3" } })]));
      } else {
        tbody.replaceChildren(...recent.map((s) => el("tr", {}, [
          el("td", { text: s.tSec.toFixed(1) }),
          el("td", { text: s.temps ? s.temps.map((v) => Math.round(v)).join(" / ") : "—" }),
          el("td", { text: s.currents ? s.currents.map((v) => (+v).toFixed(2)).join(" / ") : "—" }),
        ])));
      }
    }
  }

  function exportTelemetryCsv() {
    if (!state.telemetryLog.length) {
      toast("Nenhuma amostra gravada para exportar.", true);
      return;
    }
    const header = [
      "timestamp_iso", "elapsed_s", "source",
      "t1_c", "t2_c", "t3_c", "t4_c", "t5_c", "t6_c",
      "i1_a", "i2_a", "i3_a", "i4_a", "i5_a", "i6_a",
      "j1_deg", "j2_deg", "j3_deg", "j4_deg", "j5_deg", "j6_deg",
    ].join(",");
    const rows = [header];
    const pad6 = (arr) => (Array.isArray(arr) && arr.length === 6 ? arr : ["", "", "", "", "", ""]);
    for (const s of state.telemetryLog) {
      rows.push([
        s.tsIso, s.tSec.toFixed(2), s.source,
        ...pad6(s.temps), ...pad6(s.currents), ...pad6(s.joints),
      ].join(","));
    }
    const blob = new Blob([rows.join("\n")], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `inspecao_juntas_hcr14_${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  $("tab-props").addEventListener("click", () => setInspectorTab("props"));
  $("tab-points").addEventListener("click", () => setInspectorTab("points"));
  if ($("tab-telemetry")) $("tab-telemetry").addEventListener("click", () => setInspectorTab("telemetry"));
  if ($("tm-record-btn")) {
    $("tm-record-btn").addEventListener("click", () => {
      state.telemetryRecording = !state.telemetryRecording;
      const b = $("tm-record-btn");
      b.classList.toggle("active", state.telemetryRecording);
      b.setAttribute("aria-pressed", String(state.telemetryRecording));
      b.textContent = state.telemetryRecording ? "● Gravando" : "Pausado";
    });
  }
  if ($("tm-clear-btn")) {
    $("tm-clear-btn").addEventListener("click", () => {
      state.telemetryLog = [];
      state.telemetryT0 = null;
      const badge = $("tab-telemetry-count");
      if (badge) { badge.textContent = "0"; badge.hidden = true; }
      renderTelemetryPanel();
    });
  }
  if ($("tm-csv-btn")) $("tm-csv-btn").addEventListener("click", exportTelemetryCsv);
  if ($("tm-metric-seg")) {
    $("tm-metric-seg").querySelectorAll("button").forEach((b) => {
      b.addEventListener("click", () => {
        state.telemetryMetric = b.dataset.metric === "curr" ? "curr" : "temp";
        $("tm-metric-seg").querySelectorAll("button").forEach((x) => {
          const on = x.dataset.metric === state.telemetryMetric;
          x.classList.toggle("active", on);
          x.setAttribute("aria-pressed", String(on));
        });
        renderTelemetryChart();
      });
    });
  }
  if ($("tm-curr-apply")) {
    $("tm-curr-apply").addEventListener("click", async () => {
      const addr = parseInt($("tm-curr-addr").value || "0", 10);
      const scale = parseFloat($("tm-curr-scale").value || "0.01");
      try {
        await api("POST", "/config", { current_regs_start: addr > 0 ? addr : 0, current_scale_a: scale });
        toast(addr > 0 ? `Correntes configuradas em regs ${addr}..${addr + 5}.` : "Leitura de correntes desativada.");
        await pollStatus();
        renderTelemetryPanel();
      } catch (err) { toast(err.message, true); }
    });
  }
  if ($("tm-scan-btn")) {
    $("tm-scan-btn").addEventListener("click", async () => {
      const out = $("tm-scan-out");
      if (out) { out.hidden = false; out.textContent = "Varrendo registradores Modbus..."; }
      try {
        const res = await api("POST", "/telemetry/scan-currents", {});
        const lines = (res.blocks || []).map((b) =>
          b.error
            ? `[${b.start_addr}] ERRO: ${b.error}`
            : `[${b.start_addr}..${b.start_addr + b.count - 1}] ${b.active ? "ATIVO" : "zeros"} -> [${b.int16.join(", ")}]`
        );
        if (res.simulation) lines.unshift("Modo --sim: registradores candidatos zerados; execute no robô real para descobrir o endereço.");
        if (out) out.textContent = lines.join("\n");
      } catch (err) {
        if (out) out.textContent = `Erro: ${err.message}`;
      }
    });
  }
  $("inspector-collapse").addEventListener("click", () => setInspectorCollapsed(true));
  $("inspector-reopen").addEventListener("click", () => setInspectorCollapsed(false));

  // View tools
  $("v-3d").addEventListener("click", () => setView("3d"));
  $("v-top").addEventListener("click", () => setView("top"));
  $("v-side").addEventListener("click", () => setView("side"));
  $("v-fit").addEventListener("click", () => fitView());
  $("v-robot").addEventListener("click", () => {
    state.robotVisible = !state.robotVisible;
    syncRobotButton();
    fitView();
    updateTimelineUI();
  });
  function syncRobotButton() {
    const b = $("v-robot");
    b.textContent = "Robô";
    b.classList.toggle("active", robotOn());
    b.setAttribute("aria-pressed", String(robotOn()));
  }
  syncRobotButton();
  function syncJointsButton() {
    const b = $("v-joints");
    if (!b) return;
    b.classList.toggle("active", !!state.showJoints);
    b.setAttribute("aria-pressed", String(!!state.showJoints));
  }
  if ($("v-joints")) {
    $("v-joints").addEventListener("click", () => {
      state.showJoints = !state.showJoints;
      if (state.showJoints && !state.robotVisible) {
        state.robotVisible = true;
        syncRobotButton();
      }
      syncJointsButton();
      renderJointsHud();
      requestRender();
    });
  }
  if ($("joints-hud-close")) {
    $("joints-hud-close").addEventListener("click", () => {
      state.showJoints = false;
      syncJointsButton();
      renderJointsHud();
      requestRender();
    });
  }
  syncJointsButton();
  const hintWrap = document.querySelector(".hint-wrap");
  if ($("hint-trigger") && hintWrap) {
    $("hint-trigger").addEventListener("click", (e) => {
      e.stopPropagation();
      hintWrap.classList.toggle("open");
    });
    document.addEventListener("click", (e) => {
      if (!hintWrap.contains(e.target)) hintWrap.classList.remove("open");
    });
  }
  function syncAxesButton() {
    const b = $("v-axes");
    if (!b) return;
    b.classList.toggle("active", state.showAxes);
    b.setAttribute("aria-pressed", String(state.showAxes));
  }
  $("v-axes").addEventListener("click", () => {
    state.showAxes = !state.showAxes;
    syncAxesButton();
    saveLayoutPrefs();
    render();
  });
  $("v-snap").addEventListener("click", () => {
    state.snap = !state.snap;
    $("v-snap").classList.toggle("active", state.snap);
    $("v-snap").setAttribute("aria-pressed", String(state.snap));
  });
  $("v-points").addEventListener("click", () => {
    state.showPoints = !state.showPoints;
    $("v-points").classList.toggle("active", state.showPoints);
    $("v-points").setAttribute("aria-pressed", String(state.showPoints));
    if (state.showPoints) {
      if (state.inspectorCollapsed) setInspectorCollapsed(false);
      setInspectorTab("points");
    } else if (state.inspectorTab === "points") {
      setInspectorTab("props");
    }
    renderPointsPanel();
    requestRender();
  });
  $("v-draw").addEventListener("click", () => {
    if (!state.drawing) startDrawing();
    else if (validDrawStrokes().length) finishDrawing();
    else stopDrawing();
  });
  if ($("draw-undo")) $("draw-undo").addEventListener("click", undoDrawPoint);
  if ($("draw-close")) $("draw-close").addEventListener("click", () => {
    const st = activeDrawStroke();
    if (!state.drawing || !st || st.points.length < 3) return;
    st.closed = !st.closed;
    if (st.closed) st.finished = true;
    updateDrawBanner();
    requestRender();
  });
  if ($("draw-clear")) $("draw-clear").addEventListener("click", clearDrawStrokes);
  $("draw-finish").addEventListener("click", finishDrawing);
  $("draw-cancel").addEventListener("click", () => stopDrawing());
  $("pp-csv").addEventListener("click", exportCsv);

  $("tl-play").addEventListener("click", () => play());
  const runCamSim = () => {
    if (state.scene && !state.recipe.objects.length) {
      setLeftTab("cam");
      toast("Marque ao menos 1 junta na peça para simular.", true);
      return;
    }
    state.sim.t = 0;
    play(false);
  };
  $("btn-sim").addEventListener("click", runCamSim);
  if ($("btn-cam-sim")) $("btn-cam-sim").addEventListener("click", runCamSim);
  $("tl-scrub").addEventListener("input", () => {
    state.sim.playing = false;
    state.sim.t = (parseInt($("tl-scrub").value, 10) / 1000) * state.sim.total;
    updateTimelineUI();
    requestRender();
  });
  $("btn-arm").addEventListener("click", armFlow);
  $("btn-run").addEventListener("click", runFlow);

  $("cmd-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const expr = $("cmd-input").value.trim();
    if (!expr) return;
    const errEl = $("cmd-error");
    try {
      const res = await api("POST", "/geometry/parse", { expression: expr });
      const obj = res.object;
      if (!TYPES[obj.type]) throw new Error(`Tipo não suportado: ${obj.type}`);
      addObject(obj.type, obj);
      $("cmd-input").value = "";
      errEl.hidden = true;
    } catch (err) {
      if ($("rail-more")) $("rail-more").open = true;
      errEl.textContent = err.message;
      errEl.hidden = false;
    }
  });

  $("auth-form").addEventListener("submit", (e) => {
    e.preventDefault();
    state.token = $("auth-token-input").value.trim();
    try { sessionStorage.setItem("hcr14_token", state.token); } catch { /* ignore */ }
    $("auth-modal").hidden = true;
    boot();
  });

  // =====================================================================================
  // Boot
  // =====================================================================================
  async function boot() {
    let curScene = null;
    try {
      const cur = await api("GET", "/scene/current");
      if (cur && cur.scene) curScene = cur;
    } catch { /* ignore */ }

    let bootMode = "manual";
    try { bootMode = localStorage.getItem(MODE_STORE_KEY) || "manual"; } catch { /* ignore */ }
    if (curScene) bootMode = modeForSceneSource(curScene.scene.source) || bootMode;
    state.mode = MODES[bootMode] ? bootMode : "manual";
    document.body.dataset.mode = state.mode;

    if (!state.recipe) {
      if (curScene || state.mode !== "manual") {
        state.recipe = normalizeRecipe({ name: curScene?.scene?.title || "Selagem CAM", objects: [] });
        state.selectedId = null;
      } else {
        state.recipe = normalizeRecipe(EXAMPLES[0].recipe);
        state.selectedId = state.recipe.objects[0].id;
      }
      pushHistoryNow();
    }
    syncAllFromState();
    buildPalette();
    syncCamToolButtons();
    syncJointsButton();
    renderJointsHud();
    applyLayout({ save: false, syncCanvas: true });
    if (curScene) applySceneResponse(curScene, { resetPreviousSeams: false });
    applyMode(state.mode, { save: false, focusPanel: true });
    await Promise.all([pollStatus(), compileNow(), loadCadDemoList(), loadSavedPlanes(), loadFiducialConfig()]);
    fitView();
  }

  window.HCR14View = Object.freeze({
    getRig() {
      const R = visRig();
      const sp = camBasis ? project(R.B) : null;
      return {
        base: R.B.slice(),
        scale: R.S,
        reach: R.reach,
        baseScreen: sp ? [sp[0], sp[1]] : null,
        liveQ: state.kin.liveQ ? state.kin.liveQ.slice() : null,
      };
    },
  });

  loadLayoutPrefs();
  syncAxesButton();
  bindResizers();
  bindSettings();
  bindLoop();
  applyLayout({ save: false, syncCanvas: false });
  if (typeof ResizeObserver === "function") {
    const stageEl = document.querySelector(".stage");
    if (stageEl) new ResizeObserver(() => resizeCanvas(false)).observe(stageEl);
  }
  window.addEventListener("resize", () => applyLayout({ save: false, syncCanvas: true }));
  boot();
  setTimeout(pollLoop, 700);
})();
