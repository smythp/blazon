"""Reader-owned retained evidence and deterministic Phase 1 Structure."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import threading
from types import MappingProxyType
from typing import Any, Mapping

from blazon_source_validator import (
    Violation,
    validate_operation_header,
    validate_operation_pieces,
    validate_piece_base,
    validate_replacement_member,
    validate_transaction_envelope,
)

from .map_loader import StructureBinding
from .protocol import SCHEMA


class EvidenceError(ValueError):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.failure: ApplyFailure | None = None


class StructureError(ValueError):
    pass


@dataclass(frozen=True)
class ApplyResult:
    status: str
    source_run: str
    sequence: int
    transaction_id: str
    reason: str | None = None
    currency_changes: tuple[CurrencyChange, ...] = ()
    implicit_ends: tuple[str, ...] = ()


@dataclass(frozen=True)
class CurrencyChange:
    kind: str
    identity: str
    currency: str
    source_run: str
    sequence: int
    transaction_id: str
    lifetime: str | None = None

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "kind": self.kind,
            "id": self.identity,
            "currency": self.currency,
            "source_run": self.source_run,
            "source_sequence": self.sequence,
            "transaction_id": self.transaction_id,
        }
        if self.lifetime is not None:
            result["lifetime"] = self.lifetime
        return result


@dataclass(frozen=True)
class ApplyFailure:
    source_run: str | None
    sequence: int | None
    transaction_id: str | None
    currency_changes: tuple[CurrencyChange, ...]


@dataclass(frozen=True)
class PieceRecord:
    data: Mapping[str, Any]
    source_run: str
    sequence: int
    transaction_id: str


@dataclass(frozen=True)
class CollectionRecord:
    data: Mapping[str, Any]
    members: tuple[str, ...]
    source_run: str
    sequence: int
    transaction_id: str


@dataclass
class _RunState:
    last_sequence: int | None = None
    last_transaction_id: str | None = None
    usable: bool = True


@dataclass(frozen=True)
class _CurrencyRecord:
    kind: str
    identity: str
    source_run: str
    sequence: int
    transaction_id: str
    lifetime: str
    collection: str | None = None


class EvidenceStore:
    """Apply the Phase 1 operation subset atomically and in Source order."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._runs: dict[str, _RunState] = {}
        self._pieces: dict[str, PieceRecord] = {}
        self._collections: dict[str, CollectionRecord] = {}

    def apply(self, message: Mapping[str, Any]) -> ApplyResult:
        with self._lock:
            before = self._currency_snapshot()
            try:
                result = self._apply(message)
            except EvidenceError as error:
                self._fail_initial_run(message)
                after = self._currency_snapshot()
                error.failure = _apply_failure(before, after, message, str(error))
                raise
            after = self._currency_snapshot()
            return ApplyResult(
                status=result.status,
                source_run=result.source_run,
                sequence=result.sequence,
                transaction_id=result.transaction_id,
                reason=result.reason,
                currency_changes=_currency_changes(before, after, message, result),
                implicit_ends=result.implicit_ends,
            )

    def _fail_initial_run(self, message: Mapping[str, Any]) -> None:
        """Retire prior evidence when a declared new run starts malformed."""
        if message.get("type") != "transaction" or message.get("schema") != SCHEMA:
            return
        source_run = message.get("source_run")
        if not isinstance(source_run, str) or not source_run:
            return
        run = self._runs.get(source_run)
        if run is not None and not run.usable:
            return
        if run is not None and run.last_sequence is not None:
            return
        if run is None:
            run = self._runs.setdefault(source_run, _RunState())
        run.usable = False
        self._retire_runs(set(self._runs) - {source_run})

    def _apply(self, message: Mapping[str, Any]) -> ApplyResult:
        # Shape is the standalone validator's; admission, staging and commit
        # stay here. Each stage is checked where the store always checked it:
        # the envelope before any run is registered, each operation's header
        # once the run is admitted, its members after the header, and each
        # replacement member against the frozen snapshot that follows that
        # member's base check. Nothing is preflighted ahead of its stage.
        problem = validate_transaction_envelope(message)
        if problem is not None:
            raise EvidenceError(_envelope_failure(message, problem))
        source_run = message["source_run"]
        transaction_id = message["transaction_id"]
        sequence = message["sequence"]
        operations = message["operations"]

        run = self._runs.setdefault(source_run, _RunState())
        initial_sync = run.last_sequence is None
        # A run this store has never seen may open at any sequence: there is no
        # earlier state here for the missing transactions to contradict. Its
        # first complete snapshot becomes the baseline. The same argument covers
        # a run that opens at sequence 1, so both wait for that snapshot rather
        # than one waiting and the other failing: a runtime restarted under a
        # running game and a game whose first datagram is an end (the pointer
        # left something as the runtime came up) are the ordinary cases, and
        # neither is evidence that the run is unusable.
        late_initial_sync = initial_sync and sequence != 1
        superseded_runs = set(self._runs) - {source_run} if initial_sync else set()
        if not run.usable:
            return ApplyResult(
                "rejected", source_run, sequence, transaction_id, "source_run_unusable"
            )
        if run.last_sequence is not None:
            if sequence == run.last_sequence and transaction_id == run.last_transaction_id:
                return ApplyResult("duplicate", source_run, sequence, transaction_id)
            if sequence <= run.last_sequence:
                return ApplyResult(
                    "rejected", source_run, sequence, transaction_id, "sequence_regression"
                )
            if sequence != run.last_sequence + 1:
                run.usable = False
                return ApplyResult(
                    "rejected", source_run, sequence, transaction_id, "sequence_gap"
                )

        pieces = {
            piece_id: record
            for piece_id, record in self._pieces.items()
            if record.source_run not in superseded_runs
        }
        collections = {
            collection_id: record
            for collection_id, record in self._collections.items()
            if record.source_run not in superseded_runs
        }
        has_complete_replace = False
        implicit_ends: set[str] = set()
        for index, operation in enumerate(operations):
            problem = validate_operation_header(operation, index=index)
            if problem is not None:
                raise EvidenceError(_header_failure(operation, problem))
            name = operation["op"]
            if name == "upsert":
                for member_index, piece in enumerate(_pieces(operation, index)):
                    record = _piece_record(
                        piece,
                        source_run,
                        sequence,
                        transaction_id,
                        index=index,
                        member_index=member_index,
                    )
                    pieces[record.data["id"]] = record
            elif name == "replace":
                has_complete_replace = True
                raw_collection = operation["collection"]
                collection_id = raw_collection["id"]
                collection_kind = raw_collection["kind"]
                collection_lifetime = raw_collection["lifetime"]
                # A complete replace of a kind that is already live is the
                # Source moving on: one thing under the pointer, one popup, one
                # dialogue. The end datagram for the earlier instance may never
                # have arrived, and its lifetime cannot outlive its successor,
                # so end it here. Otherwise two current collections of one kind
                # accumulate and no view can choose between them.
                for other_id in [
                    other_id
                    for other_id, live in collections.items()
                    if other_id != collection_id
                    and live.data.get("kind") == collection_kind
                    and live.source_run == source_run
                    and live.data["lifetime"]["kind"] == collection_lifetime["kind"]
                ]:
                    displaced = collections.get(other_id)
                    if displaced is None:
                        continue
                    ended = displaced.data["lifetime"]["id"]
                    implicit_ends.add(ended)
                    pieces = {
                        piece_id: piece
                        for piece_id, piece in pieces.items()
                        if piece.data["lifetime"]["id"] != ended
                    }
                    collections = {
                        live_id: live
                        for live_id, live in collections.items()
                        if live.data["lifetime"]["id"] != ended
                    }
                member_ids: list[str] = []
                accepted: set[str] = set()
                for member_index, piece in enumerate(_pieces(operation, index)):
                    record = _piece_record(
                        piece,
                        source_run,
                        sequence,
                        transaction_id,
                        index=index,
                        member_index=member_index,
                    )
                    # The frozen snapshot is what the replacement checks read,
                    # and the prefix holds only the members this replace has
                    # already accepted: new set per replace, grown on success.
                    problem = validate_replacement_member(
                        record.data,
                        collection_id=collection_id,
                        previous_member_ids=accepted,
                        index=index,
                        member_index=member_index,
                    )
                    if problem is not None:
                        raise EvidenceError(
                            _member_failure(record.data, collection_id, problem)
                        )
                    piece_id = record.data["id"]
                    member_ids.append(piece_id)
                    accepted.add(piece_id)
                    pieces[piece_id] = record
                old = collections.get(collection_id)
                if old is not None:
                    omitted = set(old.members) - set(member_ids)
                    for piece_id in omitted:
                        record = pieces.get(piece_id)
                        if (
                            record is not None
                            and record.data.get("authority_scope") == "collection"
                        ):
                            pieces.pop(piece_id)
                collections[collection_id] = CollectionRecord(
                    data=_freeze(deepcopy(raw_collection)),
                    members=tuple(member_ids),
                    source_run=source_run,
                    sequence=sequence,
                    transaction_id=transaction_id,
                )
            elif name == "end_lifetime":
                ended_id = operation["lifetime"]["id"]
                pieces = {
                    piece_id: record
                    for piece_id, record in pieces.items()
                    if record.data["lifetime"]["id"] != ended_id
                }
                collections = {
                    collection_id: record
                    for collection_id, record in collections.items()
                    if record.data["lifetime"]["id"] != ended_id
                }
            else:
                # The header check admits exactly the operations staged above.
                # A definition this store does not stage is a programming
                # error between the two, not Source evidence to reject.
                raise RuntimeError(f"operation {name!r} has no store staging")

        if initial_sync and not has_complete_replace:
            # No snapshot yet: set this aside and wait for the next complete
            # replace instead of failing the run. Nothing here was committed,
            # so evidence from an earlier run stays current until this run
            # produces the baseline that supersedes it.
            return ApplyResult(
                "rejected", source_run, sequence, transaction_id, "awaiting_initial_snapshot"
            )
        for superseded_run in superseded_runs:
            self._runs[superseded_run].usable = False
        self._pieces = pieces
        self._collections = collections
        run.last_sequence = sequence
        run.last_transaction_id = transaction_id
        return ApplyResult(
            "applied", source_run, sequence, transaction_id,
            "late_initial_sync" if late_initial_sync else None,
            implicit_ends=tuple(sorted(implicit_ends)),
        )

    def _retire_runs(self, source_runs: set[str]) -> None:
        for source_run in source_runs:
            self._runs[source_run].usable = False
        self._pieces = {
            piece_id: record
            for piece_id, record in self._pieces.items()
            if record.source_run not in source_runs
        }
        self._collections = {
            collection_id: record
            for collection_id, record in self._collections.items()
            if record.source_run not in source_runs
        }

    def _currency_snapshot(self) -> dict[tuple[str, str], _CurrencyRecord]:
        snapshot: dict[tuple[str, str], _CurrencyRecord] = {}
        for identity, record in self._pieces.items():
            if not self._runs[record.source_run].usable:
                continue
            relationships = record.data.get("relationships")
            collection = (
                relationships.get("collection")
                if isinstance(relationships, Mapping)
                and isinstance(relationships.get("collection"), str)
                else None
            )
            snapshot[("piece", identity)] = _CurrencyRecord(
                kind="piece",
                identity=identity,
                source_run=record.source_run,
                sequence=record.sequence,
                transaction_id=record.transaction_id,
                lifetime=record.data["lifetime"]["id"],
                collection=collection,
            )
        for identity, record in self._collections.items():
            if not self._runs[record.source_run].usable:
                continue
            snapshot[("collection", identity)] = _CurrencyRecord(
                kind="collection",
                identity=identity,
                source_run=record.source_run,
                sequence=record.sequence,
                transaction_id=record.transaction_id,
                lifetime=record.data["lifetime"]["id"],
            )
        return snapshot

    def collection(self, kind: str) -> CollectionRecord | None:
        candidates = [
            record
            for record in self._collections.values()
            if record.data.get("kind") == kind
            and self._runs[record.source_run].usable
        ]
        if not candidates:
            return None
        if len(candidates) != 1:
            raise EvidenceError(
                f"expected one current complete collection of kind {kind!r}, "
                f"found {len(candidates)}"
            )
        return candidates[0]

    def piece(self, piece_id: str) -> PieceRecord | None:
        record = self._pieces.get(piece_id)
        if record is None or not self._runs[record.source_run].usable:
            return None
        return record

    def pieces_for_collection(self, collection: CollectionRecord) -> tuple[PieceRecord, ...]:
        result: list[PieceRecord] = []
        for piece_id in collection.members:
            record = self.piece(piece_id)
            if record is None:
                raise EvidenceError(
                    f"complete collection {collection.data['id']!r} has unresolved "
                    f"member {piece_id!r}"
                )
            result.append(record)
        return tuple(result)

    def related_piece(self, collection_id: str, kind: str) -> PieceRecord | None:
        matches = [
            record
            for record in self._pieces.values()
            if self._runs[record.source_run].usable
            and record.data.get("kind") == kind
            and isinstance(record.data.get("relationships"), Mapping)
            and record.data["relationships"].get("collection") == collection_id
        ]
        if not matches:
            return None
        if len(matches) != 1:
            raise EvidenceError(
                f"collection {collection_id!r} has {len(matches)} related {kind!r} pieces"
            )
        return matches[0]


