import pytest
from core.memory.schemas import (
    EpisodicEvent,
    EpisodeSignature,
    EpisodeQuality,
    MacroTransition,
    OutcomeStatus,
    SparseFrame,
    StateSummary,
)
from core.memory.quality.episode_quality import EpisodeQualityEvaluator
from core.memory.quality.coherence import CoherenceEvaluator
from core.memory.quality.coverage import CoverageEvaluator
from core.memory.quality.redundancy import RedundancyEvaluator


def _create_mock_event(
    start_tick: int = 10,
    end_tick: int = 100,
    dominant_goal: str | None = "explore",
    dominant_skill: str | None = "wander",
    macro_transitions: tuple[MacroTransition, ...] = (),
    keyframe_ticks: tuple[int, ...] = (10, 50, 100),
    outcome_status: OutcomeStatus = OutcomeStatus.COMPLETED,
    notes: str | None = None,
) -> EpisodicEvent:
    keyframes = [
        SparseFrame(
            tick=t,
            pos_x=float(t),
            pos_y=0.0,
            vel_x=1.0,
            vel_y=0.0,
            heading=0.0,
            energy=100.0,
            integrity=100.0,
            stress=0.0,
            fear=0.0,
            drive=0.0,
            significance=0.8,
        )
        for t in keyframe_ticks
    ]

    summary = StateSummary(initial=100.0, final=90.0, min_val=80.0, max_val=100.0)

    sig = EpisodeSignature(
        dominant_goal=dominant_goal,
        dominant_skill=dominant_skill,
        macro_transitions=macro_transitions,
        outcome_status=outcome_status,
        net_resource_deltas={"energy": -10.0, "integrity": 0.0},
        resource_summaries={"energy": summary, "integrity": summary},
        emotion_summaries={"fear": summary, "stress": summary, "drive": summary},
        duration_ticks=end_tick - start_tick + 1,
    )

    return EpisodicEvent(
        start_tick=start_tick,
        peak_tick=(start_tick + end_tick) // 2,
        end_tick=end_tick,
        event_type="test_event",
        peak_significance=0.8,
        start_x=float(start_tick),
        start_y=0.0,
        peak_x=float((start_tick + end_tick) // 2),
        peak_y=0.0,
        end_x=float(end_tick),
        end_y=0.0,
        key_frames=keyframes,
        signature=sig,
        notes=notes,
    )


def test_coherence_evaluator_oscillation():
    """Verify state ping-pong oscillations are penalized in coherence."""
    evaluator = CoherenceEvaluator()

    oscillating_trans = (
        MacroTransition(from_state="A", to_state="B", transition_type="goal"),
        MacroTransition(from_state="B", to_state="A", transition_type="goal"),
        MacroTransition(from_state="A", to_state="B", transition_type="goal"),
        MacroTransition(from_state="B", to_state="A", transition_type="goal"),
    )

    event = _create_mock_event(
        start_tick=1, end_tick=100, macro_transitions=oscillating_trans
    )
    score, reasons = evaluator.evaluate(event)

    assert score < 0.7
    assert any("oscillation" in r for r in reasons)


def test_coverage_evaluator_short_duration():
    """Verify short/truncated episodes receive coverage penalties."""
    evaluator = CoverageEvaluator()
    short_event = _create_mock_event(
        start_tick=1, end_tick=3, keyframe_ticks=(1,), notes="truncated episode"
    )
    score, reasons = evaluator.evaluate(short_event)

    assert score < 0.8
    assert len(reasons) > 0


def test_redundancy_evaluator_duplicates():
    """Verify near-identical overlapping episodes trigger high redundancy."""
    evaluator = RedundancyEvaluator()
    ev1 = _create_mock_event(start_tick=10, end_tick=100)
    ev2 = _create_mock_event(start_tick=12, end_tick=102)

    score, reasons = evaluator.evaluate(ev1, neighbors=[ev2])

    assert score > 0.7
    assert len(reasons) > 0


def test_quality_orchestrator_end_to_end():
    """Verify EpisodeQualityEvaluator produces valid EpisodeQuality scores."""
    orchestrator = EpisodeQualityEvaluator()
    ev1 = _create_mock_event(start_tick=10, end_tick=100)
    ev2 = _create_mock_event(start_tick=150, end_tick=250, dominant_goal="SeekFood")

    for ev in (ev1, ev2):
        quality, reasons = orchestrator.evaluate_episode(ev, neighbors=[ev1, ev2])
        ev.quality = quality
        assert isinstance(ev.quality, EpisodeQuality)
        assert 0.0 <= ev.quality.overall_quality <= 1.0
        assert isinstance(reasons, list)


def test_quality_serialization_roundtrip():
    """Verify EpisodicEvent to_dict/from_dict preserves quality metrics."""
    orchestrator = EpisodeQualityEvaluator()
    event = _create_mock_event()
    quality, _ = orchestrator.evaluate_episode(event)
    event.quality = quality

    serialized = event.to_dict()
    reconstructed = EpisodicEvent.from_dict(serialized)

    assert reconstructed.quality is not None
    assert reconstructed.quality.overall_quality == pytest.approx(
        event.quality.overall_quality
    )
    assert reconstructed.quality.coherence == pytest.approx(event.quality.coherence)
    assert reconstructed.quality.coverage == pytest.approx(event.quality.coverage)