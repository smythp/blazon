"""Deterministic retained-evidence, Structure, and Voice execution."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .map_loader import BlazonMap
from .protocol import (
    SCHEMA,
    Command,
    Lineage,
    TerminalOutcome,
    TerminalStatus,
    UtteranceIntent,
)
from .structure import (
    ApplyResult,
    ClosedView,
    EvidenceError,
    EvidenceStore,
    StructureBuilder,
    StructureError,
)
from .template import UnresolvedPath, render_template


class ReaderError(ValueError):
    pass


class UndeclaredVoiceInput(ReaderError):
    pass


@dataclass(frozen=True)
class ReadResult:
    intent: UtteranceIntent | None
    reason: str | None = None
    checkpoint: RetainedCheckpoint | None = None
    detail: str | None = None


@dataclass(frozen=True)
class RetainedCheckpoint:
    """Historical-only copy of the exact closed view used for one intent."""

    checkpoint_id: str
    source_run: str
    source_sequences: tuple[int, ...]
    source_transactions: tuple[str, ...]
    contributing_pieces: tuple[str, ...]
    structure_entries: tuple[str, ...]
    lifetime: str
    view: Mapping[str, Any]

    def as_event(self, utterance_id: str) -> dict[str, Any]:
        return {
            "type": "state_checkpoint",
            "checkpoint_id": self.checkpoint_id,
            "used_by_utterance_id": utterance_id,
            "source_schema": SCHEMA,
            "source_run": self.source_run,
            "source_sequences": list(self.source_sequences),
            "source_transactions": list(self.source_transactions),
            "contributing_pieces": list(self.contributing_pieces),
            "structure_entries": list(self.structure_entries),
            "lifetime": self.lifetime,
            "currency_at_capture": "current",
            "retention_semantics": "historical_only",
            "view": _unfreeze(self.view),
        }


class CapabilityView:
    """Expose exactly the static Voice dependency manifest, no raw evidence."""

    def __init__(self, view: Mapping[str, Any], dependencies: frozenset[str]):
        self.dependencies = dependencies
        context: dict[str, Any] = {}
        for path in sorted(dependencies):
            value = _resolve(view, path)
            _assign(context, path, value)
        self.context = context

    def get(self, path: str) -> Any:
        if path not in self.dependencies:
            raise UndeclaredVoiceInput(
                f"Voice attempted to access undeclared input {path!r}"
            )
        return _resolve(self.context, path)


class DedupeLedger:
    """Remember only the immediately previous semantic key handed to speech.

    An automatic evaluation whose key matches the key most recently handed
    to the speaker in the same scope is a duplicate while that utterance is
    still pending or once it has been spoken: a resync or an identical
    redraw restates what the listener is hearing or has heard. A key whose
    utterance ended any other way (cancelled by an interrupt or a stop,
    rejected by the speaker) was not heard and may speak again.

    The ledger records the key when an utterance is requested. If "Wander" has
    finished and "Daily" is still playing, a move back to "Wander" must speak.
    Comparing only with the last completed utterance would drop every other
    announcement during fast Up/Down alternation.
    """

    _PENDING = "pending"
    _SPOKEN = "spoken"
    _LOST = "lost"

    def __init__(self) -> None:
        # intended/suppress run on the runtime worker, terminal on each
        # utterance's waiter thread, end_lifetime under apply_transaction:
        # terminal's compare-then-write needs its own lock or a preempted
        # waiter could resurrect an older key as the scope's leader.
        self._lock = threading.Lock()
        self._last: dict[tuple[str, str], tuple[str, str, int]] = {}
        # Bumped by reset: an intent belongs to the generation it was
        # recorded in, and a terminal from an older generation must not
        # touch the entry a newer run recorded under the same scope and key.
        self._generation = 0

    def suppress(self, scope: tuple[str, str], key: str, *, explicit: bool) -> bool:
        if explicit:
            return False
        with self._lock:
            entry = self._last.get(scope)
        return entry is not None and entry[0] == key and entry[1] != self._LOST

    def intended(self, scope: tuple[str, str], key: str) -> int:
        """Record the key as pending; returns the generation the intent
        belongs to, which its terminal must hand back."""
        with self._lock:
            self._last[scope] = (key, self._PENDING, self._generation)
            return self._generation

    def terminal(
        self,
        scope: tuple[str, str],
        key: str,
        status: TerminalStatus,
        generation: int | None = None,
    ) -> None:
        with self._lock:
            entry = self._last.get(scope)
            if entry is None or entry[0] != key:
                # The outcome of an older utterance; a newer key already
                # leads this scope and its own outcome is what matters.
                return
            if generation is not None and entry[2] != generation:
                # A new Source run can reuse the same scope and key. The old
                # run's cancelled announcement must leave the new intent intact
                # so its next restatement stays silent.
                return
            self._last[scope] = (
                key,
                self._SPOKEN if status is TerminalStatus.SPOKEN else self._LOST,
                entry[2],
            )

    def end_lifetime(self, lifetime: str) -> None:
        with self._lock:
            self._last = {
                scope: entry
                for scope, entry in self._last.items()
                if scope[1] != lifetime
            }

    def reset(self) -> None:
        """A new source run began: nothing it says restates anything the
        listener heard from the previous one. Lifetime IDs start over per
        run. Every Caves of Qud process opens its main menu as "qud/ui-list/1".
        Clearing the ledger lets that menu speak when a game restarts under
        a running runtime."""
        with self._lock:
            self._last = {}
            self._generation += 1


class Reader:
    def __init__(self, maps: BlazonMap | Sequence[BlazonMap]):
        if isinstance(maps, BlazonMap):
            maps = (maps,)
        self.maps = tuple(sorted(maps, key=lambda item: item.identity))
        if not self.maps:
            raise ReaderError("Reader requires at least one map")
        identities: set[str] = set()
        collection_kinds: set[str] = set()
        for blazon_map in self.maps:
            if blazon_map.identity in identities:
                raise ReaderError(f"duplicate map identity {blazon_map.identity!r}")
            identities.add(blazon_map.identity)
            kind = blazon_map.structure.collection_kind
            if kind in collection_kinds:
                raise ReaderError(
                    f"maps dispatch ambiguously on collection kind {kind!r}"
                )
            collection_kinds.add(kind)
        self.store = EvidenceStore()
        self._structures = {
            blazon_map.identity: StructureBuilder(blazon_map.structure)
            for blazon_map in self.maps
        }
        self._maps_by_id = {blazon_map.id: blazon_map for blazon_map in self.maps}
        for blazon_map in self.maps:
            followup_spec = blazon_map.voice.automatic_followup
            if followup_spec is None:
                continue
            followup_id = followup_spec.map_id
            followup = self._maps_by_id.get(followup_id)
            if followup is None:
                raise ReaderError(
                    f"automatic follow-up map {followup_id!r} is not lodged"
                )
            if followup.voice.trigger != "command":
                raise ReaderError(
                    f"automatic follow-up map {followup_id!r} must use a command trigger"
                )
        self.dedupe = DedupeLedger()
        self._condition = threading.Condition()
        self._cancellation_cutoff = 0
        self._category_cutoffs: dict[str, int] = {}
        self._pending_scopes: dict[str, tuple[tuple[str, str], int]] = {}

    @property
    def deliveries(self) -> frozenset[str]:
        deliveries = {blazon_map.voice.delivery for blazon_map in self.maps}
        deliveries.update(
            followup.delivery
            for blazon_map in self.maps
            if (followup := blazon_map.voice.automatic_followup) is not None
        )
        return frozenset(deliveries)

    @property
    def cancellation_cutoff(self) -> int:
        with self._condition:
            return self._cancellation_cutoff

    @property
    def cancellation_boundaries(self) -> tuple[int, dict[str, int]]:
        with self._condition:
            return self._cancellation_cutoff, dict(self._category_cutoffs)

    def apply_transaction(self, message: Mapping[str, Any]) -> ApplyResult:
        with self._condition:
            before = {
                record.data["lifetime"]["id"]
                for record in self.store._collections.values()
            }
            known_runs = set(self.store._runs)
            result = self.store.apply(message)
            after = {
                record.data["lifetime"]["id"]
                for record in self.store._collections.values()
            }
            if result.status == "applied" and result.source_run not in known_runs:
                # The first transaction of a source run the store had not
                # seen: a restarted game. Its instances supersede the old
                # run's under the same lifetime ids.
                self.dedupe.reset()
            for lifetime in before - after:
                self.dedupe.end_lifetime(lifetime)
            self._condition.notify_all()
            return result

    def automatic_triggers(
        self, message: Mapping[str, Any]
    ) -> tuple[tuple[BlazonMap, str], ...]:
        """Each map and collection an applied transaction gives to automatic Voice.

        A map is triggered when the transaction replaces a collection of its
        declared kind, and the trigger carries that collection so the
        evaluation answers for the occurrence that raised it and no later one.
        Upserts and lifetime ends never trigger speech, and neither does a
        resync: it restates instances that are already live so a runtime that
        joined late can reconverge, and restating is not a transition. See the
        resync note in blazon/protocol.py.
        """
        if message.get("resync") is True:
            return ()
        replaced: dict[str, str] = {}
        operations = message.get("operations")
        if isinstance(operations, list):
            for operation in operations:
                if not isinstance(operation, Mapping) or operation.get("op") != "replace":
                    continue
                collection = operation.get("collection")
                if (
                    isinstance(collection, Mapping)
                    and isinstance(collection.get("kind"), str)
                    and isinstance(collection.get("id"), str)
                ):
                    replaced[collection["kind"]] = collection["id"]
        return tuple(
            (blazon_map, replaced[blazon_map.structure.collection_kind])
            for blazon_map in self.maps
            if blazon_map.voice.trigger == "automatic"
            and blazon_map.structure.collection_kind in replaced
        )

    def automatic_followup(
        self, blazon_map: BlazonMap
    ) -> tuple[BlazonMap, str, int, str] | None:
        """Capture the current collection for a declared queued follow-up."""
        followup_spec = blazon_map.voice.automatic_followup
        if followup_spec is None:
            return None
        followup = self._maps_by_id[followup_spec.map_id]
        try:
            view = self._structures[followup.identity].build(self.store)
        except (StructureError, EvidenceError):
            return None
        return (
            followup,
            view.data["collection"]["id"],
            view.collection_sequence,
            followup_spec.delivery,
        )

    def retain_occurrence(
        self, blazon_map: BlazonMap, collection_id: str, sequence: int
    ) -> ClosedView | None:
        """The trigger-time closed view for an opted-in occurrence stream.

        Evidence retention is independent of Speaker delivery. A map opts in
        only when replacing the current collection represents another stream
        occurrence that must still speak, as Qud log messages do. Other maps
        retain evaluation-time lookup: stale triggers record superseded and
        say nothing (test_mm7_runtime.AutomaticEvaluationTests pins that),
        including queued popup options after their window has closed.
        """
        if not blazon_map.voice.retain_occurrence:
            return None
        try:
            view = self._structures[blazon_map.identity].build(self.store)
        except (StructureError, EvidenceError):
            return None
        if (
            view.data["collection"]["id"] != collection_id
            or view.collection_sequence != sequence
        ):
            return None
        return view

    def source_sequence(self, source_run: str) -> int | None:
        """The last applied sequence for one Source run, if this Reader has it."""
        with self._condition, self.store._lock:
            run = self.store._runs.get(source_run)
            if run is None or not run.usable:
                return None
            return run.last_sequence

    def capture_state(self) -> dict[str, Any]:
        """Copy every current collection and evaluate every loaded Structure.

        One condition/store lock pair makes the raw evidence and all closed
        views describe the same instant. A Structure that cannot build is an
        authoring result, not a reason to omit the other maps or collections.
        """
        with self._condition, self.store._lock:
            collections: list[dict[str, Any]] = []
            for identity, collection in sorted(self.store._collections.items()):
                run = self.store._runs.get(collection.source_run)
                if run is None or not run.usable:
                    continue
                collection_error: str | None = None
                try:
                    member_pieces = self.store.pieces_for_collection(collection)
                except EvidenceError as error:
                    collection_error = str(error)
                    member_pieces = tuple(
                        piece
                        for piece_id in collection.members
                        if (piece := self.store.piece(piece_id)) is not None
                    )
                pieces_by_id = {
                    piece.data["id"]: piece for piece in member_pieces
                }
                subject_id = collection.data.get("subject")
                if isinstance(subject_id, str):
                    subject = self.store.piece(subject_id)
                    if subject is not None:
                        pieces_by_id[subject_id] = subject
                related_ids = {
                    piece_id
                    for piece_id, piece in self.store._pieces.items()
                    if isinstance(piece.data.get("relationships"), Mapping)
                    and piece.data["relationships"].get("collection") == identity
                }
                for piece_id in related_ids:
                    piece = self.store.piece(piece_id)
                    if piece is not None:
                        pieces_by_id[piece_id] = piece
                pieces = tuple(
                    pieces_by_id[piece_id] for piece_id in sorted(pieces_by_id)
                )
                collection_state = {
                    "data": _unfreeze(collection.data),
                    "members": list(collection.members),
                    "source_run": collection.source_run,
                    "source_sequence": collection.sequence,
                    "transaction_id": collection.transaction_id,
                    "pieces": [
                        {
                            "data": _unfreeze(piece.data),
                            "source_run": piece.source_run,
                            "source_sequence": piece.sequence,
                            "transaction_id": piece.transaction_id,
                        }
                        for piece in pieces
                    ],
                }
                if collection_error is not None:
                    collection_state["error"] = collection_error
                collections.append(collection_state)

            maps: list[dict[str, Any]] = []
            for blazon_map in self.maps:
                try:
                    view = self._structures[blazon_map.identity].build(self.store)
                except Exception as error:
                    maps.append(
                        {
                            "map_id": blazon_map.identity,
                            "builds": False,
                            "error": str(error),
                        }
                    )
                    continue
                maps.append(
                    {
                        "map_id": blazon_map.identity,
                        "builds": True,
                        "view": _unfreeze(view.data),
                        "source_run": view.source_run,
                        "collection_sequence": view.collection_sequence,
                        "source_sequences": list(view.source_sequences),
                        "source_transactions": list(view.source_transactions),
                        "contributing_pieces": list(view.contributing_pieces),
                        "structure_entries": list(view.structure_entries),
                        "lifetime": view.lifetime,
                    }
                )
            return {"collections": collections, "maps": maps}

    def abandon_before(self, cutoff: int, category: str | None = None) -> None:
        if cutoff < 0:
            raise ReaderError("cancellation cutoff must be non-negative")
        if category is not None and not category:
            raise ReaderError("cancellation category must be nonempty")
        with self._condition:
            if category is None:
                self._cancellation_cutoff = max(self._cancellation_cutoff, cutoff)
            else:
                self._category_cutoffs[category] = max(
                    self._category_cutoffs.get(category, 0), cutoff
                )
            self._condition.notify_all()

    def is_abandoned(self, command: Command, category: str | None = None) -> bool:
        with self._condition:
            return command.generation < self._cancellation_cutoff or (
                category is not None
                and command.generation < self._category_cutoffs.get(category, 0)
            )

    def wait_for_collection(self, command: Command, timeout: float) -> str:
        """Wait for retained evidence; stop wins over a late Source response/timeout."""
        with self._condition:
            if self.is_abandoned(command, command.category):
                return "abandoned"
            if self._collection_ready(command.source_run):
                return "ready"
            self._condition.wait_for(
                lambda: self.is_abandoned(command, command.category)
                or self._collection_ready(command.source_run),
                timeout,
            )
            if self.is_abandoned(command, command.category):
                return "abandoned"
            return (
                "ready" if self._collection_ready(command.source_run) else "timed_out"
            )

    def read(
        self,
        command: Command,
        *,
        explicit: bool = True,
        trigger_id: str | None = None,
        automatic_cause: str = "character-information",
        candidates: Sequence[BlazonMap] | None = None,
        collection_id: str | None = None,
        collection_sequence: int | None = None,
        retained_view: ClosedView | None = None,
    ) -> ReadResult:
        if candidates is None:
            candidates = [
                blazon_map
                for blazon_map in self.maps
                if blazon_map.voice.command == command.verb
            ]
        else:
            candidates = list(candidates)
        if not candidates:
            raise ReaderError(f"Voice has no rule for command {command.verb!r}")
        if self.is_abandoned(command, command.category):
            return ReadResult(None, "abandoned")
        selected: BlazonMap | None = None
        view = None
        conflict: str | None = None
        if retained_view is not None:
            # An opted-in stream occurrence answers from trigger-time evidence
            # (Reader.retain_occurrence), never from what replaced it. The
            # Source run must still be usable: a game relaunch retires the old
            # run even when its automatic triggers remain queued behind speech.
            if self.source_sequence(retained_view.source_run) is None:
                return ReadResult(None, "unavailable")
            if len(candidates) != 1:
                raise ReaderError(
                    "a retained view answers for exactly one candidate map"
                )
            selected = candidates[0]
            view = retained_view
        else:
            for blazon_map in candidates:
                try:
                    view = self._structures[blazon_map.identity].build(self.store)
                except StructureError:
                    continue
                except EvidenceError as error:
                    # Evidence that contradicts itself is a named
                    # unavailability, not a runtime fault: the caller answers
                    # with its fallback and the journal keeps the condition
                    # that caused it.
                    if conflict is None:
                        conflict = str(error)
                    continue
                selected = blazon_map
                break
        if selected is None or view is None:
            return ReadResult(None, "unavailable", detail=conflict)
        if command.source_run is not None and view.source_run != command.source_run:
            return ReadResult(None, "unavailable")
        intent_category = command.category or selected.voice.category
        if self.is_abandoned(command, intent_category):
            # An unscoped command cannot know its map category until selection;
            # a Source may instead declare its category at creation. A scoped
            # stop fences either without abandoning commands in other categories.
            return ReadResult(None, "abandoned")
        if collection_id is not None and (
            view.data["collection"]["id"] != collection_id
            or view.collection_sequence != collection_sequence
        ):
            # The occurrence this evaluation answers for is over. Reading the
            # collection that replaced it, including a later replace under the
            # same id, would speak newer state under the older transaction's id,
            # and that newer transaction raised its own trigger to speak with.
            return ReadResult(None, "superseded")
        try:
            capability = CapabilityView(view.data, selected.voice.dependencies)
        except UndeclaredVoiceInput:
            return ReadResult(None, "unavailable")
        # A typed variant may replace the base render: the first one whose
        # declared integer dependency equals its literal wins. The semantic
        # key stays the base rule's - which wording spoke is not a different
        # occurrence.
        render = selected.voice.render
        for variant in selected.voice.variants:
            if capability.get(variant.when_path) == variant.when_equals:
                render = variant.render
                break
        try:
            text = render_template(render, capability.context)
            semantic_key = render_template(
                selected.voice.semantic_key, capability.context
            )
        except UnresolvedPath as error:
            raise ReaderError(
                f"declared Voice input became unresolved: {error.path}"
            ) from error
        origin = command.id if explicit else trigger_id
        if origin is None:
            raise ReaderError("automatic Voice evaluation requires a trigger id")
        batch_id = f"batch:{origin}:{selected.identity}"
        utterance_id = f"{batch_id}:1"
        checkpoint_id = f"checkpoint:{utterance_id}"
        scope = (
            f"command:{command.verb}" if explicit else f"automatic:{automatic_cause}",
            view.lifetime,
        )
        if self.dedupe.suppress(scope, semantic_key, explicit=explicit):
            return ReadResult(None, "duplicate")
        lineage = Lineage(
            source_run=view.source_run,
            source_sequences=view.source_sequences,
            source_transactions=view.source_transactions,
            contributing_pieces=view.contributing_pieces,
            structure=view.structure_entries,
            voice_map=selected.identity,
            voice_rule=selected.voice.id,
            command_id=command.id if explicit else None,
            trigger_id=None if explicit else trigger_id,
            batch_id=batch_id,
            utterance_id=utterance_id,
            cancellation_generation=command.generation,
            checkpoint_id=checkpoint_id,
        )
        intent = UtteranceIntent(
            text=text,
            delivery=selected.voice.delivery,
            category=intent_category,
            semantic_key=semantic_key,
            explicit=explicit,
            lineage=lineage,
        )
        generation = self.dedupe.intended(scope, semantic_key)
        self._pending_scopes[utterance_id] = (scope, generation)
        checkpoint = RetainedCheckpoint(
            checkpoint_id=checkpoint_id,
            source_run=view.source_run,
            source_sequences=view.source_sequences,
            source_transactions=view.source_transactions,
            contributing_pieces=view.contributing_pieces,
            structure_entries=view.structure_entries,
            lifetime=view.lifetime,
            view=view.data,
        )
        return ReadResult(intent, checkpoint=checkpoint)

    def abandon(self, intent: UtteranceIntent) -> None:
        """The utterance never reached the speaker, or its terminal will never
        arrive (the handoff or the terminal wait raised): release its
        pending dedupe claim so the same key may speak again. Without this
        the ledger's pending entry stands forever and every later automatic
        occurrence of that key in the scope is a "duplicate"."""
        pending = self._pending_scopes.pop(intent.lineage.utterance_id, None)
        if pending is None:
            return
        scope, generation = pending
        self.dedupe.terminal(scope, intent.semantic_key, TerminalStatus.CANCELLED, generation)

    def terminal(
        self, intent: UtteranceIntent, outcome: TerminalOutcome
    ) -> Lineage:
        if outcome.utterance_id != intent.lineage.utterance_id:
            raise ReaderError("terminal outcome utterance id does not match intent")
        if outcome.batch_id != intent.lineage.batch_id:
            raise ReaderError("terminal outcome batch id does not match intent")
        pending = self._pending_scopes.pop(outcome.utterance_id, None)
        if pending is None:
            raise ReaderError("terminal outcome has no pending utterance")
        scope, generation = pending
        self.dedupe.terminal(scope, intent.semantic_key, outcome.status, generation)
        with self.store._lock:
            lifetime_live = any(
                record.data["lifetime"]["id"] == scope[1]
                for record in self.store._collections.values()
            )
        if not lifetime_live:
            # The scope's lifetime ended while this utterance was in flight,
            # so apply_transaction's purge ran before this record existed. A
            # dedupe scope must not outlive its lifetime - a retained stream
            # occurrence reaches its terminal after its displacement every
            # time, and the ledger would otherwise grow one dead entry per
            # burst message for the life of the session.
            self.dedupe.end_lifetime(scope[1])
        return intent.lineage.terminal(outcome.status, outcome.reason)

    def _collection_ready(self, source_run: str | None = None) -> bool:
        """Whether the Source has left something to read, readable or not.

        Evidence that contradicts itself has arrived; it is not still missing.
        Waiting out the Source timeout would only delay the answer and replace
        the condition with `source_timeout`, so the read proceeds and names it.
        """
        for structure in self._structures.values():
            try:
                view = structure.build(self.store)
            except StructureError:
                continue
            except EvidenceError:
                return True
            if source_run is None or view.source_run == source_run:
                return True
        return False


def _resolve(root: Mapping[str, Any], path: str) -> Any:
    value: Any = root
    for segment in path.split("."):
        if not isinstance(value, Mapping) or segment not in value:
            raise UndeclaredVoiceInput(f"declared input {path!r} is unresolved")
        value = value[segment]
    return value


def _assign(root: dict[str, Any], path: str, value: Any) -> None:
    segments = path.split(".")
    target = root
    for segment in segments[:-1]:
        target = target.setdefault(segment, {})
    target[segments[-1]] = value


def _unfreeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _unfreeze(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_unfreeze(item) for item in value]
    return value
