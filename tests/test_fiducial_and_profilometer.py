"""Testes unitários e de integração para referencial fiducial ArUco (0,0,0),
sincronização Eye-in-Hand / Eye-to-Hand / Dual-ArUco e adaptador de Perfilômetro 3D.
"""
from __future__ import annotations

import base64
import io
import json
import math
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import fiducial  # noqa: E402
import profilometer_seams  # noqa: E402
import vision_seams  # noqa: E402
from bridge_server import BridgeController, make_http_server  # noqa: E402
from geometry import compile_recipe  # noqa: E402
from safety import SafetyLimits, SafetyValidator  # noqa: E402


class TestFiducialOriginAndKinematics(unittest.TestCase):
    def test_two_plates_aruco_c0_origin_is_invariant_to_table_shift_and_rotation(self) -> None:
        img0, _ = vision_seams.build_two_plates_demo_image(shift_x_mm=0.0, shift_y_mm=0.0, rot_deg=0.0)
        res0 = vision_seams.detect_vision_seams(
            img0, aruco_size_mm=50.0, origin_mode="fiducial", origin_anchor="c0", marker_id=0
        )
        self.assertTrue(res0["scene"]["aruco_detected"])
        f0 = res0["scene"]["fiducial"]
        self.assertEqual(f0["dictionary"], "DICT_4X4_50")
        self.assertEqual(f0["marker_id"], 0)
        self.assertAlmostEqual(f0["corners_local"][0][0], 0.0, delta=0.25)
        self.assertAlmostEqual(f0["corners_local"][0][1], 0.0, delta=0.25)
        self.assertAlmostEqual(f0["corners_local"][1][0], 50.0, delta=0.5)
        self.assertAlmostEqual(f0["corners_local"][3][1], -50.0, delta=0.5)
        self.assertGreaterEqual(len(res0["candidate_seams"]), 1)

        # Desloca e gira a mesa inteira (+38 mm, -22 mm, +12 deg)
        img1, _ = vision_seams.build_two_plates_demo_image(shift_x_mm=38.0, shift_y_mm=-22.0, rot_deg=12.0)
        res1 = vision_seams.detect_vision_seams(
            img1, aruco_size_mm=50.0, origin_mode="fiducial", origin_anchor="c0", marker_id=0
        )
        self.assertTrue(res1["scene"]["aruco_detected"])
        self.assertGreaterEqual(len(res1["candidate_seams"]), 1)

        s0 = max(res0["candidate_seams"], key=lambda s: s["length_mm"])
        s1 = max(res1["candidate_seams"], key=lambda s: s["length_mm"])
        pts0 = np.asarray(s0["points_local"], dtype=np.float64)
        pts1 = np.asarray(s1["points_local"], dtype=np.float64)
        # Placas/fendas no quadrante da bancada relativo ao canto ArUco C0 (X > 0, Y < 0), centradas na mesa
        self.assertTrue(np.all(pts0[:, 0] > 60.0))
        self.assertTrue(np.all(pts0[:, 1] < -60.0))
        # Centro geométrico (bbox) da fenda no frame {M} deve permanecer invariante (< 3.0 mm mesmo sob rotação de 12° e braço de ~470 mm)
        c0_bbox = 0.5 * (pts0.min(axis=0) + pts0.max(axis=0))
        c1_bbox = 0.5 * (pts1.min(axis=0) + pts1.max(axis=0))
        self.assertAlmostEqual(float(c0_bbox[0]), 185.0, delta=6.0)
        self.assertAlmostEqual(float(c0_bbox[1]), -435.0, delta=6.0)
        self.assertLess(float(np.linalg.norm(c0_bbox - c1_bbox)), 3.0)
        self.assertAlmostEqual(s0["length_mm"], s1["length_mm"], delta=3.0)

    def test_right_handed_so3_and_mount_modes(self) -> None:
        T_sm = fiducial.pose_to_matrix({"x": 10.0, "y": -20.0, "z": 400.0, "rx": 180.0, "ry": 0.0, "rz": 5.0})
        self.assertAlmostEqual(float(np.linalg.det(T_sm[:3, :3])), 1.0, places=5)

        cfg = fiducial.merge_fiducial_config({
            "mount_mode": "eye_in_hand",
            "planar_lock": True,
            "lock_z": True,
            "table_z_mm": -13.7,
            "max_shift_mm": 120.0,
            "sensor_pose": {"x": 0.0, "y": 50.0, "z": -60.0, "rx": 0.0, "ry": 0.0, "rz": 0.0},
        })
        robot_tcp = {"x": 350.0, "y": 0.0, "z": 360.0, "rx": 180.0, "ry": 0.0, "rz": 0.0}
        ref = {"x": 340.0, "y": 30.0, "z": -13.7, "rz": 0.0}
        out = fiducial.compute_base_to_marker(T_sm, cfg, robot_tcp_pose=robot_tcp, reference_plane=ref)
        self.assertTrue(out["safety_ok"])
        self.assertEqual(out["plane"]["mode"], "local_2d")
        self.assertAlmostEqual(out["plane"]["rx"], 0.0, places=3)
        self.assertAlmostEqual(out["plane"]["ry"], 0.0, places=3)
        self.assertAlmostEqual(out["plane"]["z"], -13.7, places=3)
        self.assertAlmostEqual(float(np.linalg.det(out["T_base_marker"][:3, :3])), 1.0, places=5)
        self.assertIsNotNone(out["delta"])

        # Eye-to-Hand
        cfg_eth = fiducial.merge_fiducial_config({
            "mount_mode": "eye_to_hand",
            "planar_lock": False,
            "lock_z": False,
            "sensor_pose": {"x": 350.0, "y": 0.0, "z": 420.0, "rx": 180.0, "ry": 0.0, "rz": 0.0},
        })
        out_eth = fiducial.compute_base_to_marker(T_sm, cfg_eth)
        self.assertEqual(out_eth["plane"]["mode"], "plane_6d")
        self.assertAlmostEqual(out_eth["plane"]["z"], 20.0, delta=0.5)

        # Dual-ArUco
        cfg_dual = fiducial.merge_fiducial_config({
            "mount_mode": "dual_aruco",
            "planar_lock": True,
            "lock_z": True,
            "table_z_mm": -13.7,
            "fixed_marker_base_pose": {"x": 200.0, "y": -100.0, "z": -13.7, "rx": 0.0, "ry": 0.0, "rz": 0.0},
        })
        T_sf = fiducial.pose_to_matrix({"x": -100.0, "y": -80.0, "z": 400.0, "rx": 180.0, "ry": 0.0, "rz": 0.0})
        out_dual = fiducial.compute_base_to_marker(T_sm, cfg_dual, T_sensor_fixed_marker=T_sf)
        self.assertTrue(out_dual["safety_ok"])

        # Guardrail max_shift_mm
        far_ref = {"x": -100.0, "y": -200.0, "z": -13.7, "rz": 0.0}
        blocked = fiducial.compute_base_to_marker(T_sm, cfg, robot_tcp_pose=robot_tcp, reference_plane=far_ref)
        self.assertFalse(blocked["safety_ok"])


