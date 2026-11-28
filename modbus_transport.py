"""Transporte Modbus TCP Híbrido otimizado para o Hanwha HCR-14 (Rodi v3.003.000.002).

Otimizações implementadas:
- Conexão TCP persistente + TCP_NODELAY + reconexão transparente em ModbusTCPClient (elimina
  3 handshakes TCP por leitura e evita acúmulo de sockets TIME_WAIT).
- Leitura consolidada em 1 único frame FC 0x03 (300..405 = 106 regs <= 125) com fallback
  automático para 3 leituras sobre a mesma conexão persistente caso o controlador rejeite
  endereços intermediários.
- Handshake orientado a eventos via threading.Condition em LocalModbusCommandServer (wakeup
  em < 0.2 ms ao receber MB_ACK via FC 0x06/0x10, eliminando o sleep fixo de 50 ms).
- Proteção anti-colisão de cmd_seq após restart do bridge (sempre garante seq != current_ack).
- Auto-reset de REGS[128..145] em caso de timeout (evita execução de comando fantasma).
- ERR atômico no próprio ACK (MB_ACK = -seq): MB_ACK e MB_STATUS são escritos pelo Rodi em
  transações separadas e sem ordem garantida, então STATUS sozinho pode estar desatualizado.
- Protocolo v2 opcional MOVE_L_BATCH (cmd=6): até 16 poses por handshake via sinal MB_BATCH
  (150..246), com tag == seq para casar MB_CMD e MB_BATCH lidos em transações distintas.
"""
from __future__ import annotations

import random
import socket
import struct
import threading
import time
from typing import Any, Dict, List, Optional


# Mapa nativo validado no HCR-14 (Rodi v3.003.000.002)
REG_JOINTS_START = 300
REG_TEMPS_START = 330
REG_TCP_POSE_START = 400
REG_TELEMETRY_SPAN_COUNT = (REG_TCP_POSE_START + 6) - REG_JOINTS_START  # 106 regs (<= 125)

# Mapa de handshake no LocalModbusCommandServer (128..145)
CMD_BASE_ADDR = 128
CMD_REG_COUNT = 16
ACK_REG_ADDR = 144
STATUS_REG_ADDR = 145

# Protocolo v2 (opcional): lote de poses MOVE_L num único handshake.
# Sinal extra no Teach Pendant -> MB_BATCH: Register Input | Address 150 | Quantity 97.
# MB_BATCH[0] = tag (== seq do MB_CMD correspondente); MB_BATCH[1 + 6*i .. 6 + 6*i] = pose i (x10).
BATCH_BASE_ADDR = 150
BATCH_MAX_POSES = 16
BATCH_REG_COUNT = 1 + 6 * BATCH_MAX_POSES  # 97 regs (150..246), cabe em 1 FC 0x04 (<= 125)

