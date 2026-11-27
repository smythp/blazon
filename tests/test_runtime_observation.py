from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from blazon.map_loader import load_map
from blazon.observation import ObservationSession, SessionMetadata
from blazon.protocol import TerminalOutcome, TerminalStatus
from blazon.reader import Reader
from blazon.runtime import RuntimeCoordinator
from blazon.speaker import LogBackend, SpeakerProtocolError, SpeakerServer
from blazon.structure import StructureBuilder


ROOT = Path(__file__).resolve().parents[1]
MAP_PATH = ROOT / "blazon" / "maps" / "world-of-xeen" / "character-info.json"
FIXTURE_PATH = ROOT / "blazon" / "fixtures" / "xeen-character-info.phase1.json"


def fixture() -> dict:
    with FIXTURE_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def input_message(action: str, number: int = 1) -> dict:
    return {
        "type": "input",
        "action": action,
        "source_run": "xeen-test-run-1",
        "input_id": f"xeen-test-run-1:input:{number}",
    }


def session_metadata() -> SessionMetadata:
    return SessionMetadata(
        target="scummvm-xeen",
        game="worldofxeen",
        build_id="test-build",
        source_version="blazon.semantic-pieces/draft-1",
    )


class EventRecorder:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.condition = threading.Condition()

    def __call__(self, event: dict) -> None:
        with self.condition:
            self.events.append(dict(event))
            self.condition.notify_all()

    def wait_for(self, kind: str, timeout: float = 2.0) -> dict:
        deadline = time.monotonic() + timeout
        with self.condition:
            while True:
                for event in self.events:
                    if event.get("type") == kind:
                        return event
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"missing {kind!r}; events={self.events!r}")
                self.condition.wait(remaining)


class FakeSpeakerClient:
    status = TerminalStatus.SPOKEN
    reason: str | None = None
    explicit_cutoff = 0
    category_cutoffs: dict[str, int] = {}
    sent_messages: list[dict] = []

    def __init__(
        self,
        _path,
        required_actions=frozenset(),
        *,
        global_cutoff=0,
        category_cutoffs=None,
        require_generation_fences=False,
    ) -> None:
        self.message: dict | None = None
        self.explicit_cutoff = type(self).explicit_cutoff
        self.category_cutoffs = dict(type(self).category_cutoffs)
        self.maximum_cutoff = max(
            (self.explicit_cutoff, *self.category_cutoffs.values())
        )

    def begin_send(self, intent) -> dict:
        self.message = intent.as_message() if hasattr(intent, "as_message") else dict(intent)
        type(self).sent_messages.append(deepcopy(self.message))
        return {
            "type": "accepted",
            "accepted": True,
            "utterance_id": self.message["utterance_id"],
            "batch_id": self.message["batch_id"],
            "command_id": self.message["command_id"],
            "trigger_id": self.message["trigger_id"],
            "cancellation_generation": self.message["cancellation_generation"],
        }

    def wait_terminal(self) -> TerminalOutcome:
        assert self.message is not None
        return TerminalOutcome(
            status=type(self).status,
            utterance_id=self.message["utterance_id"],
            batch_id=self.message["batch_id"],
            command_id=self.message["command_id"],
            trigger_id=self.message["trigger_id"],
            cancellation_generation=self.message["cancellation_generation"],
            reason=type(self).reason,
        )

    def stop(self, cutoff: int, category: str | None = None) -> dict:
        return {
            "type": "stopped",
            "cancellation_generation": cutoff,
            "cancelled_utterances": [],
        }

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        self.close()


class BlockingTerminalSpeakerClient(FakeSpeakerClient):
    entered = threading.Event()
    release = threading.Event()

    def wait_terminal(self) -> TerminalOutcome:
        type(self).entered.set()
        type(self).release.wait(5)
        return super().wait_terminal()


class BlockingStopSpeakerClient(FakeSpeakerClient):
    entered = threading.Event()
    release = threading.Event()

    def stop(self, cutoff: int, category: str | None = None) -> dict:
        type(self).entered.set()
        type(self).release.wait(5)
        return super().stop(cutoff, category)


class ExtraFieldSpeakerClient(FakeSpeakerClient):
    def begin_send(self, intent) -> dict:
        accepted = super().begin_send(intent)
        accepted.update(
            {
                "event_hash": "speaker-controlled-hash",
                "session_id": "speaker-controlled-session",
                "unexpected": "speaker-controlled-extra",
            }
        )
        return accepted


class RejectFirstSpeakerClient(FakeSpeakerClient):
    attempts = 0
    rejection = "speaker refused test utterance"

    def begin_send(self, intent) -> dict:
        type(self).attempts += 1
        if type(self).attempts == 1:
            self.message = (
                intent.as_message() if hasattr(intent, "as_message") else dict(intent)
            )
            type(self).sent_messages.append(deepcopy(self.message))
            raise SpeakerProtocolError(type(self).rejection)
        return super().begin_send(intent)


class RejectThenBlockFallbackSpeakerClient(RejectFirstSpeakerClient):
    entered = threading.Event()
    release = threading.Event()

    def wait_terminal(self) -> TerminalOutcome:
        type(self).entered.set()
        type(self).release.wait(5)
        return super().wait_terminal()


