"""Testes determinísticos do HCR-14 Motion Studio (geometry.py + rotas HTTP + modo --sim)."""
from __future__ import annotations

import json
import math
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridge_server import BridgeController, MotionBusyError, _circle_arc_length, make_http_server  # noqa: E402
from geometry import (  # noqa: E402
    WorkFrame,
    _mat_mul,
    _rotation_matrix_zyx,
    compile_recipe,
    euler_zyx_from_matrix,
    generate_primitive_points,
    parse_geogebra_command,
)
from mock_hcr14_client import MockModbusHCR14  # noqa: E402
from modbus_transport import CMD_BASE_ADDR, CommandAborted  # noqa: E402


def _base_recipe(objects, **extra):
    r = {
        "frame": {"mode": "local_2d", "x": 350.0, "y": 0.0, "z": -13.7},
        "process": {"vel_mm_s": 40.0, "chord_tol_mm": 0.5, "auto_approach_exit": True},
        "objects": objects,
    }
    r.update(extra)
    return r


class TestOrientationMath(unittest.TestCase):
    def _assert_same_rotation(self, a, b, places: int = 6) -> None:
        for i in range(3):
            for j in range(3):
                self.assertAlmostEqual(a[i][j], b[i][j], places=places)

    def test_euler_zyx_roundtrip(self) -> None:
        for rx, ry, rz in [(180, 0, 0), (170, 12, -35), (-25, 40, 120), (10, -80, 5), (0, 0, -179)]:
            m = _rotation_matrix_zyx(rx, ry, rz)
            self._assert_same_rotation(_rotation_matrix_zyx(*euler_zyx_from_matrix(m)), m)

    def test_plane_6d_tcp_is_composed_not_summed(self) -> None:
        """Bico acompanhando plano inclinado: R_base = R_frame · R_tcp (a soma de ângulos erra)."""
        cfg = {"mode": "plane_6d", "rx": 10.0, "ry": -5.0, "rz": 30.0, "tcp_rx": 180.0, "tcp_rz": 45.0,
               "rotate_tcp_with_frame": True}
        rx, ry, rz = WorkFrame(cfg).tcp_orientation()
        expected = _mat_mul(_rotation_matrix_zyx(10.0, -5.0, 30.0), _rotation_matrix_zyx(180.0, 0.0, 45.0))
        # saída arredondada a 0.01° (resolução do registrador x10 é 0.1°): erro de matriz < 2e-4
        self._assert_same_rotation(_rotation_matrix_zyx(rx, ry, rz), expected, places=3)
        # Prova que a fórmula antiga (soma ângulo a ângulo) dava outra orientação
        summed = _rotation_matrix_zyx(190.0, -5.0, 75.0)
        self.assertGreater(max(abs(summed[i][j] - expected[i][j]) for i in range(3) for j in range(3)), 0.05)

    def test_local_2d_tcp_rotation_still_adds_on_z(self) -> None:
        cfg = {"mode": "local_2d", "rz": 30.0, "tcp_rx": 180.0, "tcp_rz": 10.0, "rotate_tcp_with_frame": True}
        rx, ry, rz = WorkFrame(cfg).tcp_orientation()
        self.assertAlmostEqual(abs(rx), 180.0, places=2)
        self.assertAlmostEqual(ry, 0.0, places=2)
        # Rx=180 inverte o sentido de Rz na decomposição: compara pela matriz
        self._assert_same_rotation(
            _rotation_matrix_zyx(rx, ry, rz), _rotation_matrix_zyx(180.0, 0.0, 40.0), places=3
        )


