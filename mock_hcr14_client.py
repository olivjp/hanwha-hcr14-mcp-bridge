"""Simuladores offline do Hanwha HCR-14 (modo Socket TCP e modo Modbus TCP híbrido)."""
from __future__ import annotations

import socket
import threading
import time
from typing import Dict, List, Optional

from modbus_transport import (
    ACK_REG_ADDR,
    BATCH_BASE_ADDR,
    BATCH_MAX_POSES,
    BATCH_REG_COUNT,
    CMD_BASE_ADDR,
    CMD_REG_COUNT,
    LocalModbusCommandServer,
    ModbusTCPClient,
    REG_JOINTS_START,
    REG_TCP_POSE_START,
    REG_TEMPS_START,
    STATUS_REG_ADDR,
    int16_to_uint16,
    uint16_to_int16,
)


class MockSocketRobot:
    """Simulador de cliente Socket TCP conectando ao RobotSocketHub."""

    def __init__(self, host: str = "127.0.0.1", port: int = 7001) -> None:
        self.host = host
        self.port = port
        self.pose = [588.4, 781.4, -13.7, -179.8, -0.9, -139.6]
        self.joints = [61.1, -117.8, -91.6, -61.4, 90.2, 110.8]
        self.dos: Dict[int, bool] = {0: False}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        with socket.create_connection((self.host, self.port), timeout=5.0) as sock:
            sock.settimeout(0.2)
            buf = bytearray()
            while not self._stop.is_set():
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buf.extend(chunk)
                while b"\n" in buf:
                    raw, _, rest = buf.partition(b"\n")
                    buf = bytearray(rest)
                    reply = self._handle(raw.decode("utf-8", errors="replace").strip())
                    sock.sendall((reply + "\n").encode("utf-8"))

    def _handle(self, line: str) -> str:
        parts = line.split("|")
        if len(parts) < 3 or parts[0] != "REQ":
            return "RES|0|ERR|Malformed"
        req_id, cmd = parts[1], parts[2]
        args = parts[3:]
        if cmd == "GET_POSE":
            return f"RES|{req_id}|OK|{','.join(f'{v:.2f}' for v in self.pose)}"
        if cmd == "MOVE_L":
            self.pose = [float(a) for a in args[:6]]
            return f"RES|{req_id}|OK|MOVED_L"
        if cmd == "MOVE_ARC":
            self.pose = [float(a) for a in args[6:12]]
            return f"RES|{req_id}|OK|MOVED_ARC"
        if cmd == "MOVE_J":
            self.joints = [float(a) for a in args[:6]]
            return f"RES|{req_id}|OK|MOVED_J"
        if cmd == "SET_DO":
            self.dos[int(args[0])] = int(args[1]) == 1
            return f"RES|{req_id}|OK|DO_SET"
        if cmd == "STOP":
            self.dos[0] = False
            return f"RES|{req_id}|OK|STOPPED"
        if cmd == "WAIT":
            return f"RES|{req_id}|OK|WAITED"
        if cmd == "SET_TCP":
            return f"RES|{req_id}|OK|TCP_SET"
        return f"RES|{req_id}|ERR|Unknown {cmd}"


