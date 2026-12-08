import math
import pytest
from core.memory.memory_system import MemorySystem
from core.memory.spatial_memory.core import SpatialMemory
from core.memory.episodic import EpisodicMemory, RunningStats
from core.memory.frame.frame_annotator import FrameAnnotator
from core.memory.frame.frame_metrics import FrameMetrics
from core.memory.schemas import TickSnapshot
from core.vector import Vector2
from infra.config_loader import load_config
from infra.data_models import SensorPacket, SensedObject


def make_snapshot(**kwargs) -> TickSnapshot:
    defaults = dict(
        tick=0,
        pos_x=0.0,
        pos_y=0.0,
        vel_x=0.0,
        vel_y=0.0,
        heading=0.0,
        energy=100.0,
        integrity=100.0,
        stress=0.0,
        fear=0.0,
        drive=0.0,
    )
    defaults.update(kwargs)
    return TickSnapshot(**defaults)


def test_odometry_updates_position():
    mem = SpatialMemory(load_config().memory)
    sensors = SensorPacket(accel=Vector2(10.0, 0.0), delta=1.0)

    mem.update(sensors)
    assert mem.internal_pos.x > 0.0


def test_hazard_memory_recorded():
    mem = SpatialMemory(load_config().memory)
    sensors = SensorPacket(hazard_stim=1.0)

    mem.update(sensors)
    assert len(mem._grid) > 0


def test_landmark_registration():
    mem = SpatialMemory(load_config().memory)
    sensors = SensorPacket(
        sensed_objects=[SensedObject(id=42, type="landmark", dist=100.0, angle=0.0)]
    )

    mem.update(sensors)
    assert 42 in mem.landmarks


def test_running_stats_mean_and_variance():
    stats = RunningStats()
    for value in [1.0, 2.0, 3.0, 4.0]:
        stats.update(value)

    assert stats.n == 4
    assert stats.mean == 2.5
    assert math.isclose(stats.variance, 1.6666666666)


def test_running_stats_empty():
    stats = RunningStats()
    assert stats.mean == 0.0
    assert stats.variance == 0.0
    assert stats.std == 0.0


def test_frame_annotator_computes_deltas():
    annotator = FrameAnnotator(config=load_config().memory)
    a = make_snapshot(energy=100.0, integrity=90.0, stress=0.2, fear=0.3, drive=0.4)
    b = make_snapshot(energy=90.0, integrity=80.0, stress=0.5, fear=0.1, drive=0.9)

    d = annotator._compute_deltas(a, b)
    assert d["energy_delta"] == pytest.approx(-10.0)
    assert d["integrity_delta"] == pytest.approx(-10.0)
    assert d["stress_delta"] == pytest.approx(0.3)
    assert d["fear_delta"] == pytest.approx(-0.2)
    assert d["drive_delta"] == pytest.approx(0.5)


def test_damage_spike_category():
    annotator = FrameAnnotator(config=load_config().memory)
    snap = make_snapshot()
    deltas = {
        "energy_delta": 0.0,
        "integrity_delta": -999.0,
        "stress_delta": 0.0,
        "fear_delta": 0.0,
        "drive_delta": 0.0,
    }
    assert annotator.categorize_legacy_event(deltas, snap) == "damage_spike"


def test_food_recovery_category():
    annotator = FrameAnnotator(config=load_config().memory)
    snap = make_snapshot()
    deltas = {
        "energy_delta": 999.0,
        "integrity_delta": 0.0,
        "stress_delta": 0.0,
        "fear_delta": 0.0,
        "drive_delta": 0.0,
    }
    assert annotator.categorize_legacy_event(deltas, snap) == "food_recovery"


def test_hazard_category():
    annotator = FrameAnnotator(config=load_config().memory)
    snap = make_snapshot(hazard_stim=1.0)
    deltas = {
        "energy_delta": 0.0,
        "integrity_delta": 0.0,
        "stress_delta": 0.0,
        "fear_delta": 0.0,
        "drive_delta": 0.0,
    }
    assert annotator.categorize_legacy_event(deltas, snap) == "hazard_encounter"


def test_prediction_error_zero_before_minimum_samples(tmp_path):
    cfg = load_config().memory
    mem = EpisodicMemory(cfg)
    mem.initialize_run_state(continuation=False, episodes_dir=tmp_path / "episodes")
    metrics_engine = FrameMetrics()

    a = make_snapshot(tick=1, energy=100.0)
    b = make_snapshot(tick=2, energy=0.0)
    deltas = {"energy_delta": -100.0, "integrity_delta": 0.0, "stress_delta": 0.0, "fear_delta": 0.0, "drive_delta": 0.0}

    result = metrics_engine.compute(a, b, deltas, set(), {}, mem.stats, config=cfg)
    assert result["prediction_error"] == 0.0


def test_prediction_error_positive_after_training(tmp_path):
    cfg = load_config().memory
    mem = EpisodicMemory(cfg)
    mem.initialize_run_state(continuation=False, episodes_dir=tmp_path / "episodes")
    metrics_engine = FrameMetrics()

    for _ in range(cfg.episodic_min_samples):
        mem.stats["energy_delta"].update(0.0)

    a = make_snapshot(tick=1, energy=100.0)
    b = make_snapshot(tick=2, energy=80.0)
    deltas = {"energy_delta": -20.0, "integrity_delta": 0.0, "stress_delta": 0.0, "fear_delta": 0.0, "drive_delta": 0.0}

    result = metrics_engine.compute(a, b, deltas, set(), {}, mem.stats, config=cfg)
    assert result["prediction_error"] > 0.0


def test_spatial_memory_export_import():
    cfg = load_config().memory
    spatial = SpatialMemory(cfg)
    spatial.internal_pos = Vector2(10.0, 20.0)
    spatial.internal_vel = Vector2(1.0, -2.0)

    exported = spatial.export_state()

    restored = SpatialMemory(cfg)
    restored.import_state(exported)

    assert restored.internal_pos.x == 10.0
    assert restored.internal_pos.y == 20.0
    assert restored.internal_vel.x == 1.0
    assert restored.internal_vel.y == -2.0


def test_memory_system_roundtrip(tmp_path):
    cfg = load_config().memory
    memory = MemorySystem(cfg)
    memory.reset_state(
        storage_path=str(tmp_path / "spatial.json"),
        episodes_dir=tmp_path / "episodes",
    )

    exported = memory.export_state()

    restored = MemorySystem(cfg)
    restored.reset_state(
        storage_path=str(tmp_path / "spatial_restored.json"),
        episodes_dir=tmp_path / "episodes_restored",
    )
    restored.import_state(exported)

    assert restored.export_state()["episodic"]["tick"] == exported["episodic"]["tick"]
    assert restored.export_state()["episodic"]["index"] == exported["episodic"]["index"]