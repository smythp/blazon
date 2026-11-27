"""Cultist cancellation and shared-runtime chronology regressions."""

from __future__ import annotations

import io
import tempfile
import threading
import time
import unittest
from pathlib import Path

from blazon.map_loader import discover_maps
from blazon.reader import Reader
from blazon.runtime import RuntimeCoordinator
from blazon.speaker import LogBackend, SpeakerServer
from tests.test_cultist_settings_map import ROOT, RUN, transaction


INTERACTION = "cultist.interaction"


def input_message(action: str, number: int, *, category: str | None = None) -> dict:
    message = {
        "type": "input",
        "action": action,
        "source_run": RUN,
        "input_id": f"{RUN}:input:{number}",
    }
    if category is not None:
        message["category"] = category
    return message


def end_hover(sequence: int = 2) -> dict:
    return {
        "type": "transaction",
        "schema": "blazon.semantic-pieces/draft-1",
        "source_run": RUN,
        "sequence": sequence,
        "transaction_id": f"{RUN}:transaction:{sequence}",
        "operations": [
            {
                "op": "end_lifetime",
                "lifetime": {
                    "kind": "settings_hover_instance",
                    "id": RUN + "/hover",
                },
            }
        ],
    }


def completion(sequence: int) -> dict:
    message = transaction("cultist.settings.slider.hover")
    message["sequence"] = sequence
    message["transaction_id"] = f"{RUN}:transaction:{sequence}"
    subject = message["operations"][0]["pieces"][0]
    subject["kind"] = "game"
    subject["value"] = {"type": "text", "text": "Cultist Simulator"}
    replace = message["operations"][1]
    replace["collection"]["kind"] = "cultist.situation.completion"
    prototype = replace["pieces"][0]
    fields = []
    for key, value in (
        ("action_label", "Work"),
        ("result_label", f"Result {sequence}"),
        ("has_result_label", 1),
        ("result_ready", 1),
    ):
        field = dict(prototype)
        field["id"] = replace["collection"]["id"] + "/field/" + key
        field["key"] = key
        field["value"] = (
            {"type": "integer", "integer": value, "display": str(value)}
            if isinstance(value, int)
            else {"type": "text", "text": value, "display": value}
        )
        fields.append(field)
    replace["pieces"] = fields
    return message


class Events:
    def __init__(self) -> None:
        self.items: list[dict] = []
        self.condition = threading.Condition()

    def __call__(self, event) -> None:
        with self.condition:
            self.items.append(dict(event))
            self.condition.notify_all()

    def wait(self, kind: str, timeout: float = 3.0, **fields) -> dict:
        deadline = time.monotonic() + timeout
        with self.condition:
            while True:
                for event in self.items:
                    if event.get("type") == kind and all(
                        event.get(key, event.get("trace", {}).get(key)) == value
                        for key, value in fields.items()
                    ):
                        return event
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(
                        f"missing {kind!r} with {fields!r}; events={self.items!r}"
                    )
                self.condition.wait(remaining)


