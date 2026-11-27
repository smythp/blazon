from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import blazon.observation as observation_module
from blazon.observation import (
    AsyncSink,
    EventPublisher,
    JournalFollower,
    JournalReader,
    JournalSafetyError,
    JournalWriter,
    ObservationError,
    ObservationPolicy,
    ObservationSession,
    SessionMetadata,
    SinkQueueFull,
    delete_pin,
    delete_session,
    list_pins,
    list_sessions,
    pin_event,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 8, 14, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def metadata() -> SessionMetadata:
    return SessionMetadata(
        target="scummvm-xeen",
        game="worldofxeen",
        build_id="blazon-test-build",
        source_version="blazon.semantic-pieces/draft-1",
    )


class PublisherTests(unittest.TestCase):
    def test_policy_and_session_identity_reject_nonfinite_or_invalid_text(self) -> None:
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    ObservationPolicy(max_age_seconds=value)
        with self.assertRaises(ValueError):
            ObservationPolicy(
                max_age_seconds=timedelta.max.total_seconds(),
            )
        with self.assertRaises(ValueError):
            ObservationPolicy(close_timeout=threading.TIMEOUT_MAX * 2)
        with self.assertRaisesRegex(ValueError, "valid UTF-8"):
            SessionMetadata(
                target="bad-\ud800",
                game="worldofxeen",
                build_id="build",
                source_version="schema",
            )

    def test_events_are_versioned_gap_free_and_hash_chained(self) -> None:
        events: list[dict] = []
        sink = AsyncSink(events.append, name="recording", queue_size=32)
        publisher = EventPublisher(
            metadata(),
            sinks=(sink,),
            session_id="session:test-order",
            clock=FakeClock(),
        )

        publisher.publish({"type": "command_received", "command_id": "command:1"})
        publisher.publish({"type": "command_terminal", "command_id": "command:1"})
        publisher.close()

        self.assertEqual([event["sequence"] for event in events], [1, 2, 3, 4])
        self.assertEqual(events[0]["type"], "session_start")
        self.assertEqual(events[-1]["type"], "session_end")
        self.assertEqual(events[-1]["status"], "clean")
        for previous, current in zip(events, events[1:]):
            self.assertEqual(current["previous_event_hash"], previous["event_hash"])
            self.assertEqual(
                current["event_id"],
                f"session:test-order:event:{current['sequence']}",
            )

    def test_concurrent_publish_has_one_total_order(self) -> None:
        events: list[dict] = []
        sink = AsyncSink(events.append, name="recording", queue_size=128)
        publisher = EventPublisher(
            metadata(), sinks=(sink,), session_id="session:concurrent"
        )
        barrier = threading.Barrier(3)

        def emit(prefix: str) -> None:
            barrier.wait()
            for index in range(20):
                publisher.publish({"type": "probe", "value": f"{prefix}:{index}"})

        threads = [
            threading.Thread(target=emit, args=("reader",)),
            threading.Thread(target=emit, args=("stop",)),
        ]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(2)
        publisher.close()

        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(
            [event["sequence"] for event in events],
            list(range(1, len(events) + 1)),
        )
        for previous, current in zip(events, events[1:]):
            self.assertEqual(current["previous_event_hash"], previous["event_hash"])

    def test_close_is_atomic_and_session_end_is_always_last(self) -> None:
        class PausingPublisher(EventPublisher):
            def __init__(self, *args, **kwargs) -> None:
                self.end_published = threading.Event()
                self.release_close = threading.Event()
                super().__init__(*args, **kwargs)

            def publish(self, message):
                event = super().publish(message)
                if message.get("type") == "session_end":
                    self.end_published.set()
                    self.release_close.wait(1)
                return event

        events: list[dict] = []
        sink = AsyncSink(events.append, name="atomic-close", queue_size=16)
        publisher = PausingPublisher(
            metadata(), sinks=(sink,), session_id="session:atomic-close"
        )
        close_thread = threading.Thread(target=publisher.close)
        close_thread.start()
        self.assertTrue(publisher.end_published.wait(1))

        errors: list[BaseException] = []

        def publish_late() -> None:
            try:
                publisher.publish({"type": "late"})
            except BaseException as error:
                errors.append(error)

        late_thread = threading.Thread(target=publish_late)
        late_thread.start()
        time.sleep(0.01)
        publisher.release_close.set()
        close_thread.join(1)
        late_thread.join(1)

        self.assertFalse(close_thread.is_alive())
        self.assertFalse(late_thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ObservationError)
        self.assertEqual(events[-1]["type"], "session_end")

    def test_slow_sink_never_blocks_the_producer(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def consume(_event: dict) -> None:
            entered.set()
            release.wait(2)

        sink = AsyncSink(consume, name="slow", queue_size=16)
        publisher = EventPublisher(metadata(), sinks=(sink,), session_id="session:slow")
        self.assertTrue(entered.wait(1))

        started = time.monotonic()
        publisher.publish({"type": "probe"})
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 0.1)
        release.set()
        publisher.close()

    def test_exception_and_full_queue_fail_only_the_bad_sink(self) -> None:
        healthy_events: list[dict] = []
        healthy = AsyncSink(healthy_events.append, name="healthy", queue_size=32)
        broken = AsyncSink(
            lambda _event: (_ for _ in ()).throw(OSError("disk failed")),
            name="broken",
            queue_size=8,
        )
        publisher = EventPublisher(
            metadata(),
            sinks=(broken, healthy),
            session_id="session:isolated",
        )
        publisher.publish({"type": "probe"})
        publisher.close()

        self.assertFalse(broken.healthy)
        self.assertIsInstance(broken.error, OSError)
        self.assertEqual(
            [event["type"] for event in healthy_events],
            ["session_start", "probe", "session_end"],
        )

    def test_full_queue_fails_closed_without_blocking_the_publisher(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def consume(_event: dict) -> None:
            entered.set()
            release.wait(2)

        sink = AsyncSink(consume, name="full", queue_size=1)
        publisher = EventPublisher(metadata(), sinks=(sink,), session_id="session:full")
        self.assertTrue(entered.wait(1))
        publisher.publish({"type": "queued"})

        started = time.monotonic()
        publisher.publish({"type": "overflow"})
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 0.1)
        self.assertFalse(sink.healthy)
        self.assertIsInstance(sink.error, SinkQueueFull)
        release.set()
        publisher.close()
        deadline = time.monotonic() + 1
        while not sink.stopped and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertTrue(sink.stopped)

    def test_publisher_rejects_reserved_envelope_fields_without_corrupting_journal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = ObservationSession(
                metadata(),
                root=root,
                policy=ObservationPolicy(
                    max_bytes=64 * 1024,
                    max_event_bytes=16 * 1024,
                ),
            )

            with self.assertRaisesRegex(ObservationError, "reserved fields"):
                session.emit({"type": "probe", "event_hash": "caller-data"})
            session.close()

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(
                [event["type"] for event in snapshot.events],
                ["session_start", "session_end"],
            )

    def test_publisher_rejects_publisher_owned_record_types_without_consuming_sequence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            session = ObservationSession(
                metadata(),
                root=Path(directory) / "observation",
                policy=ObservationPolicy(
                    max_bytes=64 * 1024,
                    max_event_bytes=16 * 1024,
                ),
            )

            for record_type in (
                "session_start",
                "session_end",
                "journal_window",
                "pin_manifest",
            ):
                with self.subTest(record_type=record_type):
                    with self.assertRaisesRegex(ObservationError, "publisher-owned"):
                        session.emit({"type": record_type})
            probe = session.emit({"type": "probe"})
            session.close()

            self.assertEqual(probe["sequence"], 2)
            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(
                [event["type"] for event in snapshot.events],
                ["session_start", "probe", "session_end"],
            )

    def test_failed_serialization_does_not_consume_a_sequence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            session = ObservationSession(
                metadata(),
                root=Path(directory) / "observation",
                policy=ObservationPolicy(
                    max_bytes=64 * 1024,
                    max_event_bytes=16 * 1024,
                ),
            )

            with self.assertRaises((UnicodeEncodeError, ValueError)):
                session.emit({"type": "probe", "text": "\ud800"})
            with self.assertRaises(ValueError):
                session.emit({"type": "probe", "value": float("nan")})
            event = session.emit({"type": "probe", "text": "valid"})
            session.close()

            self.assertEqual(event["sequence"], 2)
            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(
                [item["sequence"] for item in snapshot.events],
                [1, 2, 3],
            )


class JournalTests(unittest.TestCase):
    def policy(self, **overrides: object) -> ObservationPolicy:
        values = {
            "max_age_seconds": 1800.0,
            "max_bytes": 64 * 1024,
            "max_event_bytes": 16 * 1024,
            "queue_size": 64,
            "close_timeout": 1.0,
        }
        values.update(overrides)
        return ObservationPolicy(**values)

    def session(
        self,
        root: Path,
        *,
        clock: FakeClock | None = None,
        policy: ObservationPolicy | None = None,
        session_id: str = "session:test",
    ) -> ObservationSession:
        return ObservationSession(
            metadata(),
            root=root,
            policy=policy or self.policy(),
            session_id=session_id,
            clock=clock or FakeClock(),
        )

    def test_private_session_has_explicit_clean_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root)
            session.emit({"type": "probe", "value": 1})
            session.close()

            self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(session.journal_path.stat().st_mode), 0o600)
            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(snapshot.events[0]["type"], "session_start")
            self.assertEqual(snapshot.events[-1]["type"], "session_end")
            self.assertEqual(snapshot.events[-1]["status"], "clean")
            start = snapshot.events[0]
            self.assertEqual(start["target"], "scummvm-xeen")
            self.assertEqual(start["game"], "worldofxeen")
            self.assertEqual(start["build_id"], "blazon-test-build")
            self.assertEqual(
                start["source_version"], "blazon.semantic-pieces/draft-1"
            )
            self.assertEqual(start["policy"]["max_age_seconds"], 1800.0)
            self.assertFalse(start["policy"]["remote_upload"])

    def test_open_session_is_reported_incomplete_without_inventing_an_end(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root, session_id="session:crashed")
            session.emit({"type": "probe"})
            self.assertTrue(session.flush())

            summaries = list_sessions(root)

            self.assertEqual(len(summaries), 1)
            self.assertEqual(summaries[0].session_id, "session:crashed")
            self.assertEqual(summaries[0].status, "incomplete")
            session.abort("simulated_writer_crash")

    def test_journal_queue_overflow_drops_without_blocking_and_resumes_with_count(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        original = JournalWriter.__call__

        def pause_one_write(writer, event):
            if event.get("type") == "probe" and event.get("value") == "blocked":
                entered.set()
                release.wait(2)
            return original(writer, event)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            with patch.object(JournalWriter, "__call__", pause_one_write):
                session = self.session(
                    root,
                    policy=self.policy(queue_size=2),
                    session_id="session:overflow-degrades",
                )
                session.emit({"type": "probe", "value": "blocked"})
                self.assertTrue(entered.wait(1))
                session.emit({"type": "probe", "value": "queued-1"})
                session.emit({"type": "probe", "value": "queued-2"})

                started = time.monotonic()
                dropped = session.emit({"type": "probe", "value": "dropped"})
                self.assertLess(time.monotonic() - started, 0.1)
                self.assertTrue(session.healthy)

                release.set()
                self.assertTrue(session.flush())
                resumed = session.emit({"type": "probe", "value": "resumed"})
                self.assertTrue(session.close())

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            retained_ids = {event["event_id"] for event in snapshot.events}
            self.assertNotIn(dropped["event_id"], retained_ids)
            retained_resumed = next(
                event
                for event in snapshot.events
                if event["event_id"] == resumed["event_id"]
            )
            self.assertEqual(retained_resumed["journal_dropped_events"], 1)
            self.assertEqual(
                retained_resumed["journal_dropped_through_sequence"],
                resumed["sequence"] - 1,
            )
            self.assertEqual(
                retained_resumed["journal_dropped_event_hash"],
                retained_resumed["previous_event_hash"],
            )
            self.assertEqual(list_sessions(root)[0].dropped_events, 1)

    def test_post_publication_sync_failure_keeps_visible_final_reason(self) -> None:
        diagnostics: list[dict] = []
        real_remove = observation_module._remove_publication_marker
        real_fsync = os.fsync
        armed = False

        def remove_and_arm(root_fd, pending_filename):
            nonlocal armed
            real_remove(root_fd, pending_filename)
            armed = True

        def fail_after_marker_removal(descriptor):
            nonlocal armed
            if armed:
                armed = False
                raise OSError(errno.EIO, "publication directory sync failed")
            return real_fsync(descriptor)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            with patch.object(
                observation_module,
                "_remove_publication_marker",
                remove_and_arm,
            ), patch("blazon.observation.os.fsync", fail_after_marker_removal):
                session = ObservationSession(
                    metadata(),
                    root=root,
                    diagnostics=diagnostics.append,
                    policy=self.policy(),
                    session_id="session:publication-final",
                )
                self.assertTrue(session.flush())

            self.assertFalse(session.healthy)
            self.assertTrue(session.journal_path.exists())
            self.assertEqual(
                [item.session_id for item in list_sessions(root)],
                [session.session_id],
            )
            with patch.object(
                JournalWriter,
                "recover_event",
                side_effect=OSError(errno.ENOSPC, "recovery remains unavailable"),
            ):
                self.assertTrue(session.close())

            self.assertTrue(session.journal_path.exists())
            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(
                [event["type"] for event in snapshot.events],
                ["session_start"],
            )
            self.assertEqual(snapshot.health[-1]["status"], "unhealthy")
            self.assertIn(
                "publication directory sync failed",
                snapshot.health[-1]["reason"],
            )

    def test_post_publication_sync_failure_recovers_on_next_event(self) -> None:
        diagnostics: list[dict] = []
        real_remove = observation_module._remove_publication_marker
        real_fsync = os.fsync
        armed = False

        def remove_and_arm(root_fd, pending_filename):
            nonlocal armed
            real_remove(root_fd, pending_filename)
            armed = True

        def fail_after_marker_removal(descriptor):
            nonlocal armed
            if armed:
                armed = False
                raise OSError(errno.EIO, "publication directory sync failed")
            return real_fsync(descriptor)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            with patch.object(
                observation_module,
                "_remove_publication_marker",
                remove_and_arm,
            ), patch("blazon.observation.os.fsync", fail_after_marker_removal):
                session = ObservationSession(
                    metadata(),
                    root=root,
                    diagnostics=diagnostics.append,
                    policy=self.policy(),
                    session_id="session:publication-recovers",
                )
                self.assertTrue(session.flush())

            self.assertFalse(session.healthy)
            resumed = session.emit({"type": "probe", "value": "resumed"})
            self.assertTrue(session.flush())
            self.assertTrue(session.healthy)
            self.assertTrue(session.close())

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(
                [event["sequence"] for event in snapshot.events],
                [1, resumed["sequence"], 3],
            )
            self.assertEqual(snapshot.health[-1]["status"], "recovered")
            self.assertEqual(snapshot.health[-1]["dropped_events"], 0)
            self.assertIn(
                "publication directory sync failed",
                snapshot.health[-1]["reason"],
            )

    def test_committed_boundary_retry_survives_later_publication_failure(self) -> None:
        real_remove = observation_module._remove_publication_marker
        real_fdatasync = os.fdatasync
        remove_calls = 0
        sync_calls = 0

        def fail_first_remove(root_fd, pending_filename):
            nonlocal remove_calls
            remove_calls += 1
            if remove_calls == 1:
                raise OSError(errno.EIO, "marker unlink failed once")
            return real_remove(root_fd, pending_filename)

        def fail_first_boundary_sync(descriptor):
            nonlocal sync_calls
            sync_calls += 1
            if sync_calls == 1:
                raise OSError(errno.EIO, "boundary sync failed once")
            return real_fdatasync(descriptor)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            with patch.object(
                observation_module,
                "_remove_publication_marker",
                fail_first_remove,
            ), patch(
                "blazon.observation.os.fdatasync",
                fail_first_boundary_sync,
            ):
                session = ObservationSession(
                    metadata(),
                    root=root,
                    policy=self.policy(),
                    session_id="session:boundary-publication-recovers",
                )
                self.assertTrue(session.flush())
                dropped = session.emit({"type": "probe", "value": "first retry"})
                self.assertTrue(session.flush())
                resumed = session.emit({"type": "probe", "value": "resumed"})
                self.assertTrue(session.flush())
                self.assertTrue(session.healthy)
                self.assertTrue(session.close())

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            retained_ids = {event["event_id"] for event in snapshot.events}
            self.assertNotIn(dropped["event_id"], retained_ids)
            retained = next(
                event
                for event in snapshot.events
                if event["event_id"] == resumed["event_id"]
            )
            self.assertEqual(retained["journal_dropped_events"], 1)
            self.assertEqual(snapshot.health[-1]["status"], "recovered")
            self.assertIn("boundary sync failed once", snapshot.health[-1]["reason"])
            self.assertEqual(list_sessions(root)[0].status, "clean")

    def test_compaction_replace_failure_is_loud_and_recovers_on_next_event(self) -> None:
        diagnostics: list[dict] = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = ObservationSession(
                metadata(),
                root=root,
                diagnostics=diagnostics.append,
                policy=self.policy(max_bytes=3000, max_event_bytes=1800),
                session_id="session:replace-recovers",
                clock=FakeClock(),
            )
            session.emit({"type": "probe", "text": "a" * 900})
            self.assertTrue(session.flush())
            with patch(
                "blazon.observation.os.replace",
                side_effect=PermissionError(errno.EACCES, "replace denied"),
            ):
                failed = session.emit({"type": "probe", "text": "b" * 900})
                self.assertTrue(session.flush())
            self.assertFalse(session.healthy)
            resumed = session.emit({"type": "probe", "text": "resumed"})
            self.assertTrue(session.flush())
            self.assertTrue(session.healthy)
            self.assertTrue(session.close())

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertNotIn(failed["event_id"], {event["event_id"] for event in snapshot.events})
            retained = next(
                event for event in snapshot.events if event["event_id"] == resumed["event_id"]
            )
            self.assertEqual(retained["journal_dropped_events"], 1)
            self.assertEqual(snapshot.health[-1]["status"], "recovered")
            self.assertIn("replace denied", snapshot.health[-1]["reason"])
            self.assertTrue(
                any(
                    item.get("type") == "journal_unhealthy"
                    and "replace denied" in str(item.get("reason"))
                    for item in diagnostics
                )
            )
            summary = list_sessions(root)[0]
            self.assertEqual(summary.journal_status, "recovered")
            self.assertIn("replace denied", summary.journal_error or "")

    def test_permanent_writer_failure_gets_final_unhealthy_record(self) -> None:
        diagnostics: list[dict] = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = ObservationSession(
                metadata(),
                root=root,
                diagnostics=diagnostics.append,
                policy=self.policy(),
                session_id="session:permanent-failure",
            )
            self.assertTrue(session.flush())
            with patch.object(
                JournalWriter,
                "__call__",
                side_effect=OSError(errno.ENOSPC, "disk remains full"),
            ):
                session.emit({"type": "probe"})
                self.assertTrue(session.flush())
            self.assertFalse(session.healthy)
            with patch.object(
                JournalWriter,
                "recover_event",
                side_effect=OSError(errno.ENOSPC, "disk remains full"),
            ):
                self.assertTrue(session.close())

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(snapshot.health[-1]["status"], "unhealthy")
            self.assertIn("disk remains full", snapshot.health[-1]["reason"])
            summary = list_sessions(root)[0]
            self.assertEqual(summary.status, "unhealthy")
            self.assertEqual(summary.journal_status, "unhealthy")
            self.assertGreaterEqual(summary.dropped_events, 1)
            self.assertTrue(
                any(item.get("type") == "journal_unhealthy" for item in diagnostics)
            )

    def test_session_is_undiscoverable_until_session_start_is_durable(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        class PausingJournalWriter(JournalWriter):
            def __call__(self, event: dict) -> None:
                if event["type"] == "session_start":
                    entered.set()
                    release.wait(1)
                super().__call__(event)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            with patch.object(
                observation_module, "JournalWriter", PausingJournalWriter
            ):
                session = self.session(root, session_id="session:starting")
            try:
                self.assertTrue(entered.wait(1))
                self.assertTrue(session.journal_path.exists())
                self.assertEqual(list_sessions(root), [])

                release.set()
                self.assertTrue(session.flush())

                summaries = list_sessions(root)
                self.assertEqual(len(summaries), 1)
                self.assertEqual(summaries[0].session_id, "session:starting")
                self.assertEqual(summaries[0].status, "incomplete")
            finally:
                release.set()
                session.abort("test_complete")

    def test_failed_same_id_writer_does_not_unpublish_owner(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        class PausingJournalWriter(JournalWriter):
            def __call__(self, event: dict) -> None:
                if event["type"] == "session_start":
                    entered.set()
                    release.wait(1)
                super().__call__(event)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            with patch.object(
                observation_module, "JournalWriter", PausingJournalWriter
            ):
                owner = self.session(root, session_id="session:shared")
                try:
                    self.assertTrue(entered.wait(1))
                    with self.assertRaises(JournalSafetyError):
                        self.session(root, session_id="session:shared")

                    self.assertEqual(list_sessions(root), [])
                    release.set()
                    self.assertTrue(owner.flush())

                    self.assertTrue(owner.healthy)
                    summaries = list_sessions(root)
                    self.assertEqual(len(summaries), 1)
                    self.assertEqual(summaries[0].session_id, "session:shared")
                finally:
                    release.set()
                    owner.abort("test_complete")

    def test_twenty_thousand_appends_have_amortized_writer_work(self) -> None:
        rewrites = 0
        rewritten_bytes = 0
        scratch_size_calls = 0
        real_rewrite = JournalWriter._rewrite
        real_encoded_size = JournalWriter._encoded_size

        def count_rewrite(writer, *args, **kwargs):
            nonlocal rewrites, rewritten_bytes
            result = real_rewrite(writer, *args, **kwargs)
            rewrites += 1
            rewritten_bytes += writer.path.stat().st_size
            return result

        def count_scratch_size(writer, *args, **kwargs):
            nonlocal scratch_size_calls
            scratch_size_calls += 1
            return real_encoded_size(writer, *args, **kwargs)

        with tempfile.TemporaryDirectory() as directory, patch.object(
            JournalWriter, "_rewrite", count_rewrite
        ), patch.object(JournalWriter, "_encoded_size", count_scratch_size):
            root = Path(directory) / "observation"
            policy = ObservationPolicy()
            session = ObservationSession(
                metadata(),
                root=root,
                policy=policy,
                session_id="session:amortized-append",
            )
            started = time.monotonic()
            for index in range(20_000):
                session.emit(
                    {"type": "probe", "index": index, "text": "x" * 80}
                )
                if (index + 1) % 256 == 0:
                    self.assertIsNotNone(session._journal_sink)
                    self.assertTrue(session._journal_sink.flush(30.0))
            self.assertTrue(session.close())
            elapsed = time.monotonic() - started

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(list_sessions(root)[0].dropped_events, 0)
            self.assertFalse(
                any("journal_dropped_events" in event for event in snapshot.events)
            )
            self.assertLessEqual(session.journal_path.stat().st_size, policy.max_bytes)
            self.assertGreater(rewrites, 0)
            self.assertLessEqual(rewrites, 4)
            self.assertLessEqual(rewritten_bytes, 4 * policy.max_bytes)
            self.assertEqual(scratch_size_calls, 0)
            self.assertLess(elapsed, 30.0)

    def test_size_compaction_may_drop_newest_to_preserve_hard_bound(self) -> None:
        captured: list[dict] = []

        class CaptureSink:
            name = "capture"
            healthy = True
            error = None

            def offer(self, event):
                captured.append(dict(event))
                return True

            def flush(self, _timeout):
                return True

            def close(self, _timeout):
                return True

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            clock = FakeClock()
            policy = ObservationPolicy(
                max_bytes=650,
                max_event_bytes=500,
            )
            writer = JournalWriter(
                root,
                "session:tiny-bound",
                policy,
                clock=clock,
            )
            publisher = EventPublisher(
                SessionMetadata(
                    target="t",
                    game="g",
                    build_id="b",
                    source_version="v",
                ),
                sinks=(CaptureSink(),),
                session_id="session:tiny-bound",
                clock=clock,
            )
            writer(captured[0])
            newest = publisher.publish({"type": "probe"})

            writer(newest)
            writer.close()

            snapshot = JournalReader(writer.path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(
                [event["type"] for event in snapshot.events],
                ["session_start"],
            )
            self.assertEqual(
                snapshot.window["dropped_through_sequence"],
                newest["sequence"],
            )
            self.assertEqual(
                snapshot.window["dropped_event_hash"],
                newest["event_hash"],
            )
            self.assertLessEqual(writer.path.stat().st_size, policy.max_bytes)

    def test_size_compaction_preserves_newest_when_old_drop_meets_bound(self) -> None:
        captured: list[dict] = []

        class CaptureSink:
            name = "capture"
            healthy = True
            error = None

            def offer(self, event):
                captured.append(dict(event))
                return True

            def flush(self, _timeout):
                return True

            def close(self, _timeout):
                return True

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            clock = FakeClock()
            policy = ObservationPolicy(
                max_bytes=1050,
                max_event_bytes=500,
            )
            writer = JournalWriter(
                root,
                "session:hysteresis",
                policy,
                clock=clock,
            )
            publisher = EventPublisher(
                SessionMetadata(
                    target="t",
                    game="g",
                    build_id="b",
                    source_version="v",
                ),
                sinks=(CaptureSink(),),
                session_id="session:hysteresis",
                clock=clock,
            )
            writer(captured[0])
            older = publisher.publish({"type": "probe", "text": "a" * 50})
            writer(older)
            newest = publisher.publish({"type": "probe"})
            writer(newest)
            writer.close()

            snapshot = JournalReader(writer.path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(
                [event["sequence"] for event in snapshot.events],
                [captured[0]["sequence"], newest["sequence"]],
            )
            self.assertEqual(
                snapshot.window["dropped_through_sequence"],
                older["sequence"],
            )
            self.assertEqual(
                snapshot.window["dropped_event_hash"],
                older["event_hash"],
            )
            self.assertGreater(
                writer.path.stat().st_size,
                int(policy.max_bytes * observation_module._SIZE_COMPACTION_HEADROOM),
            )
            self.assertLessEqual(writer.path.stat().st_size, policy.max_bytes)

    def test_close_compaction_failure_closes_fds_and_marks_sink_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            clock = FakeClock()
            session = self.session(
                root,
                clock=clock,
                policy=self.policy(max_age_seconds=5.0),
            )
            session.emit({"type": "probe"})
            self.assertTrue(session.flush())
            writer = session._journal
            self.assertIsNotNone(writer)
            writer_fd = writer._fd
            root_fd = writer._root_fd
            clock.advance(600.0)

            with patch.object(
                writer,
                "_rewrite",
                side_effect=OSError(errno.ENOSPC, "close compaction failed"),
            ):
                self.assertTrue(session.close())

            self.assertFalse(session.healthy)
            self.assertIn("close compaction failed", str(session.error))
            self.assertTrue(writer._closed)
            self.assertTrue(writer._needs_repair)
            for descriptor in (writer_fd, root_fd):
                with self.assertRaises(OSError) as raised:
                    os.fstat(descriptor)
                self.assertEqual(raised.exception.errno, errno.EBADF)

    def test_incremental_size_matches_scratch_after_all_record_changes(self) -> None:
        captured: list[dict] = []

        class CaptureSink:
            name = "capture"
            healthy = True
            error = None

            def offer(self, event):
                captured.append(dict(event))
                return True

            def flush(self, _timeout):
                return True

            def close(self, _timeout):
                return True

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            clock = FakeClock()
            policy = self.policy(max_bytes=4200, max_event_bytes=3000)
            writer = JournalWriter(
                root,
                "session:incremental-size",
                policy,
                clock=clock,
            )
            publisher = EventPublisher(
                metadata(),
                sinks=(CaptureSink(),),
                session_id="session:incremental-size",
                clock=clock,
            )
            rewrites = 0
            real_rewrite = writer._rewrite

            def count_rewrite(*args, **kwargs):
                nonlocal rewrites
                result = real_rewrite(*args, **kwargs)
                rewrites += 1
                return result

            def assert_size_agrees() -> None:
                self.assertEqual(
                    writer._encoded_bytes,
                    writer._encoded_size(
                        writer._records,
                        writer._dropped_sequence,
                        writer._dropped_hash,
                        writer._health_records,
                    ),
                )
                self.assertEqual(
                    writer._encoded_bytes,
                    writer._record_bytes
                    + writer._health_bytes
                    + writer._window_bytes,
                )
                self.assertEqual(writer._encoded_bytes, writer.path.stat().st_size)

            with patch.object(writer, "_rewrite", count_rewrite):
                writer(captured[0])
                assert_size_agrees()
                for value in ("a", "b", "c"):
                    writer(
                        publisher.publish(
                            {"type": "probe", "text": value * 900}
                        )
                    )
                    assert_size_agrees()
                self.assertIsNotNone(writer._dropped_sequence)

                publisher.publish({"type": "probe", "value": "dropped"})
                recovered = publisher.publish(
                    {"type": "probe", "value": "recovered"}
                )
                writer.recover_event(
                    recovered,
                    reason="test recovery",
                    detected_at="2026-08-14T12:00:00Z",
                )
                assert_size_agrees()
                self.assertEqual(len(writer._health_records), 1)

                publisher.close()
                writer(captured[-1])
                assert_size_agrees()
                writer.close()
                assert_size_agrees()

            self.assertGreaterEqual(rewrites, 2)
            snapshot = JournalReader(writer.path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertIsNotNone(snapshot.window)
            self.assertEqual(snapshot.health[-1]["status"], "recovered")
            self.assertIn(
                recovered["event_id"],
                {event["event_id"] for event in snapshot.events},
            )

    def test_age_compaction_defers_by_at_most_five_seconds_on_append(self) -> None:
        rewrites = 0
        real_rewrite = JournalWriter._rewrite

        def count_rewrite(writer, *args, **kwargs):
            nonlocal rewrites
            result = real_rewrite(writer, *args, **kwargs)
            rewrites += 1
            return result

        with tempfile.TemporaryDirectory() as directory, patch.object(
            JournalWriter, "_rewrite", count_rewrite
        ):
            root = Path(directory) / "observation"
            clock = FakeClock()
            session = self.session(
                root,
                clock=clock,
                policy=self.policy(max_age_seconds=5.0),
            )
            first = session.emit({"type": "probe", "value": "first"})
            self.assertTrue(session.flush())

            clock.advance(5.1)
            second = session.emit({"type": "probe", "value": "second"})
            self.assertTrue(session.flush())
            visible = JournalReader(session.journal_path).read()
            self.assertIn(first["event_id"], {event["event_id"] for event in visible.events})
            self.assertEqual(rewrites, 0)

            clock.advance(4.8)
            session.emit({"type": "probe", "value": "before-deadline"})
            self.assertTrue(session.flush())
            visible = JournalReader(session.journal_path).read()
            self.assertIn(first["event_id"], {event["event_id"] for event in visible.events})
            self.assertEqual(rewrites, 0)

            clock.advance(0.2)
            session.emit({"type": "probe", "value": "after-deadline"})
            self.assertTrue(session.flush())
            compacted = JournalReader(session.journal_path).read()
            retained_ids = {event["event_id"] for event in compacted.events}
            self.assertNotIn(first["event_id"], retained_ids)
            self.assertIn(second["event_id"], retained_ids)
            self.assertEqual(rewrites, 1)
            session.close()

    def test_age_and_bytes_compaction_is_deterministic_and_does_not_renumber(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            clock = FakeClock()
            policy = self.policy(
                max_age_seconds=5.0,
                max_bytes=5000,
                max_event_bytes=3500,
            )
            session = self.session(root, clock=clock, policy=policy)
            first = session.emit({"type": "probe", "text": "a" * 1200})
            clock.advance(3)
            second = session.emit({"type": "probe", "text": "b" * 1200})
            clock.advance(3)
            third = session.emit({"type": "probe", "text": "c" * 1200})
            session.close()

            snapshot = JournalReader(session.journal_path).read()
            retained_ids = {event["event_id"] for event in snapshot.events}
            self.assertNotIn(first["event_id"], retained_ids)
            self.assertIn(second["event_id"], retained_ids)
            self.assertIn(third["event_id"], retained_ids)
            self.assertIsNotNone(snapshot.window)
            self.assertEqual(snapshot.window["dropped_through_sequence"], first["sequence"])
            self.assertEqual(snapshot.window["dropped_event_hash"], first["event_hash"])
            self.assertEqual(
                [event["sequence"] for event in snapshot.events],
                [1, second["sequence"], third["sequence"], third["sequence"] + 1],
            )
            self.assertLessEqual(session.journal_path.stat().st_size, policy.max_bytes)

    def test_largest_supported_age_saturates_without_disabling_journal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            session = self.session(
                Path(directory) / "observation",
                policy=self.policy(
                    max_age_seconds=timedelta.max.days * 86400.0,
                ),
            )
            session.emit({"type": "probe"})
            self.assertTrue(session.close())

            self.assertTrue(session.healthy)
            self.assertIsNone(JournalReader(session.journal_path).read().corruption)

    def test_oversize_event_fails_observation_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            session = self.session(
                Path(directory) / "observation",
                policy=self.policy(max_event_bytes=1024),
            )

            event = session.emit({"type": "probe", "text": "x" * 4096})
            self.assertIsNotNone(event["event_id"])
            self.assertTrue(session.flush())
            self.assertFalse(session.healthy)
            self.assertIsNotNone(session.error)
            recovered = session.emit({"type": "probe", "text": "fits"})
            self.assertTrue(session.flush())
            self.assertTrue(session.healthy)
            self.assertTrue(session.abort("oversize_event"))

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(snapshot.health[-1]["status"], "recovered")
            self.assertIn("exceeds 1024 bytes", snapshot.health[-1]["reason"])
            retained = next(
                event for event in snapshot.events if event["event_id"] == recovered["event_id"]
            )
            self.assertEqual(retained["journal_dropped_events"], 1)

    def test_full_disk_short_write_and_sync_failure_are_isolated(self) -> None:
        cases = {
            "full_disk": lambda _fd, _data: (_ for _ in ()).throw(
                OSError(errno.ENOSPC, "full")
            ),
            "short_write": lambda _fd, data: len(data) - 1,
        }
        for name, write in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                session = self.session(Path(directory) / "observation")
                self.assertTrue(session.flush())
                with patch("blazon.observation.os.write", side_effect=write):
                    session.emit({"type": "probe", "case": name})
                    self.assertTrue(session.flush())
                self.assertFalse(session.healthy)
                self.assertIsNotNone(session.error)
                recovered = session.emit({"type": "probe", "case": f"{name}_recovered"})
                self.assertTrue(session.flush())
                self.assertTrue(session.healthy)
                self.assertTrue(session.abort(name))
                snapshot = JournalReader(session.journal_path).read()
                self.assertIsNone(snapshot.corruption)
                self.assertEqual(snapshot.health[-1]["status"], "recovered")
                retained = next(
                    event
                    for event in snapshot.events
                    if event["event_id"] == recovered["event_id"]
                )
                self.assertEqual(retained["journal_dropped_events"], 1)

        with tempfile.TemporaryDirectory() as directory:
            session = self.session(
                Path(directory) / "observation",
                policy=self.policy(sync_mode="always"),
            )
            self.assertTrue(session.flush())
            with patch(
                "blazon.observation.os.fdatasync",
                side_effect=OSError(errno.EIO, "sync failed"),
            ):
                session.emit({"type": "probe", "case": "sync"})
                self.assertTrue(session.flush())
            self.assertFalse(session.healthy)
            self.assertIsNotNone(session.error)
            recovered = session.emit({"type": "probe", "case": "sync_recovered"})
            self.assertTrue(session.flush())
            self.assertTrue(session.healthy)
            self.assertTrue(session.abort("sync_failure"))
            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(snapshot.health[-1]["status"], "recovered")
            retained = next(
                event for event in snapshot.events if event["event_id"] == recovered["event_id"]
            )
            self.assertEqual(retained["journal_dropped_events"], 1)

    def test_unsafe_directory_and_symlink_session_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            unsafe = base / "unsafe"
            unsafe.mkdir(mode=0o700)
            unsafe.chmod(0o755)
            with self.assertRaisesRegex(JournalSafetyError, "mode 0700"):
                self.session(unsafe)

            safe = base / "safe"
            safe.mkdir(mode=0o700)
            target = base / "target"
            target.write_text("unchanged", encoding="utf-8")
            (safe / "session-session_symlink.jsonl").symlink_to(target)
            with self.assertRaisesRegex(JournalSafetyError, "unsafe"):
                self.session(safe, session_id="session:symlink")
            self.assertEqual(target.read_text(encoding="utf-8"), "unchanged")

    def test_writer_constructor_failures_close_descriptors_and_remove_new_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            root.mkdir(mode=0o700)
            before = len(list(Path("/proc/self/fd").iterdir()))

            with patch(
                "blazon.observation._create_private_file",
                side_effect=OSError(errno.ENOSPC, "full"),
            ):
                with self.assertRaises(OSError):
                    JournalWriter(root, "session:create-fails", self.policy())
            self.assertEqual(len(list(Path("/proc/self/fd").iterdir())), before)

            with patch(
                "blazon.observation._lock_active_file",
                side_effect=JournalSafetyError("lock failed"),
            ):
                with self.assertRaises(JournalSafetyError):
                    JournalWriter(root, "session:lock-fails", self.policy())
            self.assertEqual(len(list(Path("/proc/self/fd").iterdir())), before)
            self.assertFalse((root / "session-session_lock-fails.jsonl").exists())

    def test_reader_rejects_wrong_mode_and_hardlinked_journals(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root)
            session.close()
            session.journal_path.chmod(0o644)
            wrong_mode = JournalReader(session.journal_path).read()
            self.assertIsNotNone(wrong_mode.corruption)
            self.assertIn("private regular file", wrong_mode.corruption.reason)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root)
            session.close()
            hardlink = root / "second-link.jsonl"
            hardlink.hardlink_to(session.journal_path)
            linked = JournalReader(session.journal_path).read()
            self.assertIsNotNone(linked.corruption)
            self.assertIn("one link", linked.corruption.reason)

    def test_replay_stops_at_corrupt_tail_without_synthesizing_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root)
            probe = session.emit({"type": "probe"})
            self.assertTrue(session.flush())
            session.abort("simulated_power_loss")
            with session.journal_path.open("ab") as handle:
                handle.write(b'{"type":"utterance_terminal"')

            snapshot = JournalReader(session.journal_path).read()

            self.assertIsNotNone(snapshot.corruption)
            self.assertEqual(snapshot.events[-2]["event_id"], probe["event_id"])
            self.assertEqual(snapshot.events[-1]["type"], "session_end")
            self.assertEqual(snapshot.events[-1]["status"], "incomplete")
            self.assertFalse(
                any(event["type"] == "utterance_terminal" for event in snapshot.events)
            )

    def test_replay_rejects_hash_corruption_and_sequence_gaps(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root)
            session.emit({"type": "probe", "value": 1})
            session.close()
            lines = session.journal_path.read_text(encoding="utf-8").splitlines()
            event = json.loads(lines[1])
            event["value"] = 2
            lines[1] = json.dumps(event, sort_keys=True, separators=(",", ":"))
            session.journal_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            snapshot = JournalReader(session.journal_path).read()

            self.assertIsNotNone(snapshot.corruption)
            self.assertIn("hash", snapshot.corruption.reason)
            self.assertEqual([event["type"] for event in snapshot.events], ["session_start"])

    def test_replay_rejects_mixed_sessions_and_records_after_end(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root, session_id="session:first")
            session.emit({"type": "probe"})
            session.close()
            lines = session.journal_path.read_text(encoding="utf-8").splitlines()

            mixed = json.loads(lines[1])
            mixed["session_id"] = "session:other"
            mixed["event_id"] = f"session:other:event:{mixed['sequence']}"
            unsigned = dict(mixed)
            unsigned.pop("event_hash")
            mixed["event_hash"] = hashlib.sha256(
                json.dumps(
                    unsigned,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest()
            lines[1] = json.dumps(mixed, sort_keys=True, separators=(",", ":"))
            session.journal_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNotNone(snapshot.corruption)
            self.assertIn("session identity", snapshot.corruption.reason)

            ended = self.session(root, session_id="session:ended")
            ended.close()
            ended_lines = ended.journal_path.read_text(encoding="utf-8").splitlines()
            terminal = json.loads(ended_lines[-1])
            late = {
                "type": "runtime_error",
                "event_schema": terminal["event_schema"],
                "session_id": terminal["session_id"],
                "sequence": terminal["sequence"] + 1,
                "event_id": (
                    f"{terminal['session_id']}:event:{terminal['sequence'] + 1}"
                ),
                "recorded_at": terminal["recorded_at"],
                "previous_event_hash": terminal["event_hash"],
            }
            late["event_hash"] = hashlib.sha256(
                json.dumps(
                    late,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest()
            ended.journal_path.write_text(
                "\n".join([*ended_lines, json.dumps(late, sort_keys=True, separators=(",", ":"))])
                + "\n",
                encoding="utf-8",
            )

            snapshot = JournalReader(ended.journal_path).read()
            self.assertIsNotNone(snapshot.corruption)
            self.assertIn("after session_end", snapshot.corruption.reason)

    def test_replay_rejects_empty_and_malformed_lifecycle_records(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            root.mkdir(mode=0o700)
            empty = root / "session-empty.jsonl"
            empty.touch(mode=0o600)
            snapshot = JournalReader(empty).read()
            self.assertIsNotNone(snapshot.corruption)
            self.assertIn("empty", snapshot.corruption.reason)

            session = self.session(root, session_id="session:malformed")
            session.emit({"type": "probe"})
            self.assertTrue(session.flush())
            lines = session.journal_path.read_text(encoding="utf-8").splitlines()
            malformed = json.loads(lines[1])
            malformed["type"] = ""
            malformed["recorded_at"] = "not-a-time"
            unsigned = dict(malformed)
            unsigned.pop("event_hash")
            malformed["event_hash"] = hashlib.sha256(
                json.dumps(
                    unsigned,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest()
            session.journal_path.write_text(
                "\n".join(
                    [lines[0], json.dumps(malformed, sort_keys=True, separators=(",", ":"))]
                )
                + "\n",
                encoding="utf-8",
            )

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNotNone(snapshot.corruption)
            self.assertIn("event type", snapshot.corruption.reason)
            session.abort("malformed_test")

            ended = self.session(root, session_id="session:missing-status")
            ended.close()
            ended_lines = ended.journal_path.read_text(encoding="utf-8").splitlines()
            terminal = json.loads(ended_lines[-1])
            terminal.pop("status")
            unsigned = dict(terminal)
            unsigned.pop("event_hash")
            terminal["event_hash"] = hashlib.sha256(
                json.dumps(
                    unsigned,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest()
            ended_lines[-1] = json.dumps(
                terminal, sort_keys=True, separators=(",", ":")
            )
            ended.journal_path.write_text(
                "\n".join(ended_lines) + "\n", encoding="utf-8"
            )
            snapshot = JournalReader(ended.journal_path).read()
            self.assertIsNotNone(snapshot.corruption)
            self.assertIn("session_end", snapshot.corruption.reason)

    def test_unknown_event_schema_is_explicitly_incompatible_and_left_raw(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            session = self.session(Path(directory) / "observation")
            session.close()
            lines = session.journal_path.read_text(encoding="utf-8").splitlines()
            start = json.loads(lines[0])
            start["event_schema"] = "blazon.observation/draft-2"
            unsigned = dict(start)
            unsigned.pop("event_hash")
            start["event_hash"] = hashlib.sha256(
                json.dumps(
                    unsigned,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest()
            lines[0] = json.dumps(start, sort_keys=True, separators=(",", ":"))
            raw = "\n".join(lines) + "\n"
            session.journal_path.write_text(raw, encoding="utf-8")

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNotNone(snapshot.corruption)
            self.assertIn("unknown event schema", snapshot.corruption.reason)
            self.assertEqual(session.journal_path.read_text(encoding="utf-8"), raw)

    def test_pin_is_explicit_copies_correlated_evidence_and_can_be_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root)
            command = session.emit(
                {"type": "command_received", "command_id": "command:1"}
            )
            intended = session.emit(
                {
                    "type": "utterance_intended",
                    "command_id": "command:1",
                    "utterance_id": "utterance:1",
                }
            )
            session.emit(
                {
                    "type": "utterance_terminal",
                    "command_id": "command:1",
                    "utterance_id": "utterance:1",
                    "status": "cancelled",
                }
            )
            session.close()
            self.assertEqual(list_pins(root), [])

            pin = pin_event(
                root,
                session_id=session.session_id,
                event_id=intended["event_id"],
                label="stopped overview",
            )

            self.assertEqual(len(list_pins(root)), 1)
            pinned = JournalReader(pin.path).read()
            pinned_ids = {event["event_id"] for event in pinned.events}
            self.assertIn(command["event_id"], pinned_ids)
            self.assertIn(intended["event_id"], pinned_ids)
            delete_pin(root, pin.pin_id)
            self.assertEqual(list_pins(root), [])

    def test_pin_is_undiscoverable_until_fully_durable(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        original_write = observation_module._write_once

        def pausing_write(descriptor: int, data: bytes) -> None:
            if not entered.is_set():
                entered.set()
                release.wait(1)
            original_write(descriptor, data)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root)
            selected = session.emit(
                {"type": "probe", "command_id": "command:pin-race"}
            )
            session.close()
            pins: list = []
            errors: list[BaseException] = []

            def create_pin() -> None:
                try:
                    pins.append(
                        pin_event(
                            root,
                            session_id=session.session_id,
                            event_id=selected["event_id"],
                        )
                    )
                except BaseException as error:
                    errors.append(error)

            with patch.object(
                observation_module, "_write_once", pausing_write
            ):
                thread = threading.Thread(target=create_pin)
                thread.start()
                try:
                    self.assertTrue(entered.wait(1))
                    self.assertEqual(
                        len(list(root.glob("pin-*.jsonl"))), 1
                    )
                    self.assertEqual(list_pins(root), [])
                finally:
                    release.set()
                    thread.join(1)

            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(len(pins), 1)
            self.assertEqual(
                [pin.pin_id for pin in list_pins(root)],
                [pins[0].pin_id],
            )

    def test_pin_manifest_missing_required_identity_is_corrupt_and_listed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root)
            selected = session.emit({"type": "probe", "command_id": "command:1"})
            session.close()
            pin = pin_event(
                root,
                session_id=session.session_id,
                event_id=selected["event_id"],
            )
            lines = pin.path.read_text(encoding="utf-8").splitlines()
            manifest = json.loads(lines[0])
            manifest.pop("pin_id")
            lines[0] = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
            pin.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            snapshot = JournalReader(pin.path).read()

            self.assertIsNotNone(snapshot.corruption)
            self.assertIn("pin manifest", snapshot.corruption.reason)
            pins = list_pins(root)
            self.assertEqual(len(pins), 1)
            self.assertIsNotNone(pins[0].corruption)

    def test_corrupt_pin_remains_visible_and_deletable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root)
            selected = session.emit({"type": "probe", "command_id": "command:1"})
            session.close()
            pin = pin_event(
                root,
                session_id=session.session_id,
                event_id=selected["event_id"],
            )
            with pin.path.open("ab") as handle:
                handle.write(b'{"type":"torn"')

            pins = list_pins(root)

            self.assertEqual(len(pins), 1)
            self.assertEqual(pins[0].pin_id, pin.pin_id)
            self.assertIn("truncated JSON line", pins[0].corruption)
            trashed = delete_pin(root, pins[0].pin_id)
            self.assertTrue(trashed.exists())
            self.assertEqual(list_pins(root), [])

    def test_pin_correlation_closure_includes_checkpoint_source_and_stop(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(root)
            source = session.emit(
                {"type": "source_transaction", "transaction_id": "transaction:1"}
            )
            checkpoint = session.emit(
                {
                    "type": "state_checkpoint",
                    "checkpoint_id": "checkpoint:1",
                    "used_by_utterance_id": "utterance:1",
                    "source_transactions": ["transaction:1"],
                }
            )
            session.emit(
                {
                    "type": "utterance_intended",
                    "command_id": "command:1",
                    "utterance_id": "utterance:1",
                    "checkpoint_id": "checkpoint:1",
                }
            )
            terminal = session.emit(
                {
                    "type": "utterance_terminal",
                    "command_id": "command:1",
                    "utterance_id": "utterance:1",
                    "checkpoint_id": "checkpoint:1",
                    "status": "cancelled",
                }
            )
            stop = session.emit(
                {
                    "type": "stop_completed",
                    "stop_id": "stop:1",
                    "cancelled_utterances": ["utterance:1"],
                }
            )
            session.close()

            pin = pin_event(
                root,
                session_id=session.session_id,
                event_id=terminal["event_id"],
            )
            pinned_ids = {
                event["event_id"] for event in JournalReader(pin.path).read().events
            }

            self.assertIn(source["event_id"], pinned_ids)
            self.assertIn(checkpoint["event_id"], pinned_ids)
            self.assertIn(stop["event_id"], pinned_ids)

    def test_delete_session_is_explicit_and_does_not_touch_siblings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            first = self.session(root, session_id="session:first")
            first.close()
            second = self.session(root, session_id="session:second")
            second.close()

            delete_session(root, first.session_id)

            self.assertEqual(
                [summary.session_id for summary in list_sessions(root)],
                [second.session_id],
            )
            self.assertFalse(first.journal_path.exists())
            self.assertTrue(second.journal_path.exists())

    def test_active_session_cannot_be_deleted_even_after_compaction(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(
                root,
                policy=self.policy(max_bytes=4200, max_event_bytes=3000),
                session_id="session:active",
            )
            session.emit({"type": "probe", "text": "a" * 900})
            session.emit({"type": "probe", "text": "b" * 900})
            session.emit({"type": "probe", "text": "c" * 900})
            self.assertTrue(session.flush())
            self.assertIsNotNone(JournalReader(session.journal_path).read().window)

            with self.assertRaisesRegex(ObservationError, "active observation"):
                delete_session(root, session.session_id)
            self.assertTrue(session.journal_path.exists())

            session.close()
            deleted = delete_session(root, session.session_id)
            self.assertTrue(deleted.exists())
            self.assertFalse(session.journal_path.exists())

    def test_delete_rejects_compaction_between_open_and_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(
                root,
                policy=self.policy(max_bytes=4200, max_event_bytes=3000),
                session_id="session:delete-race",
            )
            session.emit({"type": "probe", "text": "a" * 900})
            session.emit({"type": "probe", "text": "b" * 900})
            session.emit({"type": "probe", "text": "c" * 900})
            self.assertTrue(session.flush())
            self.assertIsNotNone(JournalReader(session.journal_path).read().window)
            original_open = observation_module._open_private_file
            target_opens = 0

            def compact_after_delete_open(directory_fd, name, flags):
                nonlocal target_opens
                descriptor = original_open(directory_fd, name, flags)
                if name == session.journal_path.name and flags == os.O_RDONLY:
                    target_opens += 1
                    if target_opens == 2:
                        session.emit({"type": "probe", "text": "d" * 900})
                        self.assertTrue(session.flush())
                return descriptor

            try:
                with patch(
                    "blazon.observation._open_private_file",
                    side_effect=compact_after_delete_open,
                ):
                    with self.assertRaisesRegex(ObservationError, "active observation"):
                        delete_session(root, session.session_id)
                self.assertTrue(session.journal_path.exists())
            finally:
                session.abort("delete_race_probe")

    def test_post_replace_sync_failure_keeps_visible_journal_locked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(
                root,
                policy=self.policy(max_bytes=2600, max_event_bytes=1500),
                session_id="session:sync-failure",
            )
            session.emit({"type": "probe", "text": "a" * 700})
            self.assertTrue(session.flush())

            with patch(
                "blazon.observation.os.fsync",
                side_effect=OSError(errno.EIO, "directory sync failed"),
            ):
                session.emit({"type": "probe", "text": "b" * 700})
                self.assertTrue(session.flush())

            self.assertFalse(session.healthy)
            with self.assertRaisesRegex(ObservationError, "active observation"):
                delete_session(root, session.session_id)
            self.assertTrue(session.abort("directory_sync_failure"))
            self.assertTrue(delete_session(root, session.session_id).exists())

    def test_close_timeout_is_explicit_retryable_and_keeps_journal_active(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            entered = threading.Event()
            release = threading.Event()
            original = JournalWriter.__call__

            def slow_write(writer, event):
                if event["type"] == "probe":
                    entered.set()
                    release.wait(2)
                return original(writer, event)

            with patch.object(JournalWriter, "__call__", slow_write):
                session = self.session(
                    root,
                    policy=self.policy(close_timeout=0.01),
                    session_id="session:slow-close",
                )
                session.emit({"type": "probe"})
                self.assertTrue(entered.wait(1))
                self.assertFalse(session.close())
                with self.assertRaisesRegex(ObservationError, "active observation"):
                    delete_session(root, session.session_id)
                active = JournalReader(session.journal_path).read()
                self.assertEqual(active.health, ())
                release.set()
                deadline = time.monotonic() + 1
                while not session.close():
                    self.assertLess(
                        time.monotonic(),
                        deadline,
                        "retryable observation close did not finish",
                    )

            snapshot = JournalReader(session.journal_path).read()
            self.assertIsNone(snapshot.corruption)
            self.assertEqual(snapshot.health, ())
            summary = list_sessions(root)[0]
            self.assertEqual(summary.status, "clean")
            self.assertEqual(summary.journal_status, "healthy")
            self.assertIsNone(summary.journal_error)
            self.assertTrue(delete_session(root, session.session_id).exists())

    def test_follow_across_compaction_and_reconnect_preserves_event_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(
                root,
                policy=self.policy(
                    max_bytes=4200,
                    max_event_bytes=3000,
                    max_age_seconds=3600,
                ),
            )
            first = session.emit({"type": "probe", "text": "a" * 900})
            self.assertTrue(session.flush())
            follower = JournalFollower(session.journal_path)
            replay = follower.poll()
            self.assertIn(first["event_id"], {event["event_id"] for event in replay})

            second = session.emit({"type": "probe", "text": "b" * 900})
            third = session.emit({"type": "probe", "text": "c" * 900})
            self.assertTrue(session.flush())
            followed = follower.poll()
            session.close()

            delivered = {event["event_id"] for event in replay + followed}
            self.assertIn(second["event_id"], delivered)
            self.assertIn(third["event_id"], delivered)
            self.assertEqual(len(delivered), len(replay + followed))

            reconnect = JournalFollower(
                session.journal_path, after_event_id=third["event_id"]
            )
            remaining = reconnect.poll()
            self.assertEqual([event["type"] for event in remaining], ["session_end"])

    def test_reconnect_reports_an_expired_resume_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = self.session(
                root,
                policy=self.policy(max_bytes=3600, max_event_bytes=2500),
            )
            expired = session.emit({"type": "probe", "text": "a" * 1000})
            session.emit({"type": "probe", "text": "b" * 1000})
            session.emit({"type": "probe", "text": "c" * 1000})
            session.close()
            snapshot = JournalReader(session.journal_path).read()
            self.assertNotIn(
                expired["event_id"],
                {event["event_id"] for event in snapshot.events},
            )

            follower = JournalFollower(
                session.journal_path, after_event_id=expired["event_id"]
            )
            with self.assertRaisesRegex(ObservationError, "expired"):
                follower.poll()

    def test_live_follow_rejects_a_foreign_resume_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            session = self.session(Path(directory) / "observation")
            self.assertTrue(session.flush())
            follower = JournalFollower(
                session.journal_path,
                after_event_id="session:foreign:event:1",
            )

            with self.assertRaisesRegex(ObservationError, "different session"):
                follower.poll()
            session.close()

    def test_non_cli_follower_still_fails_fast_on_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            session = self.session(Path(directory) / "observation")
            session.close()
            with session.journal_path.open("ab") as handle:
                handle.write(b'{"type":"torn"')

            with self.assertRaisesRegex(ObservationError, "truncated JSON line"):
                JournalFollower(session.journal_path).poll()

    def test_live_follower_rejects_path_replacement_with_a_foreign_session(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            first = self.session(root, session_id="session:first")
            first.emit({"type": "probe", "value": "first"})
            first.close()
            follower = JournalFollower(first.journal_path)
            self.assertTrue(follower.poll())

            second = self.session(root, session_id="session:second")
            second.emit({"type": "probe", "value": "second"})
            second.close()
            second.journal_path.replace(first.journal_path)

            with self.assertRaisesRegex(ObservationError, "different session"):
                follower.poll()


if __name__ == "__main__":
    unittest.main()
