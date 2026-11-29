"""Módulo unificado de Visão Computacional -> Juntas Candidatas (`CandidateSeam`) para o HCR-14.

Converte uma foto da bancada (Baumer VAX-32C ou arquivo local PNG/JPG):
1. Detecta marcador ArUco (DICT_4X4_50 ou DICT_6X6_250) para calibração métrica automática
   px -> mm no plano de trabalho (ou aplica escala manual pela largura da mesa como fallback);
2. Segmenta todas as juntas/fendas visíveis (esqueletização Zhang-Suen + rastreamento de ramo
   principal aberto por Diâmetro Geodésico ou laço fechado + B-Spline C² + RDP);
3. Emite `CandidateSeam` no mesmo esquema canônico de `cad_seams.py`, permitindo selecionar,
   inverter, otimizar ordem e executar no Motion Studio idêntico ao CAD.
"""
from __future__ import annotations

import base64
import math
from collections import deque
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from scipy.interpolate import splprep, splev
from skimage.morphology import skeletonize

from cad_seams import CAD_PALETTE, _polyline_length_3d, _rdp_3d
import fiducial


def build_demo_vision_image() -> Tuple[bytes, Dict[str, Any]]:
    """Gera imagem sintética realista da bancada (360 × 240 mm) com ArUco + 3 fendas."""
    w_px, h_px = 960, 640
    w_mm, h_mm = 360.0, 240.0
    px_per_mm = w_px / w_mm  # 2.6667 px/mm

    # Chapa metálica escovada com leve gradiente de iluminação
    x_grid = np.linspace(-1.0, 1.0, w_px, dtype=np.float32)
    y_grid = np.linspace(-1.0, 1.0, h_px, dtype=np.float32)
    xx, yy = np.meshgrid(x_grid, y_grid)
    bg = 198.0 - 16.0 * (xx * xx + 0.7 * yy * yy) + 6.0 * np.sin(yy * 60.0) * 0.25
    rng = np.random.default_rng(42)
    noise = rng.normal(0.0, 2.2, size=(h_px, w_px)).astype(np.float32)
    gray = np.clip(bg + noise, 0, 255).astype(np.uint8)
    img = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)

    # Moldura sutil da chapa metálica (fora da zona de detecção)
    cv2.rectangle(img, (8, 8), (w_px - 9, h_px - 9), (168, 172, 178), 2)

    # Marcador ArUco ID=0 (50 mm) no canto superior esquerdo dentro de moldura branca
    aruco_mm = 50.0
    aruco_px = int(round(aruco_mm * px_per_mm))
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    marker = cv2.aruco.generateImageMarker(dictionary, 0, aruco_px)
    mx, my = 44, 44
    pad = 12
    cv2.rectangle(img, (mx - pad, my - pad), (mx + aruco_px + pad, my + aruco_px + pad), (242, 244, 246), -1)
    img[my : my + aruco_px, mx : mx + aruco_px] = cv2.cvtColor(marker, cv2.COLOR_GRAY2BGR)

    # Helper mm -> pixel (origem no centro da bancada)
    def mm_to_px(x_mm: float, y_mm: float) -> Tuple[int, int]:
        px = int(round((x_mm + w_mm * 0.5) * px_per_mm))
        py = int(round((h_mm * 0.5 - y_mm) * px_per_mm))
        return (px, py)

    seam_w = max(7, int(round(3.4 * px_per_mm)))

    # Fenda 1: Junta senoidal em S no quadrante superior direito
    ts = np.linspace(0.0, 1.0, 80)
    pts_s = [mm_to_px(-10.0 + 150.0 * float(t), 48.0 + 22.0 * math.sin(2.0 * math.pi * float(t))) for t in ts]
    cv2.polylines(img, [np.asarray(pts_s, dtype=np.int32)], False, (24, 28, 34), seam_w, lineType=cv2.LINE_AA)

    # Fenda 2: Vedação perimetral retangular fechada à esquerda-inferior
    rect_mm = [(-135.0, -78.0), (-25.0, -78.0), (-25.0, -18.0), (-135.0, -18.0)]
    pts_rect = [mm_to_px(x, y) for x, y in rect_mm]
    cv2.polylines(img, [np.asarray(pts_rect, dtype=np.int32)], True, (22, 26, 32), seam_w, lineType=cv2.LINE_AA)

    # Fenda 3: Junta reta inclinada à direita-inferior
    p_a = mm_to_px(25.0, -68.0)
    p_b = mm_to_px(135.0, -25.0)
    cv2.line(img, p_a, p_b, (24, 28, 34), seam_w, lineType=cv2.LINE_AA)

    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("Falha ao codificar imagem demo de visão.")
    return bytes(buf), {"width_mm": w_mm, "height_mm": h_mm, "aruco_size_mm": aruco_mm}