class PausingReader(Reader):
    def __init__(self) -> None:
        super().__init__(discover_maps(ROOT / "blazon/maps"))
        self.entered = threading.Event()
        self.release = threading.Event()
        self._pause = False

    def pause_next_read(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self._pause = True

    def read(self, *args, **kwargs):
        if self._pause:
            self._pause = False
            self.entered.set()
            if not self.release.wait(3):
                raise AssertionError("timed out waiting to release Reader")
        return super().read(*args, **kwargs)


class FailingReader(Reader):
    def __init__(self) -> None:
        super().__init__(discover_maps(ROOT / "blazon/maps"))

    def read(self, *args, **kwargs):
        raise RuntimeError("forced read failure")


class CultistRuntimeRegressionTests(unittest.TestCase):
    def _reconnect_case(
        self,
        *,
        pending: str,
        stop_owner: str | None,
        restart: bool,
        stop_category: str | None = None,
    ) -> tuple[dict, dict, list[dict[str, str]]]:
        backend = LogBackend(io.StringIO())
        events = Events()
        foreign_events = Events()
        with tempfile.TemporaryDirectory(prefix="cultist-reconnect-") as tmp:
            path = Path(tmp) / "speaker.sock"
            speaker = SpeakerServer(path, backend)
            speaker.start()
            runtime = RuntimeCoordinator(
                Reader(discover_maps(ROOT / "blazon/maps")),
                path,
                status_delivery="queue",
                diagnostics=events,
            )
            foreign = RuntimeCoordinator(
                Reader(discover_maps(ROOT / "blazon/maps")),
                path,
                status_delivery="queue",
                diagnostics=foreign_events,
            )
            entered = threading.Event()
            release = threading.Event()
            original_client = runtime._speaker_client
            paused = False

            def delayed_client(*args, **kwargs):
                nonlocal paused
                if kwargs.get("synchronize", True) and not paused:
                    paused = True
                    entered.set()
                    self.assertTrue(release.wait(5))
                return original_client(*args, **kwargs)

            runtime._speaker_client = delayed_client
            try:
                if pending == "explicit":
                    runtime.handle(transaction("cultist.settings.slider.hover"))
                    runtime.handle(
                        input_message("read_collection", 10, category=INTERACTION)
                    )
                    old_identity = {
                        "command_id": f"command:{RUN}:input:10",
                    }
                else:
                    old_message = completion(10)
                    runtime.handle(old_message)
                    runtime.handle(end_hover(11))
                    old_identity = {"trigger_id": old_message["transaction_id"]}
                self.assertTrue(entered.wait(3))

                if stop_owner is not None:
                    stop_runtime = runtime if stop_owner == "local" else foreign
                    stop_events = events if stop_owner == "local" else foreign_events
                    stop_runtime.handle(
                        input_message("stop", 20, category=stop_category)
                    )
                    stop_events.wait("stop", stop_id=f"stop:{RUN}:input:20")

                if restart:
                    speaker.close()
                    backend = LogBackend(io.StringIO())
                    speaker = SpeakerServer(path, backend)
                    speaker.start()

                release.set()
                old_terminal = events.wait("utterance_terminal", **old_identity)

                if pending == "explicit":
                    runtime.handle(
                        input_message("read_collection", 30, category=INTERACTION)
                    )
                    fresh_identity = {
                        "command_id": f"command:{RUN}:input:30",
                    }
                else:
                    fresh_message = completion(12)
                    runtime.handle(fresh_message)
                    runtime.handle(end_hover(13))
                    fresh_identity = {"trigger_id": fresh_message["transaction_id"]}
                fresh_terminal = events.wait("utterance_terminal", **fresh_identity)
                self.assertFalse(runtime.reader._pending_scopes)
                return old_terminal, fresh_terminal, list(backend.records)
            finally:
                release.set()
                runtime.close()
                foreign.close()
                speaker.close()

    def test_speaker_lifecycle_fences_pending_work_across_reconnect_order(self) -> None:
        cases = (
            ("automatic-foreign-restart", "automatic", "foreign", True, None),
            ("explicit-local-restart", "explicit", "local", True, None),
            ("automatic-foreign-no-restart", "automatic", "foreign", False, None),
            ("explicit-restart-without-stop", "explicit", None, True, None),
            (
                "automatic-scoped-stop-restart",
                "automatic",
                "foreign",
                True,
                INTERACTION,
            ),
        )
        for name, pending, stop_owner, restart, stop_category in cases:
            with self.subTest(name=name):
                old, fresh, records = self._reconnect_case(
                    pending=pending,
                    stop_owner=stop_owner,
                    restart=restart,
                    stop_category=stop_category,
                )
                self.assertEqual(old["trace"]["terminal_status"], "rejected")
                self.assertEqual(
                    old["trace"]["terminal_reason"], "stopped_generation"
                )
                self.assertEqual(fresh["trace"]["terminal_status"], "spoken")
                expected = (
                    "UI Scaling. 100%."
                    if pending == "explicit"
                    else "Work finished: Result 12."
                )
                self.assertEqual([record["text"] for record in records], [expected])

    def test_retired_hover_cannot_escape_scoped_stop_as_unavailable(self) -> None:
        reader = Reader(discover_maps(ROOT / "blazon/maps"))
        entered = threading.Event()
        release = threading.Event()
        original_wait = reader.wait_for_collection

        def delayed_wait(command, timeout):
            result = original_wait(command, timeout)
            entered.set()
            self.assertTrue(release.wait(3))
            return result

        reader.wait_for_collection = delayed_wait
        backend = LogBackend(io.StringIO())
        events = Events()
        with tempfile.TemporaryDirectory(prefix="cultist-stale-hover-") as tmp:
            with SpeakerServer(
                Path(tmp) / "speaker.sock", backend, generation_clock=lambda: 10
            ) as speaker:
                runtime = RuntimeCoordinator(
                    reader,
                    speaker.socket_path,
                    status_delivery="queue",
                    diagnostics=events,
                    generation_clock=lambda: 10,
                )
                try:
                    runtime.handle(transaction("cultist.settings.slider.hover"))
                    runtime.handle(
                        input_message("read_collection", 1, category=INTERACTION)
                    )
                    self.assertTrue(entered.wait(3))
                    runtime.handle(input_message("stop", 2, category=INTERACTION))
                    runtime.handle(end_hover())
                    release.set()
                    terminal = events.wait(
                        "command_terminal",
                        command_id=f"command:{RUN}:input:1",
                    )
                finally:
                    release.set()
                    runtime.close()

        self.assertEqual(backend.records, [])
        self.assertEqual(terminal["reason"], "stopped_before_speaker")

    def test_timeout_fallback_keeps_category_through_late_handoff(self) -> None:
        backend = LogBackend(io.StringIO())
        events = Events()
        entered = threading.Event()
        release = threading.Event()
        categories: list[str] = []
        with tempfile.TemporaryDirectory(prefix="cultist-timeout-") as tmp:
            with SpeakerServer(Path(tmp) / "speaker.sock", backend) as speaker:
                runtime = RuntimeCoordinator(
                    Reader(discover_maps(ROOT / "blazon/maps")),
                    speaker.socket_path,
                    source_timeout=0.01,
                    status_delivery="queue",
                    diagnostics=events,
                    generation_clock=lambda: 10,
                )
                original_publish = runtime._publish_intent

                def delayed_publish(intent, checkpoint):
                    categories.append(intent.category)
                    entered.set()
                    self.assertTrue(release.wait(3))
                    return original_publish(intent, checkpoint)

                runtime._publish_intent = delayed_publish
                try:
                    runtime.handle(
                        input_message("read_collection", 1, category=INTERACTION)
                    )
                    self.assertTrue(entered.wait(3))
                    runtime.handle(input_message("stop", 2, category=INTERACTION))
                    release.set()
                    terminal = events.wait(
                        "utterance_terminal",
                        command_id=f"command:{RUN}:input:1",
                    )
                finally:
                    release.set()
                    runtime.close()

        self.assertEqual(categories, [INTERACTION])
        self.assertEqual(backend.records, [])
        self.assertEqual(terminal["trace"]["terminal_reason"], "stopped_generation")

    def test_runtime_error_fallback_keeps_category_after_scoped_stop(self) -> None:
        reader = FailingReader()
        backend = LogBackend(io.StringIO())
        events = Events()
        categories: list[str] = []
        with tempfile.TemporaryDirectory(prefix="cultist-error-") as tmp:
            with SpeakerServer(Path(tmp) / "speaker.sock", backend) as speaker:
                runtime = RuntimeCoordinator(
                    reader,
                    speaker.socket_path,
                    status_delivery="queue",
                    diagnostics=events,
                    generation_clock=lambda: 10,
                )
                original_publish = runtime._publish_intent

                def capture_publish(intent, checkpoint):
                    categories.append(intent.category)
                    return original_publish(intent, checkpoint)

                runtime._publish_intent = capture_publish
                try:
                    runtime.handle(transaction("cultist.settings.slider.hover"))
                    runtime.handle(
                        input_message("read_collection", 1, category=INTERACTION)
                    )
                    terminal = events.wait(
                        "utterance_terminal",
                        command_id=f"command:{RUN}:input:1",
                    )
                finally:
                    runtime.close()

        self.assertEqual(categories, [INTERACTION])
        self.assertEqual(
            [(record["text"], record["category"]) for record in backend.records],
            [("Nothing to read here yet.", INTERACTION)],
        )
        self.assertEqual(terminal["trace"]["terminal_status"], "spoken")

    def test_cross_runtime_clock_rejects_old_work_and_accepts_fresh_siblings(self) -> None:
        now = [100]
        clock = lambda: now[0]
        backend = LogBackend(io.StringIO())
        events = Events()
        stop_events = Events()
        reader = PausingReader()
        with tempfile.TemporaryDirectory(prefix="cultist-cross-runtime-") as tmp:
            with SpeakerServer(
                Path(tmp) / "speaker.sock", backend, generation_clock=clock
            ) as speaker:
                runtime = RuntimeCoordinator(
                    reader,
                    speaker.socket_path,
                    status_delivery="queue",
                    diagnostics=events,
                    generation_clock=clock,
                )
                stopper = RuntimeCoordinator(
                    Reader(discover_maps(ROOT / "blazon/maps")),
                    speaker.socket_path,
                    status_delivery="queue",
                    diagnostics=stop_events,
                    # Simulate an older runtime which still sends local counters.
                    generation_clock=lambda: 0,
                )
                fresh = None
                try:
                    runtime.handle(transaction("cultist.settings.slider.hover"))
                    reader.pause_next_read()
                    runtime.handle(
                        input_message("read_collection", 1, category=INTERACTION)
                    )
                    self.assertTrue(reader.entered.wait(3))
                    now[0] = 200
                    stopper.handle(input_message("stop", 1))
                    first_stop = stop_events.wait(
                        "stop", stop_id=f"stop:{RUN}:input:1"
                    )
                    reader.release.set()
                    old_explicit = events.wait(
                        "utterance_terminal",
                        command_id=f"command:{RUN}:input:1",
                    )

                    now[0] = 300
                    reader.pause_next_read()
                    old_completion = completion(2)
                    runtime.handle(old_completion)
                    self.assertTrue(reader.entered.wait(3))
                    now[0] = 400
                    stopper.handle(input_message("stop", 2))
                    second_stop = stop_events.wait(
                        "stop", stop_id=f"stop:{RUN}:input:2"
                    )
                    reader.release.set()
                    old_automatic = events.wait(
                        "utterance_terminal",
                        trigger_id=old_completion["transaction_id"],
                    )

                    now[0] = 500
                    new_completion = completion(3)
                    runtime.handle(new_completion)
                    new_automatic = events.wait(
                        "utterance_terminal",
                        trigger_id=new_completion["transaction_id"],
                    )

                    now[0] = 600
                    fresh_events = Events()
                    fresh = RuntimeCoordinator(
                        Reader(discover_maps(ROOT / "blazon/maps")),
                        speaker.socket_path,
                        status_delivery="queue",
                        diagnostics=fresh_events,
                        generation_clock=clock,
                    )
                    fresh.handle(transaction("cultist.settings.slider.hover"))
                    fresh.handle(
                        input_message("read_collection", 4, category=INTERACTION)
                    )
                    new_explicit = fresh_events.wait(
                        "utterance_terminal",
                        command_id=f"command:{RUN}:input:4",
                    )
                finally:
                    reader.release.set()
                    if fresh is not None:
                        fresh.close()
                    runtime.close()
                    stopper.close()

        self.assertEqual(old_explicit["trace"]["terminal_reason"], "stopped_generation")
        self.assertEqual(old_automatic["trace"]["terminal_reason"], "stopped_generation")
        self.assertEqual(first_stop["cancellation_generation"], 200)
        self.assertEqual(second_stop["cancellation_generation"], 400)
        self.assertEqual(new_automatic["trace"]["terminal_status"], "spoken")
        self.assertEqual(new_explicit["trace"]["terminal_status"], "spoken")
        self.assertEqual(
            [record["text"] for record in backend.records],
            ["Work finished: Result 3.", "UI Scaling. 100%."],
        )

    def test_production_clocks_order_work_across_live_runtimes(self) -> None:
        backend = LogBackend(io.StringIO())
        events = Events()
        reader = PausingReader()
        with tempfile.TemporaryDirectory(prefix="cultist-production-clock-") as tmp:
            with SpeakerServer(Path(tmp) / "speaker.sock", backend) as speaker:
                runtime = RuntimeCoordinator(
                    reader,
                    speaker.socket_path,
                    status_delivery="queue",
                    diagnostics=events,
                )
                stopper = RuntimeCoordinator(
                    Reader(discover_maps(ROOT / "blazon/maps")),
                    speaker.socket_path,
                    status_delivery="queue",
                )
                try:
                    runtime.handle(transaction("cultist.settings.slider.hover"))
                    reader.pause_next_read()
                    runtime.handle(
                        input_message("read_collection", 1, category=INTERACTION)
                    )
                    self.assertTrue(reader.entered.wait(3))
                    stopper.handle(input_message("stop", 1))
                    reader.release.set()
                    old = events.wait(
                        "utterance_terminal",
                        command_id=f"command:{RUN}:input:1",
                    )

                    new_completion = completion(2)
                    runtime.handle(new_completion)
                    fresh = events.wait(
                        "utterance_terminal",
                        trigger_id=new_completion["transaction_id"],
                    )
                finally:
                    reader.release.set()
                    runtime.close()
                    stopper.close()

        self.assertEqual(old["trace"]["terminal_reason"], "stopped_generation")
        self.assertEqual(fresh["trace"]["terminal_status"], "spoken")
        self.assertEqual(
            [record["text"] for record in backend.records],
            ["Work finished: Result 2."],
        )


if __name__ == "__main__":
    unittest.main()