class TestProfilometerAdapter(unittest.TestCase):
    def test_demo_profilometer_detects_groove_with_real_z_and_compiles(self) -> None:
        scan = profilometer_seams.build_demo_profilometer_scan(warp_z_mm=2.2)
        res = profilometer_seams.detect_profilometer_seams(scan["points_xyz"])
        self.assertEqual(res["scene"]["source"], "profilometer_3d")
        self.assertTrue(res["scene"]["fiducial"]["detected"])
        self.assertGreaterEqual(len(res["candidate_seams"]), 1)

        seam = res["candidate_seams"][0]
        self.assertEqual(seam["source"], "profilometer_3d")
        self.assertGreater(seam["length_mm"], 80.0)
        # Placas e fenda estritamente no quadrante útil da mesa (X > 0, Y < 0 relativo ao ArUco C0)
        b_min = res["scene"]["bounds"]["min"]
        b_max = res["scene"]["bounds"]["max"]
        self.assertGreater(b_min[0], 50.0)
        self.assertLess(b_max[1], -60.0)
        zs = [p[2] for p in seam["points_local"]]
        self.assertGreater(max(zs) - min(zs), 0.3)

        recipe = {
            "frame": {"mode": "local_2d", "x": 350.0, "y": 0.0, "z": -13.7, "rz": 0.0},
            "process": {"vel_mm_s": 40.0, "use_makita": True, "auto_approach_exit": True, "approach_z_mm": 25.0},
            "objects": [{
                "id": "p1",
                "type": "seam_3d",
                "points": seam["points_local"],
                "normals": seam["normals_local"],
                "z_standoff_mm": 1.0,
            }],
        }
        compiled = compile_recipe(recipe)
        SafetyValidator(SafetyLimits()).validate_trajectory(compiled["steps"])

    def test_parse_csv_and_npy_point_clouds(self) -> None:
        scan = profilometer_seams.build_demo_profilometer_scan(warp_z_mm=1.5)
        pts = scan["points_xyz"]

        # CSV com cabeçalho
        csv_lines = ["x,y,z"] + [f"{r[0]:.3f},{r[1]:.3f},{r[2]:.3f}" for r in pts]
        parsed_csv = profilometer_seams.parse_profilometer_file("\n".join(csv_lines).encode("utf-8"), "mesa.csv")
        self.assertEqual(parsed_csv.shape, pts.shape)

        # NPY
        buf = io.BytesIO()
        np.save(buf, pts)
        parsed_npy = profilometer_seams.parse_profilometer_file(buf.getvalue(), "mesa.npy")
        self.assertEqual(parsed_npy.shape, pts.shape)