class TestSequenceRepeatAndTimeline(unittest.TestCase):
    def test_repeat_offsets_each_copy(self) -> None:
        out = compile_recipe(
            _base_recipe([{"id": "c1", "type": "circle", "cx": 0, "cy": 0, "radius": 10, "repeat": {"count": 3, "dx": 50}}])
        )
        starts = [s["points_local"][0] for s in out["segments"] if s["kind"] == "seal"]
        self.assertEqual([round(p[0]) for p in starts], [10, 60, 110])
        self.assertEqual(out["metrics"]["instance_count"], 3)
        self.assertEqual(len(out["step_object_ids"]), len(out["steps"]))
        self.assertEqual(set(out["step_object_ids"]), {"c1"})

    def test_loop_whole_sequence_with_layers(self) -> None:
        out = compile_recipe(
            _base_recipe(
                [
                    {"id": "a", "type": "line", "x1": 0, "y1": 0, "x2": 40, "y2": 0},
                    {"id": "b", "type": "circle", "cx": 0, "cy": 30, "radius": 10},
                ],
                loop={"count": 2, "dz": 2.0},
            )
        )
        seals = [s for s in out["segments"] if s["kind"] == "seal"]
        self.assertEqual([(s["object_id"], s["loop_index"]) for s in seals], [("a", 0), ("b", 0), ("a", 1), ("b", 1)])
        self.assertAlmostEqual(seals[2]["points_local"][0][2] - seals[0]["points_local"][0][2], 2.0, places=2)
        # Entre formas, o deslocamento aparece como 'travel' (para a animação) e não colide com a peça
        self.assertTrue(any(s["kind"] == "travel" for s in out["segments"]))
        self.assertEqual(out["warnings"], [])

    def test_rotational_repeat_is_polar_pattern(self) -> None:
        out = compile_recipe(
            _base_recipe([{"id": "p", "type": "line", "x1": 30, "y1": 0, "x2": 60, "y2": 0, "repeat": {"count": 4, "rot_deg": 90}}])
        )
        starts = [s["points_local"][0][:2] for s in out["segments"] if s["kind"] == "seal"]
        expected = [(30, 0), (0, 30), (-30, 0), (0, -30)]
        for got, exp in zip(starts, expected):
            self.assertAlmostEqual(got[0], exp[0], places=2)
            self.assertAlmostEqual(got[1], exp[1], places=2)

    def test_repeat_limits(self) -> None:
        with self.assertRaises(ValueError):
            compile_recipe(_base_recipe([{"type": "circle", "radius": 5, "repeat": {"count": 101}}]))
        with self.assertRaises(ValueError):
            compile_recipe(_base_recipe([{"type": "circle", "radius": 5, "repeat": {"count": 50}}], loop={"count": 10}))

    def test_segments_carry_timing_and_makita_dwell(self) -> None:
        out = compile_recipe(
            _base_recipe([{"type": "line", "x1": 0, "y1": 0, "x2": 100, "y2": 0}], process={"use_makita": True, "pre_press_s": 0.3, "vel_mm_s": 20.0})
        )
        for s in out["segments"]:
            self.assertIn("duration_s", s)
            self.assertIn("vel_mm_s", s)
        dwell = [s for s in out["segments"] if s["kind"] == "dwell"]
        self.assertEqual(len(dwell), 1)
        self.assertAlmostEqual(dwell[0]["duration_s"], 0.3)
        seal = next(s for s in out["segments"] if s["kind"] == "seal")
        self.assertAlmostEqual(seal["duration_s"], 90.0 / 20.0, places=2)

    def test_surface_travel_warning(self) -> None:
        out = compile_recipe(
            _base_recipe(
                [{"type": "line", "x1": 0, "y1": 0, "x2": 10, "y2": 0}, {"type": "line", "x1": 50, "y1": 0, "x2": 60, "y2": 0}],
                process={"auto_approach_exit": False},
            )
        )
        self.assertEqual(len(out["warnings"]), 1)
        self.assertIn("rente à peça", out["warnings"][0])


