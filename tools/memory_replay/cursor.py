from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from infra.run_manager import RunContext
from tools.memory_replay.metrics import Warner, is_int

SOURCE_DIRNAME = "run_history"
OUTPUT_DIRNAME = "re_run_history"
SUMMARY_FILENAME = "replay_summary.json"


def normalize_run_token(token: str) -> str:
    t = token.strip()
    m = re.fullmatch(r"(?:run)?0*(\d+)", t, flags=re.IGNORECASE)
    if m:
        return f"run{int(m.group(1)):06d}"
    return t


def list_runs(source_root: Path) -> List[Path]:
    if not source_root.is_dir():
        return []
    return sorted(
        p for p in source_root.iterdir() if p.is_dir() and p.name.startswith("run")
    )


def describe_run(run_dir: Path) -> str:
    ctx = RunContext(run_dir=run_dir)
    parts = []
    for label, path in (("replay", ctx.replay), ("telemetry", ctx.telemetry)):
        if path.is_file():
            from tools.memory_replay.metrics import human_size

            parts.append(f"{label} {human_size(path.stat().st_size)}")
        else:
            parts.append(f"{label} MISSING")
    return ", ".join(parts)


def choose_run_interactively(source_root: Path) -> Path:
    runs = list_runs(source_root)
    if not runs:
        raise SystemExit(f"[ERROR] No runs found in {source_root}")
    print("\n--- Available runs ---")
    for idx, run in enumerate(runs, start=1):
        print(f"  [{idx}] {run.name}  ({describe_run(run)})")
    while True:
        try:
            raw = input(
                f"Select list number (1-{len(runs)}) or type a run folder name: "
            ).strip()
        except EOFError:
            raise SystemExit(
                "[ERROR] No run selected (no interactive input available)."
            )
        if raw.isdigit() and 1 <= int(raw) <= len(runs):
            return runs[int(raw) - 1]
        candidate = source_root / raw
        if raw.lower().startswith("run") and candidate.is_dir():
            return candidate
        print("  Invalid selection, try again.")


def resolve_run(run_arg: Optional[str], source_root: Path) -> Path:
    if run_arg is None:
        return choose_run_interactively(source_root)
    name = normalize_run_token(run_arg)
    run_dir = source_root / name
    if not run_dir.is_dir():
        known = ", ".join(p.name for p in list_runs(source_root)) or "none"
        raise SystemExit(
            f"[ERROR] Run folder not found: {run_dir}\n        Available: {known}"
        )
    return run_dir


def allocate_output_dir(output_root: Path, run_name: str, tag: Optional[str]) -> Path:
    output_root.mkdir(parents=True, exist_ok=True)
    base = run_name
    if tag:
        clean = re.sub(r"[^A-Za-z0-9_-]", "", tag)
        if clean:
            base = f"{run_name}_{clean}"
    attempt = 1
    candidate = output_root / base
    while True:
        try:
            candidate.mkdir(parents=False, exist_ok=False)
            return candidate
        except FileExistsError:
            attempt += 1
            candidate = output_root / f"{base}_r{attempt}"


def ensure_roots_are_separate(source_root: Path, output_root: Path) -> None:
    s, o = source_root.resolve(), output_root.resolve()
    if s == o or s in o.parents or o in s.parents:
        raise SystemExit(
            f"[ERROR] Output root ({o}) and source root ({s}) must be separate, "
            "non-nested directories."
        )


def snapshot_tree(root: Path) -> Dict[str, Tuple[int, int]]:
    snap: Dict[str, Tuple[int, int]] = {}
    for p in root.rglob("*"):
        if p.is_file():
            st = p.stat()
            snap[str(p.relative_to(root))] = (st.st_size, st.st_mtime_ns)
    return snap


def iter_jsonl(path: Path) -> Iterator[Tuple[int, Optional[dict], Optional[str]]]:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line_no, line in enumerate(f, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
            except ValueError as exc:
                yield line_no, None, f"invalid JSON ({exc})"
                continue
            if not isinstance(obj, dict):
                yield line_no, None, "line is not a JSON object"
                continue
            yield line_no, obj, None


class TelemetryCursor:
    def __init__(self, path: Path, warner: Warner) -> None:
        self._it = iter_jsonl(path)
        self._pending: Optional[dict] = None
        self._started = False
        self._done = False
        self._warner = warner
        self.bad_lines = 0
        self.orphan_rows = 0

    def _advance(self) -> None:
        self._started = True
        while True:
            try:
                line_no, obj, err = next(self._it)
            except StopIteration:
                self._pending = None
                self._done = True
                return
            if obj is None or not is_int(obj.get("tick")):
                self.bad_lines += 1
                self._warner.warn(
                    "telemetry_line",
                    f"telemetry.json line {line_no}: {err or 'missing/invalid tick'} - skipped",
                )
                continue
            self._pending = obj
            return

    def take(self, tick: int) -> Optional[dict]:
        if not self._started:
            self._advance()
        while self._pending is not None and self._pending["tick"] < tick:
            self.orphan_rows += 1
            self._advance()
        if self._pending is not None and self._pending["tick"] == tick:
            row = self._pending
            self._advance()
            return row
        return None
