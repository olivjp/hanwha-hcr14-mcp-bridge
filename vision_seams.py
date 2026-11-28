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


def _detect_aruco_homography(
    gray: np.ndarray, aruco_size_mm: float
) -> Tuple[Optional[np.ndarray], Optional[np.ndarray], str]:
    """Tenta calibrar via ArUco DICT_4X4_50 ou DICT_6X6_250 e retorna (H_px_to_mm, corners, msg)."""
    h, w = gray.shape[:2]
    for dict_id, dict_name in (
        (cv2.aruco.DICT_4X4_50, "DICT_4X4_50"),
        (cv2.aruco.DICT_6X6_250, "DICT_6X6_250"),
    ):
        dictionary = cv2.aruco.getPredefinedDictionary(dict_id)
        params = cv2.aruco.DetectorParameters()
        params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
        detector = cv2.aruco.ArucoDetector(dictionary, params)
        corners, ids, _ = detector.detectMarkers(gray)
        if ids is None or len(ids) == 0:
            continue

        pts_px = corners[0][0].astype(np.float64)
        # Escala métrica em px/mm a partir das 4 arestas do marcador para centralizar na mesa
        edge_px = [
            float(np.linalg.norm(pts_px[1] - pts_px[0])),
            float(np.linalg.norm(pts_px[2] - pts_px[1])),
            float(np.linalg.norm(pts_px[3] - pts_px[2])),
            float(np.linalg.norm(pts_px[0] - pts_px[3])),
        ]
        px_per_mm = (sum(edge_px) / 4.0) / max(aruco_size_mm, 1e-6)
        # Mapeia os 4 cantos para coordenadas métricas relativas ao centro da imagem (+Y para cima)
        cx_px, cy_px = w * 0.5, h * 0.5
        # Alinha os eixos da mesa ao marcador usando o vetor P0->P1 como direção base +X
        vx = pts_px[1] - pts_px[0]
        ux = vx / max(float(np.linalg.norm(vx)), 1e-9)
        uy = np.array([-ux[1], ux[0]], dtype=np.float64)  # sentido horário na imagem -> -Y no plano cartesiano
        # Define P0 em coordenadas métricas estimadas e garante distância exata aruco_size_mm entre cantos
        p0_mm = np.array([(pts_px[0][0] - cx_px) / px_per_mm, (cy_px - pts_px[0][1]) / px_per_mm])
        # Converte vetores da imagem para plano cartesiano (+Y cima)
        ax_x = np.array([ux[0], -ux[1]], dtype=np.float64)
        ax_y = np.array([-ax_x[1], ax_x[0]], dtype=np.float64)  # rot +90° (CCW no plano -> para baixo na imagem é -ax_y)
        L = float(aruco_size_mm)
        pts_mm = np.array([
            p0_mm,
            p0_mm + L * ax_x,
            p0_mm + L * ax_x - L * ax_y,
            p0_mm - L * ax_y,
        ], dtype=np.float64)
        H, _ = cv2.findHomography(pts_px.astype(np.float32), pts_mm.astype(np.float32))
        if H is not None:
            return H.astype(np.float64), pts_px, f"ArUco {dict_name} calibrado ({px_per_mm:.2f} px/mm)"
    return None, None, "Sem ArUco (escala manual)"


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
) -> Dict[str, Any]:
    """Detecta múltiplas juntas numa foto da bancada e devolve cena + `CandidateSeam`."""
    raw_arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(raw_arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Não foi possível decodificar a imagem (use PNG ou JPG).")

    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    H_px_to_mm, aruco_corners, calib_label = _detect_aruco_homography(gray, float(aruco_size_mm))
    if H_px_to_mm is None:
        w_mm = max(40.0, float(fallback_width_mm))
        px_per_mm = w / w_mm
        H_px_to_mm = np.array([
            [1.0 / px_per_mm, 0.0, -0.5 * w / px_per_mm],
            [0.0, -1.0 / px_per_mm, 0.5 * h / px_per_mm],
            [0.0, 0.0, 1.0],
        ], dtype=np.float64)

    # Calcula limites métricos da foto inteira no plano de trabalho
    img_corners_px = np.array([[0.0, 0.0, 1.0], [w, 0.0, 1.0], [w, h, 1.0], [0.0, h, 1.0]], dtype=np.float64).T
    corners_mm_h = H_px_to_mm @ img_corners_px
    corners_mm = (corners_mm_h[:2] / corners_mm_h[2]).T
    xmin, ymin = float(corners_mm[:, 0].min()), float(corners_mm[:, 1].min())
    xmax, ymax = float(corners_mm[:, 0].max()), float(corners_mm[:, 1].max())

    # Segmentação clássica multi-componente com máscara sobre ArUco e bordas
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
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

    if aruco_corners is not None:
        pad = max(38, int(round(max(w, h) * 0.045)))
        ax0 = max(0, int(math.floor(float(aruco_corners[:, 0].min()))) - pad)
        ax1 = min(w, int(math.ceil(float(aruco_corners[:, 0].max()))) + pad)
        ay0 = max(0, int(math.floor(float(aruco_corners[:, 1].min()))) - pad)
        ay1 = min(h, int(math.ceil(float(aruco_corners[:, 1].max()))) + pad)
        clean[ay0:ay1, ax0:ax1] = 0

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

    plate_part = {
        "id": "bancada_visao",
        "name": "Foto da Bancada",
        "color": CAD_PALETTE[1],
        "tri_count": 2,
        "bounds": {"min": [round(xmin, 2), round(ymin, 2), -2.0], "max": [round(xmax, 2), round(ymax, 2), 0.0]},
        "vertices": [
            round(xmin, 2), round(ymin, 2), -2.0,
            round(xmax, 2), round(ymin, 2), -2.0,
            round(xmax, 2), round(ymax, 2), -2.0,
            round(xmin, 2), round(ymax, 2), -2.0,
            round(xmin, 2), round(ymin, 2), 0.0,
            round(xmax, 2), round(ymin, 2), 0.0,
            round(xmax, 2), round(ymax, 2), 0.0,
            round(xmin, 2), round(ymax, 2), 0.0,
        ],
        "faces": [0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7],
        "crease_edges": [],
    }

    return {
        "scene": {
            "source": "vision_image",
            "calibration": calib_label,
            "aruco_detected": aruco_corners is not None,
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