def build_two_plates_demo_image(
    shift_x_mm: float = 0.0,
    shift_y_mm: float = 0.0,
    rot_deg: float = 0.0,
) -> Tuple[bytes, Dict[str, Any]]:
    """Gera foto sintética realista de duas placas metálicas + ArUco DICT_4X4_50 ID=0 (50 mm).

    Permite deslocar e rotacionar a mesa inteira (placas + ArUco juntos) para provar que a
    fenda extraída no frame {M} (ArUco = 0,0,0) permanece invariante ao movimento da mesa.
    """
    w_px, h_px = 1320, 1620
    w_mm, h_mm = 440.0, 540.0
    px_per_mm = w_px / w_mm

    # Fundo claro/acetinado da bancada para que apenas a fenda escura entre as placas dispare
    rng = np.random.default_rng(7)
    base_gray = 186.0 + rng.normal(0.0, 2.0, size=(h_px, w_px)).astype(np.float32)
    img = cv2.cvtColor(np.clip(base_gray, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)

    # Transformação rígida do conjunto mesa (C0 no canto superior-esquerdo em (-192, +235) mm da foto;
    # mapeado na bancada com placas centradas em (+185, -435) mm relativa ao C0)
    c0_nom = np.array([-192.0 + float(shift_x_mm), 235.0 + float(shift_y_mm)], dtype=np.float64)
    rad = math.radians(float(rot_deg))
    c_r, s_r = math.cos(rad), math.sin(rad)

    def local_to_px_f(xm: float, ym: float) -> Tuple[float, float]:
        xw = c0_nom[0] + xm * c_r - ym * s_r
        yw = c0_nom[1] + xm * s_r + ym * c_r
        px = (xw + w_mm * 0.5) * px_per_mm
        py = (h_mm * 0.5 - yw) * px_per_mm
        return (px, py)

    def local_to_px(xm: float, ym: float) -> Tuple[int, int]:
        px, py = local_to_px_f(xm, ym)
        return (int(round(px)), int(round(py)))

    def poly_local(pts_m: List[Tuple[float, float]]) -> np.ndarray:
        return np.asarray([local_to_px(x, y) for x, y in pts_m], dtype=np.int32)

    # Plaqueta branca 70x70 mm centrada em torno do ArUco 50x50 mm (C0=(0,0), C2=(50,-50))
    cv2.fillConvexPoly(img, poly_local([(-10, 10), (60, 10), (60, -60), (-10, -60)]), (246, 248, 250))

    # Warp subpixel do marcador ArUco DICT_4X4_50 ID=0 (50x50 mm) em C0=(0,0)..C2=(50,-50)
    aruco_mm = 50.0
    m_res = 360
    dic = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    marker_img = cv2.cvtColor(cv2.aruco.generateImageMarker(dic, 0, m_res), cv2.COLOR_GRAY2BGR)
    src_m = np.array([[0, 0], [m_res - 1, 0], [m_res - 1, m_res - 1], [0, m_res - 1]], dtype=np.float32)
    dst_m = np.array([
        local_to_px_f(0.0, 0.0),
        local_to_px_f(aruco_mm, 0.0),
        local_to_px_f(aruco_mm, -aruco_mm),
        local_to_px_f(0.0, -aruco_mm),
    ], dtype=np.float32)
    M_warp = cv2.getPerspectiveTransform(src_m, dst_m)
    warped = cv2.warpPerspective(marker_img, M_warp, (w_px, h_px), flags=cv2.INTER_NEAREST)
    mask_m = np.zeros((h_px, w_px), dtype=np.uint8)
    cv2.fillConvexPoly(mask_m, np.round(dst_m).astype(np.int32), 255)
    img[mask_m > 0] = warped[mask_m > 0]

    # Duas placas metálicas no frame {M} (X > 0, Y < 0; centradas em (+185, -435) sobre o centro da bancada)
    ts = np.linspace(0.0, 1.0, 40)
    seam_pts = [(185.0 + 4.0 * math.sin(math.pi * float(t)), -381.0 - 108.0 * float(t)) for t in ts]
    half_gap = 1.9
    left_edge = [(x - half_gap, y) for x, y in seam_pts]
    right_edge = [(x + half_gap, y) for x, y in seam_pts]

    plate1 = [(102.0, -381.0), *left_edge, (102.0, -489.0)]
    plate2 = [*right_edge, (268.0, -489.0), (268.0, -381.0)]
    cv2.fillPoly(img, [poly_local(plate1)], (196, 202, 210))
    cv2.fillPoly(img, [poly_local(plate2)], (192, 198, 206))
    cv2.polylines(img, [poly_local(seam_pts)], False, (18, 22, 26), max(7, int(round(3.4 * px_per_mm))), lineType=cv2.LINE_AA)

    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("Falha ao codificar imagem demo de 2 placas.")
    return bytes(buf), {
        "width_mm": w_mm,
        "height_mm": h_mm,
        "aruco_size_mm": aruco_mm,
        "expected_seam_x_mm": 185.0,
        "shift": {"dx": shift_x_mm, "dy": shift_y_mm, "drz": rot_deg},
    }


def _detect_aruco_homography(
    gray: np.ndarray,
    aruco_size_mm: float,
    *,
    origin_mode: str = "fiducial",
    marker_id: int = 0,
    dictionary: str = "auto",
    origin_anchor: str = "c0",
) -> Tuple[Optional[np.ndarray], Optional[np.ndarray], Optional[Dict[int, Dict[str, Any]]], Optional[int], str]:
    """Detecta ArUco e devolve (H_px_to_mm, target_corners_px, all_markers, used_id, msg)."""
    h, w = gray.shape[:2]
    markers = fiducial.detect_fiducial_markers(gray, dictionary=dictionary)
    if not markers:
        return None, None, None, None, "Sem ArUco (escala manual)"

    used_id = marker_id if marker_id in markers else next(iter(markers.keys()))
    info = markers[used_id]
    pts_px = info["corners_px"]
    dict_name = info["dictionary"]

    if str(origin_mode).lower() == "image_center":
        edge_px = [
            float(np.linalg.norm(pts_px[1] - pts_px[0])),
            float(np.linalg.norm(pts_px[2] - pts_px[1])),
            float(np.linalg.norm(pts_px[3] - pts_px[2])),
            float(np.linalg.norm(pts_px[0] - pts_px[3])),
        ]
        px_per_mm = (sum(edge_px) / 4.0) / max(aruco_size_mm, 1e-6)
        cx_px, cy_px = w * 0.5, h * 0.5
        vx = pts_px[1] - pts_px[0]
        ux = vx / max(float(np.linalg.norm(vx)), 1e-9)
        p0_mm = np.array([(pts_px[0][0] - cx_px) / px_per_mm, (cy_px - pts_px[0][1]) / px_per_mm])
        ax_x = np.array([ux[0], -ux[1]], dtype=np.float64)
        ax_y = np.array([-ax_x[1], ax_x[0]], dtype=np.float64)
        L = float(aruco_size_mm)
        pts_mm = np.array([
            p0_mm,
            p0_mm + L * ax_x,
            p0_mm + L * ax_x - L * ax_y,
            p0_mm - L * ax_y,
        ], dtype=np.float64)
        H, _ = cv2.findHomography(pts_px.astype(np.float32), pts_mm.astype(np.float32))
        if H is None:
            return None, None, markers, used_id, "Sem ArUco (escala manual)"
        return (
            H.astype(np.float64),
            pts_px,
            markers,
            used_id,
            f"ArUco {dict_name} ID={used_id} ({px_per_mm:.2f} px/mm · centro foto)",
        )

    H, reproj_err_mm, px_per_mm, _ = fiducial.compute_fiducial_homography(
        pts_px, marker_size_mm=aruco_size_mm, origin_anchor=origin_anchor
    )
    anc_lbl = "C0" if str(origin_anchor).lower() == "c0" else "Centro"
    msg = f"ArUco {dict_name} ID={used_id} · Origem {anc_lbl} (0,0,0) · {px_per_mm:.2f} px/mm"
    if reproj_err_mm > 0.5:
        msg += f" · err {reproj_err_mm:.2f} mm"
    return H, pts_px, markers, used_id, msg


def _trace_skeleton_chain(skel_bool: np.ndarray) -> Tuple[List[Tuple[float, float]], bool]:
    """Rastreia cadeia principal de um componente esqueletizado (suporta ramo aberto e laço fechado)."""
    ys, xs = np.where(skel_bool)
    n = len(xs)
    if n < 6:
        return [], False

    pts = np.column_stack((xs, ys)).astype(np.int32)
    coord_id = {(int(x), int(y)): i for i, (x, y) in enumerate(pts)}
    offsets = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1)]
    adj: List[List[int]] = [[] for _ in range(n)]
    for i, (x, y) in enumerate(pts):
        ix, iy = int(x), int(y)
        for dx, dy in offsets:
            vid = coord_id.get((ix + dx, iy + dy))
            if vid is not None:
                adj[i].append(vid)

    # Detecta extremidades (grau 1) para decidir entre cadeia aberta e laço fechado
    endpoints = [i for i in range(n) if len(adj[i]) == 1]

    if len(endpoints) >= 2:
        def bfs_farthest(src: int) -> Tuple[int, Dict[int, int]]:
            parent = {src: -1}
            q = deque([src])
            last = src
            while q:
                u = q.popleft()
                last = u
                for v in adj[u]:
                    if v not in parent:
                        parent[v] = u
                        q.append(v)
            return last, parent

        p_a, _ = bfs_farthest(0)
        p_b, parents = bfs_farthest(p_a)
        chain_ids: List[int] = []
        cur = p_b
        while cur != -1:
            chain_ids.append(cur)
            cur = parents[cur]
        chain = [(float(pts[i, 0]), float(pts[i, 1])) for i in chain_ids]
        if chain[-1] < chain[0]:
            chain.reverse()
        return chain, False

    # Laço fechado: caminhada gulosa priorizando 4-conectados e fechando no início
    start = int(np.lexsort((pts[:, 1], pts[:, 0]))[0])
    visited = {start}
    order = [start]
    cur = start
    while True:
        nxt = None
        for v in adj[cur]:
            if v not in visited:
                nxt = v
                break
        if nxt is None:
            break
        visited.add(nxt)
        order.append(nxt)
        cur = nxt
    chain = [(float(pts[i, 0]), float(pts[i, 1])) for i in order]
    if len(chain) >= 3 and start in adj[order[-1]]:
        chain.append(chain[0])
        return chain, True
    return chain, False


