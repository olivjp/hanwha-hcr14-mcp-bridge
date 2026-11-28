"""Motor CAM de Montagens CAD & Detecção Automática de Juntas (estilo Almacam) para HCR-14.

Suporta:
- Parsing nativo de montagens multi-peça (.obj com grupos o/g, .stl binário/ASCII multi-solid
  e múltiplos .stl simultâneos) usando apenas NumPy + SciPy;
- Gancho opcional para STEP (.step/.stp) quando `OCP` (cadquery-ocp) está instalado;
- 3 montagens industriais de demonstração geradas proceduralmente;
- Detector automático de interfaces/juntas entre peças distintas (proximidade ponto-triângulo
  via cKDTree + arestas vivas + classificação filete/sobreposição/topo + acessibilidade +Z)
  com fallback de arestas côncavas para peça única;
- Otimizador de sequência/sentido (vizinho-mais-próximo + 2-opt) para reduzir percurso no ar.
"""
from __future__ import annotations

import base64
import math
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy.spatial import cKDTree

MAX_RAW_TRIANGLES = 200_000
MAX_PREVIEW_TRIANGLES_PER_SCENE = 40_000

CAD_PALETTE: List[List[int]] = [
    [138, 158, 180],  # aço azulado
    [188, 196, 206],  # alumínio escovado
    [86, 148, 204],   # azul cobalto CAD
    [212, 168, 108],  # bronze técnico
    [96, 172, 158],   # verde-petróleo
    [196, 134, 112],  # cobre acetinado
]


@dataclass
class PartMesh:
    """Malha triangular fechada ou aberta representando uma peça da montagem."""

    id: str
    name: str
    vertices: np.ndarray  # (N, 3) float64
    faces: np.ndarray     # (M, 3) int32
    color: List[int]

    def copy(self) -> "PartMesh":
        return PartMesh(
            id=self.id,
            name=self.name,
            vertices=self.vertices.copy(),
            faces=self.faces.copy(),
            color=list(self.color),
        )


def _slug_id(raw: str, idx: int) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw.strip()).strip("_").lower()
    return clean[:48] if clean else f"part_{idx + 1}"


def _dedupe_part_ids(parts: List[PartMesh]) -> List[PartMesh]:
    used: set[str] = set()
    for i, p in enumerate(parts):
        base = _slug_id(p.id or p.name, i)
        cand = base
        k = 2
        while cand in used:
            cand = f"{base}_{k}"
            k += 1
        p.id = cand
        used.add(cand)
        p.color = list(CAD_PALETTE[i % len(CAD_PALETTE)])
    return parts


def part_bounds(parts: Sequence[PartMesh]) -> Dict[str, List[float]]:
    if not parts:
        return {"min": [0.0, 0.0, 0.0], "max": [0.0, 0.0, 0.0], "size": [0.0, 0.0, 0.0]}
    lo = np.min([p.vertices.min(axis=0) for p in parts if len(p.vertices)], axis=0)
    hi = np.max([p.vertices.max(axis=0) for p in parts if len(p.vertices)], axis=0)
    size = hi - lo
    return {
        "min": [round(float(v), 2) for v in lo],
        "max": [round(float(v), 2) for v in hi],
        "size": [round(float(v), 2) for v in size],
    }


def _compact_mesh(vertices: np.ndarray, faces: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    if len(faces) == 0 or len(vertices) == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int32)
    used, inverse = np.unique(faces.reshape(-1), return_inverse=True)
    new_v = vertices[used].astype(np.float64, copy=False)
    new_f = inverse.reshape(-1, 3).astype(np.int32, copy=False)
    return new_v, new_f


def _weld_vertices(vertices: np.ndarray, faces: np.ndarray, tol: float = 1e-4) -> Tuple[np.ndarray, np.ndarray]:
    """Solda vértices coincidentes (essencial em STL onde cada triângulo duplica vértices)."""
    if len(vertices) == 0 or len(faces) == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int32)
    q = np.round(vertices / tol).astype(np.int64)
    _, first_idx, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    # Preserva ordenação determinística pelo primeiro índice
    order = np.argsort(first_idx)
    remap = np.empty(len(first_idx), dtype=np.int32)
    remap[order] = np.arange(len(first_idx), dtype=np.int32)
    new_v = vertices[first_idx[order]].astype(np.float64, copy=False)
    new_f = remap[inv[faces]].astype(np.int32, copy=False)
    # Remove triângulos degenerados após solda
    valid = (new_f[:, 0] != new_f[:, 1]) & (new_f[:, 1] != new_f[:, 2]) & (new_f[:, 2] != new_f[:, 0])
    return _compact_mesh(new_v, new_f[valid])


# ---------------------------------------------------------------------------
# Parsers CAD: OBJ, STL (ASCII/Binário) e gancho STEP
# ---------------------------------------------------------------------------
def parse_obj(data: bytes, filename: str = "assembly.obj") -> List[PartMesh]:
    """Lê OBJ separando grupos `o`/`g` como peças distintas da montagem."""
    text = data.decode("utf-8", errors="replace")
    stem = Path(filename).stem or "Peca"
    verts: List[Tuple[float, float, float]] = []
    groups: Dict[str, List[Tuple[int, int, int]]] = {}
    current_group = stem

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("v "):
            parts = line.split()
            if len(parts) >= 4:
                verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif line.startswith("o ") or line.startswith("g "):
            name = line[2:].strip()
            if name:
                current_group = name
        elif line.startswith("f "):
            tokens = line.split()[1:]
            idx_list: List[int] = []
            for tok in tokens:
                v_str = tok.split("/", 1)[0]
                if not v_str:
                    continue
                vi = int(v_str)
                vi = vi - 1 if vi > 0 else len(verts) + vi
                if 0 <= vi < len(verts):
                    idx_list.append(vi)
            if len(idx_list) >= 3:
                bucket = groups.setdefault(current_group, [])
                v0 = idx_list[0]
                for k in range(1, len(idx_list) - 1):
                    bucket.append((v0, idx_list[k], idx_list[k + 1]))

    if not verts or not groups:
        raise ValueError(f"Arquivo OBJ '{filename}' não contém vértices ou faces válidas.")

    v_arr = np.asarray(verts, dtype=np.float64)
    out: List[PartMesh] = []
    for idx, (gname, tris) in enumerate(groups.items()):
        if not tris:
            continue
        f_arr = np.asarray(tris, dtype=np.int32)
        cv, cf = _weld_vertices(v_arr, f_arr)
        if len(cf) == 0:
            continue
        out.append(PartMesh(id=_slug_id(gname, idx), name=gname[:64], vertices=cv, faces=cf, color=CAD_PALETTE[0]))

    if not out:
        raise ValueError(f"Nenhuma peça válida extraída de '{filename}'.")
    return _dedupe_part_ids(out)


