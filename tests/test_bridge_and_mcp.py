"""Suíte de testes automatizados (stdlib unittest + compatível com pytest) para hcr14-bridge."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parent.parent
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from bridge_server import BridgeController, MotionBusyError, _trapezoid_time_s, make_http_server  # noqa: E402
from mock_hcr14_client import MockModbusHCR14, MockSocketRobot  # noqa: E402
from modbus_transport import (  # noqa: E402
    ACK_REG_ADDR,
    BATCH_BASE_ADDR,
    CMD_BASE_ADDR,
    STATUS_REG_ADDR,
    LocalModbusCommandServer,
    ModbusRobotHub,
    ModbusTCPClient,
    int16_to_uint16,
    uint16_to_int16,
)
from protocol import Pose6D, decode_response, encode_request  # noqa: E402
from safety import SafetyLimits, SafetyValidator, SafetyViolationError  # noqa: E402


def _http_json(url: str, method: str = "GET", token: str = "", body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8")
        exc.close()
        return exc.code, json.loads(body)


class TestSafetyAndProtocol(unittest.TestCase):
    def test_protocol_roundtrip(self) -> None:
        frame = encode_request("42", "MOVE_L", [588.4, 781.4, -13.7, -179.8, -0.9, -139.6, 150, 300, 0])
        self.assertTrue(frame.startswith("REQ|42|MOVE_L|"))
        req_id, ok, payload = decode_response("RES|42|OK|MOVED_L\n")
        self.assertEqual((req_id, ok, payload), ("42", True, "MOVED_L"))

    def test_safety_allows_bench_negative_z_and_blocks_outliers(self) -> None:
        validator = SafetyValidator(SafetyLimits(z_min_mm=-20.0))
        valid_step = {
            "cmd": "MOVE_L",
            "pose": Pose6D(588.4, 781.4, -13.7, -179.8, -0.9, -139.6).to_dict(),
            "vel_mm_s": 225.0,
            "acc_mm_s2": 450.0,
        }
        validator.validate_step(valid_step)

        too_low = dict(valid_step, pose={**valid_step["pose"], "z": -25.0})
        with self.assertRaises(SafetyViolationError):
            validator.validate_step(too_low)

        bad_do = {"cmd": "SET_DO", "pin": 3, "state": True}
        with self.assertRaises(SafetyViolationError):
            validator.validate_step(bad_do)

        too_fast = dict(valid_step, vel_mm_s=300.0)
        with self.assertRaises(SafetyViolationError):
            validator.validate_step(too_fast)

    def test_int16_conversions(self) -> None:
        for val in (-32768, -1798, -137, 0, 778, 32767):
            self.assertEqual(uint16_to_int16(int16_to_uint16(val)), val)


class TestModbusServerAndHybridE2E(unittest.TestCase):
    def test_local_modbus_server_function_codes(self) -> None:
        srv = LocalModbusCommandServer("127.0.0.1", 0)
        srv.start()
        try:
            cli = ModbusTCPClient("127.0.0.1", srv.bound_port, unit_id=1)
            try:
                cli.write_multiple_registers(128, [778, 1, int16_to_uint16(-137)])
                self.assertEqual(cli.read_int16_registers(128, 3, fc=0x04), [778, 1, -137])
                cli.write_single_register(144, 778)
                self.assertEqual(cli.read_int16_registers(144, 1, fc=0x03), [778])
            finally:
                cli.close()
        finally:
            srv.stop()

    def test_hybrid_modbus_bridge_and_mcp_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            audit_path = Path(tmpdir) / "audit.jsonl"
            # Sobe um controlador Modbus com porta dinâmica e acopla o MockModbusHCR14
            placeholder_settings = {
                "transport": "modbus",
                "modbus_host": "127.0.0.1",
                "modbus_port": 502,
                "modbus_unit_id": 1,
                "modbus_command_server_host": "127.0.0.1",
                "modbus_command_server_port": 0,
                "auth_token": "test-secret-token",
                "socket_timeout_s": 3.0,
                "armed_on_startup": False,
                "audit_log_path": str(audit_path),
                "safety": {"z_min_mm": -20.0, "allowed_do_pins": [0], "makita_do_pin": 0},
            }
            controller = BridgeController(placeholder_settings)
            controller.start()
            mock_robot = MockModbusHCR14(controller.hub.cmd_server.bound_port)
            mock_robot.start()
            # Aponta cliente de telemetria para a porta dinâmica do robô simulado
            controller.hub.client.port = mock_robot.robot_port

            httpd = make_http_server(controller, "127.0.0.1", 0)
            http_port = httpd.server_address[1]
            http_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            http_thread.start()

            try:
                # Aguarda o Rodi simulado iniciar polling
                time.sleep(0.25)
                base_url = f"http://127.0.0.1:{http_port}"
                tok = "test-secret-token"

                code, health = _http_json(f"{base_url}/health")
                self.assertEqual(code, 200)
                self.assertTrue(health["ok"])

                # Sem token -> 401
                code, _ = _http_json(f"{base_url}/status")
                self.assertEqual(code, 401)

                # Com token -> telemetria + polling ativo
                code, status = _http_json(f"{base_url}/status", token=tok)
                self.assertEqual(code, 200)
                self.assertTrue(status["connected"])
                self.assertTrue(status["command_server"]["robot_polling_active"])
                self.assertAlmostEqual(status["live_pose"]["z"], -13.7, places=1)
                self.assertEqual(status["joint_temps_c"], [35, 36, 37, 38, 40, 41])

                # Movimento real desarmado deve falhar (400 SafetyViolationError)
                step_move = {
                    "cmd": "MOVE_L",
                    "pose": {"x": 558.4, "y": 781.4, "z": -13.7, "rx": -179.8, "ry": -0.9, "rz": -139.6},
                    "vel_mm_s": 150.0,
                    "acc_mm_s2": 300.0,
                }
                code, err = _http_json(
                    f"{base_url}/command", "POST", tok, {"step": step_move, "dry_run": False}
                )
                self.assertEqual(code, 400)
                self.assertIn("desarmada", err["error"].lower())

                # Armar sem confirmação humana -> 400
                code, _ = _http_json(
                    f"{base_url}/arm", "POST", tok, {"armed": True, "operator_confirmed": False}
                )
                self.assertEqual(code, 400)

                # Armar com confirmação + executar trajetória via MCP stdio (JSON-RPC 2.0)
                env = os.environ.copy()
                env["HCR14_BRIDGE_URL"] = base_url
                env["HCR14_AUTH_TOKEN"] = tok
                rpc_messages = [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "hcr14_arm_control",
                            "arguments": {"armed": True, "operator_confirmed": True},
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {
                            "name": "hcr14_run_sealing_trajectory",
                            "arguments": {
                                "dry_run": False,
                                "steps": [
                                    {"cmd": "SET_DO", "pin": 0, "state": True},
                                    step_move,
                                    {"cmd": "WAIT", "seconds": 0.05},
                                    {"cmd": "SET_DO", "pin": 0, "state": False},
                                ],
                            },
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {"name": "hcr14_get_pose", "arguments": {}},
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 6,
                        "method": "tools/call",
                        "params": {
                            "name": "hcr14_read_registers",
                            "arguments": {"start_addr": 300, "count": 6},
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "tools/call",
                        "params": {"name": "hcr14_arm_control", "arguments": {"armed": False}},
                    },
                ]
                proc = subprocess.run(
                    [sys.executable, str(BRIDGE_DIR / "mcp_server.py")],
                    input="\n".join(json.dumps(m) for m in rpc_messages) + "\n",
                    text=True,
                    capture_output=True,
                    env=env,
                    timeout=15.0,
                    check=True,
                )
                lines = [json.loads(ln) for ln in proc.stdout.strip().splitlines()]
                self.assertEqual(len(lines), 7)
                # 11 ferramentas (10 canônicas + hcr14_read_registers)
                self.assertEqual(len(lines[1]["result"]["tools"]), 11)
                # Trajetória executada com sucesso
                traj_res = json.loads(lines[3]["result"]["content"][0]["text"])
                self.assertTrue(traj_res["ok"])
                self.assertEqual(traj_res["steps_executed"], 4)
                # Pose atualizada no robô simulado
                pose_res = json.loads(lines[4]["result"]["content"][0]["text"])
                self.assertAlmostEqual(pose_res["live_pose"]["x"], 558.4, places=1)
                # Leitura direta dos registradores de juntas
                reg_res = json.loads(lines[5]["result"]["content"][0]["text"])
                self.assertEqual(reg_res["int16"], [611, -1178, -916, -614, 902, 1108])
                self.assertFalse(mock_robot.dos[0])
            finally:
                httpd.shutdown()
                httpd.server_close()
                mock_robot.stop()
                controller.stop()

    def test_timeout_auto_resets_command_registers(self) -> None:
        """Verifica mitigação do Bug #6: timeout zera REGS[128..145] automaticamente."""
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = {
                "transport": "modbus",
                "modbus_host": "127.0.0.1",
                "modbus_port": 502,
                "modbus_command_server_host": "127.0.0.1",
                "modbus_command_server_port": 0,
                "auth_token": "tok",
                "socket_timeout_s": 0.2,
                "audit_log_path": str(Path(tmpdir) / "audit.jsonl"),
            }
            ctrl = BridgeController(settings)
            ctrl.start()
            try:
                ctrl.set_armed(True, operator_confirmed=True)
                with self.assertRaises(TimeoutError):
                    ctrl.run_steps(
                        [
                            {
                                "cmd": "MOVE_L",
                                "pose": {"x": 500, "y": 500, "z": 100, "rx": 180, "ry": 0, "rz": 0},
                                "vel_mm_s": 100,
                            }
                        ],
                        dry_run=False,
                    )
                self.assertEqual(ctrl.hub.cmd_server.get_register(CMD_BASE_ADDR), 0)
            finally:
                ctrl.stop()

    def test_seq_anticollision_after_bridge_restart(self) -> None:
        """Garante que _next_seq nunca colide com MB_ACK pré-existente no controlador."""
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = {
                "transport": "modbus",
                "modbus_host": "127.0.0.1",
                "modbus_port": 502,
                "modbus_command_server_host": "127.0.0.1",
                "modbus_command_server_port": 0,
                "auth_token": "tok",
                "audit_log_path": str(Path(tmpdir) / "audit.jsonl"),
            }
            ctrl = BridgeController(settings)
            ctrl.start()
            try:
                ctrl.hub._seq = 500
                ctrl.hub.cmd_server.set_registers(ACK_REG_ADDR, [501])
                seq = ctrl.hub._next_seq()
                self.assertNotEqual(seq, 501)
                self.assertEqual(seq, 502)
            finally:
                ctrl.stop()

    def test_single_rtt_bulk_telemetry_and_latency(self) -> None:
        """Verifica telemetria em 1 RTT sobre conexão TCP persistente e mede velocidade."""
        mock = MockModbusHCR14(notebook_cmd_port=0)
        mock.robot_server.start()
        mock._set_pose([588.4, 781.4, -13.7, -179.8, -0.9, -139.6])
        mock._set_joints([61.1, -117.8, -91.6, -61.4, 90.2, 110.8])
        mock.robot_server.set_registers(330, [35, 36, 37, 38, 40, 41])
        cli = ModbusTCPClient("127.0.0.1", mock.robot_port, unit_id=1)
        try:
            t0 = time.perf_counter()
            for _ in range(50):
                telem = cli.read_telemetry_fast()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0 / 50.0
            self.assertEqual(telem["telemetry_mode"], "single_rtt_bulk")
            self.assertAlmostEqual(telem["live_pose"]["z"], -13.7, places=1)
            self.assertEqual(telem["joint_temps_c"], [35, 36, 37, 38, 40, 41])
            self.assertLess(elapsed_ms, 15.0)
        finally:
            cli.close()
            mock.robot_server.stop()

    def test_concurrent_motion_returns_409_conflict(self) -> None:
        """Garante exclusão mútua de movimento físico (HTTP 409 Conflict) contra corrupção de registradores."""
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = {
                "transport": "modbus",
                "modbus_host": "127.0.0.1",
                "modbus_port": 502,
                "modbus_command_server_host": "127.0.0.1",
                "modbus_command_server_port": 0,
                "auth_token": "tok",
                "socket_timeout_s": 2.0,
                "audit_log_path": str(Path(tmpdir) / "audit.jsonl"),
            }
            ctrl = BridgeController(settings)
            ctrl.start()
            httpd = make_http_server(ctrl, "127.0.0.1", 0)
            http_port = httpd.server_address[1]
            t_http = threading.Thread(target=httpd.serve_forever, daemon=True)
            t_http.start()
            try:
                ctrl.set_armed(True, operator_confirmed=True)
                # Dispara WAIT longo em thread 1 ocupando _motion_lock. Espera o lock de fato estar
                # tomado (antes: sleep fixo de 50 ms + urllib lento no Windows = teste intermitente).
                t1_errors: list = []

                def _hold_lock() -> None:
                    try:
                        ctrl.run_steps([{"cmd": "WAIT", "seconds": 1.5}], dry_run=False)
                    except Exception as exc:  # esperado: WAIT abortado pelo disarm
                        t1_errors.append(exc)

                t1 = threading.Thread(target=_hold_lock)
                t1.start()
                deadline = time.monotonic() + 2.0
                while not ctrl._motion_lock.locked() and time.monotonic() < deadline:
                    time.sleep(0.005)
                self.assertTrue(ctrl._motion_lock.locked())
                code, err = _http_json(
                    f"http://127.0.0.1:{http_port}/command",
                    "POST",
                    "tok",
                    {"step": {"cmd": "WAIT", "seconds": 0.05}, "dry_run": False},
                )
                self.assertEqual(code, 409)
                self.assertIn("MotionBusyError", err["error"])
                # disarm acorda o WAIT (interrompível); o failsafe Makita OFF que segue espera até
                # 5 s pelo ACK (aqui não há Rodi conectado), por isso o join folgado.
                ctrl.set_armed(False)
                t1.join(timeout=8.0)
                self.assertFalse(t1.is_alive())
                self.assertEqual(len(t1_errors), 1)
                self.assertIn("interrompido", str(t1_errors[0]))
            finally:
                httpd.shutdown()
                httpd.server_close()
                ctrl.stop()