def _currency_changes(
    before: Mapping[tuple[str, str], _CurrencyRecord],
    after: Mapping[tuple[str, str], _CurrencyRecord],
    message: Mapping[str, Any],
    result: ApplyResult,
) -> tuple[CurrencyChange, ...]:
    ended_lifetimes: set[str] = set()
    implicit_ends = set(result.implicit_ends) if result.status == "applied" else set()
    replaced_collections: set[str] = set()
    operations = message.get("operations")
    if result.status == "applied" and isinstance(operations, list):
        for operation in operations:
            if not isinstance(operation, Mapping):
                continue
            if operation.get("op") == "end_lifetime":
                lifetime = operation.get("lifetime")
                if isinstance(lifetime, Mapping) and isinstance(lifetime.get("id"), str):
                    ended_lifetimes.add(lifetime["id"])
            elif operation.get("op") == "replace":
                collection = operation.get("collection")
                if isinstance(collection, Mapping) and isinstance(
                    collection.get("id"), str
                ):
                    replaced_collections.add(collection["id"])

    changes: list[CurrencyChange] = []
    for key in sorted(set(before) | set(after)):
        previous = before.get(key)
        current = after.get(key)
        if previous == current:
            continue
        if previous is not None:
            if result.reason == "sequence_gap":
                currency = "invalidated"
            elif previous.lifetime in ended_lifetimes or previous.lifetime in implicit_ends or (
                current is None
                and previous.collection is not None
                and previous.collection in replaced_collections
            ):
                currency = "expired"
            else:
                currency = "superseded"
            changes.append(
                CurrencyChange(
                    kind=previous.kind,
                    identity=previous.identity,
                    currency=currency,
                    source_run=previous.source_run,
                    sequence=previous.sequence,
                    transaction_id=previous.transaction_id,
                    lifetime=previous.lifetime,
                )
            )
        if current is not None:
            changes.append(
                CurrencyChange(
                    kind=current.kind,
                    identity=current.identity,
                    currency="current",
                    source_run=current.source_run,
                    sequence=current.sequence,
                    transaction_id=current.transaction_id,
                    lifetime=current.lifetime,
                )
            )
    if result.status == "applied":
        # An implicit end is named apart from an announced one so the journal
        # shows which lifetimes the Source ended and which the store inferred.
        # A lifetime the Source did announce is reported once, as announced.
        for lifetime, currency in [
            *((lifetime, "expired") for lifetime in sorted(ended_lifetimes)),
            *(
                (lifetime, "implicit_end")
                for lifetime in sorted(implicit_ends - ended_lifetimes)
            ),
        ]:
            changes.append(
                CurrencyChange(
                    kind="lifetime",
                    identity=lifetime,
                    currency=currency,
                    source_run=result.source_run,
                    sequence=result.sequence,
                    transaction_id=result.transaction_id,
                    lifetime=lifetime,
                )
            )
    return tuple(changes)


