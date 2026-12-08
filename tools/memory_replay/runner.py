from __future__ import annotations

import argparse
import time
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import List, Optional, Tuple

from core.memory.memory_system import MemorySystem
from core.vector import Vector2
from infra.data_models import SensorPacket
from tools.memory_replay.cursor import TelemetryCursor, iter_jsonl
from tools.memory_replay.metrics import Fidelity, ReplayStats, Warner, is_int
from tools.memory_replay.reconstruction import (
    initial_body_values,
    packet_from_recorded,
    read_context,
    read_vitals,
)


def run_replay(
    memory: MemorySystem,
    cfg: Any,
    replay_path: Path,
    telemetry_path: Path,
    args: argparse.Namespace,
    warner: Warner,
    path_log: Optional[List[Vector2]] = None,
) -> Tuple[ReplayStats, Fidelity]:
    stats = ReplayStats()
    fidelity = Fidelity()
    telemetry = TelemetryCursor(telemetry_path, warner)

    init_energy, init_integrity = initial_body_values(cfg)
    body = SimpleNamespace(energy=init_energy, integrity=init_integrity, is_alive=True)
    emotions = SimpleNamespace(stress=0.0, fear=0.0, drive=0.0)

    consecutive_errors = 0
    prev_tick: Optional[int] = None
    started = time.time()

    try:
        for line_no, obj, err in iter_jsonl(replay_path):
            if args.limit and stats.total_ticks >= args.limit:
                break
            stats.total_ticks += 1

            tick: Optional[int] = None
            packet: Optional[SensorPacket] = None
            problem: Optional[str] = err
            if obj is not None:
                tick = obj.get("tick")
                sp = obj.get("sensor_packet")
                if not is_int(tick):
                    problem = f"missing/invalid 'tick' ({tick!r})"
                elif not isinstance(sp, dict):
                    problem = "missing/invalid 'sensor_packet'"
                else:
                    try:
                        packet, missing = packet_from_recorded(sp)
                        if missing:
                            stats.partial_packets += 1
                            warner.warn(
                                "partial_packet",
                                f"tick {tick}: sensor_packet missing keys {missing}; defaults used",
                            )
                    except Exception as exc:
                        problem = f"sensor_packet could not be rebuilt ({exc!r})"

            if problem is not None or packet is None or not is_int(tick):
                stats.error_frames += 1
                consecutive_errors += 1
                stats.max_consecutive_errors = max(
                    stats.max_consecutive_errors, consecutive_errors
                )
                warner.warn(
                    "bad_frame",
                    f"replay.json line {line_no}: {problem} - frame skipped",
                )
                if consecutive_errors >= args.max_consecutive_errors:
                    stats.aborted = True
                    print(
                        f"[ERROR] {consecutive_errors} consecutive bad frames - aborting replay."
                    )
                    break
                continue

            if prev_tick is None:
                stats.first_tick = tick
                if tick != 1:
                    warner.warn(
                        "start_tick",
                        f"replay starts at tick {tick}, not 1 (continued/truncated run?). "
                        "MemorySystem is still initialised from scratch.",
                    )
            elif tick <= prev_tick:
                stats.tick_regressions += 1
                warner.warn(
                    "tick_regression",
                    f"tick went {prev_tick} -> {tick} at line {line_no} (duplicate or session restart)",
                )
            elif tick > prev_tick + 1:
                gap = tick - prev_tick - 1
                stats.missing_ticks += gap
                warner.warn(
                    "tick_gap", f"{gap} tick(s) missing between {prev_tick} and {tick}"
                )
            prev_tick = tick
            stats.last_tick = tick

            if not packet.is_real_data:
                stats.fallback_packets += 1

            goal, skill, target, has_ctx = read_context(obj)
            if has_ctx:
                stats.context_frames += 1

            tel = telemetry.take(tick)
            vitals = read_vitals(tel)
            if vitals is None:
                stats.degraded_frames += 1
                warner.warn(
                    "no_telemetry",
                    f"tick {tick}: no usable telemetry row - vitals carried forward",
                )
            else:
                if (
                    stats.successful_frames + stats.error_frames == 0
                    and stats.first_tick != 1
                ):
                    if path_log is not None:
                        path_log.append(memory.spatial_mem.internal_pos.copy())
                    body.energy, body.integrity = vitals["energy"], vitals["integrity"]
                if args.body_alignment == "same":
                    body.energy, body.integrity = vitals["energy"], vitals["integrity"]
                emotions.stress = vitals["stress"]
                emotions.fear = vitals["fear"]
                emotions.drive = vitals["drive"]
            body.is_alive = body.integrity > 0

            try:
                memory.update(
                    sensors=packet,
                    body=body,
                    emotions=emotions,
                    active_goal=goal,
                    active_skill=skill,
                    target=target,
                )
            except Exception as exc:
                stats.error_frames += 1
                consecutive_errors += 1
                stats.max_consecutive_errors = max(
                    stats.max_consecutive_errors, consecutive_errors
                )
                warner.warn(
                    "update_error", f"tick {tick}: MemorySystem.update raised {exc!r}"
                )
                if consecutive_errors == 1 and warner.counts["update_error"] == 1:
                    traceback.print_exc()
                if consecutive_errors >= args.max_consecutive_errors:
                    stats.aborted = True
                    print(
                        f"[ERROR] {consecutive_errors} consecutive update errors - aborting replay."
                    )
                    break
                continue

            consecutive_errors = 0
            stats.successful_frames += 1
            if vitals is not None:
                if args.body_alignment == "lag1":
                    body.energy, body.integrity = vitals["energy"], vitals["integrity"]
                fidelity.record(memory, tel, tick)

            if args.progress_every and stats.total_ticks % args.progress_every == 0:
                print(
                    f"  ... {stats.total_ticks} ticks "
                    f"(ok={stats.successful_frames}, errors={stats.error_frames})"
                )
    except KeyboardInterrupt:
        stats.interrupted = True
        print("\n[WARN] Interrupted - finalising what has been replayed so far.")

    stats.telemetry_orphans = telemetry.orphan_rows
    stats.telemetry_bad_lines = telemetry.bad_lines
    stats.elapsed_s = time.time() - started
    return stats, fidelity
