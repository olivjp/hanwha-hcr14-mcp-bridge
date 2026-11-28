"""Motor de geometria paramétrica (estilo GeoGebra) para o Hanwha HCR-14.

Converte objetos geométricos paramétricos (reta, retângulo, círculo, arco, elipse,
senoide, espiral, spline/polilinha, zigue-zague) e ações de processo (Makita, wait,
pose/juntas) em trajetórias compatíveis com o `BridgeController` (`MOVE_L`, `MOVE_ARC`,
`MOVE_J`, `SET_DO`, `WAIT`), com:
- Transformação de referencial (`base`, `local_2d`, `plane_6d` plano inclinado 6D);
- Discretização adaptativa controlada por erro cordal máximo (mm);
- Envelope opcional de selagem por objeto (aproximação +Z, descida, Makita ON/pré-pressão,
  corte antecipado aos 90% do comprimento de arco + rampa final, recuo +Z);
- Parser de comandos curtos estilo GeoGebra (`Circulo(0, 0, 45)`, `Elipse(0, 0, 60, 30, 15)`).

100% Python stdlib (zero dependências externas).
"""
from __future__ import annotations

import math
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

Point2D = Tuple[float, float]
Point3D = Tuple[float, float, float]


# ---------------------------------------------------------------------------
# Álgebra 3D / Transformação de Frame 6D
# ---------------------------------------------------------------------------
def _rotation_matrix_zyx(rx_deg: float, ry_deg: float, rz_deg: float) -> List[List[float]]:
    """Matriz de rotação R = Rz(rz) @ Ry(ry) @ Rx(rx) (ângulos em graus)."""
    rx, ry, rz = math.radians(rx_deg), math.radians(ry_deg), math.radians(rz_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    return [
        [cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx],
        [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx],
        [-sy, cy * sx, cy * cx],
    ]


def _mat_vec(m: List[List[float]], v: Point3D) -> Point3D:
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def _mat_mul(a: List[List[float]], b: List[List[float]]) -> List[List[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _wrap_deg(angle: float) -> float:
    a = (angle + 180.0) % 360.0 - 180.0
    # ±180 é a mesma orientação: canoniza em +180 (evita alternar -180/+180 entre poses)
    return 180.0 if abs(a + 180.0) < 1e-6 else a


def euler_zyx_from_matrix(m: List[List[float]]) -> Tuple[float, float, float]:
    """Inverte `_rotation_matrix_zyx`: devolve (rx, ry, rz) em graus com R = Rz·Ry·Rx.

    Convenção assumida para o Rodi (Rx, Ry, Rz em eixos FIXOS da Base, aplicados X->Y->Z, o
    mesmo que roll-pitch-yaw). VALIDAR NO TEACH PENDANT antes de usar plane_6d com Rx/Ry != 0:
    ver `GUIA` -> procedimento de 3 poses. Em gimbal lock (|ry| = 90°) fixa rx = 0.
    """
    sy = -m[2][0]
    sy = max(-1.0, min(1.0, sy))
    cy = math.hypot(m[0][0], m[1][0])
    if cy > 1e-9:
        rx = math.atan2(m[2][1], m[2][2])
        ry = math.atan2(sy, cy)
        rz = math.atan2(m[1][0], m[0][0])
    else:  # ry = ±90°: só rz ± rx é observável
        rx = 0.0
        ry = math.copysign(math.pi / 2.0, sy)
        rz = math.atan2(-m[0][1], m[1][1])
    return (_wrap_deg(math.degrees(rx)), _wrap_deg(math.degrees(ry)), _wrap_deg(math.degrees(rz)))


class WorkFrame:
    """Transformação de coordenadas do plano de trabalho local para a Base do HCR-14."""

    def __init__(self, cfg: Optional[Dict[str, Any]] = None) -> None:
        c = cfg or {}
        self.mode = str(c.get("mode", "local_2d")).lower()
        if self.mode not in ("base", "local_2d", "plane_6d"):
            raise ValueError(f"Modo de frame inválido: {self.mode!r} (use base, local_2d ou plane_6d).")
        self.origin: Point3D = (
            float(c.get("x", 350.0 if self.mode != "base" else 0.0)),
            float(c.get("y", 0.0)),
            float(c.get("z", -13.7)),
        )
        self.rx = float(c.get("rx", 0.0))
        self.ry = float(c.get("ry", 0.0))
        self.rz = float(c.get("rz", 0.0))
        self.tcp_rx = float(c.get("tcp_rx", 180.0))
        self.tcp_ry = float(c.get("tcp_ry", 0.0))
        self.tcp_rz = float(c.get("tcp_rz", 0.0))
        self.rotate_tcp_with_frame = bool(c.get("rotate_tcp_with_frame", False))
        if self.mode == "plane_6d":
            self._rot = _rotation_matrix_zyx(self.rx, self.ry, self.rz)
        elif self.mode == "local_2d":
            self._rot = _rotation_matrix_zyx(0.0, 0.0, self.rz)
        else:
            self._rot = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]

    def local_to_base_xyz(self, x: float, y: float, z: float = 0.0) -> Point3D:
        if self.mode == "base":
            return (round(x, 2), round(y, 2), round(self.origin[2] + z, 2))
        dx, dy, dz = _mat_vec(self._rot, (x, y, z))
        return (
            round(self.origin[0] + dx, 2),
            round(self.origin[1] + dy, 2),
            round(self.origin[2] + dz, 2),
        )

    def tcp_orientation(self) -> Tuple[float, float, float]:
        """Orientação do TCP na Base.

        Com `rotate_tcp_with_frame`, a orientação local do TCP (tcp_rx/ry/rz, relativa ao plano)
        é COMPOSTA com a do plano: R_base = R_frame · R_tcp, e reconvertida em Euler ZYX.
        (A versão anterior somava ângulo a ângulo, o que só vale para rotação pura em Z.)
        """
        if not self.rotate_tcp_with_frame or self.mode == "base":
            return (round(self.tcp_rx, 2), round(self.tcp_ry, 2), round(self.tcp_rz, 2))
        r_tcp = _rotation_matrix_zyx(self.tcp_rx, self.tcp_ry, self.tcp_rz)
        rx, ry, rz = euler_zyx_from_matrix(_mat_mul(self._rot, r_tcp))
        return (round(rx, 2), round(ry, 2), round(rz, 2))

    def to_base_pose(self, x: float, y: float, z: float = 0.0) -> Dict[str, float]:
        bx, by, bz = self.local_to_base_xyz(x, y, z)
        trx, try_, trz = self.tcp_orientation()
        return {"x": bx, "y": by, "z": bz, "rx": trx, "ry": try_, "rz": trz}


# ---------------------------------------------------------------------------
# Discretização adaptativa por erro cordal (mm)
# ---------------------------------------------------------------------------
def _point_seg_dist_2d(p: Point2D, a: Point2D, b: Point2D) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def sample_parametric_adaptive(
    fn: Callable[[float], Point2D],
    t0: float,
    t1: float,
    chord_tol_mm: float = 0.25,
    min_segments: int = 8,
    max_depth: int = 10,
    max_points: int = 400,
) -> List[Point2D]:
    """Amostra uma curva paramétrica 2D garantindo erro cordal <= chord_tol_mm."""
    tol = max(0.02, float(chord_tol_mm))
    n_init = max(2, int(min_segments))
    ts = [t0 + (t1 - t0) * i / n_init for i in range(n_init + 1)]
    pts: List[Point2D] = [fn(ts[0])]

    def _subdivide(ta: float, pa: Point2D, tb: float, pb: Point2D, depth: int) -> None:
        if len(pts) >= max_points:
            pts.append(pb)
            return
        tm = 0.5 * (ta + tb)
        pm = fn(tm)
        # Checa ponto médio e quartis para não cair em inflexões simétricas (ex.: senoide)
        err = _point_seg_dist_2d(pm, pa, pb)
        if depth < 2:
            p1 = fn(0.25 * (3 * ta + tb))
            p3 = fn(0.25 * (ta + 3 * tb))
            err = max(err, _point_seg_dist_2d(p1, pa, pb), _point_seg_dist_2d(p3, pa, pb))
        if depth < max_depth and err > tol and math.hypot(pb[0] - pa[0], pb[1] - pa[1]) > tol * 0.5:
            _subdivide(ta, pa, tm, pm, depth + 1)
            _subdivide(tm, pm, tb, pb, depth + 1)
        else:
            pts.append(pb)

    for i in range(n_init):
        pa = fn(ts[i])
        pb = fn(ts[i + 1])
        _subdivide(ts[i], pa, ts[i + 1], pb, 0)

    return _dedupe_2d(pts)


def _dedupe_2d(pts: List[Point2D], eps: float = 1e-3) -> List[Point2D]:
    out: List[Point2D] = []
    for p in pts:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > eps:
            out.append((round(p[0], 3), round(p[1], 3)))
    return out


def _sample_arc_exact(
    cx: float,
    cy: float,
    radius: float,
    start_deg: float,
    sweep_deg: float,
    chord_tol_mm: float,
) -> List[Point2D]:
    """Discretização analítica de arco/círculo com erro sagital estrito <= chord_tol_mm."""
    r = float(radius)
    if r <= 0.0:
        raise ValueError(f"Raio deve ser > 0 (recebido {r}).")
    tol = max(0.02, float(chord_tol_mm))
    ratio = max(-1.0, min(1.0, 1.0 - tol / r))
    dtheta = 2.0 * math.acos(ratio) if tol < 2.0 * r else math.pi / 2.0
    sweep_rad = math.radians(sweep_deg)
    n_seg = max(4, min(360, int(math.ceil(abs(sweep_rad) / max(dtheta, 1e-4)))))
    s0 = math.radians(start_deg)
    pts: List[Point2D] = []
    for i in range(n_seg + 1):
        ang = s0 + sweep_rad * (i / n_seg)
        pts.append((round(cx + r * math.cos(ang), 3), round(cy + r * math.sin(ang), 3)))
    return pts


def _native_arc_info(cx: float, cy: float, r: float, s_deg: float, sweep_deg: float) -> Dict[str, Point2D]:
    """Arco nativo do Rodi (3 pontos): início, via no ponto MÉDIO da varredura e fim."""
    def _pt(deg: float) -> Point2D:
        rad = math.radians(deg)
        return (round(cx + r * math.cos(rad), 3), round(cy + r * math.sin(rad), 3))

    return {"start": _pt(s_deg), "via": _pt(s_deg + 0.5 * sweep_deg), "end": _pt(s_deg + sweep_deg)}


def _rotate_2d(x: float, y: float, cx: float, cy: float, angle_deg: float) -> Point2D:
    if abs(angle_deg) < 1e-9:
        return (cx + x, cy + y)
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    return (cx + x * c - y * s, cy + x * s + y * c)


def _catmull_rom_spline(
    control_pts: List[Point2D],
    closed: bool = False,
    chord_tol_mm: float = 0.25,
) -> List[Point2D]:
    """Interpolação Centripetal Catmull-Rom C¹ sem dependências externas."""
    pts = list(control_pts)
    if len(pts) < 2:
        raise ValueError("Polyline/Spline exige ao menos 2 pontos.")
    if len(pts) == 2:
        return _dedupe_2d(pts)
    if closed and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-3:
        pts = pts[:-1]
    n = len(pts)
    if closed:
        ext = [pts[-1]] + pts + [pts[0], pts[1]]
        seg_count = n
    else:
        p_pre = (2 * pts[0][0] - pts[1][0], 2 * pts[0][1] - pts[1][1])
        p_post = (2 * pts[-1][0] - pts[-2][0], 2 * pts[-1][1] - pts[-2][1])
        ext = [p_pre] + pts + [p_post]
        seg_count = n - 1

    out: List[Point2D] = []
    for i in range(seg_count):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]

        def _eval(t: float, _p0=p0, _p1=p1, _p2=p2, _p3=p3) -> Point2D:
            t2 = t * t
            t3 = t2 * t
            x = 0.5 * (
                (2.0 * _p1[0])
                + (-_p0[0] + _p2[0]) * t
                + (2.0 * _p0[0] - 5.0 * _p1[0] + 4.0 * _p2[0] - _p3[0]) * t2
                + (-_p0[0] + 3.0 * _p1[0] - 3.0 * _p2[0] + _p3[0]) * t3
            )
            y = 0.5 * (
                (2.0 * _p1[1])
                + (-_p0[1] + _p2[1]) * t
                + (2.0 * _p0[1] - 5.0 * _p1[1] + 4.0 * _p2[1] - _p3[1]) * t2
                + (-_p0[1] + 3.0 * _p1[1] - 3.0 * _p2[1] + _p3[1]) * t3
            )
            return (x, y)

        seg_pts = sample_parametric_adaptive(_eval, 0.0, 1.0, chord_tol_mm=chord_tol_mm, min_segments=4, max_points=80)
        if out:
            seg_pts = seg_pts[1:]
        out.extend(seg_pts)
    return _dedupe_2d(out)


# ---------------------------------------------------------------------------
# Geração das Primitivas Geométricas 2D
# ---------------------------------------------------------------------------
def generate_primitive_points(obj: Dict[str, Any], chord_tol_mm: float) -> Tuple[List[Point2D], Optional[Dict[str, Any]]]:
    """Gera pontos 2D locais para uma primitiva geométrica.

    Retorna `(points_2d, native_arcs)`. Quando `native_arcs` não é None (lista de arcos
    {start, via, end}), o compilador pode emitir `MOVE_ARC` nativo do Rodi (via no ponto médio)
    se compatível com o corte da Makita. Círculos/arcos > 300° viram 2 arcos.
    """
    kind = str(obj.get("type", "")).lower()
    tol = float(obj.get("chord_tol_mm", chord_tol_mm))

    if kind == "line":
        p1 = (float(obj.get("x1", 0.0)), float(obj.get("y1", 0.0)))
        p2 = (float(obj.get("x2", 100.0)), float(obj.get("y2", 0.0)))
        return (_dedupe_2d([p1, p2]), None)

    if kind == "rectangle":
        cx = float(obj.get("cx", 0.0))
        cy = float(obj.get("cy", 0.0))
        w = float(obj.get("width", 100.0))
        h = float(obj.get("height", 60.0))
        if w <= 0 or h <= 0:
            raise ValueError("Retângulo exige width > 0 e height > 0.")
        ang = float(obj.get("angle_deg", 0.0))
        cr = max(0.0, min(float(obj.get("corner_radius", 0.0)), 0.5 * min(w, h) - 0.01))
        hw, hh = w / 2.0, h / 2.0
        local_pts: List[Point2D] = []
        if cr <= 0.05:
            corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh), (-hw, -hh)]
            local_pts = [_rotate_2d(x, y, cx, cy, ang) for x, y in corners]
        else:
            # 4 cantos arredondados em sentido anti-horário
            arcs = [
                (hw - cr, -hh + cr, -90.0, 90.0),
                (hw - cr, hh - cr, 0.0, 90.0),
                (-hw + cr, hh - cr, 90.0, 90.0),
                (-hw + cr, -hh + cr, 180.0, 90.0),
            ]
            for acx, acy, s_deg, sw_deg in arcs:
                arc_pts = _sample_arc_exact(acx, acy, cr, s_deg, sw_deg, tol)
                local_pts.extend(_rotate_2d(px, py, cx, cy, ang) for px, py in arc_pts)
            local_pts.append(local_pts[0])
        return (_dedupe_2d(local_pts), None)

    if kind == "circle":
        cx = float(obj.get("cx", 0.0))
        cy = float(obj.get("cy", 0.0))
        r = float(obj.get("radius", 40.0))
        start_deg = float(obj.get("start_deg", 0.0))
        ccw = bool(obj.get("ccw", True))
        sweep = 360.0 if ccw else -360.0
        pts = _sample_arc_exact(cx, cy, r, start_deg, sweep, tol)
        native = None
        if bool(obj.get("use_move_arc", False)):
            # 360° num único MOVE_ARC é indefinido (fim == início): duas metades de 180°
            native = [
                _native_arc_info(cx, cy, r, start_deg, sweep / 2.0),
                _native_arc_info(cx, cy, r, start_deg + sweep / 2.0, sweep / 2.0),
            ]
        return (pts, native)

    if kind == "arc":
        cx = float(obj.get("cx", 0.0))
        cy = float(obj.get("cy", 0.0))
        r = float(obj.get("radius", 50.0))
        s_deg = float(obj.get("start_deg", 0.0))
        e_deg = float(obj.get("end_deg", 120.0))
        ccw = bool(obj.get("ccw", True))
        if ccw:
            sweep = (e_deg - s_deg) % 360.0
            if sweep == 0.0 and abs(e_deg - s_deg) >= 360.0:
                sweep = 360.0
        else:
            sweep = -((s_deg - e_deg) % 360.0)
            if sweep == 0.0 and abs(e_deg - s_deg) >= 360.0:
                sweep = -360.0
        if abs(sweep) < 1e-3:
            raise ValueError("Arco com ângulo de varredura nulo.")
        pts = _sample_arc_exact(cx, cy, r, s_deg, sweep, tol)
        native_arc = None
        if bool(obj.get("use_move_arc", False)) and abs(sweep) >= 1.0:
            if abs(sweep) <= 300.0:
                native_arc = [_native_arc_info(cx, cy, r, s_deg, sweep)]
            else:
                # Perto de 360° o fim encosta no início e o círculo pelos 3 pontos fica mal
                # condicionado após a quantização de 0.1 mm do Modbus: divide em 2 arcos.
                half = sweep / 2.0
                native_arc = [
                    _native_arc_info(cx, cy, r, s_deg, half),
                    _native_arc_info(cx, cy, r, s_deg + half, half),
                ]
        return (pts, native_arc)

    if kind == "ellipse":
        cx = float(obj.get("cx", 0.0))
        cy = float(obj.get("cy", 0.0))
        rx = float(obj.get("rx", 60.0))
        ry = float(obj.get("ry", 30.0))
        if rx <= 0 or ry <= 0:
            raise ValueError("Elipse exige semi-eixos rx > 0 e ry > 0.")
        ang = float(obj.get("angle_deg", 0.0))
        s_deg = float(obj.get("start_deg", 0.0))
        e_deg = float(obj.get("end_deg", 360.0))
        ccw = bool(obj.get("ccw", True))
        sweep = e_deg - s_deg
        if ccw and sweep <= 0:
            sweep += 360.0
        elif not ccw and sweep >= 0:
            sweep -= 360.0
        s0, s1 = math.radians(s_deg), math.radians(s_deg + sweep)

        def _ellipse_fn(t: float) -> Point2D:
            lx = rx * math.cos(t)
            ly = ry * math.sin(t)
            return _rotate_2d(lx, ly, cx, cy, ang)

        pts = sample_parametric_adaptive(_ellipse_fn, s0, s1, chord_tol_mm=tol, min_segments=16)
        return (pts, None)

    if kind == "sine_wave":
        x0 = float(obj.get("x0", -60.0))
        y0 = float(obj.get("y0", 0.0))
        length = float(obj.get("length", 140.0))
        amp = float(obj.get("amplitude", 15.0))
        cycles = float(obj.get("cycles", 2.0))
        ang = float(obj.get("angle_deg", 0.0))
        phase = math.radians(float(obj.get("phase_deg", 0.0)))
        if length <= 0:
            raise ValueError("Senoide exige length > 0.")

        def _sine_fn(u: float) -> Point2D:
            lx = u * length
            ly = amp * math.sin(2.0 * math.pi * cycles * u + phase)
            return _rotate_2d(lx, ly, x0, y0, ang)

        min_seg = max(12, int(math.ceil(abs(cycles) * 12)))
        pts = sample_parametric_adaptive(_sine_fn, 0.0, 1.0, chord_tol_mm=tol, min_segments=min_seg)
        return (pts, None)

    if kind == "spiral":
        cx = float(obj.get("cx", 0.0))
        cy = float(obj.get("cy", 0.0))
        r0 = float(obj.get("r_start", 10.0))
        r1 = float(obj.get("r_end", 45.0))
        turns = float(obj.get("turns", 2.5))
        s_deg = float(obj.get("start_deg", 0.0))
        ccw = bool(obj.get("ccw", True))
        if turns <= 0 or r0 < 0 or r1 < 0:
            raise ValueError("Espiral exige turns > 0 e raios >= 0.")
        sign = 1.0 if ccw else -1.0
        s0 = math.radians(s_deg)
        total_rad = sign * 2.0 * math.pi * turns

        def _spiral_fn(u: float) -> Point2D:
            r = r0 + (r1 - r0) * u
            th = s0 + total_rad * u
            return (cx + r * math.cos(th), cy + r * math.sin(th))

        min_seg = max(16, int(math.ceil(turns * 16)))
        pts = sample_parametric_adaptive(_spiral_fn, 0.0, 1.0, chord_tol_mm=tol, min_segments=min_seg)
        return (pts, None)

    if kind in ("polyline_spline", "spline", "polyline"):
        raw_pts = obj.get("points") or []
        parsed: List[Point2D] = [(float(p[0]), float(p[1])) for p in raw_pts]
        closed = bool(obj.get("closed", False))
        smooth = bool(obj.get("smooth", kind != "polyline"))
        if len(parsed) < 2:
            raise ValueError("Spline/Polilinha exige pelo menos 2 pontos.")
        if smooth and len(parsed) >= 3:
            pts = _catmull_rom_spline(parsed, closed=closed, chord_tol_mm=tol)
        else:
            pts = list(parsed)
            if closed and pts[0] != pts[-1]:
                pts.append(pts[0])
            pts = _dedupe_2d(pts)
        return (pts, None)

    if kind == "zigzag":
        x0 = float(obj.get("x0", -60.0))
        y0 = float(obj.get("y0", -30.0))
        w = float(obj.get("width", 120.0))
        h = float(obj.get("height", 60.0))
        pitch = float(obj.get("pitch", 15.0))
        ang = float(obj.get("angle_deg", 0.0))
        if w <= 0 or h <= 0 or pitch <= 0:
            raise ValueError("Zigue-zague exige width > 0, height > 0 e pitch > 0.")
        n_rows = max(1, int(math.floor(h / pitch)))
        local_pts = []
        for row in range(n_rows + 1):
            ly = min(h, row * pitch)
            if row % 2 == 0:
                local_pts.append(_rotate_2d(0.0, ly, x0, y0, ang))
                local_pts.append(_rotate_2d(w, ly, x0, y0, ang))
            else:
                local_pts.append(_rotate_2d(w, ly, x0, y0, ang))
                local_pts.append(_rotate_2d(0.0, ly, x0, y0, ang))
        return (_dedupe_2d(local_pts), None)

    raise ValueError(f"Tipo geométrico desconhecido: {kind!r}")