def _apply_failure(
    before: Mapping[tuple[str, str], _CurrencyRecord],
    after: Mapping[tuple[str, str], _CurrencyRecord],
    message: Mapping[str, Any],
    reason: str,
) -> ApplyFailure:
    source_run_value = message.get("source_run")
    source_run = (
        source_run_value
        if isinstance(source_run_value, str) and source_run_value
        else None
    )
    sequence_value = message.get("sequence")
    sequence = (
        sequence_value
        if isinstance(sequence_value, int)
        and not isinstance(sequence_value, bool)
        and sequence_value > 0
        else None
    )
    transaction_value = message.get("transaction_id")
    transaction_id = (
        transaction_value
        if isinstance(transaction_value, str) and transaction_value
        else None
    )
    synthetic = ApplyResult(
        status="rejected",
        source_run=source_run or "<invalid>",
        sequence=sequence or 0,
        transaction_id=transaction_id or "<invalid>",
        reason=reason,
    )
    return ApplyFailure(
        source_run=source_run,
        sequence=sequence,
        transaction_id=transaction_id,
        currency_changes=_currency_changes(before, after, message, synthetic),
    )

@dataclass(frozen=True)
class ClosedView:
    data: Mapping[str, Any]
    source_run: str
    collection_sequence: int
    source_sequences: tuple[int, ...]
    source_transactions: tuple[str, ...]
    contributing_pieces: tuple[str, ...]
    structure_entries: tuple[str, ...]
    lifetime: str