def _smooth_bspline_2d(pts_mm: np.ndarray, closed: bool, num_points: int) -> np.ndarray:
    if len(pts_mm) < 6:
        return pts_mm
    try:
        arr = pts_mm[:-1] if closed and np.linalg.norm(pts_mm[0] - pts_mm[-1]) < 0.5 else pts_mm
        if len(arr) < 5:
            return pts_mm
        s_fac = len(arr) * (0.35 ** 2)
        tck, _ = splprep([arr[:, 0], arr[:, 1]], s=s_fac, k=3, per=1 if closed else 0)
        u_eval = np.linspace(0.0, 1.0, max(16, min(num_points, len(arr))))
        xs, ys = splev(u_eval, tck)
        out = np.column_stack((xs, ys))
        if closed:
            out[-1] = out[0]
        return out
    except Exception:
        return pts_mm


def detect_vision_seams(
    image_bytes: bytes,
    *,
    aruco_size_mm: float = 50.0,
    fallback_width_mm: float = 300.0,
    min_length_mm: float = 15.0,
    threshold_c: float = 8.0,
    num_points: int = 60,
    origin_mode: str = "fiducial",
    marker_id: int = 0,
    dictionary: str = "auto",
    origin_anchor: str = "c0",
    intrinsics: Optional[Dict[str, Any]] = None,
    enhance_metal: bool = True,
    fixed_marker_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Detecta múltiplas juntas numa foto da bancada e devolve cena + `CandidateSeam`."""
    raw_arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(raw_arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Não foi possível decodificar a imagem (use PNG ou JPG).")

    undistorted = False
    if intrinsics:
        img, undistorted = fiducial.undistort_if_calibrated(img, intrinsics)

    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    H_px_to_mm, aruco_corners, all_markers, used_id, calib_label = _detect_aruco_homography(
        gray,
        float(aruco_size_mm),
        origin_mode=origin_mode,
        marker_id=int(marker_id),
        dictionary=dictionary,
        origin_anchor=origin_anchor,
    )
    if H_px_to_mm is None:
        w_mm = max(40.0, float(fallback_width_mm))
        px_per_mm = w / w_mm
        H_px_to_mm = np.array([
            [1.0 / px_per_mm, 0.0, -0.5 * w / px_per_mm],
            [0.0, -1.0 / px_per_mm, 0.5 * h / px_per_mm],
            [0.0, 0.0, 1.0],
        ], dtype=np.float64)
        fiducial_info: Dict[str, Any] = {
            "detected": False,
            "origin_mode": str(origin_mode),
            "origin_anchor": str(origin_anchor),
            "marker_id": int(marker_id),
            "marker_size_mm": float(aruco_size_mm),
            "undistorted": undistorted,
        }
    else:
        pose6d = fiducial.estimate_marker_pose_6d(
            aruco_corners,
            gray.shape,
            marker_size_mm=float(aruco_size_mm),
            origin_anchor=origin_anchor,
            intrinsics=intrinsics,
        )
        m_meta = (all_markers or {}).get(used_id, {})
        corners_h = H_px_to_mm @ np.column_stack((aruco_corners, np.ones(4, dtype=np.float64))).T
        corners_loc = (corners_h[:2] / corners_h[2]).T
        edge_px = [
            float(np.linalg.norm(aruco_corners[1] - aruco_corners[0])),
            float(np.linalg.norm(aruco_corners[2] - aruco_corners[1])),
            float(np.linalg.norm(aruco_corners[3] - aruco_corners[2])),
            float(np.linalg.norm(aruco_corners[0] - aruco_corners[3])),
        ]
        fiducial_info = {
            "detected": True,
            "marker_id": int(used_id) if used_id is not None else int(marker_id),
            "dictionary": m_meta.get("dictionary", "DICT_4X4_50"),
            "marker_size_mm": float(aruco_size_mm),
            "origin_mode": str(origin_mode),
            "origin_anchor": str(origin_anchor),
            "px_per_mm": round((sum(edge_px) / 4.0) / max(float(aruco_size_mm), 1e-6), 3),
            "corners_local": [[round(float(x), 2), round(float(y), 2)] for x, y in corners_loc],
            "pose_sensor": pose6d["pose_sensor"],
            "T_sensor_marker": pose6d["T_sensor_marker"].tolist(),
            "reproj_err_px": pose6d["reproj_err_px"],
            "approximate_intrinsics": pose6d["approximate_intrinsics"],
            "undistorted": undistorted,
        }
        if fixed_marker_id is not None and all_markers and int(fixed_marker_id) in all_markers:
            fx_corners = all_markers[int(fixed_marker_id)]["corners_px"]
            fx_pose = fiducial.estimate_marker_pose_6d(
                fx_corners,
                gray.shape,
                marker_size_mm=float(aruco_size_mm),
                origin_anchor=origin_anchor,
                intrinsics=intrinsics,
            )
            fiducial_info["fixed_marker_id"] = int(fixed_marker_id)
            fiducial_info["T_sensor_fixed_marker"] = fx_pose["T_sensor_marker"].tolist()

    # Calcula cantos reais da imagem no plano local {M} (TL, TR, BR, BL)
    img_corners_px = np.array([[0.0, 0.0, 1.0], [w, 0.0, 1.0], [w, h, 1.0], [0.0, h, 1.0]], dtype=np.float64).T
    corners_mm_h = H_px_to_mm @ img_corners_px
    corners_mm = (corners_mm_h[:2] / corners_mm_h[2]).T
    xmin, ymin = float(corners_mm[:, 0].min()), float(corners_mm[:, 1].min())
    xmax, ymax = float(corners_mm[:, 0].max()), float(corners_mm[:, 1].max())
    plate_quad_local = {
        "tl": [round(float(corners_mm[0, 0]), 2), round(float(corners_mm[0, 1]), 2)],
        "tr": [round(float(corners_mm[1, 0]), 2), round(float(corners_mm[1, 1]), 2)],
        "br": [round(float(corners_mm[2, 0]), 2), round(float(corners_mm[2, 1]), 2)],
        "bl": [round(float(corners_mm[3, 0]), 2), round(float(corners_mm[3, 1]), 2)],
    }

    # Segmentação clássica multi-componente com realce opcional para chapas metálicas + máscara do ArUco
    proc_gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray) if enhance_metal else gray
    blur = cv2.GaussianBlur(proc_gray, (5, 5), 0)
    block = max(15, int(min(h, w) * 0.045) | 1)
    thresh = cv2.adaptiveThreshold(
        blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, block, float(threshold_c)
    )
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    clean = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel, iterations=2)
    clean = cv2.morphologyEx(clean, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8), iterations=1)

    margin = max(12, int(min(h, w) * 0.02))
    clean[:margin, :] = 0
    clean[h - margin :, :] = 0
    clean[:, :margin] = 0
    clean[:, w - margin :] = 0

    if all_markers:
        for m_data in all_markers.values():
            mc = np.asarray(m_data["corners_px"], dtype=np.float64)
            center = np.mean(mc, axis=0)
            max_edge = max(
                float(np.linalg.norm(mc[1] - mc[0])),
                float(np.linalg.norm(mc[2] - mc[1])),
                float(np.linalg.norm(mc[3] - mc[2])),
                float(np.linalg.norm(mc[0] - mc[3])),
            )
            scale_pad = 1.0 + max(0.45, 76.0 / max(max_edge, 1.0))
            poly_exp = center + (mc - center) * scale_pad
            cv2.fillConvexPoly(clean, np.round(poly_exp).astype(np.int32), 0)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(clean)
    candidate_seams: List[Dict[str, Any]] = []

    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area < 80:
            continue
        x0, y0, bw, bh = (
            int(stats[lbl, cv2.CC_STAT_LEFT]),
            int(stats[lbl, cv2.CC_STAT_TOP]),
            int(stats[lbl, cv2.CC_STAT_WIDTH]),
            int(stats[lbl, cv2.CC_STAT_HEIGHT]),
        )
        sub_mask = (labels[y0 : y0 + bh, x0 : x0 + bw] == lbl)
        sub_gray = gray[y0 : y0 + bh, x0 : x0 + bw]
        bg_vals = sub_gray[~sub_mask]
        if len(bg_vals) > 0 and (float(np.median(bg_vals)) - float(np.mean(sub_gray[sub_mask]))) < 20.0:
            continue
        skel = skeletonize(sub_mask)
        chain_px, is_closed = _trace_skeleton_chain(skel)
        if len(chain_px) < 6:
            continue

        pts_px = np.asarray([[px + x0, py + y0, 1.0] for px, py in chain_px], dtype=np.float64).T
        pts_mm_h = H_px_to_mm @ pts_px
        pts_mm = (pts_mm_h[:2] / pts_mm_h[2]).T

        pts_smooth = _smooth_bspline_2d(pts_mm, is_closed, num_points)
        pts_3d = [(float(p[0]), float(p[1]), 0.0) for p in pts_smooth]
        simp = _rdp_3d(pts_3d, 0.3)
        if is_closed and len(simp) >= 3 and math.dist(simp[0], simp[-1]) > 0.5:
            simp.append(simp[0])
        length = _polyline_length_3d(simp)
        if length < float(min_length_mm):
            continue

        idx = len(candidate_seams) + 1
        candidate_seams.append({
            "id": f"vis_seam_{idx}",
            "label": f"Fenda {idx} · Visão ({'Fechada' if is_closed else 'Aberta'})",
            "source": "vision_image",
            "parts": ["bancada_visao"],
            "part_names": ["Bancada (Câmera)"],
            "seam_type": "vision_contour",
            "points_local": [[round(v, 2) for v in p] for p in simp],
            "normals_local": [[0.0, 0.0, 1.0]] * len(simp),
            "length_mm": round(length, 2),
            "closed": bool(is_closed),
            "accessible_top": True,
            "confidence": 0.95 if aruco_corners is not None else 0.8,
        })

    candidate_seams.sort(key=lambda c: (c["points_local"][0][0], c["points_local"][0][1], -c["length_mm"]))
    for i, c in enumerate(candidate_seams):
        c["id"] = f"vis_seam_{i + 1}"
        c["label"] = f"Fenda {i + 1} · Visão ({'Fechada' if c['closed'] else 'Aberta'})"

    # Preview JPEG redimensionado (até 1024 px) para texturização no viewport WebGL
    preview = img
    if w > 1024:
        sc = 1024.0 / w
        preview = cv2.resize(img, (1024, max(1, int(round(h * sc)))), interpolation=cv2.INTER_AREA)
    ok_enc, jpg_buf = cv2.imencode(".jpg", preview, [int(cv2.IMWRITE_JPEG_QUALITY), 86])
    data_url = "data:image/jpeg;base64," + base64.b64encode(bytes(jpg_buf)).decode("ascii") if ok_enc else ""

    bl = plate_quad_local["bl"]
    br = plate_quad_local["br"]
    tr = plate_quad_local["tr"]
    tl = plate_quad_local["tl"]
    plate_part = {
        "id": "bancada_visao",
        "name": "Foto da Bancada",
        "color": CAD_PALETTE[1],
        "tri_count": 2,
        "bounds": {"min": [round(xmin, 2), round(ymin, 2), -2.0], "max": [round(xmax, 2), round(ymax, 2), 0.0]},
        "vertices": [
            bl[0], bl[1], -2.0,
            br[0], br[1], -2.0,
            tr[0], tr[1], -2.0,
            tl[0], tl[1], -2.0,
            bl[0], bl[1], 0.0,
            br[0], br[1], 0.0,
            tr[0], tr[1], 0.0,
            tl[0], tl[1], 0.0,
        ],
        "faces": [0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7],
        "crease_edges": [],
    }

    return {
        "scene": {
            "source": "vision_image",
            "calibration": calib_label,
            "aruco_detected": aruco_corners is not None,
            "fiducial": fiducial_info,
            "plate_quad_local": plate_quad_local,
            "plate_bounds_local": {
                "xmin": round(xmin, 2),
                "xmax": round(xmax, 2),
                "ymin": round(ymin, 2),
                "ymax": round(ymax, 2),
            },
            "image_data_url": data_url,
            "parts": [plate_part],
            "bounds": {
                "min": [round(xmin, 2), round(ymin, 2), -2.0],
                "max": [round(xmax, 2), round(ymax, 2), 0.0],
                "size": [round(xmax - xmin, 2), round(ymax - ymin, 2), 2.0],
            },
        },
        "candidate_seams": candidate_seams,
    }
