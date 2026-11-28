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
from typing import Any, Dict, List, Optional, Tuple

from modbus_transport import ModbusRobotHub
from protocol import decode_response, encode_request, step_to_ascii_args
from safety import SafetyLimits, SafetyValidator, SafetyViolationError


class MotionBusyError(RuntimeError):
    """Levantada quando já existe uma trajetória ou movimento físico em execução."""


def _trapezoid_time_s(dist_mm: float, vel_mm_s: float, acc_mm_s2: float) -> float:
    """Tempo de um movimento repouso->repouso com perfil trapezoidal de velocidade.

    Rampa de aceleração + desaceleração consome v²/a de distância; se o segmento for mais
    curto que isso, o perfil vira triangular e a velocidade de cruzeiro nunca é atingida.
    """
    if dist_mm <= 0.0:
        return 0.0
    vel = max(vel_mm_s, 1e-6)
    if acc_mm_s2 <= 0.0:
        return dist_mm / vel
    ramp_mm = vel * vel / acc_mm_s2
    if dist_mm >= ramp_mm:
        return dist_mm / vel + vel / acc_mm_s2
    return 2.0 * math.sqrt(dist_mm / acc_mm_s2)


def _xyz(pose: Dict[str, Any]) -> Tuple[float, float, float]:
    return (float(pose["x"]), float(pose["y"]), float(pose["z"]))


def _batch_key(step: Dict[str, Any]) -> Optional[Tuple[float, float, float]]:
    """(vel, acc, blend) de um MOVE_L, ou None para qualquer outro comando."""
    if str(step.get("cmd", "")).upper() != "MOVE_L":
        return None
    return (
        float(step["vel_mm_s"]),
        float(step.get("acc_mm_s2", 500.0)),
        float(step.get("blend_mm", 0.0)),
    )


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


