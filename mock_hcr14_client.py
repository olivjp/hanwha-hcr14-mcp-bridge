"""Simuladores offline do Hanwha HCR-14 (modo Socket TCP e modo Modbus TCP híbrido)."""
from __future__ import annotations

import socket
import threading
import time
from typing import Dict, List, Optional

from modbus_transport import (
    ACK_REG_ADDR,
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
    """Simulador completo da arquitetura Modbus TCP Híbrida do HCR-14:
    1. Servidor Modbus nativo do robô (300..305 juntas, 330..335 temps, 400..405 pose)
    2. Cliente MODBUS TCP do Rodi (polling 10 Hz em 128..143 no notebook e escrevendo ACK/STATUS em 144..145)
    """

    def __init__(self, notebook_cmd_port: int, notebook_host: str = "127.0.0.1") -> None:
        self.robot_server = LocalModbusCommandServer("127.0.0.1", 0)
        self.notebook_host = notebook_host
        self.notebook_cmd_port = notebook_cmd_port
        self.dos: Dict[int, bool] = {0: False}
        self.executed_cmds: List[int] = []
        self._stop = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None

    @property
    def robot_port(self) -> int:
        return self.robot_server.bound_port

    def start(self) -> None:
        self.robot_server.start()
        self._set_pose([588.4, 781.4, -13.7, -179.8, -0.9, -139.6])
        self._set_joints([61.1, -117.8, -91.6, -61.4, 90.2, 110.8])
        self.robot_server.set_registers(REG_TEMPS_START, [35, 36, 37, 38, 40, 41])
        self._stop.clear()
        self._poll_thread = threading.Thread(target=self._rodi_poll_loop, daemon=True)
        self._poll_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._poll_thread is not None:
            self._poll_thread.join(timeout=2.0)
        self.robot_server.stop()

    def _set_pose(self, pose: List[float]) -> None:
        self.robot_server.set_registers(
            REG_TCP_POSE_START, [int16_to_uint16(round(v * 10.0)) for v in pose]
        )

    def _set_joints(self, joints: List[float]) -> None:
        self.robot_server.set_registers(
            REG_JOINTS_START, [int16_to_uint16(round(v * 10.0)) for v in joints]
        )

    def _rodi_poll_loop(self) -> None:
        cli = ModbusTCPClient(self.notebook_host, self.notebook_cmd_port, unit_id=1, timeout_s=1.0)
        last_ack = 0
        while not self._stop.is_set():
            try:
                raw = cli.read_registers(CMD_BASE_ADDR, CMD_REG_COUNT, fc=0x04)
                seq = uint16_to_int16(raw[0])
                if seq > 0 and seq != last_ack:
                    cmd = uint16_to_int16(raw[1])
                    cli.write_single_register(STATUS_REG_ADDR, 1)  # BUSY
                    vals = [uint16_to_int16(r) / 10.0 for r in raw[2:8]]
                    if cmd in (1, 2):  # MOVE_L / MOVE_ARC
                        self._set_pose(vals)
                        status = 0
                    elif cmd == 3:  # MOVE_J
                        self._set_joints(vals)
                        status = 0
                    elif cmd == 4:  # SET_DO
                        pin = uint16_to_int16(raw[2])
                        st = uint16_to_int16(raw[3]) == 1
                        self.dos[pin] = st
                        status = 0
                    elif cmd == 99:  # STOP
                        self.dos[0] = False
                        status = 0
                    else:
                        status = 2
                    self.executed_cmds.append(cmd)
                    cli.write_single_register(STATUS_REG_ADDR, status)
                    cli.write_single_register(ACK_REG_ADDR, seq)
                    last_ack = seq
            except Exception:
                pass
            time.sleep(0.05)
