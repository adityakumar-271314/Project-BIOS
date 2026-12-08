from pathlib import Path
from types import SimpleNamespace

import pytest

from core.memory.boundary.boundary_detector import BoundaryDetector
from core.memory.boundary.boundary_validator import BoundaryValidator
from core.memory.episode_pipeline import EpisodePipeline
from core.memory.episodic import EpisodicMemory, RunningStats
from core.memory.frame.candidate_scorer import EpisodeCandidateScorer
from core.memory.frame.frame_annotator import FrameAnnotator
from core.memory.schemas import TickSnapshot
from core.memory.temporal.temporal_buffer import TemporalBuffer


def _snap(
    tick: int,
    energy: float = 100.0,
    integrity: float = 100.0,
    stress: float = 0.0,
    fear: float = 0.0,
    drive: float = 0.1,
    hazard_stim: float = 0.0,
    food_stim: float = 0.0,
    goal_name: str | None = "Wander",
    goal_priority: float = 0.1,
    active_skill: str | None = "wander",
    target_id: int | None = None,
) -> TickSnapshot:
    return TickSnapshot(
        tick=tick,
        pos_x=float(tick),
        pos_y=0.0,
        vel_x=1.0,
        vel_y=0.0,
        heading=0.0,
        energy=energy,
        integrity=integrity,
        stress=stress,
        fear=fear,
        drive=drive,
        goal_name=goal_name,
        goal_priority=goal_priority,
        active_skill=active_skill,
        target_id=target_id,
        hazard_stim=hazard_stim,
        food_stim=food_stim,
    )


def test_routine_goal_churn_without_consequences_is_suppressed():
    """Goal/skill switches with zero vital or stimulus changes must not trigger candidate spikes."""
    annotator = FrameAnnotator()
    scorer = EpisodeCandidateScorer()
    stats = {
        k: RunningStats()
        for k in ("energy_delta", "integrity_delta", "stress_delta", "fear_delta", "drive_delta")
    }

    prev = _snap(1, goal_name="Wander", active_skill="wander")
    for t in range(2, 25):
        # Alternate goals every tick with completely flat vitals and zero stimuli
        goal = "SeekFood" if t % 2 == 0 else "Wander"
        skill = "seek_food" if t % 2 == 0 else "wander"
        curr = _snap(t, goal_name=goal, active_skill=skill)

        frame = annotator.annotate(prev_snapshot=prev, curr_snapshot=curr, stats=stats)
        candidate = scorer.process(frame)
        prev = curr

    assert candidate.rolling_score < 1.8


def test_hazard_damage_spike_triggers_candidate_and_boundary():
    """Sustained hazard exposure + integrity drop must produce a valid BoundaryInterval."""
    annotator = FrameAnnotator()
    scorer = EpisodeCandidateScorer()
    detector = BoundaryDetector()

    stats = {
        k: RunningStats()
        for k in ("energy_delta", "integrity_delta", "stress_delta", "fear_delta", "drive_delta")
    }

    frames = []
    prev = _snap(1)
    peak_rolling = 0.0

    for t in range(2, 80):
        if 20 <= t <= 45:
            # Hazard encounter with fear spike and integrity loss
            curr = _snap(
                t,
                integrity=100.0 - (t - 19) * 0.4,
                stress=min(1.0, 0.05 * (t - 19)),
                fear=min(1.0, 0.25 * (t - 19)),
                hazard_stim=0.85,
                goal_name="AvoidHazard",
                goal_priority=0.9,
                active_skill="avoid_hazard",
            )
        else:
            # Calm recovery after tick 45
            curr = _snap(
                t,
                integrity=89.6,
                stress=0.05,
                fear=0.05,
                hazard_stim=0.0,
                goal_name="Wander",
                goal_priority=0.1,
                active_skill="wander",
            )

        frame = annotator.annotate(prev_snapshot=prev, curr_snapshot=curr, stats=stats)
        for key in stats:
            stats[key].update(getattr(frame, key))

        cand = scorer.process(frame)
        peak_rolling = max(peak_rolling, cand.rolling_score)
        frames.append(frame)
        prev = curr

    assert peak_rolling > 0.8

    boundaries = detector.detect_boundaries(frames)
    assert len(boundaries) >= 1
    assert boundaries[0].duration >= detector.validator.min_duration
    assert 18 <= boundaries[0].start_tick <= 50


def test_boundary_validator_enforces_min_duration_and_separation():
    """Short intervals (< min_duration) and closely spaced starts (< min_separation) must be pruned."""
    validator = BoundaryValidator(
        min_duration=15,
        min_separation=30,
        min_start_confidence=0.5,
        min_end_confidence=0.4,
    )

    starts = [
        {"tick": 10, "confidence": 0.8, "reasons": ["hazard_entry"]},
        {"tick": 15, "confidence": 0.6, "reasons": ["emotion_spike"]},  # Too short (15 -> 20)
        {"tick": 25, "confidence": 0.9, "reasons": ["hazard_entry"]},  # < 30 ticks from tick 10
        {"tick": 70, "confidence": 0.85, "reasons": ["novel_item_detected"]},
    ]
    ends = [
        {"tick": 20, "confidence": 0.7, "reasons": ["hazard_exit"]},
        {"tick": 50, "confidence": 0.75, "reasons": ["hazard_exit"]},
        {"tick": 95, "confidence": 0.8, "reasons": ["goal_resolution"]},
    ]

    intervals = validator.filter_and_pair(starts, ends, max_tick=100)
    assert len(intervals) == 2
    assert intervals[0].start_tick == 25
    assert intervals[0].end_tick == 50
    assert intervals[1].start_tick == 70
    assert intervals[1].end_tick == 95


def test_episode_pipeline_builds_quality_filtered_event(tmp_path: Path):
    """EpisodePipeline should reconstruct a complete EpisodicEvent with signature and quality from TemporalBuffer."""
    cfg = SimpleNamespace(episode_root=str(tmp_path / "episodes"))
    episodic = EpisodicMemory(cfg)
    buf = TemporalBuffer(seconds=15, fps=60)
    annotator = FrameAnnotator()

    prev = _snap(1)
    for t in range(2, 100):
        if 30 <= t <= 55:
            curr = _snap(
                t,
                integrity=100.0 - (t - 29) * 0.5,
                fear=0.85,
                stress=0.6,
                hazard_stim=0.9,
                goal_name="AvoidHazard",
                goal_priority=0.95,
                active_skill="avoid_hazard",
            )
        else:
            curr = _snap(t, integrity=87.0, fear=0.05, stress=0.05, hazard_stim=0.0)

        buf.append_snapshot(curr)
        frame = annotator.annotate(prev_snapshot=prev, curr_snapshot=curr, stats=episodic.stats)
        for key in episodic.stats:
            episodic.stats[key].update(getattr(frame, key))
        buf.append_frame(frame)
        prev = curr

    pipeline = EpisodePipeline(episodic_memory=episodic, temporal_buffer=buf)
    result = pipeline.process_candidate(candidate_tick=42)

    events = result["events"]
    assert len(events) >= 1
    ev = events[0]
    assert ev.start_tick <= ev.peak_tick <= ev.end_tick
    assert ev.quality is not None
    assert ev.quality.overall_quality >= 0.25
    assert ev.signature.dominant_goal == "Wander" or ev.signature.dominant_goal == "AvoidHazard"