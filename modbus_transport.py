"""Transporte Modbus TCP Híbrido validado para o Hanwha HCR-14 (Rodi v3.003.000.002).

Arquitetura bidirecional na porta 502:
1. ModbusTCPClient -> lê telemetria do servidor nativo do HCR-14 (192.168.1.104:502) via FC 0x03:
   - 300..305: Ângulos das juntas J1..J6 (int16, escala 0.1°)
   - 330..335: Temperaturas das juntas (int16, °C)
   - 400..405: Pose cartesiana do TCP X,Y,Z,Rx,Ry,Rz (int16, escala 0.1 mm / 0.1°)
2. LocalModbusCommandServer (0.0.0.0:502) -> escuta o cliente MODBUS TCP do Rodi:
   - 128..143 (MB_CMD, 16 regs, FC 0x04): seq, cmd, p1..p6, vel, acc, extra0..5
   - 144 (MB_ACK, FC 0x03/0x06): último cmd_seq concluído pelo Rodi
   - 145 (MB_STATUS, FC 0x03/0x06): 0=OK, 1=BUSY, 2=ERR
"""
from __future__ import annotations

import socket
import struct
import threading
import time
from typing import Any, Dict, List, Optional, Tuple


# Mapa nativo validado no HCR-14 (Rodi v3.003.000.002)
REG_JOINTS_START = 300
REG_TEMPS_START = 330
REG_TCP_POSE_START = 400

# Mapa de handshake no LocalModbusCommandServer (128..145)
CMD_BASE_ADDR = 128
CMD_REG_COUNT = 16
ACK_REG_ADDR = 144
STATUS_REG_ADDR = 145

CMD_CODES = {
    "MOVE_L": 1,
    "MOVE_ARC": 2,
    "MOVE_J": 3,
    "SET_DO": 4,
    "WAIT": 5,
    "STOP": 99,
}


def int16_to_uint16(val: int) -> int:
    v = int(round(val))
    if not (-32768 <= v <= 32767):
        raise ValueError(f"Valor int16 fora de faixa [-32768, 32767]: {v}")
    return v & 0xFFFF


def uint16_to_int16(val: int) -> int:
    v = int(val) & 0xFFFF
    return v - 65536 if v >= 32768 else v


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Conexão Modbus TCP encerrada pelo par remoto.")
        buf.extend(chunk)
    return bytes(buf)


class ModbusError(RuntimeError):
    """Erro de protocolo ou exceção Modbus."""