# ---------------------------------------------------------------------------
# Corte por fração de arco (ex.: 90% Makita OFF + rampa final)
# ---------------------------------------------------------------------------
def _split_polyline_at_fraction(pts: List[Point2D], frac: float) -> Tuple[List[Point2D], List[Point2D]]:
    """Divide uma polilinha 2D exatamente na fração `frac` (0..1) do comprimento de arco."""
    if len(pts) < 2 or frac <= 0.0 or frac >= 1.0:
        return (list(pts), [])
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    total = cum[-1]
    if total <= 1e-6:
        return (list(pts), [])
    target = total * frac
    for i in range(1, len(pts)):
        if cum[i] >= target:
            seg_len = cum[i] - cum[i - 1]
            alpha = (target - cum[i - 1]) / seg_len if seg_len > 1e-9 else 1.0
            mid = (
                round(pts[i - 1][0] + alpha * (pts[i][0] - pts[i - 1][0]), 3),
                round(pts[i - 1][1] + alpha * (pts[i][1] - pts[i - 1][1]), 3),
            )
            head = pts[:i] + ([mid] if math.hypot(mid[0] - pts[i - 1][0], mid[1] - pts[i - 1][1]) > 1e-3 else [])
            tail = ([mid] if math.hypot(mid[0] - pts[i][0], mid[1] - pts[i][1]) > 1e-3 else []) + pts[i:]
            return (head, tail)
    return (list(pts), [])


