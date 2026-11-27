from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from unittest.mock import patch

from blazon.map_loader import load_map
from blazon.observation import (
    ObservationError,
    ObservationSession,
    SessionMetadata,
    delete_session,
    list_sessions,
)
from blazon.rawdraws import (
    RawDrawPolicy,
    RawDrawStore,
    RefractoryFilter,
    _unlink_inactive_segment,
    iter_raw_events,
    list_raw_sessions,
    read_raw_session,
)
from blazon.reader import Reader
from blazon.runtime import RuntimeCoordinator, _build_raw_filter, _finite_float
from blazon.speaker import LogBackend, SpeakerServer


ROOT = Path(__file__).resolve().parents[1]
MAP_PATH = ROOT / "blazon" / "maps" / "world-of-xeen" / "character-info.json"

CLOCK = lambda: datetime(2026, 1, 1, tzinfo=UTC)  # noqa: E731


def tiny_policy(**overrides) -> RawDrawPolicy:
    defaults = dict(
        segment_bytes=2048,
        max_total_bytes=1024 * 1024,
        max_event_bytes=1024,
        queue_size=64,
    )
    defaults.update(overrides)
    return RawDrawPolicy(**defaults)


def draw(text: str) -> dict:
    return {"type": "raw_draw", "mode": 1, "window": 3, "text": text}