class ModbusTCPClient:
    """Cliente Modbus TCP puro (stdlib) para leitura de telemetria no HCR-14."""

    def __init__(
        self,
        host: str = "192.168.1.104",
        port: int = 502,
        unit_id: int = 1,
        timeout_s: float = 3.0,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.unit_id = int(unit_id)
        self.timeout_s = float(timeout_s)
        self._tx_id = 0
        self._lock = threading.Lock()

    def _next_tx_id(self) -> int:
        self._tx_id = (self._tx_id % 65535) + 1
        return self._tx_id

    def _request(self, pdu: bytes) -> bytes:
        with self._lock:
            tx_id = self._next_tx_id()
            mbap = struct.pack(">HHHB", tx_id, 0, len(pdu) + 1, self.unit_id)
            with socket.create_connection((self.host, self.port), timeout=self.timeout_s) as sock:
                sock.settimeout(self.timeout_s)
                sock.sendall(mbap + pdu)
                hdr = _recv_exact(sock, 7)
                r_tx, r_proto, r_len, _r_uid = struct.unpack(">HHHB", hdr)
                if r_proto != 0 or r_tx != tx_id:
                    raise ModbusError(
                        f"Cabeçalho MBAP divergente (tx={r_tx} esperado={tx_id}, proto={r_proto})."
                    )
                resp_pdu = _recv_exact(sock, r_len - 1)
                if not resp_pdu:
                    raise ModbusError("PDU Modbus vazia.")
                fc = resp_pdu[0]
                if fc & 0x80:
                    exc_code = resp_pdu[1] if len(resp_pdu) > 1 else -1
                    raise ModbusError(f"Exceção Modbus FC=0x{fc & 0x7F:02X}, código=0x{exc_code:02X}")
                return resp_pdu

    def read_registers(self, start_addr: int, count: int, fc: int = 0x03) -> List[int]:
        """Lê `count` registradores de 16 bits (uint16) via FC 0x03 (Holding) ou FC 0x04 (Input)."""
        if fc not in (0x03, 0x04):
            raise ValueError("fc deve ser 0x03 ou 0x04.")
        if not (1 <= count <= 125):
            raise ValueError("count deve estar em [1, 125].")
        pdu = struct.pack(">BHH", fc, start_addr, count)
        resp = self._request(pdu)
        byte_count = resp[1]
        if byte_count != count * 2:
            raise ModbusError(f"Esperados {count * 2} bytes, recebidos {byte_count}.")
        return list(struct.unpack(f">{count}H", resp[2 : 2 + byte_count]))

    def read_int16_registers(self, start_addr: int, count: int, fc: int = 0x03) -> List[int]:
        return [uint16_to_int16(v) for v in self.read_registers(start_addr, count, fc=fc)]

    def write_single_register(self, addr: int, value: int) -> None:
        pdu = struct.pack(">BHH", 0x06, addr, int(value) & 0xFFFF)
        self._request(pdu)

    def write_multiple_registers(self, start_addr: int, values: List[int]) -> None:
        count = len(values)
        payload = struct.pack(f">{count}H", *(int(v) & 0xFFFF for v in values))
        pdu = struct.pack(">BHHB", 0x10, start_addr, count, count * 2) + payload
        self._request(pdu)

    def read_pose(self) -> Dict[str, float]:
        """Lê pose cartesiana atual do TCP em 400..405 (escala 0.1 mm / 0.1°)."""
        raw = self.read_int16_registers(REG_TCP_POSE_START, 6, fc=0x03)
        keys = ("x", "y", "z", "rx", "ry", "rz")
        return {k: round(v / 10.0, 2) for k, v in zip(keys, raw)}

    def read_joints(self) -> List[float]:
        """Lê ângulos atuais das juntas J1..J6 em 300..305 (escala 0.1°)."""
        raw = self.read_int16_registers(REG_JOINTS_START, 6, fc=0x03)
        return [round(v / 10.0, 2) for v in raw]

    def read_joint_temps(self) -> List[int]:
        """Lê temperaturas atuais das juntas J1..J6 em 330..335 (°C)."""
        return self.read_int16_registers(REG_TEMPS_START, 6, fc=0x03)


class LocalModbusCommandServer:
    """Servidor Modbus TCP embutido no notebook (porta 502) para o cliente MODBUS TCP do Rodi.

    Suporta FC 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x0F e 0x10.
    """

    def __init__(self, host: str = "0.0.0.0", port: int = 502) -> None:
        self.host = host
        self.port = int(port)
        self._lock = threading.Lock()
        self._regs: Dict[int, int] = {addr: 0 for addr in range(CMD_BASE_ADDR, STATUS_REG_ADDR + 1)}
        self._coils: Dict[int, int] = {}
        self._sock: Optional[socket.socket] = None
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_poll_ts: float = 0.0
        self._last_peer: Optional[str] = None
        self._request_count: int = 0
        self.bound_port: int = self.port

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(8)
        sock.settimeout(0.5)
        self._sock = sock
        self.bound_port = sock.getsockname()[1]
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._accept_loop, name="LocalModbusServer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def reset_command_registers(self) -> None:
        """Zera 128..145 para impedir execução acidental de comando expirado ao dar Play no Rodi."""
        with self._lock:
            for addr in range(CMD_BASE_ADDR, STATUS_REG_ADDR + 1):
                self._regs[addr] = 0

    def set_registers(self, start_addr: int, values: List[int]) -> None:
        with self._lock:
            for offset, val in enumerate(values):
                self._regs[start_addr + offset] = int(val) & 0xFFFF

    def get_register(self, addr: int) -> int:
        with self._lock:
            return self._regs.get(addr, 0)

    def get_registers(self, start_addr: int, count: int) -> List[int]:
        with self._lock:
            return [self._regs.get(start_addr + i, 0) for i in range(count)]

    def status_snapshot(self, active_window_s: float = 2.0) -> Dict[str, Any]:
        with self._lock:
            age = (time.monotonic() - self._last_poll_ts) if self._last_poll_ts > 0 else None
            return {
                "host": self.host,
                "port": self.bound_port,
                "robot_polling_active": age is not None and age <= active_window_s,
                "last_poll_age_s": round(age, 3) if age is not None else None,
                "last_peer": self._last_peer,
                "request_count": self._request_count,
                "mb_cmd_seq": uint16_to_int16(self._regs.get(CMD_BASE_ADDR, 0)),
                "mb_ack": uint16_to_int16(self._regs.get(ACK_REG_ADDR, 0)),
                "mb_status": uint16_to_int16(self._regs.get(STATUS_REG_ADDR, 0)),
            }

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while not self._stop_evt.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            t = threading.Thread(
                target=self._handle_client,
                args=(conn, f"{addr[0]}:{addr[1]}"),
                daemon=True,
            )
            t.start()

    def _handle_client(self, conn: socket.socket, peer: str) -> None:
        conn.settimeout(5.0)
        with conn:
            while not self._stop_evt.is_set():
                try:
                    hdr = _recv_exact(conn, 7)
                except (ConnectionError, socket.timeout, OSError):
                    break
                tx_id, proto_id, length, unit_id = struct.unpack(">HHHB", hdr)
                if proto_id != 0 or length < 2:
                    break
                try:
                    pdu = _recv_exact(conn, length - 1)
                except (ConnectionError, socket.timeout, OSError):
                    break
                resp_pdu = self._process_pdu(pdu, peer)
                resp_mbap = struct.pack(">HHHB", tx_id, 0, len(resp_pdu) + 1, unit_id)
                try:
                    conn.sendall(resp_mbap + resp_pdu)
                except OSError:
                    break

    def _process_pdu(self, pdu: bytes, peer: str) -> bytes:
        fc = pdu[0]
        with self._lock:
            self._last_poll_ts = time.monotonic()
            self._last_peer = peer
            self._request_count += 1

            # FC 0x01 (Read Coils) / FC 0x02 (Read Discrete Inputs)
            if fc in (0x01, 0x02) and len(pdu) >= 5:
                start, qty = struct.unpack(">HH", pdu[1:5])
                byte_count = (qty + 7) // 8
                out = bytearray(byte_count)
                for i in range(qty):
                    if self._coils.get(start + i, 0):
                        out[i // 8] |= 1 << (i % 8)
                return struct.pack(">BB", fc, byte_count) + bytes(out)

            # FC 0x03 (Read Holding Registers) / FC 0x04 (Read Input Registers)
            if fc in (0x03, 0x04) and len(pdu) >= 5:
                start, qty = struct.unpack(">HH", pdu[1:5])
                vals = [self._regs.get(start + i, 0) for i in range(qty)]
                return struct.pack(f">BB{qty}H", fc, qty * 2, *vals)

            # FC 0x05 (Write Single Coil)
            if fc == 0x05 and len(pdu) >= 5:
                addr, raw_val = struct.unpack(">HH", pdu[1:5])
                self._coils[addr] = 1 if raw_val == 0xFF00 else 0
                return pdu[:5]

            # FC 0x06 (Write Single Register)
            if fc == 0x06 and len(pdu) >= 5:
                addr, val = struct.unpack(">HH", pdu[1:5])
                self._regs[addr] = val & 0xFFFF
                return pdu[:5]

            # FC 0x0F (Write Multiple Coils)
            if fc == 0x0F and len(pdu) >= 6:
                start, qty, byte_count = struct.unpack(">HHB", pdu[1:6])
                data = pdu[6 : 6 + byte_count]
                for i in range(qty):
                    bit = (data[i // 8] >> (i % 8)) & 1 if (i // 8) < len(data) else 0
                    self._coils[start + i] = bit
                return struct.pack(">BHH", fc, start, qty)

            # FC 0x10 (Write Multiple Registers)
            if fc == 0x10 and len(pdu) >= 6:
                start, qty, byte_count = struct.unpack(">HHB", pdu[1:6])
                if len(pdu) < 6 + byte_count or byte_count != qty * 2:
                    return struct.pack(">BB", fc | 0x80, 0x03)
                vals = struct.unpack(f">{qty}H", pdu[6 : 6 + byte_count])
                for i, val in enumerate(vals):
                    self._regs[start + i] = val & 0xFFFF
                return struct.pack(">BHH", fc, start, qty)

            # Illegal Function
            return struct.pack(">BB", fc | 0x80, 0x01)


class ModbusRobotHub:
    """Orquestra telemetria (ModbusTCPClient) e envio de comandos (LocalModbusCommandServer)."""

    def __init__(
        self,
        robot_host: str = "192.168.1.104",
        robot_port: int = 502,
        unit_id: int = 1,
        cmd_server_host: str = "0.0.0.0",
        cmd_server_port: int = 502,
        command_timeout_s: float = 30.0,
    ) -> None:
        self.client = ModbusTCPClient(robot_host, robot_port, unit_id=unit_id, timeout_s=3.0)
        self.cmd_server = LocalModbusCommandServer(cmd_server_host, cmd_server_port)
        self.command_timeout_s = float(command_timeout_s)
        self._seq_lock = threading.Lock()
        self._seq = 0

    def start(self) -> None:
        self.cmd_server.start()

    def stop(self) -> None:
        self.cmd_server.stop()

    def _next_seq(self) -> int:
        with self._seq_lock:
            self._seq = (self._seq % 30000) + 1
            return self._seq

    def read_telemetry(self) -> Dict[str, Any]:
        pose = self.client.read_pose()
        joints = self.client.read_joints()
        temps = self.client.read_joint_temps()
        return {
            "live_pose": pose,
            "live_joints": joints,
            "joint_temps_c": temps,
        }

    def get_status(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {
            "transport": "modbus",
            "robot_endpoint": f"{self.client.host}:{self.client.port}",
            "command_server": self.cmd_server.status_snapshot(),
        }
        try:
            telem = self.read_telemetry()
            info["connected"] = True
            info.update(telem)
        except Exception as exc:
            info["connected"] = False
            info["telemetry_error"] = str(exc)
        return info

    def _encode_step_registers(self, seq: int, step: Dict[str, Any]) -> List[int]:
        cmd = str(step["cmd"]).upper()
        if cmd == "SET_TCP":
            raise NotImplementedError(
                "SET_TCP não é suportado via Modbus no Rodi v3.003. Configure o TCP no Teach Pendant."
            )
        if cmd not in CMD_CODES:
            raise ValueError(f"Comando não suportado no modo Modbus: {cmd!r}")

        regs = [0] * CMD_REG_COUNT
        regs[0] = int16_to_uint16(seq)
        regs[1] = int16_to_uint16(CMD_CODES[cmd])

        if cmd == "MOVE_L":
            p = step["pose"]
            regs[2] = int16_to_uint16(round(float(p["x"]) * 10.0))
            regs[3] = int16_to_uint16(round(float(p["y"]) * 10.0))
            regs[4] = int16_to_uint16(round(float(p["z"]) * 10.0))
            regs[5] = int16_to_uint16(round(float(p["rx"]) * 10.0))
            regs[6] = int16_to_uint16(round(float(p["ry"]) * 10.0))
            regs[7] = int16_to_uint16(round(float(p["rz"]) * 10.0))
            regs[8] = int16_to_uint16(round(float(step["vel_mm_s"])))
            regs[9] = int16_to_uint16(round(float(step.get("acc_mm_s2", 500.0))))
            regs[10] = int16_to_uint16(round(float(step.get("blend_mm", 0.0)) * 10.0))
        elif cmd == "MOVE_ARC":
            p = step["end_pose"]
            v = step["via_pose"]
            regs[2] = int16_to_uint16(round(float(p["x"]) * 10.0))
            regs[3] = int16_to_uint16(round(float(p["y"]) * 10.0))
            regs[4] = int16_to_uint16(round(float(p["z"]) * 10.0))
            regs[5] = int16_to_uint16(round(float(p["rx"]) * 10.0))
            regs[6] = int16_to_uint16(round(float(p["ry"]) * 10.0))
            regs[7] = int16_to_uint16(round(float(p["rz"]) * 10.0))
            regs[8] = int16_to_uint16(round(float(step["vel_mm_s"])))
            regs[9] = int16_to_uint16(round(float(step.get("acc_mm_s2", 500.0))))
            regs[10] = int16_to_uint16(round(float(v["x"]) * 10.0))
            regs[11] = int16_to_uint16(round(float(v["y"]) * 10.0))
            regs[12] = int16_to_uint16(round(float(v["z"]) * 10.0))
            regs[13] = int16_to_uint16(round(float(v["rx"]) * 10.0))
            regs[14] = int16_to_uint16(round(float(v["ry"]) * 10.0))
            regs[15] = int16_to_uint16(round(float(v["rz"]) * 10.0))
        elif cmd == "MOVE_J":
            joints = step["joints"]
            for i in range(6):
                regs[2 + i] = int16_to_uint16(round(float(joints[i]) * 10.0))
            regs[8] = int16_to_uint16(round(float(step.get("vel_pct", 20.0))))
            regs[9] = int16_to_uint16(round(float(step.get("acc_pct", 20.0))))
        elif cmd == "SET_DO":
            regs[2] = int16_to_uint16(int(step["pin"]))
            regs[3] = int16_to_uint16(1 if bool(step["state"]) else 0)
        elif cmd == "WAIT":
            regs[2] = int16_to_uint16(round(float(step["seconds"]) * 1000.0))
        elif cmd == "STOP":
            pass
        return regs

    def execute_step(self, step: Dict[str, Any], timeout_s: Optional[float] = None) -> Dict[str, Any]:
        cmd = str(step["cmd"]).upper()
        if cmd == "GET_POSE":
            return {"ok": True, "cmd": "GET_POSE", **self.read_telemetry()}

        # WAIT gerenciado no lado Python (Rodi ES5 v3.003 não possui função nativa wait() em script)
        if cmd == "WAIT":
            seconds = float(step["seconds"])
            time.sleep(seconds)
            return {"ok": True, "cmd": "WAIT", "waited_s": seconds, "handled_by": "python_bridge"}

        seq = self._next_seq()
        regs = self._encode_step_registers(seq, step)

        # Escreve payload (129..143) antes do seq (128) para evitar leitura parcial pelo Rodi a 10 Hz
        self.cmd_server.set_registers(CMD_BASE_ADDR + 1, regs[1:])
        self.cmd_server.set_registers(CMD_BASE_ADDR, [regs[0]])

        deadline = time.monotonic() + (timeout_s if timeout_s is not None else self.command_timeout_s)
        while time.monotonic() < deadline:
            ack = uint16_to_int16(self.cmd_server.get_register(ACK_REG_ADDR))
            status = uint16_to_int16(self.cmd_server.get_register(STATUS_REG_ADDR))
            if ack == seq:
                if status == 2:
                    raise RuntimeError(
                        f"Programa Rodi retornou MB_STATUS=2 (ERR) para cmd={cmd}, seq={seq}."
                    )
                return {"ok": True, "cmd": cmd, "seq": seq, "ack": ack, "status": status}
            time.sleep(0.05)

        # Mitigação definitiva do Bug #6: limpa REGS[128..145] após timeout
        self.cmd_server.reset_command_registers()
        raise TimeoutError(
            f"Timeout ({timeout_s or self.command_timeout_s:.1f}s) aguardando o programa Rodi "
            f"confirmar ack_seq={seq} no registrador {ACK_REG_ADDR}. "
            "Os registradores 128..145 foram zerados automaticamente por segurança. "
            "Verifique se o programa ponte (Teste_IA) está em Play no Teach Pendant."
        )
