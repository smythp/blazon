from __future__ import annotations

import ctypes
import os
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Callable
from unittest.mock import patch

from blazon.protocol import TerminalStatus
from blazon.speaker import (
    shield_executable,
    CapabilityError,
    DeliveryController,
    DeliveryRequest,
    EspeakBackend,
    LogBackend,
    SpeakerClient,
    SpeakerServer,
    SpeechDispatcherBackend,
    _SPDConnection,
    _SpeechDispatcherClient,
    main as speaker_main,
)


def request(
    text: str = "Might 18",
    *,
    utterance: str = "utterance:1",
    generation: int = 0,
    explicit: bool = True,
) -> DeliveryRequest:
    return DeliveryRequest(
        text=text,
        category="status",
        delivery="interrupt_no_repeat",
        semantic_key=text,
        explicit=explicit,
        command_id="command:1" if explicit else None,
        trigger_id=None if explicit else "transaction:1/transition:focus",
        batch_id="batch:1",
        utterance_id=utterance,
        cancellation_generation=generation if explicit else None,
    )


class BlockingBackend:
    def __init__(self) -> None:
        self.records: list[str] = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.stops = 0

    class Operation:
        def __init__(self, backend: BlockingBackend) -> None:
            self.backend = backend
            self.stopped = False

        def wait(self) -> TerminalStatus:
            self.backend.release.wait(2)
            return (
                TerminalStatus.CANCELLED
                if self.stopped
                else TerminalStatus.SPOKEN
            )

        def stop(self) -> bool:
            self.backend.stops += 1
            self.stopped = True
            self.backend.release.set()
            return True

    def start(self, text: str, category: str) -> BlockingBackend.Operation:
        self.records.append(text)
        self.started.set()
        return self.Operation(self)


class GatedStartBackend:
    def __init__(self) -> None:
        self.entered_start = threading.Event()
        self.allow_start = threading.Event()
        self.operation_stopped = threading.Event()

    class Operation:
        def __init__(self, backend: GatedStartBackend) -> None:
            self.backend = backend

        def wait(self) -> TerminalStatus:
            self.backend.operation_stopped.wait(2)
            return TerminalStatus.CANCELLED

        def stop(self) -> bool:
            self.backend.operation_stopped.set()
            return True

    def start(self, text: str, category: str) -> GatedStartBackend.Operation:
        self.entered_start.set()
        self.allow_start.wait(2)
        return self.Operation(self)


class FakeSpeechDispatcherClient:
    def __init__(self) -> None:
        self.records: list[str] = []
        self.terminal: Callable[[TerminalStatus], None] | None = None
        self.cancels = 0
        self.closed = False

    def speak(
        self, text: str, terminal: Callable[[TerminalStatus], None]
    ) -> None:
        self.records.append(text)
        self.terminal = terminal

    def finish(self, status: TerminalStatus) -> None:
        assert self.terminal is not None
        terminal = self.terminal
        self.terminal = None
        terminal(status)

    def cancel(self) -> None:
        self.cancels += 1
        self.finish(TerminalStatus.CANCELLED)

    def close(self) -> None:
        self.closed = True


class FakeCFunction:
    def __init__(self, result: object = 0) -> None:
        self.result = result
        self.calls: list[tuple[object, ...]] = []
        self.argtypes: object = None
        self.restype: object = None

    def __call__(self, *args: object) -> object:
        self.calls.append(args)
        return self.result


class FakeSpeechDispatcherLibrary:
    def __init__(self) -> None:
        self.connection = ctypes.pointer(_SPDConnection())
        self.spd_open2 = FakeCFunction(self.connection)
        self.spd_close = FakeCFunction()
        self.spd_say = FakeCFunction(17)
        self.spd_cancel = FakeCFunction()
        self.spd_set_notification_on = FakeCFunction()


class FakeEspeakProcess:
    def __init__(self, returncode: int = 0) -> None:
        self.returncode = returncode
        self.running = True
        self.terminates = 0
        self.kills = 0
        self.inputs: list[str] = []

    def communicate(self, input: str) -> tuple[None, str | None]:
        self.inputs.append(input)
        self.running = False
        return None, None

    def poll(self) -> int | None:
        return None if self.running else self.returncode

    def terminate(self) -> None:
        self.terminates += 1
        self.running = False
        self.returncode = -15

    def kill(self) -> None:
        self.kills += 1
        self.running = False
        self.returncode = -9


