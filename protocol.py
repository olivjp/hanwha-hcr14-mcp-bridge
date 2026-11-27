"""Protocolo ASCII (modo Socket legado / dry-run) e estruturas de pose para o Hanwha HCR-14."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Tuple


@dataclass
class Pose6D:
    x: float
    y: float
    z: float
    rx: float
    ry: float
    rz: float

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Pose6D":
        return cls(
            x=float(data["x"]),
            y=float(data["y"]),
            z=float(data["z"]),
            rx=float(data["rx"]),
            ry=float(data["ry"]),
            rz=float(data["rz"]),
        )

    def to_dict(self) -> Dict[str, float]:
        return {
            "x": round(self.x, 3),
            "y": round(self.y, 3),
            "z": round(self.z, 3),
            "rx": round(self.rx, 3),
            "ry": round(self.ry, 3),
            "rz": round(self.rz, 3),
        }

    def to_list(self) -> List[float]:
        return [self.x, self.y, self.z, self.rx, self.ry, self.rz]


def encode_request(req_id: str, command: str, args: List[Any] | None = None) -> str:
    """Codifica frame ASCII: REQ|<id>|<CMD>|<arg1>|...\n"""
    parts = ["REQ", str(req_id), str(command).upper()]
    if args:
        parts.extend(str(a) for a in args)
    return "|".join(parts) + "\n"


def decode_response(line: str) -> Tuple[str, bool, str]:
    """Decodifica RES|<id>|OK|<payload> ou RES|<id>|ERR|<msg>."""
    raw = line.strip()
    parts = raw.split("|", 3)
    if len(parts) < 3 or parts[0] != "RES":
        raise ValueError(f"Frame de resposta inválido: {raw!r}")
    req_id = parts[1]
    ok = parts[2].upper() == "OK"
    payload = parts[3] if len(parts) == 4 else ""
    return req_id, ok, payload


def step_to_ascii_args(step: Dict[str, Any]) -> Tuple[str, List[Any]]:
    """Converte um dicionário de passo em (CMD, args) para Socket TCP ou auditoria dry-run."""
    cmd = str(step.get("cmd", "")).upper()
    if cmd == "GET_POSE":
        return cmd, []
    if cmd == "STOP":
        return cmd, []
    if cmd == "MOVE_L":
        p = Pose6D.from_dict(step["pose"])
        vel = float(step["vel_mm_s"])
        acc = float(step.get("acc_mm_s2", 500.0))
        blend = float(step.get("blend_mm", 0.0))
        return cmd, [*p.to_list(), vel, acc, blend]
    if cmd == "MOVE_ARC":
        via = Pose6D.from_dict(step["via_pose"])
        end = Pose6D.from_dict(step["end_pose"])
        vel = float(step["vel_mm_s"])
        acc = float(step.get("acc_mm_s2", 500.0))
        return cmd, [*via.to_list(), *end.to_list(), vel, acc]
    if cmd == "MOVE_J":
        joints = [float(j) for j in step["joints"]]
        vel = float(step.get("vel_pct", 20.0))
        acc = float(step.get("acc_pct", 20.0))
        return cmd, [*joints, vel, acc]
    if cmd == "SET_DO":
        pin = int(step["pin"])
        state = 1 if bool(step["state"]) else 0
        return cmd, [pin, state]
    if cmd == "WAIT":
        seconds = float(step["seconds"])
        return cmd, [round(seconds, 3)]
    if cmd == "SET_TCP":
        p = Pose6D.from_dict(step["pose"])
        return cmd, p.to_list()
    raise ValueError(f"Comando desconhecido: {cmd!r}")
