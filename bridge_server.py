"""Servidor Ponte (HTTP REST :8080 + Modbus TCP :502 / Socket TCP :7001) para o Hanwha HCR-14."""
from __future__ import annotations

import argparse
import json
import math
import socket
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

from modbus_transport import ModbusRobotHub
from protocol import decode_response, encode_request, step_to_ascii_args
from safety import SafetyLimits, SafetyValidator, SafetyViolationError


class MotionBusyError(RuntimeError):
    """Levantada quando já existe uma trajetória ou movimento físico em execução."""


class RobotSocketHub:
    """Transporte legado via Socket TCP (usado para testes offline com mock_hcr14_client.py)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 7001, timeout_s: float = 30.0) -> None:
        self.host = host
        self.port = int(port)
        self.timeout_s = float(timeout_s)
        self._sock: Optional[socket.socket] = None
        self._client_conn: Optional[socket.socket] = None
        self._client_addr: Optional[str] = None
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._req_counter = 0
        self.bound_port: int = self.port

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(2)
        sock.settimeout(0.5)
        self._sock = sock
        self.bound_port = sock.getsockname()[1]
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._accept_loop, name="RobotSocketHub", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        with self._lock:
            if self._client_conn is not None:
                try:
                    self._client_conn.close()
                except OSError:
                    pass
                self._client_conn = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while not self._stop_evt.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.settimeout(self.timeout_s)
            with self._lock:
                if self._client_conn is not None:
                    try:
                        self._client_conn.close()
                    except OSError:
                        pass
                self._client_conn = conn
                self._client_addr = f"{addr[0]}:{addr[1]}"

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            connected = self._client_conn is not None
            peer = self._client_addr
        return {
            "transport": "socket",
            "socket_endpoint": f"{self.host}:{self.bound_port}",
            "connected": connected,
            "peer": peer,
        }

    def execute_step(self, step: Dict[str, Any], timeout_s: Optional[float] = None) -> Dict[str, Any]:
        cmd, args = step_to_ascii_args(step)
        with self._io_lock:
            with self._lock:
                conn = self._client_conn
            if conn is None:
                raise ConnectionError("Nenhum cliente Socket TCP do HCR-14 conectado.")
            self._req_counter += 1
            req_id = str(self._req_counter)
            frame = encode_request(req_id, cmd, args)
            conn.settimeout(timeout_s if timeout_s is not None else self.timeout_s)
            conn.sendall(frame.encode("utf-8"))
            buf = bytearray()
            while b"\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    with self._lock:
                        self._client_conn = None
                    raise ConnectionError("Cliente Socket TCP desconectou durante a resposta.")
                buf.extend(chunk)
            line = buf.split(b"\n", 1)[0].decode("utf-8", errors="replace")
            r_id, ok, payload = decode_response(line)
            if r_id != req_id:
                raise RuntimeError(f"ID de resposta divergente: esperado {req_id}, recebido {r_id}.")
            if not ok:
                raise RuntimeError(f"Erro do robô em {cmd}: {payload}")
            return {"ok": True, "cmd": cmd, "req_id": req_id, "payload": payload}


class BridgeController:
    """Camada de estado, segurança, failsafe da Makita e auditoria JSONL."""

    def __init__(self, settings: Dict[str, Any]) -> None:
        self.settings = settings
        self.auth_token = str(settings["auth_token"])
        self.limits = SafetyLimits.from_dict(settings.get("safety", {}))
        self.validator = SafetyValidator(self.limits)
        self.armed = bool(settings.get("armed_on_startup", False))
        self._lock = threading.Lock()
        self._motion_lock = threading.Lock()
        self.audit_log_path = Path(settings.get("audit_log_path", "logs/bridge_audit.jsonl"))
        self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)

        transport = str(settings.get("transport", "modbus")).lower()
        if transport == "modbus":
            self.hub: Any = ModbusRobotHub(
                robot_host=str(settings.get("modbus_host", "192.168.1.104")),
                robot_port=int(settings.get("modbus_port", 502)),
                unit_id=int(settings.get("modbus_unit_id", 1)),
                cmd_server_host=str(settings.get("modbus_command_server_host", "0.0.0.0")),
                cmd_server_port=int(settings.get("modbus_command_server_port", 502)),
                command_timeout_s=float(settings.get("socket_timeout_s", 30.0)),
            )
        elif transport == "socket":
            self.hub = RobotSocketHub(
                host=str(settings.get("robot_socket_host", "127.0.0.1")),
                port=int(settings.get("robot_socket_port", 7001)),
                timeout_s=float(settings.get("socket_timeout_s", 30.0)),
            )
        else:
            raise ValueError(f"Transporte inválido: {transport!r}. Use 'modbus' ou 'socket'.")

    def start(self) -> None:
        self.hub.start()

    def stop(self) -> None:
        self.hub.stop()

    def audit(self, event: str, **fields: Any) -> None:
        entry = {
            "ts": datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"),
            "event": event,
            **fields,
        }
        with self._lock:
            with self.audit_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def get_status(self) -> Dict[str, Any]:
        hub_status = self.hub.get_status()
        return {
            "ok": True,
            "armed": self.armed,
            "safety_limits": self.limits.to_dict(),
            **hub_status,
        }

    def set_armed(self, armed: bool, operator_confirmed: bool = False) -> Dict[str, Any]:
        if armed and not operator_confirmed:
            raise SafetyViolationError(
                "Para armar o robô é obrigatório operator_confirmed=true após confirmação humana."
            )
        self.armed = bool(armed)
        self.audit("arm_change", armed=self.armed, operator_confirmed=bool(operator_confirmed))
        return {"ok": True, "armed": self.armed}

    def emergency_stop(self) -> Dict[str, Any]:
        errors: List[str] = []
        try:
            self.hub.execute_step({"cmd": "STOP"}, timeout_s=5.0)
        except Exception as exc:
            errors.append(f"STOP: {exc}")
        try:
            self.hub.execute_step(
                {"cmd": "SET_DO", "pin": self.limits.makita_do_pin, "state": False},
                timeout_s=5.0,
            )
        except Exception as exc:
            errors.append(f"MAKITA_OFF: {exc}")
        self.armed = False
        self.audit("emergency_stop", errors=errors)
        return {"ok": len(errors) == 0, "armed": False, "errors": errors}

    def _estimate_duration_s(self, steps: List[Dict[str, Any]]) -> float:
        """Estima duração mínima da trajetória (a Speed=100%) + overhead de handshake 10 Hz."""
        total = 0.0
        prev_xyz: Optional[tuple[float, float, float]] = None
        for st in steps:
            cmd = str(st.get("cmd", "")).upper()
            if cmd == "WAIT":
                total += float(st.get("seconds", 0.0))
            elif cmd == "MOVE_L":
                p = st["pose"]
                cur = (float(p["x"]), float(p["y"]), float(p["z"]))
                vel = max(float(st.get("vel_mm_s", 50.0)), 1.0)
                if prev_xyz is not None:
                    total += math.dist(prev_xyz, cur) / vel
                total += 0.15  # overhead médio de handshake Modbus 10 Hz
                prev_xyz = cur
            elif cmd == "MOVE_ARC":
                p = st["end_pose"]
                v = st["via_pose"]
                vel = max(float(st.get("vel_mm_s", 50.0)), 1.0)
                p_xyz = (float(p["x"]), float(p["y"]), float(p["z"]))
                v_xyz = (float(v["x"]), float(v["y"]), float(v["z"]))
                if prev_xyz is not None:
                    total += (math.dist(prev_xyz, v_xyz) + math.dist(v_xyz, p_xyz)) / vel
                total += 0.15
                prev_xyz = p_xyz
            elif cmd in ("MOVE_J", "SET_DO", "STOP"):
                total += 0.20
        return round(total, 2)

    def run_steps(self, steps: List[Dict[str, Any]], dry_run: bool = True) -> Dict[str, Any]:
        self.validator.validate_trajectory(steps)
        ascii_preview = [
            encode_request(str(i + 1), *step_to_ascii_args(st)).strip()
            for i, st in enumerate(steps)
        ]

        if dry_run:
            est_s = self._estimate_duration_s(steps)
            self.audit("dry_run_trajectory", steps=len(steps))
            resp: Dict[str, Any] = {
                "ok": True,
                "dry_run": True,
                "steps_validated": len(steps),
                "estimated_duration_s_at_100pct": est_s,
                "preview": ascii_preview,
            }
            if est_s > 45.0:
                resp["timeout_warning"] = (
                    f"Duração estimada ({est_s}s a Speed=100%) próxima ou acima do limite HTTP de 60s. "
                    "Divida em lotes menores (e lembre que Speed=10% no Teach Pendant multiplica o tempo por ~10x)."
                )
            return resp

        only_read = all(str(st.get("cmd", "")).upper() == "GET_POSE" for st in steps)
        if not only_read and not self.armed:
            raise SafetyViolationError(
                "Ponte desarmada (armed=false). Execute dry_run=true e arme com confirmação humana antes."
            )

        if only_read:
            results = [{"step_index": idx, **self.hub.execute_step(step)} for idx, step in enumerate(steps)]
            return {"ok": True, "dry_run": False, "steps_executed": len(steps), "results": results}

        if not self._motion_lock.acquire(blocking=False):
            raise MotionBusyError(
                "Já existe um movimento ou trajetória física em execução. Aguarde concluir ou acione /stop."
            )

        results: List[Dict[str, Any]] = []
        makita_on = False
        try:
            for idx, step in enumerate(steps):
                res = self.hub.execute_step(step)
                results.append({"step_index": idx, **res})
                if (
                    str(step.get("cmd", "")).upper() == "SET_DO"
                    and int(step.get("pin", -1)) == self.limits.makita_do_pin
                ):
                    makita_on = bool(step.get("state"))
            self.audit("execute_trajectory_ok", steps=len(steps))
            return {"ok": True, "dry_run": False, "steps_executed": len(steps), "results": results}
        except Exception as exc:
            failsafe_ok = False
            if makita_on:
                try:
                    self.hub.execute_step(
                        {"cmd": "SET_DO", "pin": self.limits.makita_do_pin, "state": False},
                        timeout_s=5.0,
                    )
                    failsafe_ok = True
                except Exception:
                    failsafe_ok = False
            self.audit(
                "execute_trajectory_error",
                error=str(exc),
                makita_failsafe_off=failsafe_ok,
            )
            raise
        finally:
            self._motion_lock.release()

    def read_raw_registers(self, start_addr: int, count: int, fc: int = 0x03) -> Dict[str, Any]:
        if not isinstance(self.hub, ModbusRobotHub):
            raise NotImplementedError("Leitura direta de registradores disponível apenas em modo modbus.")
        raw_u16 = self.hub.client.read_registers(start_addr, count, fc=fc)
        raw_i16 = [v - 65536 if v >= 32768 else v for v in raw_u16]
        return {
            "ok": True,
            "start_addr": start_addr,
            "count": count,
            "fc": f"0x{fc:02X}",
            "uint16": raw_u16,
            "int16": raw_i16,
        }


def make_http_server(controller: BridgeController, host: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status_code: int, payload: Dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _check_auth(self) -> bool:
            auth = self.headers.get("Authorization", "")
            if auth != f"Bearer {controller.auth_token}":
                self._send_json(401, {"ok": False, "error": "Unauthorized: Bearer token inválido."})
                return False
            return True

        def _read_json(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._send_json(200, {"ok": True, "service": "hcr14-bridge"})
                return
            if not self._check_auth():
                return
            try:
                if self.path == "/status":
                    self._send_json(200, controller.get_status())
                    return
                self._send_json(404, {"ok": False, "error": f"Rota não encontrada: {self.path}"})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            try:
                body = self._read_json()
                if self.path == "/arm":
                    res = controller.set_armed(
                        armed=bool(body.get("armed", True)),
                        operator_confirmed=bool(body.get("operator_confirmed", False)),
                    )
                    self._send_json(200, res)
                    return
                if self.path == "/disarm":
                    self._send_json(200, controller.set_armed(armed=False, operator_confirmed=False))
                    return
                if self.path == "/stop":
                    self._send_json(200, controller.emergency_stop())
                    return
                if self.path == "/command":
                    step = body["step"]
                    dry_run = bool(body.get("dry_run", True))
                    self._send_json(200, controller.run_steps([step], dry_run=dry_run))
                    return
                if self.path == "/trajectory":
                    steps = body["steps"]
                    dry_run = bool(body.get("dry_run", True))
                    self._send_json(200, controller.run_steps(steps, dry_run=dry_run))
                    return
                if self.path == "/registers/read":
                    start = int(body["start_addr"])
                    count = int(body.get("count", 6))
                    fc = int(body.get("fc", 3))
                    self._send_json(200, controller.read_raw_registers(start, count, fc=fc))
                    return
                self._send_json(404, {"ok": False, "error": f"Rota não encontrada: {self.path}"})
            except SafetyViolationError as exc:
                self._send_json(400, {"ok": False, "error": f"SafetyViolationError: {exc}"})
            except MotionBusyError as exc:
                self._send_json(409, {"ok": False, "error": f"MotionBusyError: {exc}"})
            except NotImplementedError as exc:
                self._send_json(501, {"ok": False, "error": str(exc)})
            except TimeoutError as exc:
                self._send_json(504, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

    return ThreadingHTTPServer((host, port), Handler)


def load_settings(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    default_cfg = Path(__file__).parent / "bridge_settings.json"
    parser = argparse.ArgumentParser(description="Servidor Ponte Hanwha HCR-14 (HTTP REST + Modbus/Socket)")
    parser.add_argument("--config", type=Path, default=default_cfg, help="Caminho para arquivo JSON de configuração.")
    args = parser.parse_args()

    settings = load_settings(args.config)
    controller = BridgeController(settings)
    controller.start()

    http_host = str(settings.get("bridge_http_host", "127.0.0.1"))
    http_port = int(settings.get("bridge_http_port", 8080))
    httpd = make_http_server(controller, http_host, http_port)

    print(f"[hcr14-bridge] HTTP REST ativo em http://{http_host}:{http_port}")
    if settings.get("transport", "modbus") == "modbus":
        print(
            f"[hcr14-bridge] Modbus cliente -> {settings.get('modbus_host')}:{settings.get('modbus_port')} | "
            f"Modbus command server -> {settings.get('modbus_command_server_host')}:{settings.get('modbus_command_server_port')}"
        )
    else:
        print(
            f"[hcr14-bridge] Socket TCP -> {settings.get('robot_socket_host')}:{settings.get('robot_socket_port')}"
        )

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[hcr14-bridge] Encerrando servidor ponte...")
    finally:
        httpd.server_close()
        controller.stop()


if __name__ == "__main__":
    main()