class TestFiducialAndProfilometerHttp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self._tmp.name)
        settings = {
            "transport": "socket",
            "robot_socket_host": "127.0.0.1",
            "robot_socket_port": 0,
            "auth_token": "test-token-fid",
            "simulation": True,
            "audit_log_path": str(tmp_path / "audit.jsonl"),
            "recipes_dir": str(tmp_path / "recipes"),
            "planes_path": str(tmp_path / "planes.json"),
            "fiducial_config_path": str(tmp_path / "fiducial_config.json"),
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
            headers["Authorization"] = "Bearer test-token-fid"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            finally:
                exc.close()

    def test_fiducial_routes_sync_and_profilometer_e2e(self) -> None:
        code, _ = self._req("GET", "/fiducial/config", auth=False)
        self.assertEqual(code, 401)

        code, cfg_res = self._req("GET", "/fiducial/config")
        self.assertEqual(code, 200)
        self.assertEqual(cfg_res["config"]["mount_mode"], "eye_in_hand")
        self.assertEqual(cfg_res["config"]["marker_size_mm"], 50.0)

        code, upd = self._req("POST", "/fiducial/config", {
            "marker_size_mm": 49.8,
            "planar_lock": True,
            "max_shift_mm": 200.0,
        })
        self.assertEqual(code, 200)
        self.assertEqual(upd["config"]["marker_size_mm"], 49.8)

        # Carrega cena de 2 placas + ArUco e sincroniza o plano via Eye-in-Hand com pose simulada do robô
        code, vis_res = self._req("POST", "/scene/vision", {"demo": "two_plates"})
        self.assertEqual(code, 200)
        self.assertTrue(vis_res["scene"]["aruco_detected"])
        self.assertTrue(vis_res["scene"]["fiducial"]["detected"])
        self.assertGreaterEqual(len(vis_res["candidate_seams"]), 1)

        code, sync1 = self._req("POST", "/fiducial/sync-plane", {
            "robot_pose": {"x": 350.0, "y": 0.0, "z": 380.0, "rx": 180.0, "ry": 0.0, "rz": 0.0},
            "force": True,
        })
        self.assertEqual(code, 200)
        self.assertTrue(sync1["applied"])
        self.assertEqual(sync1["plane"]["name"], "Plano ArUco (Auto)")

        # Simula deslocamento da mesa no estúdio sobre o plano já sincronizado
        code, sync_sim = self._req("POST", "/fiducial/sync-plane", {
            "simulate_table_shift": {"dx": 35.0, "dy": -15.0, "dz": 0.0, "drz": 4.0},
        })
        self.assertEqual(code, 200)
        self.assertAlmostEqual(sync_sim["delta"]["dx"], 35.0, places=2)
        self.assertAlmostEqual(sync_sim["delta"]["drz"], 4.0, places=2)
        expected_rz = ((sync1["plane"]["rz"] + 4.0 + 180.0) % 360.0) - 180.0
        self.assertAlmostEqual(sync_sim["plane"]["rz"], expected_rz, places=2)

        # Carrega cena de perfilômetro
        code, prof_res = self._req("POST", "/scene/profilometer", {"demo": True})
        self.assertEqual(code, 200)
        self.assertEqual(prof_res["scene"]["source"], "profilometer_3d")
        self.assertGreaterEqual(len(prof_res["candidate_seams"]), 1)

    def test_redetect_dispatches_per_mode_without_resending_input(self) -> None:
        # Perfilômetro: a nuvem fica no servidor; só os parâmetros 3D mudam
        code, prof = self._req("POST", "/scene/profilometer", {"demo": True, "min_depth_mm": 0.6})
        self.assertEqual(code, 200)
        self.assertEqual(prof["scene"]["detect_opts"]["min_depth_mm"], 0.6)
        n_default = len(prof["candidate_seams"])
        self.assertGreaterEqual(n_default, 1)

        code, strict = self._req("POST", "/scene/redetect", {"min_depth_mm": 20.0})
        self.assertEqual(code, 200)
        self.assertEqual(strict["scene"]["source"], "profilometer_3d")
        self.assertEqual(strict["scene"]["detect_opts"]["min_depth_mm"], 20.0)
        self.assertEqual(len(strict["candidate_seams"]), 0)  # fenda tem ~4 mm de profundidade

        code, back = self._req("POST", "/scene/redetect", {"min_depth_mm": 0.6})
        self.assertEqual(code, 200)
        self.assertEqual(len(back["candidate_seams"]), n_default)

        # Câmera: a foto (demo) fica no servidor; reprocessa com novo contraste sem reenviar
        code, vis = self._req("POST", "/scene/vision", {"demo": "two_plates", "threshold_c": 8})
        self.assertEqual(code, 200)
        code, vis2 = self._req("POST", "/scene/redetect", {"threshold_c": 12, "min_length_mm": 20})
        self.assertEqual(code, 200)
        self.assertEqual(vis2["scene"]["source"], "vision_image")
        self.assertEqual(vis2["scene"]["vision_opts"]["threshold_c"], 12.0)
        self.assertEqual(vis2["scene"]["vision_opts"]["min_length_mm"], 20.0)
        self.assertTrue(vis2["scene"]["aruco_detected"])

        # Sem cena: erro legível em vez de 500
        self._req("DELETE", "/scene")
        code, err = self._req("POST", "/scene/redetect", {})
        self.assertEqual(code, 400)
        self.assertIn("Nenhuma", err["error"])

    def test_effector_baumer_assembly_obj_and_default_sensor_pose(self) -> None:
        import cad_seams

        obj_path = ROOT / "samples" / "efetuador_makita_baumer.obj"
        self.assertTrue(obj_path.exists())
        parts = cad_seams.parse_obj(obj_path.read_bytes(), obj_path.name)
        names = [p.name for p in parts]
        self.assertEqual(
            names,
            ["Efetuador_N1", "Efetuador_N2_Camera", "Camera_Baumer_VAX32C", "Pistola_Makita_DCG180"],
        )
        cfg = fiducial.default_fiducial_config()
        sp = cfg["sensor_pose"]
        self.assertAlmostEqual(sp["x"], -100.0, places=2)
        self.assertAlmostEqual(sp["y"], 0.0, places=2)
        self.assertAlmostEqual(sp["z"], -62.0, places=2)


if __name__ == "__main__":
    unittest.main()
