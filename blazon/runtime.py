"""Source input adapter, Commander fan-out, and Reader runtime.

The runtime receives datagrams from the game's Source and sends utterances
to Speaker over a separate socket. The game name is session metadata.
The maps under blazon/maps decide what is said.
"""

from __future__ import annotations

import argparse
import json
import math
import queue
import socket
import sys
import threading
from collections import deque
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, TextIO

# Keep the last utterances handed to Speaker, with their outcomes once known.
# A player pressing F8 may be reacting to something they just heard. The raw
# draw tail alone cannot show what was spoken.
RECENT_SPEECH_LIMIT = 30

from .captures import (
    CaptureStore,
    Screenshotter,
    capture_openenroth_window,
    screenshotter_for_target,
    raw_tail,
    utc_iso,
    utc_now,
)
from .map_loader import BlazonMap, discover_maps, load_map
from .observation import (
    EventSink,
    ObservationPolicy,
    ObservationSession,
    SessionMetadata,
    default_state_root,
)
from .protocol import SCHEMA, Command, Lineage, TerminalStatus, UtteranceIntent
from .rawdraws import RawDrawPolicy, RawDrawStore, RefractoryFilter
from .reader import Reader, RetainedCheckpoint
from .speaker import SpeakerClient
from .structure import ClosedView, EvidenceError


DEFAULT_MAPS_ROOT = Path(__file__).resolve().parent / "maps"


class RuntimeProtocolError(ValueError):
    pass


@dataclass(frozen=True)
class StopBoundary:
    id: str
    cutoff: int
    category: str | None = None


@dataclass(frozen=True)
class Mark:
    """An operator's flag on the current moment, for later analysis.

    A mark identifies a moment the player wants to revisit. The journal and raw
    draw stream contain the surrounding evidence.
    """

    id: str
    source_run: str
    generation: int


@dataclass(frozen=True)
class Capture:
    """An authoring bundle requested for the current Source state."""

    id: str
    source_run: str
    generation: int
    screen: int | None


@dataclass(frozen=True)
class AutomaticTrigger:
    """An applied transaction that a map's automatic Voice must evaluate.

    The collection is captured here, at trigger time, rather than looked up
    when the worker frees: the evaluation answers for the occurrence that
    raised it, and by then the Source may have replaced even the same
    collection id more than once. A map may explicitly retain the closed view
    (Reader.retain_occurrence) when replacement means another stream
    occurrence that must still speak. Speaker delivery does not select this
    evidence policy.
    """

    blazon_map: BlazonMap
    trigger_id: str
    source_run: str
    generation: int
    collection_id: str
    sequence: int
    delivery_override: str | None = None
    retained_view: ClosedView | None = None


class Commander:
    """Normalize Source input IDs and own the shared cancellation generation."""

    def __init__(self, generation_clock: Callable[[], int] | None = None) -> None:
        self._generation = 0
        self._generation_clock = generation_clock
        self._lock = threading.Lock()

    def _floor_generation_locked(self) -> int:
        if self._generation_clock is None:
            return self._generation
        floor = self._generation_clock()
        if not isinstance(floor, int) or isinstance(floor, bool) or floor < 0:
            raise RuntimeProtocolError(
                "generation clock must return a non-negative integer"
            )
        self._generation = max(self._generation, floor)
        return self._generation

    def creation_generation(self) -> int:
        """Capture comparable same-host chronology for newly created work."""
        with self._lock:
            return self._floor_generation_locked()

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    def seed_generation(self, cutoff: int) -> tuple[int, int]:
        """Advance to a Speaker-owned cutoff without moving backwards."""
        if cutoff < 0:
            raise RuntimeProtocolError("generation cutoff must be non-negative")
        with self._lock:
            previous = self._generation
            self._generation = max(self._generation, cutoff)
            return previous, self._generation

    def normalize(
        self, message: Mapping[str, Any]
    ) -> Command | StopBoundary | Mark | Capture:
        if message.get("type") != "input":
            raise RuntimeProtocolError("Commander input must have type 'input'")
        action = _string(message.get("action"), "input.action")
        input_id = _string(message.get("input_id"), "input.input_id")
        source_run = _string(message.get("source_run"), "input.source_run")
        category_value = message.get("category")
        category = (
            _string(category_value, "input.category")
            if category_value is not None
            else None
        )
        if category is not None and action not in {"read_collection", "stop"}:
            raise RuntimeProtocolError(
                "input.category is permitted only for read_collection or stop"
            )
        with self._lock:
            if action == "read_collection":
                self._floor_generation_locked()
                return Command(
                    id=f"command:{input_id}",
                    verb="read_collection",
                    generation=self._generation,
                    source_run=source_run,
                    category=category,
                )
            if action == "stop":
                previous = self._generation
                self._floor_generation_locked()
                self._generation = max(previous + 1, self._generation)
                return StopBoundary(
                    id=f"stop:{input_id}",
                    cutoff=self._generation,
                    category=category,
                )
            if action == "mark":
                self._floor_generation_locked()
                return Mark(
                    id=f"mark:{input_id}",
                    source_run=source_run,
                    generation=self._generation,
                )
            if action == "capture":
                self._floor_generation_locked()
                screen = message.get("screen")
                if "screen" in message and (
                    not isinstance(screen, int) or isinstance(screen, bool)
                ):
                    raise RuntimeProtocolError("input.screen must be an integer")
                return Capture(
                    id=f"capture:{input_id}",
                    source_run=source_run,
                    generation=self._generation,
                    screen=screen,
                )
        raise RuntimeProtocolError(f"unsupported Phase 1 input action {action!r}")