def _launch_speech_window(command: list[str]) -> subprocess.Popen[str]:
    # A real process with espeak's exact pipe topology: it consumes stdin
    # like `espeak --stdin`, then holds the speech window open until a
    # signal arrives or a five-second ceiling bounds a broken test.
    return subprocess.Popen(
        ["/bin/sh", "-c", "read line; exec sleep 5"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )


class DeliveryControllerTests(unittest.TestCase):
    def test_explicit_intent_bypasses_speaker_no_repeat(self) -> None:
        backend = BlockingBackend()
        controller = DeliveryController(backend)
        try:
            first = controller.deliver(request(utterance="utterance:1"))
            self.assertTrue(backend.started.wait(1))
            second = controller.deliver(request(utterance="utterance:2"))
            self.assertTrue(second.accepted)
            self.assertEqual(first.wait().status, TerminalStatus.CANCELLED)
            self.assertEqual(second.wait().status, TerminalStatus.SPOKEN)
            self.assertEqual(backend.records, ["Might 18", "Might 18"])
        finally:
            backend.release.set()
            controller.close()

    def test_automatic_no_repeat_is_rejected_while_identical_speech_is_current(self) -> None:
        backend = BlockingBackend()
        controller = DeliveryController(backend)
        try:
            first = controller.deliver(
                request(utterance="utterance:1", explicit=False)
            )
            self.assertTrue(backend.started.wait(1))
            duplicate = controller.deliver(
                request(utterance="utterance:2", explicit=False)
            )
            self.assertFalse(duplicate.accepted)
            outcome = duplicate.wait()
            self.assertEqual(outcome.status, TerminalStatus.REJECTED)
            self.assertEqual(outcome.reason, "speaker_no_repeat")
            backend.release.set()
            self.assertEqual(first.wait().status, TerminalStatus.SPOKEN)
        finally:
            backend.release.set()
            controller.close()

    def test_supplant_replaces_only_its_own_category(self) -> None:
        # Supplant replaces the previous log batch or step within its category.
        # A coach mark keeps its place, and the new batch waits behind it.
        backend = BlockingBackend()
        controller = DeliveryController(backend)

        def make(utterance: str, category: str, text: str,
                 delivery: str = "supplant") -> DeliveryRequest:
            return DeliveryRequest(
                **{
                    **request(text, utterance=utterance, explicit=False).__dict__,
                    "delivery": delivery,
                    "category": category,
                }
            )

        try:
            first = controller.deliver(make("utterance:1", "log", "turn one"))
            self.assertTrue(backend.started.wait(1))
            coach = controller.deliver(
                make("utterance:2", "tutorial", "Make camp.", "queue")
            )
            step = controller.deliver(make("utterance:3", "position", "chest"))
            step_two = controller.deliver(make("utterance:4", "position", "torch"))
            # The queued step name is gone, nothing else moved.
            step_outcome = step.wait(1)
            self.assertEqual(step_outcome.status, TerminalStatus.CANCELLED)
            self.assertEqual(step_outcome.reason, "supplanted")
            self.assertEqual(backend.stops, 0)
            second = controller.deliver(make("utterance:5", "log", "turn two"))
            # The in-flight batch is stopped; the new one waits its turn.
            first_outcome = first.wait(1)
            self.assertEqual(first_outcome.status, TerminalStatus.CANCELLED)
            self.assertEqual(first_outcome.reason, "supplanted")
            self.assertEqual(backend.stops, 1)
            for ticket in (coach, step_two, second):
                self.assertEqual(ticket.wait(2).status, TerminalStatus.SPOKEN)
            self.assertEqual(
                backend.records, ["turn one", "Make camp.", "torch", "turn two"]
            )
        finally:
            backend.release.set()
            controller.close()

    def test_supplant_leaves_other_categories_in_flight(self) -> None:
        backend = BlockingBackend()
        controller = DeliveryController(backend)
        try:
            popup = controller.deliver(
                DeliveryRequest(
                    **{
                        **request("A popup.", explicit=False).__dict__,
                        "delivery": "interrupt_no_repeat",
                        "category": "popup",
                    }
                )
            )
            self.assertTrue(backend.started.wait(1))
            batch = controller.deliver(
                DeliveryRequest(
                    **{
                        **request("You bleed.", utterance="utterance:2",
                                  explicit=False).__dict__,
                        "delivery": "supplant",
                        "category": "log",
                    }
                )
            )
            self.assertEqual(backend.stops, 0)
            backend.release.set()
            self.assertEqual(popup.wait(2).status, TerminalStatus.SPOKEN)
            self.assertEqual(batch.wait(2).status, TerminalStatus.SPOKEN)
            self.assertEqual(backend.records, ["A popup.", "You bleed."])
        finally:
            backend.release.set()
            controller.close()

    def test_stop_cancels_current_and_pending_with_terminal_outcomes(self) -> None:
        backend = BlockingBackend()
        controller = DeliveryController(backend)
        try:
            first_request = request(utterance="utterance:1")
            first = controller.deliver(first_request)
            self.assertTrue(backend.started.wait(1))
            queued_request = DeliveryRequest(
                **{
                    **request(utterance="utterance:2").__dict__,
                    "delivery": "queue",
                }
            )
            queued = controller.deliver(queued_request)
            cancelled = controller.stop(1)
            self.assertEqual(set(cancelled), {"utterance:1", "utterance:2"})
            self.assertEqual(first.wait().status, TerminalStatus.CANCELLED)
            self.assertEqual(queued.wait().status, TerminalStatus.CANCELLED)
            self.assertEqual(backend.records, ["Might 18"])
        finally:
            backend.release.set()
            controller.close()

    def test_scoped_stop_leaves_foreign_current_speech_and_fifo_queue_intact(self) -> None:
        backend = BlockingBackend()
        controller = DeliveryController(backend)

        def automatic(
            utterance: str, category: str, text: str, generation: int = 0
        ) -> DeliveryRequest:
            return DeliveryRequest(
                **{
                    **request(text, utterance=utterance, explicit=False).__dict__,
                    "delivery": "queue",
                    "category": category,
                    "cancellation_generation": generation,
                }
            )

        try:
            event_one = controller.deliver(
                automatic("utterance:event-1", "cultist.event", "Work complete.")
            )
            self.assertTrue(backend.started.wait(1))
            hover = controller.deliver(
                automatic("utterance:hover", "cultist.interaction", "Study")
            )
            event_two = controller.deliver(
                automatic("utterance:event-2", "cultist.event", "Health restored.")
            )

            cancelled = controller.stop(1, "cultist.interaction")
            self.assertEqual(cancelled, ("utterance:hover",))
            self.assertEqual(backend.stops, 0)
            self.assertEqual(hover.wait(1).reason, "stopped")

            backend.release.set()
            self.assertEqual(event_one.wait(1).status, TerminalStatus.SPOKEN)
            self.assertEqual(event_two.wait(1).status, TerminalStatus.SPOKEN)
            self.assertEqual(backend.records, ["Work complete.", "Health restored."])
        finally:
            backend.release.set()
            controller.close()

    def test_scoped_stop_cancels_matching_current_but_preserves_foreign_queue(self) -> None:
        backend = BlockingBackend()
        controller = DeliveryController(backend)

        def automatic(utterance: str, category: str, text: str) -> DeliveryRequest:
            return DeliveryRequest(
                **{
                    **request(text, utterance=utterance, explicit=False).__dict__,
                    "delivery": "queue",
                    "category": category,
                    "cancellation_generation": 0,
                }
            )

        try:
            hover = controller.deliver(
                automatic("utterance:hover", "cultist.interaction", "Study")
            )
            self.assertTrue(backend.started.wait(1))
            event = controller.deliver(
                automatic("utterance:event", "cultist.event", "Work complete.")
            )
            stale_hover = controller.deliver(
                automatic("utterance:hover-2", "cultist.interaction", "Dream")
            )

            self.assertEqual(
                set(controller.stop(1, "cultist.interaction")),
                {"utterance:hover", "utterance:hover-2"},
            )
            self.assertEqual(hover.wait(1).reason, "stopped")
            self.assertEqual(stale_hover.wait(1).reason, "stopped")
            self.assertEqual(event.wait(1).status, TerminalStatus.SPOKEN)
            self.assertEqual(backend.records, ["Study", "Work complete."])
        finally:
            backend.release.set()
            controller.close()

    def test_stop_waits_for_atomic_backend_start_then_stops_the_operation(self) -> None:
        backend = GatedStartBackend()
        controller = DeliveryController(backend)
        stop_entered = threading.Event()
        stop_finished = threading.Event()
        try:
            ticket = controller.deliver(request())
            self.assertTrue(backend.entered_start.wait(1))

            def stop() -> None:
                stop_entered.set()
                controller.stop(1)
                stop_finished.set()

            thread = threading.Thread(target=stop)
            thread.start()
            self.assertTrue(stop_entered.wait(1))
            self.assertFalse(stop_finished.is_set())
            self.assertFalse(backend.operation_stopped.is_set())

            backend.allow_start.set()
            self.assertTrue(stop_finished.wait(1))
            thread.join(1)
            self.assertTrue(backend.operation_stopped.is_set())
            outcome = ticket.wait(1)
            self.assertEqual(outcome.status, TerminalStatus.CANCELLED)
            self.assertEqual(outcome.reason, "stopped")
        finally:
            backend.allow_start.set()
            backend.operation_stopped.set()
            controller.close()

    def test_stop_cannot_relabel_backend_completion_before_terminal_commit(self) -> None:
        class CompletionBackend:
            def __init__(self) -> None:
                self.release = threading.Event()
                self.completed = threading.Event()
                self.started = threading.Event()
                self.stops = 0

            class Operation:
                def __init__(self, backend: CompletionBackend) -> None:
                    self.backend = backend
                    self.finished = False
                    self.lock = threading.Lock()

                def wait(self) -> TerminalStatus:
                    self.backend.release.wait(2)
                    with self.lock:
                        self.finished = True
                        self.backend.completed.set()
                    return TerminalStatus.SPOKEN

                def stop(self) -> bool:
                    with self.lock:
                        if self.finished:
                            return False
                        self.backend.stops += 1
                        return True

            def start(self, text: str, category: str) -> CompletionBackend.Operation:
                self.started.set()
                return self.Operation(self)

        backend = CompletionBackend()
        controller = DeliveryController(backend)
        try:
            ticket = controller.deliver(request())
            self.assertTrue(backend.started.wait(1))
            with controller._condition:
                backend.release.set()
                self.assertTrue(backend.completed.wait(1))
                self.assertEqual(controller.stop(1), ())

            self.assertEqual(ticket.wait(1).status, TerminalStatus.SPOKEN)
            self.assertEqual(backend.stops, 0)
        finally:
            backend.release.set()
            controller.close()

    def test_stop_claim_cannot_override_concurrent_backend_completion(self) -> None:
        class CompletionWinsBackend:
            def __init__(self) -> None:
                self.started = threading.Event()
                self.stop_claimed = threading.Event()

            class Operation:
                def __init__(self, backend: CompletionWinsBackend) -> None:
                    self.backend = backend

                def wait(self) -> TerminalStatus:
                    self.backend.stop_claimed.wait(2)
                    return TerminalStatus.SPOKEN

                def stop(self) -> bool:
                    self.backend.stop_claimed.set()
                    return True

            def start(
                self, text: str, category: str
            ) -> CompletionWinsBackend.Operation:
                self.started.set()
                return self.Operation(self)

        backend = CompletionWinsBackend()
        controller = DeliveryController(backend)
        try:
            ticket = controller.deliver(request())
            self.assertTrue(backend.started.wait(1))

            self.assertEqual(controller.stop(1), ("utterance:1",))

            outcome = ticket.wait(1)
            self.assertEqual(outcome.status, TerminalStatus.SPOKEN)
            self.assertIsNone(outcome.reason)
        finally:
            backend.stop_claimed.set()
            controller.close()

    def test_old_explicit_utterance_arriving_after_stop_is_rejected(self) -> None:
        backend = LogBackend()
        controller = DeliveryController(backend)
        try:
            controller.stop(3)
            late = controller.deliver(request(generation=2))
            self.assertFalse(late.accepted)
            self.assertEqual(late.wait().status, TerminalStatus.REJECTED)
            self.assertEqual(late.wait().reason, "stopped_generation")
            self.assertEqual(backend.records, [])
        finally:
            controller.close()

    def test_late_fenced_automatic_is_rejected_by_global_and_category_cutoffs(self) -> None:
        backend = LogBackend()
        controller = DeliveryController(backend)

        def automatic(utterance: str, category: str, generation: int) -> DeliveryRequest:
            return DeliveryRequest(
                **{
                    **request(utterance=utterance, explicit=False).__dict__,
                    "delivery": "queue",
                    "category": category,
                    "cancellation_generation": generation,
                }
            )

        try:
            controller.stop(2, "cultist.interaction")
            late_hover = controller.deliver(
                automatic("utterance:hover", "cultist.interaction", 1)
            )
            surviving_event = controller.deliver(
                automatic("utterance:event", "cultist.event", 1)
            )
            self.assertFalse(late_hover.accepted)
            self.assertEqual(late_hover.wait().reason, "stopped_generation")
            self.assertEqual(surviving_event.wait().status, TerminalStatus.SPOKEN)

            controller.stop(3)
            late_event = controller.deliver(
                automatic("utterance:late-event", "cultist.event", 2)
            )
            self.assertFalse(late_event.accepted)
            self.assertEqual(late_event.wait().reason, "stopped_generation")
            self.assertEqual(len(backend.records), 1)
        finally:
            controller.close()

    def test_shared_speaker_advances_stale_global_stop_past_category_generation(self) -> None:
        backend = LogBackend()
        controller = DeliveryController(backend)
        try:
            category_cutoff, _ = controller.stop_boundary(
                5, "cultist.interaction"
            )
            global_cutoff, _ = controller.stop_boundary(1)
            self.assertEqual(category_cutoff, 5)
            self.assertEqual(global_cutoff, 6)
            self.assertEqual(controller.explicit_cutoff, 6)

            late_event = DeliveryRequest(
                **{
                    **request(utterance="utterance:event", explicit=False).__dict__,
                    "delivery": "queue",
                    "category": "cultist.event",
                    "cancellation_generation": 5,
                }
            )
            ticket = controller.deliver(late_event)
            self.assertFalse(ticket.accepted)
            self.assertEqual(ticket.wait().reason, "stopped_generation")
        finally:
            controller.close()

    def test_recovered_cutoffs_fence_late_generated_messages_after_restart(self) -> None:
        backend = LogBackend()
        controller = DeliveryController(backend)
        try:
            controller.synchronize_cutoffs(
                4, {"cultist.interaction": 7}
            )
            late_hover = DeliveryRequest(
                **{
                    **request(utterance="utterance:hover", explicit=False).__dict__,
                    "delivery": "queue",
                    "category": "cultist.interaction",
                    "cancellation_generation": 6,
                }
            )
            late_event = DeliveryRequest(
                **{
                    **request(utterance="utterance:event", explicit=False).__dict__,
                    "delivery": "queue",
                    "category": "cultist.event",
                    "cancellation_generation": 3,
                }
            )
            for message in (late_hover, late_event):
                ticket = controller.deliver(message)
                self.assertFalse(ticket.accepted)
                self.assertEqual(ticket.wait().reason, "stopped_generation")
            self.assertEqual(backend.records, [])
        finally:
            controller.close()

    def test_legacy_automatic_without_generation_remains_accepted(self) -> None:
        backend = LogBackend()
        controller = DeliveryController(backend)
        try:
            controller.stop(4)
            legacy = controller.deliver(
                DeliveryRequest.from_message(
                    {
                        "type": "utterance",
                        "text": "Legacy automatic",
                        "delivery": "queue",
                        "category": "legacy.status",
                        "semantic_key": "legacy",
                        "explicit": False,
                        "command_id": None,
                        "trigger_id": "legacy:transaction:1",
                        "batch_id": "legacy:batch:1",
                        "utterance_id": "legacy:utterance:1",
                        "cancellation_generation": None,
                    }
                )
            )
            self.assertTrue(legacy.accepted)
            terminal = legacy.wait(1)
            self.assertEqual(terminal.status, TerminalStatus.SPOKEN)
            self.assertIsNone(terminal.cancellation_generation)
            self.assertEqual(backend.records[0]["text"], "Legacy automatic")
        finally:
            controller.close()

    def test_backend_can_report_silenced_without_being_collapsed_to_spoken(self) -> None:
        controller = DeliveryController(LogBackend(outcome=TerminalStatus.SILENCED))
        try:
            ticket = controller.deliver(request())
            self.assertEqual(ticket.wait().status, TerminalStatus.SILENCED)
        finally:
            controller.close()

    def test_rapid_interrupts_over_real_processes_leave_the_backend_healthy(
        self,
    ) -> None:
        # Cancelling during the dequeue, start or stop handoff must resolve
        # CANCELLED or SPOKEN. A backend failure would indicate a race.
        controller = DeliveryController(
            EspeakBackend(launcher=_launch_speech_window)
        )
        tickets = []
        try:
            for index in range(8):
                tickets.append(
                    controller.deliver(
                        request(
                            f"Tavern {index}", utterance=f"utterance:{index}"
                        )
                    )
                )
                time.sleep(0.01 * (index % 3))
            controller.stop(1)
            controller.drain(10)
            for ticket in tickets:
                self.assertIn(
                    ticket.wait(1).status,
                    {TerminalStatus.CANCELLED, TerminalStatus.SPOKEN},
                )
        finally:
            controller.close()

    def test_external_kill_of_current_speech_fails_that_utterance_and_speaker_keeps_serving(
        self,
    ) -> None:
        # A global stop-speech binding can send SIGTERM mid-utterance. Report
        # that utterance as a backend failure and keep serving later requests.
        launched: list[subprocess.Popen[str]] = []
        started = threading.Event()

        def launch(command: list[str]) -> subprocess.Popen[str]:
            process = _launch_speech_window(command)
            launched.append(process)
            started.set()
            return process

        controller = DeliveryController(EspeakBackend(launcher=launch))
        try:
            ticket = controller.deliver(
                request("Tavern. Arturius.", utterance="utterance:live")
            )
            self.assertTrue(started.wait(2))
            started.clear()
            os.kill(launched[0].pid, signal.SIGTERM)

            outcome = ticket.wait(5)
            self.assertEqual(outcome.status, TerminalStatus.REJECTED)
            self.assertEqual(outcome.reason, "backend_failed")

            after = controller.deliver(request("after", utterance="utterance:after"))
            self.assertTrue(after.accepted)
            self.assertTrue(started.wait(2))
            self.assertEqual(len(launched), 2)
            controller.stop(0)
            self.assertEqual(after.wait(5).status, TerminalStatus.CANCELLED)
            controller.close()
        finally:
            try:
                controller.close()
            except RuntimeError:
                pass

    def synthesizer(self, directory: str) -> Path:
        fake = Path(directory) / "espeak-ng"
        fake.write_text("#!/bin/sh\ncat >/dev/null\nexit 0\n")
        fake.chmod(0o755)
        return fake

    def test_shielded_executable_hides_espeak_from_name_based_kills(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fake = self.synthesizer(directory)
            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": directory}):
                shielded = shield_executable(str(fake))
                self.assertNotIn("espeak", Path(shielded).name)
                self.assertEqual(os.path.realpath(shielded), os.path.realpath(fake))

    def test_shield_makes_its_own_private_directory_and_never_adopts_one(self) -> None:
        # The link used to live at a fixed name under the runtime directory,
        # created with mkdir(exist_ok=True) and no check of who owned what was
        # already there, falling back to the shared temporary directory that
        # everyone can write to. Whoever gets there first would have chosen
        # what Blazon executes.
        with tempfile.TemporaryDirectory() as directory:
            fake = self.synthesizer(directory)
            squatted = Path(directory) / "blazon"
            squatted.mkdir(mode=0o777)
            os.chmod(squatted, 0o777)

            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": directory}):
                first = Path(shield_executable(str(fake)))
                second = Path(shield_executable(str(fake)))

            self.assertNotEqual(first.parent, squatted)
            self.assertEqual(list(squatted.iterdir()), [])
            self.assertNotEqual(first.parent, second.parent)
            self.assertNotEqual(first.parent, Path(tempfile.gettempdir()))
            for link in (first, second):
                self.assertEqual(link.parent.parent, Path(directory))
                self.assertEqual(stat.S_IMODE(link.parent.stat().st_mode), 0o700)

    def test_backend_recreates_a_link_that_vanished_and_removes_it_on_close(
        self,
    ) -> None:
        # logind clears /run/user/UID at last logout while the Speaker keeps
        # serving. A path resolved once and cached rejected every remaining
        # utterance as backend_failed for the rest of the session.
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"XDG_RUNTIME_DIR": directory}
        ):
            fake = self.synthesizer(directory)
            backend = EspeakBackend(executable=str(fake), shield=True)
            controller = DeliveryController(backend)
            try:
                self.assertEqual(
                    controller.deliver(request(utterance="utterance:before"))
                    .wait(5)
                    .status,
                    TerminalStatus.SPOKEN,
                )

                shutil.rmtree(Path(backend.executable).parent)

                with self.assertLogs("blazon.speaker", level="WARNING") as logged:
                    for number in (1, 2):
                        outcome = controller.deliver(
                            request(
                                text=f"after {number}", utterance=f"utterance:{number}"
                            )
                        ).wait(5)
                        self.assertEqual(outcome.status, TerminalStatus.SPOKEN)
                restored = Path(backend.executable)
                self.assertEqual(len(logged.records), 1)
                self.assertEqual(os.path.realpath(restored), os.path.realpath(fake))
                self.assertEqual(restored.parent.parent, Path(directory))
            finally:
                controller.close()
            self.assertFalse(restored.parent.exists())

    def test_backend_reuses_its_verified_directory_when_only_the_link_vanished(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"XDG_RUNTIME_DIR": directory}
        ):
            fake = self.synthesizer(directory)
            backend = EspeakBackend(executable=str(fake), shield=True)
            private = Path(backend.executable).parent
            Path(backend.executable).unlink()

            controller = DeliveryController(backend)
            try:
                outcome = controller.deliver(
                    request(text="safe", utterance="utterance:same-directory")
                ).wait(5)
                self.assertEqual(outcome.status, TerminalStatus.SPOKEN)
                self.assertEqual(Path(backend.executable).parent, private)
            finally:
                controller.close()

            self.assertFalse(private.exists())

    def test_backend_does_not_adopt_a_recreated_shield_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"XDG_RUNTIME_DIR": directory}
        ):
            fake = self.synthesizer(directory)
            backend = EspeakBackend(executable=str(fake), shield=True)
            original = Path(backend.executable).parent
            shutil.rmtree(original)
            original.mkdir(mode=0o777)
            os.chmod(original, 0o777)
            foreign = original / "foreign"
            foreign.write_text("not Blazon's")

            controller = DeliveryController(backend)
            try:
                outcome = controller.deliver(
                    request(text="safe", utterance="utterance:safe")
                ).wait(5)
                restored = Path(backend.executable).parent
                self.assertEqual(outcome.status, TerminalStatus.SPOKEN)
                self.assertNotEqual(restored, original)
                self.assertEqual(stat.S_IMODE(restored.stat().st_mode), 0o700)
            finally:
                controller.close()

            self.assertTrue(original.is_dir())
            self.assertEqual(stat.S_IMODE(original.stat().st_mode), 0o777)
            self.assertEqual(foreign.read_text(), "not Blazon's")
            self.assertFalse(restored.exists())

    def test_backend_close_leaves_a_replaced_shield_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"XDG_RUNTIME_DIR": directory}
        ):
            fake = self.synthesizer(directory)
            backend = EspeakBackend(executable=str(fake), shield=True)
            replaced = Path(backend.executable).parent
            shutil.rmtree(replaced)
            replaced.mkdir(mode=0o777)
            os.chmod(replaced, 0o777)
            foreign = replaced / "foreign"
            foreign.write_text("keep")

            with self.assertLogs("blazon.speaker", level="WARNING") as logged:
                backend.close()
                backend.close()

            self.assertEqual(len(logged.records), 1)
            self.assertTrue(replaced.is_dir())
            self.assertEqual(foreign.read_text(), "keep")