class StructureBuilder:
    def __init__(self, binding: StructureBinding):
        self.binding = binding

    def build(self, store: EvidenceStore) -> ClosedView:
        with store._lock:
            return self._build(store)

    def _build(self, store: EvidenceStore) -> ClosedView:
        collection = store.collection(self.binding.collection_kind)
        if collection is None:
            raise StructureError(
                f"collection of kind {self.binding.collection_kind!r} is unavailable"
            )
        collection_id = collection.data["id"]
        members = store.pieces_for_collection(collection)
        expected = {field.key: field for field in self.binding.fields}
        actual: dict[str, PieceRecord] = {}
        for record in members:
            if record.data.get("kind") != "field":
                raise StructureError(
                    f"complete collection {collection_id!r} contains non-field "
                    f"piece {record.data['id']!r}"
                )
            key = _string(record.data.get("key"), "piece.key")
            if key in actual:
                raise StructureError(f"duplicate field key {key!r}")
            actual[key] = record
        missing = set(expected) - set(actual)

        subject_id = _string(collection.data.get("subject"), "collection.subject")
        subject_kind = self.binding.subject_kind
        subject = store.piece(subject_id)
        if subject is None or subject.data.get("kind") != subject_kind:
            raise StructureError(f"collection subject {subject_id!r} is unresolved")
        subject_value = subject.data.get("value")
        if not isinstance(subject_value, Mapping) or subject_value.get("type") != "text":
            raise StructureError(f"{subject_kind} subject must carry typed text")
        subject_name = _string(subject_value.get("text"), "subject.value.text")

        field_view: dict[str, Any] = {}
        structure_entries = [self.binding.id]
        records: list[PieceRecord] = [subject, *members]
        for key, declaration in expected.items():
            if key in missing:
                structure_entries.append(f"{self.binding.id}.unresolved.{key}")
                continue
            record = actual[key]
            try:
                value = record.data.get("value")
                if not isinstance(value, Mapping) or value.get("type") != declaration.value_type:
                    raise StructureError(
                        f"field {key!r} expected value type {declaration.value_type!r}"
                    )
                display = _string(value.get("display"), f"field {key}.value.display")
                if declaration.value_type == "integer":
                    integer = value.get("integer")
                    if not isinstance(integer, int) or isinstance(integer, bool):
                        raise StructureError(f"field {key!r} must carry an integer")
                    closed_value: dict[str, Any] = {
                        "type": "integer",
                        "integer": integer,
                        "display": display,
                    }
                elif declaration.value_type == "text":
                    text = _string(value.get("text"), f"field {key}.value.text")
                    closed_value = {"type": "text", "text": text, "display": display}
                else:
                    code = _string(value.get("code"), f"field {key}.value.code")
                    closed_value = {"type": "enum", "code": code, "display": display}
                label = record.data.get("label")
                if declaration.source_label:
                    if not isinstance(label, Mapping):
                        raise StructureError(f"field {key!r} is missing its Source label")
                    label_text = _string(label.get("text"), f"field {key}.label.text")
                    if label.get("origin") != "runtime_resource":
                        raise StructureError(
                            f"field {key!r} label origin is not runtime_resource"
                        )
                else:
                    if label is not None:
                        raise StructureError(
                            f"field {key!r} unexpectedly claims a Source-observed label"
                        )
                    label_text = declaration.supplied_label
                    structure_entries.append(f"{self.binding.id}.label.{key}")
                field_view[key] = {
                    "id": record.data["id"],
                    "label": label_text,
                    "label_origin": (
                        "runtime_resource" if declaration.source_label else "transcription"
                    ),
                    "value": closed_value,
                }
            except (EvidenceError, StructureError):
                structure_entries.append(f"{self.binding.id}.unresolved.{key}")

        view_data: dict[str, Any] = {
            "collection": {
                "id": collection_id,
                "lifetime": collection.data["lifetime"]["id"],
            },
            "subject": {"id": subject_id, "name": subject_name},
            "fields": field_view,
        }
        if self.binding.focus_required:
            focus = store.related_piece(collection_id, "focus")
            if focus is None:
                raise StructureError("authoritative focus is unavailable")
            if focus.data.get("authority") != "game":
                raise StructureError("focus authority must be game")
            focus_value = focus.data.get("value")
            if not isinstance(focus_value, Mapping):
                raise StructureError("focus must carry a typed value")
            focus_key = _string(focus_value.get("key"), "focus.value.key")
            focus_kind = _string(
                focus_value.get("target_kind"), "focus.value.target_kind"
            )
            if focus_kind == "field" and focus_key not in actual:
                raise StructureError(
                    f"focus field {focus_key!r} is outside the collection"
                )
            if focus_kind not in {"field", "action"}:
                raise StructureError(f"unsupported focus target kind {focus_kind!r}")
            records.append(focus)
            view_data["focus"] = {"key": focus_key, "kind": focus_kind}

        sequences = tuple(sorted({record.sequence for record in records} | {collection.sequence}))
        transactions = tuple(
            sorted(
                {record.transaction_id for record in records}
                | {collection.transaction_id}
            )
        )
        data = _freeze(view_data)
        return ClosedView(
            data=data,
            source_run=collection.source_run,
            collection_sequence=collection.sequence,
            source_sequences=sequences,
            source_transactions=transactions,
            contributing_pieces=tuple(sorted(record.data["id"] for record in records)),
            structure_entries=tuple(structure_entries),
            lifetime=collection.data["lifetime"]["id"],
        )


