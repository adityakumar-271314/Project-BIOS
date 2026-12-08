# Project-BIOS Memory Architecture & Mechanics

The memory subsystem (`core/memory/`) in Project-BIOS is a deterministic, homeostatic-grounded cognitive memory engine designed without Large Language Models (LLMs) or Reinforcement Learning (RL). It unifies real-time spatial navigation, short-term transient buffering, statistical surprise detection, retrospective event segmentation, and sparse autobiographical persistence.

---

## 1. High-Level System Architecture

`MemorySystem` (`core/memory/memory_system.py`) acts as the central orchestrator invoked once per simulation tick inside `Agent.tick()`. It coordinates four primary layers:

| Layer | Core Modules | Role & Persistence |
| --- | --- | --- |
| **1. Spatial Memory (Hippocampus)** | `spatial_memory/` (`SpatialMemory`, `odometry`, `landmark_tracker`, `stimulus_grid`) | Tracks dead-reckoning pose, velocity, heading, landmark anchors, and decaying stimulus grids (`cell_size = 50.0`, `grid_decay = 0.9995`). Persisted to `spatial_memory_state.json`.

 |
| **2. Transient Autobiographical Stream** | `temporal/` (`TemporalBuffer`, `AnnotationQueue`), `frame/` (`FrameAnnotator`, `EpisodeCandidateScorer`) | Maintains a 15-second (900-tick at 60 FPS) rolling buffer of `TickSnapshot` and annotated `EpisodeFrame` records, plus an exponential rolling attention score. Volatile (cleared on reset/continuation).

 |
| **3. Retrospective Segmentation & Builder** | `event_delay.py`, `episode_pipeline.py`, `boundary/`, `episode_builder/`, `quality/` | Delays candidate triggers by 180 ticks (3 seconds) to observe post-event outcomes, detects asymmetric start/end boundaries, prunes keyframes, builds immutable `EpisodeSignature` profiles, and filters low-quality episodes.

 |
| **4. Long-Term Episodic Archive** | `episodic.py` (`EpisodicMemory`, `RunningStats`), `storage/` (`EpisodeArchive`, `MetadataIndex`) | Tracks causal Welford statistics across vital/emotional deltas and persists validated `EpisodicEvent` records (`episode.json`) indexed by `memory_index.json` and `manifest.json`.

 |

---

## 2. Per-Tick Data Flow

During each simulation step (`Agent.tick()`), execution follows a strict causal order so live execution and offline `memory_replay` remain 100% deterministic:

```
SensorPacket + Body + Emotions + Cognitive Context (Goal, ADSE Skill, Target)
       │
       ▼
[1] SpatialMemory.update(sensors)
       │  ├─► Integrates odometry (pos, vel, heading)
       │  ├─► Updates landmark positions (EMA alpha = 0.05)
       │  └─► Deposits food/hazard stimuli into spatial grid & decays cells
       ▼
[2] TemporalBuffer.capture(...) ──► TickSnapshot ──► AnnotationQueue
       │
       ▼
[3] FrameAnnotator.annotate(prev_snapshot, curr_snapshot, episodic.stats)
       │  ├─► FrameRules: discrete tags (entered_hazard, damage_taken, food_eaten...)
       │  ├─► FrameChanges: continuous masks & categorical shifts (goal/skill/target)
       │  └─► FrameMetrics: Z-score prediction_error, importance, attention_score, novelty
       ▼
[4] EpisodicMemory.update_stats(deltas)  [Causal Welford update AFTER annotation]
       │
       ▼
[5] EpisodeCandidateScorer.process(frame)
       │  └─► Updates rolling_score = (rolling_score * 0.85) + frame_score
       │      If rolling_score > 0.8 and cooldown (> 300 ticks) met:
       │         ──► Enqueues EpisodeCandidate into EventDelayQueue (delay = 180 ticks)
       ▼
[6] EventDelayQueue.get_ready(current_tick)
       │  └─► Once 180 ticks have elapsed since candidate trigger:
       │         ──► EpisodePipeline.process_candidate(candidate_tick)
       │               ├─► Slices [-600, +180] tick window from TemporalBuffer
       │               ├─► BoundaryDetector (Rules -> Score -> Validator)
       │               ├─► EpisodeBuilder (Asymmetric Window -> Keyframes -> Signature)
       │               ├─► EpisodeQualityEvaluator (Coherence, Coverage, Redundancy, Novelty)
       │               └─► Deduplicates by peak_tick & encodes to EpisodeArchive

```

