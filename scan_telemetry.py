"""Utilitário de diagnóstico somente leitura para mapear telemetria do Hanwha HCR-14 (porta 502).

Uso no laboratório (conectado à rede do robô):
    python scan_telemetry.py --host 192.168.1.104
    python scan_telemetry.py --host 192.168.1.104 --diff 5

Permite verificar instantaneamente:
- Blocos já validados: 300..305 (Ângulos J1..J6), 330..335 (Temps), 400..405 (Pose TCP)
- Blocos candidatos a Velocidade, Corrente (mA / 0.01 A) e Torque (Nm) das juntas:
  270..299, 310..329, 340..399, 410..460.
Modo --diff N: captura baseline, aguarda N segundos (ex.: mova levemente uma junta ou aplique
esforço leve monitorando o Teach Pendant) e destaca todos os registradores que mudaram!
"""
from __future__ import annotations

import argparse
import sys
import time
from typing import Dict, List, Tuple

from modbus_transport import ModbusError, ModbusTCPClient

CANDIDATE_BLOCKS: List[Tuple[int, int, str]] = [
    (256, 14, "Status/Sistema (256..269)"),
    (270, 6, "Candidato A: 270..275 (UR-style angles)"),
    (280, 6, "Candidato B: 280..285 (UR-style velocities)"),
    (290, 6, "Candidato C: 290..295 (UR-style currents)"),
    (300, 6, "VALIDADO: Ângulos J1..J6 (0.1°)"),
    (310, 6, "Candidato D: 310..315 (provável velocidade / torque)"),
    (320, 6, "Candidato E: 320..325 (provável corrente / torque)"),
    (330, 6, "VALIDADO: Temperaturas J1..J6 (°C)"),
    (340, 6, "Candidato F: 340..345 (provável torque / modo junta)"),
    (350, 6, "Candidato G: 350..355 (provável corrente / torque externo)"),
    (360, 6, "Candidato H: 360..365 (telemetria extra)"),
    (400, 6, "VALIDADO: Pose TCP X..Rz (0.1 mm / 0.1°)"),
    (410, 6, "Candidato I: 410..415 (velocidade TCP / força)"),
    (420, 6, "Candidato J: 420..425 (TCP offset / força-torque)"),
]


def snapshot(client: ModbusTCPClient, fc: int = 0x03) -> Dict[int, int]:
    data: Dict[int, int] = {}
    for start, count, _label in CANDIDATE_BLOCKS:
        try:
            vals = client.read_int16_registers(start, count, fc=fc)
            for i, v in enumerate(vals):
                data[start + i] = v
        except ModbusError:
            continue
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description="Scanner de telemetria Modbus TCP do Hanwha HCR-14")
    parser.add_argument("--host", default="192.168.1.104", help="IP do controlador HCR-14")
    parser.add_argument("--port", type=int, default=502, help="Porta Modbus TCP (padrão 502)")
    parser.add_argument("--fc", type=int, default=3, choices=[3, 4], help="Function Code (3 ou 4)")
    parser.add_argument(
        "--diff",
        type=float,
        default=0.0,
        help="Se > 0, faz 2 capturas com intervalo de N segundos e mostra quais registradores mudaram.",
    )
    args = parser.parse_args()

    client = ModbusTCPClient(args.host, args.port, timeout_s=3.0)
    print(f"=== Varredura Modbus TCP somente leitura em {args.host}:{args.port} (FC=0x0{args.fc}) ===")

    try:
        print("Pose TCP (400..405):   ", client.read_pose())
        print("Juntas (300..305):     ", client.read_joints())
        print("Temps °C (330..335):   ", client.read_joint_temps())
    except Exception as exc:
        print(f"[ERRO] Não foi possível conectar em {args.host}:{args.port}: {exc}")
        sys.exit(1)

    print("\n--- Blocos de Registradores (int16) ---")
    for start, count, label in CANDIDATE_BLOCKS:
        try:
            vals = client.read_int16_registers(start, count, fc=args.fc)
            non_zero = any(v != 0 for v in vals)
            tag = "ATIVO" if non_zero else "zeros"
            print(f"[{start:3d}..{start + count - 1:3d}] ({tag:5s}) {label:48s} -> {vals}")
        except ModbusError as exc:
            print(f"[{start:3d}..{start + count - 1:3d}] (ERRO ) {label:48s} -> {exc}")

    if args.diff > 0:
        print(f"\nCapturando baseline... mova/pressione levemente o robô nos próximos {args.diff:.1f}s.")
        t0 = snapshot(client, fc=args.fc)
        time.sleep(args.diff)
        t1 = snapshot(client, fc=args.fc)
        print("\n--- Registradores que mudaram no intervalo ---")
        changed = [(addr, t0[addr], t1[addr]) for addr in sorted(t0) if t0[addr] != t1.get(addr)]
        if not changed:
            print("Nenhuma mudança detectada.")
        else:
            for addr, v0, v1 in changed:
                print(f"  Reg {addr:3d}: {v0:6d} -> {v1:6d} (delta={v1 - v0:+d})")


if __name__ == "__main__":
    main()
