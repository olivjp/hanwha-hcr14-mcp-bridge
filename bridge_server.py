"""Servidor Ponte (HTTP REST :8080 + Modbus TCP :502 / Socket TCP :7001) para o Hanwha HCR-14."""
from __future__ import annotations

import argparse
import json
import math
import re
import secrets
import socket
import threading
import time
import webbrowser
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from geometry import compile_recipe, parse_geogebra_command
from modbus_transport import ChannelBusyError, CommandAborted, ModbusRobotHub
from protocol import decode_response, encode_request, step_to_ascii_args
from safety import SafetyLimits, SafetyValidator, SafetyViolationError
import cad_seams
import fiducial
import numpy as np
import profilometer_seams
import vision_seams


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

    def channel_busy(self) -> bool:
        return self._io_lock.locked()

    def execute_step(
        self,
        step: Dict[str, Any],
        timeout_s: Optional[float] = None,
        abort_event: Optional[threading.Event] = None,
        lock_timeout_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        cmd, args = step_to_ascii_args(step)
        acquired = self._io_lock.acquire() if lock_timeout_s is None else self._io_lock.acquire(timeout=lock_timeout_s)
        if not acquired:
            raise ChannelBusyError(f"Canal Socket TCP ocupado (cmd={cmd}).")
        try:
            if abort_event is not None and abort_event.is_set():
                raise CommandAborted(f"{cmd} não enviado: E-STOP/disarm ativo.")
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
        finally:
            self._io_lock.release()


def _circle_arc_length(
    a: Tuple[float, float, float], b: Tuple[float, float, float], c: Tuple[float, float, float]
) -> float:
    """Comprimento do arco A->B->C pelo círculo que passa pelos 3 pontos (MOVE_ARC do Rodi).

    Cai para a soma das cordas quando os pontos são (quase) colineares.
    """
    ab = [b[i] - a[i] for i in range(3)]
    ac = [c[i] - a[i] for i in range(3)]
    n = (ab[1] * ac[2] - ab[2] * ac[1], ab[2] * ac[0] - ab[0] * ac[2], ab[0] * ac[1] - ab[1] * ac[0])
    n2 = n[0] ** 2 + n[1] ** 2 + n[2] ** 2
    chords = math.dist(a, b) + math.dist(b, c)
    if n2 < 1e-9:
        return chords
    # R = |AB|·|BC|·|CA| / (2·|AB × AC|)
    radius = math.dist(a, b) * math.dist(b, c) * math.dist(c, a) / (2.0 * math.sqrt(n2))

    def _central(p: Tuple[float, float, float], q: Tuple[float, float, float]) -> float:
        return 2.0 * math.asin(min(1.0, math.dist(p, q) / (2.0 * radius)))

    # asin() devolve o arco menor de cada corda: exato quando cada metade (A->B, B->C) <= 180°,
    # o que vale para o via no ponto médio que o geometry.py emite (varredura total < 360°).
    return radius * (_central(a, b) + _central(b, c))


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
        # Teto opcional de latência da parada por software: um lote nunca dura mais que isto no
        # Speed configurado (o Rodi só lê o próximo comando ao fim do lote). Ausente = mesmo teto acima.
        stop_lat = settings.get("max_stop_latency_s")
        if stop_lat is not None:
            self.max_command_duration_s = min(self.max_command_duration_s, max(0.5, float(stop_lat)))
        # Estado da pistola atravessa chamadas HTTP: lotes do cliente não perdem o failsafe.
        self._makita_on = False
        self._last_xyz: Optional[Tuple[float, float, float]] = None
        raw_curr_addr = settings.get("current_regs_start")
        self.current_regs_start: Optional[int] = int(raw_curr_addr) if raw_curr_addr else None
        self.current_scale_a: float = float(settings.get("current_scale_a", 0.01))
        self.simulation = bool(settings.get("simulation", False))
        self.recipes_dir = Path(settings.get("recipes_dir", Path(__file__).resolve().parent / "recipes"))
        self.planes_path = Path(settings.get("planes_path", Path(__file__).resolve().parent / "planes.json"))
        self.fiducial_config_path = Path(
            settings.get("fiducial_config_path", Path(__file__).resolve().parent / "fiducial_config.json")
        )
        self.cell_config_path = Path(
            settings.get("cell_config_path", Path(__file__).resolve().parent.parent / "05-conexao-hcr14" / "celula_config.json")
        )
        self._fiducial_config: Dict[str, Any] = self._load_fiducial_config()
        self.web_dir = Path(settings.get("web_dir", Path(__file__).resolve().parent / "web"))
        self._job_lock = threading.Lock()
        self._state_lock = threading.Lock()  # arm/disarm/E-STOP vs. aquisição do _motion_lock
        self._scene_lock = threading.Lock()
        self._active_scene: Optional[Dict[str, Any]] = None
        self._active_job: Optional[Dict[str, Any]] = None
        self._job_cancel = threading.Event()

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
        joint_currents_a: Optional[List[float]] = None
        current_err: Optional[str] = None
        if self.current_regs_start is not None and hub_status.get("connected") and isinstance(self.hub, ModbusRobotHub):
            try:
                raw_c = self.hub.client.read_int16_registers(self.current_regs_start, 6, fc=0x03)
                joint_currents_a = [round(v * self.current_scale_a, 3) for v in raw_c]
            except Exception as exc:
                current_err = str(exc)
        with self._job_lock:
            job_copy = dict(self._active_job) if self._active_job else None
        return {
            "ok": True,
            "armed": self.armed,
            "simulation": self.simulation,
            "motion_busy": self._motion_lock.locked(),
            "channel_busy": bool(getattr(self.hub, "channel_busy", lambda: False)()),
            "software_stop_worst_latency_s": round(self._worst_stop_latency_s(), 1),
            "active_job": job_copy,
            "makita_on": self._makita_on,
            "speed_override_pct": self.speed_override_pct,
            "batch_max_poses": int(getattr(self.hub, "batch_max_poses", 0)),
            "current_regs_start": self.current_regs_start,
            "current_scale_a": self.current_scale_a,
            "joint_currents_a": joint_currents_a,
            "joint_currents_error": current_err,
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
        if armed:
            with self._state_lock:
                # Um worker parado por E-STOP pode ainda estar bloqueado no ACK de um lote em voo:
                # rearmar agora (e limpar o cancelamento) faria ele seguir para as próximas unidades.
                if self._motion_lock.locked():
                    raise MotionBusyError(
                        "Trajetória anterior ainda encerrando (lote em voo). Aguarde o robô parar e arme de novo."
                    )
                self._job_cancel.clear()
                self.armed = True
        else:
            with self._state_lock:
                self.armed = False
                self._job_cancel.set()  # disarm também interrompe o job na próxima fronteira
        self.audit("arm_change", armed=self.armed, operator_confirmed=bool(operator_confirmed))
        return {"ok": True, "armed": self.armed}

    def _send_makita_off_failsafe(self, lock_timeout_s: Optional[float]) -> bool:
        """Desliga a Makita (DO) + STOP fora do fluxo do job. True se o Rodi confirmou."""
        ok = True
        for step in (
            {"cmd": "SET_DO", "pin": self.limits.makita_do_pin, "state": False},
            {"cmd": "STOP"},
        ):
            try:
                self.hub.execute_step(step, timeout_s=5.0, lock_timeout_s=lock_timeout_s)
                if step["cmd"] == "SET_DO":
                    self._makita_on = False
            except Exception:
                ok = False
                if step["cmd"] == "SET_DO":
                    break  # canal ocupado/sem ACK: não insiste no STOP agora
        return ok

    def emergency_stop(self) -> Dict[str, Any]:
        """Parada por software. NÃO substitui o E-STOP físico do Teach Pendant.

        O Rodi lê uma única caixa de correio (MB_CMD) e fica bloqueado durante o movimento, então
        nada publicado pela ponte interrompe um MOVE_L/MOVE_ARC/MOVE_L_BATCH já em execução.
        O que esta rotina garante: (1) nenhuma nova unidade é publicada (cancelamento checado sob
        o lock do canal), (2) desarme imediato, (3) Makita OFF assim que o canal liberar — sem
        sobrescrever o comando em voo (o que antes podia apagar o próprio Makita OFF no timeout).
        """
        with self._state_lock:
            self._job_cancel.set()
            self.armed = False
        with self._job_lock:
            if self._active_job and self._active_job.get("state") == "running":
                self._active_job["state"] = "stopping"
        in_flight = bool(getattr(self.hub, "channel_busy", lambda: False)())
        if not in_flight:
            confirmed = self._send_makita_off_failsafe(lock_timeout_s=0.25)
            pending = not confirmed
        else:
            confirmed = False
            pending = True
        if pending:
            # Fallback: assim que o handshake em voo terminar, desliga a Makita (o worker também faz)
            def _deferred() -> None:
                # Segura o _motion_lock: nenhum job novo começa entre a liberação do canal e o OFF.
                wait_s = self._base_timeout_s() + self._worst_stop_latency_s()
                if not self._motion_lock.acquire(timeout=wait_s):
                    self.audit("emergency_stop_deferred_failsafe", makita_off=False, error="motion_lock timeout")
                    return
                try:
                    ok = self._send_makita_off_failsafe(lock_timeout_s=wait_s)
                finally:
                    self._motion_lock.release()
                self.audit("emergency_stop_deferred_failsafe", makita_off=ok)

            threading.Thread(target=_deferred, name="EStopFailsafe", daemon=True).start()
        msg = (
            "Parada registrada. Lote em voo no Rodi termina o movimento atual; Makita OFF será enviado "
            f"assim que o canal liberar (até ~{self._worst_stop_latency_s():.0f} s). Para parada imediata use o E-STOP físico."
            if pending
            else "Parada registrada: Makita OFF confirmado e ponte desarmada."
        )
        self.audit("emergency_stop", in_flight=in_flight, makita_off_confirmed=confirmed)
        return {
            "ok": True,
            "armed": False,
            "makita_off_confirmed": confirmed,
            "pending_failsafe": pending,
            "message": msg,
            "errors": [] if confirmed or pending else ["Makita OFF não confirmado"],
        }

    def _worst_stop_latency_s(self) -> float:
        """Pior caso de espera até o canal liberar: o maior lote permitido no Speed atual + handshake."""
        return self.max_command_duration_s + self.handshake_overhead_s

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
                length = _circle_arc_length(prev, via, end) if prev is not None else math.dist(via, end)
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
        if only_read:
            results = []
            for idx, step in enumerate(steps):
                res = self.hub.execute_step(step)
                self._remember_live_pose(res)
                results.append({"step_index": idx, **res})
            return {"ok": True, "dry_run": False, "steps_executed": len(steps), "results": results}

        self._acquire_motion_lock()
        try:
            return self._execute_locked(steps)
        finally:
            self._motion_lock.release()

    def _acquire_motion_lock(self) -> None:
        """Adquire o _motion_lock (não bloqueante) junto com a checagem de armado — atômico vs. E-STOP."""
        with self._state_lock:
            if not self.armed:
                raise SafetyViolationError(
                    "Ponte desarmada (armed=false). Execute dry_run=true e arme com confirmação humana antes."
                )
            if not self._motion_lock.acquire(blocking=False):
                raise MotionBusyError(
                    "Já existe um movimento ou trajetória física em execução. Aguarde concluir ou acione /stop."
                )

    def _execute_locked(self, steps: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Executa passos físicos. Pré-condição: _motion_lock adquirido pelo chamador."""
        results: List[Dict[str, Any]] = []
        units = self._plan_units(steps, self._last_xyz)
        ests = self._estimate_units(steps, units, self._last_xyz)
        cancel = self._job_cancel
        try:
            for u_idx, ((a, b), est) in enumerate(zip(units, ests)):
                if cancel.is_set() or not self.armed:
                    raise CommandAborted("Execução interrompida por E-STOP/disarm.")
                with self._job_lock:
                    if self._active_job and self._active_job.get("state") == "running":
                        self._active_job["unit_index"] = u_idx + 1
                        self._active_job["step_index"] = a + 1
                # Timeout escala com a duração esperada do movimento no Speed configurado
                timeout_s: Optional[float] = None
                if est["motion_s"] > 0.0:
                    timeout_s = self._base_timeout_s() + est["motion_s"] * 100.0 / self.speed_override_pct
                if b - a >= 2:
                    res = self.hub.execute_batch(steps[a:b], timeout_s=timeout_s, abort_event=cancel)
                    for k in range(a, b):
                        results.append(
                            {"step_index": k, "ok": True, "cmd": "MOVE_L", "seq": res["seq"], "batch_size": b - a}
                        )
                else:
                    step = steps[a]
                    if self._is_makita(step) and bool(step.get("state")):
                        self._makita_on = True  # marca antes: ACK perdido não pode esconder a pistola ligada
                    res = self.hub.execute_step(step, timeout_s=timeout_s, abort_event=cancel)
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
            # Em cancelamento a Makita é desligada mesmo que o estado local diga OFF (ACK perdido)
            if self._makita_on or cancel.is_set():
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
                cancelled=cancel.is_set(),
                makita_failsafe_off=failsafe_ok,
            )
            raise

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

    def scan_current_candidate_blocks(self) -> Dict[str, Any]:
        """Varre blocos candidatos de corrente/torque no HCR-14 (somente leitura FC 0x03)."""
        if not isinstance(self.hub, ModbusRobotHub):
            raise NotImplementedError("Varredura disponível apenas em modo Modbus.")
        candidates = [
            (290, 6, "290..295 (UR-style currents)"),
            (310, 6, "310..315 (velocidade/torque)"),
            (320, 6, "320..325 (corrente motor J1..J6)"),
            (340, 6, "340..345 (torques J1..J6)"),
            (350, 6, "350..355 (corrente/torque ext.)"),
            (360, 6, "360..365 (telemetria extra)"),
        ]
        blocks = []
        for start, count, label in candidates:
            try:
                vals = self.hub.client.read_int16_registers(start, count, fc=0x03)
                blocks.append({
                    "start_addr": start,
                    "count": count,
                    "label": label,
                    "int16": vals,
                    "active": any(v != 0 for v in vals),
                })
            except Exception as exc:
                blocks.append({
                    "start_addr": start,
                    "count": count,
                    "label": label,
                    "error": str(exc),
                    "active": False,
                })
        return {"ok": True, "simulation": self.simulation, "blocks": blocks}

    # ------------------------------------------------------------------ Motion Studio
    @staticmethod
    def _parse_finite_float(raw: Any, field: str) -> float:
        if raw is None or isinstance(raw, bool):
            raise ValueError(f"{field} deve ser um número finito.")
        try:
            val = float(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field} deve ser um número finito.") from exc
        if not math.isfinite(val):
            raise ValueError(f"{field} deve ser um número finito.")
        return val

    @staticmethod
    def _parse_finite_int(raw: Any, field: str) -> int:
        if raw is None or isinstance(raw, bool):
            raise ValueError(f"{field} deve ser um número inteiro.")
        if isinstance(raw, float):
            if not math.isfinite(raw) or not raw.is_integer():
                raise ValueError(f"{field} deve ser um número inteiro.")
            return int(raw)
        try:
            return int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field} deve ser um número inteiro.") from exc

    def update_runtime_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        new_speed = self.speed_override_pct
        new_overhead = self.handshake_overhead_s
        new_batch: Optional[int] = None

        if "speed_override_pct" in cfg:
            val_f = self._parse_finite_float(cfg["speed_override_pct"], "speed_override_pct")
            new_speed = min(100.0, max(1.0, val_f))
        if "handshake_overhead_s" in cfg:
            val_f = self._parse_finite_float(cfg["handshake_overhead_s"], "handshake_overhead_s")
            new_overhead = max(0.0, min(2.0, val_f))
        batch_key = (
            "modbus_batch_max_poses"
            if "modbus_batch_max_poses" in cfg
            else ("batch_max_poses" if "batch_max_poses" in cfg else None)
        )
        if batch_key is not None:
            val_i = self._parse_finite_int(cfg[batch_key], batch_key)
            if val_i not in (0, 1) and not (2 <= val_i <= 16):
                raise ValueError("modbus_batch_max_poses deve ser 0 ou entre 2 e 16.")
            new_batch = val_i
        if "current_regs_start" in cfg:
            raw_cs = cfg["current_regs_start"]
            if raw_cs in (None, "", 0, "0"):
                self.current_regs_start = None
            else:
                cs_val = self._parse_finite_int(raw_cs, "current_regs_start")
                if not (1 <= cs_val <= 65000):
                    raise ValueError("current_regs_start deve estar entre 1 e 65000 (ou 0 para desativar).")
                self.current_regs_start = cs_val
        if "current_scale_a" in cfg:
            sc_val = self._parse_finite_float(cfg["current_scale_a"], "current_scale_a")
            if not (1e-6 <= sc_val <= 10.0):
                raise ValueError("current_scale_a deve estar entre 1e-6 e 10.0.")
            self.current_scale_a = sc_val

        self.speed_override_pct = new_speed
        self.handshake_overhead_s = new_overhead
        if new_batch is not None and hasattr(self.hub, "batch_max_poses"):
            self.hub.batch_max_poses = new_batch
        self.audit(
            "runtime_config_update",
            speed_override_pct=self.speed_override_pct,
            handshake_overhead_s=self.handshake_overhead_s,
            batch_max_poses=int(getattr(self.hub, "batch_max_poses", 0)),
            current_regs_start=self.current_regs_start,
            current_scale_a=self.current_scale_a,
        )
        return {
            "ok": True,
            "speed_override_pct": self.speed_override_pct,
            "handshake_overhead_s": self.handshake_overhead_s,
            "batch_max_poses": int(getattr(self.hub, "batch_max_poses", 0)),
            "current_regs_start": self.current_regs_start,
            "current_scale_a": self.current_scale_a,
        }

    def compile_studio_recipe(self, recipe: Dict[str, Any]) -> Dict[str, Any]:
        compiled = compile_recipe(recipe)
        steps = compiled["steps"]
        violations: List[Dict[str, Any]] = []
        plan: Optional[Dict[str, Any]] = None
        if not steps:
            return {
                "ok": True,
                "valid": False,
                "validation_error": "Adicione ao menos um objeto geométrico ou comando.",
                "violations": [],
                "plan": None,
                **compiled,
            }
        owners = compiled.get("step_object_ids") or []
        for idx, st in enumerate(steps):
            try:
                self.validator.validate_step(st)
            except (SafetyViolationError, KeyError, TypeError, ValueError) as exc:
                bad_pose = st.get("pose") or st.get("end_pose")
                violations.append(
                    {
                        "step_index": idx,
                        "object_id": owners[idx] if idx < len(owners) else None,
                        "error": str(exc),
                        "pose": bad_pose,
                    }
                )
        if not violations:
            plan = self._plan_summary(steps)
        return {
            "ok": True,
            "valid": len(violations) == 0,
            "validation_error": violations[0]["error"] if violations else None,
            "violations": violations[:20],
            "violating_object_ids": sorted({v["object_id"] for v in violations if v.get("object_id")}),
            "plan": plan,
            "safety_limits": self.limits.to_dict(),
            **compiled,
        }

    def execute_studio_recipe(self, recipe: Dict[str, Any], async_exec: bool = True) -> Dict[str, Any]:
        comp = self.compile_studio_recipe(recipe)
        if not comp["valid"]:
            raise SafetyViolationError(comp["validation_error"] or "Receita inválida.")
        steps = comp["steps"]
        self.validator.validate_trajectory(steps)
        # Lock adquirido AQUI (thread HTTP) e entregue ao worker: dois /geometry/execute simultâneos
        # não passam mais ambos pelo teste locked() antes de qualquer um adquirir.
        self._acquire_motion_lock()

        if not async_exec:
            try:
                res = self._execute_locked(steps)
            finally:
                self._motion_lock.release()
            return {"ok": True, "started": False, "metrics": comp["metrics"], "plan": comp["plan"], **res}

        job_id = secrets.token_hex(4)
        units_total = len((comp.get("plan") or {}).get("execution_units") or [])
        t_start = time.monotonic()
        with self._job_lock:
            self._active_job = {
                "job_id": job_id,
                "name": str(recipe.get("name") or "Receita"),
                "state": "running",
                "steps_total": len(steps),
                "step_index": 0,
                "units_total": units_total,
                "unit_index": 0,
                "step_object_ids": comp.get("step_object_ids"),
                "started_at": datetime.now().astimezone().strftime("%H:%M:%S"),
                "elapsed_s": 0.0,
                "error": None,
            }

        def _worker() -> None:
            try:
                self._execute_locked(steps)
                with self._job_lock:
                    if self._active_job and self._active_job["job_id"] == job_id:
                        self._active_job["state"] = "done"
                        self._active_job["step_index"] = len(steps)
                        self._active_job["unit_index"] = units_total
                        self._active_job["elapsed_s"] = round(time.monotonic() - t_start, 2)
            except Exception as exc:
                with self._job_lock:
                    if self._active_job and self._active_job["job_id"] == job_id:
                        self._active_job["state"] = "stopped" if self._job_cancel.is_set() else "error"
                        self._active_job["error"] = str(exc)
                        self._active_job["elapsed_s"] = round(time.monotonic() - t_start, 2)
            finally:
                self._motion_lock.release()

        try:
            threading.Thread(target=_worker, name=f"StudioJob-{job_id}", daemon=True).start()
        except Exception:
            self._motion_lock.release()
            raise
        return {
            "ok": True,
            "started": True,
            "job_id": job_id,
            "steps_total": len(steps),
            "metrics": comp["metrics"],
            "plan": comp["plan"],
        }

    # ------------------------------------------------------------------ Receitas (recipes/)
    @staticmethod
    def _sanitize_slug(name: str) -> str:
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip()).strip("_").lower()
        if not slug or len(slug) > 64:
            raise ValueError("Nome da receita deve conter 1..64 caracteres alfanuméricos.")
        return slug

    def list_recipes(self) -> List[Dict[str, Any]]:
        if not self.recipes_dir.exists():
            return []
        items: List[Dict[str, Any]] = []
        for p in sorted(self.recipes_dir.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8-sig"))
                items.append(
                    {
                        "slug": p.stem,
                        "name": str(data.get("name") or p.stem),
                        "objects_count": len(data.get("objects") or []),
                        "updated_at": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
                    }
                )
            except Exception:
                continue
        return items

    def load_recipe(self, slug: str) -> Dict[str, Any]:
        safe = self._sanitize_slug(slug)
        path = self.recipes_dir / f"{safe}.json"
        if not path.exists():
            raise FileNotFoundError(f"Receita não encontrada: {safe}")
        return json.loads(path.read_text(encoding="utf-8-sig"))

    def save_recipe(self, name: str, recipe: Dict[str, Any]) -> Dict[str, Any]:
        safe = self._sanitize_slug(name)
        self.recipes_dir.mkdir(parents=True, exist_ok=True)
        payload = dict(recipe)
        payload["name"] = str(recipe.get("name") or name).strip() or safe
        path = self.recipes_dir / f"{safe}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True, "slug": safe, "name": payload["name"]}

    def delete_recipe(self, slug: str) -> Dict[str, Any]:
        safe = self._sanitize_slug(slug)
        path = self.recipes_dir / f"{safe}.json"
        if not path.exists():
            raise FileNotFoundError(f"Receita não encontrada: {safe}")
        path.unlink()
        return {"ok": True, "deleted": safe}

    # ------------------------------------------------------------------ Planos de trabalho (planes.json)
    def _read_saved_planes_map(self) -> Dict[str, Dict[str, Any]]:
        if not self.planes_path.exists():
            return {}
        try:
            raw = json.loads(self.planes_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                return raw
        except Exception:
            pass
        return {}

    def _read_cell_config_planes(self) -> Dict[str, Dict[str, Any]]:
        if not self.cell_config_path.exists():
            return {}
        try:
            raw = json.loads(self.cell_config_path.read_text(encoding="utf-8-sig"))
            planes = raw.get("planes") if isinstance(raw, dict) else None
            return planes if isinstance(planes, dict) else {}
        except Exception:
            return {}

    def list_planes(self) -> Dict[str, Any]:
        saved = self._read_saved_planes_map()
        items = list(saved.values())
        items.sort(key=lambda x: str(x.get("name", "")).lower())
        return {"ok": True, "planes": items}

    def save_plane(self, body: Dict[str, Any]) -> Dict[str, Any]:
        name = str(body.get("name") or "").strip()
        if not name:
            raise ValueError("Informe o nome do plano.")
        safe = self._sanitize_slug(name)
        mode = str(body.get("mode") or "plane_6d").lower()
        if mode not in ("local_2d", "plane_6d", "base"):
            mode = "plane_6d"
        plane = {
            "slug": safe,
            "name": name[:48],
            "mode": mode,
            "x": round(float(body.get("x", 0.0)), 3),
            "y": round(float(body.get("y", 0.0)), 3),
            "z": round(float(body.get("z", 0.0)), 3),
            "rx": round(float(body.get("rx", 0.0)), 3),
            "ry": round(float(body.get("ry", 0.0)), 3),
            "rz": round(float(body.get("rz", 0.0)), 3),
            "source": str(body.get("source") or "manual"),
            "updated_at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
        }
        saved = self._read_saved_planes_map()
        saved[safe] = plane
        self.planes_path.parent.mkdir(parents=True, exist_ok=True)
        self.planes_path.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True, "plane": plane}

    def delete_plane(self, slug: str) -> Dict[str, Any]:
        safe = self._sanitize_slug(slug)
        saved = self._read_saved_planes_map()
        if safe not in saved:
            raise FileNotFoundError(f"Plano não encontrado: {safe}")
        del saved[safe]
        self.planes_path.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True, "deleted": safe}

    def extract_plane_by_name(self, name: str) -> Dict[str, Any]:
        q = str(name or "").strip()
        if not q:
            raise ValueError("Informe o nome do plano para buscar/extrair.")
        q_low = q.lower()
        q_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", q).strip("_").lower()

        # 1. Busca em planos salvos localmente no estúdio (planes.json)
        for p in self._read_saved_planes_map().values():
            if str(p.get("name", "")).strip().lower() == q_low or str(p.get("slug", "")).lower() == q_slug:
                return {
                    "ok": True,
                    "found_by_name": True,
                    "source": "saved_planes",
                    "plane": p,
                    "rodi_named_planes_supported": False,
                    "message": f"Plano '{p['name']}' carregado dos planos salvos do estúdio.",
                }

        # 2. Busca em celula_config.json (se já calibrado)
        cell_planes = self._read_cell_config_planes()
        for k, entry in cell_planes.items():
            if k.strip().lower() == q_low or str(entry.get("display_name", "")).strip().lower() == q_low:
                pose = entry.get("pose")
                if isinstance(pose, dict) and all(ax in pose for ax in ("x", "y", "z")):
                    return {
                        "ok": True,
                        "found_by_name": True,
                        "source": "celula_config",
                        "plane": {
                            "slug": q_slug or k.lower(),
                            "name": q,
                            "mode": "base" if k.lower() == "base" else "plane_6d",
                            "x": float(pose.get("x", 0.0)),
                            "y": float(pose.get("y", 0.0)),
                            "z": float(pose.get("z", 0.0)),
                            "rx": float(pose.get("rx", 0.0)),
                            "ry": float(pose.get("ry", 0.0)),
                            "rz": float(pose.get("rz", 0.0)),
                        },
                        "rodi_named_planes_supported": False,
                        "message": f"Plano '{q}' carregado de celula_config.json.",
                    }

        # 3. Extrai pose TCP ao vivo do manipulador (Modbus 400..405) e informa limitação real do Rodi
        st = self.get_status()
        live = st.get("live_pose")
        return {
            "ok": True,
            "found_by_name": False,
            "source": "live_tcp" if live else "none",
            "live_pose": live,
            "rodi_named_planes_supported": False,
            "message": (
                f"O protocolo Modbus TCP do Rodi v3.003 (regs 400..405) não expõe planos salvos pelo nome '{q}'. "
                + (
                    "Pose TCP atual do manipulador extraída para preencher X, Y, Z, Rx, Ry, Rz; ajuste ou use 'Calibrar 3 pts'."
                    if live
                    else "Robô sem pose ao vivo no momento; informe as coordenadas de Coordinate/User Plane do Teach Pendant."
                )
            ),
        }

    # ------------------------------------------------------------------ Fiducial & Perfilômetro
    def _load_fiducial_config(self) -> Dict[str, Any]:
        if self.fiducial_config_path.exists():
            try:
                raw = json.loads(self.fiducial_config_path.read_text(encoding="utf-8-sig"))
                return fiducial.merge_fiducial_config(raw)
            except Exception:
                pass
        return fiducial.default_fiducial_config()

    def get_fiducial_config(self) -> Dict[str, Any]:
        return {"ok": True, "config": json.loads(json.dumps(self._fiducial_config))}

    def update_fiducial_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        merged = fiducial.merge_fiducial_config({**self._fiducial_config, **(cfg or {})})
        self.fiducial_config_path.parent.mkdir(parents=True, exist_ok=True)
        self.fiducial_config_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        self._fiducial_config = merged
        self.audit("fiducial_config_updated", mount_mode=merged["mount_mode"], marker_id=merged["marker_id"])
        return {"ok": True, "config": json.loads(json.dumps(merged))}

    def _find_saved_plane_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        q_low = str(name or "").strip().lower()
        for p in self._read_saved_planes_map().values():
            if str(p.get("name", "")).strip().lower() == q_low:
                return p
        return None

    def sync_plane_from_fiducial(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        cfg = self._fiducial_config
        target_name = str(payload.get("plane_name") or cfg.get("target_plane_name") or "Plano ArUco (Auto)").strip()[:48]
        ref_plane = payload.get("reference_plane") or self._find_saved_plane_by_name(target_name)
        force = bool(payload.get("force", False))

        # Modo 1: Simulação direta de deslocamento da mesa no estúdio offline
        sim_shift = payload.get("simulate_table_shift")
        if isinstance(sim_shift, dict):
            base_ref = ref_plane or {
                "name": target_name,
                "mode": "local_2d",
                "x": 350.0,
                "y": 0.0,
                "z": float(cfg.get("table_z_mm", -13.7)),
                "rx": 0.0,
                "ry": 0.0,
                "rz": 0.0,
            }
            dx = float(sim_shift.get("dx", 0.0))
            dy = float(sim_shift.get("dy", 0.0))
            dz = float(sim_shift.get("dz", 0.0))
            drz = float(sim_shift.get("drz", 0.0))
            dist_xy = math.hypot(dx, dy)
            if (not force) and dist_xy > float(cfg["max_shift_mm"]):
                raise ValueError(
                    f"Deslocamento simulado ({dist_xy:.1f} mm) excede max_shift_mm ({cfg['max_shift_mm']:.1f} mm). Use force=true para confirmar."
                )
            new_plane = {
                "name": target_name,
                "mode": "local_2d" if cfg.get("planar_lock", True) else str(base_ref.get("mode", "local_2d")),
                "x": round(float(base_ref.get("x", 350.0)) + dx, 3),
                "y": round(float(base_ref.get("y", 0.0)) + dy, 3),
                "z": round(float(cfg.get("table_z_mm", -13.7)) if cfg.get("lock_z", True) else float(base_ref.get("z", -13.7)) + dz, 3),
                "rx": 0.0 if cfg.get("planar_lock", True) else float(base_ref.get("rx", 0.0)),
                "ry": 0.0 if cfg.get("planar_lock", True) else float(base_ref.get("ry", 0.0)),
                "rz": round((((float(base_ref.get("rz", 0.0)) + drz + 180.0) % 360.0) - 180.0), 3),
                "source": "fiducial_sim",
            }
            saved = self.save_plane(new_plane)["plane"]
            delta = {
                "dx": round(dx, 3),
                "dy": round(dy, 3),
                "dz": round(saved["z"] - float(base_ref.get("z", saved["z"])), 3),
                "drz": round(drz, 3),
                "dist_xy_mm": round(dist_xy, 3),
            }
            self.audit("fiducial_plane_synced", mode="sim_shift", plane=saved["name"], delta=delta)
            return {
                "ok": True,
                "applied": True,
                "plane": saved,
                "delta": delta,
                "safety_ok": True,
                "warnings": ["Origem sincronizada com deslocamento simulado da mesa."],
                "mount_mode": cfg["mount_mode"],
                "approximate_intrinsics": True,
            }

        # Modo 2: Detectar em imagem enviada ou usar fiducial da cena ativa
        T_sm: Optional[np.ndarray] = None
        T_sf: Optional[np.ndarray] = None
        approx_intrinsics = True

        if payload.get("image_b64") or payload.get("demo"):
            if payload.get("demo") == "two_plates":
                sh = payload.get("demo_shift") or {}
                img_bytes, _ = vision_seams.build_two_plates_demo_image(
                    shift_x_mm=float(sh.get("dx", 0.0)),
                    shift_y_mm=float(sh.get("dy", 0.0)),
                    rot_deg=float(sh.get("drz", 0.0)),
                )
            elif payload.get("demo"):
                img_bytes, _ = vision_seams.build_demo_vision_image()
            else:
                b64 = str(payload.get("image_b64") or "")
                if "," in b64 and b64.startswith("data:"):
                    b64 = b64.split(",", 1)[1]
                import base64 as _b64

                img_bytes = _b64.b64decode(b64)
            import cv2 as _cv2

            img = _cv2.imdecode(np.frombuffer(img_bytes, dtype=np.uint8), _cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError("Imagem inválida para sincronização fiducial.")
            img, _ = fiducial.undistort_if_calibrated(img, cfg.get("camera_intrinsics"))
            gray = _cv2.cvtColor(img, _cv2.COLOR_BGR2GRAY)
            markers = fiducial.detect_fiducial_markers(gray, dictionary=str(cfg.get("dictionary", "auto")))
            mid = int(cfg.get("marker_id", 0))
            if mid not in markers:
                raise ValueError(f"Marcador ArUco ID={mid} não encontrado na imagem.")
            p6 = fiducial.estimate_marker_pose_6d(
                markers[mid]["corners_px"],
                gray.shape,
                marker_size_mm=float(cfg.get("marker_size_mm", 50.0)),
                origin_anchor=str(cfg.get("origin_anchor", "c0")),
                intrinsics=cfg.get("camera_intrinsics"),
            )
            T_sm = p6["T_sensor_marker"]
            approx_intrinsics = bool(p6["approximate_intrinsics"])
            fmid = int(cfg.get("fixed_marker_id", 1))
            if fmid in markers:
                f6 = fiducial.estimate_marker_pose_6d(
                    markers[fmid]["corners_px"],
                    gray.shape,
                    marker_size_mm=float(cfg.get("marker_size_mm", 50.0)),
                    origin_anchor=str(cfg.get("origin_anchor", "c0")),
                    intrinsics=cfg.get("camera_intrinsics"),
                )
                T_sf = f6["T_sensor_marker"]
        else:
            with self._scene_lock:
                cur = self._active_scene
            fid_meta = (cur or {}).get("web_scene", {}).get("fiducial") or {}
            if not fid_meta.get("detected") or not fid_meta.get("T_sensor_marker"):
                raise ValueError(
                    "Nenhuma cena com marcador ArUco 6D detectado. Carregue uma foto com ArUco primeiro."
                )
            T_sm = np.asarray(fid_meta["T_sensor_marker"], dtype=np.float64)
            approx_intrinsics = bool(fid_meta.get("approximate_intrinsics", True))
            if fid_meta.get("T_sensor_fixed_marker"):
                T_sf = np.asarray(fid_meta["T_sensor_fixed_marker"], dtype=np.float64)

        robot_pose = payload.get("robot_pose") or self.get_status().get("live_pose")
        res = fiducial.compute_base_to_marker(
            T_sm,
            cfg,
            robot_tcp_pose=robot_pose,
            T_sensor_fixed_marker=T_sf,
            reference_plane=ref_plane,
        )
        if (not res["safety_ok"]) and (not force):
            raise ValueError(" ; ".join(res["warnings"]) + " (use force=true para sobrescrever).")

        plane_to_save = dict(res["plane"])
        plane_to_save["name"] = target_name
        saved = self.save_plane(plane_to_save)["plane"]
        warnings = list(res["warnings"])
        if approx_intrinsics:
            warnings.append("PnP usou intrínsecos aproximados; calibre a lente (K, D) para precisão < 0,5 mm.")
        self.audit("fiducial_plane_synced", mode=cfg["mount_mode"], plane=saved["name"], delta=res["delta"])
        return {
            "ok": True,
            "applied": True,
            "plane": saved,
            "delta": res["delta"],
            "raw_tilt_deg": res["raw_tilt_deg"],
            "safety_ok": res["safety_ok"],
            "warnings": warnings,
            "mount_mode": cfg["mount_mode"],
            "approximate_intrinsics": approx_intrinsics,
        }

    # ------------------------------------------------------------------ Cena CAM (CAD + Visão + Perfilômetro)
    def list_scene_demos(self) -> Dict[str, Any]:
        return {
            "ok": True,
            "cad_demos": cad_seams.list_demo_assemblies(),
            "vision_demos": [
                {
                    "slug": "two_plates",
                    "title": "Duas Placas Metálicas + ArUco (50 mm)",
                    "desc": "Chapas paralelas com fenda e marcador DICT_4X4_50 ID=0 na origem (0,0,0)",
                },
                {
                    "slug": "bench_photo_demo",
                    "title": "Foto da Bancada (ArUco + 3 Fendas)",
                    "desc": "Chapa metálica com marcador ArUco 50 mm e 3 juntas planares",
                },
            ],
            "profilometer_demos": [
                {
                    "slug": "two_plates_laser_3d",
                    "title": "Demo 2 Placas · Perfilômetro Laser 3D",
                    "desc": "Nuvem XYZ de duas chapas metálicas com empenamento Z e fenda em V/I no frame ArUco",
                }
            ],
        }

    def get_active_scene(self) -> Dict[str, Any]:
        with self._scene_lock:
            if not self._active_scene:
                return {"ok": True, "scene": None, "candidate_seams": []}
            return {
                "ok": True,
                "scene": self._active_scene["web_scene"],
                "candidate_seams": self._active_scene["candidate_seams"],
            }

    def clear_active_scene(self) -> Dict[str, Any]:
        with self._scene_lock:
            self._active_scene = None
        return {"ok": True, "scene": None, "candidate_seams": []}

    @staticmethod
    def _parse_detect_opts(raw: Any) -> Dict[str, Any]:
        d = raw if isinstance(raw, dict) else {}
        return {
            "gap_tol_mm": max(0.2, min(25.0, float(d.get("gap_tol_mm", 2.5)))),
            "min_length_mm": max(2.0, min(500.0, float(d.get("min_length_mm", 12.0)))),
            "sharp_angle_deg": max(5.0, min(85.0, float(d.get("sharp_angle_deg", 25.0)))),
            "top_only": bool(d.get("top_only", False)),
        }

    def load_cad_scene(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        demo = payload.get("demo")
        if demo:
            raw_parts = cad_seams.build_demo_assembly(str(demo))
            title = str(demo)
        else:
            files = payload.get("files") or []
            scale = float(payload.get("scale", 1.0))
            raw_parts = cad_seams.parse_assembly_files(files, scale=scale)
            title = str(files[0].get("name") or "Montagem CAD") if files else "Montagem CAD"

        place = payload.get("placement") or {}
        if not place and demo:
            place = {"auto_ground_z": True, "auto_center_xy": True}
        placed, xform = cad_seams.transform_parts(
            raw_parts,
            dx=float(place.get("dx", 0.0)),
            dy=float(place.get("dy", 0.0)),
            dz=float(place.get("dz", 0.0)),
            rz_deg=float(place.get("rz_deg", 0.0)),
            auto_ground_z=bool(place.get("auto_ground_z", True)),
            auto_center_xy=bool(place.get("auto_center_xy", True)),
        )
        opts = self._parse_detect_opts(payload.get("detect_opts"))
        seams = cad_seams.detect_assembly_seams(placed, **opts)
        scene_id = secrets.token_hex(4)
        web_scene = {
            "id": scene_id,
            "source": "cad_assembly",
            "title": title,
            "parts": cad_seams.serialize_scene_for_web(placed),
            "bounds": cad_seams.part_bounds(placed),
            "transform": xform,
            "detect_opts": opts,
        }
        with self._scene_lock:
            self._active_scene = {
                "id": scene_id,
                "source": "cad_assembly",
                "title": title,
                "raw_parts": raw_parts,
                "placed_parts": placed,
                "transform": xform,
                "detect_opts": opts,
                "web_scene": web_scene,
                "candidate_seams": seams,
            }
        self.audit("scene_cad_loaded", title=title, parts=len(placed), seams=len(seams))
        return {"ok": True, "scene": web_scene, "candidate_seams": seams}

    def redetect_scene_seams(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self._scene_lock:
            cur = self._active_scene
        if not cur:
            raise ValueError("Nenhuma peça, foto ou nuvem 3D carregada no momento.")
        if cur.get("source") == "profilometer_3d":
            return self._redetect_profilometer(cur, payload)
        if cur.get("source") == "vision_image":
            return self._redetect_vision(cur, payload)
        if cur.get("source") != "cad_assembly":
            raise ValueError("Nenhuma montagem CAD carregada no momento.")
        opts = self._parse_detect_opts(payload)
        seams = cad_seams.detect_assembly_seams(cur["placed_parts"], **opts)
        with self._scene_lock:
            if self._active_scene and self._active_scene["id"] == cur["id"]:
                self._active_scene["detect_opts"] = opts
                self._active_scene["web_scene"]["detect_opts"] = opts
                self._active_scene["candidate_seams"] = seams
        return {"ok": True, "scene": cur["web_scene"], "candidate_seams": seams}

    @staticmethod
    def _parse_profilometer_opts(raw: Any, base: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        d = {**(base or {}), **(raw if isinstance(raw, dict) else {})}
        return {
            "min_depth_mm": max(0.1, min(50.0, float(d.get("min_depth_mm", 0.6)))),
            "min_length_mm": max(2.0, min(500.0, float(d.get("min_length_mm", 15.0)))),
            "num_points": int(max(10, min(400, int(d.get("num_points", 60))))),
        }

    @staticmethod
    def _parse_vision_opts(raw: Any, base: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        d = {**(base or {}), **(raw if isinstance(raw, dict) else {})}
        return {
            "aruco_size_mm": max(5.0, min(500.0, float(d.get("aruco_size_mm", 50.0)))),
            "fallback_width_mm": max(20.0, min(3000.0, float(d.get("fallback_width_mm", 300.0)))),
            "min_length_mm": max(2.0, min(500.0, float(d.get("min_length_mm", 15.0)))),
            "threshold_c": max(1.0, min(40.0, float(d.get("threshold_c", 8.0)))),
            "num_points": int(max(10, min(400, int(d.get("num_points", 60))))),
            "origin_mode": "image_center" if str(d.get("origin_mode", "fiducial")) == "image_center" else "fiducial",
            "origin_anchor": "center" if str(d.get("origin_anchor", "c0")) == "center" else "c0",
        }

    def _redetect_profilometer(self, cur: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        pts = cur.get("points_xyz")
        if pts is None:
            raise ValueError("Nuvem 3D original indisponível; recarregue o arquivo do perfilômetro.")
        opts = self._parse_profilometer_opts(payload, cur.get("detect_opts"))
        cfg = self._fiducial_config
        res = profilometer_seams.detect_profilometer_seams(
            pts,
            marker_size_mm=float(cfg.get("marker_size_mm", 50.0)),
            origin_anchor=str(cfg.get("origin_anchor", "c0")),
            title=str(cur.get("title") or "Perfilômetro Laser 3D"),
            **opts,
        )
        web_scene = {"id": cur["id"], **res["scene"], "detect_opts": opts}
        seams = res["candidate_seams"]
        with self._scene_lock:
            if self._active_scene and self._active_scene["id"] == cur["id"]:
                self._active_scene["detect_opts"] = opts
                self._active_scene["web_scene"] = web_scene
                self._active_scene["candidate_seams"] = seams
        self.audit("scene_profilometer_redetected", seams=len(seams), **opts)
        return {"ok": True, "scene": web_scene, "candidate_seams": seams}

    def _redetect_vision(self, cur: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        req: Dict[str, Any] = dict(self._parse_vision_opts(payload, cur.get("vision_opts")))
        if cur.get("demo"):
            req["demo"] = cur["demo"]
        elif cur.get("image_b64"):
            req["image_b64"] = cur["image_b64"]
        else:
            raise ValueError("Foto original indisponível; reabra a imagem da bancada.")
        return self.load_vision_scene(req)

    def transform_active_scene(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self._scene_lock:
            cur = self._active_scene
        if not cur or cur.get("source") != "cad_assembly":
            raise ValueError("Nenhuma montagem CAD carregada para reposicionar.")
        placed, xform = cad_seams.transform_parts(
            cur["raw_parts"],
            dx=float(payload.get("dx", 0.0)),
            dy=float(payload.get("dy", 0.0)),
            dz=float(payload.get("dz", 0.0)),
            rz_deg=float(payload.get("rz_deg", 0.0)),
            auto_ground_z=bool(payload.get("auto_ground_z", False)),
            auto_center_xy=bool(payload.get("auto_center_xy", False)),
        )
        opts = cur["detect_opts"]
        seams = cad_seams.detect_assembly_seams(placed, **opts)
        web_scene = {
            **cur["web_scene"],
            "parts": cad_seams.serialize_scene_for_web(placed),
            "bounds": cad_seams.part_bounds(placed),
            "transform": xform,
        }
        with self._scene_lock:
            if self._active_scene and self._active_scene["id"] == cur["id"]:
                self._active_scene["placed_parts"] = placed
                self._active_scene["transform"] = xform
                self._active_scene["web_scene"] = web_scene
                self._active_scene["candidate_seams"] = seams
        return {"ok": True, "scene": web_scene, "candidate_seams": seams}

    def load_vision_scene(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        cfg = self._fiducial_config
        demo = payload.get("demo")
        if demo == "two_plates":
            sh = payload.get("demo_shift") or {}
            img_bytes, meta = vision_seams.build_two_plates_demo_image(
                shift_x_mm=float(sh.get("dx", 0.0)),
                shift_y_mm=float(sh.get("dy", 0.0)),
                rot_deg=float(sh.get("drz", 0.0)),
            )
            aruco_mm = float(payload.get("aruco_size_mm", meta["aruco_size_mm"]))
        elif demo:
            img_bytes, meta = vision_seams.build_demo_vision_image()
            aruco_mm = float(payload.get("aruco_size_mm", meta["aruco_size_mm"]))
        else:
            b64 = str(payload.get("image_b64") or "")
            if not b64:
                raise ValueError("Informe 'image_b64' ou 'demo: true'.")
            if "," in b64 and b64.startswith("data:"):
                b64 = b64.split(",", 1)[1]
            import base64 as _b64

            img_bytes = _b64.b64decode(b64)
            aruco_mm = float(payload.get("aruco_size_mm", cfg.get("marker_size_mm", 50.0)))

        vopts = self._parse_vision_opts({
            **payload,
            "aruco_size_mm": aruco_mm,
            "origin_anchor": payload.get("origin_anchor", cfg.get("origin_anchor", "c0")),
        })
        res = vision_seams.detect_vision_seams(
            img_bytes,
            aruco_size_mm=vopts["aruco_size_mm"],
            fallback_width_mm=vopts["fallback_width_mm"],
            min_length_mm=vopts["min_length_mm"],
            threshold_c=vopts["threshold_c"],
            num_points=vopts["num_points"],
            origin_mode=vopts["origin_mode"],
            marker_id=int(payload.get("marker_id", cfg.get("marker_id", 0))),
            dictionary=str(payload.get("dictionary", cfg.get("dictionary", "auto"))),
            origin_anchor=vopts["origin_anchor"],
            intrinsics=payload.get("intrinsics") or cfg.get("camera_intrinsics"),
            enhance_metal=bool(payload.get("enhance_metal", True)),
            fixed_marker_id=int(cfg.get("fixed_marker_id", 1)) if cfg.get("mount_mode") == "dual_aruco" else None,
        )
        scene_id = secrets.token_hex(4)
        web_scene = {"id": scene_id, **res["scene"]}
        if demo == "two_plates":
            web_scene["title"] = "Duas Placas + ArUco (50 mm)"
        seams = res["candidate_seams"]
        with self._scene_lock:
            self._active_scene = {
                "id": scene_id,
                "source": "vision_image",
                "web_scene": web_scene,
                "candidate_seams": seams,
                "demo": demo if demo else None,
                "image_b64": None if demo else str(payload.get("image_b64") or ""),
                "vision_opts": vopts,
            }
        web_scene["vision_opts"] = vopts
        self.audit("scene_vision_loaded", calibration=web_scene["calibration"], seams=len(seams))
        out: Dict[str, Any] = {"ok": True, "scene": web_scene, "candidate_seams": seams}
        if payload.get("auto_sync_plane") and web_scene.get("aruco_detected"):
            try:
                out["synced_plane"] = self.sync_plane_from_fiducial({"force": bool(payload.get("force_sync", False))})
            except Exception as exc:
                out["sync_warning"] = str(exc)
        return out

    def load_profilometer_scene(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        cfg = self._fiducial_config
        if payload.get("demo"):
            demo_scan = profilometer_seams.build_demo_profilometer_scan(
                warp_z_mm=float(payload.get("warp_z_mm", 2.0))
            )
            pts = demo_scan["points_xyz"]
            title = demo_scan["title"]
        elif payload.get("points_xyz") is not None:
            pts = np.asarray(payload["points_xyz"], dtype=np.float64)
            title = str(payload.get("title") or "Perfilômetro Laser 3D")
        elif payload.get("file_b64"):
            b64 = str(payload["file_b64"])
            if "," in b64 and b64.startswith("data:"):
                b64 = b64.split(",", 1)[1]
            import base64 as _b64

            raw_bytes = _b64.b64decode(b64)
            filename = str(payload.get("filename") or "scan.csv")
            pts = profilometer_seams.parse_profilometer_file(raw_bytes, filename=filename)
            title = filename
        else:
            raise ValueError("Informe 'demo: true', 'file_b64' ou 'points_xyz'.")

        popts = self._parse_profilometer_opts(payload)
        res = profilometer_seams.detect_profilometer_seams(
            pts,
            marker_size_mm=float(payload.get("aruco_size_mm", cfg.get("marker_size_mm", 50.0))),
            origin_anchor=str(payload.get("origin_anchor", cfg.get("origin_anchor", "c0"))),
            title=title,
            **popts,
        )
        scene_id = secrets.token_hex(4)
        web_scene = {"id": scene_id, **res["scene"], "detect_opts": popts}
        seams = res["candidate_seams"]
        with self._scene_lock:
            self._active_scene = {
                "id": scene_id,
                "source": "profilometer_3d",
                "title": title,
                "points_xyz": np.asarray(pts, dtype=np.float64),
                "detect_opts": popts,
                "web_scene": web_scene,
                "candidate_seams": seams,
            }
        self.audit("scene_profilometer_loaded", title=title, seams=len(seams))
        return {"ok": True, "scene": web_scene, "candidate_seams": seams}

    @staticmethod
    def optimize_seams_order(payload: Dict[str, Any]) -> Dict[str, Any]:
        items = payload.get("items") or []
        if not isinstance(items, list):
            raise ValueError("'items' deve ser uma lista.")
        raw_start = payload.get("start_xyz") or [0.0, 0.0, 0.0]
        start = (float(raw_start[0]), float(raw_start[1]), float(raw_start[2]))
        res = cad_seams.optimize_seam_order(items, start_xyz=start)
        return {"ok": True, **res}


_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}


_MAX_BODY_BYTES = 2 * 1024 * 1024
_MAX_UPLOAD_BYTES = 25 * 1024 * 1024
_FAVICON_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    b'<rect width="32" height="32" rx="6" fill="#0f172a"/>'
    b'<circle cx="16" cy="16" r="9" fill="none" stroke="#38bdf8" stroke-width="2.5"/>'
    b'<circle cx="16" cy="16" r="2.5" fill="#f8fafc"/>'
    b"</svg>"
)
_LOOPBACK_HOSTNAMES = ("127.0.0.1", "localhost", "[::1]")
_SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    (
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'",
    ),
)


class _RequestRejected(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class _StudioHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64


def make_http_server(controller: BridgeController, host: str, port: int) -> ThreadingHTTPServer:
    ui_session_token = secrets.token_urlsafe(24)
    httpd_ref: Dict[str, Any] = {}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        wbufsize = -1

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(15.0)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def end_headers(self) -> None:
            for name, value in _SECURITY_HEADERS:
                self.send_header(name, value)
            super().end_headers()

        def _is_loopback(self) -> bool:
            return self.client_address[0] in ("127.0.0.1", "::1")

        def _bound_port(self) -> int:
            srv = httpd_ref.get("srv")
            return int(srv.server_address[1]) if srv is not None else int(port)

        def _host_is_loopback(self) -> bool:
            """Anti DNS-rebinding: o cookie de sessão só vale com Host literal de loopback.

            Um domínio externo que resolva para 127.0.0.1 chega aqui com Host: evil.example:8080 e
            não recebe nem usa o cookie (Bearer continua aceito: o atacante não conhece o token).
            """
            raw = (self.headers.get("Host") or "").strip().lower()
            allowed = {f"{h}:{self._bound_port()}" for h in _LOOPBACK_HOSTNAMES}
            return raw in allowed

        def _origin_ok(self) -> bool:
            """Origin ausente (navegação/curl) ou exatamente a própria origem loopback."""
            origin = (self.headers.get("Origin") or "").strip().lower()
            if not origin:
                return True
            return origin == f"http://{(self.headers.get('Host') or '').strip().lower()}"

        def _send_json(self, status_code: int, payload: Dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()

        def _send_static(self, file_path: Path, set_ui_cookie: bool = False) -> None:
            if not file_path.exists() or not file_path.is_file():
                self._send_json(404, {"ok": False, "error": "Arquivo estático não encontrado."})
                return
            data = file_path.read_bytes()
            ctype = _CONTENT_TYPES.get(file_path.suffix.lower(), "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            if set_ui_cookie and self._is_loopback() and self._host_is_loopback():
                self.send_header(
                    "Set-Cookie",
                    f"hcr14_ui={ui_session_token}; HttpOnly; SameSite=Strict; Path=/",
                )
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()

        def _cookie_session_ok(self) -> bool:
            if not (self._is_loopback() and self._host_is_loopback() and self._origin_ok()):
                return False
            # same-site NÃO basta: localhost:3000 é same-site com localhost:8080 e cookies não
            # isolam porta. Só a própria origem (ou navegação direta, 'none') usa a sessão.
            sfs = (self.headers.get("Sec-Fetch-Site") or "").lower()
            if sfs not in ("", "same-origin", "none"):
                return False
            raw_cookie = self.headers.get("Cookie", "")
            if not raw_cookie:
                return False
            jar = SimpleCookie()
            try:
                jar.load(raw_cookie)
            except Exception:
                return False
            morsel = jar.get("hcr14_ui")
            return morsel is not None and secrets.compare_digest(morsel.value, ui_session_token)

        def _check_auth(self) -> bool:
            auth = self.headers.get("Authorization", "")
            if secrets.compare_digest(auth.encode("utf-8"), f"Bearer {controller.auth_token}".encode("utf-8")):
                return True
            if self._cookie_session_ok():
                return True
            self._send_json(401, {"ok": False, "error": "Unauthorized: Bearer token inválido."})
            return False

        def _read_json(self, max_bytes: int = _MAX_BODY_BYTES) -> Dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise _RequestRejected(400, "Content-Length inválido.")
            if length < 0 or length > max_bytes:
                raise _RequestRejected(413, f"Corpo excede {max_bytes} bytes.")
            if length > 0:
                # Exigir application/json força preflight CORS em qualquer POST cross-origin
                ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ctype != "application/json":
                    # Drena o corpo antes de responder 415: no loopback Windows, fechar o socket
                    # com bytes não lidos emite TCP RST (WinError 10053) antes do cliente ler o 415.
                    self.rfile.read(length)
                    raise _RequestRejected(415, "Content-Type deve ser application/json.")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise _RequestRejected(400, f"JSON inválido: {exc}")
            if not isinstance(data, dict):
                raise _RequestRejected(400, "Corpo JSON deve ser um objeto.")
            return data

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send_json(200, {"ok": True, "service": "hcr14-bridge", "simulation": controller.simulation})
                return
            if path == "/favicon.ico":
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml")
                self.send_header("Content-Length", str(len(_FAVICON_SVG)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(_FAVICON_SVG)
                self.wfile.flush()
                return
            if path in ("/", "/index.html", "/studio"):
                self._send_static(controller.web_dir / "index.html", set_ui_cookie=True)
                return
            if path.startswith("/assets/"):
                rel = unquote(path[len("/assets/") :])
                if "/" in rel or "\\" in rel or ".." in rel:
                    self._send_json(400, {"ok": False, "error": "Caminho inválido."})
                    return
                self._send_static(controller.web_dir / rel)
                return
            if not self._check_auth():
                return
            try:
                if path == "/status":
                    self._send_json(200, controller.get_status())
                    return
                if path == "/recipes":
                    self._send_json(200, {"ok": True, "recipes": controller.list_recipes()})
                    return
                if path == "/planes":
                    self._send_json(200, controller.list_planes())
                    return
                if path == "/fiducial/config":
                    self._send_json(200, controller.get_fiducial_config())
                    return
                if path == "/scene/demos":
                    self._send_json(200, controller.list_scene_demos())
                    return
                if path == "/scene/current":
                    self._send_json(200, controller.get_active_scene())
                    return
                if path.startswith("/recipes/"):
                    slug = unquote(path[len("/recipes/") :])
                    self._send_json(200, {"ok": True, "slug": slug, "recipe": controller.load_recipe(slug)})
                    return
                self._send_json(404, {"ok": False, "error": f"Rota não encontrada: {path}"})
            except FileNotFoundError as exc:
                self._send_json(404, {"ok": False, "error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if not self._check_auth():
                return
            try:
                max_len = _MAX_UPLOAD_BYTES if path in ("/scene/cad", "/scene/vision", "/scene/profilometer") else _MAX_BODY_BYTES
                body = self._read_json(max_bytes=max_len)
                if path == "/arm":
                    res = controller.set_armed(
                        armed=bool(body.get("armed", True)),
                        operator_confirmed=bool(body.get("operator_confirmed", False)),
                    )
                    self._send_json(200, res)
                    return
                if path == "/disarm":
                    self._send_json(200, controller.set_armed(armed=False, operator_confirmed=False))
                    return
                if path == "/stop":
                    self._send_json(200, controller.emergency_stop())
                    return
                if path == "/config":
                    self._send_json(200, controller.update_runtime_config(body))
                    return
                if path == "/command":
                    step = body["step"]
                    dry_run = bool(body.get("dry_run", True))
                    self._send_json(200, controller.run_steps([step], dry_run=dry_run))
                    return
                if path == "/trajectory":
                    steps = body["steps"]
                    dry_run = bool(body.get("dry_run", True))
                    self._send_json(200, controller.run_steps(steps, dry_run=dry_run))
                    return
                if path == "/registers/read":
                    start = int(body["start_addr"])
                    count = int(body.get("count", 6))
                    fc = int(body.get("fc", 3))
                    self._send_json(200, controller.read_raw_registers(start, count, fc=fc))
                    return
                if path == "/telemetry/scan-currents":
                    self._send_json(200, controller.scan_current_candidate_blocks())
                    return
                if path == "/geometry/parse":
                    expr = str(body.get("expression", ""))
                    self._send_json(200, {"ok": True, "object": parse_geogebra_command(expr)})
                    return
                if path == "/geometry/compile":
                    recipe = body.get("recipe", body)
                    self._send_json(200, controller.compile_studio_recipe(recipe))
                    return
                if path == "/geometry/execute":
                    recipe = body.get("recipe", body)
                    async_exec = bool(body.get("async", True))
                    self._send_json(200, controller.execute_studio_recipe(recipe, async_exec=async_exec))
                    return
                if path == "/recipes":
                    name = str(body.get("name") or body.get("slug") or "")
                    recipe = body.get("recipe") or {}
                    self._send_json(200, controller.save_recipe(name, recipe))
                    return
                if path == "/planes":
                    self._send_json(200, controller.save_plane(body))
                    return
                if path == "/planes/extract":
                    self._send_json(200, controller.extract_plane_by_name(str(body.get("name") or "")))
                    return
                if path == "/fiducial/config":
                    self._send_json(200, controller.update_fiducial_config(body))
                    return
                if path == "/fiducial/sync-plane":
                    self._send_json(200, controller.sync_plane_from_fiducial(body))
                    return
                if path == "/scene/cad":
                    self._send_json(200, controller.load_cad_scene(body))
                    return
                if path == "/scene/vision":
                    self._send_json(200, controller.load_vision_scene(body))
                    return
                if path == "/scene/profilometer":
                    self._send_json(200, controller.load_profilometer_scene(body))
                    return
                if path == "/scene/redetect":
                    self._send_json(200, controller.redetect_scene_seams(body))
                    return
                if path == "/scene/transform":
                    self._send_json(200, controller.transform_active_scene(body))
                    return
                if path == "/scene/optimize-order":
                    self._send_json(200, controller.optimize_seams_order(body))
                    return
                self._send_json(404, {"ok": False, "error": f"Rota não encontrada: {path}"})
            except _RequestRejected as exc:
                self._send_json(exc.status, {"ok": False, "error": str(exc)})
            except SafetyViolationError as exc:
                self._send_json(400, {"ok": False, "error": f"SafetyViolationError: {exc}"})
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except (MotionBusyError, ChannelBusyError) as exc:
                self._send_json(409, {"ok": False, "error": f"MotionBusyError: {exc}"})
            except NotImplementedError as exc:
                self._send_json(501, {"ok": False, "error": str(exc)})
            except TimeoutError as exc:
                self._send_json(504, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

        def do_DELETE(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if not self._check_auth():
                return
            try:
                if path.startswith("/recipes/"):
                    slug = unquote(path[len("/recipes/") :])
                    self._send_json(200, controller.delete_recipe(slug))
                    return
                if path.startswith("/planes/"):
                    slug = unquote(path[len("/planes/") :])
                    self._send_json(200, controller.delete_plane(slug))
                    return
                if path == "/scene":
                    self._send_json(200, controller.clear_active_scene())
                    return
                self._send_json(404, {"ok": False, "error": f"Rota não encontrada: {path}"})
            except FileNotFoundError as exc:
                self._send_json(404, {"ok": False, "error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

    srv = _StudioHTTPServer((host, port), Handler)
    httpd_ref["srv"] = srv
    return srv


def load_settings(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main() -> None:
    default_cfg = Path(__file__).parent / "bridge_settings.json"
    parser = argparse.ArgumentParser(description="Servidor Ponte + Motion Studio Hanwha HCR-14")
    parser.add_argument("--config", type=Path, default=default_cfg, help="Caminho para arquivo JSON de configuração.")
    parser.add_argument(
        "--sim",
        action="store_true",
        help="Sobe o robô virtual (MockModbusHCR14) embutido para testar o Motion Studio offline.",
    )
    parser.add_argument("--port", type=int, default=None, help="Sobrescreve a porta HTTP (padrão do config: 8080).")
    parser.add_argument("--open", action="store_true", help="Abre o HCR-14 Motion Studio no navegador.")
    args = parser.parse_args()

    if args.config.exists():
        settings = load_settings(args.config)
    elif args.sim:
        settings = load_settings(Path(__file__).parent / "bridge_settings.example.json")
    else:
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {args.config}")

    mock_robot = None
    if args.sim:
        from mock_hcr14_client import MockModbusHCR14

        settings = dict(settings)
        settings["transport"] = "modbus"
        settings["modbus_host"] = "127.0.0.1"
        settings["modbus_command_server_host"] = "127.0.0.1"
        settings["modbus_command_server_port"] = 0
        settings["modbus_batch_max_poses"] = 16
        settings["speed_override_pct"] = 100.0
        settings["handshake_overhead_s"] = 0.04
        settings["simulation"] = True

    controller = BridgeController(settings)
    controller.start()

    if args.sim:
        from mock_hcr14_client import MockModbusHCR14

        mock_robot = MockModbusHCR14(
            controller.hub.cmd_server.bound_port,
            signal_hz=25.0,
            script_wait_s=0.01,
            motion_time_scale=0.35,
            batch_enabled=True,
        )
        mock_robot.start()
        controller.hub.client.port = mock_robot.robot_port
        # Move pose inicial do simulador para centro seguro da bancada
        mock_robot._set_pose([350.0, 0.0, 50.0, 180.0, 0.0, 0.0])

    http_host = str(settings.get("bridge_http_host", "127.0.0.1"))
    http_port = int(args.port if args.port is not None else settings.get("bridge_http_port", 8080))
    httpd = make_http_server(controller, http_host, http_port)
    studio_url = f"http://{http_host}:{http_port}/"

    print(f"[hcr14-bridge] Motion Studio & HTTP REST ativos em {studio_url}")
    if args.sim:
        print(f"[hcr14-bridge] MODO SIMULAÇÃO ativo (MockModbusHCR14 porta {mock_robot.robot_port}, MOVE_L_BATCH=16)")
    elif settings.get("transport", "modbus") == "modbus":
        print(
            f"[hcr14-bridge] Modbus cliente -> {settings.get('modbus_host')}:{settings.get('modbus_port')} | "
            f"Modbus command server -> {settings.get('modbus_command_server_host')}:{settings.get('modbus_command_server_port')}"
        )
    else:
        print(
            f"[hcr14-bridge] Socket TCP -> {settings.get('robot_socket_host')}:{settings.get('robot_socket_port')}"
        )

    if args.open:
        threading.Timer(0.4, lambda: webbrowser.open(studio_url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[hcr14-bridge] Encerrando servidor ponte...")
    finally:
        httpd.server_close()
        if mock_robot is not None:
            mock_robot.stop()
        controller.stop()


if __name__ == "__main__":
    main()
