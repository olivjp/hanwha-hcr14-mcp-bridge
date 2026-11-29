"""Motor de referencial fiducial ArUco (0,0,0) e registro Mesa -> Base do HCR-14.

Suporta:
- Marcador impresso padrão do projeto: DICT_4X4_50, ID=0, lado 50,0 mm (ajustável);
- Convenção estritamente dextrógira (R in SO(3), det(R) = +1, +Z apontando PARA CIMA da mesa);
- Âncora em C0 (canto superior-esquerdo do marcador na imagem) ou centro geométrico;
- Estimativa 6D via cv2.solvePnP(SOLVEPNP_IPPE_SQUARE) + homografia planar 2D;
- Cadeias de montagem: Eye-in-Hand (punho Makita + câmera), Eye-to-Hand (pórtico fixo),
  Dual-ArUco (ID=0 na mesa + ID=1 fixo no robô) e modo manual 3-pts TCP;
- Trava planar (Rx=Ry=0, Z opcionalmente fixo) e guardrails anti-salto (max_shift_mm, max_tilt_deg).
"""
from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

from geometry import _rotation_matrix_zyx, euler_zyx_from_matrix

SUPPORTED_DICTIONARIES: Dict[str, int] = {
    "DICT_4X4_50": cv2.aruco.DICT_4X4_50,
    "DICT_6X6_250": cv2.aruco.DICT_6X6_250,
}
VALID_MOUNT_MODES = ("eye_in_hand", "eye_to_hand", "dual_aruco", "tcp_3pt")
VALID_ORIGIN_ANCHORS = ("c0", "center")


def default_fiducial_config() -> Dict[str, Any]:
    """Retorna configuração padrão segura do sistema fiducial para o projeto HCR-14."""
    return {
        "mount_mode": "eye_in_hand",
        "dictionary": "DICT_4X4_50",
        "marker_id": 0,
        "fixed_marker_id": 1,
        "marker_size_mm": 50.0,
        "origin_anchor": "c0",
        "planar_lock": True,
        "lock_z": True,
        "table_z_mm": -13.7,
        "max_shift_mm": 250.0,
        "max_tilt_deg": 12.0,
        "sensor_pose": {
            # Offset rígido ^E T_S (TCP Makita -> centro óptico da Baumer VAX-32C.I.NVN)
            # derivado do alinhamento CAD real: Efetuador_n1.STL + efetuador_stl_(2)_(3).STL + Baumer VAX-32C (70x70x120.4 mm)
            "x": -100.0,
            "y": 0.0,
            "z": -62.0,
            "rx": 0.0,
            "ry": 0.0,
            "rz": 0.0,
        },
        "fixed_marker_base_pose": {
            "x": 0.0,
            "y": 0.0,
            "z": 0.0,
            "rx": 0.0,
            "ry": 0.0,
            "rz": 0.0,
        },
        "camera_intrinsics": {
            "fx": None,
            "fy": None,
            "cx": None,
            "cy": None,
            "dist": [0.0, 0.0, 0.0, 0.0, 0.0],
            "calib_path": None,
        },
        "target_plane_name": "Plano ArUco (Auto)",
    }