def _is_binary_stl(data: bytes) -> bool:
    if len(data) < 84:
        return False
    n_tri = struct.unpack("<I", data[80:84])[0]
    if 84 + 50 * n_tri == len(data):
        return True
    head = data[:256].lstrip().lower()
    if head.startswith(b"solid") and b"facet" in data[:4096].lower():
        return False
    return False


def parse_stl(data: bytes, filename: str = "part.stl") -> List[PartMesh]:
    """Lê STL binário ou STL ASCII (suportando múltiplos blocos `solid ... endsolid`)."""
    stem = Path(filename).stem or "Peca"
    if _is_binary_stl(data):
        n_tri = struct.unpack("<I", data[80:84])[0]
        if n_tri == 0:
            raise ValueError(f"STL binário '{filename}' está vazio.")
        if n_tri > MAX_RAW_TRIANGLES:
            raise ValueError(f"STL '{filename}' tem {n_tri} triângulos (máximo {MAX_RAW_TRIANGLES}).")
        dt = np.dtype([
            ("normal", "<f4", (3,)),
            ("verts", "<f4", (3, 3)),
            ("attr", "<u2"),
        ])
        arr = np.frombuffer(data, dtype=dt, count=n_tri, offset=84)
        raw_v = arr["verts"].reshape(-1, 3).astype(np.float64)
        raw_f = np.arange(len(raw_v), dtype=np.int32).reshape(-1, 3)
        cv, cf = _weld_vertices(raw_v, raw_f)
        if len(cf) == 0:
            raise ValueError(f"STL '{filename}' não contém triângulos não-degenerados.")
        return _dedupe_part_ids([PartMesh(id=_slug_id(stem, 0), name=stem[:64], vertices=cv, faces=cf, color=CAD_PALETTE[0])])

    # ASCII STL (suporta múltiplos solids num mesmo arquivo)
    text = data.decode("utf-8", errors="replace")
    solids: List[Tuple[str, List[Tuple[float, float, float]]]] = []
    cur_name = stem
    cur_verts: List[Tuple[float, float, float]] = []
    in_solid = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        low = line.lower()
        if low.startswith("solid"):
            in_solid = True
            nm = line[5:].strip()
            cur_name = nm if nm else f"{stem}_{len(solids) + 1}"
            cur_verts = []
        elif low.startswith("vertex "):
            parts = line.split()
            if len(parts) >= 4:
                cur_verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif low.startswith("endsolid"):
            if len(cur_verts) >= 3:
                solids.append((cur_name, cur_verts))
            in_solid = False
            cur_verts = []
    if in_solid and len(cur_verts) >= 3:
        solids.append((cur_name, cur_verts))

    if not solids:
        raise ValueError(f"Arquivo STL '{filename}' inválido ou sem faces.")

    out: List[PartMesh] = []
    for idx, (sname, vlist) in enumerate(solids):
        n_usable = (len(vlist) // 3) * 3
        if n_usable < 3:
            continue
        raw_v = np.asarray(vlist[:n_usable], dtype=np.float64)
        raw_f = np.arange(n_usable, dtype=np.int32).reshape(-1, 3)
        cv, cf = _weld_vertices(raw_v, raw_f)
        if len(cf) == 0:
            continue
        out.append(PartMesh(id=_slug_id(sname, idx), name=sname[:64], vertices=cv, faces=cf, color=CAD_PALETTE[0]))

    if not out:
        raise ValueError(f"Nenhum sólido válido encontrado no STL '{filename}'.")
    return _dedupe_part_ids(out)


def parse_step_optional(data: bytes, filename: str = "assembly.step") -> List[PartMesh]:
    """Gancho opcional para STEP (.step/.stp) caso `OCP` (cadquery-ocp) esteja instalado."""
    try:
        import OCP  # noqa: F401
    except ImportError as exc:
        raise ValueError(
            f"Formato STEP ('{filename}') requer o pacote opcional 'cadquery-ocp'. "
            "Exporte a montagem como .obj (multi-peça) ou múltiplos .stl (1 arquivo por peça)."
        ) from exc
    raise ValueError(
        f"Leitura direta de '{filename}' via OCP não configurada neste build; exporte como .obj ou múltiplos .stl."
    )


def parse_assembly_files(files: List[Dict[str, Any]], scale: float = 1.0) -> List[PartMesh]:
    """Lê um ou vários arquivos CAD (OBJ / STL / STEP) compondo uma única montagem."""
    if not files:
        raise ValueError("Nenhum arquivo CAD informado.")
    sc = float(scale)
    if not math.isfinite(sc) or sc <= 0.0:
        raise ValueError("Escala CAD deve ser um número positivo.")

    all_parts: List[PartMesh] = []
    total_tris = 0
    for item in files:
        name = str(item.get("name") or "model.stl")
        if "data" in item and isinstance(item["data"], (bytes, bytearray)):
            raw = bytes(item["data"])
        elif "content_b64" in item:
            b64 = str(item["content_b64"])
            if "," in b64 and b64.startswith("data:"):
                b64 = b64.split(",", 1)[1]
            raw = base64.b64decode(b64)
        else:
            raise ValueError(f"Arquivo '{name}' sem conteúdo.")

        ext = Path(name).suffix.lower()
        if ext == ".obj":
            parsed = parse_obj(raw, name)
        elif ext == ".stl":
            parsed = parse_stl(raw, name)
        elif ext in (".step", ".stp"):
            parsed = parse_step_optional(raw, name)
        else:
            raise ValueError(f"Extensão '{ext or '?'}' não suportada. Use .obj ou .stl (ou múltiplos .stl).")

        for p in parsed:
            total_tris += len(p.faces)
            if total_tris > MAX_RAW_TRIANGLES:
                raise ValueError(f"Montagem excede o limite de {MAX_RAW_TRIANGLES} triângulos.")
            if abs(sc - 1.0) > 1e-9:
                p.vertices = p.vertices * sc
            all_parts.append(p)

    return _dedupe_part_ids(all_parts)


def transform_parts(
    parts: Sequence[PartMesh],
    *,
    dx: float = 0.0,
    dy: float = 0.0,
    dz: float = 0.0,
    rz_deg: float = 0.0,
    auto_ground_z: bool = False,
    auto_center_xy: bool = False,
) -> Tuple[List[PartMesh], Dict[str, Any]]:
    """Aplica rotação Z + centralização/apoio na mesa Z=0 + translação (dx, dy, dz)."""
    cloned = [p.copy() for p in parts]
    if not cloned:
        return cloned, {"dx": 0.0, "dy": 0.0, "dz": 0.0, "rz_deg": 0.0}

    all_v = np.vstack([p.vertices for p in cloned if len(p.vertices)])
    cx = float(0.5 * (all_v[:, 0].min() + all_v[:, 0].max()))
    cy = float(0.5 * (all_v[:, 1].min() + all_v[:, 1].max()))

    if abs(rz_deg) > 1e-9:
        th = math.radians(rz_deg)
        c, s = math.cos(th), math.sin(th)
        for p in cloned:
            vx = p.vertices[:, 0] - cx
            vy = p.vertices[:, 1] - cy
            p.vertices[:, 0] = cx + vx * c - vy * s
            p.vertices[:, 1] = cy + vx * s + vy * c

    all_v = np.vstack([p.vertices for p in cloned if len(p.vertices)])
    ox = -float(0.5 * (all_v[:, 0].min() + all_v[:, 0].max())) if auto_center_xy else 0.0
    oy = -float(0.5 * (all_v[:, 1].min() + all_v[:, 1].max())) if auto_center_xy else 0.0
    oz = -float(all_v[:, 2].min()) if auto_ground_z else 0.0

    shift = np.array([ox + float(dx), oy + float(dy), oz + float(dz)], dtype=np.float64)
    for p in cloned:
        p.vertices = p.vertices + shift

    return cloned, {
        "dx": round(float(dx), 2),
        "dy": round(float(dy), 2),
        "dz": round(float(dz), 2),
        "rz_deg": round(float(rz_deg), 2),
        "auto_ground_z": bool(auto_ground_z),
        "auto_center_xy": bool(auto_center_xy),
    }


# ---------------------------------------------------------------------------
# Montagens Industriais Demo (procedurais e estanques)
# ---------------------------------------------------------------------------
def _make_box(pid: str, name: str, x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> PartMesh:
    v = np.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=np.float64)
    f = np.array([
        [0, 2, 1], [0, 3, 2],  # bottom (-Z)
        [4, 5, 6], [4, 6, 7],  # top (+Z)
        [0, 1, 5], [0, 5, 4],  # front (-Y)
        [2, 3, 7], [2, 7, 6],  # back (+Y)
        [1, 2, 6], [1, 6, 5],  # right (+X)
        [3, 0, 4], [3, 4, 7],  # left (-X)
    ], dtype=np.int32)
    return PartMesh(id=pid, name=name, vertices=v, faces=f, color=CAD_PALETTE[0])


def _make_cylinder_ring(
    pid: str, name: str, cx: float, cy: float, z0: float, z1: float, r_in: float, r_out: float, seg: int = 40
) -> PartMesh:
    angles = np.linspace(0.0, 2.0 * math.pi, seg, endpoint=False)
    cos_a = np.cos(angles)
    sin_a = np.sin(angles)
    verts: List[List[float]] = []
    faces: List[List[int]] = []
    if r_in <= 1e-4:
        # Cilindro sólido: 0..seg-1 bottom, seg..2*seg-1 top, 2*seg bot center, 2*seg+1 top center
        for a in range(seg):
            verts.append([cx + r_out * cos_a[a], cy + r_out * sin_a[a], z0])
        for a in range(seg):
            verts.append([cx + r_out * cos_a[a], cy + r_out * sin_a[a], z1])
        bc, tc = 2 * seg, 2 * seg + 1
        verts.append([cx, cy, z0])
        verts.append([cx, cy, z1])
        for i in range(seg):
            j = (i + 1) % seg
            faces.append([bc, j, i])
            faces.append([tc, seg + i, seg + j])
            faces.append([i, j, seg + j])
            faces.append([i, seg + j, seg + i])
    else:
        # Anel oco: [0..seg-1] out_bot, [seg..2seg-1] out_top, [2seg..3seg-1] in_bot, [3seg..4seg-1] in_top
        for r, z in ((r_out, z0), (r_out, z1), (r_in, z0), (r_in, z1)):
            for a in range(seg):
                verts.append([cx + r * cos_a[a], cy + r * sin_a[a], z])
        for i in range(seg):
            j = (i + 1) % seg
            ob0, ob1 = i, j
            ot0, ot1 = seg + i, seg + j
            ib0, ib1 = 2 * seg + i, 2 * seg + j
            it0, it1 = 3 * seg + i, 3 * seg + j
            faces.extend([
                [ob0, ob1, ot1], [ob0, ot1, ot0],  # parede externa
                [ib1, ib0, it0], [ib1, it0, it1],  # parede interna
                [ot0, ot1, it1], [ot0, it1, it0],  # topo (+Z)
                [ob1, ob0, ib0], [ob1, ib0, ib1],  # base (-Z)
            ])
    return PartMesh(
        id=pid,
        name=name,
        vertices=np.asarray(verts, dtype=np.float64),
        faces=np.asarray(faces, dtype=np.int32),
        color=CAD_PALETTE[0],
    )


DEMO_ASSEMBLIES: Dict[str, Dict[str, str]] = {
    "carcaca_multipecas": {
        "slug": "carcaca_multipecas",
        "title": "Carcaça Multi-peça (6 juntas mistas)",
        "desc": "Duas chapas de topo + flange circular + bloco + reforço (topo, filete e sobreposição)",
    },
    "tampa_flange_planar": {
        "slug": "tampa_flange_planar",
        "title": "Tampa + Flange Planar",
        "desc": "Base metálica com tampa retangular e anel de sensor (juntas fechadas de vedação)",
    },
    "junta_t_solda_selagem": {
        "slug": "junta_t_solda_selagem",
        "title": "Chapas em T + Cantoneiras (Filetes 90°)",
        "desc": "Nervura vertical e cantoneiras sobre chapa base — referência clássica de filetes CAM",
    },
}


def list_demo_assemblies() -> List[Dict[str, str]]:
    return list(DEMO_ASSEMBLIES.values())


def build_demo_assembly(slug: str) -> List[PartMesh]:
    if slug == "tampa_flange_planar":
        parts = [
            _make_box("base_chapa", "Base_Chapa", -120.0, -80.0, 0.0, 120.0, 80.0, 12.0),
            _make_box("tampa_sup", "Tampa_Superior", -95.0, -50.0, 12.0, 25.0, 50.0, 26.0),
            _make_cylinder_ring("anel_sensor", "Anel_Sensor", 72.0, 0.0, 12.0, 24.0, 14.0, 26.0, seg=36),
        ]
        return _dedupe_part_ids(parts)

    if slug == "junta_t_solda_selagem":
        parts = [
            _make_box("chapa_base", "Chapa_Base", -115.0, -75.0, 0.0, 115.0, 75.0, 10.0),
            _make_box("nervura", "Nervura_Central", -90.0, -6.0, 10.0, 90.0, 6.0, 58.0),
            _make_box("cant_esq", "Cantoneira_Esq", -30.0, -56.0, 10.0, 30.0, -6.0, 32.0),
            _make_box("cant_dir", "Cantoneira_Dir", -30.0, 6.0, 10.0, 30.0, 56.0, 32.0),
        ]
        return _dedupe_part_ids(parts)

    if slug == "carcaca_multipecas":
        parts = [
            _make_box("chapa_a", "Chapa_Base_A", -130.0, -85.0, 0.0, -0.8, 85.0, 10.0),
            _make_box("chapa_b", "Chapa_Base_B", 0.8, -85.0, 0.0, 130.0, 85.0, 10.0),
            _make_cylinder_ring("flange_circ", "Flange_Circular", -66.0, 0.0, 10.0, 26.0, 22.0, 38.0, seg=40),
            _make_box("bloco_aloj", "Bloco_Alojamento", 28.0, -48.0, 10.0, 108.0, 48.0, 32.0),
            _make_box("reforco_lat", "Reforco_Lateral", 36.0, 48.0, 10.0, 100.0, 64.0, 22.0),
        ]
        return _dedupe_part_ids(parts)

    raise ValueError(f"Montagem demo desconhecida: {slug!r}")


# ---------------------------------------------------------------------------
# Geometria Analítica & Detecção de Juntas / Interfaces
# ---------------------------------------------------------------------------
def _face_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    n = np.cross(v1 - v0, v2 - v0)
    lens = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.maximum(lens, 1e-12)


def _extract_feature_edges(
    part: PartMesh, sharp_angle_deg: float = 25.0
) -> List[Dict[str, Any]]:
    """Extrai arestas de borda e arestas vivas (ângulo diedro > sharp_angle_deg)."""
    V, F = part.vertices, part.faces
    if len(F) == 0:
        return []
    normals = _face_normals(V, F)
    cos_thresh = math.cos(math.radians(sharp_angle_deg))

    edge_map: Dict[Tuple[int, int], List[Tuple[int, int, int]]] = {}
    for fi in range(len(F)):
        a, b, c = int(F[fi, 0]), int(F[fi, 1]), int(F[fi, 2])
        for u, v, w in ((a, b, c), (b, c, a), (c, a, b)):
            key = (u, v) if u < v else (v, u)
            edge_map.setdefault(key, []).append((fi, u, w))

    feats: List[Dict[str, Any]] = []
    for (u, v), adj in edge_map.items():
        p0, p1 = V[u], V[v]
        if float(np.linalg.norm(p1 - p0)) < 1e-5:
            continue
        if len(adj) == 1:
            f0 = adj[0][0]
            feats.append({
                "u": u, "v": v, "p0": p0, "p1": p1,
                "normals": [normals[f0]],
                "concave": False,
                "boundary": True,
            })
        elif len(adj) >= 2:
            f0, u0, _ = adj[0]
            f1, _, w1 = adj[1]
            n0, n1 = normals[f0], normals[f1]
            dp = float(np.clip(np.dot(n0, n1), -1.0, 1.0))
            if dp < cos_thresh:
                # Concavidade: se o terceiro vértice w1 da face adjacente está do lado +n0, é vale côncavo
                concave = float(np.dot(V[w1] - V[u0], n0)) > 1e-5
                feats.append({
                    "u": u, "v": v, "p0": p0, "p1": p1,
                    "normals": [n0, n1],
                    "concave": concave,
                    "boundary": False,
                })
    return feats


def _closest_point_on_triangle(p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Projeção exata de ponto 3D `p` sobre triângulo (a, b, c) (algoritmo de Ericson)."""
    ab = b - a
    ac = c - a
    ap = p - a
    d1 = float(np.dot(ab, ap))
    d2 = float(np.dot(ac, ap))
    if d1 <= 0.0 and d2 <= 0.0:
        return a

    bp = p - b
    d3 = float(np.dot(ab, bp))
    d4 = float(np.dot(ac, bp))
    if d3 >= 0.0 and d4 <= d3:
        return b

    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / (d1 - d3)
        return a + v * ab

    cp = p - c
    d5 = float(np.dot(ab, cp))
    d6 = float(np.dot(ac, cp))
    if d6 >= 0.0 and d5 <= d6:
        return c

    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / (d2 - d6)
        return a + w * ac

    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return b + w * (c - b)

    denom = 1.0 / (va + vb + vc)
    v = vb * denom
    w = vc * denom
    return a + ab * v + ac * w


class _PartSurfaceIndex:
    """Índice espacial rápido (cKDTree + triângulos) para consulta ponto -> superfície."""

    def __init__(self, part: PartMesh) -> None:
        self.part = part
        V, F = part.vertices, part.faces
        self.normals = _face_normals(V, F)
        self.aabb_min = V.min(axis=0)
        self.aabb_max = V.max(axis=0)

        v0 = V[F[:, 0]]
        v1 = V[F[:, 1]]
        v2 = V[F[:, 2]]
        cen = (v0 + v1 + v2) / 3.0
        m01 = 0.5 * (v0 + v1)
        m12 = 0.5 * (v1 + v2)
        m20 = 0.5 * (v2 + v0)
        # Amostras adicionais no interior de triângulos grandes garantem acerto no k-NN
        pts_blocks = [v0, v1, v2, cen, m01, m12, m20]
        tri_ids = np.tile(np.arange(len(F), dtype=np.int32), len(pts_blocks))
        self.sample_pts = np.vstack(pts_blocks)
        self.sample_tri = tri_ids
        self.tree = cKDTree(self.sample_pts)

    def overlaps_aabb(self, other: "_PartSurfaceIndex", tol: float) -> bool:
        return bool(np.all(self.aabb_min <= other.aabb_max + tol) and np.all(other.aabb_min <= self.aabb_max + tol))

    def query_points(self, pts: np.ndarray, k_cand: int = 12) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Retorna (distâncias, pontos_mais_próximos, normais) para um lote de pontos 3D."""
        V, F = self.part.vertices, self.part.faces
        k = min(k_cand, len(self.sample_pts))
        _, nn_idx = self.tree.query(pts, k=k)
        if k == 1:
            nn_idx = nn_idx[:, None]

        n_pts = len(pts)
        dists = np.empty(n_pts, dtype=np.float64)
        closest = np.empty((n_pts, 3), dtype=np.float64)
        norms = np.empty((n_pts, 3), dtype=np.float64)

        for i in range(n_pts):
            p = pts[i]
            cand_tris = np.unique(self.sample_tri[nn_idx[i]])
            best_d2 = float("inf")
            best_q = p
            best_n = self.normals[cand_tris[0]]
            for ti in cand_tris:
                a, b, c = V[F[ti, 0]], V[F[ti, 1]], V[F[ti, 2]]
                q = _closest_point_on_triangle(p, a, b, c)
                d2 = float(np.sum((p - q) ** 2))
                if d2 < best_d2:
                    best_d2 = d2
                    best_q = q
                    best_n = self.normals[ti]
            dists[i] = math.sqrt(best_d2)
            closest[i] = best_q
            norms[i] = best_n
        return dists, closest, norms


def _rdp_3d(pts: List[Tuple[float, float, float]], tol: float) -> List[Tuple[float, float, float]]:
    if len(pts) <= 2 or tol <= 0.0:
        return list(pts)
    arr = np.asarray(pts, dtype=np.float64)
    keep = np.zeros(len(arr), dtype=bool)
    keep[0] = True
    keep[-1] = True
    stack = [(0, len(arr) - 1)]
    while stack:
        i0, i1 = stack.pop()
        if i1 - i0 <= 1:
            continue
        a, b = arr[i0], arr[i1]
        ab = b - a
        l2 = float(np.dot(ab, ab))
        seg = arr[i0 + 1 : i1]
        if l2 <= 1e-12:
            d = np.linalg.norm(seg - a, axis=1)
        else:
            t = np.clip(np.dot(seg - a, ab) / l2, 0.0, 1.0)
            proj = a + np.outer(t, ab)
            d = np.linalg.norm(seg - proj, axis=1)
        rel = int(np.argmax(d))
        if float(d[rel]) > tol:
            idx = i0 + 1 + rel
            keep[idx] = True
            stack.append((i0, idx))
            stack.append((idx, i1))
    return [tuple(float(v) for v in arr[i]) for i in range(len(arr)) if keep[i]]


def _polyline_length_3d(pts: Sequence[Sequence[float]]) -> float:
    if len(pts) < 2:
        return 0.0
    a = np.asarray(pts, dtype=np.float64)
    return float(np.sum(np.linalg.norm(np.diff(a, axis=0), axis=1)))


def _point_to_polyline_min_dist(pt: np.ndarray, poly: np.ndarray) -> float:
    if len(poly) == 1:
        return float(np.linalg.norm(pt - poly[0]))
    a = poly[:-1]
    b = poly[1:]
    ab = b - a
    l2 = np.sum(ab * ab, axis=1)
    safe = np.where(l2 > 1e-12, l2, 1.0)
    t = np.clip(np.sum((pt - a) * ab, axis=1) / safe, 0.0, 1.0)
    proj = a + ab * t[:, None]
    return float(np.min(np.linalg.norm(proj - pt, axis=1)))


def _polylines_overlap(a_pts: np.ndarray, b_pts: np.ndarray, tol: float) -> bool:
    """Verdadeiro se >= 70% dos pontos de `a_pts` estão dentro de `tol` de `b_pts`."""
    if len(a_pts) == 0 or len(b_pts) == 0:
        return False
    hits = sum(1 for p in a_pts if _point_to_polyline_min_dist(p, b_pts) <= tol)
    return (hits / len(a_pts)) >= 0.7


def _chain_segments(
    segments: List[Tuple[np.ndarray, np.ndarray, np.ndarray]],
    q_mm: float = 0.3,
    break_angle_deg: float = 95.0,
) -> List[Tuple[List[Tuple[float, float, float]], List[Tuple[float, float, float]]]]:
    """Encadeia micro-segmentos orientáveis em polilinhas 3D contínuas."""
    if not segments:
        return []

    def key_of(p: np.ndarray) -> Tuple[int, int, int]:
        return (int(round(float(p[0]) / q_mm)), int(round(float(p[1]) / q_mm)), int(round(float(p[2]) / q_mm)))

    adj: Dict[Tuple[int, int, int], List[int]] = {}
    seg_pts: List[Tuple[np.ndarray, np.ndarray, Tuple[int, int, int], Tuple[int, int, int], np.ndarray]] = []
    for idx, (p0, p1, nrm) in enumerate(segments):
        k0, k1 = key_of(p0), key_of(p1)
        if k0 == k1:
            continue
        seg_pts.append((p0, p1, k0, k1, nrm))
        si = len(seg_pts) - 1
        adj.setdefault(k0, []).append(si)
        adj.setdefault(k1, []).append(si)

    used = [False] * len(seg_pts)
    cos_break = math.cos(math.radians(break_angle_deg))
    chains: List[Tuple[List[Tuple[float, float, float]], List[Tuple[float, float, float]]]] = []

    # Primeiro começa pelos nós terminais (grau != 2), depois laços fechados (grau == 2)
    nodes_ordered = sorted(adj.keys(), key=lambda k: (len(adj[k]) == 2, k))

    for start_node in nodes_ordered:
        for start_seg in adj[start_node]:
            if used[start_seg]:
                continue
            used[start_seg] = True
            p0, p1, k0, k1, nrm = seg_pts[start_seg]
            if k0 == start_node:
                pts = [p0, p1]
                cur_k = k1
            else:
                pts = [p1, p0]
                cur_k = k0
            nrms = [nrm, nrm]

            while True:
                prev_dir = pts[-1] - pts[-2]
                plen = float(np.linalg.norm(prev_dir))
                prev_u = prev_dir / max(plen, 1e-9)
                best_seg = -1
                best_dot = -2.0
                best_next_p = None
                best_next_k = None
                best_nrm = None
                for cand in adj.get(cur_k, ()):
                    if used[cand]:
                        continue
                    cp0, cp1, ck0, ck1, cnrm = seg_pts[cand]
                    if ck0 == cur_k:
                        nxt_p, nxt_k = cp1, ck1
                    else:
                        nxt_p, nxt_k = cp0, ck0
                    dvec = nxt_p - pts[-1]
                    dl = float(np.linalg.norm(dvec))
                    if dl < 1e-6:
                        continue
                    dp = float(np.dot(prev_u, dvec / dl))
                    if dp > best_dot:
                        best_dot = dp
                        best_seg = cand
                        best_next_p = nxt_p
                        best_next_k = nxt_k
                        best_nrm = cnrm
                if best_seg < 0 or best_dot < cos_break or best_next_p is None:
                    break
                used[best_seg] = True
                pts.append(best_next_p)
                nrms.append(best_nrm)
                cur_k = best_next_k
                if cur_k == key_of(pts[0]):
                    break

            pts_t = [tuple(round(float(v), 3) for v in p) for p in pts]
            nrms_t = [tuple(round(float(v), 4) for v in n) for n in nrms]
            chains.append((pts_t, nrms_t))

    return chains


def _classify_pair_edge(
    n_face_list: List[np.ndarray],
    n_b: np.ndarray,
    dist: float,
    part_a_zspan: float,
) -> Tuple[str, np.ndarray, bool]:
    """Classifica interface entre aresta de A e superfície de B e retorna (tipo, normal_acess, shift_mid)."""
    # Escolhe a face de A mais alinhada com um plano lateral/superior acessível (evita face inferior colada)
    if len(n_face_list) == 2:
        n0, n1 = n_face_list
        # Se uma face de A aponta exatamente oposta a n_b (ex.: fundo da tampa sobre topo da base)
        d0, d1 = float(np.dot(n0, n_b)), float(np.dot(n1, n_b))
        n_a_main = n1 if d0 < d1 else n0
    else:
        n_a_main = n_face_list[0]

    # Caso 1: Junta de topo (butt) — duas chapas no mesmo plano com pequena folga entre bordas
    is_coplanar_top = (
        len(n_face_list) == 2
        and dist > 0.15
        and max(float(np.dot(nf, n_b)) for nf in n_face_list) > 0.85
        and min(float(np.dot(nf, n_b)) for nf in n_face_list) < 0.35
    )
    if is_coplanar_top:
        n_acc = n_b / max(float(np.linalg.norm(n_b)), 1e-9)
        return ("interface_butt", n_acc, True)

    # Caso 2: Filete (parede alta contra base) vs Sobreposição (tampa/flange baixo)
    acc = n_a_main + n_b
    acc_len = float(np.linalg.norm(acc))
    if acc_len < 1e-4:
        acc = n_b if float(abs(n_b[2])) > 0.1 else np.array([0.0, 0.0, 1.0])
    else:
        acc = acc / acc_len

    if part_a_zspan > 16.0 and abs(float(np.dot(n_a_main, n_b))) < 0.5:
        return ("interface_fillet", acc, False)
    return ("interface_lap", acc, False)


def detect_assembly_seams(
    parts: Sequence[PartMesh],
    *,
    gap_tol_mm: float = 2.5,
    min_length_mm: float = 12.0,
    sharp_angle_deg: float = 25.0,
    top_only: bool = False,
) -> List[Dict[str, Any]]:
    """Detecta automaticamente juntas candidatas de selagem em montagem multi-peça ou peça única."""
    if not parts:
        return []
    tol = max(0.2, float(gap_tol_mm))
    min_len = max(2.0, float(min_length_mm))
    raw_candidates: List[Dict[str, Any]] = []

    if len(parts) >= 2:
        indices = [_PartSurfaceIndex(p) for p in parts]
        feat_cache = [_extract_feature_edges(p, sharp_angle_deg=sharp_angle_deg) for p in parts]

        for ia, pa in enumerate(parts):
            idx_a = indices[ia]
            feats_a = feat_cache[ia]
            if not feats_a:
                continue
            zspan_a = float(idx_a.aabb_max[2] - idx_a.aabb_min[2])

            for ib, pb in enumerate(parts):
                if ia == ib:
                    continue
                idx_b = indices[ib]
                if not idx_a.overlaps_aabb(idx_b, tol):
                    continue

                # Amostra todas as arestas vivas de A em lote para consulta rápida
                edge_samples: List[np.ndarray] = []
                edge_meta: List[Tuple[int, int, List[np.ndarray]]] = []
                for fe in feats_a:
                    p0, p1 = fe["p0"], fe["p1"]
                    elen = float(np.linalg.norm(p1 - p0))
                    n_sub = max(2, min(40, int(math.ceil(elen / 2.5))))
                    ts = np.linspace(0.0, 1.0, n_sub + 1)
                    s_idx = len(edge_samples)
                    for t in ts:
                        edge_samples.append(p0 + (p1 - p0) * float(t))
                    edge_meta.append((s_idx, len(ts), fe["normals"]))

                if not edge_samples:
                    continue
                sample_arr = np.asarray(edge_samples, dtype=np.float64)
                dists, closest_b, norms_b = idx_b.query_points(sample_arr)

                # Agrupa micro-segmentos em contato por (seam_type)
                grouped_segs: Dict[str, List[Tuple[np.ndarray, np.ndarray, np.ndarray]]] = {}
                for s_idx, cnt, fnorms in edge_meta:
                    for k in range(cnt - 1):
                        i0, i1 = s_idx + k, s_idx + k + 1
                        if dists[i0] <= tol and dists[i1] <= tol:
                            d_mid = 0.5 * (float(dists[i0]) + float(dists[i1]))
                            nb_mid = 0.5 * (norms_b[i0] + norms_b[i1])
                            stype, n_acc, shift_mid = _classify_pair_edge(fnorms, nb_mid, d_mid, zspan_a)
                            pt0 = 0.5 * (sample_arr[i0] + closest_b[i0]) if shift_mid else sample_arr[i0]
                            pt1 = 0.5 * (sample_arr[i1] + closest_b[i1]) if shift_mid else sample_arr[i1]
                            grouped_segs.setdefault(stype, []).append((pt0, pt1, n_acc))

                pair_key = tuple(sorted((pa.id, pb.id)))
                for stype, segs in grouped_segs.items():
                    for pts_chain, nrms_chain in _chain_segments(segs):
                        length = _polyline_length_3d(pts_chain)
                        if length < min_len:
                            continue
                        closed = math.dist(pts_chain[0], pts_chain[-1]) <= 1.2
                        simp = _rdp_3d(pts_chain, 0.25)
                        if closed and len(simp) >= 3 and math.dist(simp[0], simp[-1]) > 0.5:
                            simp.append(simp[0])
                        mean_nz = float(np.mean([n[2] for n in nrms_chain]))
                        mean_z = float(np.mean([p[2] for p in simp]))
                        # Checagem extra: se a junta está exatamente na base inferior de A quando A é espesso, marca inacessível
                        on_bottom_face = (
                            mean_nz <= 0.15
                            or (zspan_a > 4.0 and abs(mean_z - float(idx_a.aabb_min[2])) < 0.4 and mean_nz < 0.35 and stype == "interface_butt")
                        )
                        accessible = (mean_nz > 0.15) and not on_bottom_face
                        n_arr = np.asarray(nrms_chain, dtype=np.float64)
                        n_mean = n_arr.mean(axis=0)
                        n_mean = n_mean / max(float(np.linalg.norm(n_mean)), 1e-9)
                        norm_list = [[round(float(n_mean[0]), 3), round(float(n_mean[1]), 3), round(float(n_mean[2]), 3)]] * len(simp)
                        raw_candidates.append({
                            "pair_key": pair_key,
                            "parts": [pa.id, pb.id],
                            "part_names": [pa.name, pb.name],
                            "seam_type": stype,
                            "points_local": [[round(v, 2) for v in p] for p in simp],
                            "normals_local": norm_list,
                            "length_mm": round(length, 2),
                            "closed": closed,
                            "accessible_top": bool(accessible),
                            "confidence": round(max(0.55, min(0.99, 0.98 - 0.12 * (float(np.mean([dists[0]])) / max(tol, 1e-6)))), 2),
                            "_arr": np.asarray(simp, dtype=np.float64),
                        })

    else:
        # Fallback peça única: detecta arestas/vales côncavos internos
        p0 = parts[0]
        feats = _extract_feature_edges(p0, sharp_angle_deg=sharp_angle_deg)
        segs: List[Tuple[np.ndarray, np.ndarray, np.ndarray]] = []
        for fe in feats:
            if not fe["concave"] or len(fe["normals"]) < 2:
                continue
            acc = fe["normals"][0] + fe["normals"][1]
            acc = acc / max(float(np.linalg.norm(acc)), 1e-9)
            segs.append((fe["p0"], fe["p1"], acc))
        for pts_chain, nrms_chain in _chain_segments(segs):
            length = _polyline_length_3d(pts_chain)
            if length < min_len:
                continue
            closed = math.dist(pts_chain[0], pts_chain[-1]) <= 1.2
            simp = _rdp_3d(pts_chain, 0.25)
            mean_nz = float(np.mean([n[2] for n in nrms_chain]))
            n_mean = np.mean(nrms_chain, axis=0)
            n_mean = n_mean / max(float(np.linalg.norm(n_mean)), 1e-9)
            raw_candidates.append({
                "pair_key": (p0.id,),
                "parts": [p0.id],
                "part_names": [p0.name],
                "seam_type": "concave_groove",
                "points_local": [[round(v, 2) for v in p] for p in simp],
                "normals_local": [[round(float(n_mean[0]), 3), round(float(n_mean[1]), 3), round(float(n_mean[2]), 3)]] * len(simp),
                "length_mm": round(length, 2),
                "closed": closed,
                "accessible_top": mean_nz > 0.15,
                "confidence": 0.9,
                "_arr": np.asarray(simp, dtype=np.float64),
            })

    # Deduplica juntas recíprocas / redundantes (preferindo acessível por cima e maior comprimento)
    raw_candidates.sort(key=lambda c: (not c["accessible_top"], c["seam_type"] != "interface_butt", -c["length_mm"]))
    deduped: List[Dict[str, Any]] = []
    overlap_tol = max(1.6, tol * 0.95)
    for cand in raw_candidates:
        if any(_polylines_overlap(cand["_arr"], kept["_arr"], overlap_tol) for kept in deduped):
            continue
        deduped.append(cand)

    # Ordena de forma determinística: acessíveis primeiro, depois por posição X/Y e comprimento
    deduped.sort(key=lambda c: (not c["accessible_top"], c["points_local"][0][0], c["points_local"][0][1], -c["length_mm"]))

    out: List[Dict[str, Any]] = []
    for idx, c in enumerate(deduped):
        if top_only and not c["accessible_top"]:
            continue
        c.pop("_arr", None)
        c.pop("pair_key", None)
        pnames = " ↔ ".join(c["part_names"])
        out.append({
            "id": f"seam_{idx + 1}",
            "label": f"Junta {idx + 1} · {pnames}",
            "source": "cad_assembly",
            **c,
        })
    return out


# ---------------------------------------------------------------------------
# Serialização para WebGL & Otimização de Sequência
# ---------------------------------------------------------------------------
def serialize_scene_for_web(parts: Sequence[PartMesh]) -> List[Dict[str, Any]]:
    """Serializa malhas e arestas vivas para o renderizador WebGL sem exceder o teto de triângulos."""
    total_tris = sum(len(p.faces) for p in parts)
    stride = max(1, math.ceil(total_tris / MAX_PREVIEW_TRIANGLES_PER_SCENE)) if total_tris > MAX_PREVIEW_TRIANGLES_PER_SCENE else 1

    serialized: List[Dict[str, Any]] = []
    for p in parts:
        faces = p.faces[::stride] if stride > 1 and len(p.faces) > 60 else p.faces
        feats = _extract_feature_edges(p, sharp_angle_deg=28.0)
        crease_flat: List[float] = []
        for fe in feats[:4000]:
            p0, p1 = fe["p0"], fe["p1"]
            crease_flat.extend([
                round(float(p0[0]), 2), round(float(p0[1]), 2), round(float(p0[2]), 2),
                round(float(p1[0]), 2), round(float(p1[1]), 2), round(float(p1[2]), 2),
            ])
        lo = p.vertices.min(axis=0)
        hi = p.vertices.max(axis=0)
        serialized.append({
            "id": p.id,
            "name": p.name,
            "color": p.color,
            "tri_count": int(len(p.faces)),
            "bounds": {
                "min": [round(float(v), 2) for v in lo],
                "max": [round(float(v), 2) for v in hi],
            },
            "vertices": [round(float(v), 2) for v in p.vertices.reshape(-1)],
            "faces": [int(v) for v in faces.reshape(-1)],
            "crease_edges": crease_flat,
        })
    return serialized


def optimize_seam_order(
    items: List[Dict[str, Any]],
    start_xyz: Tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> Dict[str, Any]:
    """Ordena juntas e escolhe sentido (A->B vs B->A) minimizando o deslocamento no ar."""
    if not items:
        return {"ordered": [], "before_travel_mm": 0.0, "after_travel_mm": 0.0, "saved_travel_mm": 0.0}

    def endpoints(it: Dict[str, Any], rev: bool) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
        pts = it["points"]
        p_start = tuple(float(v) for v in pts[0])
        p_end = tuple(float(v) for v in pts[-1])
        return (p_end, p_start) if rev else (p_start, p_end)

    def total_air_travel(seq: List[Tuple[int, bool]]) -> float:
        cur = start_xyz
        dist = 0.0
        for idx, rev in seq:
            a, b = endpoints(items[idx], rev)
            dist += math.dist(cur, a)
            cur = b
        return dist

    before_seq = [(i, bool(it.get("reversed", False))) for i, it in enumerate(items)]
    before_travel = total_air_travel(before_seq)

    # Vizinho mais próximo considerando ambos sentidos para juntas abertas
    remaining = set(range(len(items)))
    cur = start_xyz
    ordered_seq: List[Tuple[int, bool]] = []
    while remaining:
        best_choice: Optional[Tuple[float, int, bool]] = None
        for idx in remaining:
            it = items[idx]
            closed = bool(it.get("closed", False))
            opts = (False,) if closed else (False, True)
            for rev in opts:
                a, _ = endpoints(it, rev)
                d = math.dist(cur, a)
                if best_choice is None or d < best_choice[0]:
                    best_choice = (d, idx, rev)
        assert best_choice is not None
        _, pick_idx, pick_rev = best_choice
        remaining.remove(pick_idx)
        ordered_seq.append((pick_idx, pick_rev))
        _, cur = endpoints(items[pick_idx], pick_rev)

    # Refinamento 2-opt simples
    n = len(ordered_seq)
    if n >= 3:
        improved = True
        cur_best = total_air_travel(ordered_seq)
        while improved:
            improved = False
            for i in range(n - 1):
                for j in range(i + 1, n):
                    cand = ordered_seq[:i] + list(reversed(ordered_seq[i : j + 1])) + ordered_seq[j + 1 :]
                    d_cand = total_air_travel(cand)
                    if d_cand + 1e-6 < cur_best:
                        ordered_seq = cand
                        cur_best = d_cand
                        improved = True

    after_travel = total_air_travel(ordered_seq)
    return {
        "ordered": [{"id": items[idx]["id"], "reversed": rev} for idx, rev in ordered_seq],
        "before_travel_mm": round(before_travel, 2),
        "after_travel_mm": round(after_travel, 2),
        "saved_travel_mm": round(max(0.0, before_travel - after_travel), 2),
    }
