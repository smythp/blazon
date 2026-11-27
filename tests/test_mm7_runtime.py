"""The MM7 hover path end to end, where a transaction and not a keypress speaks.

Shaped like what the OpenEnroth bridge sends: one pointer subject for the run,
one complete replace per hover instance, and an end_lifetime when the pointer
leaves that thing. The hover map's Voice is automatic, so these cover
reconvergence after a lost datagram and the currency of an automatic trigger.
"""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from blazon.map_loader import load_map
from blazon.observation import ObservationSession, SessionMetadata
from blazon.protocol import SCHEMA, Command, TerminalStatus
from blazon.reader import Reader
from blazon.runtime import RuntimeCoordinator
from blazon.speaker import LogBackend, SpeakerServer
from blazon.structure import EvidenceError


ROOT = Path(__file__).resolve().parents[1]
MAP_PATH = ROOT / "blazon" / "maps" / "mm7" / "under-pointer.json"
RUN = "mm7-test-run"
COLLECTION_KIND = "mm7.under_pointer.state"
FALLBACK = "Nothing to read here yet."


def subject() -> dict:
    return {
        "id": "mm7/pointer",
        "kind": "pointer",
        "lifetime": {"kind": "game_session", "id": RUN},
        "origin": "Io::Mouse",
        "authority": "game",
        "currency": "current",
        "provenance": {"source": "test"},
        "value": {"type": "text", "text": "pointer"},
    }


def field(instance: str, collection: str, key: str, value: dict) -> dict:
    return {
        "id": f"{instance}/field/{key}",
        "kind": "field",
        "key": key,
        "lifetime": {"kind": "hover_instance", "id": instance},
        "origin": "StatusBar::draw",
        "authority": "game",
        "authority_scope": "collection",
        "currency": "current",
        "provenance": {"source": "test"},
        "relationships": {"collection": collection, "subject": "mm7/pointer"},
        "value": value,
    }


def hover(number: int, text: str, sequence: int, **extra) -> dict:
    """One complete hover instance, as the bridge sends it when the text changes."""
    instance = f"mm7/under-pointer/{number}"
    collection = f"{instance}/state"
    return {
        "type": "transaction",
        "schema": SCHEMA,
        "source_run": RUN,
        "sequence": sequence,
        "transaction_id": transaction_id(sequence),
        "operations": [
            {"op": "upsert", "pieces": [subject()]},
            {
                "op": "replace",
                "collection": {
                    "id": collection,
                    "kind": COLLECTION_KIND,
                    "complete": True,
                    "subject": "mm7/pointer",
                    "lifetime": {"kind": "hover_instance", "id": instance},
                },
                "pieces": [
                    field(
                        instance,
                        collection,
                        "text",
                        {"type": "text", "text": text, "display": text},
                    ),
                    field(
                        instance,
                        collection,
                        "kind",
                        {"type": "enum", "code": "status", "display": "status"},
                    ),
                ],
            },
        ],
        **extra,
    }


def hover_end(number: int, sequence: int) -> dict:
    return {
        "type": "transaction",
        "schema": SCHEMA,
        "source_run": RUN,
        "sequence": sequence,
        "transaction_id": transaction_id(sequence),
        "operations": [
            {
                "op": "end_lifetime",
                "lifetime": {
                    "kind": "hover_instance",
                    "id": f"mm7/under-pointer/{number}",
                },
            }
        ],
    }


def read_input(number: int) -> dict:
    return {
        "type": "input",
        "action": "read_collection",
        "source_run": RUN,
        "input_id": f"{RUN}:input:{number}",
    }


def transaction_id(sequence: int) -> str:
    return f"{RUN}:transaction:{sequence}"


def collection_id(number: int) -> str:
    return f"mm7/under-pointer/{number}/state"