class RuntimeCoordinator:
    """Keep stop handling independent from the Reader work queue."""

    def __init__(
        self,
        reader: Reader,
        speaker_path: str | Path,
        *,
        source_timeout: float = 1.0,
        status_delivery: str = "interrupt",
        diagnostics: Callable[[Mapping[str, Any]], None] | None = None,
        observation: ObservationSession | None = None,
        raw_sink: EventSink | None = None,
        raw_filter: RefractoryFilter | None = None,
        capture_root: Path | None = None,
        raw_session_dir: Path | None = None,
        screenshotter: Screenshotter | None = capture_openenroth_window,
        capture_clock: Callable[[], datetime] = utc_now,
        generation_clock: Callable[[], int] = time.monotonic_ns,
    ):
        if status_delivery not in {"interrupt", "queue"}:
            raise ValueError("status_delivery must be interrupt or queue")
        self.status_delivery = status_delivery
        self.reader = reader
        self.speaker_path = Path(speaker_path)
        self.source_timeout = source_timeout
        self.commander = Commander(generation_clock)
        if observation is not None and diagnostics is not None:
            raise ValueError("pass diagnostics through ObservationSession when observation is set")
        self._observation = observation
        self._raw_sink = raw_sink
        self._raw_filter = raw_filter
        self._capture_root = Path(capture_root) if capture_root is not None else None
        self._raw_session_dir = (
            Path(raw_session_dir) if raw_session_dir is not None else None
        )
        self._screenshotter = screenshotter
        self._capture_clock = capture_clock
        self._recent_speech: deque[dict[str, Any]] = deque(maxlen=RECENT_SPEECH_LIMIT)
        self._diagnostics = diagnostics or (lambda message: None)
        self._commands: queue.Queue[Command | AutomaticTrigger | None] = queue.Queue()
        self._waiters: list[threading.Thread] = []
        self._lifecycle = threading.RLock()
        self._lifecycle_condition = threading.Condition(self._lifecycle)
        self._chronology = threading.RLock()
        self._active_handles = 0
        self._sentinel_queued = False
        self._closed = False
        self._finished = False
        self._runtime_shutdown_timed_out = False
        self._worker = threading.Thread(
            target=self._run_reader, name="blazon-reader", daemon=True
        )
        self._verify_speaker_capabilities()
        self._worker.start()

    def handle(self, message: Mapping[str, Any]) -> None:
        with self._lifecycle_condition:
            if self._closed:
                raise RuntimeError("runtime coordinator is closed")
            self._active_handles += 1
        try:
            self._handle_open(message)
        finally:
            with self._lifecycle_condition:
                self._active_handles -= 1
                self._lifecycle_condition.notify_all()

    def _handle_open(self, message: Mapping[str, Any]) -> None:
        if message.get("type") == "raw_draw":
            # Evidence only: never Commander, EvidenceStore, or the journal.
            if self._raw_sink is not None:
                text = message.get("text")
                if self._raw_filter is not None and isinstance(text, str):
                    admitted, suppressed = self._raw_filter.admit(text)
                    if not admitted:
                        return
                    if suppressed or "sightings_suppressed" in message:
                        # This filter owns the count; a replayed event's
                        # stale value must not survive as this session's.
                        message = dict(message)
                        message.pop("sightings_suppressed", None)
                        if suppressed:
                            message["sightings_suppressed"] = suppressed
                self._raw_sink.offer(message)
            return
        if message.get("type") == "heartbeat":
            # Liveness from the Source, diagnostics only: never evidence, never a command.
            self._emit(
                {
                    "type": "source_heartbeat",
                    "source_run": message.get("source_run"),
                    "uptime_seconds": message.get("uptime_seconds"),
                    "frame": message.get("frame"),
                    "screen": message.get("screen"),
                    "transactions_sent": message.get("transactions_sent"),
                    "raw_draws_sent": message.get("raw_draws_sent"),
                    "inputs_sent": message.get("inputs_sent"),
                }
            )
            return
        if message.get("type") == "transaction":
            with self._chronology:
                try:
                    result = self.reader.apply_transaction(message)
                except EvidenceError as error:
                    failure = error.failure
                    self._emit(
                        {
                            "type": "source_transaction",
                            "status": "rejected",
                            "source_run": (
                                failure.source_run if failure is not None else None
                            ),
                            "source_sequence": (
                                failure.sequence if failure is not None else None
                            ),
                            "transaction_id": (
                                failure.transaction_id if failure is not None else None
                            ),
                            "reason": str(error),
                            "currency_changes": (
                                [
                                    change.as_dict()
                                    for change in failure.currency_changes
                                ]
                                if failure is not None
                                else []
                            ),
                        }
                    )
                    raise
                self._emit(
                    {
                        "type": "source_transaction",
                        "status": result.status,
                        "source_run": result.source_run,
                        "source_sequence": result.sequence,
                        "transaction_id": result.transaction_id,
                        "reason": result.reason,
                        "currency_changes": [
                            change.as_dict() for change in result.currency_changes
                        ],
                    }
                )
                if result.status == "applied":
                    for blazon_map, collection_id in self.reader.automatic_triggers(
                        message
                    ):
                        trigger = AutomaticTrigger(
                            blazon_map=blazon_map,
                            trigger_id=result.transaction_id,
                            source_run=result.source_run,
                            generation=self.commander.creation_generation(),
                            collection_id=collection_id,
                            sequence=result.sequence,
                            retained_view=self.reader.retain_occurrence(
                                blazon_map, collection_id, result.sequence
                            ),
                        )
                        self._emit(
                            {
                                "type": "automatic_trigger",
                                "trigger_id": trigger.trigger_id,
                                "voice_map": blazon_map.identity,
                                "cause": "replace",
                                "collection_id": trigger.collection_id,
                                "source_run": trigger.source_run,
                                "source_sequence": trigger.sequence,
                                "cancellation_generation": trigger.generation,
                            }
                        )
                        self._commands.put(trigger)
            return
        normalized = self.commander.normalize(message)
        if isinstance(normalized, StopBoundary):
            if self._raw_sink is not None:
                self._raw_sink.offer(
                    {
                        "type": "ask_marker",
                        "verb": "stop",
                        "stop_id": normalized.id,
                        "source_run": message.get("source_run"),
                    }
                )
            if self._observation is not None:
                self._emit(
                    {
                        "type": "command_received",
                        "verb": "stop",
                        "cause": "explicit",
                        "stop_id": normalized.id,
                        "cancellation_generation": normalized.cutoff,
                        "category": normalized.category,
                        "source_run": message.get("source_run"),
                    }
                )
            self.reader.abandon_before(normalized.cutoff, normalized.category)
            with self._speaker_client(
                self.reader.deliveries, synchronize=False
            ) as client:
                response = client.stop(normalized.cutoff, normalized.category)
            effective_cutoff = response["cancellation_generation"]
            self.commander.seed_generation(effective_cutoff)
            self.reader.abandon_before(effective_cutoff, normalized.category)
            self._emit(
                {
                    "type": "stop_completed",
                    "stop_id": normalized.id,
                    "cancellation_generation": effective_cutoff,
                    "requested_cancellation_generation": normalized.cutoff,
                    "category": normalized.category,
                    "cancelled_utterances": response["cancelled_utterances"],
                }
            )
            return
        if isinstance(normalized, Mark):
            if self._raw_sink is not None:
                self._raw_sink.offer(
                    {
                        "type": "ask_marker",
                        "verb": "mark",
                        "mark_id": normalized.id,
                        "source_run": normalized.source_run,
                    }
                )
            self._emit(
                {
                    "type": "mark_received",
                    "mark_id": normalized.id,
                    "source_run": normalized.source_run,
                    "cancellation_generation": normalized.generation,
                }
            )
            self._speak_system(
                "Marked.",
                command_id=normalized.id,
                generation=normalized.generation,
                rule="system.mark",
            )
            return
        if isinstance(normalized, Capture):
            self._handle_capture(normalized)
            return
        if self._raw_sink is not None:
            self._raw_sink.offer(
                {
                    "type": "ask_marker",
                    "verb": normalized.verb,
                    "command_id": normalized.id,
                    "source_run": normalized.source_run,
                }
            )
        self._emit(
            {
                "type": "command_received",
                "command_id": normalized.id,
                "verb": normalized.verb,
                "target": normalized.target,
                "cause": "explicit",
                "source_run": normalized.source_run,
                "cancellation_generation": normalized.generation,
            }
        )
        self._commands.put(normalized)

    def _handle_capture(self, capture: Capture) -> None:
        captured_at = self._capture_clock()
        source_sequence = self.reader.source_sequence(capture.source_run)
        recent_speech = self.recent_speech()

        if self._raw_sink is not None:
            try:
                accepted = self._raw_sink.offer(
                    {
                        "type": "ask_marker",
                        "verb": "capture",
                        "capture_id": capture.id,
                        "source_run": capture.source_run,
                    }
                )
                if not accepted or not self._raw_sink.flush(2.0):
                    raise RuntimeError("raw capture marker was not retained")
            except Exception as error:
                self._capture_step_failed(capture.id, "raw_marker", error)

        try:
            self._emit(
                {
                    "type": "capture_received",
                    "capture_id": capture.id,
                    "screen": capture.screen,
                    "source_run": capture.source_run,
                    "source_sequence": source_sequence,
                    "cancellation_generation": capture.generation,
                    "recent_speech": recent_speech,
                }
            )
        except Exception as error:
            self._capture_step_failed(capture.id, "journal", error)

        if self._capture_root is not None and self._observation is not None:
            try:
                snapshot = self.reader.capture_state()
            except Exception as error:
                snapshot = {
                    "collections": [],
                    "maps": [],
                    "state_error": str(error),
                }
                self._capture_step_failed(capture.id, "state", error)
            if self._raw_session_dir is None:
                tail = []
                raw_tail_status: dict[str, Any] = {
                    "status": "unavailable",
                    "reason": "raw draw evidence is disabled or unavailable",
                }
            else:
                try:
                    tail = raw_tail(self._raw_session_dir, captured_at)
                    raw_tail_status = {
                        "status": "captured",
                        "seconds": 5,
                        "events": len(tail),
                    }
                except Exception as error:
                    tail = []
                    raw_tail_status = {
                        "status": "unavailable",
                        "reason": str(error),
                    }
                    self._capture_step_failed(capture.id, "raw_tail", error)
            state = {
                "capture_id": capture.id,
                "session_id": self._observation.session_id,
                "source_run": capture.source_run,
                "source_sequence": source_sequence,
                "screen": capture.screen,
                "captured_at": utc_iso(captured_at),
                "raw_tail": raw_tail_status,
                "recent_speech": recent_speech,
                **snapshot,
            }
            flag = {
                "needs_update": True,
                "screen": capture.screen,
                "capture_id": capture.id,
                "note": "",
            }
            try:
                result = CaptureStore(self._capture_root).write(
                    capture_id=capture.id,
                    state=state,
                    tail=tail,
                    flag=flag,
                    screenshotter=self._screenshotter,
                )
                for error in result.errors:
                    self._capture_step_failed(
                        capture.id, "bundle_file", RuntimeError(error)
                    )
            except Exception as error:
                self._capture_step_failed(capture.id, "bundle", error)

        self._speak_system(
            "Captured.",
            command_id=capture.id,
            generation=capture.generation,
            rule="system.capture",
        )

    def _capture_step_failed(
        self, capture_id: str, step: str, error: Exception
    ) -> None:
        try:
            self._emit(
                {
                    "type": "capture_step_failed",
                    "capture_id": capture_id,
                    "step": step,
                    "error": str(error),
                }
            )
        except Exception:
            pass

    def close(self) -> None:
        deadline = time.monotonic() + 2.0
        with self._lifecycle_condition:
            if self._finished:
                return
            if not self._closed:
                self._closed = True
            while self._active_handles:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._runtime_shutdown_timed_out = True
                    raise TimeoutError("Runtime input handler did not stop")
                self._lifecycle_condition.wait(remaining)
            if not self._sentinel_queued:
                self._commands.put(None)
                self._sentinel_queued = True
        self._worker.join(2)
        if self._worker.is_alive():
            with self._lifecycle:
                self._runtime_shutdown_timed_out = True
            raise TimeoutError("Reader worker did not stop")
        with self._lifecycle:
            waiters = list(self._waiters)
        for waiter in waiters:
            waiter.join(2)
        if any(waiter.is_alive() for waiter in waiters):
            with self._lifecycle:
                self._runtime_shutdown_timed_out = True
            raise TimeoutError("Utterance waiter did not stop")
        with self._lifecycle:
            if self._finished:
                return
            if self._raw_sink is not None:
                # Raw evidence is best-effort at shutdown; a stuck raw sink
                # must not block the runtime or hide the journal's boundary.
                raw_stopped = self._raw_sink.close(2.0)
                healthy = raw_stopped and self._raw_sink.healthy
                self._emit(
                    {
                        "type": "raw_draws_status",
                        "status": "stopped" if healthy else "unhealthy",
                        "error": (
                            str(self._raw_sink.error)
                            if self._raw_sink.error is not None
                            else None
                        ),
                    }
                )
            if self._observation is not None:
                if self._runtime_shutdown_timed_out:
                    stopped = self._observation.abort("runtime_shutdown_timeout")
                else:
                    stopped = self._observation.close()
                if not stopped:
                    raise TimeoutError("Observation sinks did not stop")
            self._finished = True

    def _start_waiter(self, target: Callable[[], None], *, name: str) -> None:
        """Start and retain a terminal waiter as one lifecycle operation."""
        waiter = threading.Thread(target=target, name=name, daemon=True)
        with self._lifecycle:
            self._waiters = [
                thread for thread in self._waiters if thread.is_alive()
            ]
            self._waiters.append(waiter)
            try:
                # Starting under the same lock that publishes the waiter keeps
                # another concurrent registration from pruning it during the
                # brief pre-start state where is_alive() is false.
                waiter.start()
            except BaseException:
                self._waiters.remove(waiter)
                raise

    def _run_reader(self) -> None:
        while True:
            command = self._commands.get()
            if command is None:
                return
            if isinstance(command, AutomaticTrigger):
                self._run_automatic(command)
                continue
            speaker_accepted = False
            waiter_owns_terminal = False
            from_map = False
            intent: UtteranceIntent | None = None
            accepted: Mapping[str, Any] | None = None
            try:
                readiness = self.reader.wait_for_collection(
                    command, self.source_timeout
                )
                if readiness == "abandoned":
                    self._emit(
                        {
                            "type": "command_terminal",
                            "command_id": command.id,
                            "status": "cancelled",
                            "reason": "stopped_before_source",
                        }
                    )
                    continue
                if readiness == "timed_out":
                    self._emit(
                        {
                            "type": "command_outcome",
                            "command_id": command.id,
                            "status": "unavailable",
                            "reason": "source_timeout",
                        }
                    )
                    intent = self._unavailable_intent(command)
                    from_map = False
                    speaker_message = self._publish_intent(intent, None)
                else:
                    with self._chronology:
                        result = self.reader.read(command)
                        if result.reason == "abandoned":
                            self._emit(
                                {
                                    "type": "command_terminal",
                                    "command_id": command.id,
                                    "status": "cancelled",
                                    "reason": "stopped_before_speaker",
                                }
                            )
                            continue
                        if result.intent is None:
                            self._emit(
                                {
                                    "type": "command_outcome",
                                    "command_id": command.id,
                                    "status": "unavailable",
                                    "reason": result.detail
                                    or result.reason
                                    or "unavailable",
                                }
                            )
                            intent = self._unavailable_intent(command)
                            checkpoint = None
                            from_map = False
                        else:
                            intent = result.intent
                            checkpoint = result.checkpoint
                            from_map = True
                        speaker_message = self._publish_intent(intent, checkpoint)
                client = self._speaker_client(frozenset({intent.delivery}))
                try:
                    accepted = client.begin_send(speaker_message)
                    speaker_accepted = accepted.get("accepted") is True
                    self._emit(
                        {
                            "type": "speaker_accepted",
                            "accepted": accepted.get("accepted"),
                            "utterance_id": accepted.get("utterance_id"),
                            "batch_id": accepted.get("batch_id"),
                            "command_id": accepted.get("command_id"),
                            "trigger_id": accepted.get("trigger_id"),
                            "cancellation_generation": accepted.get(
                                "cancellation_generation"
                            ),
                            "checkpoint_id": intent.lineage.checkpoint_id,
                        }
                    )
                    self._start_explicit_waiter(
                        command=command,
                        intent=intent,
                        from_map=from_map,
                        client=client,
                        accepted=accepted,
                    )
                    waiter_owns_terminal = True
                except BaseException:
                    client.close()
                    raise
            except BaseException as error:
                if intent is not None and from_map:
                    # No waiter owns this intent, so no terminal can release
                    # its pending repeat-ledger entry.
                    self.reader.abandon(intent)
                self._emit(
                    {
                        "type": "runtime_error",
                        "command_id": command.id,
                        "utterance_id": (
                            intent.lineage.utterance_id if intent is not None else None
                        ),
                        "error": str(error),
                    }
                )
                if (
                    speaker_accepted
                    and not waiter_owns_terminal
                    and intent is not None
                    and accepted is not None
                ):
                    self._emit_wait_failure_terminal(intent, accepted, error)
                if not speaker_accepted:
                    # An explicit ask always gets an audible answer. The
                    # journal entry above records what went wrong. An intent
                    # alone is not an answer: only Speaker acceptance means
                    # something was handed off for this command.
                    fallback_owns_terminal = self._dispatch_detached(
                        self._unavailable_intent(
                            command, rule_suffix="runtime-error"
                        ),
                        command_id=command.id,
                        command_terminal={
                            "type": "command_terminal",
                            "command_id": command.id,
                            "status": "runtime_error",
                            "reason": str(error),
                        },
                    )
                    if fallback_owns_terminal:
                        continue
                self._emit(
                    {
                        "type": "command_terminal",
                        "command_id": command.id,
                        "status": "runtime_error",
                        "reason": str(error),
                    }
                )

    def _emit_wait_failure_terminal(
        self,
        intent: UtteranceIntent,
        accepted: Mapping[str, Any],
        error: BaseException,
    ) -> None:
        """Close an accepted utterance whose Speaker terminal was lost."""
        status = TerminalStatus.REJECTED
        reason = str(error)
        self._emit(
            {
                "type": "utterance_terminal",
                "accepted": accepted.get("accepted"),
                "status": status.value,
                "reason": reason,
                "command_id": intent.lineage.command_id,
                "trigger_id": intent.lineage.trigger_id,
                "batch_id": intent.lineage.batch_id,
                "utterance_id": intent.lineage.utterance_id,
                "checkpoint_id": intent.lineage.checkpoint_id,
                "trace": intent.lineage.terminal(status, reason).as_dict(),
            }
        )

    def _start_explicit_waiter(
        self,
        *,
        command: Command,
        intent: UtteranceIntent,
        from_map: bool,
        client: SpeakerClient,
        accepted: Mapping[str, Any],
    ) -> None:
        """Track one accepted explicit utterance without holding the worker.

        The worker serializes evidence selection, intent publication, and
        Speaker handoff. Playback belongs to Speaker: once it accepts the
        utterance, this waiter owns the connection and publishes the
        utterance terminal followed by the command terminal. Automatic
        triggers can therefore reach Speaker while an explicit read plays
        and receive their declared queue or interrupt behavior there.
        """

        def wait_terminal() -> None:
            try:
                try:
                    outcome = client.wait_terminal()
                    self._resync_stopped_generation(client, outcome)
                finally:
                    client.close()
                if from_map:
                    lineage = self.reader.terminal(intent, outcome)
                else:
                    lineage = intent.lineage.terminal(
                        outcome.status, outcome.reason
                    )
                self._emit(
                    {
                        "type": "utterance_terminal",
                        "accepted": accepted["accepted"],
                        "status": outcome.status.value,
                        "reason": outcome.reason,
                        "command_id": outcome.command_id,
                        "trigger_id": outcome.trigger_id,
                        "batch_id": outcome.batch_id,
                        "utterance_id": outcome.utterance_id,
                        "checkpoint_id": intent.lineage.checkpoint_id,
                        "trace": lineage.as_dict(),
                    }
                )
                self._emit(
                    {
                        "type": "command_terminal",
                        "command_id": command.id,
                        "status": _command_status(outcome.status),
                        "reason": outcome.reason,
                        "utterance_id": outcome.utterance_id,
                    }
                )
            except BaseException as error:
                if from_map:
                    self.reader.abandon(intent)
                self._emit(
                    {
                        "type": "runtime_error",
                        "command_id": command.id,
                        "utterance_id": intent.lineage.utterance_id,
                        "error": str(error),
                    }
                )
                self._emit(
                    {
                        "type": "command_terminal",
                        "command_id": command.id,
                        "status": "runtime_error",
                        "reason": str(error),
                    }
                )

        self._start_waiter(
            wait_terminal,
            name="blazon-command-waiter",
        )

    def _run_automatic(self, trigger: AutomaticTrigger) -> None:
        """Evaluate one automatic Voice and hand its utterance to a waiter.

        Explicit and automatic utterances are tracked to their terminals on
        separate waiter threads, so the worker is never held behind playback.
        The Speaker's declared queue and interrupt semantics decide what
        survives.

        The read and the checkpoint that describes it happen under one
        chronology hold, as the explicit path does, so no later transaction is
        journaled between the state an utterance was built from and the record
        of that state. Triggers can queue while the worker is busy. An opted-in
        stream trigger carries its trigger-time view, so every occurrence
        speaks in order with its own lineage after later replacements. Other
        triggers re-read current state regardless of delivery; when their
        collection is gone they record superseded and say nothing.
        """
        blazon_map = trigger.blazon_map
        synthetic = Command(
            id=f"automatic:{trigger.trigger_id}:{blazon_map.identity}",
            verb=blazon_map.voice.command,
            generation=trigger.generation,
            source_run=trigger.source_run,
        )
        intent: UtteranceIntent | None = None
        try:
            with self._chronology:
                result = self.reader.read(
                    synthetic,
                    explicit=False,
                    trigger_id=trigger.trigger_id,
                    automatic_cause=blazon_map.voice.id,
                    candidates=(blazon_map,),
                    collection_id=trigger.collection_id,
                    collection_sequence=trigger.sequence,
                    retained_view=trigger.retained_view,
                )
                if result.intent is None:
                    self._emit(
                        {
                            "type": "automatic_outcome",
                            "trigger_id": trigger.trigger_id,
                            "voice_map": blazon_map.identity,
                            "status": result.reason or "unavailable",
                            "reason": result.detail,
                        }
                    )
                    return
                intent = result.intent
                if trigger.delivery_override is not None:
                    intent = replace(intent, delivery=trigger.delivery_override)
                speaker_message = self._publish_intent(intent, result.checkpoint)
                followup = self.reader.automatic_followup(blazon_map)
            client = self._speaker_client(frozenset({intent.delivery}))
            try:
                accepted = client.begin_send(speaker_message)
            except BaseException:
                client.close()
                raise
            self._emit(
                {
                    "type": "speaker_accepted",
                    "accepted": accepted.get("accepted"),
                    "utterance_id": accepted.get("utterance_id"),
                    "batch_id": accepted.get("batch_id"),
                    "command_id": accepted.get("command_id"),
                    "trigger_id": accepted.get("trigger_id"),
                    "cancellation_generation": accepted.get("cancellation_generation"),
                    "checkpoint_id": intent.lineage.checkpoint_id,
                }
            )
        except BaseException as error:
            # No terminal will arrive for an intent whose handoff failed:
            # release its pending dedupe claim, or every later occurrence
            # of the same key in this scope would be a duplicate.
            if intent is not None:
                self.reader.abandon(intent)
            self._emit(
                {
                    "type": "runtime_error",
                    "trigger_id": trigger.trigger_id,
                    "utterance_id": (
                        intent.lineage.utterance_id if intent is not None else None
                    ),
                    "error": str(error),
                }
            )
            return

        def wait_terminal() -> None:
            try:
                try:
                    outcome = client.wait_terminal()
                finally:
                    client.close()
                self._resync_stopped_generation(client, outcome)
                lineage = self.reader.terminal(intent, outcome)
                self._emit(
                    {
                        "type": "utterance_terminal",
                        "accepted": accepted.get("accepted"),
                        "status": outcome.status.value,
                        "reason": outcome.reason,
                        "command_id": outcome.command_id,
                        "trigger_id": outcome.trigger_id,
                        "batch_id": outcome.batch_id,
                        "utterance_id": outcome.utterance_id,
                        "checkpoint_id": intent.lineage.checkpoint_id,
                        "trace": lineage.as_dict(),
                    }
                )
            except BaseException as error:
                # The terminal never arrived (the speaker died mid-utterance):
                # the same release as a failed handoff.
                self.reader.abandon(intent)
                self._emit(
                    {
                        "type": "runtime_error",
                        "trigger_id": trigger.trigger_id,
                        "utterance_id": (
                            intent.lineage.utterance_id if intent is not None else None
                        ),
                        "error": str(error),
                    }
                )

        self._start_waiter(
            wait_terminal,
            name="blazon-automatic-waiter",
        )
        if followup is not None and accepted.get("accepted") is True:
            followup_map, collection_id, sequence, delivery = followup
            self._emit(
                {
                    "type": "automatic_trigger",
                    "trigger_id": trigger.trigger_id,
                    "voice_map": followup_map.identity,
                    "cause": "automatic_followup",
                    "collection_id": collection_id,
                    "source_run": trigger.source_run,
                    "source_sequence": trigger.sequence,
                    "collection_sequence": sequence,
                    "cancellation_generation": trigger.generation,
                }
            )
            self._run_automatic(
                AutomaticTrigger(
                    blazon_map=followup_map,
                    trigger_id=trigger.trigger_id,
                    source_run=trigger.source_run,
                    generation=trigger.generation,
                    collection_id=collection_id,
                    sequence=sequence,
                    delivery_override=delivery,
                )
            )

    def _speak_system(
        self, text: str, *, command_id: str, generation: int, rule: str
    ) -> None:
        """Speak one utterance Blazon owns, not one Voice produced."""
        batch_id = f"batch:{command_id}:{rule}"
        lineage = Lineage(
            source_run=None,
            source_sequences=(),
            source_transactions=(),
            contributing_pieces=(),
            structure=(),
            voice_map="system",
            voice_rule=rule,
            command_id=command_id,
            trigger_id=None,
            batch_id=batch_id,
            utterance_id=f"{batch_id}:1",
            cancellation_generation=generation,
        )
        intent = UtteranceIntent(
            text=text,
            delivery=self.status_delivery,
            category="status",
            semantic_key=f"{rule}:{command_id}",
            explicit=True,
            lineage=lineage,
        )
        self._dispatch_detached(intent, command_id=command_id)

    def _dispatch_detached(
        self,
        intent: UtteranceIntent,
        *,
        command_id: str,
        command_terminal: Mapping[str, Any] | None = None,
    ) -> bool:
        """Send one utterance Blazon owns and track its terminal on a waiter.

        The caller must not block on speech here: acknowledging a keypress, and
        answering an explicit ask whose read already failed, both have to return
        to the thread they were on. Failure to reach the Speaker is journaled
        and swallowed, because this is already the fallback. When a failed
        explicit read supplies ``command_terminal``, an accepted fallback's
        waiter publishes it after the utterance terminal. False means no waiter
        took ownership and the caller must publish the command terminal itself.
        """
        try:
            speaker_message = self._publish_intent(intent, None)
            client = self._speaker_client(frozenset({intent.delivery}))
            try:
                accepted = client.begin_send(speaker_message)
            except BaseException:
                client.close()
                raise
        except BaseException as error:
            self._emit(
                {
                    "type": "runtime_error",
                    "command_id": command_id,
                    "utterance_id": intent.lineage.utterance_id,
                    "error": str(error),
                }
            )
            return False
        self._emit(
            {
                "type": "speaker_accepted",
                "accepted": accepted.get("accepted"),
                "utterance_id": accepted.get("utterance_id"),
                "batch_id": accepted.get("batch_id"),
                "command_id": accepted.get("command_id"),
                "trigger_id": accepted.get("trigger_id"),
                "cancellation_generation": accepted.get("cancellation_generation"),
                "checkpoint_id": intent.lineage.checkpoint_id,
            }
        )

        def wait_terminal() -> None:
            try:
                try:
                    outcome = client.wait_terminal()
                finally:
                    client.close()
                self._resync_stopped_generation(client, outcome)
                self._emit(
                    {
                        "type": "utterance_terminal",
                        "accepted": accepted.get("accepted"),
                        "status": outcome.status.value,
                        "reason": outcome.reason,
                        "command_id": outcome.command_id,
                        "trigger_id": outcome.trigger_id,
                        "batch_id": outcome.batch_id,
                        "utterance_id": outcome.utterance_id,
                        "checkpoint_id": intent.lineage.checkpoint_id,
                        "trace": intent.lineage.terminal(
                            outcome.status, outcome.reason
                        ).as_dict(),
                    }
                )
            except BaseException as error:
                self._emit(
                    {
                        "type": "runtime_error",
                        "command_id": command_id,
                        "utterance_id": intent.lineage.utterance_id,
                        "error": str(error),
                    }
                )
                if command_terminal is not None and accepted.get("accepted") is True:
                    self._emit_wait_failure_terminal(intent, accepted, error)
            finally:
                if command_terminal is not None:
                    self._emit(command_terminal)

        self._start_waiter(
            wait_terminal,
            name="blazon-system-waiter",
        )
        return True

    def _publish_intent(
        self,
        intent: UtteranceIntent,
        checkpoint: RetainedCheckpoint | None,
    ) -> dict[str, Any]:
        if checkpoint is not None:
            self._emit(checkpoint.as_event(intent.lineage.utterance_id))
        speaker_message = intent.as_message()
        self._emit(
            {
                "type": "utterance_intended",
                "command_id": intent.lineage.command_id,
                "trigger_id": intent.lineage.trigger_id,
                "batch_id": intent.lineage.batch_id,
                "utterance_id": intent.lineage.utterance_id,
                "checkpoint_id": intent.lineage.checkpoint_id,
                "speaker_message": speaker_message,
            }
        )
        return speaker_message

    def _unavailable_intent(
        self, command: Command, *, rule_suffix: str | None = None
    ) -> UtteranceIntent:
        batch_rule = "system:unavailable"
        if rule_suffix is not None:
            batch_rule = f"{batch_rule}:{rule_suffix}"
        batch_id = f"batch:{command.id}:{batch_rule}"
        lineage = Lineage(
            source_run=None,
            source_sequences=(),
            source_transactions=(),
            contributing_pieces=(),
            structure=(),
            voice_map="system",
            voice_rule="system.read-collection-unavailable",
            command_id=command.id,
            trigger_id=None,
            batch_id=batch_id,
            utterance_id=f"{batch_id}:1",
            cancellation_generation=command.generation,
        )
        return UtteranceIntent(
            text="Nothing to read here yet.",
            delivery=self.status_delivery,
            category=command.category or "status",
            semantic_key=f"unavailable:{command.id}",
            explicit=True,
            lineage=lineage,
        )

    def _verify_speaker_capabilities(self) -> None:
        with self._speaker_client(
            self.reader.deliveries | {"interrupt"}, synchronize=False
        ) as client:
            self.commander.seed_generation(self._speaker_maximum_cutoff(client))

    def _speaker_client(
        self, required_actions: frozenset[str], *, synchronize: bool = True
    ) -> SpeakerClient:
        global_cutoff, category_cutoffs = self.reader.cancellation_boundaries
        keyword: dict[str, Any] = {}
        if synchronize and (global_cutoff or category_cutoffs):
            keyword.update(
                global_cutoff=global_cutoff,
                category_cutoffs=category_cutoffs,
            )
        return SpeakerClient(
            self.speaker_path, required_actions=required_actions,
            require_generation_fences=True, **keyword
        )

    @staticmethod
    def _speaker_maximum_cutoff(client: SpeakerClient) -> int:
        maximum = getattr(client, "maximum_cutoff", None)
        if isinstance(maximum, int) and not isinstance(maximum, bool):
            return maximum
        return client.explicit_cutoff

    def _resync_stopped_generation(
        self, client: SpeakerClient, outcome: Any
    ) -> None:
        if (
            outcome.status is not TerminalStatus.REJECTED
            or outcome.reason != "stopped_generation"
        ):
            return
        cutoff = self._speaker_maximum_cutoff(client)
        if outcome.cancellation_generation is not None:
            # Rejection proves the live cutoff is strictly greater than the
            # rejected integer, even if it advanced after this client's hello.
            cutoff = max(cutoff, outcome.cancellation_generation + 1)
        previous, current = self.commander.seed_generation(cutoff)
        if current == previous:
            return
        self._emit(
            {
                "type": "generation_resynced",
                "reason": outcome.reason,
                "rejected_generation": outcome.cancellation_generation,
                "hello_explicit_cutoff": client.explicit_cutoff,
                "hello_category_cutoffs": dict(
                    getattr(client, "category_cutoffs", {})
                ),
                "speaker_cutoff_lower_bound": cutoff,
                "previous_generation": previous,
                "cancellation_generation": current,
                "utterance_id": outcome.utterance_id,
                "command_id": outcome.command_id,
            }
        )

    def _emit(self, message: Mapping[str, Any]) -> None:
        with self._chronology:
            if self._observation is not None:
                self._observation.emit_isolated(dict(message))
            else:
                legacy = _legacy_diagnostic(message)
                if legacy is not None:
                    self._diagnostics(legacy)
            self._note_speech(message)

    def _note_speech(self, message: Mapping[str, Any]) -> None:
        """Keep the last utterances and their outcomes for captures. Called
        under the chronology lock, so the ring sees intents and terminals
        in journal order."""
        kind = message.get("type")
        if kind == "utterance_intended":
            spoken = message.get("speaker_message") or {}
            self._recent_speech.append(
                {
                    "utterance_id": message.get("utterance_id"),
                    "at": utc_iso(utc_now()),
                    "text": spoken.get("text"),
                    "category": spoken.get("category"),
                    "delivery": spoken.get("delivery"),
                    "explicit": spoken.get("explicit"),
                    "command_id": message.get("command_id"),
                    "trigger_id": message.get("trigger_id"),
                    "trace": spoken.get("trace"),
                    "status": "pending",
                    "reason": None,
                }
            )
        elif kind == "utterance_terminal":
            utterance_id = message.get("utterance_id")
            for record in reversed(self._recent_speech):
                if record["utterance_id"] == utterance_id:
                    record["status"] = message.get("status")
                    record["reason"] = message.get("reason")
                    break
        elif kind == "runtime_error":
            # If the handoff fails before reaching Speaker, no terminal arrives.
            # Match the error by utterance ID when available because follow-ups
            # share a trigger with their parent. Otherwise use the command or
            # trigger ID. Mark the matching record as failed.
            utterance_id = message.get("utterance_id")
            command_id = message.get("command_id")
            trigger_id = message.get("trigger_id")
            for record in reversed(self._recent_speech):
                if record["status"] != "pending":
                    continue
                if utterance_id is not None:
                    matched = record["utterance_id"] == utterance_id
                else:
                    matched = (
                        command_id is not None and record["command_id"] == command_id
                    ) or (trigger_id is not None and record["trigger_id"] == trigger_id)
                if matched:
                    record["status"] = "failed"
                    record["reason"] = message.get("error")
                    break

    def recent_speech(self) -> list[dict[str, Any]]:
        """The last utterances handed to the speaker, oldest first, each
        with its terminal status once the speaker reported one."""
        with self._chronology:
            return [dict(record) for record in self._recent_speech]

    def report_input_error(self, error: Exception) -> None:
        with self._lifecycle:
            if not self._closed:
                self._emit({"type": "input_error", "error": str(error)})