def _piece_record(
    piece: Mapping[str, Any],
    source_run: str,
    sequence: int,
    transaction_id: str,
    *,
    index: int,
    member_index: int,
) -> PieceRecord:
    """Check one raw member's base shape, then take the detached snapshot.

    The snapshot follows this member's base check and precedes any later
    member's checks and this member's replacement checks, so a copy that
    cannot complete escapes as itself, exactly where it always did.
    """
    problem = validate_piece_base(piece, index=index, member_index=member_index)
    if problem is not None:
        raise EvidenceError(_piece_failure(piece, problem))
    return PieceRecord(
        data=_freeze(deepcopy(piece)),
        source_run=source_run,
        sequence=sequence,
        transaction_id=transaction_id,
    )


def _pieces(
    operation: Mapping[str, Any], index: int
) -> tuple[Mapping[str, Any], ...]:
    """Preflight every member for object shape, then materialize the references."""
    problem = validate_operation_pieces(operation, index=index)
    if problem is not None:
        raise EvidenceError(_pieces_failure(problem))
    return tuple(operation["pieces"])


# The store's diagnostics predate the validator and are read by the runtime
# journal, the Qud listener and the tests, so each stage's first violation is
# rendered back into the exact text that stage produced before adoption. The
# text is built only when its stage fails: a value whose repr cannot be
# formed (an integer past the interpreter digit limit) raises here, at the
# same point it always did, and nothing is formatted ahead of time.

