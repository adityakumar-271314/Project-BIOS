from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from core.memory.memory_system import MemorySystem

WARN_CAP = 10
POS_TOLERANCE = 1e-6


class Warner:
    """Prints the first few warnings per category, then only counts them."""

    def __init__(self, cap: int = WARN_CAP) -> None:
        self.cap = cap
        self.counts: Dict[str, int] = defaultdict(int)

    def warn(self, category: str, message: str) -> None:
        self.counts[category] += 1
        n = self.counts[category]
        if n <= self.cap:
            print(f"[WARN] {message}")
        elif n == self.cap + 1:
            print(f"[WARN] ({category}) further warnings of this kind are suppressed")


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def to_float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def sha256_prefix(path: Path, length: int = 12) -> Optional[str]:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:length]
    except OSError:
        return None


def human_size(num: int) -> str:
    size = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{num} B"


@dataclass
class ReplayStats:
    total_ticks: int = 0
    successful_frames: int = 0
    error_frames: int = 0
    degraded_frames: int = 0
    partial_packets: int = 0
    fallback_packets: int = 0
    missing_ticks: int = 0
    tick_regressions: int = 0
    first_tick: Optional[int] = None
    last_tick: Optional[int] = None
    max_consecutive_errors: int = 0
    aborted: bool = False
    interrupted: bool = False
    shutdown_error: Optional[str] = None
    telemetry_orphans: int = 0
    telemetry_bad_lines: int = 0
    elapsed_s: float = 0.0
    context_frames: int = 0


@dataclass
class Fidelity:
    compared: int = 0
    pos_mismatch: int = 0
    max_pos_err: float = 0.0
    max_vel_err: float = 0.0
    first_pos_mismatch_tick: Optional[int] = None
    landmark_mismatch: int = 0
    grid_mismatch: int = 0

    def record(self, memory: MemorySystem, tel: dict, tick: int) -> None:
        sm = memory.spatial_mem
        px, py = to_float(tel.get("pos_x")), to_float(tel.get("pos_y"))
        if px is None or py is None:
            return
        self.compared += 1
        pos = sm.internal_pos
        err = max(abs(pos.x - px), abs(pos.y - py))
        self.max_pos_err = (
            max(self.max_pos_err, err) if err == err else self.max_pos_err
        )
        if not (err <= POS_TOLERANCE):
            self.pos_mismatch += 1
            if self.first_pos_mismatch_tick is None:
                self.first_pos_mismatch_tick = tick
        vx, vy = to_float(tel.get("velocity_x")), to_float(tel.get("velocity_y"))
        if vx is not None and vy is not None:
            vel = sm.internal_vel
            verr = max(abs(vel.x - vx), abs(vel.y - vy))
            if verr == verr:
                self.max_vel_err = max(self.max_vel_err, verr)
        lc, gc = tel.get("landmark_count"), tel.get("grid_cells")
        try:
            if is_int(lc) and len(sm.landmarks) != lc:
                self.landmark_mismatch += 1
            if is_int(gc) and len(sm._grid) != gc:
                self.grid_mismatch += 1
        except Exception:
            pass