class SourceSocketServer:
    def __init__(self, socket_path: str | Path, coordinator: RuntimeCoordinator):
        self.socket_path = Path(socket_path)
        self.coordinator = coordinator
        if self.socket_path.exists():
            raise FileExistsError(
                f"refusing to replace existing Source socket {self.socket_path}"
            )
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.socket.bind(str(self.socket_path))
        self.socket.settimeout(0.2)
        self._closed = False
        self._coordinator_closed = False

    def serve_forever(self) -> None:
        try:
            while not self._closed:
                try:
                    payload = self.socket.recv(1_048_577)
                except TimeoutError:
                    continue
                except OSError:
                    if self._closed:
                        return
                    raise
                try:
                    if len(payload) > 1_048_576:
                        raise RuntimeProtocolError("Source message exceeds 1 MiB")
                    message = json.loads(payload.decode("utf-8"))
                    if not isinstance(message, dict):
                        raise RuntimeProtocolError("Source message must be a JSON object")
                    self.coordinator.handle(message)
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    self.coordinator.report_input_error(
                        RuntimeProtocolError(f"invalid Source JSON: {error}")
                    )
                except Exception as error:
                    self.coordinator.report_input_error(error)
        finally:
            self.close()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self.socket.close()
            self.socket_path.unlink(missing_ok=True)
        if self._coordinator_closed:
            return
        self.coordinator.close()
        self._coordinator_closed = True