class RejectThenFailFallbackSpeakerClient(RejectFirstSpeakerClient):
    terminal_error = "fallback terminal wait failed"

    def wait_terminal(self) -> TerminalOutcome:
        raise RuntimeError(type(self).terminal_error)


class StopAwareSpeakerClient(FakeSpeakerClient):
    stopped = threading.Event()

    def stop(self, cutoff: int, category: str | None = None) -> dict:
        type(self).stopped.set()
        return super().stop(cutoff, category)


class StopDuringReadSpeakerClient(FakeSpeakerClient):
    waiting = threading.Event()
    stopped = threading.Event()

    def wait_terminal(self) -> TerminalOutcome:
        assert self.message is not None
        type(self).waiting.set()
        if not type(self).stopped.wait(5):
            raise TimeoutError("test stop did not arrive")
        return TerminalOutcome(
            status=TerminalStatus.CANCELLED,
            utterance_id=self.message["utterance_id"],
            batch_id=self.message["batch_id"],
            command_id=self.message["command_id"],
            trigger_id=self.message["trigger_id"],
            cancellation_generation=self.message["cancellation_generation"],
            reason="explicit_stop",
        )

    def stop(self, cutoff: int, category: str | None = None) -> dict:
        type(self).stopped.set()
        return super().stop(cutoff, category)


class ResyncingSpeakerClient(FakeSpeakerClient):
    connections = 0

    def __init__(self, _path, required_actions=frozenset(), **keyword) -> None:
        super().__init__(_path, required_actions, **keyword)
        type(self).connections += 1
        self.reject = type(self).connections == 2

    def wait_terminal(self) -> TerminalOutcome:
        assert self.message is not None
        return TerminalOutcome(
            status=(
                TerminalStatus.REJECTED if self.reject else TerminalStatus.SPOKEN
            ),
            utterance_id=self.message["utterance_id"],
            batch_id=self.message["batch_id"],
            command_id=self.message["command_id"],
            trigger_id=self.message["trigger_id"],
            cancellation_generation=self.message["cancellation_generation"],
            reason="stopped_generation" if self.reject else None,
        )


class BlockingLegacyDiagnostics:
    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def __call__(self, event: dict) -> None:
        if event.get("type") == "source_transaction" and event.get("sequence") == 2:
            self.entered.set()
            self.release.wait(2)


class FaultingReader(Reader):
    def wait_for_collection(self, command, timeout):
        raise RuntimeError("reader exploded")


class PausingApplyReader(Reader):
    def __init__(self, blazon_map) -> None:
        super().__init__(blazon_map)
        self.applied = threading.Event()
        self.release = threading.Event()

    def apply_transaction(self, message):
        result = super().apply_transaction(message)
        self.applied.set()
        self.release.wait(1)
        return result


class PausingReadReader(Reader):
    def __init__(self, blazon_map) -> None:
        super().__init__(blazon_map)
        self.captured = threading.Event()
        self.release = threading.Event()

    def read(self, command):
        result = super().read(command)
        self.captured.set()
        self.release.wait(1)
        return result


class PausingCommander:
    def __init__(self, delegate) -> None:
        self.delegate = delegate
        self.normalized = threading.Event()
        self.release = threading.Event()

    def normalize(self, message):
        result = self.delegate.normalize(message)
        self.normalized.set()
        self.release.wait(1)
        return result


class RuntimeObservationTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeSpeakerClient.status = TerminalStatus.SPOKEN
        FakeSpeakerClient.reason = None
        FakeSpeakerClient.sent_messages = []
        BlockingTerminalSpeakerClient.entered = threading.Event()
        BlockingTerminalSpeakerClient.release = threading.Event()
        BlockingStopSpeakerClient.entered = threading.Event()
        BlockingStopSpeakerClient.release = threading.Event()
        StopAwareSpeakerClient.stopped = threading.Event()
        StopDuringReadSpeakerClient.waiting = threading.Event()
        StopDuringReadSpeakerClient.stopped = threading.Event()
        RejectFirstSpeakerClient.attempts = 0
        RejectThenBlockFallbackSpeakerClient.attempts = 0
        RejectThenBlockFallbackSpeakerClient.entered = threading.Event()
        RejectThenBlockFallbackSpeakerClient.release = threading.Event()
        RejectThenFailFallbackSpeakerClient.attempts = 0
        ResyncingSpeakerClient.connections = 0

    def coordinator(
        self,
        reader: Reader | None = None,
        *,
        source_timeout: float = 0.02,
    ):
        recorder = EventRecorder()
        observation = ObservationSession(
            session_metadata(),
            diagnostics=recorder,
            session_id="session:runtime-observation",
        )
        coordinator = RuntimeCoordinator(
            reader or Reader(load_map(MAP_PATH)),
            "/unused/speaker.sock",
            source_timeout=source_timeout,
            observation=observation,
            generation_clock=lambda: 0,
        )
        return coordinator, recorder

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_intended_event_exactly_matches_speaker_input_and_precedes_acceptance(self) -> None:
        coordinator, recorder = self.coordinator()
        try:
            coordinator.handle(fixture())
            coordinator.handle(input_message("read_collection"))
            terminal = recorder.wait_for("utterance_terminal")
        finally:
            coordinator.close()

        intended = next(event for event in recorder.events if event["type"] == "utterance_intended")
        accepted = next(event for event in recorder.events if event["type"] == "speaker_accepted")
        self.assertEqual(intended["speaker_message"], FakeSpeakerClient.sent_messages[0])
        self.assertLess(intended["sequence"], accepted["sequence"])
        self.assertLess(accepted["sequence"], terminal["sequence"])
        self.assertNotIn("terminal_status", accepted)
        self.assertTrue(accepted["accepted"])
        self.assertEqual(len(FakeSpeakerClient.sent_messages), 1)

    @patch("blazon.runtime.SpeakerClient", BlockingTerminalSpeakerClient)
    def test_explicit_command_terminal_follows_its_utterance_terminal(self) -> None:
        coordinator, recorder = self.coordinator()
        try:
            coordinator.handle(fixture())
            coordinator.handle(input_message("read_collection"))
            self.assertTrue(BlockingTerminalSpeakerClient.entered.wait(1))
            self.assertFalse(
                any(event["type"] == "command_terminal" for event in recorder.events)
            )
            BlockingTerminalSpeakerClient.release.set()
            command_terminal = recorder.wait_for("command_terminal")
        finally:
            BlockingTerminalSpeakerClient.release.set()
            coordinator.close()

        utterance_terminal = next(
            event
            for event in recorder.events
            if event["type"] == "utterance_terminal"
            and event["command_id"] == command_terminal["command_id"]
        )
        self.assertLess(
            utterance_terminal["sequence"], command_terminal["sequence"]
        )

    def test_explicit_waiter_start_failure_closes_accepted_utterance_first(self) -> None:
        failure = "injected command waiter start failure"
        real_start = threading.Thread.start

        def fail_command_waiter(thread: threading.Thread) -> None:
            if thread.name == "blazon-command-waiter":
                raise RuntimeError(failure)
            real_start(thread)

        with tempfile.TemporaryDirectory() as directory:
            speaker_path = Path(directory) / "speaker.sock"
            recorder = EventRecorder()
            observation = ObservationSession(
                session_metadata(),
                diagnostics=recorder,
                session_id="session:waiter-start-failure",
            )
            with SpeakerServer(speaker_path, LogBackend()) as speaker:
                # Closing the accepted connection is the fault under test; keep
                # socketserver's expected BrokenPipe/ConnectionReset traceback
                # out of the test runner's output.
                speaker._server.handle_error = lambda *_args: None
                coordinator = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)),
                    speaker_path,
                    observation=observation,
                )
                read_id = f"command:{input_message('read_collection')['input_id']}"
                try:
                    coordinator.handle(fixture())
                    with patch.object(
                        threading.Thread, "start", new=fail_command_waiter
                    ):
                        coordinator.handle(input_message("read_collection"))
                        recorder.wait_for("command_terminal")
                finally:
                    coordinator.close()

        accepted = [
            event
            for event in recorder.events
            if event.get("type") == "speaker_accepted"
            and event.get("command_id") == read_id
        ]
        utterance_terminals = [
            event
            for event in recorder.events
            if event.get("type") == "utterance_terminal"
            and event.get("command_id") == read_id
        ]
        command_terminals = [
            event
            for event in recorder.events
            if event.get("type") == "command_terminal"
            and event.get("command_id") == read_id
        ]
        self.assertEqual(len(accepted), 1)
        self.assertTrue(accepted[0]["accepted"])
        self.assertEqual(len(utterance_terminals), 1)
        self.assertEqual(
            (
                utterance_terminals[0]["status"],
                utterance_terminals[0]["reason"],
                utterance_terminals[0]["trace"]["terminal_status"],
            ),
            ("rejected", failure, "rejected"),
        )
        self.assertEqual(
            [(event["status"], event["reason"]) for event in command_terminals],
            [("runtime_error", failure)],
        )
        self.assertLess(
            utterance_terminals[0]["sequence"], command_terminals[0]["sequence"]
        )

    @patch("blazon.runtime.SpeakerClient", StopDuringReadSpeakerClient)
    def test_stop_during_explicit_speech_resolves_the_command_once(self) -> None:
        coordinator, recorder = self.coordinator()
        read_id = f"command:{input_message('read_collection')['input_id']}"
        try:
            coordinator.handle(fixture())
            coordinator.handle(input_message("read_collection"))
            self.assertTrue(StopDuringReadSpeakerClient.waiting.wait(1))
            coordinator.handle(input_message("stop", number=2))
            terminal = recorder.wait_for("command_terminal")
        finally:
            StopDuringReadSpeakerClient.stopped.set()
            coordinator.close()

        terminals = [
            event
            for event in recorder.events
            if event["type"] == "command_terminal"
            and event["command_id"] == read_id
        ]
        self.assertEqual(len(terminals), 1)
        self.assertEqual(
            (terminal["status"], terminal["reason"]),
            ("cancelled", "explicit_stop"),
        )
        utterance_terminal = next(
            event
            for event in recorder.events
            if event["type"] == "utterance_terminal"
            and event["command_id"] == read_id
        )
        self.assertLess(utterance_terminal["sequence"], terminal["sequence"])

    @patch("blazon.runtime.SpeakerClient", ResyncingSpeakerClient)
    def test_stopped_generation_rejection_resyncs_and_journals(self) -> None:
        coordinator, recorder = self.coordinator()
        try:
            coordinator.handle(fixture())
            coordinator.handle(input_message("read_collection"))
            event = recorder.wait_for("generation_resynced")
            coordinator.handle(input_message("read_collection", number=2))
            recorder.wait_for("command_terminal")
        finally:
            coordinator.close()

        self.assertEqual(
            {
                key: event[key]
                for key in (
                    "reason",
                    "rejected_generation",
                    "hello_explicit_cutoff",
                    "speaker_cutoff_lower_bound",
                    "previous_generation",
                    "cancellation_generation",
                )
            },
            {
                "reason": "stopped_generation",
                "rejected_generation": 0,
                "hello_explicit_cutoff": 0,
                "speaker_cutoff_lower_bound": 1,
                "previous_generation": 0,
                "cancellation_generation": 1,
            },
        )
        terminals = [
            item for item in recorder.events if item["type"] == "utterance_terminal"
        ]
        self.assertEqual([item["status"] for item in terminals], ["rejected", "spoken"])
        self.assertEqual(
            [message["cancellation_generation"] for message in ResyncingSpeakerClient.sent_messages],
            [0, 1],
        )
        self.assertEqual(coordinator.commander.generation, 1)
        command_terminals = [
            item for item in recorder.events if item["type"] == "command_terminal"
        ]
        self.assertEqual(len(command_terminals), 2)
        self.assertFalse(any(waiter.is_alive() for waiter in coordinator._waiters))

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_same_runtime_stop_rejection_does_not_claim_resync(self) -> None:
        coordinator, recorder = self.coordinator()
        try:
            coordinator.commander.seed_generation(1)
            client = FakeSpeakerClient("/unused/speaker.sock")
            coordinator._resync_stopped_generation(
                client,
                TerminalOutcome(
                    status=TerminalStatus.REJECTED,
                    utterance_id="utterance:stopped",
                    batch_id="batch:stopped",
                    command_id="command:stopped",
                    trigger_id=None,
                    cancellation_generation=0,
                    reason="stopped_generation",
                ),
            )
        finally:
            coordinator.close()

        self.assertFalse(
            any(item["type"] == "generation_resynced" for item in recorder.events)
        )

    @patch("blazon.runtime.SpeakerClient", RejectFirstSpeakerClient)
    def test_rejected_explicit_intent_speaks_one_fallback(self) -> None:
        coordinator, recorder = self.coordinator()
        try:
            coordinator.handle(fixture())
            coordinator.handle(input_message("read_collection"))
            command_terminal = recorder.wait_for("command_terminal")
            fallback_terminal = recorder.wait_for("utterance_terminal")
        finally:
            coordinator.close()

        self.assertEqual(
            (command_terminal["status"], command_terminal["reason"]),
            ("runtime_error", RejectFirstSpeakerClient.rejection),
        )
        self.assertEqual(len(RejectFirstSpeakerClient.sent_messages), 2)
        rejected, fallback = RejectFirstSpeakerClient.sent_messages
        self.assertNotEqual(rejected["utterance_id"], fallback["utterance_id"])
        self.assertEqual(fallback["text"], "Nothing to read here yet.")
        spoken = [
            event
            for event in recorder.events
            if event.get("type") == "utterance_terminal"
            and event.get("status") == "spoken"
        ]
        self.assertEqual(len(spoken), 1)
        self.assertEqual(fallback_terminal["utterance_id"], fallback["utterance_id"])

    @patch("blazon.runtime.SpeakerClient", RejectThenBlockFallbackSpeakerClient)
    def test_runtime_error_command_waits_for_its_accepted_fallback(self) -> None:
        coordinator, recorder = self.coordinator()
        read_id = f"command:{input_message('read_collection')['input_id']}"
        try:
            coordinator.handle(fixture())
            coordinator.handle(input_message("read_collection"))
            self.assertTrue(RejectThenBlockFallbackSpeakerClient.entered.wait(1))
            self.assertEqual(
                [
                    event
                    for event in recorder.events
                    if event.get("type") == "command_terminal"
                    and event.get("command_id") == read_id
                ],
                [],
            )
            RejectThenBlockFallbackSpeakerClient.release.set()
            command_terminal = recorder.wait_for("command_terminal")
        finally:
            RejectThenBlockFallbackSpeakerClient.release.set()
            coordinator.close()

        utterance_terminal = next(
            event
            for event in recorder.events
            if event.get("type") == "utterance_terminal"
            and event.get("command_id") == read_id
        )
        self.assertLess(utterance_terminal["sequence"], command_terminal["sequence"])
        self.assertEqual(
            [
                (event["status"], event["reason"])
                for event in recorder.events
                if event.get("type") == "command_terminal"
                and event.get("command_id") == read_id
            ],
            [("runtime_error", RejectThenBlockFallbackSpeakerClient.rejection)],
        )

    @patch("blazon.runtime.SpeakerClient", RejectThenFailFallbackSpeakerClient)
    def test_runtime_error_fallback_wait_failure_closes_utterance_first(self) -> None:
        coordinator, recorder = self.coordinator()
        read_id = f"command:{input_message('read_collection')['input_id']}"
        try:
            coordinator.handle(fixture())
            coordinator.handle(input_message("read_collection"))
            recorder.wait_for("command_terminal")
        finally:
            coordinator.close()

        self.assertEqual(len(RejectThenFailFallbackSpeakerClient.sent_messages), 2)
        fallback = RejectThenFailFallbackSpeakerClient.sent_messages[1]
        utterance_terminals = [
            event
            for event in recorder.events
            if event.get("type") == "utterance_terminal"
            and event.get("utterance_id") == fallback["utterance_id"]
        ]
        command_terminals = [
            event
            for event in recorder.events
            if event.get("type") == "command_terminal"
            and event.get("command_id") == read_id
        ]
        self.assertEqual(len(utterance_terminals), 1)
        self.assertEqual(
            (
                utterance_terminals[0]["status"],
                utterance_terminals[0]["reason"],
                utterance_terminals[0]["trace"]["terminal_status"],
            ),
            (
                "rejected",
                RejectThenFailFallbackSpeakerClient.terminal_error,
                "rejected",
            ),
        )
        self.assertEqual(
            [(event["status"], event["reason"]) for event in command_terminals],
            [("runtime_error", RejectThenFailFallbackSpeakerClient.rejection)],
        )
        self.assertLess(
            utterance_terminals[0]["sequence"], command_terminals[0]["sequence"]
        )

    @patch("blazon.runtime.SpeakerClient", RejectFirstSpeakerClient)
    def test_rejected_unavailable_fallback_retries_with_a_fresh_id(self) -> None:
        coordinator, recorder = self.coordinator()
        try:
            coordinator.handle(input_message("read_collection"))
            recorder.wait_for("command_terminal")
            recorder.wait_for("utterance_terminal")
        finally:
            coordinator.close()

        self.assertEqual(len(RejectFirstSpeakerClient.sent_messages), 2)
        rejected, retry = RejectFirstSpeakerClient.sent_messages
        self.assertEqual(
            [rejected["text"], retry["text"]],
            ["Nothing to read here yet.", "Nothing to read here yet."],
        )
        self.assertNotEqual(rejected["utterance_id"], retry["utterance_id"])
        self.assertTrue(
            retry["batch_id"].endswith(":system:unavailable:runtime-error")
        )

    @patch("blazon.runtime.SpeakerClient", ExtraFieldSpeakerClient)
    def test_speaker_extras_cannot_set_observation_envelope_fields(self) -> None:
        coordinator, recorder = self.coordinator()
        try:
            coordinator.handle(fixture())
            coordinator.handle(input_message("read_collection"))
            terminal = recorder.wait_for("utterance_terminal")
        finally:
            coordinator.close()

        accepted = next(
            event for event in recorder.events if event["type"] == "speaker_accepted"
        )
        self.assertNotEqual(accepted["event_hash"], "speaker-controlled-hash")
        self.assertNotEqual(accepted["session_id"], "speaker-controlled-session")
        self.assertNotIn("unexpected", accepted)
        self.assertEqual(terminal["status"], "spoken")
        self.assertTrue(coordinator._observation.healthy)

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_state_checkpoint_is_exact_historical_evidence_used_by_intent(self) -> None:
        blazon_map = load_map(MAP_PATH)
        reader = Reader(blazon_map)
        coordinator, recorder = self.coordinator(reader)
        try:
            coordinator.handle(fixture())
            expected_view = StructureBuilder(blazon_map.structure).build(reader.store)
            coordinator.handle(input_message("read_collection"))
            recorder.wait_for("utterance_terminal")
            ending = {
                "type": "transaction",
                "schema": "blazon.semantic-pieces/draft-1",
                "source_run": "xeen-test-run-1",
                "transaction_id": "xeen-test-run-1:transaction:2",
                "sequence": 2,
                "operations": [
                    {
                        "op": "end_lifetime",
                        "lifetime": {
                            "kind": "dialog_instance",
                            "id": "xeen/character-info/1",
                        },
                    }
                ],
            }
            coordinator.handle(ending)
        finally:
            coordinator.close()

        checkpoint = next(event for event in recorder.events if event["type"] == "state_checkpoint")
        intended = next(event for event in recorder.events if event["type"] == "utterance_intended")
        self.assertEqual(checkpoint["checkpoint_id"], intended["checkpoint_id"])
        self.assertEqual(checkpoint["source_run"], expected_view.source_run)
        self.assertEqual(checkpoint["source_sequences"], list(expected_view.source_sequences))
        self.assertEqual(checkpoint["source_transactions"], list(expected_view.source_transactions))
        self.assertEqual(checkpoint["contributing_pieces"], list(expected_view.contributing_pieces))
        self.assertEqual(checkpoint["view"]["subject"]["name"], "Bors")
        self.assertEqual(checkpoint["currency_at_capture"], "current")
        self.assertEqual(checkpoint["retention_semantics"], "historical_only")
        self.assertFalse(reader._collection_ready())
        self.assertEqual(checkpoint["view"]["subject"]["name"], "Bors")

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_all_four_terminal_statuses_remain_distinct(self) -> None:
        for status in TerminalStatus:
            with self.subTest(status=status):
                FakeSpeakerClient.status = status
                FakeSpeakerClient.reason = f"reason-{status.value}"
                coordinator, recorder = self.coordinator()
                try:
                    coordinator.handle(fixture())
                    coordinator.handle(input_message("read_collection"))
                    terminal = recorder.wait_for("utterance_terminal")
                finally:
                    coordinator.close()
                self.assertEqual(terminal["status"], status.value)
                self.assertEqual(terminal["reason"], f"reason-{status.value}")
                self.assertEqual(terminal["trace"]["terminal_status"], status.value)

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_accepted_then_cancelled_never_appears_spoken(self) -> None:
        FakeSpeakerClient.status = TerminalStatus.CANCELLED
        FakeSpeakerClient.reason = "stopped"
        coordinator, recorder = self.coordinator()
        try:
            coordinator.handle(fixture())
            coordinator.handle(input_message("read_collection"))
            terminal = recorder.wait_for("utterance_terminal")
        finally:
            coordinator.close()

        accepted = next(event for event in recorder.events if event["type"] == "speaker_accepted")
        self.assertTrue(accepted["accepted"])
        self.assertEqual(terminal["status"], "cancelled")
        self.assertFalse(
            any(
                event.get("status") == "spoken"
                and event.get("utterance_id") == terminal["utterance_id"]
                for event in recorder.events
            )
        )

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_timeout_and_unavailable_are_explicit_before_fallback_speech(self) -> None:
        coordinator, recorder = self.coordinator()
        try:
            coordinator.handle(input_message("read_collection"))
            recorder.wait_for("utterance_terminal")
        finally:
            coordinator.close()

        command = next(event for event in recorder.events if event["type"] == "command_received")
        outcome = next(event for event in recorder.events if event["type"] == "command_outcome")
        intended = next(event for event in recorder.events if event["type"] == "utterance_intended")
        self.assertEqual(outcome["status"], "unavailable")
        self.assertEqual(outcome["reason"], "source_timeout")
        self.assertEqual(outcome["command_id"], command["command_id"])
        self.assertLess(outcome["sequence"], intended["sequence"])
        self.assertEqual(
            intended["speaker_message"]["trace"]["voice_rule"],
            "system.read-collection-unavailable",
        )

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_source_transaction_records_result_and_currency_changes(self) -> None:
        coordinator, recorder = self.coordinator()
        try:
            coordinator.handle(fixture())
            event = recorder.wait_for("source_transaction")
        finally:
            coordinator.close()

        self.assertEqual(event["status"], "applied")
        self.assertEqual(event["source_run"], "xeen-test-run-1")
        self.assertEqual(event["source_sequence"], 1)
        self.assertEqual(event["sequence"], 2)
        self.assertTrue(
            any(
                change["kind"] == "collection"
                and change["id"] == "xeen/character-info/1/fields"
                and change["currency"] == "current"
                and change["transaction_id"] == "xeen-test-run-1:transaction:1"
                for change in event["currency_changes"]
            )
        )
        self.assertTrue(
            any(
                change["kind"] == "piece"
                and change["id"].endswith("/field/hit_points")
                and change["currency"] == "current"
                for change in event["currency_changes"]
            )
        )

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_source_transaction_precedes_every_event_that_uses_its_state(self) -> None:
        reader = PausingApplyReader(load_map(MAP_PATH))
        coordinator, recorder = self.coordinator(reader, source_timeout=1.0)
        try:
            coordinator.handle(input_message("read_collection"))
            source_thread = threading.Thread(target=coordinator.handle, args=(fixture(),))
            source_thread.start()
            self.assertTrue(reader.applied.wait(1))
            time.sleep(0.05)
            reader.release.set()
            source_thread.join(1)
            recorder.wait_for("utterance_terminal")
        finally:
            reader.release.set()
            coordinator.close()

        source = next(
            event for event in recorder.events if event["type"] == "source_transaction"
        )
        checkpoint = next(
            event for event in recorder.events if event["type"] == "state_checkpoint"
        )
        self.assertLess(source["sequence"], checkpoint["sequence"])

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_checkpoint_publication_precedes_a_newer_source_transaction(self) -> None:
        reader = PausingReadReader(load_map(MAP_PATH))
        coordinator, recorder = self.coordinator(reader, source_timeout=1.0)
        updated = deepcopy(fixture())
        updated["sequence"] = 2
        updated["transaction_id"] = "xeen-test-run-1:transaction:2"
        errors: list[BaseException] = []

        def publish_update() -> None:
            try:
                coordinator.handle(updated)
            except BaseException as error:
                errors.append(error)

        try:
            coordinator.handle(fixture())
            coordinator.handle(input_message("read_collection"))
            self.assertTrue(reader.captured.wait(1))
            source_thread = threading.Thread(target=publish_update)
            source_thread.start()
            time.sleep(0.05)
            reader.release.set()
            source_thread.join(1)
            recorder.wait_for("utterance_terminal")
        finally:
            reader.release.set()
            coordinator.close()

        self.assertFalse(source_thread.is_alive())
        self.assertEqual(errors, [])
        checkpoint = next(
            event for event in recorder.events if event["type"] == "state_checkpoint"
        )
        newer_source = next(
            event
            for event in recorder.events
            if event["type"] == "source_transaction"
            and event["source_sequence"] == 2
        )
        self.assertLess(checkpoint["sequence"], newer_source["sequence"])

    @patch("blazon.runtime.SpeakerClient", StopAwareSpeakerClient)
    def test_stop_reaches_reader_and_speaker_while_legacy_diagnostics_block(self) -> None:
        reader = Reader(load_map(MAP_PATH))
        diagnostics = BlockingLegacyDiagnostics()
        coordinator = RuntimeCoordinator(
            reader,
            "/unused/speaker.sock",
            diagnostics=diagnostics,
            generation_clock=lambda: 0,
        )
        updated = deepcopy(fixture())
        updated["sequence"] = 2
        updated["transaction_id"] = "xeen-test-run-1:transaction:2"
        errors: list[BaseException] = []

        def handle(message: dict) -> None:
            try:
                coordinator.handle(message)
            except BaseException as error:
                errors.append(error)

        try:
            coordinator.handle(fixture())
            source_thread = threading.Thread(target=handle, args=(updated,))
            source_thread.start()
            self.assertTrue(diagnostics.entered.wait(1))
            stop_thread = threading.Thread(
                target=handle,
                args=(input_message("stop", number=2),),
            )
            stop_thread.start()
            self.assertTrue(StopAwareSpeakerClient.stopped.wait(0.2))
            self.assertEqual(reader.cancellation_cutoff, 1)
        finally:
            diagnostics.release.set()
            source_thread.join(1)
            stop_thread.join(1)
            coordinator.close()

        self.assertFalse(source_thread.is_alive())
        self.assertFalse(stop_thread.is_alive())
        self.assertEqual(errors, [])

    @patch("blazon.runtime.SpeakerClient", BlockingStopSpeakerClient)
    def test_stop_receipt_precedes_the_command_terminal_it_causes(self) -> None:
        recorder = EventRecorder()
        observation = ObservationSession(
            session_metadata(),
            diagnostics=recorder,
            session_id="session:stop-causality",
        )
        coordinator = RuntimeCoordinator(
            Reader(load_map(MAP_PATH)),
            "/unused/speaker.sock",
            source_timeout=1.0,
            observation=observation,
        )
        errors: list[BaseException] = []

        def stop() -> None:
            try:
                coordinator.handle(input_message("stop", number=2))
            except BaseException as error:
                errors.append(error)

        try:
            coordinator.handle(input_message("read_collection"))
            stop_thread = threading.Thread(target=stop)
            stop_thread.start()
            self.assertTrue(BlockingStopSpeakerClient.entered.wait(1))
            cancelled = recorder.wait_for("command_terminal")
            BlockingStopSpeakerClient.release.set()
            stop_thread.join(1)
        finally:
            BlockingStopSpeakerClient.release.set()
            coordinator.close()

        self.assertFalse(stop_thread.is_alive())
        self.assertEqual(errors, [])
        receipt = next(
            event
            for event in recorder.events
            if event["type"] == "command_received" and event["verb"] == "stop"
        )
        self.assertEqual(cancelled["reason"], "stopped_before_source")
        self.assertLess(receipt["sequence"], cancelled["sequence"])

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_close_cannot_accept_a_command_behind_the_worker_sentinel(self) -> None:
        coordinator, recorder = self.coordinator()
        coordinator.handle(fixture())
        commander = PausingCommander(coordinator.commander)
        coordinator.commander = commander
        errors: list[BaseException] = []

        def handle() -> None:
            try:
                coordinator.handle(input_message("read_collection"))
            except BaseException as error:
                errors.append(error)

        handle_thread = threading.Thread(target=handle)
        close_thread = threading.Thread(target=coordinator.close)
        handle_thread.start()
        self.assertTrue(commander.normalized.wait(1))
        close_thread.start()
        time.sleep(0.05)
        commander.release.set()
        handle_thread.join(1)
        close_thread.join(2)

        self.assertFalse(handle_thread.is_alive())
        self.assertFalse(close_thread.is_alive())
        self.assertEqual(errors, [])
        kinds = [event["type"] for event in recorder.events]
        self.assertLess(kinds.index("command_terminal"), kinds.index("session_end"))

    @patch("blazon.runtime.SpeakerClient", BlockingTerminalSpeakerClient)
    def test_shutdown_timeout_can_retry_and_records_incomplete_session_end(self) -> None:
        coordinator, recorder = self.coordinator()
        coordinator.handle(fixture())
        coordinator.handle(input_message("read_collection"))
        self.assertTrue(BlockingTerminalSpeakerClient.entered.wait(1))

        with self.assertRaisesRegex(TimeoutError, "Utterance waiter"):
            coordinator.close()
        self.assertFalse(
            any(event["type"] == "session_end" for event in recorder.events)
        )

        BlockingTerminalSpeakerClient.release.set()
        recorder.wait_for("utterance_terminal")
        coordinator.close()
        ended = recorder.wait_for("session_end")

        self.assertEqual(ended["status"], "incomplete")
        self.assertEqual(ended["reason"], "runtime_shutdown_timeout")

    @patch("blazon.runtime.SpeakerClient", BlockingStopSpeakerClient)
    def test_hung_stop_does_not_hold_lifecycle_lock_unboundedly(self) -> None:
        coordinator, recorder = self.coordinator()
        errors: list[BaseException] = []

        def stop() -> None:
            try:
                coordinator.handle(input_message("stop"))
            except BaseException as error:
                errors.append(error)

        stop_thread = threading.Thread(target=stop)
        stop_thread.start()
        self.assertTrue(BlockingStopSpeakerClient.entered.wait(1))

        started = time.monotonic()
        with self.assertRaisesRegex(TimeoutError, "input handler"):
            coordinator.close()
        self.assertLess(time.monotonic() - started, 3)
        with self.assertRaisesRegex(RuntimeError, "closed"):
            coordinator.handle(input_message("read_collection"))

        BlockingStopSpeakerClient.release.set()
        stop_thread.join(1)
        self.assertFalse(stop_thread.is_alive())
        self.assertEqual(errors, [])
        coordinator.close()
        ended = recorder.wait_for("session_end")
        self.assertEqual(ended["status"], "incomplete")

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_currency_changes_describe_committed_state_not_intermediate_operations(self) -> None:
        coordinator, recorder = self.coordinator()
        transaction = deepcopy(fixture())
        replacement = next(
            operation
            for operation in transaction["operations"]
            if operation["op"] == "replace"
        )
        lifetime = replacement["collection"]["lifetime"]
        transaction["operations"].append(
            {"op": "end_lifetime", "lifetime": deepcopy(lifetime)}
        )
        try:
            coordinator.handle(transaction)
            recorder.wait_for("source_transaction")
        finally:
            coordinator.close()

        event = next(
            item for item in recorder.events if item["type"] == "source_transaction"
        )
        self.assertFalse(
            any(
                change["kind"] == "piece"
                and change["currency"] == "current"
                and change.get("lifetime") == lifetime["id"]
                for change in event["currency_changes"]
            )
        )
        self.assertTrue(
            any(
                change["kind"] == "lifetime" and change["currency"] == "expired"
                for change in event["currency_changes"]
            )
        )

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_malformed_source_transaction_records_retired_currency(self) -> None:
        coordinator, recorder = self.coordinator()
        malformed = deepcopy(fixture())
        malformed["source_run"] = "xeen-test-run-2"
        malformed.pop("transaction_id")
        try:
            coordinator.handle(fixture())
            with self.assertRaisesRegex(ValueError, "transaction_id"):
                coordinator.handle(malformed)
        finally:
            coordinator.close()

        transactions = [
            event for event in recorder.events if event["type"] == "source_transaction"
        ]
        self.assertEqual(len(transactions), 2)
        rejected = transactions[-1]
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(rejected["source_run"], "xeen-test-run-2")
        self.assertIsNone(rejected["transaction_id"])
        self.assertTrue(
            any(
                change["currency"] == "superseded"
                and change["source_run"] == "xeen-test-run-1"
                for change in rejected["currency_changes"]
            )
        )
        self.assertFalse(
            any(
                change["currency"] == "expired"
                for change in rejected["currency_changes"]
            )
        )

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_runtime_error_is_visible_and_does_not_kill_later_observation(self) -> None:
        coordinator, recorder = self.coordinator(FaultingReader(load_map(MAP_PATH)))
        try:
            coordinator.handle(input_message("read_collection"))
            error = recorder.wait_for("runtime_error")
            coordinator.handle(fixture())
            transaction = recorder.wait_for("source_transaction")
        finally:
            coordinator.close()

        self.assertEqual(error["command_id"], "command:xeen-test-run-1:input:1")
        self.assertIn("reader exploded", error["error"])
        self.assertEqual(transaction["status"], "applied")

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_unsafe_journal_path_fails_observation_closed_while_speech_continues(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "unsafe"
            root.mkdir(mode=0o700)
            root.chmod(0o755)
            recorder = EventRecorder()
            observation = ObservationSession(
                session_metadata(),
                root=root,
                diagnostics=recorder,
                session_id="session:unsafe-runtime",
                strict=False,
            )
            coordinator = RuntimeCoordinator(
                Reader(load_map(MAP_PATH)),
                "/unused/speaker.sock",
                observation=observation,
            )
            try:
                journal_failure = recorder.wait_for("journal_unhealthy")
                coordinator.handle(fixture())
                coordinator.handle(input_message("read_collection"))
                terminal = recorder.wait_for("utterance_terminal")
            finally:
                coordinator.close()

        start = next(event for event in recorder.events if event["type"] == "session_start")
        self.assertFalse(observation.healthy)
        self.assertEqual(start["journal_status"], "unhealthy")
        self.assertIn("mode 0700", journal_failure["reason"])
        self.assertEqual(terminal["status"], "spoken")

    @patch("blazon.runtime.SpeakerClient", FakeSpeakerClient)
    def test_event_serialization_failure_does_not_suppress_speech(self) -> None:
        coordinator, recorder = self.coordinator()
        transaction = deepcopy(fixture())
        character = next(
            piece
            for operation in transaction["operations"]
            if operation["op"] == "upsert"
            for piece in operation["pieces"]
            if piece["kind"] == "character"
        )
        character["value"]["text"] = "Bors\ud800"
        try:
            coordinator.handle(transaction)
            coordinator.handle(input_message("read_collection"))
            deadline = time.monotonic() + 1
            while not FakeSpeakerClient.sent_messages and time.monotonic() < deadline:
                time.sleep(0.001)
            self.assertTrue(FakeSpeakerClient.sent_messages)
        finally:
            coordinator.close()

        self.assertTrue(
            FakeSpeakerClient.sent_messages[0]["text"].startswith("Bors\ud800")
        )
        self.assertFalse(
            any(event["type"] == "runtime_error" for event in recorder.events)
        )
        ended = next(event for event in recorder.events if event["type"] == "session_end")
        self.assertEqual(ended["status"], "incomplete")
        self.assertEqual(ended["reason"], "observation_event_serialization_failure")


if __name__ == "__main__":
    unittest.main()
