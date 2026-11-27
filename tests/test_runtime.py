from __future__ import annotations

import io
import json
import socket
import tempfile
import threading
import time
import tomllib
import unittest
from pathlib import Path

import blazon.runtime as runtime_module

from blazon.map_loader import load_map, load_map_data
from blazon.protocol import Command, TerminalStatus
from blazon.reader import Reader
from blazon.runtime import (
    DEFAULT_MAPS_ROOT,
    Commander,
    RuntimeCoordinator,
    RuntimeProtocolError,
    SourceSocketServer,
    StopBoundary,
)
from blazon.speaker import (
    DeliveryController,
    DeliveryRequest,
    LogBackend,
    SpeakerServer,
)


ROOT = Path(__file__).resolve().parents[1]
MAP_PATH = ROOT / "blazon" / "maps" / "world-of-xeen" / "character-info.json"
FIXTURE_PATH = ROOT / "blazon" / "fixtures" / "xeen-character-info.phase1.json"


def fixture() -> dict:
    with FIXTURE_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


class Diagnostics:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.condition = threading.Condition()

    def __call__(self, message) -> None:
        with self.condition:
            self.messages.append(dict(message))
            self.condition.notify_all()

    def wait_for(self, message_type: str, timeout: float = 2.0) -> dict:
        deadline = time.monotonic() + timeout
        with self.condition:
            while True:
                for message in self.messages:
                    if message.get("type") == message_type:
                        return message
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.fail(message_type)
                self.condition.wait(remaining)

    def fail(self, message_type: str) -> None:
        raise AssertionError(
            f"did not receive diagnostic {message_type!r}; got {self.messages!r}"
        )


