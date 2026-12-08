import json
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.agent import Agent
from core.memory.temporal.temporal_buffer import TemporalBuffer
from core.vector import Vector2
from infra.config_loader import load_config
from infra.data_models import SensedObject, SensorPacket
from infra.replay import ReplayFrame, ReplayRecorder
from infra.telemetry import TelemetryRecorder, TickTelemetry
from tools.memory_replay.metrics import Warner
from tools.memory_replay.reconstruction import build_memory_system
from tools.memory_replay.runner import run_replay


def _make_sensor_packet(tick: int) -> SensorPacket:
    # Deterministic synthetic stimulus pattern: hazard spike around tick 40, food around tick 120
    hazard = 0.85 if 35 <= tick <= 55 else 0.0
    food = 0.9 if 115 <= tick <= 130 else 0.0
    objects = []
    if hazard > 0:
        objects.append(SensedObject(id=10, type="hazard", dist=12.0, angle=0.1))
    if food > 0:
        objects.append(SensedObject(id=20, type="food", dist=15.0, angle=-0.2))

    return SensorPacket(
        delta=0.016,
        accel=Vector2(0.0, 0.0),
        ray_c=0.4 if hazard > 0 else 1.0,
        ray_l=1.0,
        ray_r=1.0,
        current_rotation=0.05 * (tick % 10),
        is_stuck=False,
        hazard_stim=hazard,
        food_stim=food,
        real_pos_x=float(tick) * 1.5,
        real_pos_y=float(tick) * 0.5,
        collision_normals=[],
        sensed_objects=objects,
        is_real_data=True,
    )


def test_temporal_buffer_normalizes_live_and_replay_context():
    """Live Vector2/skill objects and replay SimpleNamespace/strings must yield identical TickSnapshots."""
    buf = TemporalBuffer(seconds=5, fps=60)
    pkt = _make_sensor_packet(1)
    body = SimpleNamespace(energy=95.0, integrity=100.0)
    emotions = SimpleNamespace(stress=0.1, fear=0.0, drive=0.2)
    spatial = SimpleNamespace(
        position=Vector2(10.0, 20.0),
        velocity=Vector2(1.0, 0.5),
        internal_heading=0.25,
    )

    live_goal = SimpleNamespace(name="SeekFood", priority=0.8)
    live_snap = buf.capture(
        tick=1,
        sensors=pkt,
        body=body,
        emotions=emotions,
        spatial_mem=spatial,
        goal=live_goal,
        active_skill="SeekFood",
        target=Vector2(50.0, 60.0),
    )

    replay_goal = SimpleNamespace(name="SeekFood", priority=0.8)
    replay_target = SimpleNamespace(type=None, id=None, x=50.0, y=60.0)
    replay_snap = buf.capture(
        tick=1,
        sensors=pkt,
        body=body,
        emotions=emotions,
        spatial_mem=spatial,
        goal=replay_goal,
        active_skill="SeekFood",
        target=replay_target,
    )

    assert live_snap == replay_snap


def test_live_and_replay_produce_identical_episodes(tmp_path: Path):
    """End-to-end verification that live Agent.tick() and run_replay() encode identical episodes."""
    live_dir = tmp_path / "live_run"
    live_dir.mkdir()
    live_episodes_dir = live_dir / "episodes"
    replay_path = live_dir / "replay.jsonl"
    telemetry_path = live_dir / "telemetry.jsonl"

    agent = Agent()
    agent.memory.reset_state(
        storage_path=str(live_dir / "spatial_memory_state.json"),
        episodes_dir=str(live_episodes_dir),
    )

    tel_rec = TelemetryRecorder(path=str(telemetry_path))
    rep_rec = ReplayRecorder(path=str(replay_path))

    # Run 400 ticks (> 180-tick EventDelayQueue + 10-sample Welford warmup)
    for t in range(1, 401):
        pkt = _make_sensor_packet(t)
        motor = agent.tick(
            env_damage=pkt.hazard_stim,
            food=pkt.food_stim,
            sensor_data=pkt,
            delta=pkt.delta,
        )

        active_goal = getattr(agent.brain.gsm, "active_goal", None)
        goal_name = active_goal.name if active_goal else None
        goal_priority = getattr(active_goal, "priority", 0.0) if active_goal else 0.0
        active_skill = getattr(agent.brain.adse, "active_skill_name", None)

        target_type = target_id = target_x = target_y = None
        spatial_target = getattr(active_goal, "spatial_target", None)
        if spatial_target is not None:
            target_type = getattr(spatial_target, "target_type", None)
            target_id = getattr(spatial_target, "target_id", None)
            t_vec = getattr(spatial_target, "target_vector", None)
            if t_vec is not None:
                target_x = getattr(t_vec, "x", None)
                target_y = getattr(t_vec, "y", None)

        tel_rec.record(
            TickTelemetry(
                tick=agent.tick_count,
                energy=agent.bst.energy,
                integrity=agent.bst.integrity,
                stress=agent.ehe.stress,
                fear=agent.ehe.fear,
                drive=agent.ehe.drive,
                thrust=motor.thrust,
                steer=motor.steer,
                pos_x=agent.memory.internal_pos.x,
                pos_y=agent.memory.internal_pos.y,
                velocity_x=agent.memory.internal_vel.x,
                velocity_y=agent.memory.internal_vel.y,
                landmark_count=len(agent.memory.landmarks),
                grid_cells=len(agent.memory.spatial_mem._grid),
            )
        )
        rep_rec.record(
            ReplayFrame(
                tick=agent.tick_count,
                sensor_packet=pkt.to_dict(),
                motor_output=motor.to_dict(),
                goal_name=goal_name,
                goal_priority=goal_priority,
                active_skill=active_skill,
                target_type=target_type,
                target_id=target_id,
                target_x=target_x,
                target_y=target_y,
            )
        )

    tel_rec.close()
    rep_rec.close()

    # Now execute offline replay with lag1 body alignment
    replay_dir = tmp_path / "re_run"
    replay_dir.mkdir()
    replay_episodes_dir = replay_dir / "episodes"

    cfg = load_config()
    replay_mem = build_memory_system(cfg.memory)
    replay_mem.reset_state(
        storage_path=str(replay_dir / "spatial_memory_state.json"),
        episodes_dir=str(replay_episodes_dir),
    )

    args = Namespace(
        limit=0,
        max_consecutive_errors=5,
        body_alignment="lag1",
        progress_every=0,
    )
    warner = Warner()
    stats, fidelity = run_replay(
        memory=replay_mem,
        cfg=cfg,
        replay_path=replay_path,
        telemetry_path=telemetry_path,
        args=args,
        warner=warner,
    )

    assert stats.error_frames == 0
    assert fidelity.pos_mismatch == 0

    live_episodes = agent.memory.episodic.archive.index.data["episodes"]
    replay_episodes = replay_mem.episodic.archive.index.data["episodes"]

    assert len(live_episodes) == len(replay_episodes)
    for live_ep, rep_ep in zip(live_episodes, replay_episodes):
        assert live_ep["start_tick"] == rep_ep["start_tick"]
        assert live_ep["peak_tick"] == rep_ep["peak_tick"]
        assert live_ep["end_tick"] == rep_ep["end_tick"]
        assert live_ep["event_type"] == rep_ep["event_type"]
        assert live_ep["peak_significance"] == pytest.approx(rep_ep["peak_significance"], abs=1e-6)