CMD_CODES = {
    "MOVE_L": 1,
    "MOVE_ARC": 2,
    "MOVE_J": 3,
    "SET_DO": 4,
    "WAIT": 5,
    "MOVE_L_BATCH": 6,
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


def _configure_low_latency_socket(sock: socket.socket, timeout_s: float) -> None:
    sock.settimeout(timeout_s)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    except OSError:
        pass


class CommandAborted(RuntimeError):
    """O comando não foi publicado porque o evento de abort (E-STOP/disarm) já estava setado."""


class ChannelBusyError(RuntimeError):
    """O canal MB_CMD está ocupado por outro handshake em voo (lock não obtido no prazo)."""


class ModbusError(RuntimeError):
    """Erro de protocolo ou exceção Modbus."""


class ModbusTCPClient:
    """Cliente Modbus TCP puro (stdlib) com conexão persistente, TCP_NODELAY e reconexão automática."""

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
        self._sock: Optional[socket.socket] = None
        self._connected_endpoint: Optional[tuple[str, int]] = None
        self._bulk_telemetry_supported: Optional[bool] = None

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()

    def _close_unlocked(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
            self._connected_endpoint = None

    def _ensure_connected_unlocked(self) -> socket.socket:
        endpoint = (self.host, self.port)
        if self._sock is not None and self._connected_endpoint == endpoint:
            return self._sock
        self._close_unlocked()
        sock = socket.create_connection(endpoint, timeout=self.timeout_s)
        _configure_low_latency_socket(sock, self.timeout_s)
        self._sock = sock
        self._connected_endpoint = endpoint
        return sock

    def _next_tx_id(self) -> int:
        self._tx_id = (self._tx_id % 65535) + 1
        return self._tx_id

    def _request(self, pdu: bytes) -> bytes:
        with self._lock:
            last_exc: Optional[Exception] = None
            for attempt in range(2):
                try:
                    sock = self._ensure_connected_unlocked()
                    tx_id = self._next_tx_id()
                    mbap = struct.pack(">HHHB", tx_id, 0, len(pdu) + 1, self.unit_id)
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
                        raise ModbusError(
                            f"Exceção Modbus FC=0x{fc & 0x7F:02X}, código=0x{exc_code:02X}"
                        )
                    return resp_pdu
                except ModbusError:
                    # Exceção de protocolo Modbus não indica queda de socket
                    raise
                except (OSError, ConnectionError) as exc:
                    self._close_unlocked()
                    last_exc = exc
                    if attempt == 0:
                        continue
            assert last_exc is not None
            raise last_exc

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

    def read_telemetry_fast(self) -> Dict[str, Any]:
        """Lê juntas (300..305), temperaturas (330..335) e pose (400..405) em 1 único RTT.

        Se o controlador rejeitar leitura contígua 300..405 (ModbusError), faz fallback
        automático e memorizado para 3 leituras na mesma conexão TCP persistente.
        """
        if self._bulk_telemetry_supported is not False:
            try:
                span = self.read_int16_registers(REG_JOINTS_START, REG_TELEMETRY_SPAN_COUNT, fc=0x03)
                self._bulk_telemetry_supported = True
                joints = [round(v / 10.0, 2) for v in span[0:6]]
                t_off = REG_TEMPS_START - REG_JOINTS_START
                p_off = REG_TCP_POSE_START - REG_JOINTS_START
                temps = span[t_off : t_off + 6]
                pose_raw = span[p_off : p_off + 6]
                keys = ("x", "y", "z", "rx", "ry", "rz")
                pose = {k: round(v / 10.0, 2) for k, v in zip(keys, pose_raw)}
                return {
                    "live_pose": pose,
                    "live_joints": joints,
                    "joint_temps_c": temps,
                    "telemetry_mode": "single_rtt_bulk",
                }
            except ModbusError:
                # Fallback automático e permanente se o controlador rejeitar leitura contígua 300..405
                self._bulk_telemetry_supported = False
                self.close()
            except (OSError, ConnectionError, TimeoutError):
                # Em queda transitória de socket/Wi-Fi, fecha o socket e usa 3 leituras só nesta chamada
                self.close()

        return {
            "live_pose": self.read_pose(),
            "live_joints": self.read_joints(),
            "joint_temps_c": self.read_joint_temps(),
            "telemetry_mode": "persistent_3req",
        }


class LocalModbusCommandServer:
    """Servidor Modbus TCP embutido no notebook (porta 502) com notificação por evento em ACK.

    Suporta FC 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x0F e 0x10.
    """

    def __init__(self, host: str = "0.0.0.0", port: int = 502, client_timeout_s: float = 60.0) -> None:
        self.host = host
        self.port = int(port)
        self.client_timeout_s = float(client_timeout_s)
        self._lock = threading.Lock()
        self._ack_cond = threading.Condition(self._lock)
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
        with self._ack_cond:
            self._ack_cond.notify_all()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def reset_command_registers(self) -> None:
        """Zera 128..143 e a tag de MB_BATCH (mantendo MB_ACK atual para preservar anti-colisão de seq)."""
        with self._ack_cond:
            for addr in range(CMD_BASE_ADDR, CMD_BASE_ADDR + CMD_REG_COUNT):
                self._regs[addr] = 0
            self._regs[STATUS_REG_ADDR] = 0
            self._regs[BATCH_BASE_ADDR] = 0

    def set_registers(self, start_addr: int, values: List[int]) -> None:
        with self._ack_cond:
            for offset, val in enumerate(values):
                self._regs[start_addr + offset] = int(val) & 0xFFFF

    def publish_command_atomic(self, regs: List[int], batch_regs: Optional[List[int]] = None) -> None:
        """Publica MB_CMD (e opcionalmente MB_BATCH) sob o mesmo lock; seq (MB_CMD[0]) é escrito por último.

        MB_BATCH é lido pelo Rodi num sinal separado (outra transação FC 0x04), então a
        atomicidade entre os dois blocos é garantida pela tag MB_BATCH[0] == seq, não pelo lock.
        """
        if len(regs) != CMD_REG_COUNT:
            raise ValueError(f"Esperados {CMD_REG_COUNT} registradores, recebidos {len(regs)}.")
        if batch_regs is not None and len(batch_regs) > BATCH_REG_COUNT:
            raise ValueError(f"MB_BATCH aceita no máximo {BATCH_REG_COUNT} registradores.")
        with self._ack_cond:
            if batch_regs is not None:
                for offset, val in enumerate(batch_regs):
                    self._regs[BATCH_BASE_ADDR + offset] = int(val) & 0xFFFF
            for offset in range(1, CMD_REG_COUNT):
                self._regs[CMD_BASE_ADDR + offset] = int(regs[offset]) & 0xFFFF
            self._regs[CMD_BASE_ADDR] = int(regs[0]) & 0xFFFF

    def wait_for_ack(self, expected_seq: int, timeout_s: float) -> Optional[tuple[int, int]]:
        """Aguarda MB_ACK == ±expected_seq sem busy-wait (acorda em < 0.2 ms). Retorna (ack, status).

        MB_ACK e MB_STATUS são sinais separados no Rodi (2 escritas FC 0x06 independentes, em ordem
        não garantida): se o ACK chegar antes, MB_STATUS ainda contém o valor do comando ANTERIOR e
        um ERR seria lido como OK. Por isso o script Rodi sinaliza erro no próprio ACK
        (MB_ACK = -seq): resultado e status chegam numa única escrita atômica.
        MB_STATUS == 2 com ACK positivo continua tratado como ERR (compatível com o script antigo).
        """
        deadline = time.monotonic() + timeout_s
        with self._ack_cond:
            while True:
                ack = uint16_to_int16(self._regs.get(ACK_REG_ADDR, 0))
                if ack == expected_seq:
                    return ack, uint16_to_int16(self._regs.get(STATUS_REG_ADDR, 0))
                if ack == -expected_seq:
                    return ack, 2
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._stop_evt.is_set():
                    return None
                self._ack_cond.wait(timeout=min(remaining, 0.5))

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
        _configure_low_latency_socket(conn, self.client_timeout_s)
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
        with self._ack_cond:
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
                if addr in (ACK_REG_ADDR, STATUS_REG_ADDR):
                    self._ack_cond.notify_all()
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
                touched_ack = False
                for i, val in enumerate(vals):
                    addr = start + i
                    self._regs[addr] = val & 0xFFFF
                    if addr in (ACK_REG_ADDR, STATUS_REG_ADDR):
                        touched_ack = True
                if touched_ack:
                    self._ack_cond.notify_all()
                return struct.pack(">BHH", fc, start, qty)

            # Illegal Function
            return struct.pack(">BB", fc | 0x80, 0x01)


class ModbusRobotHub:
    """Orquestra telemetria persistente (ModbusTCPClient) e comandos por evento (LocalModbusCommandServer)."""

    def __init__(
        self,
        robot_host: str = "192.168.1.104",
        robot_port: int = 502,
        unit_id: int = 1,
        cmd_server_host: str = "0.0.0.0",
        cmd_server_port: int = 502,
        command_timeout_s: float = 30.0,
        batch_max_poses: int = 0,
    ) -> None:
        self.client = ModbusTCPClient(robot_host, robot_port, unit_id=unit_id, timeout_s=3.0)
        self.cmd_server = LocalModbusCommandServer(cmd_server_host, cmd_server_port)
        self.command_timeout_s = float(command_timeout_s)
        # 0/1 = protocolo v1 (1 pose por handshake); 2..16 = MOVE_L_BATCH (exige sinal MB_BATCH no Rodi)
        self.batch_max_poses = max(0, min(int(batch_max_poses), BATCH_MAX_POSES))
        self._seq_lock = threading.Lock()
        # MB_CMD é uma caixa de correio ÚNICA lida pelo Rodi: um handshake por vez (publish ->
        # wait ACK -> reset em timeout). Sem isto, um /stop concorrente sobrescreve o comando em
        # voo e o reset por timeout de um apaga o comando do outro (inclusive o Makita OFF).
        self._cmd_lock = threading.Lock()
        # Inicia em faixa pseudo-aleatória (100..25000) para evitar colisão pós-restart do bridge
        self._seq = random.randint(100, 25000)

    def channel_busy(self) -> bool:
        return self._cmd_lock.locked()

    def start(self) -> None:
        self.cmd_server.start()

    def stop(self) -> None:
        self.client.close()
        self.cmd_server.stop()

    def _next_seq(self) -> int:
        with self._seq_lock:
            # |ack|: um ERR anterior fica como MB_ACK = -seq e o script recusa seq == -ack
            current_ack = abs(uint16_to_int16(self.cmd_server.get_register(ACK_REG_ADDR)))
            self._seq = (self._seq % 30000) + 1
            if self._seq == current_ack:
                self._seq = (self._seq % 30000) + 1
            return self._seq

    def read_telemetry(self) -> Dict[str, Any]:
        return self.client.read_telemetry_fast()

    def get_status(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {
            "transport": "modbus",
            "robot_endpoint": f"{self.client.host}:{self.client.port}",
            "command_server": self.cmd_server.status_snapshot(),
            "protocol": "v2_batch" if self.batch_max_poses >= 2 else "v1_single",
            "batch_max_poses": self.batch_max_poses,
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

    def execute_step(
        self,
        step: Dict[str, Any],
        timeout_s: Optional[float] = None,
        abort_event: Optional[threading.Event] = None,
        lock_timeout_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        cmd = str(step["cmd"]).upper()
        if cmd == "GET_POSE":
            return {"ok": True, "cmd": "GET_POSE", **self.read_telemetry()}

        # WAIT gerenciado no lado Python (Rodi ES5 v3.003 não possui função nativa wait() em script).
        # Interrompível: E-STOP/disarm acordam a espera imediatamente.
        if cmd == "WAIT":
            seconds = float(step["seconds"])
            if abort_event is not None:
                if abort_event.wait(seconds):
                    raise CommandAborted("WAIT interrompido por E-STOP/disarm.")
            else:
                time.sleep(seconds)
            return {"ok": True, "cmd": "WAIT", "waited_s": seconds, "handled_by": "python_bridge"}

        regs_builder = lambda seq: self._encode_step_registers(seq, step)  # noqa: E731
        return self._handshake(cmd, regs_builder, None, timeout_s, abort_event, lock_timeout_s)

    def execute_batch(
        self,
        steps: List[Dict[str, Any]],
        timeout_s: Optional[float] = None,
        abort_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """Envia 2..BATCH_MAX_POSES passos MOVE_L com mesmos vel/acc/blend num único handshake (cmd=6).

        O Rodi executa as poses em sequência com blend nas intermediárias e `precisely` na última,
        sem voltar ao ciclo de sinais entre elas: elimina N-1 handshakes e a parada em cada waypoint.
        """
        n = len(steps)
        if not (2 <= n <= BATCH_MAX_POSES):
            raise ValueError(f"MOVE_L_BATCH exige 2..{BATCH_MAX_POSES} poses, recebidas {n}.")
        first = steps[0]
        vel = float(first["vel_mm_s"])
        acc = float(first.get("acc_mm_s2", 500.0))
        blend = float(first.get("blend_mm", 0.0))
        for st in steps:
            if str(st["cmd"]).upper() != "MOVE_L":
                raise ValueError("MOVE_L_BATCH aceita apenas passos MOVE_L.")
            if float(st["vel_mm_s"]) != vel or float(st.get("acc_mm_s2", 500.0)) != acc:
                raise ValueError("Todos os passos de um MOVE_L_BATCH devem ter o mesmo vel_mm_s/acc_mm_s2.")

        pose_regs: List[int] = []
        for st in steps:
            p = st["pose"]
            pose_regs.extend(
                int16_to_uint16(round(float(p[k]) * 10.0)) for k in ("x", "y", "z", "rx", "ry", "rz")
            )

        def _build(seq: int) -> tuple:
            regs = [0] * CMD_REG_COUNT
            regs[0] = int16_to_uint16(seq)
            regs[1] = int16_to_uint16(CMD_CODES["MOVE_L_BATCH"])
            regs[2] = int16_to_uint16(n)
            regs[8] = int16_to_uint16(round(vel))
            regs[9] = int16_to_uint16(round(acc))
            regs[10] = int16_to_uint16(round(blend * 10.0))
            return regs, [int16_to_uint16(seq)] + pose_regs

        res = self._handshake("MOVE_L_BATCH", _build, None, timeout_s, abort_event, None, batched=True)
        res["batch_size"] = n
        return res

    def _handshake(
        self,
        cmd: str,
        build: Any,
        batch_regs: Optional[List[int]],
        timeout_s: Optional[float],
        abort_event: Optional[threading.Event] = None,
        lock_timeout_s: Optional[float] = None,
        batched: bool = False,
    ) -> Dict[str, Any]:
        if lock_timeout_s is None:
            acquired = self._cmd_lock.acquire()
        else:
            acquired = self._cmd_lock.acquire(timeout=max(0.0, lock_timeout_s))
        if not acquired:
            raise ChannelBusyError(f"Canal MB_CMD ocupado por outro handshake (cmd={cmd}).")
        try:
            # Checagem de abort SOB o lock: entre o teste e a publicação ninguém mais publica,
            # então um E-STOP que pegou o canal antes nunca é seguido por um movimento fantasma.
            if abort_event is not None and abort_event.is_set():
                raise CommandAborted(f"{cmd} não publicado: E-STOP/disarm ativo.")
            seq = self._next_seq()
            if batched:
                regs, batch_regs = build(seq)
            else:
                regs = build(seq)
            return self._handshake_locked(cmd, seq, regs, batch_regs, timeout_s)
        finally:
            self._cmd_lock.release()

    def _handshake_locked(
        self,
        cmd: str,
        seq: int,
        regs: List[int],
        batch_regs: Optional[List[int]],
        timeout_s: Optional[float],
    ) -> Dict[str, Any]:
        prev_ack = uint16_to_int16(self.cmd_server.get_register(ACK_REG_ADDR))
        self.cmd_server.publish_command_atomic(regs, batch_regs)

        eff_timeout = timeout_s if timeout_s is not None else self.command_timeout_s
        ack_res = self.cmd_server.wait_for_ack(seq, eff_timeout)
        if ack_res is not None:
            ack, status = ack_res
            # STATUS=2 com ACK positivo logo após um ERR (-seq) é resíduo do comando anterior
            # (ACK chegou antes do STATUS novo). Sem ERR anterior, vale como ERR do script legado.
            stale_err = ack > 0 and status == 2 and prev_ack < 0
            if ack < 0 or (status == 2 and not stale_err):
                raise RuntimeError(
                    f"Programa Rodi retornou ERR (MB_ACK={ack}, MB_STATUS={status}) para cmd={cmd}, seq={seq}."
                )
            return {"ok": True, "cmd": cmd, "seq": seq, "ack": ack, "status": 0 if stale_err else status}

        # Mitigação definitiva do Bug #6: limpa MB_CMD (128..143) e a tag de MB_BATCH após timeout
        self.cmd_server.reset_command_registers()
        raise TimeoutError(
            f"Timeout ({eff_timeout:.1f}s) aguardando o programa Rodi "
            f"confirmar ack_seq={seq} no registrador {ACK_REG_ADDR}. "
            "Os registradores de comando 128..143 foram zerados automaticamente por segurança. "
            "Verifique se o programa ponte está em Play no Teach Pendant."
        )