def _polyline_length_3d(pts: List[Point3D]) -> float:
    return sum(math.dist(pts[i - 1], pts[i]) for i in range(1, len(pts)))


def _dedupe_3d(pts: List[Point3D], eps: float = 1e-3) -> List[Point3D]:
    out: List[Point3D] = []
    for p in pts:
        if not out or math.dist(p, out[-1]) > eps:
            out.append((round(float(p[0]), 3), round(float(p[1]), 3), round(float(p[2]), 3)))
    return out


def _trim_polyline_3d(pts: List[Point3D], trim_start_mm: float, trim_end_mm: float) -> List[Point3D]:
    """Recua as extremidades de uma polilinha 3D pelo comprimento de arco (evita colisão em cantos)."""
    if len(pts) < 2 or (trim_start_mm <= 0.0 and trim_end_mm <= 0.0):
        return list(pts)
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.dist(pts[i - 1], pts[i]))
    total = cum[-1]
    s0 = max(0.0, float(trim_start_mm))
    s1 = total - max(0.0, float(trim_end_mm))
    if s1 - s0 < 1.0:
        raise ValueError(
            f"Recuo nas pontas ({s0:.1f} + {trim_end_mm:.1f} mm) excede o comprimento da junta ({total:.1f} mm)."
        )

    def _interp_at(target: float) -> Point3D:
        for i in range(1, len(pts)):
            if cum[i] >= target:
                seg = cum[i] - cum[i - 1]
                a = (target - cum[i - 1]) / seg if seg > 1e-9 else 1.0
                return (
                    round(pts[i - 1][0] + a * (pts[i][0] - pts[i - 1][0]), 3),
                    round(pts[i - 1][1] + a * (pts[i][1] - pts[i - 1][1]), 3),
                    round(pts[i - 1][2] + a * (pts[i][2] - pts[i - 1][2]), 3),
                )
        return pts[-1]

    out: List[Point3D] = [_interp_at(s0)]
    for i in range(len(pts)):
        if s0 < cum[i] < s1:
            out.append(pts[i])
    out.append(_interp_at(s1))
    return _dedupe_3d(out)


