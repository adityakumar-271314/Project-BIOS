from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Tuple

from infra.run_manager import RunContext
from tools.memory_replay.metrics import (
    POS_TOLERANCE,
    Fidelity,
    ReplayStats,
    human_size,
    is_int,
)

MANIFEST_NAME = "manifest.json"
INDEX_NAME = "memory_index.json"
EPISODE_DIR_RE = re.compile(r"^episode\d+$") if "re" in globals() else None
import re

EPISODE_DIR_RE = re.compile(r"^episode\d+$")


@dataclass
class ArtifactCheck:
    name: str
    path: str
    status: str
    detail: str = ""
    expected: bool = False


def _load_json(path: Path) -> Tuple[Optional[Any], Optional[str]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f), None
    except Exception as exc:
        return None, str(exc)


def verify_artifacts(out_dir: Path) -> Tuple[List[ArtifactCheck], List[str]]:
    ctx = RunContext(run_dir=out_dir)
    checks: List[ArtifactCheck] = []
    notes: List[str] = []

    sp = ctx.spatial_memory
    if not sp.is_file():
        checks.append(ArtifactCheck("spatial memory", str(sp), "MISSING"))
    elif sp.stat().st_size == 0:
        checks.append(ArtifactCheck("spatial memory", str(sp), "EMPTY"))
    else:
        data, err = _load_json(sp)
        if err:
            checks.append(ArtifactCheck("spatial memory", str(sp), "INVALID", err))
        else:
            detail = human_size(sp.stat().st_size)
            if isinstance(data, dict):
                lm, grid = data.get("landmarks"), data.get("grid")
                if isinstance(lm, dict) and isinstance(grid, dict):
                    detail += f", {len(lm)} landmarks, {len(grid)} grid cells"
            checks.append(ArtifactCheck("spatial memory", str(sp), "OK", detail))

    ep_dir = ctx.episodes_dir
    episode_dirs: List[Path] = []
    if ep_dir.is_dir():
        episode_dirs = sorted(
            p for p in ep_dir.iterdir() if p.is_dir() and EPISODE_DIR_RE.match(p.name)
        )
    n_eps = len(episode_dirs)
    if not ep_dir.is_dir():
        checks.append(ArtifactCheck("encoded episodes", str(ep_dir), "MISSING"))
    elif n_eps == 0:
        checks.append(
            ArtifactCheck(
                "encoded episodes",
                str(ep_dir),
                "EMPTY",
                "0 episode folders",
                expected=True,
            )
        )
    else:
        bad = [
            p.name
            for p in episode_dirs
            if not (p / "episode.json").is_file()
            or (p / "episode.json").stat().st_size == 0
        ]
        if bad:
            checks.append(
                ArtifactCheck(
                    "encoded episodes",
                    str(ep_dir),
                    "MISSING",
                    f"{n_eps} folders, but episode.json missing/empty in: {', '.join(bad[:5])}"
                    + (" ..." if len(bad) > 5 else ""),
                )
            )
        else:
            checks.append(
                ArtifactCheck(
                    "encoded episodes", str(ep_dir), "OK", f"{n_eps} episode folder(s)"
                )
            )

    mf = ep_dir / MANIFEST_NAME
    next_id: Optional[int] = None
    if not mf.is_file():
        checks.append(ArtifactCheck(MANIFEST_NAME, str(mf), "MISSING"))
    elif mf.stat().st_size == 0:
        checks.append(ArtifactCheck(MANIFEST_NAME, str(mf), "EMPTY"))
    else:
        data, err = _load_json(mf)
        if err or not isinstance(data, dict) or not is_int(data.get("next_episode_id")):
            checks.append(
                ArtifactCheck(
                    MANIFEST_NAME, str(mf), "INVALID", err or "no next_episode_id"
                )
            )
        else:
            next_id = data["next_episode_id"]
            checks.append(
                ArtifactCheck(
                    MANIFEST_NAME, str(mf), "OK", f"next_episode_id={next_id}"
                )
            )

    ix = ep_dir / INDEX_NAME
    index_count: Optional[int] = None
    if not ix.is_file():
        if n_eps == 0:
            checks.append(
                ArtifactCheck(
                    INDEX_NAME,
                    str(ix),
                    "MISSING",
                    "expected: the index is only created on the first episode / hierarchy write",
                    expected=True,
                )
            )
        else:
            checks.append(ArtifactCheck(INDEX_NAME, str(ix), "MISSING"))
    elif ix.stat().st_size == 0:
        checks.append(ArtifactCheck(INDEX_NAME, str(ix), "EMPTY"))
    else:
        data, err = _load_json(ix)
        if (
            err
            or not isinstance(data, dict)
            or not isinstance(data.get("episodes"), list)
        ):
            checks.append(
                ArtifactCheck(
                    INDEX_NAME, str(ix), "INVALID", err or "no 'episodes' list"
                )
            )
        else:
            index_count = len(data["episodes"])
            hier = data.get("hierarchies")
            n_groups = len(hier) if isinstance(hier, dict) else 0
            checks.append(
                ArtifactCheck(
                    INDEX_NAME,
                    str(ix),
                    "OK",
                    f"{index_count} episode entries, {n_groups} hierarchy group(s)",
                )
            )

    if next_id is not None and next_id - 1 != n_eps:
        notes.append(
            f"manifest next_episode_id-1 ({next_id - 1}) != episode folders ({n_eps})"
        )
    if index_count is not None and index_count != n_eps:
        notes.append(
            f"index lists {index_count} episodes but {n_eps} episode folders exist"
        )
    if (ep_dir / "memory_index.json.tmp").exists():
        notes.append("stray memory_index.json.tmp found (an atomic index write failed)")
    legacy = ep_dir / "hierarchy_index.json"
    if legacy.exists():
        notes.append("info: legacy hierarchy_index.json is also present")
    return checks, notes


