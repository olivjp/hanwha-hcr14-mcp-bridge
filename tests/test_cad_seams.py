"""Testes unitários do motor CAM (cad_seams, vision_seams, seam_3d e rotas HTTP /scene/*)."""
from __future__ import annotations

import base64
import json
import struct
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cad_seams  # noqa: E402
import vision_seams  # noqa: E402
from bridge_server import BridgeController, make_http_server  # noqa: E402
from geometry import compile_recipe  # noqa: E402
from safety import SafetyLimits, SafetyValidator  # noqa: E402


def _box_obj(name: str, x0: float, y0: float, z0: float, x1: float, y1: float, z1: float, v_offset: int) -> Tuple:
    verts = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    faces = [
        (1, 3, 2), (1, 4, 3),
        (5, 6, 7), (5, 7, 8),
        (1, 2, 6), (1, 6, 5),
        (3, 4, 8), (3, 8, 7),
        (2, 3, 7), (2, 7, 6),
        (4, 1, 5), (4, 5, 8),
    ]
    lines = [f"o {name}"]
    for vx, vy, vz in verts:
        lines.append(f"v {vx} {vy} {vz}")
    for a, b, c in faces:
        lines.append(f"f {a + v_offset} {b + v_offset} {c + v_offset}")
    return "\n".join(lines) + "\n", v_offset + 8


def _mesh_to_binary_stl(part: cad_seams.PartMesh) -> bytes:
    header = b"binary stl test".ljust(80, b" ")
    n_tri = len(part.faces)
    chunks = [header, struct.pack("<I", n_tri)]
    for f in part.faces:
        a, b, c = part.vertices[f[0]], part.vertices[f[1]], part.vertices[f[2]]
        chunks.append(struct.pack("<12fH", 0.0, 0.0, 1.0, *a, *b, *c, 0))
    return b"".join(chunks)


def _mesh_to_ascii_stl(part: cad_seams.PartMesh) -> str:
    lines = [f"solid {part.name}"]
    for f in part.faces:
        a, b, c = part.vertices[f[0]], part.vertices[f[1]], part.vertices[f[2]]
        lines.append("  facet normal 0 0 1\n    outer loop")
        for v in (a, b, c):
            lines.append(f"      vertex {v[0]} {v[1]} {v[2]}")
        lines.append("    endloop\n  endfacet")
    lines.append(f"endsolid {part.name}")
    return "\n".join(lines) + "\n"