def _split_polyline_3d_at_fraction(pts: List[Point3D], frac: float) -> Tuple[List[Point3D], List[Point3D]]:
    """Divide uma polilinha 3D exatamente na fração `frac` (0..1) do comprimento de arco."""
    if len(pts) < 2 or frac <= 0.0 or frac >= 1.0:
        return (list(pts), [])
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.dist(pts[i - 1], pts[i]))
    total = cum[-1]
    if total <= 1e-6:
        return (list(pts), [])
    target = total * frac
    for i in range(1, len(pts)):
        if cum[i] >= target:
            seg_len = cum[i] - cum[i - 1]
            alpha = (target - cum[i - 1]) / seg_len if seg_len > 1e-9 else 1.0
            mid: Point3D = (
                round(pts[i - 1][0] + alpha * (pts[i][0] - pts[i - 1][0]), 3),
                round(pts[i - 1][1] + alpha * (pts[i][1] - pts[i - 1][1]), 3),
                round(pts[i - 1][2] + alpha * (pts[i][2] - pts[i - 1][2]), 3),
            )
            head = pts[:i] + ([mid] if math.dist(mid, pts[i - 1]) > 1e-3 else [])
            tail = ([mid] if math.dist(mid, pts[i]) > 1e-3 else []) + pts[i:]
            return (head, tail)
    return (list(pts), [])


def _auto_blend_mm(pts: List[Point2D], requested: Optional[float]) -> float:
    if requested is not None:
        return max(0.0, float(requested))
    if len(pts) < 3:
        return 0.0
    segs = [math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]) for i in range(1, len(pts))]
    avg_seg = sum(segs) / max(len(segs), 1)
    return round(min(2.0, max(0.0, 0.45 * avg_seg)), 2)


def _auto_blend_mm_3d(pts: List[Point3D], requested: Optional[float]) -> float:
    if requested is not None:
        return max(0.0, float(requested))
    if len(pts) < 3:
        return 0.0
    segs = [math.dist(pts[i - 1], pts[i]) for i in range(1, len(pts))]
    avg_seg = sum(segs) / max(len(segs), 1)
    return round(min(2.0, max(0.0, 0.45 * avg_seg)), 2)


# ---------------------------------------------------------------------------
# Compilador de Receita -> steps + segmentos de preview + métricas
# ---------------------------------------------------------------------------
GEOMETRIC_TYPES = {
    "line",
    "rectangle",
    "circle",
    "arc",
    "ellipse",
    "sine_wave",
    "spiral",
    "polyline_spline",
    "spline",
    "polyline",
    "zigzag",
    "seam_3d",
}


MAX_INSTANCES = 400
MAX_STEPS = 20000


def _parse_repeat(raw: Any, where: str) -> Dict[str, Any]:
    """Normaliza `repeat`/`loop`: {count, dx, dy, dz, rot_deg, pivot:[x,y]}."""
    r = raw if isinstance(raw, dict) else {}
    try:
        count = int(r.get("count", 1))
    except (TypeError, ValueError):
        raise ValueError(f"{where}: 'count' deve ser inteiro.")
    if count < 1 or count > 100:
        raise ValueError(f"{where}: repetir deve estar entre 1 e 100 vezes (recebido {count}).")
    pivot = r.get("pivot") or [0.0, 0.0]
    vals = {k: float(r.get(k, 0.0) or 0.0) for k in ("dx", "dy", "dz", "rot_deg")}
    for k, v in vals.items():
        if not math.isfinite(v):
            raise ValueError(f"{where}: {k} não-finito.")
    return {"count": count, **vals, "pivot": (float(pivot[0]), float(pivot[1]))}


class _Xform:
    """Transformação rígida 2D + offset Z aplicada a uma instância repetida (frame local)."""

    __slots__ = ("dx", "dy", "dz", "rot_deg", "px", "py")

    def __init__(self, dx: float = 0.0, dy: float = 0.0, dz: float = 0.0, rot_deg: float = 0.0,
                 pivot: Point2D = (0.0, 0.0)) -> None:
        self.dx, self.dy, self.dz, self.rot_deg = dx, dy, dz, rot_deg
        self.px, self.py = pivot

    @property
    def identity(self) -> bool:
        return abs(self.dx) + abs(self.dy) + abs(self.dz) + abs(self.rot_deg) < 1e-12

    def apply(self, p: Point2D) -> Point2D:
        x, y = p
        if abs(self.rot_deg) > 1e-12:
            x, y = _rotate_2d(x - self.px, y - self.py, self.px, self.py, self.rot_deg)
        return (round(x + self.dx, 3), round(y + self.dy, 3))