class RuntimeTests(unittest.TestCase):
    def test_commander_scoped_stop_advances_generation_without_becoming_global(self) -> None:
        commander = Commander()
        boundary = commander.normalize(
            {
                "type": "input",
                "action": "stop",
                "category": "cultist.interaction",
                "source_run": "cultist-run",
                "input_id": "cultist-run:input:1",
            }
        )
        self.assertEqual(
            boundary,
            StopBoundary(
                "stop:cultist-run:input:1", 1, "cultist.interaction"
            ),
        )
        command = commander.normalize(
            {
                "type": "input",
                "action": "read_collection",
                "source_run": "cultist-run",
                "input_id": "cultist-run:input:2",
            }
        )
        self.assertIsInstance(command, Command)
        self.assertEqual(command.generation, 1)
        self.assertIsNone(command.category)

        scoped = commander.normalize(
            {
                "type": "input",
                "action": "read_collection",
                "category": "cultist.interaction",
                "source_run": "cultist-run",
                "input_id": "cultist-run:input:3",
            }
        )
        self.assertIsInstance(scoped, Command)
        self.assertEqual(scoped.category, "cultist.interaction")

        with self.assertRaisesRegex(RuntimeProtocolError, "read_collection or stop"):
            commander.normalize(
                {
                    "type": "input",
                    "action": "mark",
                    "category": "cultist.event",
                    "source_run": "cultist-run",
                    "input_id": "cultist-run:input:4",
                }
            )

    def test_commander_clock_floors_sibling_creation_paths_and_stops(self) -> None:
        now = [10]
        commander = Commander(lambda: now[0])
        read = commander.normalize(
            {
                "type": "input",
                "action": "read_collection",
                "source_run": "run",
                "input_id": "read-before",
            }
        )
        self.assertEqual(read.generation, 10)
        self.assertEqual(commander.creation_generation(), 10)

        now[0] = 20
        stop = commander.normalize(
            {
                "type": "input",
                "action": "stop",
                "source_run": "run",
                "input_id": "stop",
            }
        )
        self.assertEqual(stop.cutoff, 20)

        now[0] = 30
        fresh = commander.normalize(
            {
                "type": "input",
                "action": "read_collection",
                "source_run": "run",
                "input_id": "read-after",
            }
        )
        self.assertEqual(fresh.generation, 30)
        self.assertEqual(commander.creation_generation(), 30)

    def test_phase1_runtime_data_is_declared_inside_the_package(self) -> None:
        with (ROOT / "pyproject.toml").open("rb") as handle:
            package_data = tomllib.load(handle)["tool"]["setuptools"]["package-data"]

        self.assertEqual(DEFAULT_MAPS_ROOT, MAP_PATH.parents[1])
        self.assertTrue(MAP_PATH.is_file())
        self.assertTrue(FIXTURE_PATH.is_file())
        self.assertEqual(
            set(package_data["blazon"]),
            {"maps/*/*.json", "fixtures/*.json"},
        )

    def test_disabled_observation_preserves_unwrapped_phase1_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            diagnostics = Diagnostics()
            speaker_path = Path(directory) / "speaker.sock"
            with SpeakerServer(speaker_path, LogBackend()):
                coordinator = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)),
                    speaker_path,
                    diagnostics=diagnostics,
                )
                try:
                    coordinator.handle(fixture())
                    transaction = diagnostics.wait_for("source_transaction")
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "read_collection",
                            "source_run": "xeen-test-run-1",
                            "input_id": "xeen-test-run-1:input:read",
                        }
                    )
                    terminal = diagnostics.wait_for("utterance_terminal")
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "stop",
                            "source_run": "xeen-test-run-1",
                            "input_id": "xeen-test-run-1:input:stop",
                        }
                    )
                    stopped = diagnostics.wait_for("stop")
                finally:
                    coordinator.close()

        self.assertEqual(
            transaction,
            {
                "type": "source_transaction",
                "status": "applied",
                "source_run": "xeen-test-run-1",
                "sequence": 1,
                "transaction_id": "xeen-test-run-1:transaction:1",
                "reason": None,
            },
        )
        self.assertEqual(stopped["type"], "stop")
        self.assertEqual(set(terminal), {"type", "accepted", "trace"})
        self.assertEqual(
            set(terminal["trace"]),
            {
                "source_run",
                "source_sequences",
                "source_transactions",
                "contributing_pieces",
                "structure",
                "voice_map",
                "voice_rule",
                "command_id",
                "trigger_id",
                "batch_id",
                "utterance_id",
                "cancellation_generation",
                "terminal_status",
                "terminal_reason",
            },
        )
        self.assertFalse(
            any(
                message["type"]
                in {
                    "session_start",
                    "command_received",
                    "stop_completed",
                }
                for message in diagnostics.messages
            )
        )

    def test_observation_stderr_keeps_only_legacy_diagnostic_shapes(self) -> None:
        output = io.StringIO()
        diagnostics = runtime_module._observation_diagnostics(output)

        diagnostics(
            {
                "type": "state_checkpoint",
                "view": {"private": "full-checkpoint-secret"},
            }
        )
        diagnostics(
            {
                "type": "utterance_intended",
                "speaker_message": {"text": "full-speech-secret"},
            }
        )
        diagnostics(
            {
                "type": "utterance_terminal",
                "accepted": True,
                "trace": {
                    "checkpoint_id": "observer-only-checkpoint",
                    "terminal_status": "spoken",
                },
            }
        )

        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        terminal = json.loads(lines[0])
        self.assertEqual(terminal["type"], "utterance_terminal")
        self.assertEqual(terminal["trace"], {"terminal_status": "spoken"})
        self.assertNotIn("full-checkpoint-secret", output.getvalue())
        self.assertNotIn("full-speech-secret", output.getvalue())

        diagnostics(
            {
                "type": "journal_unhealthy",
                "reason": "OSError: disk full",
            }
        )
        journal = json.loads(output.getvalue().splitlines()[-1])
        self.assertEqual(
            journal,
            {
                "type": "journal_unhealthy",
                "reason": "OSError: disk full",
            },
        )

    def test_xeen_server_retries_coordinator_close_after_timeout(self) -> None:
        class RetryCoordinator:
            def __init__(self) -> None:
                self.close_calls = 0

            def close(self) -> None:
                self.close_calls += 1
                if self.close_calls == 1:
                    raise TimeoutError("not yet")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "xeen.sock"
            coordinator = RetryCoordinator()
            server = SourceSocketServer(path, coordinator)

            with self.assertRaisesRegex(TimeoutError, "not yet"):
                server.close()
            self.assertFalse(path.exists())
            server.close()

        self.assertEqual(coordinator.close_calls, 2)

    def test_bad_datagram_is_diagnosed_without_stopping_the_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            speaker_path = Path(directory) / "speaker.sock"
            xeen_path = Path(directory) / "xeen.sock"
            backend = LogBackend()
            diagnostics = Diagnostics()
            with SpeakerServer(speaker_path, backend):
                coordinator = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)), speaker_path, diagnostics=diagnostics
                )
                server = SourceSocketServer(xeen_path, coordinator)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                sender = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                try:
                    sender.sendto(b"{", str(xeen_path))
                    error = diagnostics.wait_for("input_error")
                    sender.sendto(json.dumps(fixture()).encode("utf-8"), str(xeen_path))
                    sender.sendto(
                        json.dumps(
                            {
                                "type": "input",
                                "action": "read_collection",
                                "source_run": "xeen-test-run-1",
                                "input_id": "xeen-test-run-1:input:1",
                            }
                        ).encode("utf-8"),
                        str(xeen_path),
                    )
                    terminal = diagnostics.wait_for("utterance_terminal")
                finally:
                    sender.close()
                    server.close()
                    thread.join(1)
            self.assertIn("invalid Source JSON", error["error"])
            self.assertEqual(terminal["trace"]["terminal_status"], "spoken")

    def test_xeen_datagram_socket_reaches_reader_and_speaker_socket(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            speaker_path = Path(directory) / "speaker.sock"
            xeen_path = Path(directory) / "xeen.sock"
            backend = LogBackend()
            diagnostics = Diagnostics()
            with SpeakerServer(speaker_path, backend):
                coordinator = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)), speaker_path, diagnostics=diagnostics
                )
                server = SourceSocketServer(xeen_path, coordinator)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                sender = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                try:
                    sender.sendto(json.dumps(fixture()).encode("utf-8"), str(xeen_path))
                    sender.sendto(
                        json.dumps(
                            {
                                "type": "input",
                                "action": "read_collection",
                                "source_run": "xeen-test-run-1",
                                "input_id": "xeen-test-run-1:input:1",
                            }
                        ).encode("utf-8"),
                        str(xeen_path),
                    )
                    terminal = diagnostics.wait_for("utterance_terminal")
                finally:
                    sender.close()
                    server.close()
                    thread.join(1)
            self.assertEqual(terminal["trace"]["terminal_status"], "spoken")
            self.assertEqual(len(backend.records), 1)

    def test_real_transaction_to_flat_utterance_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            speaker_path = Path(directory) / "speaker.sock"
            backend = LogBackend()
            diagnostics = Diagnostics()
            with SpeakerServer(speaker_path, backend):
                coordinator = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)), speaker_path, diagnostics=diagnostics
                )
                try:
                    coordinator.handle(fixture())
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "read_collection",
                            "source_run": "xeen-test-run-1",
                            "input_id": "xeen-test-run-1:input:1",
                        }
                    )
                    terminal = diagnostics.wait_for("utterance_terminal")
                finally:
                    coordinator.close()
            self.assertTrue(terminal["accepted"])
            self.assertEqual(terminal["trace"]["terminal_status"], "spoken")
            self.assertEqual(len(backend.records), 1)
            self.assertTrue(backend.records[0]["text"].startswith("Bors. Level 6."))

    def test_runtime_seeds_live_cutoff_and_its_stop_rejects_older_intent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            speaker_path = Path(directory) / "speaker.sock"
            backend = LogBackend()
            diagnostics = Diagnostics()
            with SpeakerServer(
                speaker_path, backend, generation_clock=lambda: 0
            ) as server:
                server.controller.stop(5)
                reader = Reader(load_map(MAP_PATH))
                coordinator = RuntimeCoordinator(
                    reader,
                    speaker_path,
                    diagnostics=diagnostics,
                    generation_clock=lambda: 0,
                )
                try:
                    self.assertEqual(coordinator.commander.generation, 5)
                    coordinator.handle(fixture())
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "read_collection",
                            "source_run": "xeen-test-run-1",
                            "input_id": "xeen-test-run-1:input:1",
                        }
                    )
                    terminal = diagnostics.wait_for("utterance_terminal")
                    old_command = coordinator.commander.normalize(
                        {
                            "type": "input",
                            "action": "read_collection",
                            "source_run": "xeen-test-run-1",
                            "input_id": "xeen-test-run-1:input:2",
                        }
                    )
                    self.assertIsInstance(old_command, Command)
                    old_intent = reader.read(old_command).intent
                    self.assertIsNotNone(old_intent)
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "stop",
                            "source_run": "xeen-test-run-1",
                            "input_id": "xeen-test-run-1:input:3",
                        }
                    )
                    late = server.controller.deliver(
                        DeliveryRequest.from_message(old_intent.as_message())
                    )
                finally:
                    coordinator.close()

            self.assertEqual(terminal["trace"]["terminal_status"], "spoken")
            self.assertEqual(len(backend.records), 1)
            self.assertFalse(late.accepted)
            self.assertEqual(late.wait().reason, "stopped_generation")

    def test_runtime_adopts_speaker_normalized_cutoff_from_another_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            speaker_path = Path(directory) / "speaker.sock"
            diagnostics = Diagnostics()
            with SpeakerServer(
                speaker_path, LogBackend(), generation_clock=lambda: 0
            ) as server:
                reader = Reader(load_map(MAP_PATH))
                coordinator = RuntimeCoordinator(
                    reader,
                    speaker_path,
                    diagnostics=diagnostics,
                    generation_clock=lambda: 0,
                )
                try:
                    # This category stop represents another already-running
                    # game runtime advancing the shared Speaker after our hello.
                    server.controller.stop(5, "cultist.interaction")
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "stop",
                            "source_run": "xeen-test-run-1",
                            "input_id": "xeen-test-run-1:input:1",
                        }
                    )
                    stopped = diagnostics.wait_for("stop")
                finally:
                    coordinator.close()

            self.assertEqual(stopped["cancellation_generation"], 6)
            self.assertEqual(coordinator.commander.generation, 6)
            self.assertEqual(reader.cancellation_cutoff, 6)

    def test_stop_after_reader_emission_before_speaker_receipt_rejects_old_intent(self) -> None:
        reader = Reader(load_map(MAP_PATH))
        reader.apply_transaction(fixture())
        intent = reader.read(Command("command:read-1", "read_collection", 0)).intent
        backend = LogBackend()
        controller = DeliveryController(backend)
        try:
            reader.abandon_before(1)
            controller.stop(1)
            ticket = controller.deliver(DeliveryRequest.from_message(intent.as_message()))
            terminal = ticket.wait()
            trace = reader.terminal(intent, terminal)
        finally:
            controller.close()
        self.assertFalse(ticket.accepted)
        self.assertEqual(terminal.status, TerminalStatus.REJECTED)
        self.assertEqual(terminal.reason, "stopped_generation")
        self.assertEqual(trace.terminal_status, TerminalStatus.REJECTED)
        self.assertEqual(backend.records, [])

    def test_stop_after_automatic_evaluation_before_handoff_rejects_late_arrival(self) -> None:
        with MAP_PATH.open(encoding="utf-8") as handle:
            map_data = json.load(handle)
        map_data["voice"]["trigger"] = "automatic"
        map_data["voice"]["category"] = "cultist.event"
        reader = Reader(load_map_data(map_data))
        reader.apply_transaction(fixture())
        intent = reader.read(
            Command("automatic:event", "read_collection", 0),
            explicit=False,
            trigger_id="transaction:event",
        ).intent
        self.assertIsNotNone(intent)
        self.assertEqual(intent.lineage.cancellation_generation, 0)

        backend = LogBackend()
        controller = DeliveryController(backend)
        try:
            reader.abandon_before(1, "cultist.event")
            controller.stop(1, "cultist.event")
            ticket = controller.deliver(
                DeliveryRequest.from_message(intent.as_message())
            )
            terminal = ticket.wait()
            trace = reader.terminal(intent, terminal)
        finally:
            controller.close()
        self.assertFalse(ticket.accepted)
        self.assertEqual(terminal.status, TerminalStatus.REJECTED)
        self.assertEqual(terminal.reason, "stopped_generation")
        self.assertEqual(terminal.cancellation_generation, 0)
        self.assertEqual(trace.terminal_status, TerminalStatus.REJECTED)
        self.assertEqual(backend.records, [])

    def test_stopped_late_source_response_is_diagnostic_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            speaker_path = Path(directory) / "speaker.sock"
            backend = LogBackend()
            diagnostics = Diagnostics()
            with SpeakerServer(speaker_path, backend):
                coordinator = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)),
                    speaker_path,
                    source_timeout=0.5,
                    diagnostics=diagnostics,
                )
                try:
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "read_collection",
                            "source_run": "xeen-test-run-1",
                            "input_id": "xeen-test-run-1:input:1",
                        }
                    )
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "stop",
                            "source_run": "xeen-test-run-1",
                            "input_id": "xeen-test-run-1:input:2",
                        }
                    )
                    coordinator.handle(fixture())
                    terminal = diagnostics.wait_for("command_terminal")
                finally:
                    coordinator.close()
            self.assertEqual(terminal["status"], "cancelled")
            self.assertIn(terminal["reason"], {"stopped_before_source", "stopped_before_speaker"})
            self.assertEqual(backend.records, [])

    def test_stopped_timeout_is_diagnostic_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            speaker_path = Path(directory) / "speaker.sock"
            backend = LogBackend()
            diagnostics = Diagnostics()
            with SpeakerServer(speaker_path, backend):
                coordinator = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)),
                    speaker_path,
                    source_timeout=0.05,
                    diagnostics=diagnostics,
                )
                try:
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "read_collection",
                            "source_run": "run-with-no-source",
                            "input_id": "i1",
                        }
                    )
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "stop",
                            "source_run": "run-with-no-source",
                            "input_id": "i2",
                        }
                    )
                    terminal = diagnostics.wait_for("command_terminal")
                    time.sleep(0.1)
                finally:
                    coordinator.close()
            self.assertEqual(terminal["status"], "cancelled")
            self.assertEqual(backend.records, [])

    def test_read_is_bound_to_input_source_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            speaker_path = Path(directory) / "speaker.sock"
            backend = LogBackend()
            diagnostics = Diagnostics()
            with SpeakerServer(speaker_path, backend):
                coordinator = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)),
                    speaker_path,
                    source_timeout=0.01,
                    diagnostics=diagnostics,
                )
                try:
                    coordinator.handle(fixture())
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "read_collection",
                            "source_run": "new-scummvm-run",
                            "input_id": "new-scummvm-run:input:1",
                        }
                    )
                    terminal = diagnostics.wait_for("utterance_terminal")
                finally:
                    coordinator.close()

            self.assertIsNone(terminal["trace"]["source_run"])
            self.assertEqual(
                backend.records[0]["text"], "Nothing to read here yet."
            )


if __name__ == "__main__":
    unittest.main()