class TestNativeArcs(unittest.TestCase):
    def test_circle_native_is_two_half_arcs(self) -> None:
        out = compile_recipe(_base_recipe([{"type": "circle", "cx": 0, "cy": 0, "radius": 40, "use_move_arc": True}]))
        arcs = [s for s in out["steps"] if s["cmd"] == "MOVE_ARC"]
        self.assertEqual(len(arcs), 2)
        # 1ª metade: via em 90° (0, 40) e fim em 180° (-40, 0), no frame local deslocado para X=350
        self.assertAlmostEqual(arcs[0]["via_pose"]["x"], 350.0, places=1)
        self.assertAlmostEqual(arcs[0]["via_pose"]["y"], 40.0, places=1)
        self.assertAlmostEqual(arcs[0]["end_pose"]["x"], 310.0, places=1)
        self.assertAlmostEqual(arcs[1]["end_pose"]["x"], 390.0, places=1)

    def test_arc_near_360_is_split(self) -> None:
        pts, native = generate_primitive_points(
            {"type": "arc", "cx": 0, "cy": 0, "radius": 30, "start_deg": 0, "end_deg": 340, "use_move_arc": True}, 0.25
        )
        self.assertEqual(len(native), 2)
        pts2, native2 = generate_primitive_points(
            {"type": "arc", "cx": 0, "cy": 0, "radius": 30, "start_deg": 0, "end_deg": 180, "use_move_arc": True}, 0.25
        )
        self.assertEqual(len(native2), 1)
        self.assertAlmostEqual(native2[0]["via"][1], 30.0, places=2)

    def test_arc_length_estimator_uses_circle(self) -> None:
        semi = _circle_arc_length((50.0, 0.0, 0.0), (0.0, 50.0, 0.0), (-50.0, 0.0, 0.0))
        self.assertAlmostEqual(semi, math.pi * 50.0, places=3)
        straight = _circle_arc_length((0.0, 0.0, 0.0), (5.0, 0.0, 0.0), (10.0, 0.0, 0.0))
        self.assertAlmostEqual(straight, 10.0, places=6)