def print_summary(
    out_dir: Path,
    source_dir: Path,
    stats: ReplayStats,
    fidelity: Fidelity,
    checks: List[ArtifactCheck],
    notes: List[str],
    source_unchanged: bool,
    source_changes: List[str],
    result: str,
) -> None:
    bar = "=" * 72
    print(f"\n{bar}\nMEMORY REPLAY SUMMARY\n{bar}")
    print(f"Source run (read-only) : {source_dir}")
    print(f"Target re_run_history  : {out_dir}")
    print(f"Tick range             : {stats.first_tick} -> {stats.last_tick}")
    print(f"Total ticks processed  : {stats.total_ticks}")
    print(f"Successful frames      : {stats.successful_frames}")
    print(f"Error frames           : {stats.error_frames}")
    extras = [
        ("degraded (no telemetry)", stats.degraded_frames),
        ("partial sensor packets", stats.partial_packets),
        ("fallback packets (is_real_data=False)", stats.fallback_packets),
        ("missing ticks (gaps)", stats.missing_ticks),
        ("tick regressions", stats.tick_regressions),
        ("orphan telemetry rows", stats.telemetry_orphans),
        ("bad telemetry lines", stats.telemetry_bad_lines),
    ]
    shown = [f"{label}: {n}" for label, n in extras if n]
    if shown:
        print("Data quality notes     : " + "; ".join(shown))
    print(f"Elapsed                : {stats.elapsed_s:.1f}s")
    if stats.context_frames == 0:
        print(
            "Agent context          : NOT recorded in this run (goal/skill/target = None)"
        )
    else:
        print(
            f"Agent context          : {stats.context_frames}/{stats.total_ticks} frames carried goal/skill/target"
        )
    if stats.aborted:
        print("[ERROR] Replay was ABORTED early (too many consecutive errors).")
    if stats.interrupted:
        print("[WARN] Replay was interrupted by the user.")
    if stats.shutdown_error:
        print(f"[ERROR] shutdown_and_save failed: {stats.shutdown_error}")

    print("\nSpatial fidelity vs recorded telemetry:")
    if fidelity.compared == 0:
        print("  (no frames could be compared)")
    else:
        ok = fidelity.compared - fidelity.pos_mismatch
        tag = "[OK]" if fidelity.pos_mismatch == 0 else "[WARN]"
        print(
            f"  {tag} position within {POS_TOLERANCE:g}: {ok}/{fidelity.compared} frames "
            f"(max err {fidelity.max_pos_err:.3g}, max vel err {fidelity.max_vel_err:.3g})"
        )
        if fidelity.first_pos_mismatch_tick is not None:
            print(f"       first divergence at tick {fidelity.first_pos_mismatch_tick}")
        if fidelity.landmark_mismatch or fidelity.grid_mismatch:
            print(
                f"  [WARN] landmark-count mismatches: {fidelity.landmark_mismatch}, "
                f"grid-cell-count mismatches: {fidelity.grid_mismatch}"
            )
        if fidelity.pos_mismatch:
            print(
                "       (config.json may differ from the one used when the run was recorded)"
            )

    print("\nArtifact verification:")
    for c in checks:
        suffix = f" - {c.detail}" if c.detail else ""
        print(f"  [{c.status}] {c.name}: {c.path}{suffix}")
    for n in notes:
        print(f"  [NOTE] {n}")

    print("\nSource run integrity:")
    if source_unchanged:
        print("  [OK] run_history source folder unchanged")
    else:
        print("  [ERROR] source folder CHANGED during replay:")
        for line in source_changes[:10]:
            print(f"        {line}")
    print(f"\nRESULT: {result}\n{bar}")


def decide_result(
    stats: ReplayStats,
    fidelity: Fidelity,
    checks: List[ArtifactCheck],
    source_unchanged: bool,
) -> Tuple[str, int]:
    hard = (
        stats.aborted
        or stats.shutdown_error is not None
        or not source_unchanged
        or stats.successful_frames == 0
        or any(c.status != "OK" and not c.expected for c in checks)
    )
    if hard:
        return "FAIL", 2
    soft = (
        stats.error_frames
        or stats.degraded_frames
        or stats.partial_packets
        or stats.missing_ticks
        or stats.tick_regressions
        or stats.interrupted
        or fidelity.pos_mismatch
        or any(c.status != "OK" for c in checks)
    )
    return ("PASS WITH WARNINGS", 0) if soft else ("PASS", 0)