class MockModbusHCR14:
    """Simulador da arquitetura Modbus TCP Híbrida do HCR-14 com modelo de ciclo do Rodi.

    1. Servidor Modbus nativo do robô (300..305 juntas, 330..335 temps, 400..405 pose).
    2. Cliente MODBUS TCP do Rodi modelado como no controlador real, em duas threads:
       - ciclo de sinais a `signal_hz` (escreve MB_ACK e depois MB_STATUS em FC 0x06 separados,
         ordem adversa de propósito; depois lê MB_CMD e, se habilitado, MB_BATCH via FC 0x04);
       - loop do script ES5 (`loop` + `wait script_wait_s`) que só enxerga os valores do último
         ciclo de sinais e bloqueia durante o movimento (tempo = distância / vel * motion_time_scale).
    """

    def __init__(
        self,
        notebook_cmd_port: int,
        notebook_host: str = "127.0.0.1",
        signal_hz: float = 20.0,
        script_wait_s: float = 0.0,
        motion_time_scale: float = 0.0,
        batch_enabled: bool = True,
    ) -> None:
        self.robot_server = LocalModbusCommandServer("127.0.0.1", 0)
        self.notebook_host = notebook_host
        self.notebook_cmd_port = notebook_cmd_port
        self.signal_period_s = 1.0 / float(signal_hz)
        self.script_wait_s = float(script_wait_s)
        self.motion_time_scale = float(motion_time_scale)
        self.batch_enabled = bool(batch_enabled)
        self.dos: Dict[int, bool] = {0: False}
        self.executed_cmds: List[int] = []
        self.executed_poses: List[List[float]] = []
        self.fail_cmds: set = set()  # códigos de cmd que o 'Rodi' responde com MB_STATUS=2
        self._pose = [588.4, 781.4, -13.7, -179.8, -0.9, -139.6]
        # Espelho local dos sinais (o script ES5 só vê o que o ciclo de sinais copiou)
        self._sig_lock = threading.Lock()
        self._in_cmd: List[int] = [0] * CMD_REG_COUNT
        self._in_batch: List[int] = [0] * BATCH_REG_COUNT
        self._out_ack = 0
        self._out_status = 0
        self._stop = threading.Event()
        self._threads: List[threading.Thread] = []

    @property
    def robot_port(self) -> int:
        return self.robot_server.bound_port

    def start(self) -> None:
        self.robot_server.start()
        self._set_pose(self._pose)
        self._set_joints([61.1, -117.8, -91.6, -61.4, 90.2, 110.8])
        self.robot_server.set_registers(REG_TEMPS_START, [35, 36, 37, 38, 40, 41])
        self._stop.clear()
        self._threads = [
            threading.Thread(target=self._signal_cycle_loop, daemon=True),
            threading.Thread(target=self._script_loop, daemon=True),
        ]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=2.0)
        self.robot_server.stop()

    def _set_pose(self, pose: List[float]) -> None:
        self._pose = list(pose)
        self.robot_server.set_registers(
            REG_TCP_POSE_START, [int16_to_uint16(round(v * 10.0)) for v in pose]
        )

    def _set_joints(self, joints: List[float]) -> None:
        self.robot_server.set_registers(
            REG_JOINTS_START, [int16_to_uint16(round(v * 10.0)) for v in joints]
        )

    def _signal_cycle_loop(self) -> None:
        cli = ModbusTCPClient(self.notebook_host, self.notebook_cmd_port, unit_id=1, timeout_s=1.0)
        next_t = time.monotonic()
        try:
            while not self._stop.is_set():
                try:
                    with self._sig_lock:
                        ack, status = self._out_ack, self._out_status
                    cli.write_single_register(ACK_REG_ADDR, int16_to_uint16(ack))
                    cli.write_single_register(STATUS_REG_ADDR, int16_to_uint16(status))
                    cmd_regs = cli.read_registers(CMD_BASE_ADDR, CMD_REG_COUNT, fc=0x04)
                    batch_regs = (
                        cli.read_registers(BATCH_BASE_ADDR, BATCH_REG_COUNT, fc=0x04)
                        if self.batch_enabled
                        else None
                    )
                    with self._sig_lock:
                        self._in_cmd = cmd_regs
                        if batch_regs is not None:
                            self._in_batch = batch_regs
                except Exception:
                    pass
                next_t += self.signal_period_s
                delay = next_t - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                else:
                    next_t = time.monotonic()
        finally:
            cli.close()

    def _move_time_s(self, target: List[float], vel: float) -> float:
        if self.motion_time_scale <= 0 or vel <= 0:
            return 0.0
        dist = sum((a - b) ** 2 for a, b in zip(target[:3], self._pose[:3])) ** 0.5
        return dist / vel * self.motion_time_scale

    def _script_loop(self) -> None:
        while not self._stop.is_set():
            with self._sig_lock:
                raw = list(self._in_cmd)
                batch = list(self._in_batch)
                ack = self._out_ack
            seq = uint16_to_int16(raw[0])
            if seq > 0 and seq != ack and seq != -ack:
                cmd = uint16_to_int16(raw[1])
                if cmd == 6 and uint16_to_int16(batch[0]) != seq:
                    pass  # MB_BATCH ainda não sincronizado neste ciclo: tenta no próximo loop
                else:
                    with self._sig_lock:
                        self._out_status = 1  # BUSY
                    status = self._execute(cmd, raw, batch)
                    self.executed_cmds.append(cmd)
                    with self._sig_lock:
                        self._out_status = status
                        self._out_ack = -seq if status == 2 else seq  # ERR atômico no ACK
            time.sleep(max(self.script_wait_s, 0.001))

    def _move_to_pose(self, target: List[float], vel: float) -> None:
        dur = self._move_time_s(target, vel)
        if dur <= 0.0:
            self._set_pose(target)
            return
        start = list(self._pose)
        steps = max(1, min(40, int(dur / 0.03)))
        dt = dur / steps
        for s in range(1, steps + 1):
            if self._stop.is_set():
                return
            a = s / steps
            interp = [start[k] + (target[k] - start[k]) * a for k in range(6)]
            self._set_pose(interp)
            time.sleep(dt)

    def _execute(self, cmd: int, raw: List[int], batch: List[int]) -> int:
        if cmd in self.fail_cmds:
            return 2
        vals = [uint16_to_int16(r) / 10.0 for r in raw[2:8]]
        if cmd in (1, 2):  # MOVE_L / MOVE_ARC
            self._move_to_pose(vals, uint16_to_int16(raw[8]))
            self.executed_poses.append(vals)
            return 0
        if cmd == 3:  # MOVE_J
            self._set_joints(vals)
            return 0
        if cmd == 4:  # SET_DO
            self.dos[uint16_to_int16(raw[2])] = uint16_to_int16(raw[3]) == 1
            return 0
        if cmd == 6 and self.batch_enabled:  # MOVE_L_BATCH
            n = uint16_to_int16(raw[2])
            if not (1 <= n <= BATCH_MAX_POSES):
                return 2
            vel = uint16_to_int16(raw[8])
            for i in range(n):
                off = 1 + 6 * i
                pose = [uint16_to_int16(r) / 10.0 for r in batch[off : off + 6]]
                self._move_to_pose(pose, vel)
                self.executed_poses.append(pose)
            return 0
        if cmd == 99:  # STOP
            self.dos[0] = False
            return 0
        return 2  # ERR: comando não suportado