class TestGeometryEngine(unittest.TestCase):
    def test_circle_chord_error_bound(self) -> None:
        tol = 0.2
        r = 50.0
        pts, _ = generate_primitive_points({"type": "circle", "cx": 0, "cy": 0, "radius": r}, tol)
        self.assertGreaterEqual(len(pts), 16)
        # Sagita máxima de cada corda deve ser <= tol (com folga de arredondamento 0.01 mm)
        for a, b in zip(pts[:-1], pts[1:]):
            mx, my = 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])
            sagitta = r - math.hypot(mx, my)
            self.assertLessEqual(sagitta, tol + 0.02)

    def test_all_primitives_compile(self) -> None:
        recipe = {
            "frame": {"mode": "local_2d", "x": 350.0, "y": 0.0, "z": -13.7, "rz": 0.0},
            "process": {"vel_mm_s": 40.0, "acc_mm_s2": 200.0, "chord_tol_mm": 0.5, "auto_approach_exit": True},
            "objects": [
                {"type": "line", "x1": -40, "y1": 0, "x2": 40, "y2": 0},
                {"type": "rectangle", "cx": 0, "cy": 0, "width": 80, "height": 40, "corner_radius": 8},
                {"type": "circle", "cx": 0, "cy": 0, "radius": 35},
                {"type": "arc", "cx": 0, "cy": 0, "radius": 45, "start_deg": 0, "end_deg": 120, "use_move_arc": True},
                {"type": "ellipse", "cx": 0, "cy": 0, "rx": 60, "ry": 30, "angle_deg": 20},
                {"type": "sine_wave", "x0": -50, "y0": 0, "length": 100, "amplitude": 12, "cycles": 2},
                {"type": "spiral", "cx": 0, "cy": 0, "r_start": 8, "r_end": 32, "turns": 2.0},
                {"type": "polyline_spline", "points": [[-40, -10], [0, 25], [40, -10]], "smooth": True},
                {"type": "zigzag", "x0": -30, "y0": -20, "width": 60, "height": 40, "pitch": 10},
                {"type": "makita", "state": False, "pin": 0},
                {"type": "wait", "seconds": 0.2},
            ],
        }
        out = compile_recipe(recipe)
        self.assertGreater(len(out["steps"]), 40)
        self.assertTrue(any(st["cmd"] == "MOVE_ARC" for st in out["steps"]))
        self.assertGreater(out["metrics"]["seal_length_mm"], 500.0)

    def test_makita_90_percent_cutoff(self) -> None:
        recipe = {
            "frame": {"mode": "local_2d", "x": 350.0, "y": 0.0, "z": -13.7},
            "process": {"use_makita": True, "cutoff_pct": 90.0, "pre_press_s": 0.25, "vel_mm_s": 30.0},
            "objects": [{"type": "line", "x1": 0, "y1": 0, "x2": 100, "y2": 0}],
        }
        out = compile_recipe(recipe)
        cmds = [st["cmd"] for st in out["steps"]]
        self.assertIn("SET_DO", cmds)
        do_steps = [st for st in out["steps"] if st["cmd"] == "SET_DO"]
        self.assertEqual([d["state"] for d in do_steps], [True, False])
        # Deve haver segmento 'seal' (90 mm) e 'tail' (10 mm)
        by_kind = {s["kind"]: s["length_mm"] for s in out["segments"]}
        self.assertAlmostEqual(by_kind["seal"], 90.0, places=1)
        self.assertAlmostEqual(by_kind["tail"], 10.0, places=1)

    def test_workframe_6d_rotation(self) -> None:
        wf = WorkFrame({"mode": "local_2d", "x": 300.0, "y": 100.0, "z": -10.0, "rz": 90.0})
        bx, by, bz = wf.local_to_base_xyz(10.0, 0.0, 5.0)
        self.assertAlmostEqual(bx, 300.0, places=2)
        self.assertAlmostEqual(by, 110.0, places=2)
        self.assertAlmostEqual(bz, -5.0, places=2)

        wf6 = WorkFrame({"mode": "plane_6d", "x": 0.0, "y": 0.0, "z": 100.0, "ry": 90.0})
        bx6, by6, bz6 = wf6.local_to_base_xyz(10.0, 0.0, 0.0)
        self.assertAlmostEqual(bx6, 0.0, places=2)
        self.assertAlmostEqual(bz6, 90.0, places=2)

    def test_geogebra_command_parser(self) -> None:
        c = parse_geogebra_command("Circulo(10, -20, 45)")
        self.assertEqual(c["type"], "circle")
        self.assertEqual((c["cx"], c["cy"], c["radius"]), (10.0, -20.0, 45.0))

        e = parse_geogebra_command("Elipse(0, 0, 60, 30, 15)")
        self.assertEqual((e["type"], e["rx"], e["ry"], e["angle_deg"]), ("ellipse", 60.0, 30.0, 15.0))

        sp = parse_geogebra_command("Spline((0,0), (40,30), (80,0))")
        self.assertEqual(sp["type"], "polyline_spline")
        self.assertEqual(len(sp["points"]), 3)

        with self.assertRaises(ValueError):
            parse_geogebra_command("ComandoInexistente(1,2)")