class Recorder:
    """Every runtime event, in publisher order."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.condition = threading.Condition()

    def __call__(self, event: dict) -> None:
        with self.condition:
            self.events.append(dict(event))
            self.condition.notify_all()

    def wait_for(self, timeout: float = 3.0, **fields) -> dict:
        deadline = time.monotonic() + timeout
        with self.condition:
            while True:
                for event in self.events:
                    if all(event.get(key) == value for key, value in fields.items()):
                        return event
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"missing {fields!r}; events={self.events!r}")
                self.condition.wait(remaining)

    def of(self, kind: str) -> list[dict]:
        with self.condition:
            return [event for event in self.events if event.get("type") == kind]


class BlockingBackend:
    """A backend whose utterances do not finish until the test releases them."""

    def __init__(self) -> None:
        self.records: list[dict] = []
        self.operations: list[_BlockingSpeech] = []
        self._blocking = True
        self._lock = threading.Lock()
        self._started = threading.Condition(self._lock)

    def start(self, text: str, category: str) -> _BlockingSpeech:
        operation = _BlockingSpeech()
        with self._started:
            self.records.append({"text": text, "category": category})
            self.operations.append(operation)
            blocking = self._blocking
            self._started.notify_all()
        if not blocking:
            operation.finish()
        return operation

    def wait_for_starts(self, count: int, timeout: float = 5.0) -> None:
        """Wait until the backend, not only the delivery queue, has N items."""
        deadline = time.monotonic() + timeout
        with self._started:
            while len(self.records) < count:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(
                        f"backend started {len(self.records)} utterances, wanted {count}"
                    )
                self._started.wait(remaining)

    def release(self) -> None:
        """Finish what is speaking and stop blocking what follows."""
        with self._lock:
            self._blocking = False
            operations = list(self.operations)
        for operation in operations:
            operation.finish()


class _BlockingSpeech:
    def __init__(self) -> None:
        self.done = threading.Event()
        self.stopped = False

    def wait(self) -> TerminalStatus:
        self.done.wait(5)
        return TerminalStatus.CANCELLED if self.stopped else TerminalStatus.SPOKEN

    def stop(self) -> bool:
        if self.done.is_set():
            return False
        self.stopped = True
        self.done.set()
        return True

    def finish(self) -> None:
        self.done.set()


class _ConflictingStructure:
    """A Structure whose evidence contradicts itself every time it is built."""

    def __init__(self, message: str) -> None:
        self.message = message

    def build(self, store) -> None:
        raise EvidenceError(self.message)


class MM7RuntimeCase(unittest.TestCase):
    """One live Speaker over a real socket, one journal that records everything."""

    def runtime(
        self,
        *,
        backend=None,
        reader: Reader | None = None,
        source_timeout: float = 0.2,
    ) -> tuple[RuntimeCoordinator, Recorder, object]:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        backend = LogBackend() if backend is None else backend
        server = SpeakerServer(Path(directory.name) / "speaker.sock", backend)
        server.start()
        self.addCleanup(server.close)
        recorder = Recorder()
        coordinator = RuntimeCoordinator(
            reader if reader is not None else Reader(load_map(MAP_PATH)),
            server.socket_path,
            source_timeout=source_timeout,
            observation=ObservationSession(
                SessionMetadata(
                    target="openenroth-mm7",
                    game="mm7",
                    build_id="test-build",
                    source_version=SCHEMA,
                ),
                diagnostics=recorder,
                session_id="session:mm7-runtime",
            ),
        )
        self.addCleanup(coordinator.close)
        return coordinator, recorder, backend

    def spoken(self, backend) -> list[str]:
        return [record["text"] for record in backend.records]

    def park_next_automatic(
        self, coordinator
    ) -> tuple[threading.Event, threading.Event]:
        parked = threading.Event()
        release = threading.Event()
        run_automatic = coordinator._run_automatic

        def park_once(trigger) -> None:
            coordinator._run_automatic = run_automatic
            parked.set()
            release.wait(5)
            run_automatic(trigger)

        coordinator._run_automatic = park_once
        self.addCleanup(release.set)
        return parked, release


class ReconvergenceTests(MM7RuntimeCase):
    def test_replacing_a_live_hover_ends_the_earlier_one_implicitly(self) -> None:
        # endPopup and endEvent clear the bridge's own state whether or not the
        # end datagram left the socket, and the socket drops rather than blocks.
        # A lost end used to leave two current collections of one kind, which no
        # view can choose between: every later read raised and spoke nothing,
        # and the orphan never expired.
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(hover(1, "Peasant", 1))
        recorder.wait_for(type="utterance_terminal", trigger_id=transaction_id(1))
        coordinator.handle(hover(2, "Door", 2))
        recorder.wait_for(type="utterance_terminal", trigger_id=transaction_id(2))
        coordinator.handle(read_input(1))
        answered = recorder.wait_for(
            type="command_terminal", command_id=f"command:{RUN}:input:1"
        )
        coordinator.close()

        self.assertEqual(answered["status"], "completed")
        self.assertEqual(self.spoken(backend), ["Peasant", "Door", "Door"])
        self.assertEqual(recorder.of("runtime_error"), [])
        applied = recorder.wait_for(
            type="source_transaction", transaction_id=transaction_id(2)
        )
        self.assertIn(
            {
                "kind": "lifetime",
                "id": "mm7/under-pointer/1",
                "currency": "implicit_end",
                "lifetime": "mm7/under-pointer/1",
                "source_run": RUN,
                "source_sequence": 2,
                "transaction_id": transaction_id(2),
            },
            applied["currency_changes"],
        )
        self.assertIn(
            ("collection", collection_id(1), "expired"),
            [
                (change["kind"], change["id"], change["currency"])
                for change in applied["currency_changes"]
            ],
        )

    def test_a_hover_cycle_still_ends_and_replaces_in_the_ordinary_way(self) -> None:
        # The implicit end must not swallow the announced one: a clean
        # end-then-replace cycle keeps naming the lifetime it expired.
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(hover(1, "Peasant", 1))
        recorder.wait_for(type="utterance_terminal", trigger_id=transaction_id(1))
        coordinator.handle(hover_end(1, 2))
        coordinator.handle(hover(2, "Chest", 3))
        recorder.wait_for(type="utterance_terminal", trigger_id=transaction_id(3))
        coordinator.close()

        self.assertEqual(self.spoken(backend), ["Peasant", "Chest"])
        ended = recorder.wait_for(
            type="source_transaction", transaction_id=transaction_id(2)
        )
        self.assertIn(
            ("lifetime", "mm7/under-pointer/1", "expired"),
            [
                (change["kind"], change["id"], change["currency"])
                for change in ended["currency_changes"]
            ],
        )
        replaced = recorder.wait_for(
            type="source_transaction", transaction_id=transaction_id(3)
        )
        self.assertEqual(
            [
                change
                for change in replaced["currency_changes"]
                if change["currency"] == "implicit_end"
            ],
            [],
        )

    def test_evidence_that_contradicts_itself_is_named_unavailable_not_a_fault(
        self,
    ) -> None:
        # An EvidenceError raised while building a view says the evidence
        # cannot be read, not that the runtime broke. An explicit ask is
        # answered audibly and the journal keeps the condition; an automatic
        # trigger records the same condition and stays silent.
        reader = Reader(load_map(MAP_PATH))
        message = f"expected one current complete collection of kind {COLLECTION_KIND!r}, found 2"
        for identity in reader._structures:
            reader._structures[identity] = _ConflictingStructure(message)
        coordinator, recorder, backend = self.runtime(reader=reader)

        coordinator.handle(hover(1, "Peasant", 1))
        automatic = recorder.wait_for(
            type="automatic_outcome", trigger_id=transaction_id(1)
        )
        coordinator.handle(read_input(1))
        recorder.wait_for(type="command_terminal", command_id=f"command:{RUN}:input:1")
        coordinator.close()

        self.assertEqual((automatic["status"], automatic["reason"]), ("unavailable", message))
        explicit = recorder.wait_for(
            type="command_outcome", command_id=f"command:{RUN}:input:1"
        )
        self.assertEqual((explicit["status"], explicit["reason"]), ("unavailable", message))
        self.assertEqual(self.spoken(backend), [FALLBACK])
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_an_explicit_ask_is_answered_audibly_even_when_the_read_faults(self) -> None:
        # A runtime fault is not an answer. Without the fallback here, F4 is
        # indistinguishable from a keypress the runtime never received.
        class FaultingReader(Reader):
            def wait_for_collection(self, command, timeout):
                raise RuntimeError("reader exploded")

        coordinator, recorder, backend = self.runtime(
            reader=FaultingReader(load_map(MAP_PATH))
        )

        coordinator.handle(read_input(1))
        terminal = recorder.wait_for(
            type="command_terminal", command_id=f"command:{RUN}:input:1"
        )
        recorder.wait_for(
            type="utterance_terminal", command_id=f"command:{RUN}:input:1"
        )
        coordinator.close()

        self.assertEqual((terminal["status"], terminal["reason"]), ("runtime_error", "reader exploded"))
        self.assertEqual(
            recorder.wait_for(type="runtime_error")["error"], "reader exploded"
        )
        self.assertEqual(self.spoken(backend), [FALLBACK])

    def test_resync_applies_its_state_and_causes_no_speech(self) -> None:
        # The bridge sends one before every input datagram so a runtime that
        # started under a running game holds what is already on screen. It
        # restates rather than reports a transition, so nothing speaks for it.
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(hover(1, "Peasant", 1))
        recorder.wait_for(type="utterance_terminal", trigger_id=transaction_id(1))
        coordinator.handle(hover(1, "Chest", 2, resync=True))
        recorder.wait_for(type="source_transaction", transaction_id=transaction_id(2))
        coordinator.handle(read_input(1))
        recorder.wait_for(type="command_terminal", command_id=f"command:{RUN}:input:1")
        coordinator.close()

        # "Chest" is spoken only by the explicit read, which proves the resync
        # reached the store without raising a trigger of its own.
        self.assertEqual(self.spoken(backend), ["Peasant", "Chest"])
        self.assertEqual(
            [event["trigger_id"] for event in recorder.of("automatic_trigger")],
            [transaction_id(1)],
        )

    def test_resync_is_the_baseline_for_a_run_this_store_joined_late(self) -> None:
        reader = Reader(load_map(MAP_PATH))
        rejoin = hover(4, "Peasant", 87, resync=True)

        result = reader.apply_transaction(rejoin)

        self.assertEqual((result.status, result.reason), ("applied", "late_initial_sync"))
        self.assertEqual(reader.automatic_triggers(rejoin), ())
        read = reader.read(
            Command("command:rejoined", "read_collection", 0, source_run=RUN)
        )
        self.assertEqual(read.intent.text, "Peasant")


class AutomaticEvaluationTests(MM7RuntimeCase):
    def test_triggers_queued_behind_a_blocked_worker_speak_only_the_last(self) -> None:
        # An automatic trigger carries no view, so a trigger that waits while
        # the worker is busy used to read whatever had become current by the
        # time it ran. Three hovers behind one parked trigger spoke the newest
        # text three times, attributed in the journal to transactions that did
        # not cause it. Only the transaction that caused the current state
        # speaks; the others record that their occurrence is over.
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())

        coordinator.handle(hover(1, "A", 1))
        recorder.wait_for(type="speaker_accepted", trigger_id=transaction_id(1))
        coordinator.handle(read_input(1))
        recorder.wait_for(
            type="speaker_accepted", command_id=f"command:{RUN}:input:1"
        )
        worker_parked, worker_release = self.park_next_automatic(coordinator)
        for sequence, text in ((2, "B"), (3, "C"), (4, "D")):
            coordinator.handle(hover(sequence, text, sequence))
            if sequence == 2:
                self.assertTrue(worker_parked.wait(1))
        worker_release.set()
        backend.release()
        recorder.wait_for(type="utterance_terminal", trigger_id=transaction_id(4))
        coordinator.close()

        intended = recorder.wait_for(
            type="utterance_intended", trigger_id=transaction_id(4)
        )

        self.assertEqual(
            [
                (event["trigger_id"], event["status"])
                for event in recorder.of("automatic_outcome")
            ],
            [(transaction_id(2), "superseded"), (transaction_id(3), "superseded")],
        )
        self.assertEqual(self.spoken(backend), ["A", "A", "D"])
        self.assertEqual(intended["speaker_message"]["text"], "D")
        self.assertEqual(
            intended["speaker_message"]["trace"]["source_transactions"],
            [transaction_id(4)],
        )
        self.assertEqual(
            [
                event["trigger_id"]
                for event in recorder.of("utterance_intended")
                if event["trigger_id"] is not None
            ],
            [transaction_id(1), transaction_id(4)],
        )

    def test_same_id_replaces_queued_behind_a_blocked_worker_speak_only_the_last(
        self,
    ) -> None:
        # A collection id can stay stable for the lifetime of a popup, message,
        # or focus while complete replaces update its content. Identity alone
        # cannot tell which transaction installed the view a trigger reads.
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())

        coordinator.handle(hover(1, "A", 1))
        recorder.wait_for(type="speaker_accepted", trigger_id=transaction_id(1))
        coordinator.handle(read_input(1))
        recorder.wait_for(
            type="speaker_accepted", command_id=f"command:{RUN}:input:1"
        )
        worker_parked, worker_release = self.park_next_automatic(coordinator)
        coordinator.handle(hover(1, "B", 2))
        self.assertTrue(worker_parked.wait(1))
        coordinator.handle(hover(1, "C", 3))
        worker_release.set()
        backend.release()
        recorder.wait_for(type="utterance_terminal", trigger_id=transaction_id(3))
        coordinator.close()

        self.assertEqual(
            [
                (event["trigger_id"], event["status"])
                for event in recorder.of("automatic_outcome")
            ],
            [(transaction_id(2), "superseded")],
        )
        self.assertEqual(self.spoken(backend), ["A", "A", "C"])
        self.assertEqual(
            [
                event["trigger_id"]
                for event in recorder.of("utterance_intended")
                if event["trigger_id"] is not None
            ],
            [transaction_id(1), transaction_id(3)],
        )

    def test_a_trigger_records_the_collection_and_sequence_that_raised_it(self) -> None:
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(hover(7, "Peasant", 1))
        recorder.wait_for(type="utterance_terminal", trigger_id=transaction_id(1))
        coordinator.close()

        raised = recorder.wait_for(
            type="automatic_trigger", trigger_id=transaction_id(1)
        )
        self.assertEqual(
            {key: raised[key] for key in ("cause", "collection_id", "source_sequence")},
            {"cause": "replace", "collection_id": collection_id(7), "source_sequence": 1},
        )
        self.assertEqual(
            recorder.wait_for(type="state_checkpoint", source_sequences=[1])["view"][
                "collection"
            ]["id"],
            raised["collection_id"],
        )

    def test_an_automatic_checkpoint_is_published_before_a_later_transaction(
        self,
    ) -> None:
        # The checkpoint is the record of the state an utterance was built
        # from. Published outside the hold the read took, a transaction that
        # arrives in between is journaled first, and the journal then reads as
        # though the utterance was built from state that did not exist yet.
        coordinator, recorder, backend = self.runtime()
        parked = threading.Event()
        release = threading.Event()
        publish_intent = coordinator._publish_intent

        def parking_publish(intent, checkpoint):
            if intent.lineage.trigger_id == transaction_id(1):
                parked.set()
                release.wait(5)
            return publish_intent(intent, checkpoint)

        coordinator._publish_intent = parking_publish
        coordinator.handle(hover(1, "A", 1))
        self.assertTrue(parked.wait(3))
        later = threading.Thread(target=coordinator.handle, args=(hover(2, "B", 2),))
        later.start()
        try:
            later.join(0.5)
            self.assertTrue(later.is_alive(), "a read in flight did not hold chronology")
        finally:
            release.set()
        later.join(5)
        recorder.wait_for(type="utterance_terminal", trigger_id=transaction_id(2))
        coordinator.close()

        checkpoint = recorder.wait_for(
            type="state_checkpoint", source_transactions=[transaction_id(1)]
        )
        journaled = recorder.wait_for(
            type="source_transaction", transaction_id=transaction_id(2)
        )
        self.assertLess(checkpoint["sequence"], journaled["sequence"])
        self.assertEqual(checkpoint["view"]["fields"]["text"]["value"]["text"], "A")