def expand_instances(recipe: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Expande `loop` (sequência inteira) x `repeat` (por objeto) em instâncias ordenadas."""
    objects = recipe.get("objects") or []
    if not isinstance(objects, list):
        raise ValueError("'objects' deve ser uma lista.")
    loop = _parse_repeat(recipe.get("loop"), "Loop da sequência")
    out: List[Dict[str, Any]] = []
    for li in range(loop["count"]):
        for idx, obj in enumerate(objects):
            if not isinstance(obj, dict):
                raise ValueError(f"Objeto [{idx}] inválido.")
            if obj.get("enabled", True) is False:
                continue
            obj_id = str(obj.get("id") or f"obj_{idx + 1}")
            rep = _parse_repeat(obj.get("repeat"), f"Objeto '{obj.get('name') or obj_id}'")
            for ri in range(rep["count"]):
                out.append(
                    {
                        "obj": obj,
                        "idx": idx,
                        "id": obj_id,
                        "loop_index": li,
                        "repeat_index": ri,
                        "xform": _Xform(
                            dx=loop["dx"] * li + rep["dx"] * ri,
                            dy=loop["dy"] * li + rep["dy"] * ri,
                            dz=loop["dz"] * li + rep["dz"] * ri,
                            rot_deg=rep["rot_deg"] * ri,
                            pivot=rep["pivot"],
                        ),
                    }
                )
                if len(out) > MAX_INSTANCES:
                    raise ValueError(
                        f"Sequência expandida passa de {MAX_INSTANCES} formas (loop × repetições). Reduza as repetições."
                    )
    return out


def compile_recipe(recipe: Dict[str, Any]) -> Dict[str, Any]:
    """Compila uma receita paramétrica do Studio em passos `hcr14-bridge` + dados de preview.

    Saída extra para a UI:
    - `segments[*]`: `kind` (approach/seal/arc/tail/exit/travel/dwell), `vel_mm_s`, `duration_s`,
      `object_id` (id do objeto de origem), `loop_index`, `repeat_index`;
    - `step_object_ids`: id do objeto de origem de cada passo (mapeia violações -> cartão);
    - `warnings`: avisos de processo em linguagem simples.
    """
    frame = WorkFrame(recipe.get("frame"))
    proc = recipe.get("process") or {}

    g_vel = float(proc.get("vel_mm_s", 35.0))
    g_acc = float(proc.get("acc_mm_s2", 200.0))
    g_appr_vel = float(proc.get("approach_vel_mm_s", 80.0))
    g_appr_acc = float(proc.get("approach_acc_mm_s2", 300.0))
    g_chord = float(proc.get("chord_tol_mm", 0.25))
    g_blend_raw = proc.get("blend_mm", None)
    g_auto_z = bool(proc.get("auto_approach_exit", True))
    g_appr_z = float(proc.get("approach_z_mm", 50.0))
    g_exit_z = float(proc.get("exit_z_mm", 50.0))
    g_use_makita = bool(proc.get("use_makita", False))
    g_makita_pin = int(proc.get("makita_pin", 0))
    g_pre_press = float(proc.get("pre_press_s", 0.25))
    g_cutoff_pct = float(proc.get("cutoff_pct", 90.0))

    instances = expand_instances(recipe)

    steps: List[Dict[str, Any]] = []
    step_object_ids: List[str] = []
    segments: List[Dict[str, Any]] = []
    compiled_objects: List[Dict[str, Any]] = []
    warnings: List[str] = []

    seal_len_mm = 0.0
    travel_len_mm = 0.0
    all_base_xyz: List[Point3D] = []
    prev_local: Optional[Point3D] = None  # última posição conhecida do TCP (frame local)
    waypoint_count = 0
    geo_count = 0
    surface_travel = False

    def _seg_meta(inst: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "object_id": inst["id"],
            "loop_index": inst["loop_index"],
            "repeat_index": inst["repeat_index"],
        }

    def _record(kind: str, inst: Dict[str, Any], pts_local: List[Point3D], makita_on: bool, vel: float) -> None:
        """Registra um segmento de preview; insere 'travel' se houver salto desde a última pose."""
        nonlocal seal_len_mm, travel_len_mm, prev_local
        if not pts_local:
            return
        if prev_local is not None and math.dist(prev_local, pts_local[0]) > 0.01:
            jump = [prev_local, pts_local[0]]
            jb = [frame.local_to_base_xyz(*p) for p in jump]
            jl = _polyline_length_3d(jb)
            travel_len_mm += jl
            segments.append(_segment("travel", inst, jump, jb, False, g_appr_vel, jl))
        pts_base = [frame.local_to_base_xyz(*p) for p in pts_local]
        seg_len = _polyline_length_3d(pts_base)
        if kind in ("seal", "tail", "arc"):
            seal_len_mm += seg_len
        else:
            travel_len_mm += seg_len
        all_base_xyz.extend(pts_base)
        prev_local = pts_local[-1]
        segments.append(_segment(kind, inst, pts_local, pts_base, makita_on, vel, seg_len))

    def _segment(kind: str, inst: Dict[str, Any], pl: List[Point3D], pb: List[Point3D], mk: bool, vel: float,
                 length: float) -> Dict[str, Any]:
        return {
            "kind": kind,
            **_seg_meta(inst),
            "makita_on": mk,
            "length_mm": round(length, 2),
            "vel_mm_s": round(vel, 2),
            "duration_s": round(length / max(vel, 1e-6), 3),
            "points_local": [[round(p[0], 2), round(p[1], 2), round(p[2], 2)] for p in pl],
            "points_base": [[round(p[0], 2), round(p[1], 2), round(p[2], 2)] for p in pb],
        }

    def _dwell(inst: Dict[str, Any], seconds: float, makita_on: bool) -> None:
        if seconds <= 0 or prev_local is None:
            return
        pb = frame.local_to_base_xyz(*prev_local)
        segments.append(
            {
                "kind": "dwell",
                **_seg_meta(inst),
                "makita_on": makita_on,
                "length_mm": 0.0,
                "vel_mm_s": 0.0,
                "duration_s": round(seconds, 3),
                "points_local": [[round(v, 2) for v in prev_local]],
                "points_base": [[round(v, 2) for v in pb]],
            }
        )

    def _pose(p: Point2D, z: float) -> Dict[str, float]:
        return frame.to_base_pose(p[0], p[1], z)

    makita_state = False  # estado previsto da pistola ao longo da sequência (para o preview)

    for inst in instances:
        obj = inst["obj"]
        xf: _Xform = inst["xform"]
        obj_id = inst["id"]
        obj_name = str(obj.get("name") or obj.get("type") or obj_id)
        kind = str(obj.get("type", "")).lower()
        n_steps_before = len(steps)
        summary_base = {
            "id": obj_id,
            "name": obj_name,
            "type": kind,
            "loop_index": inst["loop_index"],
            "repeat_index": inst["repeat_index"],
        }

        if kind == "makita":
            st = bool(obj.get("state", False))
            pin = int(obj.get("pin", g_makita_pin))
            steps.append({"cmd": "SET_DO", "pin": pin, "state": st})
            makita_state = st
            w_s = float(obj.get("wait_s", 0.0))
            if w_s > 0:
                steps.append({"cmd": "WAIT", "seconds": round(w_s, 3)})
                _dwell(inst, w_s, st)
            compiled_objects.append({**summary_base, "waypoints": 0, "length_mm": 0.0})

        elif kind == "wait":
            secs = float(obj.get("seconds", 0.5))
            steps.append({"cmd": "WAIT", "seconds": round(secs, 3)})
            _dwell(inst, secs, makita_state)
            compiled_objects.append({**summary_base, "waypoints": 0, "length_mm": 0.0})

        elif kind == "move_joints":
            joints = [float(j) for j in obj.get("joints", [0, -90, 90, -90, 90, 0])]
            steps.append(
                {
                    "cmd": "MOVE_J",
                    "joints": joints,
                    "vel_pct": float(obj.get("vel_pct", 20.0)),
                    "acc_pct": float(obj.get("acc_pct", 20.0)),
                }
            )
            prev_local = None  # pose cartesiana final desconhecida sem cinemática direta
            compiled_objects.append({**summary_base, "waypoints": 1, "length_mm": 0.0})

        elif kind == "move_pose":
            pose = obj.get("pose") or {}
            in_base = bool(obj.get("in_base", True))
            if in_base:
                target_pose = {
                    "x": round(float(pose.get("x", 350.0)), 2),
                    "y": round(float(pose.get("y", 0.0)), 2),
                    "z": round(float(pose.get("z", 100.0)), 2),
                    "rx": round(float(pose.get("rx", frame.tcp_rx)), 2),
                    "ry": round(float(pose.get("ry", frame.tcp_ry)), 2),
                    "rz": round(float(pose.get("rz", frame.tcp_rz)), 2),
                }
            else:
                lp = xf.apply((float(pose.get("x", 0.0)), float(pose.get("y", 0.0))))
                target_pose = frame.to_base_pose(lp[0], lp[1], float(pose.get("z", 0.0)) + xf.dz)
            pvel = float(obj.get("vel_mm_s", g_appr_vel))
            steps.append(
                {
                    "cmd": "MOVE_L",
                    "pose": target_pose,
                    "vel_mm_s": pvel,
                    "acc_mm_s2": float(obj.get("acc_mm_s2", g_appr_acc)),
                    "blend_mm": 0.0,
                }
            )
            bxyz = (target_pose["x"], target_pose["y"], target_pose["z"])
            all_base_xyz.append(bxyz)
            # Preview: converte o alvo para o frame local por inversão numérica simples (base/local_2d)
            target_local = _base_to_local_approx(frame, bxyz)
            if prev_local is not None:
                pl = [prev_local, target_local]
                pb = [frame.local_to_base_xyz(*p) for p in pl]
                ln = _polyline_length_3d(pb)
                travel_len_mm += ln
                segments.append(_segment("travel", inst, pl, pb, False, pvel, ln))
            prev_local = target_local
            waypoint_count += 1
            compiled_objects.append({**summary_base, "waypoints": 1, "length_mm": 0.0})

        elif kind == "seam_3d":
            raw_pts = obj.get("points") or []
            if len(raw_pts) < 2:
                raise ValueError(f"Junta 3D '{obj_name}' exige ao menos 2 pontos.")
            pts_in: List[Point3D] = [
                (float(p[0]), float(p[1]), float(p[2]) if len(p) >= 3 else 0.0) for p in raw_pts
            ]
            if bool(obj.get("reversed", False)):
                pts_in.reverse()
            trim_s = max(0.0, float(obj.get("trim_start_mm", 0.0) or 0.0))
            trim_e = max(0.0, float(obj.get("trim_end_mm", 0.0) or 0.0))
            if trim_s > 0.0 or trim_e > 0.0:
                pts_in = _trim_polyline_3d(pts_in, trim_s, trim_e)

            z_off = float(obj.get("z_offset_mm", 0.0)) + float(obj.get("z_standoff_mm", 0.0)) + xf.dz
            if not xf.identity:
                pts_3d = [(*xf.apply((p[0], p[1])), round(p[2] + z_off, 3)) for p in pts_in]
            else:
                pts_3d = [(round(p[0], 3), round(p[1], 3), round(p[2] + z_off, 3)) for p in pts_in]
            pts_3d = _dedupe_3d(pts_3d)
            if len(pts_3d) < 2:
                raise ValueError(f"Junta 3D '{obj_name}' gerou menos de 2 pontos.")
            geo_count += 1

            vel = float(obj.get("vel_mm_s", g_vel))
            acc = float(obj.get("acc_mm_s2", g_acc))
            blend = _auto_blend_mm_3d(pts_3d, obj.get("blend_mm", g_blend_raw))
            auto_z = bool(obj.get("auto_approach_exit", g_auto_z))
            appr_z = float(obj.get("approach_z_mm", g_appr_z))
            exit_z = float(obj.get("exit_z_mm", g_exit_z))
            use_makita = bool(obj.get("use_makita", g_use_makita))
            pin = int(obj.get("makita_pin", g_makita_pin))
            pre_press = float(obj.get("pre_press_s", g_pre_press))
            cutoff_pct = float(obj.get("cutoff_pct", g_cutoff_pct))
            cutoff_active = use_makita and 0.0 < cutoff_pct < 100.0

            p0 = pts_3d[0]
            p_end = pts_3d[-1]
            max_z = max(p[2] for p in pts_3d)
            obj_len_before = seal_len_mm
            if not (auto_z and appr_z > 0) and prev_local is not None:
                surface_travel = True

            if auto_z and appr_z > 0:
                z_top_appr = max(p0[2] + appr_z, max_z + min(appr_z, 25.0))
                steps.append({"cmd": "MOVE_L", "pose": _pose((p0[0], p0[1]), z_top_appr), "vel_mm_s": g_appr_vel,
                              "acc_mm_s2": g_appr_acc, "blend_mm": 0.0})
                v_down = min(25.0, vel)
                steps.append({"cmd": "MOVE_L", "pose": _pose((p0[0], p0[1]), p0[2]), "vel_mm_s": v_down,
                              "acc_mm_s2": min(150.0, acc), "blend_mm": 0.0})
                _record("approach", inst, [(p0[0], p0[1], z_top_appr), p0], False, v_down)
                waypoint_count += 2
            else:
                steps.append({"cmd": "MOVE_L", "pose": _pose((p0[0], p0[1]), p0[2]), "vel_mm_s": g_appr_vel,
                              "acc_mm_s2": g_appr_acc, "blend_mm": 0.0})
                _record("approach", inst, [p0], False, g_appr_vel)
                waypoint_count += 1

            if use_makita:
                steps.append({"cmd": "SET_DO", "pin": pin, "state": True})
                if pre_press > 0:
                    steps.append({"cmd": "WAIT", "seconds": round(pre_press, 3)})
                    _dwell(inst, pre_press, True)

            if cutoff_active:
                head, tail = _split_polyline_3d_at_fraction(pts_3d, cutoff_pct / 100.0)
                for k in range(1, len(head)):
                    is_head_last = (k == len(head) - 1) and not tail
                    steps.append({"cmd": "MOVE_L", "pose": _pose((head[k][0], head[k][1]), head[k][2]),
                                  "vel_mm_s": vel, "acc_mm_s2": acc, "blend_mm": 0.0 if is_head_last else blend})
                waypoint_count += max(0, len(head) - 1)
                _record("seal", inst, head, True, vel)
                steps.append({"cmd": "SET_DO", "pin": pin, "state": False})
                if len(tail) >= 2:
                    v_tail = max(5.0, round(vel * 0.4, 2))
                    for k in range(1, len(tail)):
                        is_last = k == len(tail) - 1
                        steps.append({"cmd": "MOVE_L", "pose": _pose((tail[k][0], tail[k][1]), tail[k][2]),
                                      "vel_mm_s": v_tail, "acc_mm_s2": min(120.0, acc),
                                      "blend_mm": 0.0 if is_last else blend})
                    waypoint_count += len(tail) - 1
                    _record("tail", inst, tail, False, v_tail)
            else:
                for k in range(1, len(pts_3d)):
                    is_last = k == len(pts_3d) - 1
                    steps.append({"cmd": "MOVE_L", "pose": _pose((pts_3d[k][0], pts_3d[k][1]), pts_3d[k][2]),
                                  "vel_mm_s": vel, "acc_mm_s2": acc, "blend_mm": 0.0 if is_last else blend})
                waypoint_count += len(pts_3d) - 1
                _record("seal", inst, pts_3d, use_makita, vel)
                if use_makita:
                    steps.append({"cmd": "SET_DO", "pin": pin, "state": False})
            makita_state = False if use_makita else makita_state

            if auto_z and exit_z > 0:
                z_top_exit = max(p_end[2] + exit_z, max_z + min(exit_z, 25.0))
                steps.append({"cmd": "MOVE_L", "pose": _pose((p_end[0], p_end[1]), z_top_exit), "vel_mm_s": g_appr_vel,
                              "acc_mm_s2": g_appr_acc, "blend_mm": 0.0})
                _record("exit", inst, [p_end, (p_end[0], p_end[1], z_top_exit)], False, g_appr_vel)
                waypoint_count += 1

            compiled_objects.append({
                **summary_base,
                "waypoints": len(pts_3d),
                "length_mm": round(seal_len_mm - obj_len_before, 2),
                "blend_mm": blend,
                "native_arc": False,
                "start_local": list(p0),
                "end_local": list(p_end),
            })

        elif kind in GEOMETRIC_TYPES:
            pts_raw, native_raw = generate_primitive_points(obj, g_chord)
            pts_2d = [xf.apply(p) for p in pts_raw] if not xf.identity else pts_raw
            if len(pts_2d) < 2:
                raise ValueError(f"Objeto '{obj_name}' gerou menos de 2 pontos.")
            native_arcs = None
            if native_raw:
                native_arcs = [{k: xf.apply(v) for k, v in a.items()} for a in native_raw]
            geo_count += 1

            z_off = float(obj.get("z_offset_mm", 0.0)) + xf.dz
            vel = float(obj.get("vel_mm_s", g_vel))
            acc = float(obj.get("acc_mm_s2", g_acc))
            blend = _auto_blend_mm(pts_2d, obj.get("blend_mm", g_blend_raw))
            auto_z = bool(obj.get("auto_approach_exit", g_auto_z))
            appr_z = float(obj.get("approach_z_mm", g_appr_z))
            exit_z = float(obj.get("exit_z_mm", g_exit_z))
            use_makita = bool(obj.get("use_makita", g_use_makita))
            pin = int(obj.get("makita_pin", g_makita_pin))
            pre_press = float(obj.get("pre_press_s", g_pre_press))
            cutoff_pct = float(obj.get("cutoff_pct", g_cutoff_pct))
            cutoff_active = use_makita and 0.0 < cutoff_pct < 100.0

            p0 = pts_2d[0]
            p_end = pts_2d[-1]
            obj_len_before = seal_len_mm
            if not (auto_z and appr_z > 0) and prev_local is not None:
                surface_travel = True

            # 1. Aproximação aérea + descida até P0
            if auto_z and appr_z > 0:
                steps.append({"cmd": "MOVE_L", "pose": _pose(p0, z_off + appr_z), "vel_mm_s": g_appr_vel,
                              "acc_mm_s2": g_appr_acc, "blend_mm": 0.0})
                v_down = min(25.0, vel)
                steps.append({"cmd": "MOVE_L", "pose": _pose(p0, z_off), "vel_mm_s": v_down,
                              "acc_mm_s2": min(150.0, acc), "blend_mm": 0.0})
                # O deslocamento até o topo vira um segmento 'travel' automático (salto no _record)
                _record("approach", inst, [(p0[0], p0[1], z_off + appr_z), (p0[0], p0[1], z_off)], False, v_down)
                waypoint_count += 2
            else:
                steps.append({"cmd": "MOVE_L", "pose": _pose(p0, z_off), "vel_mm_s": g_appr_vel,
                              "acc_mm_s2": g_appr_acc, "blend_mm": 0.0})
                _record("approach", inst, [(p0[0], p0[1], z_off)], False, g_appr_vel)
                waypoint_count += 1

            # 2. Aciona Makita se habilitado
            if use_makita:
                steps.append({"cmd": "SET_DO", "pin": pin, "state": True})
                if pre_press > 0:
                    steps.append({"cmd": "WAIT", "seconds": round(pre_press, 3)})
                    _dwell(inst, pre_press, True)

            # 3. Movimento ao longo da geometria
            if native_arcs and not cutoff_active:
                for arc in native_arcs:
                    steps.append({"cmd": "MOVE_ARC", "via_pose": _pose(arc["via"], z_off),
                                  "end_pose": _pose(arc["end"], z_off), "vel_mm_s": vel, "acc_mm_s2": acc})
                    waypoint_count += 1
                _record("arc", inst, [(p[0], p[1], z_off) for p in pts_2d], use_makita, vel)
                if use_makita:
                    steps.append({"cmd": "SET_DO", "pin": pin, "state": False})
            elif cutoff_active:
                head, tail = _split_polyline_at_fraction(pts_2d, cutoff_pct / 100.0)
                for k in range(1, len(head)):
                    is_head_last = (k == len(head) - 1) and not tail
                    steps.append({"cmd": "MOVE_L", "pose": _pose(head[k], z_off), "vel_mm_s": vel,
                                  "acc_mm_s2": acc, "blend_mm": 0.0 if is_head_last else blend})
                waypoint_count += max(0, len(head) - 1)
                _record("seal", inst, [(p[0], p[1], z_off) for p in head], True, vel)
                steps.append({"cmd": "SET_DO", "pin": pin, "state": False})
                if len(tail) >= 2:
                    v_tail = max(5.0, round(vel * 0.4, 2))
                    for k in range(1, len(tail)):
                        is_last = k == len(tail) - 1
                        steps.append({"cmd": "MOVE_L", "pose": _pose(tail[k], z_off), "vel_mm_s": v_tail,
                                      "acc_mm_s2": min(120.0, acc), "blend_mm": 0.0 if is_last else blend})
                    waypoint_count += len(tail) - 1
                    _record("tail", inst, [(p[0], p[1], z_off) for p in tail], False, v_tail)
            else:
                for k in range(1, len(pts_2d)):
                    is_last = k == len(pts_2d) - 1
                    steps.append({"cmd": "MOVE_L", "pose": _pose(pts_2d[k], z_off), "vel_mm_s": vel,
                                  "acc_mm_s2": acc, "blend_mm": 0.0 if is_last else blend})
                waypoint_count += len(pts_2d) - 1
                _record("seal", inst, [(p[0], p[1], z_off) for p in pts_2d], use_makita, vel)
                if use_makita:
                    steps.append({"cmd": "SET_DO", "pin": pin, "state": False})
            makita_state = False if use_makita else makita_state

            # 4. Recuo aéreo seguro
            if auto_z and exit_z > 0:
                steps.append({"cmd": "MOVE_L", "pose": _pose(p_end, z_off + exit_z), "vel_mm_s": g_appr_vel,
                              "acc_mm_s2": g_appr_acc, "blend_mm": 0.0})
                _record("exit", inst, [(p_end[0], p_end[1], z_off), (p_end[0], p_end[1], z_off + exit_z)],
                        False, g_appr_vel)
                waypoint_count += 1

            compiled_objects.append(
                {
                    **summary_base,
                    "waypoints": len(pts_2d),
                    "length_mm": round(seal_len_mm - obj_len_before, 2),
                    "blend_mm": blend,
                    "native_arc": bool(native_arcs) and not cutoff_active,
                    "start_local": [p0[0], p0[1], z_off],
                    "end_local": [p_end[0], p_end[1], z_off],
                }
            )
        else:
            raise ValueError(f"Tipo de bloco não suportado: {kind!r}")

        step_object_ids.extend([obj_id] * (len(steps) - n_steps_before))
        if len(steps) > MAX_STEPS:
            raise ValueError(f"Trajetória com mais de {MAX_STEPS} passos. Aumente o erro cordal ou reduza repetições.")

    if surface_travel:
        warnings.append(
            "Aproximação aérea desligada: o deslocamento entre formas acontece rente à peça. "
            "Ligue 'Subir entre formas' em Configuração se houver obstáculos."
        )
    if makita_state:
        warnings.append("A sequência termina com a Makita LIGADA. Adicione 'Makita OFF' no fim.")

    xs = [p[0] for p in all_base_xyz]
    ys = [p[1] for p in all_base_xyz]
    zs = [p[2] for p in all_base_xyz]
    total_duration = sum(float(s.get("duration_s", 0.0)) for s in segments)

    return {
        "steps": steps,
        "step_object_ids": step_object_ids,
        "segments": segments,
        "objects_summary": compiled_objects,
        "warnings": warnings,
        "metrics": {
            "total_length_mm": round(seal_len_mm + travel_len_mm, 2),
            "seal_length_mm": round(seal_len_mm, 2),
            "travel_length_mm": round(travel_len_mm, 2),
            "waypoint_count": waypoint_count,
            "step_count": len(steps),
            "shape_count": geo_count,
            "instance_count": len(instances),
            "preview_duration_s": round(total_duration, 2),
            "chord_tol_mm": g_chord,
            "x_range_mm": [round(min(xs), 2), round(max(xs), 2)] if xs else None,
            "y_range_mm": [round(min(ys), 2), round(max(ys), 2)] if ys else None,
            "z_min_mm": round(min(zs), 2) if zs else None,
            "z_max_mm": round(max(zs), 2) if zs else None,
        },
    }


def _base_to_local_approx(frame: WorkFrame, b: Point3D) -> Point3D:
    """Inverso de `local_to_base_xyz` (R ortonormal: R^-1 = R^T)."""
    if frame.mode == "base":
        return (b[0], b[1], b[2] - frame.origin[2])
    d = (b[0] - frame.origin[0], b[1] - frame.origin[1], b[2] - frame.origin[2])
    r = frame._rot
    return (
        r[0][0] * d[0] + r[1][0] * d[1] + r[2][0] * d[2],
        r[0][1] * d[0] + r[1][1] * d[1] + r[2][1] * d[2],
        r[0][2] * d[0] + r[1][2] * d[1] + r[2][2] * d[2],
    )


# ---------------------------------------------------------------------------
# Parser de Entrada Rápida estilo GeoGebra
# ---------------------------------------------------------------------------
_CMD_RE = re.compile(r"^\s*([A-Za-zÀ-ÿ_][A-Za-zÀ-ÿ0-9_]*)\s*\((.*)\)\s*$")
_PAIR_RE = re.compile(r"\(\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)\s*\)")


def _parse_args(raw: str) -> Tuple[List[Any], Dict[str, Any]]:
    pos: List[Any] = []
    kw: Dict[str, Any] = {}
    if not raw.strip():
        return pos, kw
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    for part in parts:
        if "=" in part:
            k, v = part.split("=", 1)
            kw[k.strip().lower()] = _coerce_val(v.strip())
        else:
            pos.append(_coerce_val(part))
    return pos, kw


def _coerce_val(v: str) -> Any:
    vl = v.lower()
    if vl in ("true", "on", "sim", "ligar"):
        return True
    if vl in ("false", "off", "nao", "não", "desligar"):
        return False
    try:
        return float(v)
    except ValueError:
        return v


def parse_geogebra_command(expr: str) -> Dict[str, Any]:
    """Converte uma expressão curta estilo GeoGebra em bloco JSON do Studio.

    Exemplos aceitos:
      Circulo(0, 0, 45)
      Elipse(0, 0, 60, 30, 15)
      Arco(0, 0, 50, 0, 120)
      Reta(0, 0, 120, 40)
      Retangulo(0, 0, 100, 60, 8)
      Senoide(0, 0, 140, 12, 2)
      Espiral(0, 0, 10, 45, 2.5)
      ZigueZague(-50, -30, 100, 60, 15)
      Spline((0,0), (40,30), (90,-10), (130,20))
      Makita(ON) / Wait(0.5)
    """
    m = _CMD_RE.match(expr)
    if not m:
        raise ValueError("Sintaxe esperada: Comando(param1, param2, ...) — ex.: Circulo(0, 0, 45)")
    cmd = m.group(1).lower()
    body = m.group(2).strip()

    if cmd in ("spline", "polilinha", "polyline", "polyline_spline"):
        pairs = _PAIR_RE.findall(body)
        if len(pairs) < 2:
            raise ValueError("Spline exige ao menos 2 pontos: Spline((0,0), (40,30), (80,0))")
        return {
            "type": "polyline_spline",
            "name": "Spline" if cmd != "polilinha" and cmd != "polyline" else "Polilinha",
            "points": [[float(x), float(y)] for x, y in pairs],
            "smooth": cmd not in ("polilinha", "polyline"),
            "closed": False,
        }

    pos, kw = _parse_args(body)

    def _get(idx: int, names: Tuple[str, ...], default: Any) -> Any:
        for nm in names:
            if nm in kw:
                return kw[nm]
        return pos[idx] if idx < len(pos) else default

    if cmd in ("circulo", "círculo", "circle"):
        return {
            "type": "circle",
            "name": "Círculo",
            "cx": float(_get(0, ("cx", "x"), 0.0)),
            "cy": float(_get(1, ("cy", "y"), 0.0)),
            "radius": float(_get(2, ("r", "radius", "raio"), 40.0)),
            "start_deg": float(_get(3, ("start", "start_deg"), 0.0)),
            "ccw": bool(_get(4, ("ccw",), True)),
        }
    if cmd in ("arco", "arc"):
        return {
            "type": "arc",
            "name": "Arco",
            "cx": float(_get(0, ("cx", "x"), 0.0)),
            "cy": float(_get(1, ("cy", "y"), 0.0)),
            "radius": float(_get(2, ("r", "radius", "raio"), 50.0)),
            "start_deg": float(_get(3, ("start", "start_deg", "ini"), 0.0)),
            "end_deg": float(_get(4, ("end", "end_deg", "fim"), 120.0)),
            "ccw": bool(_get(5, ("ccw",), True)),
            "use_move_arc": bool(kw.get("native", kw.get("move_arc", False))),
        }
    if cmd in ("elipse", "ellipse"):
        return {
            "type": "ellipse",
            "name": "Elipse",
            "cx": float(_get(0, ("cx", "x"), 0.0)),
            "cy": float(_get(1, ("cy", "y"), 0.0)),
            "rx": float(_get(2, ("a", "rx"), 60.0)),
            "ry": float(_get(3, ("b", "ry"), 30.0)),
            "angle_deg": float(_get(4, ("ang", "angle", "angle_deg", "rot"), 0.0)),
            "start_deg": float(_get(5, ("start", "start_deg"), 0.0)),
            "end_deg": float(_get(6, ("end", "end_deg"), 360.0)),
            "ccw": True,
        }
    if cmd in ("reta", "linha", "line"):
        return {
            "type": "line",
            "name": "Reta",
            "x1": float(_get(0, ("x1",), 0.0)),
            "y1": float(_get(1, ("y1",), 0.0)),
            "x2": float(_get(2, ("x2",), 100.0)),
            "y2": float(_get(3, ("y2",), 0.0)),
        }
    if cmd in ("retangulo", "retângulo", "rect", "rectangle"):
        return {
            "type": "rectangle",
            "name": "Retângulo",
            "cx": float(_get(0, ("cx", "x"), 0.0)),
            "cy": float(_get(1, ("cy", "y"), 0.0)),
            "width": float(_get(2, ("w", "width", "largura"), 100.0)),
            "height": float(_get(3, ("h", "height", "altura"), 60.0)),
            "corner_radius": float(_get(4, ("r", "corner_radius", "canto"), 0.0)),
            "angle_deg": float(_get(5, ("ang", "angle", "angle_deg"), 0.0)),
        }
    if cmd in ("senoide", "onda", "sine", "sine_wave"):
        return {
            "type": "sine_wave",
            "name": "Senoide",
            "x0": float(_get(0, ("x0", "x"), -60.0)),
            "y0": float(_get(1, ("y0", "y"), 0.0)),
            "length": float(_get(2, ("l", "len", "length", "comp"), 140.0)),
            "amplitude": float(_get(3, ("a", "amp", "amplitude"), 15.0)),
            "cycles": float(_get(4, ("n", "cycles", "ciclos"), 2.0)),
            "angle_deg": float(_get(5, ("ang", "angle_deg"), 0.0)),
        }
    if cmd in ("espiral", "spiral"):
        return {
            "type": "spiral",
            "name": "Espiral",
            "cx": float(_get(0, ("cx", "x"), 0.0)),
            "cy": float(_get(1, ("cy", "y"), 0.0)),
            "r_start": float(_get(2, ("r0", "r_start"), 10.0)),
            "r_end": float(_get(3, ("r1", "r_end"), 45.0)),
            "turns": float(_get(4, ("turns", "voltas"), 2.5)),
            "start_deg": float(_get(5, ("start_deg",), 0.0)),
            "ccw": True,
        }
    if cmd in ("ziguezague", "zigzag", "raster"):
        return {
            "type": "zigzag",
            "name": "Zigue-zague",
            "x0": float(_get(0, ("x0", "x"), -60.0)),
            "y0": float(_get(1, ("y0", "y"), -30.0)),
            "width": float(_get(2, ("w", "width"), 120.0)),
            "height": float(_get(3, ("h", "height"), 60.0)),
            "pitch": float(_get(4, ("p", "pitch", "passo"), 15.0)),
            "angle_deg": float(_get(5, ("ang", "angle_deg"), 0.0)),
        }
    if cmd == "makita":
        return {
            "type": "makita",
            "name": "Makita",
            "state": bool(_get(0, ("state",), True)),
            "pin": int(_get(1, ("pin",), 0)),
            "wait_s": float(_get(2, ("wait", "wait_s"), 0.0)),
        }
    if cmd in ("wait", "esperar"):
        return {
            "type": "wait",
            "name": "Esperar",
            "seconds": float(_get(0, ("s", "seconds", "tempo"), 0.5)),
        }

    raise ValueError(
        f"Comando desconhecido: {cmd!r}. Use Circulo, Arco, Elipse, Reta, Retangulo, Senoide, Espiral, ZigueZague, Spline, Makita ou Wait."
    )