---

## 3. Core Algorithms & Techniques

### A. Causal Welford Statistical Surprise (`RunningStats` & `FrameMetrics`)

To distinguish genuine anomalies from routine physiological drift without storing raw history, `EpisodicMemory` maintains online Welford trackers (`n`, `mean`, `M2`) across five delta channels: `energy_delta`, `integrity_delta`, `stress_delta`, `fear_delta`, and `drive_delta`.

* **Causality Guarantee:** `FrameAnnotator.annotate()` evaluates the current frame against `episodic.stats` *before* `episodic.update_stats()` incorporates the current tick's deltas, preventing self-contamination of the baseline.


* **Prediction Error:** Once `n >= episodic_min_samples` (default `10`), statistical surprise is computed as the mean absolute Z-score across channels, floored by `min_std` (`0.05`) to avoid division-by-zero spikes during quiet periods:



$$z_k = \frac{\vert{}\Delta_k - \mu_k\vert{}}{\max(\sigma_k, \sigma_{\min})}, \quad \text{prediction\_error} = \frac{1}{\vert{}K\vert{}}\sum_{k \in K} z_k$$


* **Composite Importance:** Combines statistical surprise (`0.4`), emotional intensity (`0.3 * stress + 0.5 * fear + 0.2 * drive`, weighted `0.3`), attention (`0.1`), and discrete causal boosts (`+0.2` for state shifts, `+0.3` for hazard entry or damage).



### B. Rolling Attention & Retrospective Delay (`EpisodeCandidateScorer` & `EventDelayQueue`)

Single-tick threshold triggers either miss slow-building crises or fire repeatedly during noisy oscillations. Project-BIOS solves this with a two-stage attention mechanism:

1. **Exponential Rolling Attention:** `EpisodeCandidateScorer` computes an instantaneous `frame_score` from continuous metrics, event tags (`damage_taken: 0.50`, `food_eaten: 0.40`, `entered_hazard: 0.35`), and transition flags. To suppress routine goal/skill churn, isolated transition flags without corroborating vital/environmental consequences are multiplied by `0.05`. The score accumulates via:



$$S_{\text{rolling}}(t) = 0.85 \cdot S_{\text{rolling}}(t-1) + S_{\text{frame}}(t)$$


2. **Retrospective Delay Queue:** Crossing `rolling_score > 0.8` (subject to a 300-tick pending spacing guard) schedules an `EpisodeCandidate` in `EventDelayQueue` with `delay_ticks = 180`. Waiting 3 seconds ensures the `TemporalBuffer` holds both the pre-event buildup (`-600` ticks) and the post-event resolution (`+180` ticks) before segmentation runs.



### C. Three-Stage Boundary Detection (`BoundaryDetector`)

When a candidate matures, `BoundaryDetector` scans the `[-600, +180]` frame window through three modules:

1. **`BoundaryRules`:** Evaluates consecutive frames for start triggers (`goal_change`, `hazard_entry`, `interaction_start`, `target_acquired`, `emotion_spike`, `novel_item_detected`, `high_importance_spike`) and end triggers (`goal_resolution`, `hazard_exit`, `emotion_stabilization`, `activity_completion`, `target_loss`, `attention_drop`).