_ENVELOPE_TEXT = {
    "type": "Source message must be a transaction",
    "source_run": "source_run must be a nonempty string",
    "transaction_id": "transaction_id must be a nonempty string",
    "sequence": "sequence must be a positive integer",
    "operations": "operations must be a nonempty array",
}

_SHAPE_TEXT = {
    "object": "must be an object",
    "dict": "must be an object",
    "nonempty_string": "must be a nonempty string",
}


def _envelope_failure(message: Any, problem: Violation) -> str:
    if problem.path == ():
        # apply() takes a Mapping. The store never guarded that; its first
        # field access failed instead, so keep that access: an ordinary
        # non-Mapping argument escapes as it always did, with no retirement.
        message.get("type")
        raise TypeError("Source message must be a mapping")
    field = problem.path[0]
    if field == "schema":
        return f"unsupported Source schema {message.get('schema')!r}"
    return _ENVELOPE_TEXT[field]


def _header_failure(operation: Any, problem: Violation) -> str:
    index = problem.path[1]
    relative = problem.path[2:]
    if relative == ("op",):
        return f"unsupported Phase 1 operation {operation.get('op')!r}"
    if relative == ("collection", "complete"):
        return "replace requires an explicit complete collection"
    if relative[:1] == ("collection",) and len(relative) > 1:
        location = ".".join(relative)
    else:
        location = f"operations[{index}]" + "".join(f".{part}" for part in relative)
    return f"{location} {_SHAPE_TEXT[problem.expected]}"