def _json_diagnostics(stream: TextIO) -> Callable[[Mapping[str, Any]], None]:
    def emit(message: Mapping[str, Any]) -> None:
        print(json.dumps(message, sort_keys=True), file=stream, flush=True)

    return emit


def _observation_diagnostics(stream: TextIO) -> Callable[[Mapping[str, Any]], None]:
    emit_json = _json_diagnostics(stream)

    def emit(message: Mapping[str, Any]) -> None:
        legacy = _legacy_diagnostic(message)
        if legacy is not None:
            emit_json(legacy)

    return emit


def _legacy_diagnostic(message: Mapping[str, Any]) -> dict[str, Any] | None:
    kind = message.get("type")
    if kind == "source_transaction":
        if message.get("source_sequence") is None:
            return None
        return {
            "type": "source_transaction",
            "status": message.get("status"),
            "source_run": message.get("source_run"),
            "sequence": message.get("source_sequence"),
            "transaction_id": message.get("transaction_id"),
            "reason": message.get("reason"),
        }
    if kind == "stop_completed":
        return {
            "type": "stop",
            "stop_id": message.get("stop_id"),
            "cancellation_generation": message.get("cancellation_generation"),
            "cancelled_utterances": message.get("cancelled_utterances", []),
        }
    if kind == "utterance_terminal":
        trace = message.get("trace")
        if isinstance(trace, Mapping):
            trace = dict(trace)
            trace.pop("checkpoint_id", None)
        return {
            "type": "utterance_terminal",
            "accepted": message.get("accepted"),
            "trace": trace,
        }
    if kind == "command_terminal" and message.get("reason") in {
        "stopped_before_source",
        "stopped_before_speaker",
    }:
        return {
            "type": "command_terminal",
            "command_id": message.get("command_id"),
            "status": message.get("status"),
            "reason": message.get("reason"),
        }
    if kind == "runtime_error":
        return {
            "type": "runtime_error",
            "command_id": message.get("command_id"),
            "error": message.get("error"),
        }
    if kind == "input_error":
        return {"type": "input_error", "error": message.get("error")}
    if kind == "journal_unhealthy":
        return {
            "type": "journal_unhealthy",
            "reason": message.get("reason"),
        }
    return None