class TestStudioHTTPAndSim(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.token = "test-studio-token"
        settings = {
            "transport": "modbus",
            "modbus_host": "127.0.0.1",
            "modbus_command_server_host": "127.0.0.1",
            "modbus_command_server_port": 0,
            "modbus_batch_max_poses": 16,
            "auth_token": self.token,
            "speed_override_pct": 100.0,
            "simulation": True,
            "audit_log_path": str(tmp / "audit.jsonl"),
            "recipes_dir": str(tmp / "recipes"),
        }
        self.ctrl = BridgeController(settings)
        self.ctrl.start()
        self.mock = MockModbusHCR14(
            self.ctrl.hub.cmd_server.bound_port,
            signal_hz=40.0,
            script_wait_s=0.0,
            motion_time_scale=0.0,
            batch_enabled=True,
        )
        self.mock.start()
        self.ctrl.hub.client.port = self.mock.robot_port
        self.httpd = make_http_server(self.ctrl, "127.0.0.1", 0)
        self.port = self.httpd.server_address[1]
        self._srv_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._srv_thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.mock.stop()
        self.ctrl.stop()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body=None, headers=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def test_ui_cookie_auth_and_cross_site_block(self) -> None:
        status, hdrs, raw = self._req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"HCR-14 Motion Studio", raw)
        cookie = hdrs.get("Set-Cookie", "").split(";", 1)[0]
        self.assertTrue(cookie.startswith("hcr14_ui="))

        # Loopback same-origin com cookie funciona
        st2, _, body2 = self._req("GET", "/status", headers={"Cookie": cookie})
        self.assertEqual(st2, 200)
        self.assertTrue(json.loads(body2)["simulation"])

        # Cross-site com cookie deve ser bloqueado com 401
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("GET", "/status", headers={"Cookie": cookie, "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()

    def test_compile_violation_and_execute_e2e(self) -> None:
        auth = {"Authorization": f"Bearer {self.token}"}
        # 1. Fora do envelope deve retornar valid=False com violations
        bad_recipe = {
            "frame": {"mode": "base", "z": -13.7},
            "objects": [{"type": "circle", "cx": 950, "cy": 0, "radius": 30}],
        }
        _, _, raw_bad = self._req("POST", "/geometry/compile", {"recipe": bad_recipe}, headers=auth)
        bad = json.loads(raw_bad)
        self.assertFalse(bad["valid"])
        self.assertGreater(len(bad["violations"]), 0)

        # 2. Receita válida: salvar, listar, armar e executar no MockModbusHCR14
        good_recipe = {
            "name": "Circulo Teste",
            "frame": {"mode": "local_2d", "x": 350.0, "y": 0.0, "z": -13.7},
            "process": {"vel_mm_s": 50.0, "chord_tol_mm": 0.5, "auto_approach_exit": True},
            "objects": [{"type": "circle", "cx": 0, "cy": 0, "radius": 40}],
        }
        _, _, raw_save = self._req("POST", "/recipes", {"name": "circulo_teste", "recipe": good_recipe}, headers=auth)
        self.assertEqual(json.loads(raw_save)["slug"], "circulo_teste")

        _, _, raw_list = self._req("GET", "/recipes", headers=auth)
        self.assertEqual(len(json.loads(raw_list)["recipes"]), 1)

        self._req("POST", "/arm", {"armed": True, "operator_confirmed": True}, headers=auth)
        _, _, raw_exec = self._req("POST", "/geometry/execute", {"recipe": good_recipe, "async": True}, headers=auth)
        ex = json.loads(raw_exec)
        self.assertTrue(ex["ok"] and ex["started"])

        # Aguarda concluir
        deadline = time.monotonic() + 8.0
        final_job = None
        while time.monotonic() < deadline:
            _, _, raw_st = self._req("GET", "/status", headers=auth)
            st = json.loads(raw_st)
            final_job = st.get("active_job")
            if final_job and final_job["state"] != "running":
                break
            time.sleep(0.05)
        self.assertIsNotNone(final_job)
        self.assertEqual(final_job["state"], "done")
        self.assertGreater(len(self.mock.executed_poses), 10)
        self.assertIn(6, self.mock.executed_cmds)  # usou MOVE_L_BATCH!

    def test_violation_points_to_the_offending_card(self) -> None:
        recipe = _base_recipe(
            [
                {"id": "ok", "type": "circle", "cx": 0, "cy": 0, "radius": 20},
                {"id": "far", "type": "circle", "cx": 600, "cy": 0, "radius": 20},
            ]
        )
        res = self.ctrl.compile_studio_recipe(recipe)
        self.assertFalse(res["valid"])
        self.assertEqual(res["violating_object_ids"], ["far"])
        self.assertTrue(all(v["object_id"] == "far" for v in res["violations"]))

    # ------------------------------------------------------------------ HTTP hardening
    def _expect_status(self, code: int, method: str, path: str, body=None, headers=None) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req(method, path, body, headers)
        self.assertEqual(ctx.exception.code, code)
        ctx.exception.close()

    def _cookie(self) -> str:
        _, hdrs, _ = self._req("GET", "/")
        return hdrs.get("Set-Cookie", "").split(";", 1)[0]

    def test_security_headers_present(self) -> None:
        _, hdrs, _ = self._req("GET", "/")
        self.assertIn("frame-ancestors 'none'", hdrs.get("Content-Security-Policy", ""))
        self.assertIn("script-src 'self'", hdrs.get("Content-Security-Policy", ""))
        self.assertEqual(hdrs.get("X-Frame-Options"), "DENY")
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")

    def test_dns_rebinding_host_gets_no_cookie_and_no_session(self) -> None:
        cookie = self._cookie()
        evil_host = {"Host": f"evil.example:{self.port}"}
        _, hdrs, _ = self._req("GET", "/", headers=evil_host)
        self.assertNotIn("Set-Cookie", hdrs)
        self._expect_status(401, "GET", "/status", headers={**evil_host, "Cookie": cookie})
        # 'localhost' literal continua válido
        st, _, _ = self._req("GET", "/status", headers={"Host": f"localhost:{self.port}", "Cookie": cookie})
        self.assertEqual(st, 200)

    def test_same_site_and_foreign_origin_are_rejected(self) -> None:
        cookie = self._cookie()
        # localhost:3000 é same-site com 127.0.0.1? Não, mas com localhost:8091 sim — e cookie não isola porta
        self._expect_status(401, "GET", "/status", headers={"Cookie": cookie, "Sec-Fetch-Site": "same-site"})
        self._expect_status(
            401, "POST", "/arm", {"armed": True, "operator_confirmed": True},
            headers={"Cookie": cookie, "Origin": "http://localhost:3000"},
        )
        self.assertFalse(self.ctrl.armed)

    def test_simple_request_csrf_without_json_content_type_is_rejected(self) -> None:
        cookie = self._cookie()
        url = f"http://127.0.0.1:{self.port}/arm"
        data = json.dumps({"armed": True, "operator_confirmed": True}).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST", headers={"Cookie": cookie, "Content-Type": "text/plain"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5.0)
        self.assertEqual(ctx.exception.code, 415)
        ctx.exception.close()
        self.assertFalse(self.ctrl.armed)
        # Mesma requisição com application/json e cookie same-origin funciona
        st, _, _ = self._req("POST", "/arm", {"armed": True, "operator_confirmed": True}, headers={"Cookie": cookie})
        self.assertEqual(st, 200)
        self.assertTrue(self.ctrl.armed)

    def test_non_object_json_body_is_400(self) -> None:
        auth = {"Authorization": f"Bearer {self.token}"}
        url = f"http://127.0.0.1:{self.port}/geometry/compile"
        req = urllib.request.Request(url, data=b"[1,2,3]", method="POST", headers={**auth, "Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5.0)
        self.assertEqual(ctx.exception.code, 400)
        ctx.exception.close()

    def test_config_rejects_null_and_invalid_values_with_400(self) -> None:
        auth = {"Authorization": f"Bearer {self.token}"}
        orig_speed = self.ctrl.speed_override_pct
        orig_batch = self.ctrl.hub.batch_max_poses

        bad_payloads = [
            {"speed_override_pct": None},
            {"speed_override_pct": "not-a-number"},
            {"speed_override_pct": True},
            {"handshake_overhead_s": None},
            {"modbus_batch_max_poses": None},
            {"modbus_batch_max_poses": "abc"},
            {"modbus_batch_max_poses": True},
            {"modbus_batch_max_poses": 3.5},
            {"modbus_batch_max_poses": 99},
            {"batch_max_poses": None},
            {"speed_override_pct": 50.0, "modbus_batch_max_poses": None},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                self._expect_status(400, "POST", "/config", payload, headers=auth)

        # NaN / Infinity via JSON não-padrão também devem retornar 400 (nunca 500 nem gravar NaN)
        url = f"http://127.0.0.1:{self.port}/config"
        for raw_body in (b'{"speed_override_pct": NaN}', b'{"speed_override_pct": Infinity}', b'{"modbus_batch_max_poses": Infinity}'):
            with self.subTest(raw_body=raw_body):
                req = urllib.request.Request(
                    url, data=raw_body, method="POST", headers={**auth, "Content-Type": "application/json"}
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=5.0)
                self.assertEqual(ctx.exception.code, 400)
                ctx.exception.close()

        # Nenhuma mutação parcial após falhas
        self.assertEqual(self.ctrl.speed_override_pct, orig_speed)
        self.assertEqual(self.ctrl.hub.batch_max_poses, orig_batch)

        # Atualização válida continua funcionando
        st, _, raw = self._req(
            "POST", "/config", {"speed_override_pct": 45.0, "modbus_batch_max_poses": 8}, headers=auth
        )
        self.assertEqual(st, 200)
        res = json.loads(raw)
        self.assertEqual(res["speed_override_pct"], 45.0)
        self.assertEqual(res["batch_max_poses"], 8)

    def test_favicon_does_not_return_404(self) -> None:
        status, hdrs, body = self._req("GET", "/favicon.ico")
        self.assertNotEqual(status, 404)
        self.assertIn(status, (200, 204))
        self.assertEqual(hdrs.get("Content-Type"), "image/svg+xml")
        self.assertIn(b"<svg", body)
        self.assertIn("max-age=", hdrs.get("Cache-Control", ""))
        self.assertIn("script-src 'self'", hdrs.get("Content-Security-Policy", ""))


class TestEStopAndConcurrency(unittest.TestCase):
    """Parada por software com lote em voo, rearme prematuro e corrida no /geometry/execute."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.ctrl = BridgeController(
            {
                "transport": "modbus",
                "modbus_host": "127.0.0.1",
                "modbus_command_server_host": "127.0.0.1",
                "modbus_command_server_port": 0,
                "modbus_batch_max_poses": 16,
                "auth_token": "tok",
                "speed_override_pct": 100.0,
                "socket_timeout_s": 5.0,
                "audit_log_path": str(tmp / "audit.jsonl"),
                "recipes_dir": str(tmp / "recipes"),
                "safety": {"z_min_mm": -20.0, "allowed_do_pins": [0], "makita_do_pin": 0},
            }
        )
        self.ctrl.start()
        # Movimento "real" lento: cada pose de 5 mm a 25 mm/s leva ~0.2 s * 0.4 = 0.08 s
        self.mock = MockModbusHCR14(
            self.ctrl.hub.cmd_server.bound_port, signal_hz=50.0, motion_time_scale=0.4, batch_enabled=True
        )
        self.mock.start()
        self.ctrl.hub.client.port = self.mock.robot_port
        self.mock._set_pose([300.0, 200.0, -13.7, 180.0, 0.0, 0.0])
        time.sleep(0.15)
        self.ctrl.set_armed(True, operator_confirmed=True)

    def tearDown(self) -> None:
        self.mock.stop()
        self.ctrl.stop()
        self._tmp.cleanup()

    @staticmethod
    def _moves(n: int, x0: float = 300.0) -> list:
        return [
            {
                "cmd": "MOVE_L",
                "pose": {"x": x0 + 5.0 * (i + 1), "y": 200.0, "z": -13.7, "rx": 180.0, "ry": 0.0, "rz": 0.0},
                "vel_mm_s": 25.0,
                "acc_mm_s2": 150.0,
                "blend_mm": 1.0 if i < n - 1 else 0.0,
            }
            for i in range(n)
        ]

    def test_estop_does_not_overwrite_inflight_batch_and_blocks_rearm(self) -> None:
        steps = [{"cmd": "SET_DO", "pin": 0, "state": True}, *self._moves(16), *self._moves(16, x0=380.0)]
        steps.append({"cmd": "SET_DO", "pin": 0, "state": False})
        errors: list = []

        def _run() -> None:
            try:
                self.ctrl.run_steps(steps, dry_run=False)
            except Exception as exc:
                errors.append(exc)

        t = threading.Thread(target=_run)
        t.start()
        # Espera o 1º lote estar EM VOO: MOVE_L_BATCH (cmd 6) publicado no MB_CMD e ainda sem ACK
        srv = self.ctrl.hub.cmd_server
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not (
            srv.get_register(CMD_BASE_ADDR + 1) == 6 and self.ctrl.hub.channel_busy() and not self.mock.executed_cmds.count(6)
        ):
            time.sleep(0.002)
        self.assertEqual(srv.get_register(CMD_BASE_ADDR + 1), 6)
        self.assertTrue(self.ctrl.hub.channel_busy())

        res = self.ctrl.emergency_stop()
        self.assertFalse(res["armed"])
        self.assertTrue(res["pending_failsafe"])  # não sobrescreveu o MB_CMD em voo
        with self.assertRaises(MotionBusyError):
            self.ctrl.set_armed(True, operator_confirmed=True)  # rearme bloqueado até o lote terminar

        t.join(timeout=10.0)
        self.assertFalse(t.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], CommandAborted)
        # O lote em voo terminou inteiro; o 2º lote NUNCA foi publicado; Makita OFF foi enviado
        self.assertEqual(self.mock.executed_cmds.count(6), 1)
        self.assertEqual(len(self.mock.executed_poses), 16)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and self.mock.dos.get(0, True):
            time.sleep(0.01)
        self.assertFalse(self.mock.dos[0])
        self.assertEqual(self.mock.executed_cmds[1], 6)
        self.assertEqual(self.mock.executed_cmds[2], 4)  # 1º comando após o lote = Makita OFF
        # Depois que o worker solta o lock, o rearme volta a funcionar
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and self.ctrl._motion_lock.locked():
            time.sleep(0.01)
        self.ctrl.set_armed(True, operator_confirmed=True)
        self.assertTrue(self.ctrl.armed)

    def test_estop_idle_turns_makita_off_immediately(self) -> None:
        self.ctrl.run_steps([{"cmd": "SET_DO", "pin": 0, "state": True}], dry_run=False)
        self.assertTrue(self.mock.dos[0])
        res = self.ctrl.emergency_stop()
        self.assertTrue(res["makita_off_confirmed"])
        self.assertFalse(res["pending_failsafe"])
        self.assertFalse(self.mock.dos[0])

    def test_concurrent_execute_only_one_starts(self) -> None:
        recipe = _base_recipe([{"type": "line", "x1": 0, "y1": 0, "x2": 60, "y2": 0}])
        barrier = threading.Barrier(4)
        outcomes: list = []
        lock = threading.Lock()

        def _go() -> None:
            barrier.wait()
            try:
                self.ctrl.execute_studio_recipe(recipe, async_exec=True)
                with lock:
                    outcomes.append("started")
            except MotionBusyError:
                with lock:
                    outcomes.append("busy")

        threads = [threading.Thread(target=_go) for _ in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(timeout=5.0)
        self.assertEqual(sorted(outcomes), ["busy", "busy", "busy", "started"])
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and self.ctrl._motion_lock.locked():
            time.sleep(0.02)
        self.assertEqual(self.ctrl.get_status()["active_job"]["state"], "done")


if __name__ == "__main__":
    unittest.main(verbosity=2)
