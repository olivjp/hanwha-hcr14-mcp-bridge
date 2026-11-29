"""Validador determinístico de limites físicos e cinemáticos do Hanwha HCR-14."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List

from protocol import Pose6D


class SafetyViolationError(ValueError):
    """Levantada quando um comando viola o envelope físico ou cinemático configurado."""


@dataclass
class SafetyLimits:
    x_min_mm: float = -800.0
    x_max_mm: float = 800.0
    y_min_mm: float = -800.0
    y_max_mm: float = 800.0
    z_min_mm: float = -20.0
    z_max_mm: float = 900.0
    max_reach_mm: float = 1400.0
    max_linear_vel_mm_s: float = 250.0
    max_linear_acc_mm_s2: float = 500.0
    max_joint_vel_pct: float = 40.0
    max_joint_acc_pct: float = 40.0
    max_wait_s: float = 1000.0
    allowed_do_pins: List[int] = field(default_factory=lambda: [0])
    makita_do_pin: int = 0

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SafetyLimits":
        return cls(
            x_min_mm=float(data.get("x_min_mm", -800.0)),
            x_max_mm=float(data.get("x_max_mm", 800.0)),
            y_min_mm=float(data.get("y_min_mm", -800.0)),
            y_max_mm=float(data.get("y_max_mm", 800.0)),
            z_min_mm=float(data.get("z_min_mm", -20.0)),
            z_max_mm=float(data.get("z_max_mm", 900.0)),
            max_reach_mm=float(data.get("max_reach_mm", 1400.0)),
            max_linear_vel_mm_s=float(data.get("max_linear_vel_mm_s", 250.0)),
            max_linear_acc_mm_s2=float(data.get("max_linear_acc_mm_s2", 500.0)),
            max_joint_vel_pct=float(data.get("max_joint_vel_pct", 40.0)),
            max_joint_acc_pct=float(data.get("max_joint_acc_pct", 40.0)),
            max_wait_s=float(data.get("max_wait_s", 1000.0)),
            allowed_do_pins=[int(p) for p in data.get("allowed_do_pins", [0])],
            makita_do_pin=int(data.get("makita_do_pin", 0)),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "x_min_mm": self.x_min_mm,
            "x_max_mm": self.x_max_mm,
            "y_min_mm": self.y_min_mm,
            "y_max_mm": self.y_max_mm,
            "z_min_mm": self.z_min_mm,
            "z_max_mm": self.z_max_mm,
            "max_reach_mm": self.max_reach_mm,
            "max_linear_vel_mm_s": self.max_linear_vel_mm_s,
            "max_linear_acc_mm_s2": self.max_linear_acc_mm_s2,
            "max_joint_vel_pct": self.max_joint_vel_pct,
            "max_joint_acc_pct": self.max_joint_acc_pct,
            "max_wait_s": self.max_wait_s,
            "allowed_do_pins": list(self.allowed_do_pins),
            "makita_do_pin": self.makita_do_pin,
        }


class SafetyValidator:
    """Valida poses, juntas, velocidades, acelerações e I/Os antes de qualquer envio ao robô."""

    def __init__(self, limits: SafetyLimits) -> None:
        self.limits = limits

    def validate_pose(self, pose: Pose6D, label: str = "pose") -> None:
        vals = pose.to_list()
        if any(not math.isfinite(v) for v in vals):
            raise SafetyViolationError(f"{label} contém valor não-finito (NaN/Inf).")

        L = self.limits
        if not (L.x_min_mm <= pose.x <= L.x_max_mm):
            raise SafetyViolationError(
                f"{label}.x={pose.x} mm fora do limite [{L.x_min_mm}, {L.x_max_mm}] mm."
            )
        if not (L.y_min_mm <= pose.y <= L.y_max_mm):
            raise SafetyViolationError(
                f"{label}.y={pose.y} mm fora do limite [{L.y_min_mm}, {L.y_max_mm}] mm."
            )
        if not (L.z_min_mm <= pose.z <= L.z_max_mm):
            raise SafetyViolationError(
                f"{label}.z={pose.z} mm fora do limite [{L.z_min_mm}, {L.z_max_mm}] mm."
            )

        reach = math.sqrt(pose.x**2 + pose.y**2 + pose.z**2)
        if reach > L.max_reach_mm:
            raise SafetyViolationError(
                f"{label} excede alcance máximo: {reach:.1f} mm > {L.max_reach_mm:.1f} mm."
            )

        for name, ang in (("rx", pose.rx), ("ry", pose.ry), ("rz", pose.rz)):
            if not (-360.0 <= ang <= 360.0):
                raise SafetyViolationError(
                    f"{label}.{name}={ang}° fora do intervalo [-360°, 360°]."
                )

    def validate_step(self, step: Dict[str, Any]) -> None:
        if not isinstance(step, dict) or "cmd" not in step:
            raise SafetyViolationError("Passo deve ser um objeto JSON contendo o campo 'cmd'.")

        cmd = str(step["cmd"]).upper()
        L = self.limits

        if cmd in ("GET_POSE", "STOP"):
            return

        if cmd == "MOVE_L":
            pose = Pose6D.from_dict(step["pose"])
            self.validate_pose(pose, "MOVE_L.pose")
            vel = float(step["vel_mm_s"])
            acc = float(step.get("acc_mm_s2", 500.0))
            blend = float(step.get("blend_mm", 0.0))
            if not (0.0 < vel <= L.max_linear_vel_mm_s):
                raise SafetyViolationError(
                    f"MOVE_L vel_mm_s={vel} fora de (0, {L.max_linear_vel_mm_s}]."
                )
            if not (0.0 < acc <= L.max_linear_acc_mm_s2):
                raise SafetyViolationError(
                    f"MOVE_L acc_mm_s2={acc} fora de (0, {L.max_linear_acc_mm_s2}]."
                )
            if not (0.0 <= blend <= 100.0):
                raise SafetyViolationError(f"MOVE_L blend_mm={blend} fora de [0, 100].")
            return

        if cmd == "MOVE_ARC":
            via = Pose6D.from_dict(step["via_pose"])
            end = Pose6D.from_dict(step["end_pose"])
            self.validate_pose(via, "MOVE_ARC.via_pose")
            self.validate_pose(end, "MOVE_ARC.end_pose")
            vel = float(step["vel_mm_s"])
            acc = float(step.get("acc_mm_s2", 500.0))
            if not (0.0 < vel <= L.max_linear_vel_mm_s):
                raise SafetyViolationError(
                    f"MOVE_ARC vel_mm_s={vel} fora de (0, {L.max_linear_vel_mm_s}]."
                )
            if not (0.0 < acc <= L.max_linear_acc_mm_s2):
                raise SafetyViolationError(
                    f"MOVE_ARC acc_mm_s2={acc} fora de (0, {L.max_linear_acc_mm_s2}]."
                )
            return

        if cmd == "MOVE_J":
            joints = step.get("joints")
            if not isinstance(joints, list) or len(joints) != 6:
                raise SafetyViolationError("MOVE_J exige lista 'joints' com exatamente 6 ângulos.")
            for idx, val in enumerate(joints, start=1):
                fval = float(val)
                if not math.isfinite(fval) or not (-360.0 <= fval <= 360.0):
                    raise SafetyViolationError(f"MOVE_J J{idx}={fval}° fora de [-360°, 360°].")
            vel = float(step.get("vel_pct", 20.0))
            acc = float(step.get("acc_pct", 20.0))
            if not (0.0 < vel <= L.max_joint_vel_pct):
                raise SafetyViolationError(
                    f"MOVE_J vel_pct={vel} fora de (0, {L.max_joint_vel_pct}]."
                )
            if not (0.0 < acc <= L.max_joint_acc_pct):
                raise SafetyViolationError(
                    f"MOVE_J acc_pct={acc} fora de (0, {L.max_joint_acc_pct}]."
                )
            return

        if cmd == "SET_DO":
            pin = int(step["pin"])
            if pin not in L.allowed_do_pins:
                raise SafetyViolationError(
                    f"SET_DO pin={pin} não permitido. Pinos permitidos: {L.allowed_do_pins}."
                )
            if not isinstance(step.get("state"), bool):
                raise SafetyViolationError("SET_DO exige 'state' booleano (true/false).")
            return

        if cmd == "WAIT":
            seconds = float(step["seconds"])
            if not (0.0 <= seconds <= L.max_wait_s):
                raise SafetyViolationError(
                    f"WAIT seconds={seconds} fora de [0, {L.max_wait_s}]."
                )
            return

        if cmd == "SET_TCP":
            pose = Pose6D.from_dict(step["pose"])
            if any(not math.isfinite(v) for v in pose.to_list()):
                raise SafetyViolationError("SET_TCP contém valores não-finitos.")
            if max(abs(pose.x), abs(pose.y), abs(pose.z)) > 500.0:
                raise SafetyViolationError("SET_TCP offset linear excede ±500 mm.")
            return

        raise SafetyViolationError(f"Comando não suportado: {cmd!r}")

    def validate_trajectory(self, steps: List[Dict[str, Any]]) -> None:
        if not isinstance(steps, list) or not steps:
            raise SafetyViolationError("Trajetória deve ser uma lista não vazia de passos.")
        for idx, step in enumerate(steps):
            try:
                self.validate_step(step)
            except (SafetyViolationError, KeyError, TypeError, ValueError) as exc:
                raise SafetyViolationError(f"Passo [{idx}]: {exc}") from exc