def merge_fiducial_config(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Mescla configuração parcial com os padrões seguros e valida faixas básicas."""
    cfg = default_fiducial_config()
    if not isinstance(raw, dict):
        return cfg

    if "mount_mode" in raw:
        mm = str(raw["mount_mode"]).strip().lower()
        if mm not in VALID_MOUNT_MODES:
            raise ValueError(f"mount_mode inválido: {mm!r}. Use {VALID_MOUNT_MODES}.")
        cfg["mount_mode"] = mm

    if "dictionary" in raw:
        d = str(raw["dictionary"]).strip().upper()
        if d != "AUTO" and d not in SUPPORTED_DICTIONARIES:
            raise ValueError(f"Dicionário ArUco inválido: {d!r}.")
        cfg["dictionary"] = "auto" if d == "AUTO" else d

    if "marker_id" in raw:
        mid = int(raw["marker_id"])
        if mid < 0 or mid > 999:
            raise ValueError("marker_id deve estar entre 0 e 999.")
        cfg["marker_id"] = mid

    if "fixed_marker_id" in raw:
        fmid = int(raw["fixed_marker_id"])
        if fmid < 0 or fmid > 999:
            raise ValueError("fixed_marker_id deve estar entre 0 e 999.")
        cfg["fixed_marker_id"] = fmid

    if "marker_size_mm" in raw:
        ms = float(raw["marker_size_mm"])
        if not (5.0 <= ms <= 500.0):
            raise ValueError("marker_size_mm deve estar entre 5 e 500 mm.")
        cfg["marker_size_mm"] = round(ms, 3)

    if "origin_anchor" in raw:
        anc = str(raw["origin_anchor"]).strip().lower()
        if anc not in VALID_ORIGIN_ANCHORS:
            raise ValueError(f"origin_anchor inválido: {anc!r}. Use {VALID_ORIGIN_ANCHORS}.")
        cfg["origin_anchor"] = anc

    if "planar_lock" in raw:
        cfg["planar_lock"] = bool(raw["planar_lock"])
    if "lock_z" in raw:
        cfg["lock_z"] = bool(raw["lock_z"])
    if "table_z_mm" in raw:
        tz = float(raw["table_z_mm"])
        if not (-300.0 <= tz <= 800.0):
            raise ValueError("table_z_mm fora da faixa segura (-300..800 mm).")
        cfg["table_z_mm"] = round(tz, 3)

    if "max_shift_mm" in raw:
        ms_lim = float(raw["max_shift_mm"])
        if not (5.0 <= ms_lim <= 2000.0):
            raise ValueError("max_shift_mm deve estar entre 5 e 2000 mm.")
        cfg["max_shift_mm"] = round(ms_lim, 2)

    if "max_tilt_deg" in raw:
        mt = float(raw["max_tilt_deg"])
        if not (0.5 <= mt <= 85.0):
            raise ValueError("max_tilt_deg deve estar entre 0.5 e 85°.")
        cfg["max_tilt_deg"] = round(mt, 2)

    if "target_plane_name" in raw:
        name = str(raw["target_plane_name"] or "").strip()[:48]
        if name:
            cfg["target_plane_name"] = name

    for key in ("sensor_pose", "fixed_marker_base_pose"):
        if isinstance(raw.get(key), dict):
            for ax in ("x", "y", "z", "rx", "ry", "rz"):
                if ax in raw[key] and raw[key][ax] is not None:
                    val = float(raw[key][ax])
                    if not math.isfinite(val):
                        raise ValueError(f"{key}.{ax} deve ser finito.")
                    cfg[key][ax] = round(val, 3)

    if isinstance(raw.get("camera_intrinsics"), dict):
        ci = raw["camera_intrinsics"]
        for ax in ("fx", "fy", "cx", "cy"):
            if ax in ci:
                cfg["camera_intrinsics"][ax] = None if ci[ax] in (None, "") else float(ci[ax])
        if isinstance(ci.get("dist"), (list, tuple)) and len(ci["dist"]) >= 4:
            cfg["camera_intrinsics"]["dist"] = [float(v) for v in ci["dist"][:8]]
        if "calib_path" in ci:
            cfg["camera_intrinsics"]["calib_path"] = None if not ci["calib_path"] else str(ci["calib_path"])

    return cfg


def pose_to_matrix(pose: Dict[str, Any]) -> np.ndarray:
    """Converte dict {x, y, z, rx, ry, rz} (mm, graus Euler ZYX) em matriz SE(3) 4x4."""
    rx = float(pose.get("rx", 0.0))
    ry = float(pose.get("ry", 0.0))
    rz = float(pose.get("rz", 0.0))
    R = np.asarray(_rotation_matrix_zyx(rx, ry, rz), dtype=np.float64)
    T = np.eye(4, dtype=np.float64)
    T[:3, :3] = R
    T[0, 3] = float(pose.get("x", 0.0))
    T[1, 3] = float(pose.get("y", 0.0))
    T[2, 3] = float(pose.get("z", 0.0))
    return T


def matrix_to_pose(T: np.ndarray) -> Dict[str, float]:
    """Converte matriz homogênea 4x4 (com R in SO(3)) em {x, y, z, rx, ry, rz}."""
    arr = np.asarray(T, dtype=np.float64)
    if arr.shape != (4, 4):
        raise ValueError(f"Esperada matriz 4x4, recebida {arr.shape}.")
    R = arr[:3, :3]
    # Reortonormaliza via SVD caso haja erro numérico acumulado e garante det = +1
    U, _, Vt = np.linalg.svd(R)
    R_ortho = U @ Vt
    if np.linalg.det(R_ortho) < 0:
        U[:, -1] *= -1.0
        R_ortho = U @ Vt
    rx, ry, rz = euler_zyx_from_matrix(R_ortho.tolist())
    return {
        "x": round(float(arr[0, 3]), 3),
        "y": round(float(arr[1, 3]), 3),
        "z": round(float(arr[2, 3]), 3),
        "rx": round(float(rx), 3),
        "ry": round(float(ry), 3),
        "rz": round(float(rz), 3),
    }


def resolve_camera_matrix(
    img_shape: Tuple[int, ...],
    intrinsics: Optional[Dict[str, Any]] = None,
) -> Tuple[np.ndarray, np.ndarray, bool]:
    """Retorna (K, dist, approximate) a partir de calib_camera.npz, params explícitos ou pinhole aproximado."""
    h, w = int(img_shape[0]), int(img_shape[1])
    ci = intrinsics or {}

    calib_path = ci.get("calib_path")
    if calib_path:
        p = Path(str(calib_path))
        if p.exists() and p.is_file():
            data = np.load(str(p))
            K = np.asarray(data["K"], dtype=np.float64).reshape(3, 3)
            D = np.asarray(data["D"], dtype=np.float64).reshape(-1)
            return K, D, False

    if ci.get("fx") and ci.get("fy"):
        fx = float(ci["fx"])
        fy = float(ci["fy"])
        cx = float(ci["cx"]) if ci.get("cx") is not None else w * 0.5
        cy = float(ci["cy"]) if ci.get("cy") is not None else h * 0.5
        dist = np.asarray(ci.get("dist") or [0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float64)
        K = np.array([[fx, 0.0, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]], dtype=np.float64)
        return K, dist, False

    f = 0.9 * float(max(w, h))
    K = np.array([[f, 0.0, w * 0.5], [0.0, f, h * 0.5], [0.0, 0.0, 1.0]], dtype=np.float64)
    dist = np.zeros(5, dtype=np.float64)
    return K, dist, True


def undistort_if_calibrated(
    img: np.ndarray,
    intrinsics: Optional[Dict[str, Any]] = None,
) -> Tuple[np.ndarray, bool]:
    """Aplica cv2.undistort apenas quando existem intrínsecos reais calibrados com distorção."""
    K, dist, approx = resolve_camera_matrix(img.shape, intrinsics)
    if approx or not np.any(np.abs(dist) > 1e-8):
        return img, False
    return cv2.undistort(img, K, dist), True


def detect_fiducial_markers(
    gray: np.ndarray,
    dictionary: str = "auto",
) -> Dict[int, Dict[str, Any]]:
    """Detecta marcadores ArUco com refinamento subpixel e devolve mapa {id: {corners_px, dictionary}}."""
    if gray.ndim == 3:
        gray = cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY)

    d_key = str(dictionary or "auto").strip()
    if d_key.lower() == "auto":
        order = ("DICT_4X4_50", "DICT_6X6_250")
    else:
        up = d_key.upper()
        if up not in SUPPORTED_DICTIONARIES:
            raise ValueError(f"Dicionário ArUco não suportado: {dictionary!r}")
        order = (up,)

    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX

    for dict_name in order:
        dic = cv2.aruco.getPredefinedDictionary(SUPPORTED_DICTIONARIES[dict_name])
        detector = cv2.aruco.ArucoDetector(dic, params)
        corners, ids, _ = detector.detectMarkers(gray)
        if ids is None or len(ids) == 0:
            continue
        found: Dict[int, Dict[str, Any]] = {}
        for i, raw_id in enumerate(ids.flatten()):
            mid = int(raw_id)
            if mid not in found:
                found[mid] = {
                    "corners_px": np.asarray(corners[i][0], dtype=np.float64).reshape(4, 2),
                    "dictionary": dict_name,
                }
        return found
    return {}


def marker_object_corners_mm(
    marker_size_mm: float = 50.0,
    origin_anchor: str = "c0",
) -> np.ndarray:
    """Retorna cantos [C0, C1, C2, C3] em mm no frame dextrógiro {M} (+X: C0->C1, +Y: C3->C0, +Z: acima).

    Ordem de cantos do OpenCV ArUco (sentido horário na imagem vista de cima):
      C0 = topo-esquerdo, C1 = topo-direito, C2 = baixo-direito, C3 = baixo-esquerdo.
    """
    L = float(marker_size_mm)
    if L <= 0.0:
        raise ValueError("marker_size_mm deve ser > 0.")
    anc = str(origin_anchor or "c0").strip().lower()
    if anc == "center":
        h = 0.5 * L
        return np.array(
            [
                [-h, h, 0.0],
                [h, h, 0.0],
                [h, -h, 0.0],
                [-h, -h, 0.0],
            ],
            dtype=np.float64,
        )
    if anc == "c0":
        return np.array(
            [
                [0.0, 0.0, 0.0],
                [L, 0.0, 0.0],
                [L, -L, 0.0],
                [0.0, -L, 0.0],
            ],
            dtype=np.float64,
        )
    raise ValueError(f"origin_anchor inválido: {origin_anchor!r}")


def compute_fiducial_homography(
    corners_px: np.ndarray,
    marker_size_mm: float = 50.0,
    origin_anchor: str = "c0",
) -> Tuple[np.ndarray, float, float, np.ndarray]:
    """Calcula H_px_to_mm ancorada na origem {M} do ArUco (C0 ou centro) com +Y ortonormal para cima."""
    pts_px = np.asarray(corners_px, dtype=np.float64).reshape(4, 2)
    obj_3d = marker_object_corners_mm(marker_size_mm, origin_anchor)
    pts_mm = obj_3d[:, :2].copy()

    H_px_to_mm, _ = cv2.findHomography(pts_px.astype(np.float32), pts_mm.astype(np.float32))
    if H_px_to_mm is None:
        raise RuntimeError("Falha ao calcular homografia do marcador ArUco.")
    H_px_to_mm = H_px_to_mm.astype(np.float64)

    pts_h = np.column_stack((pts_px, np.ones(4, dtype=np.float64))).T
    proj_h = H_px_to_mm @ pts_h
    proj_mm = (proj_h[:2] / proj_h[2]).T
    reproj_err_mm = float(np.max(np.linalg.norm(proj_mm - pts_mm, axis=1)))

    edge_px = [
        float(np.linalg.norm(pts_px[1] - pts_px[0])),
        float(np.linalg.norm(pts_px[2] - pts_px[1])),
        float(np.linalg.norm(pts_px[3] - pts_px[2])),
        float(np.linalg.norm(pts_px[0] - pts_px[3])),
    ]
    px_per_mm = (sum(edge_px) / 4.0) / max(float(marker_size_mm), 1e-6)
    return H_px_to_mm, reproj_err_mm, px_per_mm, pts_mm


def estimate_marker_pose_6d(
    corners_px: np.ndarray,
    img_shape: Tuple[int, ...],
    marker_size_mm: float = 50.0,
    origin_anchor: str = "c0",
    intrinsics: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Estima pose 6D ^S T_M (sensor -> marcador) via SOLVEPNP_IPPE_SQUARE.

    IPPE_SQUARE requer os 4 cantos centrados na origem; se origin_anchor == 'c0',
    translada a origem estimada do centro do marcador para o canto C0 = (-L/2, +L/2, 0).
    """
    pts_px = np.asarray(corners_px, dtype=np.float64).reshape(4, 2)
    K, dist, approx = resolve_camera_matrix(img_shape, intrinsics)
    obj_centered = marker_object_corners_mm(marker_size_mm, "center")

    flag = getattr(cv2, "SOLVEPNP_IPPE_SQUARE", cv2.SOLVEPNP_ITERATIVE)
    ok, rvec, tvec = cv2.solvePnP(
        obj_centered.astype(np.float64),
        pts_px.astype(np.float64),
        K,
        dist,
        flags=flag,
    )
    if not ok:
        raise RuntimeError("solvePnP falhou para os cantos do marcador ArUco.")

    R_sc, _ = cv2.Rodrigues(rvec)
    t_sc = tvec.reshape(3).astype(np.float64)

    # Erro de reprojeção em pixels sobre os cantos centrados
    proj_px, _ = cv2.projectPoints(obj_centered, rvec, tvec, K, dist)
    reproj_err_px = float(np.mean(np.linalg.norm(proj_px.reshape(4, 2) - pts_px, axis=1)))

    anc = str(origin_anchor or "c0").strip().lower()
    if anc == "c0":
        half = 0.5 * float(marker_size_mm)
        offset_center_to_c0 = np.array([-half, half, 0.0], dtype=np.float64)
        t_sm = t_sc + R_sc @ offset_center_to_c0
    elif anc == "center":
        t_sm = t_sc
    else:
        raise ValueError(f"origin_anchor inválido: {origin_anchor!r}")

    T_sm = np.eye(4, dtype=np.float64)
    T_sm[:3, :3] = R_sc
    T_sm[:3, 3] = t_sm

    return {
        "T_sensor_marker": T_sm,
        "pose_sensor": matrix_to_pose(T_sm),
        "reproj_err_px": round(reproj_err_px, 3),
        "approximate_intrinsics": approx,
    }


def compute_base_to_marker(
    T_sensor_marker: np.ndarray,
    config: Dict[str, Any],
    *,
    robot_tcp_pose: Optional[Dict[str, Any]] = None,
    T_sensor_fixed_marker: Optional[np.ndarray] = None,
    reference_plane: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Calcula a transformação ^B T_M (Base HCR-14 -> Origem ArUco) e o WorkFrame resultante."""
    cfg = merge_fiducial_config(config)
    mode = cfg["mount_mode"]
    T_sm = np.asarray(T_sensor_marker, dtype=np.float64).reshape(4, 4)

    if mode == "eye_in_hand":
        if not robot_tcp_pose:
            raise ValueError(
                "Modo Eye-in-Hand requer a pose atual do punho/TCP do HCR-14 (live_pose indisponível)."
            )
        T_be = pose_to_matrix(robot_tcp_pose)
        T_es = pose_to_matrix(cfg["sensor_pose"])
        T_bm_raw = T_be @ T_es @ T_sm
    elif mode == "eye_to_hand":
        T_bs = pose_to_matrix(cfg["sensor_pose"])
        T_bm_raw = T_bs @ T_sm
    elif mode == "dual_aruco":
        if T_sensor_fixed_marker is None:
            raise ValueError(
                f"Modo Dual-ArUco requer também o marcador fixo ID={cfg['fixed_marker_id']} visível na imagem."
            )
        T_bf = pose_to_matrix(cfg["fixed_marker_base_pose"])
        T_sf = np.asarray(T_sensor_fixed_marker, dtype=np.float64).reshape(4, 4)
        T_bm_raw = T_bf @ np.linalg.inv(T_sf) @ T_sm
    else:
        raise ValueError("Modo 'tcp_3pt' é manual: use o botão 'Calibrar 3 pts' na aba Peça.")

    raw_pose = matrix_to_pose(T_bm_raw)
    # Ângulo entre +Z do marcador e +Z da Base (0° quando a mesa está perfeitamente horizontal)
    cos_tilt = max(-1.0, min(1.0, float(T_bm_raw[2, 2])))
    raw_tilt_deg = round(math.degrees(math.acos(cos_tilt)), 3)

    planar_lock = bool(cfg["planar_lock"])
    lock_z = bool(cfg["lock_z"])
    table_z = float(cfg["table_z_mm"])

    if planar_lock:
        frame_mode = "local_2d"
        rx_out, ry_out = 0.0, 0.0
        rz_out = raw_pose["rz"]
        z_out = round(table_z if lock_z else raw_pose["z"], 3)
    else:
        frame_mode = "plane_6d"
        rx_out, ry_out, rz_out = raw_pose["rx"], raw_pose["ry"], raw_pose["rz"]
        z_out = round(table_z if lock_z else raw_pose["z"], 3)

    plane = {
        "name": cfg["target_plane_name"],
        "mode": frame_mode,
        "x": raw_pose["x"],
        "y": raw_pose["y"],
        "z": z_out,
        "rx": rx_out,
        "ry": ry_out,
        "rz": rz_out,
        "source": f"fiducial_{mode}",
    }

    delta = None
    shift_xy_mm = 0.0
    if isinstance(reference_plane, dict):
        dx = round(plane["x"] - float(reference_plane.get("x", 0.0)), 3)
        dy = round(plane["y"] - float(reference_plane.get("y", 0.0)), 3)
        dz = round(plane["z"] - float(reference_plane.get("z", 0.0)), 3)
        drz_raw = plane["rz"] - float(reference_plane.get("rz", 0.0))
        drz = round(((drz_raw + 180.0) % 360.0) - 180.0, 3)
        shift_xy_mm = round(math.hypot(dx, dy), 3)
        delta = {"dx": dx, "dy": dy, "dz": dz, "drz": drz, "dist_xy_mm": shift_xy_mm}

    warnings: List[str] = []
    safety_ok = True
    if delta is not None and shift_xy_mm > float(cfg["max_shift_mm"]):
        safety_ok = False
        warnings.append(
            f"Deslocamento detectado ({shift_xy_mm:.1f} mm) excede o limite de segurança ({cfg['max_shift_mm']:.1f} mm)."
        )
    if (not planar_lock) and raw_tilt_deg > float(cfg["max_tilt_deg"]):
        safety_ok = False
        warnings.append(
            f"Inclinação estimada da mesa ({raw_tilt_deg:.1f}°) excede max_tilt_deg ({cfg['max_tilt_deg']:.1f}°)."
        )
    elif planar_lock and raw_tilt_deg > float(cfg["max_tilt_deg"]):
        warnings.append(
            f"Inclinação bruta do PnP ({raw_tilt_deg:.1f}°) ignorada pela trava planar (Rx=Ry=0)."
        )

    T_final = pose_to_matrix(plane)
    return {
        "plane": plane,
        "raw_pose": raw_pose,
        "delta": delta,
        "T_base_marker": T_final,
        "raw_tilt_deg": raw_tilt_deg,
        "safety_ok": safety_ok,
        "warnings": warnings,
        "config": copy.deepcopy(cfg),
    }