def _end_xyz(
    step: Dict[str, Any], prev: Optional[Tuple[float, float, float]]
) -> Optional[Tuple[float, float, float]]:
    """Posição cartesiana do TCP após o passo (None quando desconhecida, ex.: MOVE_J)."""
    cmd = str(step.get("cmd", "")).upper()
    if cmd == "MOVE_L":
        return _xyz(step["pose"])
    if cmd == "MOVE_ARC":
        return _xyz(step["end_pose"])
    if cmd == "MOVE_J":
        return None
    return prev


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
        # Tempo morto médio por handshake (publica MB_CMD -> Rodi lê -> executa -> MB_ACK volta).
        # 0.15 s ~ sinais a 10 Hz + `wait 0.05 s` (bench/bench_handshake.py mede ~0.105 s no mock).
        self.handshake_overhead_s = float(settings.get("handshake_overhead_s", 0.15))
        # Slider `Speed` do Teach Pendant (%): escala estimativas e timeouts por comando.
        self.speed_override_pct = min(100.0, max(1.0, float(settings.get("speed_override_pct", 10.0))))
        # Teto de duração de um MOVE_L_BATCH no Speed configurado (abaixo do timeout HTTP de 60 s).
        self.max_command_duration_s = float(settings.get("max_command_duration_s", 40.0))
        # Estado da pistola atravessa chamadas HTTP: lotes do cliente não perdem o failsafe.
        self._makita_on = False
        self._last_xyz: Optional[Tuple[float, float, float]] = None

        transport = str(settings.get("transport", "modbus")).lower()
        if transport == "modbus":
            self.hub: Any = ModbusRobotHub(
                robot_host=str(settings.get("modbus_host", "192.168.1.104")),
                robot_port=int(settings.get("modbus_port", 502)),
                unit_id=int(settings.get("modbus_unit_id", 1)),
                cmd_server_host=str(settings.get("modbus_command_server_host", "0.0.0.0")),
                cmd_server_port=int(settings.get("modbus_command_server_port", 502)),
                command_timeout_s=float(settings.get("socket_timeout_s", 30.0)),
                batch_max_poses=int(settings.get("modbus_batch_max_poses", 0)),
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
        self._remember_live_pose(hub_status)
        return {
            "ok": True,
            "armed": self.armed,
            "makita_on": self._makita_on,
            "speed_override_pct": self.speed_override_pct,
            "safety_limits": self.limits.to_dict(),
            **hub_status,
        }

    def _remember_live_pose(self, telem: Dict[str, Any]) -> None:
        pose = telem.get("live_pose")
        if isinstance(pose, dict) and all(k in pose for k in ("x", "y", "z")):
            self._last_xyz = (float(pose["x"]), float(pose["y"]), float(pose["z"]))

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
            self._makita_on = False
        except Exception as exc:
            errors.append(f"MAKITA_OFF: {exc}")
        self.armed = False
        self.audit("emergency_stop", errors=errors)
        return {"ok": len(errors) == 0, "armed": False, "errors": errors}

    # ------------------------------------------------------------------ planejamento
    def _plan_units(
        self,
        steps: List[Dict[str, Any]],
        start_xyz: Optional[Tuple[float, float, float]] = None,
    ) -> List[Tuple[int, int]]:
        """Agrupa passos em unidades de execução [ini, fim) — cada unidade custa 1 handshake.

        Com `modbus_batch_max_poses >= 2`, MOVE_L consecutivos com blend > 0 e mesmos
        vel/acc/blend viram um MOVE_L_BATCH. Um MOVE_L com blend 0 (parada precisa) só pode
        fechar um lote; qualquer outro comando quebra o lote. Um lote também fecha antes de a
        duração estimada no Speed configurado passar de `max_command_duration_s`.
        """
        max_n = int(getattr(self.hub, "batch_max_poses", 0))
        # Orçamento de movimento a Speed=100% equivalente ao teto no Speed configurado
        budget_s = self.max_command_duration_s * self.speed_override_pct / 100.0
        units: List[Tuple[int, int]] = []
        i, n = 0, len(steps)
        prev = start_xyz
        while i < n:
            j = i + 1
            key = _batch_key(steps[i])
            if max_n >= 2 and key is not None and key[2] > 0.0:
                vel, acc, blend = key
                length = math.dist(prev, _xyz(steps[i]["pose"])) if prev is not None else 0.0
                while j < n and (j - i) < max_n:
                    kj = _batch_key(steps[j])
                    if kj is None or kj[:2] != key[:2]:
                        break
                    grown = length + math.dist(_xyz(steps[j - 1]["pose"]), _xyz(steps[j]["pose"]))
                    if _trapezoid_time_s(grown, vel, acc) > budget_s:
                        break
                    if kj[2] == blend:
                        length = grown
                        j += 1
                        continue
                    if kj[2] == 0.0:
                        j += 1  # parada precisa fecha o lote
                    break
            units.append((i, j))
            prev = _end_xyz(steps[j - 1], prev)
            i = j
        return units

    def _estimate_units(
        self,
        steps: List[Dict[str, Any]],
        units: List[Tuple[int, int]],
        start_xyz: Optional[Tuple[float, float, float]],
    ) -> List[Dict[str, Any]]:
        """Estimativa por unidade (a Speed=100%): movimento com perfil trapezoidal + handshake.

        v1: o robô para em cada waypoint (o próximo comando chega ~1 ciclo depois), então cada
        MOVE_L é um trapézio repouso->repouso. Lote: um único perfil sobre o comprimento total.
        Primeiro movimento sem pose conhecida: distância desconhecida (conta só o handshake).
        """
        prev = start_xyz
        out: List[Dict[str, Any]] = []
        for a, b in units:
            st = steps[a]
            cmd = str(st.get("cmd", "")).upper()
            motion_s = 0.0
            wait_s = 0.0
            handshake = cmd not in ("WAIT", "GET_POSE")
            if cmd == "WAIT":
                wait_s = float(st.get("seconds", 0.0))
            elif cmd == "MOVE_L":
                length = 0.0
                for k in range(a, b):
                    p = steps[k]["pose"]
                    cur = (float(p["x"]), float(p["y"]), float(p["z"]))
                    if prev is not None:
                        length += math.dist(prev, cur)
                    prev = cur
                motion_s = _trapezoid_time_s(
                    length, float(st["vel_mm_s"]), float(st.get("acc_mm_s2", 500.0))
                )
            elif cmd == "MOVE_ARC":
                p, v = st["end_pose"], st["via_pose"]
                end = (float(p["x"]), float(p["y"]), float(p["z"]))
                via = (float(v["x"]), float(v["y"]), float(v["z"]))
                length = (math.dist(prev, via) if prev is not None else 0.0) + math.dist(via, end)
                motion_s = _trapezoid_time_s(
                    length, float(st["vel_mm_s"]), float(st.get("acc_mm_s2", 500.0))
                )
                prev = end
            elif cmd == "MOVE_J":
                prev = None  # pose cartesiana final desconhecida sem cinemática direta
            out.append(
                {
                    "steps": [a, b - 1],
                    "cmd": "MOVE_L_BATCH" if b - a >= 2 else cmd,
                    "motion_s": motion_s,
                    "wait_s": wait_s,
                    "handshake": handshake,
                    "end_xyz": prev,
                }
            )
        return out

    def _unit_total_s(self, est: Dict[str, Any], speed_pct: float) -> float:
        overhead = self.handshake_overhead_s if est["handshake"] else 0.0
        return est["motion_s"] * 100.0 / speed_pct + est["wait_s"] + overhead

    def _plan_summary(self, steps: List[Dict[str, Any]]) -> Dict[str, Any]:
        units = self._plan_units(steps, self._last_xyz)
        ests = self._estimate_units(steps, units, self._last_xyz)
        total_100 = sum(self._unit_total_s(e, 100.0) for e in ests)
        total_ovr = sum(self._unit_total_s(e, self.speed_override_pct) for e in ests)
        return {
            "protocol": "v2_batch" if int(getattr(self.hub, "batch_max_poses", 0)) >= 2 else "v1_single",
            "estimated_handshakes": sum(1 for e in ests if e["handshake"]),
            "estimated_duration_s_at_100pct": round(total_100, 2),
            "speed_override_pct": self.speed_override_pct,
            "estimated_duration_s_at_speed_override": round(total_ovr, 2),
            "execution_units": [
                {
                    "steps": e["steps"],
                    "cmd": e["cmd"],
                    "estimated_s_at_speed_override": round(self._unit_total_s(e, self.speed_override_pct), 3),
                }
                for e in ests
            ],
        }

    def _base_timeout_s(self) -> float:
        return float(getattr(self.hub, "command_timeout_s", getattr(self.hub, "timeout_s", 30.0)))

    def _is_makita(self, step: Dict[str, Any]) -> bool:
        return (
            str(step.get("cmd", "")).upper() == "SET_DO"
            and int(step.get("pin", -1)) == self.limits.makita_do_pin
        )

    # ------------------------------------------------------------------ execução
    def run_steps(self, steps: List[Dict[str, Any]], dry_run: bool = True) -> Dict[str, Any]:
        self.validator.validate_trajectory(steps)

        if dry_run:
            plan = self._plan_summary(steps)
            self.audit("dry_run_trajectory", steps=len(steps), handshakes=plan["estimated_handshakes"])
            resp: Dict[str, Any] = {
                "ok": True,
                "dry_run": True,
                "steps_validated": len(steps),
                **plan,
                "preview": [
                    encode_request(str(i + 1), *step_to_ascii_args(st)).strip()
                    for i, st in enumerate(steps)
                ],
            }
            est_s = plan["estimated_duration_s_at_speed_override"]
            if est_s > 45.0:
                resp["timeout_warning"] = (
                    f"Duração estimada ({est_s}s a Speed={self.speed_override_pct:g}%) próxima ou acima "
                    "do limite HTTP de 60s. Divida em lotes menores usando execution_units como fronteira."
                )
            return resp

        only_read = all(str(st.get("cmd", "")).upper() == "GET_POSE" for st in steps)
        if not only_read and not self.armed:
            raise SafetyViolationError(
                "Ponte desarmada (armed=false). Execute dry_run=true e arme com confirmação humana antes."
            )

        if only_read:
            results = []
            for idx, step in enumerate(steps):
                res = self.hub.execute_step(step)
                self._remember_live_pose(res)
                results.append({"step_index": idx, **res})
            return {"ok": True, "dry_run": False, "steps_executed": len(steps), "results": results}

        if not self._motion_lock.acquire(blocking=False):
            raise MotionBusyError(
                "Já existe um movimento ou trajetória física em execução. Aguarde concluir ou acione /stop."
            )

        results: List[Dict[str, Any]] = []
        units = self._plan_units(steps, self._last_xyz)
        ests = self._estimate_units(steps, units, self._last_xyz)
        try:
            for (a, b), est in zip(units, ests):
                # Timeout escala com a duração esperada do movimento no Speed configurado
                timeout_s: Optional[float] = None
                if est["motion_s"] > 0.0:
                    timeout_s = self._base_timeout_s() + est["motion_s"] * 100.0 / self.speed_override_pct
                if b - a >= 2:
                    res = self.hub.execute_batch(steps[a:b], timeout_s=timeout_s)
                    for k in range(a, b):
                        results.append(
                            {"step_index": k, "ok": True, "cmd": "MOVE_L", "seq": res["seq"], "batch_size": b - a}
                        )
                else:
                    step = steps[a]
                    if self._is_makita(step) and bool(step.get("state")):
                        self._makita_on = True  # marca antes: ACK perdido não pode esconder a pistola ligada
                    res = self.hub.execute_step(step, timeout_s=timeout_s)
                    results.append({"step_index": a, **res})
                    if self._is_makita(step) and not bool(step.get("state")):
                        self._makita_on = False
                    elif str(step.get("cmd", "")).upper() == "STOP" and self.limits.makita_do_pin == 0:
                        self._makita_on = False  # STOP do script Rodi desliga DO 0
                self._last_xyz = est["end_xyz"]
            self.audit("execute_trajectory_ok", steps=len(steps), handshakes=sum(e["handshake"] for e in ests))
            return {"ok": True, "dry_run": False, "steps_executed": len(steps), "results": results}
        except Exception as exc:
            self._last_xyz = None  # pose real incerta após falha
            failsafe_ok = False
            if self._makita_on:
                try:
                    self.hub.execute_step(
                        {"cmd": "SET_DO", "pin": self.limits.makita_do_pin, "state": False},
                        timeout_s=5.0,
                    )
                    self._makita_on = False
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
    return json.loads(path.read_text(encoding="utf-8-sig"))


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
