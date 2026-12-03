# Memory Replay Tool (`tools/memory_replay/`)

## Overview

The **Memory Replay Tool** enables offline replay of recorded Project BIOS runs (`replay.json` + `telemetry.json`) through `MemorySystem`, without requiring Godot, the TCP bridge, the Brain, or motor policies.

It reproduces memory-system processing using recorded data while keeping the original source logs untouched. All generated outputs are stored in `re_run_history/runXXXXXX/`.

**Primary purpose:**
- Test memory architectures independently.
- Evaluate episodic encoding and consolidation.
- Validate spatial memory updates.
- Compare memory-system behavior across experiments.
- Debug memory processing without running the full simulation.

## Usage Guide

1. Verify that the source run logs exist in `run_history/runXXXXXX/`.
2. Execute the replay script using the launcher.
3. Inspect the generated artifacts, metadata indices, and `replay_summary.json` under `re_run_history/`.

## Commands Reference

### 1. Interactive Run Selection

Launch the tool and select a recorded run interactively.

```bash
python tools/memory_replay.py
```

### 2. Replay a Specific Run

Replay using either the numeric run ID or the complete folder name.

```bash
python tools/memory_replay.py --run 1
python tools/memory_replay.py -r run000001
```

### 3. Replay with a Custom Output Tag

Assign a custom tag to distinguish experimental replay outputs.

```bash
python tools/memory_replay.py -r run000001 --tag expA
```

### 4. Replay with Spatial Visualization

Launch the spatial visualizer after replay execution.

```bash
python tools/memory_replay.py -r run000001 --visualize
```

### 5. Limit Replay Ticks

Restrict replay execution to a specified number of ticks, useful for debugging and partial-run analysis.

```bash
python tools/memory_replay.py -r run000001 --limit 1000
```

## Output Structure

Each replay generates an independent output directory under:

```text
re_run_history/
└── runXXXXXX/
    ├── replay_summary.json
    ├── ...
```

Original source data in `run_history/` remains untouched.