def _pieces_failure(problem: Violation) -> str:
    index = problem.path[1]
    depth = len(problem.path) - 2
    if depth == 0:
        return f"operations[{index}] must be an object"
    if depth == 1:
        return f"operations[{index}].pieces must be a nonempty array"
    return f"every item in operations[{index}].pieces must be an object"


def _piece_failure(piece: Any, problem: Violation) -> str:
    index = problem.path[1]
    relative = problem.path[4:]
    if relative == ():
        return f"every item in operations[{index}].pieces must be an object"
    if relative == ("id",):
        return "piece.id must be a nonempty string"
    piece_id = piece.get("id")
    if relative == ("currency",):
        return f"piece {piece_id!r} must declare current currency"
    if relative == ("provenance",):
        return f"piece {piece_id!r} must carry provenance"
    if relative == ("value",):
        return f"piece {piece_id!r} must carry a typed value"
    return f"piece {piece_id}.{'.'.join(relative)} {_SHAPE_TEXT[problem.expected]}"


def _member_failure(
    member: Mapping[str, Any], collection_id: str, problem: Violation
) -> str:
    if problem.code == "duplicate":
        return f"duplicate replacement member {member['id']!r}"
    return (
        f"piece {member['id']!r} is not bound to replacement "
        f"collection {collection_id!r}"
    )


def _string(value: Any, location: str) -> str:
    if not isinstance(value, str) or not value:
        raise EvidenceError(f"{location} must be a nonempty string")
    return value


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value
