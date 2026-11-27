"""Benchmark offline do overhead de handshake Modbus (bridge <-> Rodi simulado).

Mede o tempo morto por comando com o MockModbusHCR14 em modelo de ciclo realista
(sinais a N Hz + `wait` do loop ES5), com tempo de movimento zerado: o que sobra é
puro custo de protocolo. Compara protocolo v1 (1 pose por handshake) com v2
(MOVE_L_BATCH, até 16 poses por handshake).

Uso:
    python bench/bench_handshake.py                 # 40 waypoints, configs padrão
    python bench/bench_handshake.py --points 100
    python bench/bench_handshake.py --hz 10 --wait 0.05 --batch 0 16
"""
from __future__ import annotations

import argparse
import math
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridge_server import BridgeController  # noqa: E402
from mock_hcr14_client import MockModbusHCR14  # noqa: E402


def sealing_path(n: int, length_mm: float = 200.0, amp_mm: float = 3.0) -> List[Dict[str, Any]]:
    """N passos MOVE_L ao longo de uma junta levemente ondulada (z na bancada)."""
    steps = []
    for i in range(n):
        s = i / max(n - 1, 1)
        x = 300.0 + length_mm * s
        y = 200.0 + amp_mm * math.sin(2.0 * math.pi * 2.0 * s)
        steps.append(
            {
                "cmd": "MOVE_L",
                "pose": {"x": round(x, 1), "y": round(y, 1), "z": -13.7, "rx": 180.0, "ry": 0.0, "rz": 0.0},
                "vel_mm_s": 25.0,
                "acc_mm_s2": 150.0,
                "blend_mm": 1.0 if i < n - 1 else 0.0,
            }
        )
    return steps


def run_case(points: int, signal_hz: float, wait_s: float, batch: int, repeats: int) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        settings = {
            "transport": "modbus",
            "modbus_host": "127.0.0.1",
            "modbus_command_server_host": "127.0.0.1",
            "modbus_command_server_port": 0,
            "auth_token": "bench",
            "socket_timeout_s": 10.0,
            "modbus_batch_max_poses": batch,
            "audit_log_path": str(Path(tmp) / "audit.jsonl"),
        }
        ctrl = BridgeController(settings)
        ctrl.start()
        mock = MockModbusHCR14(
            ctrl.hub.cmd_server.bound_port,
            signal_hz=signal_hz,
            script_wait_s=wait_s,
            batch_enabled=batch >= 2,
        )
        mock.start()
        ctrl.hub.client.port = mock.robot_port
        try:
            time.sleep(3.0 / signal_hz)  # deixa o ciclo de sinais estabilizar
            ctrl.set_armed(True, operator_confirmed=True)
            steps = sealing_path(points)
            totals = []
            handshakes = 0
            for _ in range(repeats):
                before = len(mock.executed_cmds)
                t0 = time.perf_counter()
                ctrl.run_steps(steps, dry_run=False)
                totals.append(time.perf_counter() - t0)
                handshakes = len(mock.executed_cmds) - before
            assert len(mock.executed_poses) == points * repeats, "poses perdidas no mock"
        finally:
            mock.stop()
            ctrl.stop()
    total = statistics.median(totals)
    return {
        "hz": signal_hz,
        "wait": wait_s,
        "batch": batch,
        "handshakes": handshakes,
        "total_s": total,
        "ms_per_handshake": total * 1000.0 / max(handshakes, 1),
        "ms_per_point": total * 1000.0 / points,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--points", type=int, default=40)
    ap.add_argument("--hz", type=float, nargs="+", default=[10.0, 50.0])
    ap.add_argument("--wait", type=float, nargs="+", default=None, help="wait do loop por config (padrão: 0.05 p/ 10 Hz, 0.01 p/ demais)")
    ap.add_argument("--batch", type=int, nargs="+", default=[0, 16])
    ap.add_argument("--repeats", type=int, default=1)
    args = ap.parse_args()

    waits = args.wait or [0.05 if hz <= 10.0 else 0.01 for hz in args.hz]
    print(f"{args.points} waypoints MOVE_L, tempo de movimento = 0 (só overhead de protocolo)\n")
    print(f"{'Hz':>5} {'wait_s':>7} {'batch':>6} {'handshakes':>11} {'total_s':>8} {'ms/handshake':>13} {'ms/ponto':>9}")
    for hz, wait in zip(args.hz, waits):
        for batch in args.batch:
            r = run_case(args.points, hz, wait, batch, args.repeats)
            print(
                f"{r['hz']:>5.0f} {r['wait']:>7.3f} {r['batch']:>6d} {r['handshakes']:>11d} "
                f"{r['total_s']:>8.2f} {r['ms_per_handshake']:>13.1f} {r['ms_per_point']:>9.1f}"
            )


if __name__ == "__main__":
    main()