class SpeakerProtocolTests(unittest.TestCase):
    @patch("blazon.speaker.SpeakerServer")
    @patch("blazon.speaker.EspeakBackend")
    def test_cli_selects_espeak_backend(
        self,
        espeak_backend: unittest.mock.Mock,
        speaker_server: unittest.mock.Mock,
    ) -> None:
        speaker_main(["/tmp/unused-speaker.sock", "--backend", "espeak"])

        espeak_backend.assert_called_once_with(executable=None, shield=True)
        speaker_server.assert_called_once_with(
            Path("/tmp/unused-speaker.sock"), espeak_backend.return_value
        )
        speaker_server.return_value.serve_forever.assert_called_once_with()
        speaker_server.return_value.close.assert_called_once_with()

    def test_socket_acknowledges_enqueue_then_reports_terminal_with_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            socket_path = Path(directory) / "speaker.sock"
            backend = LogBackend()
            with SpeakerServer(
                socket_path, backend, generation_clock=lambda: 0
            ) as server:
                with SpeakerClient(
                    socket_path, required_actions=frozenset({"interrupt_no_repeat"})
                ) as client:
                    accepted, terminal = client.send(
                        {
                            "type": "utterance",
                            "text": "Might 18",
                            "delivery": "interrupt_no_repeat",
                            "category": "status",
                            "semantic_key": "might:18",
                            "explicit": True,
                            "command_id": "command:read-1",
                            "trigger_id": None,
                            "batch_id": "batch:read-1",
                            "utterance_id": "utterance:read-1:1",
                            "cancellation_generation": 4,
                        }
                    )
                    server.controller.drain()
            self.assertTrue(accepted["accepted"])
            self.assertEqual(accepted["command_id"], "command:read-1")
            self.assertEqual(terminal.status, TerminalStatus.SPOKEN)
            self.assertEqual(terminal.command_id, "command:read-1")
            self.assertEqual(terminal.cancellation_generation, 4)
            self.assertEqual(backend.records[0]["text"], "Might 18")

    def test_hello_reports_the_current_explicit_cutoff(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            socket_path = Path(directory) / "speaker.sock"
            with SpeakerServer(
                socket_path, LogBackend(), generation_clock=lambda: 0
            ) as server:
                server.controller.stop(5)
                with SpeakerClient(socket_path) as client:
                    self.assertEqual(client.explicit_cutoff, 5)

    def test_hello_reports_category_cutoffs_and_client_can_stop_one_category(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            socket_path = Path(directory) / "speaker.sock"
            with SpeakerServer(
                socket_path, LogBackend(), generation_clock=lambda: 0
            ) as server:
                with SpeakerClient(socket_path) as client:
                    response = client.stop(7, "cultist.interaction")
                    self.assertEqual(response["category"], "cultist.interaction")
                with SpeakerClient(socket_path) as client:
                    self.assertEqual(
                        client.category_cutoffs, {"cultist.interaction": 7}
                    )
                    self.assertEqual(client.maximum_cutoff, 7)
                self.assertEqual(server.controller.explicit_cutoff, 0)

    def test_hello_restores_runtime_cutoffs_before_utterance_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            socket_path = Path(directory) / "speaker.sock"
            backend = LogBackend()
            with SpeakerServer(
                socket_path, backend, generation_clock=lambda: 0
            ):
                with SpeakerClient(
                    socket_path,
                    global_cutoff=3,
                    category_cutoffs={"cultist.interaction": 6},
                ) as client:
                    accepted, terminal = client.send(
                        {
                            "type": "utterance",
                            "text": "Late hover",
                            "delivery": "queue",
                            "category": "cultist.interaction",
                            "semantic_key": "late-hover",
                            "explicit": False,
                            "command_id": None,
                            "trigger_id": "transaction:hover",
                            "batch_id": "batch:hover",
                            "utterance_id": "utterance:hover",
                            "cancellation_generation": 5,
                        }
                    )
                    self.assertEqual(client.global_cutoff, 3)
                    self.assertEqual(
                        client.category_cutoffs, {"cultist.interaction": 6}
                    )
            self.assertFalse(accepted["accepted"])
            self.assertEqual(terminal.reason, "stopped_generation")
            self.assertEqual(backend.records, [])

    def test_server_creation_fences_generated_work_but_keeps_legacy_automatic(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            socket_path = Path(directory) / "speaker.sock"
            backend = LogBackend()
            with SpeakerServer(
                socket_path, backend, generation_clock=lambda: 10
            ) as server:
                self.assertEqual(server.controller.explicit_cutoff, 10)
                messages = [
                    request(
                        "Old explicit",
                        utterance="utterance:old-explicit",
                        generation=9,
                    ),
                    DeliveryRequest(
                        **{
                            **request(
                                "Old automatic",
                                utterance="utterance:old-automatic",
                                explicit=False,
                            ).__dict__,
                            "delivery": "queue",
                            "cancellation_generation": 9,
                        }
                    ),
                    request(
                        "Fresh explicit",
                        utterance="utterance:fresh-explicit",
                        generation=10,
                    ),
                    DeliveryRequest(
                        **{
                            **request(
                                "Fresh automatic",
                                utterance="utterance:fresh-automatic",
                                explicit=False,
                            ).__dict__,
                            "delivery": "queue",
                            "cancellation_generation": 10,
                        }
                    ),
                    DeliveryRequest(
                        **{
                            **request(
                                "Legacy automatic",
                                utterance="utterance:legacy-automatic",
                                explicit=False,
                            ).__dict__,
                            "delivery": "queue",
                        }
                    ),
                ]
                with SpeakerClient(socket_path) as client:
                    outcomes = [
                        client.send({"type": "utterance", **message.__dict__})[1]
                        for message in messages
                    ]

            self.assertEqual(
                [(outcome.status, outcome.reason) for outcome in outcomes],
                [
                    (TerminalStatus.REJECTED, "stopped_generation"),
                    (TerminalStatus.REJECTED, "stopped_generation"),
                    (TerminalStatus.SPOKEN, None),
                    (TerminalStatus.SPOKEN, None),
                    (TerminalStatus.SPOKEN, None),
                ],
            )
            self.assertEqual(
                [record["text"] for record in backend.records],
                ["Fresh explicit", "Fresh automatic", "Legacy automatic"],
            )

    def test_negotiation_loudly_rejects_unsupported_action(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            socket_path = Path(directory) / "speaker.sock"
            with SpeakerServer(
                socket_path,
                LogBackend(),
                supported_actions=frozenset({"queue"}),
            ):
                with self.assertRaisesRegex(
                    CapabilityError, "unsupported delivery actions: interrupt"
                ):
                    SpeakerClient(
                        socket_path, required_actions=frozenset({"queue", "interrupt"})
                    )

    def test_speech_dispatcher_cancel_is_scoped_to_owned_client(self) -> None:
        client = FakeSpeechDispatcherClient()
        backend = SpeechDispatcherBackend(client)

        spoken = backend.start("Might 18", "status")
        client.finish(TerminalStatus.SPOKEN)
        self.assertEqual(spoken.wait(), TerminalStatus.SPOKEN)

        cancelled = backend.start("Level 6", "status")
        cancelled.stop()
        self.assertEqual(cancelled.wait(), TerminalStatus.CANCELLED)
        self.assertEqual(client.records, ["Might 18", "Level 6"])
        self.assertEqual(client.cancels, 1)

        backend.close()
        self.assertTrue(client.closed)

    def test_espeak_backend_launches_exact_owned_process_and_reports_spoken(self) -> None:
        process = FakeEspeakProcess()
        commands: list[list[str]] = []

        def launch(command: list[str]) -> FakeEspeakProcess:
            commands.append(command)
            return process

        operation = EspeakBackend(launcher=launch).start(
            "--stdout should be spoken", "status"
        )

        self.assertEqual(operation.wait(), TerminalStatus.SPOKEN)
        self.assertEqual(commands, [["espeak", "--stdin"]])
        # The trailing newline guards against espeak-ng 1.50 dropping the last
        # character of stdin text, as when "Hire" was spoken as "her".
        self.assertEqual(process.inputs, ["--stdout should be spoken\n"])

    def test_espeak_backend_stop_terminates_only_its_process(self) -> None:
        process = FakeEspeakProcess()
        operation = EspeakBackend(launcher=lambda command: process).start(
            "Might 18", "status"
        )

        self.assertTrue(operation.stop())

        self.assertEqual(operation.wait(), TerminalStatus.CANCELLED)
        self.assertEqual(process.terminates, 1)
        self.assertEqual(process.kills, 0)

    def test_espeak_backend_kills_owned_process_that_ignores_terminate(self) -> None:
        class StubbornEspeakProcess(FakeEspeakProcess):
            def __init__(self) -> None:
                super().__init__()
                self.communicating = threading.Event()
                self.exited = threading.Event()

            def communicate(self, input: str) -> tuple[None, str | None]:
                self.inputs.append(input)
                self.communicating.set()
                self.exited.wait(1)
                return None, None

            def terminate(self) -> None:
                self.terminates += 1

            def kill(self) -> None:
                super().kill()
                self.exited.set()

        process = StubbornEspeakProcess()
        operation = EspeakBackend(
            launcher=lambda command: process,
            terminate_grace=0.01,
        ).start("Might 18", "status")
        statuses: list[TerminalStatus] = []
        waiter = threading.Thread(target=lambda: statuses.append(operation.wait()))
        waiter.start()
        self.assertTrue(process.communicating.wait(1))

        self.assertTrue(operation.stop())

        waiter.join(1)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(statuses, [TerminalStatus.CANCELLED])
        self.assertEqual(process.terminates, 1)
        self.assertEqual(process.kills, 1)

    def test_espeak_stop_race_preserves_successful_completion(self) -> None:
        process = FakeEspeakProcess()

        def finish_before_terminate() -> None:
            process.running = False
            process.returncode = 0
            raise ProcessLookupError

        process.terminate = finish_before_terminate  # type: ignore[method-assign]
        operation = EspeakBackend(launcher=lambda command: process).start(
            "Might 18", "status"
        )

        self.assertFalse(operation.stop())
        self.assertEqual(operation.wait(), TerminalStatus.SPOKEN)
        self.assertEqual(process.kills, 0)

    def test_espeak_claimed_stop_does_not_override_successful_exit(self) -> None:
        process = FakeEspeakProcess()

        def complete_during_terminate() -> None:
            process.terminates += 1
            process.running = False
            process.returncode = 0

        process.terminate = complete_during_terminate  # type: ignore[method-assign]
        operation = EspeakBackend(launcher=lambda command: process).start(
            "Might 18", "status"
        )

        self.assertTrue(operation.stop())
        self.assertEqual(operation.wait(), TerminalStatus.SPOKEN)
        self.assertEqual(process.terminates, 1)
        self.assertEqual(process.kills, 0)

    def test_espeak_backend_stop_after_exit_preserves_spoken_completion(self) -> None:
        process = FakeEspeakProcess()
        process.running = False
        operation = EspeakBackend(launcher=lambda command: process).start(
            "Might 18", "status"
        )

        self.assertFalse(operation.stop())
        self.assertEqual(operation.wait(), TerminalStatus.SPOKEN)

    def test_espeak_backend_stop_after_failed_exit_preserves_failure(self) -> None:
        process = FakeEspeakProcess(returncode=2)
        process.running = False
        operation = EspeakBackend(launcher=lambda command: process).start(
            "Might 18", "status"
        )

        self.assertFalse(operation.stop())
        with self.assertRaisesRegex(RuntimeError, "espeak exited with status 2"):
            operation.wait()

    def test_espeak_backend_nonzero_exit_is_a_backend_failure(self) -> None:
        process = FakeEspeakProcess(returncode=2)
        operation = EspeakBackend(launcher=lambda command: process).start(
            "Might 18", "status"
        )

        with self.assertRaisesRegex(RuntimeError, "espeak exited with status 2"):
            operation.wait()

    def test_espeak_stop_of_live_process_resolves_cancelled_with_real_signals(
        self,
    ) -> None:
        operation = EspeakBackend(launcher=_launch_speech_window).start(
            "Tavern. Arturius.", "status"
        )
        outcomes: list[object] = []

        def wait_for_terminal() -> None:
            try:
                outcomes.append(operation.wait())
            except BaseException as error:
                outcomes.append(error)

        waiter = threading.Thread(target=wait_for_terminal)
        waiter.start()
        # No barrier on purpose: whether the stop lands before, during, or
        # after communicate begins, the deliberate kill sets the stop flag
        # under the operation lock first and must resolve CANCELLED.
        self.assertTrue(operation.stop())
        waiter.join(10)

        self.assertFalse(waiter.is_alive())
        self.assertEqual(outcomes, [TerminalStatus.CANCELLED])

    def test_espeak_external_sigterm_without_stop_intent_is_a_backend_failure(
        self,
    ) -> None:
        launched: list[subprocess.Popen[str]] = []

        def launch(command: list[str]) -> subprocess.Popen[str]:
            process = _launch_speech_window(command)
            launched.append(process)
            return process

        operation = EspeakBackend(launcher=launch).start(
            "Tavern. Arturius.", "status"
        )
        # The machine-global stop-speech keybinding (`killall espeak`) is a
        # SIGTERM the speaker never sent; it must not read as a cancellation.
        os.kill(launched[0].pid, signal.SIGTERM)

        with self.assertRaisesRegex(RuntimeError, "espeak exited with status -15"):
            operation.wait()

    @patch("blazon.speaker.ctypes.CDLL")
    @patch("blazon.speaker.ctypes.util.find_library", return_value="libspeechd")
    def test_libspeechd_client_uses_self_scoped_cancel(
        self, find_library: object, cdll: unittest.mock.Mock
    ) -> None:
        library = FakeSpeechDispatcherLibrary()
        cdll.return_value = library
        terminals: list[TerminalStatus] = []
        client = _SpeechDispatcherClient()

        client.speak("Might 18", terminals.append)
        library.connection.contents.callback_end(17, 1, 1)
        client.cancel()
        client.close()

        self.assertEqual(terminals, [TerminalStatus.SPOKEN])
        self.assertEqual(len(library.spd_cancel.calls), 1)
        self.assertEqual(len(library.spd_close.calls), 1)


if __name__ == "__main__":
    unittest.main()
