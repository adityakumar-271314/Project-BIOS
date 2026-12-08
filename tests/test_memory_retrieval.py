from core.memory.memory_system import MemorySystem
from core.memory.temporal.temporal_buffer import TemporalBuffer
from core.memory.event_delay import EventDelayQueue
from core.memory.episodic import EpisodicMemory
from core.memory.frame.frame_annotator import FrameAnnotator
from core.memory.episode_builder.builder import EpisodeBuilder
from infra.config_loader import load_config

from tests.test_memory import make_snapshot


def test_annotate_frame_and_update_statistics(tmp_path):
    cfg = load_config().memory
    mem = EpisodicMemory(cfg)
    mem.initialize_run_state(continuation=False, episodes_dir=tmp_path / "episodes")
    annotator = FrameAnnotator(config=cfg)

    a = make_snapshot(tick=1, energy=100.0)
    b = make_snapshot(tick=2, energy=95.0)

    before = mem.stats["energy_delta"].n
    frame = annotator.annotate(prev_snapshot=a, curr_snapshot=b, stats=mem.stats)
    mem.update_stats(
        {
            "energy_delta": frame.energy_delta,
            "integrity_delta": frame.integrity_delta,
            "stress_delta": frame.stress_delta,
            "fear_delta": frame.fear_delta,
            "drive_delta": frame.drive_delta,
        }
    )

    assert mem.stats["energy_delta"].n == before + 1
    assert frame.snapshot.tick == 2
    assert frame.energy_delta == -5.0


def test_delay_queue_waits():
    q = EventDelayQueue(delay_ticks=5)
    q.add_candidate(10)

    assert q.get_ready(14) == []
    assert q.get_ready(15) == [10]


def test_delay_queue_multiple_ready():
    q = EventDelayQueue(delay_ticks=5)
    q.add_candidate(1)
    q.add_candidate(3)
    q.add_candidate(10)

    assert q.get_ready(8) == [1, 3]


def test_context_lookup():
    tb = TemporalBuffer()
    for i in range(10):
        tb.append_snapshot(make_snapshot(tick=i))

    context = tb.get_context(5, 2, 2)
    assert [s.tick for s in context] == [3, 4, 5, 6, 7]


def test_builder_returns_empty_without_frames():
    builder = EpisodeBuilder()
    assert builder.build([]) == []


def test_recall_latest_empty(tmp_path):
    cfg = load_config().memory
    memory = MemorySystem(cfg)
    memory.reset_state(
        storage_path=str(tmp_path / "spatial.json"),
        episodes_dir=tmp_path / "episodes",
    )
    assert memory.recall_latest() is None