def _finite_float(value: str) -> float:
    """Flag values reach journal events, which embed only JSON-safe floats."""
    number = float(value)
    if math.isnan(number) or math.isinf(number):
        raise argparse.ArgumentTypeError(f"{value!r} is not a finite number")
    return number


def _build_raw_filter(refractory_seconds: float) -> RefractoryFilter | None:
    """Any positive refractory is valid flag input; eviction stretches to fit."""
    if not refractory_seconds > 0:
        return None
    return RefractoryFilter(
        refractory_seconds,
        evict_seconds=max(300.0, refractory_seconds),
    )


def _string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise RuntimeProtocolError(f"{field} must be a nonempty string")
    return value


def _command_status(status: TerminalStatus) -> str:
    if status is TerminalStatus.SPOKEN:
        return "completed"
    return status.value


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Run the Blazon Reader runtime: one Source socket in, one Speaker socket out"
    )
    parser.add_argument(
        "source_socket",
        type=Path,
        help="Unix datagram socket the game's bridge sends to; the runtime binds it",
    )
    parser.add_argument("speaker_socket", type=Path)
    parser.add_argument(
        "--maps-root",
        type=Path,
        default=DEFAULT_MAPS_ROOT,
        help="map directory scanned as <root>/<game>/<screen>.json",
    )
    parser.add_argument(
        "--map",
        type=Path,
        action="append",
        default=None,
        help="explicit map file, repeatable; overrides --maps-root discovery",
    )
    parser.add_argument("--source-timeout", type=float, default=1.0)
    parser.add_argument(
        "--status-delivery", choices=("interrupt", "queue"), default="interrupt",
        help="delivery for mark/capture confirmations and unavailable-read notices",
    )
    parser.add_argument(
        "--observation-root",
        type=Path,
        default=default_state_root(),
        help="private bounded journal root",
    )
    parser.add_argument(
        "--no-observation",
        action="store_true",
        help="disable the retained journal while keeping stderr diagnostics",
    )
    parser.add_argument("--target", default="scummvm-xeen")
    parser.add_argument("--game", default="worldofxeen")
    parser.add_argument("--build-id", default="blazon/0.0.1")
    parser.add_argument("--source-version", default=SCHEMA)
    parser.add_argument("--observation-max-age-seconds", type=float, default=1800.0)
    parser.add_argument("--observation-max-bytes", type=int, default=8 * 1024 * 1024)
    parser.add_argument(
        "--observation-sync", choices=("boundaries", "always"), default="boundaries"
    )
    parser.add_argument(
        "--no-raw-draws",
        action="store_true",
        help="disable the segment-rotated raw draw evidence store",
    )
    parser.add_argument(
        "--raw-segment-bytes", type=int, default=64 * 1024 * 1024
    )
    parser.add_argument(
        "--raw-budget-bytes",
        type=int,
        default=30 * 1024 * 1024 * 1024,
        help="delete-oldest byte budget across all retained raw sessions",
    )
    parser.add_argument(
        "--raw-refractory-seconds",
        type=_finite_float,
        default=2.0,
        help="suppress an identical raw text re-sighted within this finite "
        "window, anchored to last admission so persistent text heartbeats; "
        "0 disables filtering and captures every draw",
    )
    args = parser.parse_args(argv)
    maps: tuple[BlazonMap, ...]
    if args.map:
        maps = tuple(load_map(path) for path in args.map)
    else:
        maps = discover_maps(args.maps_root)
    diagnostics = _json_diagnostics(sys.stderr)
    observation = None
    if not args.no_observation:
        observation = ObservationSession(
            SessionMetadata(
                target=args.target,
                game=args.game,
                build_id=args.build_id,
                source_version=args.source_version,
            ),
            root=args.observation_root,
            diagnostics=_observation_diagnostics(sys.stderr),
            policy=ObservationPolicy(
                max_age_seconds=args.observation_max_age_seconds,
                max_bytes=args.observation_max_bytes,
                max_event_bytes=min(1024 * 1024, args.observation_max_bytes),
                sync_mode=args.observation_sync,
            ),
            strict=False,
        )
    raw_sink = None
    raw_session_dir = None
    if observation is not None and not args.no_raw_draws:
        try:
            raw_store = RawDrawStore(
                args.observation_root,
                observation.session_id,
                RawDrawPolicy(
                    segment_bytes=args.raw_segment_bytes,
                    max_total_bytes=args.raw_budget_bytes,
                    max_event_bytes=min(1024 * 1024, args.raw_segment_bytes),
                ),
            )
        except Exception as error:
            observation.emit_isolated(
                {
                    "type": "raw_draws_status",
                    "status": "unhealthy",
                    "error": str(error),
                }
            )
        else:
            raw_sink = raw_store.sink()
            raw_session_dir = raw_store.session_dir
            observation.emit_isolated(
                {
                    "type": "raw_draws_status",
                    "status": "ready",
                    "session_dir": str(raw_store.session_dir),
                    "policy": raw_store.policy.as_dict(),
                    "refractory_seconds": args.raw_refractory_seconds,
                }
            )
    raw_filter = None
    if raw_sink is not None:
        raw_filter = _build_raw_filter(args.raw_refractory_seconds)
    coordinator = RuntimeCoordinator(
        Reader(maps),
        args.speaker_socket,
        source_timeout=args.source_timeout,
        status_delivery=args.status_delivery,
        diagnostics=diagnostics if observation is None else None,
        observation=observation,
        raw_sink=raw_sink,
        raw_filter=raw_filter,
        capture_root=args.observation_root if observation is not None else None,
        raw_session_dir=raw_session_dir,
        screenshotter=screenshotter_for_target(args.target),
    )
    server = SourceSocketServer(args.source_socket, coordinator)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()


if __name__ == "__main__":
    main()