class TestCadParsersAndDemos(unittest.TestCase):
    def test_obj_multipart_parsing(self) -> None:
        o1, off = _box_obj("Base", -50, -50, 0, 50, 50, 10, 0)
        o2, _ = _box_obj("Tampa", -25, -25, 10, 25, 25, 22, off)
        parts = cad_seams.parse_obj((o1 + o2).encode("utf-8"), "asm.obj")
        self.assertEqual(len(parts), 2)
        self.assertEqual([p.name for p in parts], ["Base", "Tampa"])
        seams = cad_seams.detect_assembly_seams(parts)
        self.assertGreaterEqual(len(seams), 1)
        self.assertAlmostEqual(seams[0]["length_mm"], 200.0, delta=2.0)

    def test_stl_binary_and_ascii_multisolid_and_multifile(self) -> None:
        base = cad_seams._make_box("base", "Base", -60, -40, 0, 60, 40, 10)
        lid = cad_seams._make_box("lid", "Lid", -30, -20, 10, 30, 20, 20)

        bin_parts = cad_seams.parse_stl(_mesh_to_binary_stl(base), "base.stl")
        self.assertEqual(len(bin_parts), 1)
        self.assertEqual(len(bin_parts[0].vertices), 8)  # vértices soldados

        ascii_multi = (_mesh_to_ascii_stl(base) + _mesh_to_ascii_stl(lid)).encode("utf-8")
        ascii_parts = cad_seams.parse_stl(ascii_multi, "multi.stl")
        self.assertEqual(len(ascii_parts), 2)

        files_parts = cad_seams.parse_assembly_files([
            {"name": "base.stl", "data": _mesh_to_binary_stl(base)},
            {"name": "lid.stl", "data": _mesh_to_binary_stl(lid)},
        ])
        self.assertEqual(len(files_parts), 2)
        seams = cad_seams.detect_assembly_seams(files_parts)
        self.assertEqual(len(seams), 1)
        self.assertTrue(seams[0]["closed"])
        self.assertAlmostEqual(seams[0]["length_mm"], 200.0, delta=2.0)

    def test_step_raises_actionable_message_without_ocp(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            cad_seams.parse_step_optional(b"ISO-10303-21;", "peca.step")
        self.assertIn(".obj", str(ctx.exception))

    def test_demo_assemblies_seam_detection(self) -> None:
        expected_min = {
            "tampa_flange_planar": 2,
            "junta_t_solda_selagem": 3,
            "carcaca_multipecas": 5,
        }
        for slug, min_cnt in expected_min.items():
            parts = cad_seams.build_demo_assembly(slug)
            all_seams = cad_seams.detect_assembly_seams(parts, top_only=False)
            top_seams = cad_seams.detect_assembly_seams(parts, top_only=True)
            self.assertGreaterEqual(len(top_seams), min_cnt, f"{slug} top seams")
            self.assertLessEqual(len(top_seams), len(all_seams))
            for s in top_seams:
                self.assertTrue(s["accessible_top"])
                self.assertGreater(s["length_mm"], 10.0)
                self.assertEqual(len(s["parts"]), 2)
                self.assertNotEqual(s["parts"][0], s["parts"][1])

    def test_single_mesh_concave_groove_fallback(self) -> None:
        # Bloco com canaleta côncava em U no topo (200 x 100 x 20 com rasgo y in [-10, 10], z in [12, 20])
        # Construído como perfil 2D extrudado em X de -80 a +80
        prof = [
            (-50, 0), (50, 0), (50, 20), (12, 20),
            (12, 10), (-12, 10), (-12, 20), (-50, 20),
        ]
        x0, x1 = -80.0, 80.0
        n = len(prof)
        verts = [[x0, y, z] for y, z in prof] + [[x1, y, z] for y, z in prof]
        faces = []
        for i in range(n):
            j = (i + 1) % n
            faces.append([i, j, n + j])
            faces.append([i, n + j, n + i])
        # Tampas simples para fechar
        faces.extend([[0, 2, 1], [0, 3, 2], [0, 7, 6], [0, 6, 5], [0, 5, 3], [3, 5, 4]])
        faces.extend([[n, n + 1, n + 2], [n, n + 2, n + 3], [n, n + 6, n + 7], [n, n + 5, n + 6], [n, n + 3, n + 5], [n + 3, n + 4, n + 5]])
        import numpy as np
        mesh = cad_seams.PartMesh("canal", "Bloco_Canaleta", np.asarray(verts, float), np.asarray(faces, int), [120, 140, 160])
        seams = cad_seams.detect_assembly_seams([mesh], min_length_mm=20.0)
        self.assertGreaterEqual(len(seams), 2)
        self.assertTrue(all(s["seam_type"] == "concave_groove" for s in seams))

    def test_optimize_seam_order_reduces_travel(self) -> None:
        items = [
            {"id": "s1", "points": [[200, 0, 0], [260, 0, 0]], "closed": False, "reversed": False},
            {"id": "s2", "points": [[10, 0, 0], [70, 0, 0]], "closed": False, "reversed": False},
            {"id": "s3", "points": [[180, 0, 0], [80, 0, 0]], "closed": False, "reversed": False},
        ]
        res = cad_seams.optimize_seam_order(items, start_xyz=(0, 0, 0))
        self.assertLess(res["after_travel_mm"], res["before_travel_mm"])
        self.assertGreater(res["saved_travel_mm"], 100.0)


class TestVisionAndSeam3D(unittest.TestCase):
    def test_vision_demo_aruco_and_multiseam(self) -> None:
        img_bytes, _ = vision_seams.build_demo_vision_image()
        res = vision_seams.detect_vision_seams(img_bytes)
        self.assertTrue(res["scene"]["aruco_detected"])
        self.assertTrue(res["scene"]["image_data_url"].startswith("data:image/jpeg;base64,"))
        self.assertGreaterEqual(len(res["candidate_seams"]), 3)
        for s in res["candidate_seams"]:
            self.assertEqual(s["source"], "vision_image")
            self.assertGreater(s["length_mm"], 40.0)

    def test_geometry_compile_seam_3d_trim_reverse_cutoff(self) -> None:
        recipe = {
            "frame": {"mode": "local_2d", "x": 350.0, "y": 0.0, "z": -13.7},
            "process": {"vel_mm_s": 40.0, "use_makita": True, "cutoff_pct": 90.0, "auto_approach_exit": True, "approach_z_mm": 30.0},
            "objects": [
                {
                    "id": "j1",
                    "type": "seam_3d",
                    "points": [[0, 0, 10], [50, 0, 10], [50, 50, 35]],
                    "reversed": True,
                    "trim_start_mm": 5.0,
                    "trim_end_mm": 5.0,
                    "z_standoff_mm": 2.0,
                }
            ],
        }
        out = compile_recipe(recipe)
        seals = [s for s in out["segments"] if s["kind"] == "seal"]
        tails = [s for s in out["segments"] if s["kind"] == "tail"]
        self.assertEqual(len(seals), 1)
        self.assertEqual(len(tails), 1)
        # Primeiro ponto começa perto de (50, 45, 37) porque foi invertido e recuado 5 mm + standoff 2 mm
        self.assertGreater(seals[0]["points_local"][0][1], 40.0)
        self.assertGreater(seals[0]["points_local"][0][2], 30.0)
        # Aproximação aérea precisa ficar acima do Z máximo + 25 mm
        appr = [s for s in out["segments"] if s["kind"] == "approach"][0]
        self.assertGreater(appr["points_local"][0][2], 50.0)

        validator = SafetyValidator(SafetyLimits())
        validator.validate_trajectory(out["steps"])


class TestSceneHttpEndpoints(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self._tmp.name)
        settings = {
            "transport": "socket",
            "robot_socket_host": "127.0.0.1",
            "robot_socket_port": 0,
            "auth_token": "test-token-cam",
            "simulation": True,
            "audit_log_path": str(tmp_path / "audit.jsonl"),
            "recipes_dir": str(tmp_path / "recipes"),
        }
        self.ctrl = BridgeController(settings)
        self.ctrl.start()
        self.srv = make_http_server(self.ctrl, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.ctrl.stop()
        self.thread.join(timeout=2.0)
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body=None, auth: bool = True):
        url = f"http://127.0.0.1:{self.port}{path}"
        headers = {}
        if auth:
            headers["Authorization"] = "Bearer test-token-cam"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            finally:
                exc.close()

    def test_scene_lifecycle_and_auth(self) -> None:
        code, _ = self._req("GET", "/scene/demos", auth=False)
        self.assertEqual(code, 401)

        code, demos = self._req("GET", "/scene/demos")
        self.assertEqual(code, 200)
        self.assertEqual(len(demos["cad_demos"]), 3)

        code, cad_res = self._req("POST", "/scene/cad", {"demo": "carcaca_multipecas"})
        self.assertEqual(code, 200)
        self.assertEqual(len(cad_res["scene"]["parts"]), 5)
        self.assertGreaterEqual(len(cad_res["candidate_seams"]), 5)

        code, red_res = self._req("POST", "/scene/redetect", {"top_only": True, "min_length_mm": 50.0})
        self.assertEqual(code, 200)
        self.assertTrue(all(s["accessible_top"] for s in red_res["candidate_seams"]))

        code, tr_res = self._req("POST", "/scene/transform", {"dx": 25.0, "dy": -10.0, "dz": 0.0, "auto_ground_z": True})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(tr_res["scene"]["bounds"]["min"][2], 0.0, places=1)

        code, opt_res = self._req("POST", "/scene/optimize-order", {
            "items": [{"id": s["id"], "points": s["points_local"], "closed": s["closed"]} for s in tr_res["candidate_seams"][:3]]
        })
        self.assertEqual(code, 200)
        self.assertEqual(len(opt_res["ordered"]), 3)

        code, vis_res = self._req("POST", "/scene/vision", {"demo": True})
        self.assertEqual(code, 200)
        self.assertTrue(vis_res["scene"]["aruco_detected"])
        self.assertGreaterEqual(len(vis_res["candidate_seams"]), 3)

        code, cur = self._req("GET", "/scene/current")
        self.assertEqual(code, 200)
        self.assertEqual(cur["scene"]["source"], "vision_image")

        code, clr = self._req("DELETE", "/scene")
        self.assertEqual(code, 200)
        self.assertIsNone(clr["scene"])

        # Upload STL base64 real via HTTP
        box = cad_seams._make_box("b", "Caixa", -40, -30, 0, 40, 30, 15)
        b64 = base64.b64encode(_mesh_to_binary_stl(box)).decode("ascii")
        code, up_res = self._req("POST", "/scene/cad", {"files": [{"name": "caixa.stl", "content_b64": b64}]})
        self.assertEqual(code, 200)
        self.assertEqual(len(up_res["scene"]["parts"]), 1)


if __name__ == "__main__":
    unittest.main()
