from __cyan__ import __future__  # noqa
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from core.memory.memory_system import MemorySystem
from core.vector import Vector2
from infra.constants import DEFAULT_DELTA, MAX_ENERGY, MAX_INTEGRITY
from infra.data_models import SensedObject, SensorPacket
from tools.memory_replay.metrics import to_float

PACKET_KEYS = (
    "delta",
    "accel",
    "ray_c",
    "ray_l",
    "ray_r",
    "current_rotation",
    "is_stuck",
    "hazard_stim",
    "food_stim",
    "real_pos_x",
    "real_pos_y",
    "collision_normals",
    "sensed_objects",
    "is_real_data",
)
VITAL_KEYS = ("energy", "integrity", "stress", "fear", "drive")
CONTEXT_KEYS = (
    "goal_name",
    "goal_priority",
    "active_skill",
    "target_type",
    "target_id",
    "target_x",
    "target_y",
)


def packet_from_recorded(d: Dict[str, Any]) -> Tuple[SensorPacket, List[str]]:
    if "global_x" in d and "real_pos_x" not in d:
        return SensorPacket.from_world_data(d), []

    missing = [k for k in PACKET_KEYS if k not in d]
    accel = d.get("accel") or {}
    normals = [
        Vector2(float(n.get("x", 0.0)), float(n.get("y", 0.0)))
        for n in (d.get("collision_normals") or [])
    ]
    objects = [
        SensedObject(
            id=int(o.get("id", -1)),
            type=str(o.get("type", "unknown")),
            dist=float(o.get("dist", 0.0)),
            angle=float(o.get("angle", 0.0)),
        )
        for o in (d.get("sensed_objects") or [])
    ]
    packet = SensorPacket(
        delta=float(d.get("delta", DEFAULT_DELTA)),
        accel=Vector2(float(accel.get("x", 0.0)), float(accel.get("y", 0.0))),
        ray_c=float(d.get("ray_c", 1.0)),
        ray_l=float(d.get("ray_l", 1.0)),
        ray_r=float(d.get("ray_r", 1.0)),
        current_rotation=float(d.get("current_rotation", 0.0)),
        is_stuck=bool(d.get("is_stuck", False)),
        hazard_stim=float(d.get("hazard_stim", 0.0)),
        food_stim=float(d.get("food_stim", 0.0)),
        real_pos_x=float(d.get("real_pos_x", 0.0)),
        real_pos_y=float(d.get("real_pos_y", 0.0)),
        collision_normals=normals,
        sensed_objects=objects,
        is_real_data=bool(d.get("is_real_data", True)),
    )
    return packet, missing


def read_vitals(row: Optional[dict]) -> Optional[Dict[str, float]]:
    if row is None:
        return None
    out: Dict[str, float] = {}
    for key in VITAL_KEYS:
        value = to_float(row.get(key))
        if value is None:
            return None
        out[key] = value
    return out


def read_context(obj: Dict[str, Any]) -> Tuple[Any, Any, Any, bool]:
    src = obj.get("agent_context")
    if not isinstance(src, dict):
        src = obj
    if not any(k in src for k in CONTEXT_KEYS):
        return None, None, None, False

    goal_name = src.get("goal_name")
    goal = None
    if goal_name is not None:
        goal = SimpleNamespace(
            name=goal_name, priority=to_float(src.get("goal_priority")) or 0.0
        )

    skill = src.get("active_skill")

    target = None
    if any(
        src.get(k) is not None
        for k in ("target_type", "target_id", "target_x", "target_y")
    ):
        target = SimpleNamespace(
            type=src.get("target_type"),
            id=src.get("target_id"),
            x=src.get("target_x"),
            y=src.get("target_y"),
        )
    return goal, skill, target, True


def build_memory_system(memory_cfg: Any) -> MemorySystem:
    previous_cwd = os.getcwd()
    with tempfile.TemporaryDirectory(prefix="bios_replay_scratch_") as scratch:
        os.chdir(scratch)
        try:
            return MemorySystem(memory_cfg)
        finally:
            os.chdir(previous_cwd)


def initial_body_values(cfg: Any) -> Tuple[float, float]:
    try:
        from core.body import BodyStateTracker

        bst = BodyStateTracker(cfg.body)
        return float(bst.energy), float(bst.integrity)
    except Exception:
        return float(MAX_ENERGY), float(MAX_INTEGRITY)