2. **`BoundaryScore`:** Blends discrete rule activations (`rule_weight = 0.6`) with continuous metric shifts (`metric_weight = 0.4`) over a 5-frame local window. Transition rules require multi-frame experiential consequences (`_has_experiential_consequences`) to filter out empty state flips.


3. **`BoundaryValidator`:** Filters candidates (`min_start_confidence = 0.61`, `min_end_confidence = 0.54`), pairs each start with the strongest valid end before the next start (or falls back to `window_fallback_end`), and enforces temporal hygiene: dropping intervals shorter than `min_duration = 15` ticks, merging intervals with `> 40%` overlap, and enforcing `min_separation = 30` ticks.



### D. Asymmetric Windowing & Canonical Compression (`EpisodeBuilder`)

`EpisodeBuilder` transforms validated `BoundaryInterval` segments into compact `EpisodicEvent` objects:

* **Asymmetric Window Extraction (`WindowExtractor`):** Walks backward from `start_tick` (up to the previous episode's `end_tick` or a minimum runway of `max(25, 0.5 * (peak_tick - start_tick))` ticks) while stress, fear, prediction error, or attention remain elevated, capturing the causal lead-up. Conversely, it trims trailing idle frames after `peak_tick` where `attention_score < 0.2` and `importance < 0.3`.


* **Sparse Keyframe Pruning (`KeyframeExtractor`):** Retains high-salience `SparseFrame` anchors (kinematics, vitals, emotions, significance, and `SpatialContextReference` pointers) rather than raw 60 Hz tick streams.


* **Canonical Behavioral Signature (`SignatureBuilder`):** Distills the episode into an immutable `EpisodeSignature` containing `dominant_goal`, `dominant_skill`, `dominant_target`, `semantic_event_type`, compressed `MacroTransition` milestones, `OutcomeStatus`, `StateSummary` bounds, `nearest_landmark_id`, and `environmental_exposure_flags`.



### E. Quality Gating & Zero-Load Retrieval (`EpisodeQualityEvaluator` & `MemorySystem`)

* **Quality Filtering:** Before persistence, `EpisodeQualityEvaluator` scores each episode across `coherence` (penalizing goal/skill ping-pong oscillations), `coverage` (penalizing truncated durations), `redundancy` (penalizing overlap with neighboring episodes), `novelty`, and `recall_usefulness`. Episodes failing `coherence >= 0.3`, `coverage >= 0.4`, or `overall_quality >= 0.25` are discarded.


* **Indexed Retrieval:** Accepted episodes are deduplicated by `peak_tick` and written to `episodes/episodeXXXXXX/episode.json`, while lightweight metadata is appended to `memory_index.json`. `MemorySystem` supports zero-load metadata filtering (`recall_recent`, `recall_by_type`, `recall_significant`, `last_danger_event`) as well as signature- and spatial-indexed queries (`recall_near`, `recall_near_landmark`, `recall_by_behavior`, `recall_by_outcome`, `nearby_danger_memories`, `recall_by_environmental_flag`).



---

## 4. Persistence & Deterministic Replay Contract

* **Live Session (`bridge.py`):** On startup, `initialize_run_state(continuation=...)` either resets state or reloads `spatial_memory_state.json` and `episodes/`. Inside `Agent.tick()`, `memory.update()` executes *before* `BodyStateTracker.update()`, meaning tick $t$'s memory snapshot observes tick $t-1$'s body energy/integrity alongside tick $t$'s updated emotions and cognitive context (`active_goal`, `adse.active_skill_name`, `spatial_target`).


* **Offline Replay (`tools/memory_replay/`):** Reconstructs `SensorPacket`, vitals, and cognitive context from `replay.jsonl` and `telemetry.jsonl` using `--body-alignment lag1` so `Body` vitals advance after `MemorySystem.update()` on every tick—guaranteeing bit-for-bit identical Welford statistics, boundary intervals, and encoded episode archives.