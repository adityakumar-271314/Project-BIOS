from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from typing import List, Optional
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from infra.config_loader import load_config
from infra.run_manager import RunContext
from tools.visualizer import run_visualizer

from tools.memory_replay.cursor import (
    OUTPUT_DIRNAME,
    SOURCE_DIRNAME,
    SUMMARY_FILENAME,
    allocate_output_dir,
    ensure_roots_are_separate,
    resolve_run,
    snapshot_tree,
)
from tools.memory_replay.metrics import Warner, sha256_prefix
from tools.memory_replay.reconstruction import build_memory_system
from tools.memory_replay.runner import run_replay
from tools.memory_replay.verifier import decide_result, print_summary, verify_artifacts


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Replay a recorded BIOS run through MemorySystem (offline, read-only on run_history)."
    )
    p.add_argument(
        "-r",
        "--run",
        help="Run id (e.g. 1) or folder name (e.g. run000001). Omit for a picker.",
    )
    p.add_argument("--source-root", default=str(PROJECT_ROOT / SOURCE_DIRNAME))
    p.add_argument("--output-root", default=str(PROJECT_ROOT / OUTPUT_DIRNAME))
    p.add_argument("--config", default=str(PROJECT_ROOT / "config.json"))
    p.add_argument(
        "--tag", help="Optional label appended to the output folder (run000001_<tag>)."
    )
    p.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Replay only the first N ticks (debugging).",
    )
    p.add_argument(
        "--body-alignment",
        choices=("lag1", "same"),
        default="lag1",
        help="lag1: memory sees the previous tick's post-update body values (matches agent.tick order). "
        "same: use this tick's telemetry body values.",
    )
    p.add_argument("--max-consecutive-errors", type=int, default=50)
    p.add_argument(
        "--progress-every", type=int, default=5000, help="0 disables progress lines."
    )
    p.add_argument(
        "--visualize",
        action="store_true",
        help="Open the spatial memory visualizer after the replay finishes.",
    )
    return p.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    source_root = Path(args.source_root)
    output_root = Path(args.output_root)
    ensure_roots_are_separate(source_root, output_root)

    run_dir = resolve_run(args.run, source_root)
    src = RunContext(run_dir=run_dir)
    if not src.replay.is_file() or src.replay.stat().st_size == 0:
        raise SystemExit(
            f"[ERROR] {src.replay} is missing or empty - nothing to replay."
        )
    if not src.telemetry.is_file():
        raise SystemExit(
            f"[ERROR] {src.telemetry} is missing. Body/emotion values come from telemetry; "
            "replaying without them would not be meaningful."
        )

    config_path = Path(args.config)
    if not config_path.is_file():
        raise SystemExit(f"[ERROR] config file not found: {config_path}")
    cfg = load_config(str(config_path))

    before = snapshot_tree(run_dir)
    out_dir = allocate_output_dir(output_root, run_dir.name, args.tag)
    dst = RunContext(run_dir=out_dir)

    print(f"Source run : {run_dir}")
    print(f"Output dir : {out_dir}")
    print(f"Config     : {config_path} (sha256:{sha256_prefix(config_path)})")

    warner = Warner()
    memory = build_memory_system(cfg.memory)
    memory.initialize_run_state(
        continuation=False,
        storage_path=str(dst.spatial_memory),
        episodes_dir=str(dst.episodes_dir),
    )
    archive_root = Path(memory.episodic.archive.root).resolve()
    if archive_root != dst.episodes_dir.resolve():
        raise SystemExit(
            f"[ERROR] Episode archive points at {archive_root}, expected {dst.episodes_dir}. Aborting."
        )

    path_log: Optional[List[Vector2]] = [] if args.visualize else None
    stats, fidelity = run_replay(
        memory, cfg, src.replay, src.telemetry, args, warner, path_log
    )

    try:
        memory.shutdown_and_save(storage_path=str(dst.spatial_memory))
    except Exception as exc:
        stats.shutdown_error = repr(exc)
        traceback.print_exc()

    checks, notes = verify_artifacts(out_dir)

    after = snapshot_tree(run_dir)
    changes = [f"{k}: changed/removed" for k in before if after.get(k) != before[k]]
    changes += [f"{k}: newly created" for k in after if k not in before]
    source_unchanged = not changes

    result, code = decide_result(stats, fidelity, checks, source_unchanged)

    summary = {
        "source_run": str(run_dir),
        "output_dir": str(out_dir),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "config_path": str(config_path),
        "config_sha256_prefix": sha256_prefix(config_path),
        "body_alignment": args.body_alignment,
        "goal_skill_target": "not recorded - passed as None",
        "stats": stats.__dict__,
        "fidelity": fidelity.__dict__,
        "artifacts": [c.__dict__ for c in checks],
        "notes": notes,
        "source_unchanged": source_unchanged,
        "result": result,
    }
    try:
        with open(out_dir / SUMMARY_FILENAME, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)
    except OSError as exc:
        print(f"[WARN] could not write {SUMMARY_FILENAME}: {exc}")

    print_summary(
        out_dir,
        run_dir,
        stats,
        fidelity,
        checks,
        notes,
        source_unchanged,
        changes,
        result,
    )
    if args.visualize:
        try:
            run_visualizer(memory.spatial_mem, path=path_log)
        except Exception as exc:
            print(f"[WARN] visualizer failed: {exc!r}")
    return code


if __name__ == "__main__":
    sys.exit(main())
