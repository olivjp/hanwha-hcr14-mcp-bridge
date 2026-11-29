"""Adaptador plugável de Perfilômetro Laser 3D -> Juntas Candidatas (`CandidateSeam`) no frame {M}.

Ingere nuvens de pontos XYZ (`.csv`, `.xyz`, `.txt`, `.npy` ou demo sintético) já expressas ou
alinhadas ao referencial fiducial ArUco `(0, 0, 0)`, reconstrói a superfície contínua `Z(x, y)`,
detecta fendas/juntas por rebaixo topográfico (`surface_z - Z >= min_depth_mm`), extrai a linha
central com cota `z_m` e normal locais reais e emite `CandidateSeam` no mesmo esquema de
`cad_seams.py` e `vision_seams.py`.
"""
from __future__ import annotations

import io
import math
import re
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from scipy.spatial import cKDTree
from skimage.morphology import skeletonize

from cad_seams import CAD_PALETTE, _polyline_length_3d, _rdp_3d
import fiducial
from vision_seams import _smooth_bspline_2d, _trace_skeleton_chain

_MAX_POINTS = 200_000


def build_demo_profilometer_scan(warp_z_mm: float = 2.0) -> Dict[str, Any]:
    """Gera nuvem de pontos sintética (2 placas metálicas espessas apoiadas em Z=0 + fenda em V/I).

    No frame {M} ancorado no canto fiducial ArUco C0=(0,0,0), as chapas ocupam X > 0, Y < 0
    centradas em (+185, -435) mm para alinhar no centro da bancada enquanto o ArUco fica no canto.
    """
    xs = np.linspace(83.0, 287.0, 103, dtype=np.float64)    # passo 2,0 mm (centro X = 185)
    ys = np.linspace(-503.0, -367.0, 69, dtype=np.float64)  # passo 2,0 mm (centro Y = -435)
    gx, gy = np.meshgrid(xs, ys)

    # Superfície superior das chapas metálicas (espessura ~8,0 mm apoiada em Z=0 + empenamento suave)
    nx = (gx - 83.0) / 204.0
    ny = (gy + 503.0) / 136.0
    surface_z = 8.0 + float(warp_z_mm) * (0.55 * np.sin(math.pi * nx) + 0.45 * ny * (1.0 - ny) * 4.0)

    # Fenda curvilínea entre as duas placas metálicas (largura ~4,4 mm, profundidade ~4,0 mm)
    seam_x = 185.0 + 8.0 * np.sin(math.pi * ny)
    dist_seam = np.abs(gx - seam_x)
    groove = np.where(dist_seam <= 2.4, 4.0 * (1.0 - (dist_seam / 2.4) ** 2), 0.0)

    rng = np.random.default_rng(19)
    noise = rng.normal(0.0, 0.03, size=gx.shape)
    gz = surface_z - groove + noise

    pts = np.column_stack((gx.ravel(), gy.ravel(), gz.ravel()))
    return {
        "points_xyz": pts,
        "title": "Demo 2 Placas · Perfilômetro Laser 3D",
        "meta": {"warp_z_mm": float(warp_z_mm), "point_count": int(len(pts))},
    }