class TestSocketTransportFallback(unittest.TestCase):
    def test_socket_transport_with_mock_client(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = {
                "transport": "socket",
                "robot_socket_host": "127.0.0.1",
                "robot_socket_port": 0,
                "auth_token": "tok",
                "socket_timeout_s": 3.0,
                "audit_log_path": str(Path(tmpdir) / "audit.jsonl"),
            }
            ctrl = BridgeController(settings)
            ctrl.start()
            mock_sock = MockSocketRobot("127.0.0.1", ctrl.hub.bound_port)
            mock_sock.start()
            try:
                time.sleep(0.15)
                self.assertTrue(ctrl.get_status()["connected"])
                ctrl.set_armed(True, operator_confirmed=True)
                res = ctrl.run_steps(
                    [
                        {
                            "cmd": "MOVE_L",
                            "pose": {"x": 500, "y": 500, "z": 100, "rx": 180, "ry": 0, "rz": 0},
                            "vel_mm_s": 100,
                        }
                    ],
                    dry_run=False,
                )
                self.assertTrue(res["ok"])
                self.assertEqual(mock_sock.pose[0], 500.0)
            finally:
                mock_sock.stop()
                ctrl.stop()


def _modbus_settings(tmpdir: str, **extra) -> dict:
    settings = {
        "transport": "modbus",
        "modbus_host": "127.0.0.1",
        "modbus_command_server_host": "127.0.0.1",
        "modbus_command_server_port": 0,
        "auth_token": "tok",
        "socket_timeout_s": 3.0,
        "audit_log_path": str(Path(tmpdir) / "audit.jsonl"),
        "safety": {"z_min_mm": -20.0, "allowed_do_pins": [0], "makita_do_pin": 0},
    }
    settings.update(extra)
    return settings


def _seal_moves(n: int, blend: float = 1.0) -> list:
    return [
        {
            "cmd": "MOVE_L",
            "pose": {"x": 300.0 + 5.0 * i, "y": 200.0, "z": -13.7, "rx": 180.0, "ry": 0.0, "rz": 0.0},
            "vel_mm_s": 25.0,
            "acc_mm_s2": 150.0,
            "blend_mm": blend if i < n - 1 else 0.0,
        }
        for i in range(n)
    ]


class _MockedController:
    """Context manager: BridgeController + MockModbusHCR14 ligados em portas dinâmicas."""

    def __init__(self, tmpdir: str, **settings_extra) -> None:
        self.ctrl = BridgeController(_modbus_settings(tmpdir, **settings_extra))
        self.mock: MockModbusHCR14

    def __enter__(self):
        self.ctrl.start()
        self.mock = MockModbusHCR14(self.ctrl.hub.cmd_server.bound_port)
        self.mock.start()
        self.ctrl.hub.client.port = self.mock.robot_port
        time.sleep(0.15)
        self.ctrl.set_armed(True, operator_confirmed=True)
        return self.ctrl, self.mock

    def __exit__(self, *exc) -> None:
        self.mock.stop()
        self.ctrl.stop()


class TestBatchProtocolAndFailsafe(unittest.TestCase):
    def test_batch_coalescing_e2e(self) -> None:
        """20 MOVE_L entre SET_DO on/off viram 2 lotes (16 + 4): 4 handshakes em vez de 22."""
        steps = [
            {"cmd": "SET_DO", "pin": 0, "state": True},
            *_seal_moves(20),
            {"cmd": "SET_DO", "pin": 0, "state": False},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            with _MockedController(tmpdir, modbus_batch_max_poses=16) as (ctrl, mock):
                plan = ctrl.run_steps(steps, dry_run=True)
                self.assertEqual(plan["protocol"], "v2_batch")
                self.assertEqual(plan["estimated_handshakes"], 4)
                self.assertEqual(
                    [u["steps"] for u in plan["execution_units"]],
                    [[0, 0], [1, 16], [17, 20], [21, 21]],
                )

                res = ctrl.run_steps(steps, dry_run=False)
                self.assertTrue(res["ok"])
                self.assertEqual(len(res["results"]), len(steps))
                self.assertEqual(mock.executed_cmds, [4, 6, 6, 4])
                xs = [round(p[0], 1) for p in mock.executed_poses]
                self.assertEqual(xs, [300.0 + 5.0 * i for i in range(20)])
                self.assertAlmostEqual(mock.executed_poses[-1][2], -13.7, places=1)
                self.assertFalse(mock.dos[0])
                # Tag de MB_BATCH publicada == seq do último lote
                self.assertEqual(
                    uint16_to_int16(ctrl.hub.cmd_server.get_register(BATCH_BASE_ADDR)),
                    res["results"][-2]["seq"],
                )

    def test_plan_units_breaks_on_precise_stop_and_param_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctrl = BridgeController(_modbus_settings(tmpdir, modbus_batch_max_poses=16))
            m = _seal_moves(6, blend=1.0)
            m[2]["blend_mm"] = 0.0  # parada precisa fecha o lote nela
            m[5]["vel_mm_s"] = 30.0  # mudança de velocidade quebra o lote
            steps = [m[0], m[1], m[2], {"cmd": "WAIT", "seconds": 0.1}, m[3], m[4], m[5]]
            self.assertEqual(ctrl._plan_units(steps), [(0, 3), (3, 4), (4, 6), (6, 7)])
            # v1 (padrão): 1 unidade por passo
            ctrl_v1 = BridgeController(_modbus_settings(tmpdir))
            self.assertEqual(len(ctrl_v1._plan_units(steps)), len(steps))

    def test_batch_capped_by_duration_at_speed_override(self) -> None:
        """Speed=10% e teto de 10 s: orçamento de 1 s a 100% -> <= 20.8 mm por lote (5 poses de 5 mm)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            ctrl = BridgeController(
                _modbus_settings(tmpdir, modbus_batch_max_poses=16, speed_override_pct=10.0, max_command_duration_s=10.0)
            )
            units = ctrl._plan_units(_seal_moves(12))
            self.assertEqual(units[0], (0, 5))
            plan = ctrl.run_steps(_seal_moves(12), dry_run=True)
            self.assertTrue(all(u["estimated_s_at_speed_override"] <= 10.0 + ctrl.handshake_overhead_s for u in plan["execution_units"]))

    def test_err_travels_in_ack_even_with_stale_status(self) -> None:
        """Rodi escreve MB_ACK antes de MB_STATUS: o ERR (ACK = -seq) não pode virar OK."""
        srv = LocalModbusCommandServer("127.0.0.1", 0)
        srv.start()
        cli = ModbusTCPClient("127.0.0.1", srv.bound_port)
        try:
            srv.set_registers(STATUS_REG_ADDR, [0])  # STATUS=OK do comando anterior (desatualizado)

            def rodi_writes() -> None:
                time.sleep(0.03)
                cli.write_single_register(ACK_REG_ADDR, int16_to_uint16(-4242))

            t = threading.Thread(target=rodi_writes)
            t.start()
            self.assertEqual(srv.wait_for_ack(4242, timeout_s=2.0), (-4242, 2))
            t.join()
            # Próximo seq nunca reutiliza |ack|, senão o script recusaria (seq == -ack)
            hub = ModbusRobotHub(cmd_server_host="127.0.0.1", cmd_server_port=0)
            hub.cmd_server = srv
            hub._seq = 4241
            self.assertEqual(hub._next_seq(), 4243)
        finally:
            cli.close()
            srv.stop()

    def test_makita_failsafe_survives_split_http_batches(self) -> None:
        """Pistola ligada no lote N e falha no lote N+1: o failsafe ainda desliga a Makita."""
        with tempfile.TemporaryDirectory() as tmpdir:
            with _MockedController(tmpdir) as (ctrl, mock):
                ctrl.run_steps([{"cmd": "SET_DO", "pin": 0, "state": True}], dry_run=False)
                self.assertTrue(mock.dos[0])
                self.assertTrue(ctrl.get_status()["makita_on"])
                mock.fail_cmds = {1}  # próximo MOVE_L retorna MB_STATUS=2
                with self.assertRaises(RuntimeError):
                    ctrl.run_steps(_seal_moves(1), dry_run=False)
                self.assertFalse(mock.dos[0])
                self.assertFalse(ctrl.get_status()["makita_on"])

    def test_trapezoid_estimator_and_batch_gain(self) -> None:
        # Trapezoidal: 5 mm a 25 mm/s, 150 mm/s² -> d/v + v/a
        self.assertAlmostEqual(_trapezoid_time_s(5.0, 25.0, 150.0), 5.0 / 25.0 + 25.0 / 150.0, places=6)
        # Triangular: segmento menor que v²/a nunca atinge a velocidade de cruzeiro
        self.assertAlmostEqual(_trapezoid_time_s(2.0, 25.0, 150.0), 2.0 * (2.0 / 150.0) ** 0.5, places=6)
        with tempfile.TemporaryDirectory() as tmpdir:
            steps = _seal_moves(40)
            v1 = BridgeController(_modbus_settings(tmpdir)).run_steps(steps, dry_run=True)
            v2 = BridgeController(_modbus_settings(tmpdir, modbus_batch_max_poses=16)).run_steps(
                steps, dry_run=True
            )
            self.assertEqual(v1["estimated_handshakes"], 40)
            self.assertEqual(v2["estimated_handshakes"], 3)
            self.assertLess(v2["estimated_duration_s_at_100pct"], v1["estimated_duration_s_at_100pct"] / 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