class RawDrawStoreTests(unittest.TestCase):
    def test_segments_rotate_and_read_back_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RawDrawStore(
                Path(directory), "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            for index in range(30):
                store(draw(f"line {index:03d} " + "x" * 120))
            store.close()

            sessions = list_raw_sessions(Path(directory))
            self.assertEqual(len(sessions), 1)
            snapshots = read_raw_session(sessions[0])
            self.assertGreater(len(snapshots), 1)
            events = list(iter_raw_events(sessions[0]))
            for snapshot in snapshots:
                self.assertIsNone(snapshot.corruption)
                self.assertEqual(snapshot.events[0]["type"], "raw_segment_start")
            draws = [event for event in events if event["type"] == "raw_draw"]
            self.assertEqual(len(draws), 30)
            self.assertEqual(
                [event["text"][:8] for event in draws],
                [f"line {index:03d}" for index in range(30)],
            )
            sequences = [event["raw_sequence"] for event in draws]
            self.assertEqual(sequences, sorted(sequences))
            self.assertEqual(events[-1]["type"], "raw_session_end")

    def test_budget_deletes_oldest_segments_across_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = RawDrawStore(
                root, "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            for index in range(30):
                old(draw(f"old {index:03d} " + "x" * 120))
            old.close()
            old_dir = list_raw_sessions(root)[0]
            old_segments = len(read_raw_session(old_dir))
            self.assertGreater(old_segments, 1)

            new = RawDrawStore(
                root, "session:20260101T000100.000000Z:bbb",
                tiny_policy(max_total_bytes=4096), clock=CLOCK,
            )
            for index in range(30):
                new(draw(f"new {index:03d} " + "x" * 120))
            new.close()

            remaining_old = read_raw_session(old_dir)
            self.assertLess(len(remaining_old), old_segments)
            new_dir = [
                path for path in list_raw_sessions(root) if path != old_dir
            ][0]
            new_events = list(iter_raw_events(new_dir))
            self.assertTrue(
                any(event["type"] == "raw_draw" for event in new_events)
            )

    def test_budget_never_deletes_the_active_segment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RawDrawStore(
                Path(directory), "session:20260101T000000.000000Z:aaa",
                tiny_policy(max_total_bytes=2048), clock=CLOCK,
            )
            for index in range(60):
                store(draw(f"line {index:03d} " + "x" * 120))
            store(draw("after pressure"))
            store.close()
            events = list(iter_raw_events(list_raw_sessions(Path(directory))[0]))
            self.assertEqual(
                [event["type"] for event in events[-2:]],
                ["raw_draw", "raw_session_end"],
            )
            self.assertEqual(events[-2]["text"], "after pressure")

    def test_oversized_event_becomes_dropped_marker(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RawDrawStore(
                Path(directory), "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            store(draw("x" * 1500))
            store(draw("small survivor"))
            store.close()
            events = list(iter_raw_events(list_raw_sessions(Path(directory))[0]))
            kinds = [event["type"] for event in events]
            self.assertIn("raw_dropped", kinds)
            dropped = next(e for e in events if e["type"] == "raw_dropped")
            self.assertEqual(dropped["dropped_type"], "raw_draw")
            self.assertEqual(
                [e["text"] for e in events if e["type"] == "raw_draw"],
                ["small survivor"],
            )

    def test_corrupt_tail_returns_valid_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RawDrawStore(
                Path(directory), "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            store(draw("kept"))
            store.close()
            session_dir = list_raw_sessions(Path(directory))[0]
            segment = sorted(session_dir.glob("segment-*.jsonl"))[0]
            with segment.open("ab") as handle:
                handle.write(b'{"type": "raw_draw", "text": "torn')
            snapshots = read_raw_session(session_dir)
            self.assertEqual(snapshots[0].corruption, "truncated JSON line")
            self.assertEqual(
                [e["text"] for e in snapshots[0].events if e["type"] == "raw_draw"],
                ["kept"],
            )

    def test_missing_end_marker_is_visible(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RawDrawStore(
                Path(directory), "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            store(draw("unfinished"))
            # No close: simulate a crash by dropping the store reference.
            os.close(store._segment_fd)
            store._segment_fd = None
            store._closed = True
            os.close(store._dir_fd)
            events = list(iter_raw_events(list_raw_sessions(Path(directory))[0]))
            self.assertNotIn(
                "raw_session_end", [event["type"] for event in events]
            )


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class RefractoryFilterTests(unittest.TestCase):
    def test_first_sighting_admits_and_churn_suppresses(self) -> None:
        clock = FakeClock()
        f = RefractoryFilter(2.0, clock=clock)
        self.assertEqual(f.admit("Control Panel"), (True, 0))
        for _ in range(5):
            clock.now += 0.02
            admitted, _ = f.admit("Control Panel")
            self.assertFalse(admitted)

    def test_persistent_text_heartbeats_instead_of_going_silent(self) -> None:
        clock = FakeClock()
        f = RefractoryFilter(2.0, clock=clock)
        admissions = 0
        for _ in range(500):
            clock.now += 0.02
            admitted, suppressed = f.admit("Control Panel")
            if admitted:
                admissions += 1
        # 10 seconds of 50 Hz repaint: about one admission per 2 seconds.
        self.assertEqual(admissions, 5)
        self.assertGreater(suppressed, 50)

    def test_suppression_is_anchored_to_admission_not_sighting(self) -> None:
        clock = FakeClock()
        f = RefractoryFilter(2.0, clock=clock)
        f.admit("sign")
        clock.now = 1.5
        self.assertFalse(f.admit("sign")[0])
        clock.now = 3.0
        # 3.0 - 0.0 >= 2 even though only 1.5s since the last sighting;
        # a sighting-anchored filter would suppress here forever.
        admitted, suppressed = f.admit("sign")
        self.assertTrue(admitted)
        self.assertEqual(suppressed, 1)

    def test_revisit_after_absence_admits_with_zero_suppressed(self) -> None:
        clock = FakeClock()
        f = RefractoryFilter(2.0, clock=clock)
        f.admit("Lady Geraldine's Tavern")
        clock.now = 120.0
        self.assertEqual(f.admit("Lady Geraldine's Tavern"), (True, 0))

    def test_distinct_texts_are_independent(self) -> None:
        clock = FakeClock()
        f = RefractoryFilter(2.0, clock=clock)
        self.assertTrue(f.admit("a")[0])
        self.assertTrue(f.admit("b")[0])
        self.assertTrue(f.admit("c")[0])

    def test_cycle_of_any_length_collapses(self) -> None:
        clock = FakeClock()
        f = RefractoryFilter(2.0, clock=clock)
        cycle = [f"line {i}" for i in range(10)]
        admissions = 0
        for _ in range(50):
            for s in cycle:
                clock.now += 0.002
                if f.admit(s)[0]:
                    admissions += 1
        self.assertEqual(admissions, 10)

    def test_zero_refractory_admits_everything(self) -> None:
        clock = FakeClock()
        f = RefractoryFilter(0.0, clock=clock)
        for _ in range(4):
            self.assertTrue(f.admit("same")[0])

    def test_eviction_resets_the_suppressed_counter(self) -> None:
        clock = FakeClock()
        f = RefractoryFilter(2.0, evict_seconds=10.0, sweep_size=1, clock=clock)
        f.admit("old")
        clock.now = 1.0
        f.admit("old")  # suppressed once
        clock.now = 100.0
        f.admit("fresh")
        f.admit("other")  # triggers sweep past sweep_size
        admitted, suppressed = f.admit("old")
        self.assertTrue(admitted)
        self.assertEqual(suppressed, 0)


    def test_flag_construction_accepts_any_positive_refractory(self) -> None:
        self.assertIsNone(_build_raw_filter(0))
        self.assertIsNone(_build_raw_filter(-5.0))
        self.assertIsNone(_build_raw_filter(float("nan")))
        self.assertEqual(_build_raw_filter(2.0).evict_seconds, 300.0)
        long = _build_raw_filter(301.0)
        self.assertEqual(long.refractory_seconds, 301.0)
        self.assertEqual(long.evict_seconds, 301.0)
        endless = _build_raw_filter(float("inf"))
        self.assertTrue(endless.admit("once")[0])
        self.assertFalse(endless.admit("once")[0])


    def test_flag_type_rejects_non_finite_values_before_startup(self) -> None:
        import argparse
        self.assertEqual(_finite_float("2.0"), 2.0)
        self.assertEqual(_finite_float("0"), 0.0)
        self.assertEqual(_finite_float("-1"), -1.0)
        for bad in ("inf", "-inf", "nan"):
            with self.assertRaises(argparse.ArgumentTypeError):
                _finite_float(bad)

    def test_rejects_invalid_parameters(self) -> None:
        with self.assertRaises(ValueError):
            RefractoryFilter(-1.0)
        with self.assertRaises(ValueError):
            RefractoryFilter(5.0, evict_seconds=2.0)
        with self.assertRaises(ValueError):
            RefractoryFilter(1.0, sweep_size=0)


class RefractoryRuntimeTests(unittest.TestCase):
    def test_churn_is_filtered_and_admissions_carry_the_count(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            speaker_path = root / "speaker.sock"
            store = RawDrawStore(
                root / "state", "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            clock = FakeClock()
            with SpeakerServer(speaker_path, LogBackend()):
                coordinator = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)),
                    speaker_path,
                    raw_sink=store.sink(),
                    raw_filter=RefractoryFilter(2.0, clock=clock),
                )
                try:
                    for _ in range(10):
                        clock.now += 0.02
                        coordinator.handle(
                            {"type": "raw_draw", "window": 23, "text": "churn"}
                        )
                    clock.now += 5.0
                    coordinator.handle(
                        {"type": "raw_draw", "window": 23, "text": "churn"}
                    )
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "read_collection",
                            "input_id": "input:1",
                            "source_run": "run-1",
                        }
                    )
                finally:
                    coordinator.close()
            events = list(
                iter_raw_events(list_raw_sessions(root / "state")[0])
            )
            draws = [e for e in events if e["type"] == "raw_draw"]
            self.assertEqual(len(draws), 2)
            self.assertNotIn("sightings_suppressed", draws[0])
            self.assertEqual(draws[1]["sightings_suppressed"], 9)
            self.assertIn(
                "ask_marker", [e["type"] for e in events],
                "asks must never be suppressed by the novelty filter",
            )


class RawDrawHardeningTests(unittest.TestCase):
    def test_budget_sweep_skips_other_live_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            live = RawDrawStore(
                root, "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            live(draw("live evidence"))

            pressure = RawDrawStore(
                root, "session:20260101T000100.000000Z:bbb",
                tiny_policy(max_total_bytes=4096), clock=CLOCK,
            )
            for index in range(60):
                pressure(draw(f"pressure {index:03d} " + "x" * 120))
            pressure.close()

            live(draw("still writing"))
            live.close()
            live_dir = list_raw_sessions(root)[0]
            self.assertIn("aaa", live_dir.name)
            events = list(iter_raw_events(live_dir))
            self.assertEqual(
                [e["text"] for e in events if e["type"] == "raw_draw"],
                ["live evidence", "still writing"],
            )
            self.assertEqual(events[-1]["status"], "clean")

    def test_vanished_segment_counts_as_freed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "segment-000001.jsonl"
            self.assertTrue(_unlink_inactive_segment(missing))

    def test_failed_store_marks_the_end_record_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = RawDrawStore(
                root, "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            store(draw("before failure"))
            good_fd = store._segment_fd
            session_dir = list_raw_sessions(root)[0]
            segment = sorted(session_dir.glob("segment-*.jsonl"))[0]
            bad_fd = os.open(segment, os.O_RDONLY)
            store._segment_fd = bad_fd
            with self.assertRaises(OSError):
                store(draw("lost"))
            os.close(bad_fd)
            store._segment_fd = good_fd
            store.close()
            events = list(iter_raw_events(session_dir))
            end = events[-1]
            self.assertEqual(end["type"], "raw_session_end")
            self.assertEqual(end["status"], "incomplete")
            self.assertTrue(end["reason"])

    def test_sink_overflow_marks_the_end_record_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = RawDrawStore(
                root, "session:20260101T000000.000000Z:aaa",
                tiny_policy(queue_size=2), clock=CLOCK,
            )
            sink = store.sink()
            # Stall the consumer on the store lock so the queue must fill.
            with store._lock:
                for index in range(8):
                    sink.offer(draw(f"burst {index}"))
            sink.flush(2.0)
            self.assertFalse(sink.healthy)
            sink.close(2.0)
            events = list(iter_raw_events(list_raw_sessions(root)[0]))
            end = events[-1]
            self.assertEqual(end["type"], "raw_session_end")
            self.assertEqual(end["status"], "incomplete")
            self.assertIn("queue is full", end["reason"])

    def test_constructor_failure_leaks_no_fd_and_no_segment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before = len(os.listdir("/proc/self/fd"))
            with patch("blazon.rawdraws.os.fsync", side_effect=OSError("io")):
                with self.assertRaises(OSError):
                    RawDrawStore(
                        root, "session:20260101T000000.000000Z:aaa",
                        tiny_policy(), clock=CLOCK,
                    )
            after = len(os.listdir("/proc/self/fd"))
            self.assertEqual(before, after)
            self.assertEqual(
                list(root.glob("raw/*/segment-*.jsonl")), []
            )

    def test_construction_enforces_the_budget(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = RawDrawStore(
                root, "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            for index in range(30):
                old(draw(f"old {index:03d} " + "x" * 120))
            old.close()
            old_dir = list_raw_sessions(root)[0]
            before = len(read_raw_session(old_dir))
            self.assertGreater(before, 1)

            fresh = RawDrawStore(
                root, "session:20260101T000100.000000Z:bbb",
                tiny_policy(max_total_bytes=2048), clock=CLOCK,
            )
            fresh.close()
            self.assertLess(len(read_raw_session(old_dir)), before)


class RawDrawDeletionTests(unittest.TestCase):
    def test_deleting_a_session_also_trashes_its_raw_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = ObservationSession(
                SessionMetadata(
                    target="scummvm-xeen",
                    game="worldofxeen",
                    build_id="blazon-test-build",
                    source_version="blazon.semantic-pieces/draft-1",
                ),
                root=root,
            )
            store = RawDrawStore(
                root, session.session_id, tiny_policy(), clock=CLOCK
            )
            store(draw("private evidence"))
            store.close()
            session.close()
            self.assertEqual(len(list_raw_sessions(root)), 1)

            delete_session(root, session.session_id)

            self.assertEqual(list_raw_sessions(root), ())
            trashed = list((root / "trash").glob("raw-*.deleted"))
            self.assertEqual(len(trashed), 1)
            self.assertTrue(
                any(trashed[0].glob("segment-*.jsonl")),
                "raw segments should be recoverable from trash",
            )

    def test_corrupt_journal_delete_still_trashes_raw_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = ObservationSession(
                SessionMetadata(
                    target="scummvm-xeen",
                    game="worldofxeen",
                    build_id="blazon-test-build",
                    source_version="blazon.semantic-pieces/draft-1",
                ),
                root=root,
            )
            store = RawDrawStore(
                root, session.session_id, tiny_policy(), clock=CLOCK
            )
            store(draw("private"))
            store.close()
            session.close()
            session.journal_path.write_bytes(b"not json at all\n")

            listed = list_sessions(root)
            self.assertEqual(len(listed), 1)
            self.assertNotEqual(listed[0].session_id, session.session_id)

            delete_session(root, listed[0].session_id)

            self.assertEqual(list_raw_sessions(root), ())
            self.assertFalse(session.journal_path.exists())

    def test_corrupt_journal_delete_by_true_id_removes_both(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = ObservationSession(
                SessionMetadata(
                    target="scummvm-xeen",
                    game="worldofxeen",
                    build_id="blazon-test-build",
                    source_version="blazon.semantic-pieces/draft-1",
                ),
                root=root,
            )
            store = RawDrawStore(
                root, session.session_id, tiny_policy(), clock=CLOCK
            )
            store(draw("private"))
            store.close()
            session.close()
            session.journal_path.write_bytes(b"not json at all\n")

            delete_session(root, session.session_id)

            self.assertFalse(session.journal_path.exists())
            self.assertEqual(list_raw_sessions(root), ())
            self.assertEqual(list_sessions(root), [])

    def test_orphaned_raw_evidence_is_deletable_by_session_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            store = RawDrawStore(
                root, "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            store(draw("orphaned"))
            store.close()

            deleted = delete_session(root, "session:20260101T000000.000000Z:aaa")

            self.assertTrue(deleted.is_dir())
            self.assertEqual(list_raw_sessions(root), ())

    def test_live_raw_evidence_refuses_deletion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            store = RawDrawStore(
                root, "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            store(draw("still live"))
            with self.assertRaisesRegex(ObservationError, "active raw evidence"):
                delete_session(root, "session:20260101T000000.000000Z:aaa")
            store.close()
            delete_session(root, "session:20260101T000000.000000Z:aaa")
            self.assertEqual(list_raw_sessions(root), ())


class RawDrawRuntimeTests(unittest.TestCase):
    def test_raw_draws_and_ask_markers_bypass_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            speaker_path = root / "speaker.sock"
            store = RawDrawStore(
                root / "state", "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            sink = store.sink()
            with SpeakerServer(speaker_path, LogBackend()):
                coordinator = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)),
                    speaker_path,
                    raw_sink=sink,
                )
                try:
                    coordinator.handle(
                        {"type": "raw_draw", "mode": 1, "window": 0, "text": "HP 12"}
                    )
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "read_collection",
                            "input_id": "input:1",
                            "source_run": "run-1",
                        }
                    )
                finally:
                    coordinator.close()
            self.assertEqual(len(coordinator.reader.store._collections), 0)
            events = list(
                iter_raw_events(list_raw_sessions(root / "state")[0])
            )
            kinds = [event["type"] for event in events]
            self.assertIn("raw_draw", kinds)
            self.assertIn("ask_marker", kinds)
            marker = next(e for e in events if e["type"] == "ask_marker")
            self.assertEqual(marker["verb"], "read_collection")
            self.assertEqual(marker["command_id"], "command:input:1")
            raw = next(e for e in events if e["type"] == "raw_draw")
            self.assertEqual(raw["text"], "HP 12")

    def test_shutdown_reports_raw_sink_health_to_the_journal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            speaker_path = root / "speaker.sock"
            collected: list[dict] = []
            observation = ObservationSession(
                SessionMetadata(
                    target="scummvm-xeen",
                    game="worldofxeen",
                    build_id="blazon-test-build",
                    source_version="blazon.semantic-pieces/draft-1",
                ),
                diagnostics=collected.append,
            )
            store = RawDrawStore(
                root / "state", "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            with SpeakerServer(speaker_path, LogBackend()):
                coordinator = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)),
                    speaker_path,
                    observation=observation,
                    raw_sink=store.sink(),
                )
                coordinator.handle({"type": "raw_draw", "text": "seen"})
                coordinator.close()
            statuses = [
                event for event in collected if event["type"] == "raw_draws_status"
            ]
            self.assertEqual(len(statuses), 1)
            self.assertEqual(statuses[0]["status"], "stopped")
            self.assertIsNone(statuses[0]["error"])
            end = list(
                iter_raw_events(list_raw_sessions(root / "state")[0])
            )[-1]
            self.assertEqual(end["type"], "raw_session_end")
            self.assertEqual(end["status"], "clean")

    def test_failed_store_cannot_block_the_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = RawDrawStore(
                root, "session:20260101T000000.000000Z:aaa",
                tiny_policy(), clock=CLOCK,
            )
            sink = store.sink()
            os.close(store._segment_fd)
            store._segment_fd = None
            self.assertTrue(sink.offer(draw("doomed")) or True)
            sink.flush(2.0)
            self.assertFalse(sink.healthy)
            self.assertFalse(sink.offer(draw("after failure")))
            sink.close(2.0)


if __name__ == "__main__":
    unittest.main()