def parse_profilometer_file(raw_bytes: bytes, filename: str = "scan.csv") -> np.ndarray:
    """Lê nuvem de pontos XYZ de `.npy` ou arquivo texto (`.csv`, `.xyz`, `.txt`)."""
    ext = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    if ext == ".npy":
        arr = np.load(io.BytesIO(raw_bytes), allow_pickle=False)
        pts = np.asarray(arr, dtype=np.float64)
        if pts.ndim != 2 or pts.shape[1] < 3:
            raise ValueError("Arquivo .npy deve conter matriz Nx3 (X, Y, Z em mm).")
        pts = pts[:, :3]
    else:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        rows: List[List[float]] = []
        splitter = re.compile(r"[,;\s]+")
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#") or s.startswith("//"):
                continue
            tokens = [t for t in splitter.split(s) if t]
            if len(tokens) < 3:
                continue
            try:
                vals = [float(tokens[0]), float(tokens[1]), float(tokens[2])]
            except ValueError:
                continue
            if all(math.isfinite(v) for v in vals):
                rows.append(vals)
        if not rows:
            raise ValueError("Nenhum ponto XYZ numérico válido encontrado no arquivo do perfilômetro.")
        pts = np.asarray(rows, dtype=np.float64)

    finite = np.all(np.isfinite(pts), axis=1)
    pts = pts[finite]
    if len(pts) < 40:
        raise ValueError("Nuvem do perfilômetro muito pequena (mínimo 40 pontos).")
    if len(pts) > _MAX_POINTS:
        step = max(1, len(pts) // _MAX_POINTS)
        pts = pts[::step][:_MAX_POINTS]
    return pts


def _grid_point_cloud(
    pts: np.ndarray,
    grid_step_mm: float = 2.0,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, float, float, float]:
    """Projeta nuvem XYZ esparsa/densa em grade regular 2D Z(y, x) via binning + preenchimento kNN."""
    xmin, ymin = float(pts[:, 0].min()), float(pts[:, 1].min())
    xmax, ymax = float(pts[:, 0].max()), float(pts[:, 1].max())
    span_x = max(10.0, xmax - xmin)
    span_y = max(10.0, ymax - ymin)

    # Ajusta passo para manter grade entre 32 e 220 células por eixo
    step = max(float(grid_step_mm), span_x / 220.0, span_y / 220.0)
    nx = max(24, min(220, int(round(span_x / step)) + 1))
    ny = max(24, min(220, int(round(span_y / step)) + 1))
    dx = span_x / max(1, nx - 1)
    dy = span_y / max(1, ny - 1)

    ix = np.clip(np.round((pts[:, 0] - xmin) / dx).astype(np.int32), 0, nx - 1)
    iy = np.clip(np.round((pts[:, 1] - ymin) / dy).astype(np.int32), 0, ny - 1)

    z_sum = np.zeros((ny, nx), dtype=np.float64)
    z_cnt = np.zeros((ny, nx), dtype=np.int32)
    np.add.at(z_sum, (iy, ix), pts[:, 2])
    np.add.at(z_cnt, (iy, ix), 1)

    z_grid = np.where(z_cnt > 0, z_sum / np.maximum(z_cnt, 1), np.nan)
    missing = np.isnan(z_grid)
    if np.any(missing):
        xs_1d = xmin + np.arange(nx, dtype=np.float64) * dx
        ys_1d = ymin + np.arange(ny, dtype=np.float64) * dy
        gx, gy = np.meshgrid(xs_1d, ys_1d)
        tree = cKDTree(pts[:, :2])
        miss_xy = np.column_stack((gx[missing], gy[missing]))
        _, nn_idx = tree.query(miss_xy, k=1)
        z_grid[missing] = pts[nn_idx, 2]

    return z_grid, np.linspace(xmin, xmax, nx), np.linspace(ymin, ymax, ny), xmin, ymin, max(dx, dy)


def _build_solid_slab_part(
    pid: str,
    name: str,
    xs_sub: np.ndarray,
    ys_sub: np.ndarray,
    z_sub: np.ndarray,
    z_base: float,
    color: List[int],
) -> Optional[Dict[str, Any]]:
    """Extruda uma sub-grade Z(y, x) até z_base formando um bloco 3D sólido fechado com arestas."""
    ny_s, nx_s = z_sub.shape
    if ny_s < 2 or nx_s < 2:
        return None

    n_top = ny_s * nx_s
    verts: List[float] = []
    # Vértices superiores [0 .. n_top-1]
    for r in range(ny_s):
        for c in range(nx_s):
            verts.extend([round(float(xs_sub[c]), 2), round(float(ys_sub[r]), 2), round(float(z_sub[r, c]), 3)])
    # Vértices inferiores planos em z_base [n_top .. 2*n_top-1]
    for r in range(ny_s):
        for c in range(nx_s):
            verts.extend([round(float(xs_sub[c]), 2), round(float(ys_sub[r]), 2), round(float(z_base), 3)])

    faces: List[int] = []
    # Tampa superior (+Z) e base inferior (-Z)
    for r in range(ny_s - 1):
        for c in range(nx_s - 1):
            t00 = r * nx_s + c
            t10 = t00 + 1
            t01 = (r + 1) * nx_s + c
            t11 = t01 + 1
            faces.extend([t00, t10, t11, t00, t11, t01])
            b00, b10, b01, b11 = n_top + t00, n_top + t10, n_top + t01, n_top + t11
            faces.extend([b00, b11, b10, b00, b01, b11])

    # Parede frontal (r = 0, normal -Y) e traseira (r = ny_s - 1, normal +Y)
    for c in range(nx_s - 1):
        t0, t1 = c, c + 1
        b0, b1 = n_top + t0, n_top + t1
        faces.extend([b0, b1, t1, b0, t1, t0])

        tr0 = (ny_s - 1) * nx_s + c
        tr1 = tr0 + 1
        br0, br1 = n_top + tr0, n_top + tr1
        faces.extend([br0, tr0, tr1, br0, tr1, br1])

    # Parede esquerda (c = 0, normal -X) e direita (c = nx_s - 1, normal +X)
    for r in range(ny_s - 1):
        tl0 = r * nx_s
        tl1 = (r + 1) * nx_s
        bl0, bl1 = n_top + tl0, n_top + tl1
        faces.extend([bl0, tl0, tl1, bl0, tl1, bl1])

        tr0 = r * nx_s + (nx_s - 1)
        tr1 = (r + 1) * nx_s + (nx_s - 1)
        br0, br1 = n_top + tr0, n_top + tr1
        faces.extend([br0, br1, tr1, br0, tr1, tr0])

    # Arestas vivas no perímetro superior, inferior e 4 cantos verticais
    creases: List[float] = []

    def _edge(i_a: int, i_b: int) -> None:
        creases.extend(verts[i_a * 3 : i_a * 3 + 3])
        creases.extend(verts[i_b * 3 : i_b * 3 + 3])

    for c in range(nx_s - 1):
        _edge(c, c + 1)
        _edge(n_top + c, n_top + c + 1)
        r_last = (ny_s - 1) * nx_s + c
        _edge(r_last, r_last + 1)
        _edge(n_top + r_last, n_top + r_last + 1)
    for r in range(ny_s - 1):
        _edge(r * nx_s, (r + 1) * nx_s)
        _edge(n_top + r * nx_s, n_top + (r + 1) * nx_s)
        c_last = r * nx_s + (nx_s - 1)
        _edge(c_last, c_last + nx_s)
        _edge(n_top + c_last, n_top + c_last + nx_s)
    for corner in (0, nx_s - 1, (ny_s - 1) * nx_s, ny_s * nx_s - 1):
        _edge(corner, n_top + corner)

    return {
        "id": pid,
        "name": name,
        "color": color,
        "tri_count": len(faces) // 3,
        "bounds": {
            "min": [round(float(xs_sub.min()), 2), round(float(ys_sub.min()), 2), round(float(z_base), 2)],
            "max": [round(float(xs_sub.max()), 2), round(float(ys_sub.max()), 2), round(float(z_sub.max()), 2)],
        },
        "vertices": verts,
        "faces": faces,
        "crease_edges": creases,
    }


def _decimated_surface_parts(
    xs: np.ndarray,
    ys: np.ndarray,
    z_grid: np.ndarray,
    seam_mask: np.ndarray,
) -> List[Dict[str, Any]]:
    """Constrói duas chapas metálicas sólidas fechadas apoiadas em Z=0 para renderização CAD/WebGL."""
    ny, nx = z_grid.shape
    sx = max(1, nx // 46)
    sy = max(1, ny // 32)
    xs_d = xs[::sx]
    ys_d = ys[::sy]
    zd = z_grid[::sy, ::sx]
    md = seam_mask[::sy, ::sx]
    ny_d, nx_d = zd.shape

    # Base das placas apoiada na mesa (Z=0.0 se placas estão acima da mesa, ou min_z - 3 mm se negativo)
    z_min_top = float(zd.min())
    z_base = 0.0 if z_min_top > 0.2 else round(z_min_top - 3.0, 2)

    seam_cols = np.where(np.any(md, axis=0))[0]
    split_col = int(np.median(seam_cols)) if len(seam_cols) > 0 else nx_d // 2
    split_col = max(2, min(nx_d - 3, split_col))

    parts: List[Dict[str, Any]] = []
    p1 = _build_solid_slab_part(
        "placa_1_prof",
        "Placa Metálica A (Laser)",
        xs_d[: split_col + 1],
        ys_d,
        zd[:, : split_col + 1],
        z_base,
        [172, 184, 198],
    )
    p2 = _build_solid_slab_part(
        "placa_2_prof",
        "Placa Metálica B (Laser)",
        xs_d[split_col:],
        ys_d,
        zd[:, split_col:],
        z_base,
        [136, 154, 176],
    )
    if p1:
        parts.append(p1)
    if p2:
        parts.append(p2)
    return parts


def detect_profilometer_seams(
    points_xyz: np.ndarray,
    *,
    min_depth_mm: float = 0.6,
    min_length_mm: float = 15.0,
    num_points: int = 60,
    marker_size_mm: float = 50.0,
    origin_anchor: str = "c0",
    title: str = "Perfilômetro Laser 3D",
) -> Dict[str, Any]:
    """Detecta fendas em nuvem de pontos 3D e devolve cena + `CandidateSeam` no frame {M}."""
    pts = np.asarray(points_xyz, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] < 3 or len(pts) < 40:
        raise ValueError("Nuvem de pontos do perfilômetro deve ter formato Nx3 com >= 40 pontos.")

    z_grid, xs, ys, xmin, ymin, step_mm = _grid_point_cloud(pts, grid_step_mm=2.0)
    ny, nx = z_grid.shape

    # Estima o envelope superior das chapas fechando sulcos de até ~14 mm
    k_cells = max(5, int(round(14.0 / max(step_mm, 0.5))) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_cells, k_cells))
    surface_z = cv2.morphologyEx(z_grid.astype(np.float32), cv2.MORPH_CLOSE, kernel).astype(np.float64)
    depth = surface_z - z_grid

    mask = (depth >= float(min_depth_mm)).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8), iterations=1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8), iterations=1)

    # Gradiente da superfície das chapas para calcular normal local (nx, ny, nz > 0)
    dx_mm = float(xs[1] - xs[0]) if nx > 1 else 1.0
    dy_mm = float(ys[1] - ys[0]) if ny > 1 else 1.0
    dz_dy, dz_dx = np.gradient(surface_z, dy_mm, dx_mm)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    candidate_seams: List[Dict[str, Any]] = []

    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area < 6:
            continue
        x0, y0, bw, bh = (
            int(stats[lbl, cv2.CC_STAT_LEFT]),
            int(stats[lbl, cv2.CC_STAT_TOP]),
            int(stats[lbl, cv2.CC_STAT_WIDTH]),
            int(stats[lbl, cv2.CC_STAT_HEIGHT]),
        )
        sub_mask = (labels[y0 : y0 + bh, x0 : x0 + bw] == lbl)
        skel = skeletonize(sub_mask)
        chain_idx, is_closed = _trace_skeleton_chain(skel)
        if len(chain_idx) < 5:
            continue

        pts_2d = np.array(
            [[xmin + (cx + x0) * dx_mm, ymin + (cy + y0) * dy_mm] for cx, cy in chain_idx],
            dtype=np.float64,
        )
        pts_smooth_2d = _smooth_bspline_2d(pts_2d, is_closed, num_points)

        # Amostra a cota Z real da superfície das placas + normal ao longo da trajetória suavizada
        pts_3d: List[Tuple[float, float, float]] = []
        normals_raw: List[List[float]] = []
        for xm, ym in pts_smooth_2d:
            ci = int(np.clip(round((xm - xmin) / dx_mm), 0, nx - 1))
            ri = int(np.clip(round((ym - ymin) / dy_mm), 0, ny - 1))
            # Cota da junta: topo da chapa (surface_z) - 0.35 mm para manter bico na boca da fenda
            zm = float(surface_z[ri, ci]) - 0.35
            pts_3d.append((float(xm), float(ym), zm))
            nv = np.array([-float(dz_dx[ri, ci]), -float(dz_dy[ri, ci]), 1.0], dtype=np.float64)
            nv /= max(float(np.linalg.norm(nv)), 1e-9)
            normals_raw.append([round(float(nv[0]), 4), round(float(nv[1]), 4), round(float(nv[2]), 4)])

        simp = _rdp_3d(pts_3d, 0.3)
        if is_closed and len(simp) >= 3 and math.dist(simp[0], simp[-1]) > 0.5:
            simp.append(simp[0])
        length = _polyline_length_3d(simp)
        if length < float(min_length_mm):
            continue

        # Reamostra normais nos pontos simplificados por proximidade
        pts_arr = np.asarray(pts_3d, dtype=np.float64)
        simp_normals: List[List[float]] = []
        for sp in simp:
            d2 = np.sum((pts_arr - np.asarray(sp)) ** 2, axis=1)
            simp_normals.append(normals_raw[int(np.argmin(d2))])

        idx = len(candidate_seams) + 1
        candidate_seams.append({
            "id": f"prof_seam_{idx}",
            "label": f"Fenda {idx} · Laser 3D ({'Fechada' if is_closed else 'Aberta'})",
            "source": "profilometer_3d",
            "parts": ["placa_1_prof", "placa_2_prof"],
            "part_names": ["Placa A", "Placa B"],
            "seam_type": "profilometer_groove",
            "points_local": [[round(v, 2) for v in p] for p in simp],
            "normals_local": simp_normals,
            "length_mm": round(length, 2),
            "closed": bool(is_closed),
            "accessible_top": True,
            "confidence": 0.97,
        })

    parts = _decimated_surface_parts(xs, ys, z_grid, mask > 0)
    zmin_part = min((p["bounds"]["min"][2] for p in parts), default=float(z_grid.min()))
    zmax = float(z_grid.max())
    xmax, ymax = float(xs.max()), float(ys.max())
    corners_local = fiducial.marker_object_corners_mm(marker_size_mm, origin_anchor)[:, :2].tolist()

    return {
        "scene": {
            "source": "profilometer_3d",
            "title": title,
            "frame_ref": "fiducial_aruco",
            "calibration": f"Perfilômetro 3D · Origem ArUco ({origin_anchor.upper()}, 0,0,0)",
            "aruco_detected": True,
            "fiducial": {
                "detected": True,
                "marker_id": 0,
                "dictionary": "DICT_4X4_50",
                "marker_size_mm": float(marker_size_mm),
                "origin_mode": "fiducial",
                "origin_anchor": str(origin_anchor),
                "corners_local": [[round(float(x), 2), round(float(y), 2)] for x, y in corners_local],
                "approximate_intrinsics": False,
            },
            "parts": parts,
            "bounds": {
                "min": [round(xmin, 2), round(ymin, 2), round(zmin_part, 2)],
                "max": [round(xmax, 2), round(ymax, 2), round(zmax, 2)],
                "size": [round(xmax - xmin, 2), round(ymax - ymin, 2), round(max(0.1, zmax - zmin_part), 2)],
            },
            "stats": {
                "point_count": int(len(pts)),
                "grid_shape": [int(ny), int(nx)],
                "max_groove_depth_mm": round(float(depth.max()), 2),
                "z_range_mm": [round(zmin_part, 2), round(zmax, 2)],
            },
        },
        "candidate_seams": candidate_seams,
    }
