"""Failure-isolated observation events and a bounded private session journal."""

from __future__ import annotations

import hashlib
import fcntl
import json
import math
import os
import queue
import re
import stat
import threading
import time
import uuid
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol


EVENT_SCHEMA = "blazon.observation/draft-1"
JOURNAL_SCHEMA = "blazon.session-journal/draft-1"
_SESSION_PREFIX = "session-"
_PIN_PREFIX = "pin-"
_SUFFIX = ".jsonl"
_SAFE_TOKEN = re.compile(r"[^A-Za-z0-9._-]")
_SIZE_COMPACTION_HEADROOM = 0.90
_AGE_COMPACTION_EVENT_THRESHOLD = 256
_AGE_COMPACTION_BYTE_THRESHOLD = 256 * 1024
_AGE_COMPACTION_MAX_DELAY_SECONDS = 5.0
_EVENT_ENVELOPE_FIELDS = frozenset(
    {
        "event_schema",
        "session_id",
        "sequence",
        "event_id",
        "recorded_at",
        "previous_event_hash",
        "event_hash",
        "journal_dropped_events",
        "journal_dropped_through_sequence",
        "journal_dropped_event_hash",
        "journal_dropped_events_total",
    }
)
_JOURNAL_TRANSPORT_FIELDS = frozenset(
    {
        "journal_dropped_events",
        "journal_dropped_through_sequence",
        "journal_dropped_event_hash",
        "journal_dropped_events_total",
    }
)
_JOURNAL_DROP_FIELDS = _JOURNAL_TRANSPORT_FIELDS - {
    "journal_dropped_events_total"
}
_PUBLISHER_OWNED_TYPES = frozenset(
    {"session_start", "session_end", "journal_window", "pin_manifest"}
)


class ObservationError(RuntimeError):
    pass


class JournalSafetyError(ObservationError):
    pass


class JournalWriteError(ObservationError):
    pass


class SinkQueueFull(ObservationError):
    pass


@dataclass(frozen=True)
class ObservationPolicy:
    max_age_seconds: float = 30 * 60.0
    max_bytes: int = 8 * 1024 * 1024
    max_event_bytes: int = 1024 * 1024
    queue_size: int = 1024
    close_timeout: float = 1.0
    sync_mode: str = "boundaries"
    remote_upload: bool = False

    def __post_init__(self) -> None:
        if (
            not isinstance(self.max_age_seconds, (int, float))
            or isinstance(self.max_age_seconds, bool)
            or not math.isfinite(self.max_age_seconds)
            or self.max_age_seconds <= 0
            or self.max_age_seconds > timedelta.max.days * 86400.0
        ):
            raise ValueError("observation max_age_seconds must be positive")
        if not isinstance(self.max_bytes, int) or isinstance(self.max_bytes, bool) or self.max_bytes <= 0:
            raise ValueError("observation max_bytes must be positive")
        if (
            not isinstance(self.max_event_bytes, int)
            or isinstance(self.max_event_bytes, bool)
            or self.max_event_bytes <= 0
            or self.max_event_bytes > self.max_bytes
        ):
            raise ValueError(
                "observation max_event_bytes must be positive and no larger than max_bytes"
            )
        if not isinstance(self.queue_size, int) or isinstance(self.queue_size, bool) or self.queue_size <= 0:
            raise ValueError("observation queue_size must be positive")
        if (
            not isinstance(self.close_timeout, (int, float))
            or isinstance(self.close_timeout, bool)
            or not math.isfinite(self.close_timeout)
            or self.close_timeout < 0
            or self.close_timeout > threading.TIMEOUT_MAX
        ):
            raise ValueError("observation close_timeout must be non-negative")
        if self.sync_mode not in {"boundaries", "always"}:
            raise ValueError("observation sync_mode must be 'boundaries' or 'always'")
        if self.remote_upload:
            raise ValueError("remote observation upload is not supported")

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SessionMetadata:
    target: str
    game: str
    build_id: str
    source_version: str

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            if not isinstance(value, str) or not value:
                raise ValueError(f"session {name} must be a nonempty string")
            try:
                value.encode("utf-8")
            except UnicodeEncodeError as error:
                raise ValueError(f"session {name} must be valid UTF-8 text") from error


class EventSink(Protocol):
    name: str
    healthy: bool
    error: BaseException | None

    def offer(self, event: Mapping[str, Any]) -> bool: ...

    def flush(self, timeout: float) -> bool: ...

    def close(self, timeout: float) -> bool: ...


class AsyncSink:
    """Move a possibly slow or failing consumer off every producer thread."""

    def __init__(
        self,
        consumer: Callable[[dict[str, Any]], None],
        *,
        name: str,
        queue_size: int,
        finalizer: Callable[[], None] | None = None,
    ) -> None:
        self.name = name
        self._consumer = consumer
        self._finalizer = finalizer
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(queue_size)
        self._lock = threading.Lock()
        self._healthy = True
        self._error: BaseException | None = None
        self._closed = False
        self._thread = threading.Thread(
            target=self._run, name=f"blazon-observation-{name}", daemon=True
        )
        self._thread.start()

    @property
    def healthy(self) -> bool:
        with self._lock:
            return self._healthy

    @property
    def error(self) -> BaseException | None:
        with self._lock:
            return self._error

    @property
    def stopped(self) -> bool:
        return not self._thread.is_alive()

    def offer(self, event: Mapping[str, Any]) -> bool:
        with self._lock:
            if self._closed or not self._healthy:
                return False
        try:
            self._queue.put_nowait(_plain(event))
            return True
        except queue.Full:
            self._fail(SinkQueueFull(f"observation sink {self.name!r} queue is full"))
            return False

    def flush(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.001)
        return True

    def close(self, timeout: float) -> bool:
        with self._lock:
            first_close = not self._closed
            if first_close:
                self._closed = True
        if first_close:
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                self._fail(
                    SinkQueueFull(f"observation sink {self.name!r} could not close")
                )
        self._thread.join(timeout)
        if self._thread.is_alive():
            self._fail(TimeoutError(f"observation sink {self.name!r} did not stop"))
            return False
        return True

    def _run(self) -> None:
        failed = False
        try:
            while True:
                item = self._queue.get()
                try:
                    if item is None:
                        return
                    if not failed:
                        try:
                            self._consumer(item)
                        except BaseException as error:
                            failed = True
                            self._fail(error)
                finally:
                    self._queue.task_done()
                with self._lock:
                    should_stop = self._closed and self._queue.empty()
                if should_stop:
                    return
        finally:
            if self._finalizer is not None:
                try:
                    self._finalizer()
                except BaseException as error:
                    self._fail(error)

    def _fail(self, error: BaseException) -> None:
        with self._lock:
            if self._healthy:
                self._healthy = False
                self._error = error


class EventPublisher:
    """Assign one versioned, hash-chained order before offering to isolated sinks."""

    def __init__(
        self,
        metadata: SessionMetadata,
        *,
        sinks: tuple[EventSink, ...] = (),
        session_id: str | None = None,
        clock: Callable[[], datetime] | None = None,
        start_fields: Mapping[str, Any] | None = None,
        close_timeout: float = 1.0,
    ) -> None:
        self.metadata = metadata
        self.session_id = session_id or _new_id("session")
        try:
            self.session_id.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError("session_id must be valid UTF-8 text") from error
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sinks = sinks
        self._lock = threading.RLock()
        self._sequence = 0
        self._previous_hash: str | None = None
        self._closed = False
        self._owned_type: str | None = None
        self._close_timeout = close_timeout
        fields = {
            "type": "session_start",
            "target": metadata.target,
            "game": metadata.game,
            "build_id": metadata.build_id,
            "source_version": metadata.source_version,
            "source_run": None,
            "lifetime_id": self.session_id,
        }
        if start_fields:
            fields.update(_plain(start_fields))
        self._publish_owned(fields, "session_start")

    @property
    def sinks(self) -> tuple[EventSink, ...]:
        return self._sinks

    def publish(self, message: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            return self._publish(message, owned_type=self._owned_type)

    def _publish_owned(
        self, message: Mapping[str, Any], owned_type: str
    ) -> dict[str, Any]:
        with self._lock:
            self._owned_type = owned_type
            try:
                return self.publish(message)
            finally:
                self._owned_type = None

    def _publish(
        self,
        message: Mapping[str, Any],
        *,
        owned_type: str | None = None,
    ) -> dict[str, Any]:
        kind = message.get("type")
        if not isinstance(kind, str) or not kind:
            raise ObservationError("observation event type must be a nonempty string")
        if kind in _PUBLISHER_OWNED_TYPES and kind != owned_type:
            raise ObservationError(
                f"observation event type {kind!r} is publisher-owned"
            )
        reserved = _EVENT_ENVELOPE_FIELDS.intersection(message)
        if reserved:
            names = ", ".join(sorted(reserved))
            raise ObservationError(f"observation event sets reserved fields: {names}")
        with self._lock:
            if self._closed:
                raise ObservationError("observation publisher is closed")
            sequence = self._sequence + 1
            event = _plain(message)
            event.update(
                {
                    "event_schema": EVENT_SCHEMA,
                    "session_id": self.session_id,
                    "sequence": sequence,
                    "event_id": f"{self.session_id}:event:{sequence}",
                    "recorded_at": _utc_iso(self._clock()),
                    "previous_event_hash": self._previous_hash,
                }
            )
            event_hash = hashlib.sha256(_canonical(event)).hexdigest()
            event["event_hash"] = event_hash
            self._sequence = sequence
            self._previous_hash = event_hash
            for sink in self._sinks:
                sink.offer(event)
            return _plain(event)

    def close(self, *, status: str = "clean", reason: str | None = None) -> bool:
        end: dict[str, Any] = {"type": "session_end", "status": status}
        if reason is not None:
            end["reason"] = reason
        with self._lock:
            if not self._closed:
                self._publish_owned(end, "session_end")
                self._closed = True
        results = [sink.close(self._close_timeout) for sink in self._sinks]
        return all(results)


@dataclass(frozen=True)
class JournalCorruption:
    offset: int
    reason: str


@dataclass(frozen=True)
class JournalSnapshot:
    events: tuple[dict[str, Any], ...]
    window: dict[str, Any] | None
    corruption: JournalCorruption | None
    pin: dict[str, Any] | None = None
    health: tuple[dict[str, Any], ...] = ()
    records: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class SessionSummary:
    session_id: str
    target: str
    game: str
    started_at: str
    status: str
    path: Path
    corruption: str | None = None
    journal_status: str = "healthy"
    journal_error: str | None = None
    dropped_events: int = 0


@dataclass(frozen=True)
class PinSummary:
    pin_id: str
    session_id: str | None
    event_id: str | None
    label: str | None
    path: Path
    corruption: str | None = None


class JournalWriter:
    """Single-owner writer whose committed state can repair a failed append."""

    def __init__(
        self,
        root: Path,
        session_id: str,
        policy: ObservationPolicy,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.root = Path(root)
        self.session_id = session_id
        self.policy = policy
        self._clock = clock or (lambda: datetime.now(UTC))
        _ensure_private_directory(self.root)
        self._root_fd = _open_directory(self.root)
        self.filename = _session_filename(session_id)
        self.path = self.root / self.filename
        try:
            self._fd, self._pending_filename = _create_unpublished_private_file(
                self._root_fd, self.filename
            )
        except BaseException:
            os.close(self._root_fd)
            raise
        try:
            _lock_active_file(self._fd, self.filename)
        except BaseException:
            os.close(self._fd)
            for name in (self.filename, self._pending_filename):
                try:
                    os.unlink(name, dir_fd=self._root_fd)
                except OSError:
                    pass
            os.close(self._root_fd)
            raise
        self._records: list[dict[str, Any]] = []
        self._record_sizes: list[int] = []
        self._record_bytes = 0
        self._health_records: list[dict[str, Any]] = []
        self._health_bytes = 0
        self._window_bytes = 0
        self._encoded_bytes = 0
        self._dropped_sequence: int | None = None
        self._dropped_hash: str | None = None
        self._dropped_events_total = 0
        self._published = False
        self._closed = False
        self._needs_repair = False

    @property
    def last_sequence(self) -> int:
        if not self._records:
            return 0
        return int(self._records[-1]["sequence"])

    def __call__(self, event: dict[str, Any]) -> None:
        if self._closed:
            raise JournalWriteError("journal writer is closed")
        if self._needs_repair:
            raise JournalWriteError("journal writer requires recovery")
        original_size = len(_event_line(event))
        if original_size > self.policy.max_event_bytes:
            raise JournalWriteError(
                f"event {event.get('event_id')!r} exceeds "
                f"{self.policy.max_event_bytes} bytes"
            )
        prepared = self._prepare_event(event)
        encoded = _event_line(prepared)
        encoded_size = self._encoded_bytes + len(encoded)
        dropped_sequence = self._dropped_sequence
        dropped_hash = self._dropped_hash
        expired_count, expired_bytes, expiry_delay_reached = self._expired_prefix(
            _parse_time(str(prepared["recorded_at"]))
        )
        age_compaction = bool(expired_count) and (
            event["type"] == "session_end"
            or expired_count >= _AGE_COMPACTION_EVENT_THRESHOLD
            or expired_bytes >= _AGE_COMPACTION_BYTE_THRESHOLD
            or expiry_delay_reached
        )
        size_compaction = encoded_size > self.policy.max_bytes
        if age_compaction or size_compaction:
            candidate = [*self._records, prepared]
            candidate_sizes = [*self._record_sizes, len(encoded)]
            record_bytes = self._record_bytes + len(encoded)
            (
                dropped,
                dropped_sequence,
                dropped_hash,
                encoded_size,
                record_bytes,
                window_bytes,
            ) = self._prune(
                candidate,
                candidate_sizes,
                encoded_size=encoded_size,
                record_bytes=record_bytes,
                expired_count=expired_count,
                compact_age=age_compaction or size_compaction,
                compact_size=size_compaction,
                protected_index=(
                    len(candidate) - 1
                    if prepared["type"] not in {"session_start", "session_end"}
                    else None
                ),
            )
            if not dropped:
                raise AssertionError("journal compaction did not drop a record")
            try:
                self._rewrite(
                    candidate,
                    dropped_sequence,
                    dropped_hash,
                    self._health_records,
                )
            except BaseException:
                self._needs_repair = True
                raise
            self._records = candidate
            self._record_sizes = candidate_sizes
            self._record_bytes = record_bytes
            self._window_bytes = window_bytes
            self._encoded_bytes = encoded_size
        else:
            try:
                _write_once(self._fd, encoded)
                if self.policy.sync_mode == "always" or event["type"] in {
                    "session_start",
                    "session_end",
                }:
                    os.fdatasync(self._fd)
            except BaseException:
                # The stable in-memory list deliberately advances only after
                # the whole append succeeds. A later atomic rewrite removes a
                # partial line or an append whose sync outcome is uncertain.
                self._needs_repair = True
                raise
            self._records.append(prepared)
            self._record_sizes.append(len(encoded))
            self._record_bytes += len(encoded)
            self._encoded_bytes = encoded_size
        self._dropped_sequence = dropped_sequence
        self._dropped_hash = dropped_hash
        self._dropped_events_total = int(
            prepared.get("journal_dropped_events_total", self._dropped_events_total)
        )
        if event["type"] == "session_start" and not self._published:
            self._publish()

    def recover_event(
        self,
        event: Mapping[str, Any],
        *,
        reason: str,
        detected_at: str,
    ) -> None:
        """Atomically repair the stable prefix, record the failure, and resume."""
        if self._closed:
            raise JournalWriteError("journal writer is closed")
        original_size = len(_event_line(event))
        if original_size > self.policy.max_event_bytes:
            raise JournalWriteError(
                f"event {event.get('event_id')!r} exceeds "
                f"{self.policy.max_event_bytes} bytes"
            )
        prepared = self._prepare_event(event)
        encoded = _event_line(prepared)
        health = [
            self._health_record(
                reason,
                detected_at=detected_at,
                status="recovered",
                next_sequence=int(prepared["sequence"]),
                dropped_events=max(0, int(prepared["sequence"]) - self.last_sequence - 1),
            ),
        ]
        health_bytes = sum(len(_json_line(record)) for record in health)
        candidate = [*self._records, prepared]
        candidate_sizes = [*self._record_sizes, len(encoded)]
        record_bytes = self._record_bytes + len(encoded)
        encoded_size = record_bytes + health_bytes + self._window_bytes
        expired_count, _expired_bytes, _delay_reached = self._expired_prefix(
            _parse_time(str(prepared["recorded_at"]))
        )
        (
            _dropped,
            dropped_sequence,
            dropped_hash,
            encoded_size,
            record_bytes,
            window_bytes,
        ) = self._prune(
            candidate,
            candidate_sizes,
            encoded_size=encoded_size,
            record_bytes=record_bytes,
            expired_count=expired_count,
            compact_age=True,
            compact_size=encoded_size > self.policy.max_bytes,
            protected_index=(
                len(candidate) - 1
                if prepared["type"] not in {"session_start", "session_end"}
                else None
            ),
        )
        try:
            self._rewrite(candidate, dropped_sequence, dropped_hash, health)
        except BaseException:
            self._needs_repair = True
            raise
        self._records = candidate
        self._record_sizes = candidate_sizes
        self._record_bytes = record_bytes
        self._health_records = health
        self._health_bytes = health_bytes
        self._window_bytes = window_bytes
        self._encoded_bytes = encoded_size
        self._dropped_sequence = dropped_sequence
        self._dropped_hash = dropped_hash
        self._dropped_events_total = int(
            prepared.get("journal_dropped_events_total", self._dropped_events_total)
        )
        self._needs_repair = False
        if not self._published:
            self._publish()

    def finalize_unhealthy(
        self,
        *,
        reason: str,
        detected_at: str,
        last_seen_sequence: int,
    ) -> None:
        """Best-effort final reason when no later event can carry recovery."""
        health = [
            self._health_record(
                reason,
                detected_at=detected_at,
                status="unhealthy",
                next_sequence=None,
                dropped_events=max(0, last_seen_sequence - self.last_sequence),
            ),
        ]
        health_bytes = sum(len(_json_line(record)) for record in health)
        candidate = list(self._records)
        candidate_sizes = list(self._record_sizes)
        record_bytes = self._record_bytes
        encoded_size = record_bytes + health_bytes + self._window_bytes
        expired_count, _expired_bytes, _delay_reached = self._expired_prefix(
            self._clock()
        )
        (
            _dropped,
            dropped_sequence,
            dropped_hash,
            encoded_size,
            record_bytes,
            window_bytes,
        ) = self._prune(
            candidate,
            candidate_sizes,
            encoded_size=encoded_size,
            record_bytes=record_bytes,
            expired_count=expired_count,
            compact_age=True,
            compact_size=encoded_size > self.policy.max_bytes,
        )
        try:
            self._rewrite(candidate, dropped_sequence, dropped_hash, health)
        except BaseException:
            self._needs_repair = True
            raise
        self._records = candidate
        self._record_sizes = candidate_sizes
        self._record_bytes = record_bytes
        self._health_records = health
        self._health_bytes = health_bytes
        self._window_bytes = window_bytes
        self._encoded_bytes = encoded_size
        self._dropped_sequence = dropped_sequence
        self._dropped_hash = dropped_hash
        self._needs_repair = False
        if self._records and not self._published:
            self._publish()

    def close(self) -> None:
        if self._closed:
            return
        try:
            if not self._needs_repair:
                expired_count, _expired_bytes, _delay_reached = self._expired_prefix(
                    self._clock()
                )
                if expired_count:
                    candidate = list(self._records)
                    candidate_sizes = list(self._record_sizes)
                    (
                        _dropped,
                        dropped_sequence,
                        dropped_hash,
                        encoded_size,
                        record_bytes,
                        window_bytes,
                    ) = self._prune(
                        candidate,
                        candidate_sizes,
                        encoded_size=self._encoded_bytes,
                        record_bytes=self._record_bytes,
                        expired_count=expired_count,
                        compact_age=True,
                        compact_size=False,
                    )
                    self._rewrite(
                        candidate,
                        dropped_sequence,
                        dropped_hash,
                        self._health_records,
                    )
                    self._records = candidate
                    self._record_sizes = candidate_sizes
                    self._record_bytes = record_bytes
                    self._window_bytes = window_bytes
                    self._encoded_bytes = encoded_size
                    self._dropped_sequence = dropped_sequence
                    self._dropped_hash = dropped_hash
            assert self._encoded_bytes == (
                self._record_bytes + self._health_bytes + self._window_bytes
            )
        except BaseException:
            self._needs_repair = True
            raise
        finally:
            self._closed = True
            try:
                if not self._published and _publication_is_pending(self.path):
                    for name in (self.filename, self._pending_filename):
                        try:
                            os.unlink(name, dir_fd=self._root_fd)
                        except OSError:
                            pass
            finally:
                try:
                    os.close(self._fd)
                finally:
                    os.close(self._root_fd)

    def _publish(self) -> None:
        """Make a durable start discoverable without losing visible evidence."""
        _remove_publication_marker(self._root_fd, self._pending_filename)
        # Marker removal is the visibility transition. Remember it before the
        # directory sync so a sync failure cannot make close erase a journal
        # that readers can already discover.
        self._published = True
        os.fsync(self._root_fd)

    def _prepare_event(self, event: Mapping[str, Any]) -> dict[str, Any]:
        prepared = _plain(event)
        sequence = int(prepared["sequence"])
        gap = sequence - self.last_sequence - 1
        if gap < 0:
            raise JournalWriteError("journal event sequence regressed")
        if gap:
            prepared["journal_dropped_events"] = gap
            prepared["journal_dropped_through_sequence"] = sequence - 1
            prepared["journal_dropped_event_hash"] = prepared[
                "previous_event_hash"
            ]
        dropped_total = self._dropped_events_total + max(0, gap)
        if dropped_total:
            prepared["journal_dropped_events_total"] = dropped_total
        return prepared

    def _health_record(
        self,
        reason: str,
        *,
        detected_at: str,
        status: str,
        next_sequence: int | None,
        dropped_events: int,
    ) -> dict[str, Any]:
        record = {
            "journal_schema": JOURNAL_SCHEMA,
            "type": "journal_unhealthy",
            "session_id": self.session_id,
            "status": status,
            "reason": reason[:4096],
            "detected_at": detected_at,
            "recorded_at": _utc_iso(self._clock()),
            "dropped_events": dropped_events,
            "dropped_events_total": self._dropped_events_total + dropped_events,
        }
        if next_sequence is not None:
            record["next_sequence"] = next_sequence
        record["journal_record_hash"] = hashlib.sha256(_canonical(record)).hexdigest()
        return record

    def _expired_prefix(self, now: datetime) -> tuple[int, int, bool]:
        try:
            cutoff = now - timedelta(seconds=self.policy.max_age_seconds)
        except OverflowError:
            cutoff = datetime.min.replace(tzinfo=UTC)
        count = 0
        encoded_bytes = 0
        oldest: datetime | None = None
        for record, size in zip(self._records, self._record_sizes):
            if record["type"] in {"session_start", "session_end"}:
                continue
            recorded_at = _parse_time(str(record["recorded_at"]))
            if recorded_at >= cutoff:
                break
            if oldest is None:
                oldest = recorded_at
            count += 1
            encoded_bytes += size
        delay_reached = (
            oldest is not None
            and (cutoff - oldest).total_seconds()
            >= _AGE_COMPACTION_MAX_DELAY_SECONDS
        )
        return count, encoded_bytes, delay_reached

    def _prune(
        self,
        records: list[dict[str, Any]],
        record_sizes: list[int],
        *,
        encoded_size: int,
        record_bytes: int,
        expired_count: int,
        compact_age: bool,
        compact_size: bool,
        protected_index: int | None = None,
    ) -> tuple[bool, int | None, str | None, int, int, int]:
        drop_indices: set[int] = set()
        dropped_sequence = self._dropped_sequence
        dropped_hash = self._dropped_hash
        window_bytes = self._window_bytes

        def drop(index: int) -> None:
            nonlocal dropped_sequence, dropped_hash
            nonlocal encoded_size, record_bytes, window_bytes
            removed = records[index]
            size = record_sizes[index]
            drop_indices.add(index)
            encoded_size -= size
            record_bytes -= size
            dropped_sequence = int(removed["sequence"])
            dropped_hash = str(removed["event_hash"])
            window = self._window(dropped_sequence, dropped_hash)
            next_window_bytes = len(_json_line(window)) if window is not None else 0
            encoded_size += next_window_bytes - window_bytes
            window_bytes = next_window_bytes

        if compact_age:
            remaining = expired_count
            for index, record in enumerate(records):
                if remaining == 0:
                    break
                if record["type"] in {"session_start", "session_end"}:
                    continue
                drop(index)
                remaining -= 1

        compact_size = compact_size or encoded_size > self.policy.max_bytes
        if compact_size:
            target_size = int(
                self.policy.max_bytes * _SIZE_COMPACTION_HEADROOM
            )
            for index, record in enumerate(records):
                if encoded_size <= target_size:
                    break
                if (
                    index in drop_indices
                    or record["type"] in {"session_start", "session_end"}
                    or index == protected_index
                ):
                    continue
                drop(index)
            if (
                encoded_size > self.policy.max_bytes
                and protected_index is not None
                and protected_index not in drop_indices
            ):
                drop(protected_index)
            if encoded_size > self.policy.max_bytes:
                raise JournalWriteError(
                    "session journal metadata and newest event exceed the byte bound"
                )

        if drop_indices:
            retained = [
                (record, size)
                for index, (record, size) in enumerate(zip(records, record_sizes))
                if index not in drop_indices
            ]
            records[:] = [record for record, _size in retained]
            record_sizes[:] = [size for _record, size in retained]
        return (
            bool(drop_indices),
            dropped_sequence,
            dropped_hash,
            encoded_size,
            record_bytes,
            window_bytes,
        )

    def _window(
        self,
        dropped_sequence: int | None,
        dropped_hash: str | None,
    ) -> dict[str, Any] | None:
        if dropped_sequence is None or dropped_hash is None:
            return None
        return {
            "journal_schema": JOURNAL_SCHEMA,
            "type": "journal_window",
            "session_id": self.session_id,
            "dropped_through_sequence": dropped_sequence,
            "dropped_event_hash": dropped_hash,
        }

    def _encoded_size(
        self,
        records: list[dict[str, Any]],
        dropped_sequence: int | None,
        dropped_hash: str | None,
        health: list[dict[str, Any]],
    ) -> int:
        """Recompute encoded bytes from scratch for invariant checks."""
        total = sum(len(_event_line(record)) for record in records)
        total += sum(len(_json_line(record)) for record in health)
        window = self._window(dropped_sequence, dropped_hash)
        if window is not None:
            total += len(_json_line(window))
        return total

    def _rewrite(
        self,
        records: list[dict[str, Any]],
        dropped_sequence: int | None,
        dropped_hash: str | None,
        health: list[dict[str, Any]],
    ) -> None:
        temp_name = f".{self.filename}.{uuid.uuid4().hex}.tmp"
        temp_fd = _create_private_file(self._root_fd, temp_name)
        replaced = False
        try:
            _lock_active_file(temp_fd, temp_name)
            pending_health = list(health)
            for index, record in enumerate(records):
                sequence = int(record["sequence"])
                if index:
                    ready = [
                        item
                        for item in pending_health
                        if item.get("next_sequence") is not None
                        and int(item["next_sequence"]) <= sequence
                    ]
                    for item in ready:
                        _write_once(temp_fd, _json_line(item))
                        pending_health.remove(item)
                _write_once(temp_fd, _event_line(record))
                if index == 0:
                    window = self._window(dropped_sequence, dropped_hash)
                    if window is not None:
                        _write_once(temp_fd, _json_line(window))
            for item in pending_health:
                _write_once(temp_fd, _json_line(item))
            os.fdatasync(temp_fd)
            os.replace(
                temp_name,
                self.filename,
                src_dir_fd=self._root_fd,
                dst_dir_fd=self._root_fd,
            )
            replaced = True
            os.fsync(self._root_fd)
        except BaseException:
            if replaced:
                self._adopt_replacement(temp_fd)
            else:
                os.close(temp_fd)
                try:
                    os.unlink(temp_name, dir_fd=self._root_fd)
                except OSError:
                    pass
            raise
        self._adopt_replacement(temp_fd)

    def _adopt_replacement(self, replacement_fd: int) -> None:
        old_fd = self._fd
        self._fd = replacement_fd
        os.close(old_fd)


class JournalSink:
    """Nonblocking journal queue that drops pressure and retries I/O failures."""

    name = "journal"

    def __init__(
        self,
        writer: JournalWriter,
        *,
        queue_size: int,
        diagnostics: Callable[[Mapping[str, Any]], None] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._writer = writer
        self._limit = queue_size
        # One slot is reserved for session_end and one for the sentinel. An
        # ordinary producer still sees exactly policy.queue_size capacity.
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(queue_size + 2)
        self._diagnostics = diagnostics
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._healthy = True
        self._error: BaseException | None = None
        self._failure_reason: str | None = None
        self._failure_detected_at: str | None = None
        self._retry_event: dict[str, Any] | None = None
        self._close_timeout_error: TimeoutError | None = None
        self._last_seen_sequence = 0
        self._closed = False
        self._thread = threading.Thread(
            target=self._run, name="blazon-observation-journal", daemon=True
        )
        self._thread.start()

    @property
    def healthy(self) -> bool:
        with self._lock:
            return self._healthy

    @property
    def error(self) -> BaseException | None:
        with self._lock:
            return self._error

    @property
    def stopped(self) -> bool:
        return not self._thread.is_alive()

    def offer(self, event: Mapping[str, Any]) -> bool:
        item = _plain(event)
        sequence = int(item["sequence"])
        critical = item.get("type") in {"session_start", "session_end"}
        with self._lock:
            if self._closed:
                return False
            self._last_seen_sequence = max(self._last_seen_sequence, sequence)
            if not critical and self._queue.qsize() >= self._limit:
                return False
            try:
                self._queue.put_nowait(item)
                return True
            except queue.Full:
                # Reserved capacity makes this reachable only after a broken
                # close protocol; keep it loud rather than blocking speech.
                error = SinkQueueFull("observation journal queue exhausted its reserve")
        self._fail(error, item)
        return False

    def flush(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.001)
        return True

    def close(self, timeout: float) -> bool:
        with self._lock:
            first_close = not self._closed
            if first_close:
                self._closed = True
        if first_close:
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                self._fail(
                    SinkQueueFull("observation journal could not queue its close"),
                    None,
                )
        self._thread.join(timeout)
        if self._thread.is_alive():
            self._report_close_timeout(
                TimeoutError("observation journal did not stop")
            )
            return False
        with self._lock:
            if self._close_timeout_error is not None and self._failure_reason is None:
                self._healthy = True
                self._error = None
                self._close_timeout_error = None
        return True

    def _run(self) -> None:
        try:
            while True:
                item = self._queue.get()
                try:
                    if item is None:
                        self._retry_boundary()
                        return
                    self._consume(item)
                finally:
                    self._queue.task_done()
        finally:
            reason, detected_at, last_seen = self._failure_state()
            if reason is not None and detected_at is not None:
                try:
                    self._writer.finalize_unhealthy(
                        reason=reason,
                        detected_at=detected_at,
                        last_seen_sequence=last_seen,
                    )
                except BaseException:
                    pass
            try:
                self._writer.close()
            except BaseException as error:
                self._fail(error, None)

    def _consume(self, item: dict[str, Any]) -> None:
        try:
            if not self._retry_boundary():
                return
            reason, detected_at, _last_seen = self._failure_state()
            if reason is None or detected_at is None:
                self._writer(item)
            else:
                self._writer.recover_event(
                    item,
                    reason=reason,
                    detected_at=detected_at,
                )
                self._mark_recovered()
        except BaseException as error:
            self._fail(error, item)

    def _retry_boundary(self) -> bool:
        with self._lock:
            item = self._retry_event
            reason = self._failure_reason
            detected_at = self._failure_detected_at
        if item is None or reason is None or detected_at is None:
            return True
        try:
            self._writer.recover_event(
                item,
                reason=reason,
                detected_at=detected_at,
            )
        except BaseException as error:
            # Recovery can commit a boundary before a later publication step
            # fails. Do not leave that now-stable sequence in the retry slot:
            # retrying it would regress forever and discard every later event.
            if self._writer.last_sequence >= int(item["sequence"]):
                with self._lock:
                    if self._retry_event is not None and int(
                        self._retry_event["sequence"]
                    ) <= self._writer.last_sequence:
                        self._retry_event = None
            self._fail(error, item)
            return False
        with self._lock:
            self._retry_event = None
        self._mark_recovered()
        return True

    def _failure_state(self) -> tuple[str | None, str | None, int]:
        with self._lock:
            return (
                self._failure_reason,
                self._failure_detected_at,
                self._last_seen_sequence,
            )

    def _mark_recovered(self) -> None:
        with self._lock:
            self._healthy = True
            self._error = None
            self._failure_reason = None
            self._failure_detected_at = None

    def _fail(
        self,
        error: BaseException,
        item: Mapping[str, Any] | None,
    ) -> None:
        report = False
        with self._lock:
            if self._failure_reason is None:
                self._failure_reason = _journal_error_text(error)
                self._failure_detected_at = _utc_iso(self._clock())
                report = True
            self._healthy = False
            self._error = error
            if item is not None and item.get("type") in {
                "session_start",
                "session_end",
            } and int(item["sequence"]) > self._writer.last_sequence:
                self._retry_event = _plain(item)
        if report and self._diagnostics is not None:
            try:
                self._diagnostics(
                    {
                        "type": "journal_unhealthy",
                        "reason": self._failure_reason,
                    }
                )
            except BaseException:
                pass

    def _report_close_timeout(self, error: TimeoutError) -> None:
        report = False
        with self._lock:
            if self._failure_reason is None and self._close_timeout_error is None:
                self._healthy = False
                self._error = error
                self._close_timeout_error = error
                report = True
        if report and self._diagnostics is not None:
            try:
                self._diagnostics(
                    {
                        "type": "journal_unhealthy",
                        "reason": _journal_error_text(error),
                    }
                )
            except BaseException:
                pass


class ObservationSession:
    """Own one publisher and its independent diagnostic/journal sinks."""

    def __init__(
        self,
        metadata: SessionMetadata,
        *,
        root: Path | None = None,
        diagnostics: Callable[[dict[str, Any]], None] | None = None,
        policy: ObservationPolicy | None = None,
        session_id: str | None = None,
        clock: Callable[[], datetime] | None = None,
        strict: bool = True,
    ) -> None:
        self.policy = policy or ObservationPolicy()
        self.session_id = session_id or _new_id("session")
        self._journal: JournalWriter | None = None
        self._journal_sink: JournalSink | None = None
        self._setup_error: BaseException | None = None
        self._publisher_error: BaseException | None = None
        self._emit_lock = threading.Lock()
        sinks: list[EventSink] = []
        if root is not None:
            try:
                self._journal = JournalWriter(
                    Path(root),
                    self.session_id,
                    self.policy,
                    clock=clock,
                )
            except BaseException as error:
                if strict:
                    raise
                self._setup_error = error
            else:
                self._journal_sink = JournalSink(
                    self._journal,
                    queue_size=self.policy.queue_size,
                    diagnostics=diagnostics,
                    clock=clock,
                )
                sinks.append(self._journal_sink)
        if diagnostics is not None:
            sinks.append(
                AsyncSink(
                    diagnostics,
                    name="diagnostics",
                    queue_size=self.policy.queue_size,
                )
            )
        self.publisher = EventPublisher(
            metadata,
            sinks=tuple(sinks),
            session_id=self.session_id,
            clock=clock,
            start_fields={
                "policy": self.policy.as_dict(),
                "journal_status": (
                    "unhealthy" if self._setup_error is not None else "ready"
                ),
                "journal_error": (
                    str(self._setup_error) if self._setup_error is not None else None
                ),
            },
            close_timeout=self.policy.close_timeout,
        )
        self._closed = False
        if self._setup_error is not None and diagnostics is not None:
            try:
                diagnostics(
                    {
                        "type": "journal_unhealthy",
                        "reason": _journal_error_text(self._setup_error),
                    }
                )
            except BaseException:
                pass

    @property
    def journal_path(self) -> Path:
        if self._journal is None:
            raise ObservationError("this observation session has no journal")
        return self._journal.path

    @property
    def healthy(self) -> bool:
        return self._setup_error is None and self._publisher_error is None and all(
            sink.healthy for sink in self.publisher.sinks
        )

    @property
    def error(self) -> BaseException | None:
        if self._setup_error is not None:
            return self._setup_error
        if self._publisher_error is not None:
            return self._publisher_error
        return next(
            (sink.error for sink in self.publisher.sinks if sink.error is not None),
            None,
        )

    def emit(self, message: Mapping[str, Any]) -> dict[str, Any]:
        return self.publisher.publish(message)

    def emit_isolated(self, message: Mapping[str, Any]) -> dict[str, Any] | None:
        with self._emit_lock:
            if self._publisher_error is not None:
                return None
            try:
                return self.publisher.publish(message)
            except (
                ObservationError,
                TypeError,
                ValueError,
                UnicodeError,
                RecursionError,
            ) as error:
                self._publisher_error = error
                return None

    def flush(self) -> bool:
        return all(
            sink.flush(self.policy.close_timeout) for sink in self.publisher.sinks
        )

    def close(self) -> bool:
        return self._finish("clean", None)

    def abort(self, reason: str) -> bool:
        return self._finish("incomplete", reason)

    def _finish(self, status: str, reason: str | None) -> bool:
        if not self._closed:
            self._closed = True
        if self._publisher_error is not None:
            status = "incomplete"
            reason = "observation_event_serialization_failure"
        stopped = self.publisher.close(status=status, reason=reason)
        if self._journal is not None and (
            self._journal_sink is None or self._journal_sink.stopped
        ):
            self._journal.close()
        return stopped


class JournalReader:
    def __init__(self, path: Path):
        self.path = Path(path)

    def read(self) -> JournalSnapshot:
        try:
            data = _read_private_file(self.path)
        except (OSError, JournalSafetyError) as error:
            return JournalSnapshot((), None, JournalCorruption(0, str(error)))
        events: list[dict[str, Any]] = []
        health: list[dict[str, Any]] = []
        records: list[dict[str, Any]] = []
        window: dict[str, Any] | None = None
        pin: dict[str, Any] | None = None
        offset = 0
        expected_previous: str | None = None
        previous_sequence: int | None = None
        allow_gaps = False
        journal_session_id: str | None = None
        seen_end = False
        for raw in data.splitlines(keepends=True):
            line_offset = offset
            offset += len(raw)
            if not raw.endswith(b"\n"):
                return JournalSnapshot(
                    tuple(events),
                    window,
                    JournalCorruption(line_offset, "truncated JSON line"),
                    pin,
                )
            try:
                value = json.loads(
                    raw.decode("utf-8"), parse_constant=_reject_json_constant
                )
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
                return JournalSnapshot(
                    tuple(events),
                    window,
                    JournalCorruption(line_offset, f"invalid JSON: {error}"),
                    pin,
                )
            if not isinstance(value, dict):
                return JournalSnapshot(
                    tuple(events),
                    window,
                    JournalCorruption(line_offset, "journal record is not an object"),
                    pin,
                )
            if value.get("type") == "journal_window":
                dropped_sequence = value.get("dropped_through_sequence")
                dropped_hash = value.get("dropped_event_hash")
                if (
                    value.get("journal_schema") != JOURNAL_SCHEMA
                    or len(events) != 1
                    or events[0].get("type") != "session_start"
                    or window is not None
                    or value.get("session_id") != journal_session_id
                    or not isinstance(dropped_sequence, int)
                    or isinstance(dropped_sequence, bool)
                    or dropped_sequence <= events[0].get("sequence", 0)
                    or not isinstance(dropped_hash, str)
                    or not dropped_hash
                ):
                    return JournalSnapshot(
                        tuple(events),
                        window,
                        JournalCorruption(line_offset, "invalid journal window"),
                        pin,
                    )
                window = value
                expected_previous = dropped_hash
                previous_sequence = dropped_sequence
                continue
            if value.get("type") == "pin_manifest":
                pin_id = value.get("pin_id")
                selected_event_id = value.get("event_id")
                created_at = value.get("created_at")
                event_ids = value.get("event_ids")
                label = value.get("label")
                if (
                    value.get("journal_schema") != JOURNAL_SCHEMA
                    or events
                    or pin
                    or not isinstance(pin_id, str)
                    or not pin_id
                    or not isinstance(selected_event_id, str)
                    or not selected_event_id
                    or not isinstance(created_at, str)
                    or not _is_utc_time(created_at)
                    or not isinstance(event_ids, list)
                    or (label is not None and not isinstance(label, str))
                ):
                    return JournalSnapshot(
                        tuple(events),
                        window,
                        JournalCorruption(line_offset, "invalid pin manifest"),
                        pin,
                    )
                pin = value
                allow_gaps = True
                manifest_session_id = value.get("session_id")
                if not isinstance(manifest_session_id, str) or not manifest_session_id:
                    return JournalSnapshot(
                        tuple(events),
                        window,
                        JournalCorruption(line_offset, "invalid pin session identity"),
                        pin,
                    )
                journal_session_id = manifest_session_id
                continue
            if value.get("type") == "journal_unhealthy":
                reason = value.get("reason")
                status_value = value.get("status")
                detected_at = value.get("detected_at")
                recorded_at = value.get("recorded_at")
                dropped_events = value.get("dropped_events")
                dropped_events_total = value.get("dropped_events_total")
                next_sequence = value.get("next_sequence")
                claimed_health_hash = value.get("journal_record_hash")
                unsigned_health = dict(value)
                unsigned_health.pop("journal_record_hash", None)
                if (
                    value.get("journal_schema") != JOURNAL_SCHEMA
                    or not events
                    or value.get("session_id") != journal_session_id
                    or status_value not in {"unhealthy", "recovered"}
                    or not isinstance(reason, str)
                    or not reason
                    or not isinstance(detected_at, str)
                    or not _is_utc_time(detected_at)
                    or not isinstance(recorded_at, str)
                    or not _is_utc_time(recorded_at)
                    or not isinstance(dropped_events, int)
                    or isinstance(dropped_events, bool)
                    or dropped_events < 0
                    or not isinstance(dropped_events_total, int)
                    or isinstance(dropped_events_total, bool)
                    or dropped_events_total < dropped_events
                    or not isinstance(claimed_health_hash, str)
                    or claimed_health_hash
                    != hashlib.sha256(_canonical(unsigned_health)).hexdigest()
                    or (
                        next_sequence is not None
                        and (
                            not isinstance(next_sequence, int)
                            or isinstance(next_sequence, bool)
                            or next_sequence < 1
                        )
                    )
                ):
                    return JournalSnapshot(
                        tuple(events),
                        window,
                        JournalCorruption(line_offset, "invalid journal health record"),
                        pin,
                    )
                health.append(value)
                records.append(value)
                continue
            if seen_end:
                return JournalSnapshot(
                    tuple(events),
                    window,
                    JournalCorruption(line_offset, "event appears after session_end"),
                    pin,
                )
            event_session_id = value.get("session_id")
            if not isinstance(event_session_id, str) or not event_session_id:
                return JournalSnapshot(
                    tuple(events),
                    window,
                    JournalCorruption(line_offset, "invalid session identity"),
                    pin,
                )
            if journal_session_id is None:
                journal_session_id = event_session_id
            if event_session_id != journal_session_id:
                return JournalSnapshot(
                    tuple(events),
                    window,
                    JournalCorruption(line_offset, "event session identity mismatch"),
                    pin,
                )
            if not events and value.get("type") != "session_start":
                return JournalSnapshot(
                    tuple(events),
                    window,
                    JournalCorruption(line_offset, "journal does not begin with session_start"),
                    pin,
                )
            if events and value.get("type") == "session_start":
                return JournalSnapshot(
                    tuple(events),
                    window,
                    JournalCorruption(line_offset, "duplicate session_start"),
                    pin,
                )
            problem = _validate_event(
                value,
                expected_previous=expected_previous,
                previous_sequence=previous_sequence,
                allow_gaps=allow_gaps,
            )
            if problem is not None:
                return JournalSnapshot(
                    tuple(events), window, JournalCorruption(line_offset, problem), pin
                )
            events.append(value)
            records.append(value)
            expected_previous = str(value["event_hash"])
            previous_sequence = int(value["sequence"])
            seen_end = value.get("type") == "session_end"
        if not events:
            return JournalSnapshot(
                (),
                window,
                JournalCorruption(offset, "journal is empty or lacks session_start"),
                pin,
            )
        if pin is not None:
            event_ids = pin.get("event_ids")
            retained_ids = [event["event_id"] for event in events]
            if (
                not isinstance(event_ids, list)
                or event_ids != retained_ids
                or pin.get("event_id") not in event_ids
            ):
                return JournalSnapshot(
                    tuple(events),
                    window,
                    JournalCorruption(offset, "pin manifest does not match retained events"),
                    pin,
                )
        return JournalSnapshot(
            tuple(events),
            window,
            None,
            pin,
            tuple(health),
            tuple(records),
        )


class JournalFollower:
    """Replay the current bounded window and deduplicate after atomic replacement."""

    def __init__(
        self,
        path: Path,
        *,
        after_event_id: str | None = None,
        allow_corrupt_prefix: bool = False,
    ):
        self.path = Path(path)
        self._delivered: set[str] = set()
        self._after_event_id = after_event_id
        self._after_seen = after_event_id is None
        self._session_id: str | None = None
        self._allow_corrupt_prefix = allow_corrupt_prefix
        self.corruption: JournalCorruption | None = None

    def poll(self) -> list[dict[str, Any]]:
        snapshot = JournalReader(self.path).read()
        if snapshot.corruption is not None and not self._allow_corrupt_prefix:
            raise ObservationError(snapshot.corruption.reason)
        if snapshot.events:
            session_id = str(snapshot.events[0]["session_id"])
            if self._session_id is not None and session_id != self._session_id:
                raise ObservationError(
                    f"journal changed from session {self._session_id!r} to a "
                    "different session"
                )
        if self._after_event_id is not None and snapshot.events:
            resume_sequence = _event_sequence(self._after_event_id)
            if (
                resume_sequence is None
                or self._after_event_id != f"{session_id}:event:{resume_sequence}"
            ):
                raise ObservationError(
                    f"resume event {self._after_event_id!r} belongs to a different "
                    "session or is malformed"
                )
        if snapshot.events and self._session_id is None:
            self._session_id = str(snapshot.events[0]["session_id"])
        result: list[dict[str, Any]] = []
        replay = snapshot.records or snapshot.events
        for event in replay:
            event_id_value = event.get("event_id")
            event_id = (
                str(event_id_value)
                if isinstance(event_id_value, str)
                else "journal:" + hashlib.sha256(_canonical(event)).hexdigest()
            )
            if not self._after_seen:
                if event_id == self._after_event_id:
                    self._after_seen = True
                continue
            if event_id not in self._delivered:
                self._delivered.add(event_id)
                result.append(event)
        if not self._after_seen and self._after_event_id is not None:
            resume_sequence = _event_sequence(self._after_event_id)
            if (
                snapshot.window is not None
                and resume_sequence is not None
                and resume_sequence <= snapshot.window["dropped_through_sequence"]
            ):
                raise ObservationError(
                    f"resume event {self._after_event_id!r} expired at journal window "
                    f"{snapshot.window['dropped_through_sequence']}"
                )
            if any(event["type"] == "session_end" for event in snapshot.events):
                raise ObservationError(
                    f"resume event {self._after_event_id!r} is not in the retained session"
                )
        self.corruption = snapshot.corruption
        return result


def default_state_root() -> Path:
    state = os.environ.get("XDG_STATE_HOME")
    if state and Path(state).is_absolute():
        base = Path(state)
    else:
        base = Path.home() / ".local" / "state"
    return base / "blazon" / "observation"


def list_sessions(root: Path) -> list[SessionSummary]:
    root = Path(root)
    if not root.exists():
        return []
    _validate_private_directory(root)
    summaries: list[SessionSummary] = []
    for path in sorted(root.glob(f"{_SESSION_PREFIX}*{_SUFFIX}")):
        if _publication_is_pending(path):
            continue
        snapshot = JournalReader(path).read()
        if not snapshot.events:
            if snapshot.corruption is not None:
                summaries.append(
                    SessionSummary(
                        session_id=path.stem,
                        target="unknown",
                        game="unknown",
                        started_at=datetime.fromtimestamp(
                            path.lstat().st_mtime, tz=UTC
                        ).isoformat(),
                        status="corrupt",
                        path=path,
                        corruption=snapshot.corruption.reason,
                        journal_status="corrupt",
                        journal_error=snapshot.corruption.reason,
                    )
                )
            continue
        start = snapshot.events[0]
        end = next(
            (event for event in reversed(snapshot.events) if event["type"] == "session_end"),
            None,
        )
        status = str(end["status"]) if end is not None else "incomplete"
        latest_health = snapshot.health[-1] if snapshot.health else None
        journal_status = (
            str(latest_health["status"])
            if latest_health is not None
            else "healthy"
        )
        journal_error = (
            str(latest_health["reason"])
            if latest_health is not None
            else None
        )
        dropped_events = max(
            (
                int(event.get("journal_dropped_events_total", 0))
                for event in snapshot.events
            ),
            default=0,
        )
        if latest_health is not None and journal_status == "unhealthy":
            dropped_events = max(
                dropped_events,
                int(latest_health.get("dropped_events_total", 0)),
            )
            status = "unhealthy"
        if snapshot.corruption is not None:
            status = "corrupt"
            journal_status = "corrupt"
            journal_error = snapshot.corruption.reason
        summaries.append(
            SessionSummary(
                session_id=str(start["session_id"]),
                target=str(start.get("target", "unknown")),
                game=str(start.get("game", "unknown")),
                started_at=str(start["recorded_at"]),
                status=status,
                path=path,
                corruption=(
                    snapshot.corruption.reason if snapshot.corruption is not None else None
                ),
                journal_status=journal_status,
                journal_error=journal_error,
                dropped_events=dropped_events,
            )
        )
    summaries.sort(key=lambda item: (item.started_at, item.session_id))
    return summaries


def list_pins(root: Path) -> list[PinSummary]:
    root = Path(root)
    if not root.exists():
        return []
    _validate_private_directory(root)
    pins: list[PinSummary] = []
    for path in sorted(root.glob(f"{_PIN_PREFIX}*{_SUFFIX}")):
        if _publication_is_pending(path):
            continue
        snapshot = JournalReader(path).read()
        if snapshot.corruption is not None:
            manifest = snapshot.pin or {}
            manifest_pin_id = manifest.get("pin_id")
            session_id = manifest.get("session_id")
            event_id = manifest.get("event_id")
            label = manifest.get("label")
            pins.append(
                PinSummary(
                    pin_id=(
                        manifest_pin_id
                        if isinstance(manifest_pin_id, str) and manifest_pin_id
                        else path.stem
                    ),
                    session_id=(session_id if isinstance(session_id, str) else None),
                    event_id=(event_id if isinstance(event_id, str) else None),
                    label=(label if isinstance(label, str) else None),
                    path=path,
                    corruption=snapshot.corruption.reason,
                )
            )
            continue
        if snapshot.pin is None:
            continue
        manifest = snapshot.pin
        pins.append(
            PinSummary(
                pin_id=str(manifest["pin_id"]),
                session_id=str(manifest["session_id"]),
                event_id=str(manifest["event_id"]),
                label=(str(manifest["label"]) if manifest.get("label") else None),
                path=path,
            )
        )
    return pins


def pin_event(
    root: Path,
    *,
    session_id: str,
    event_id: str,
    label: str | None = None,
) -> PinSummary:
    root = Path(root)
    summary = _find_session(root, session_id)
    snapshot = JournalReader(summary.path).read()
    if snapshot.corruption is not None:
        raise ObservationError(f"cannot pin corrupt session: {snapshot.corruption.reason}")
    selected = next(
        (event for event in snapshot.events if event.get("event_id") == event_id), None
    )
    if selected is None:
        raise ObservationError(f"event {event_id!r} is not in session {session_id!r}")
    keys = _correlation_values(selected)
    correlated_ids = {str(selected["event_id"])}
    changed = True
    while changed:
        changed = False
        for event in snapshot.events:
            event_id_value = str(event["event_id"])
            event_keys = _correlation_values(event)
            if event_id_value in correlated_ids or bool(keys & event_keys):
                if event_id_value not in correlated_ids:
                    correlated_ids.add(event_id_value)
                    changed = True
                new_keys = event_keys - keys
                if new_keys:
                    keys.update(new_keys)
                    changed = True
    correlated = [
        event
        for event in snapshot.events
        if event["type"] == "session_start"
        or str(event["event_id"]) in correlated_ids
    ]
    pin_id = _new_id("pin")
    filename = _pin_filename(pin_id)
    manifest = {
        "journal_schema": JOURNAL_SCHEMA,
        "type": "pin_manifest",
        "pin_id": pin_id,
        "session_id": session_id,
        "event_id": event_id,
        "label": label,
        "created_at": _utc_iso(datetime.now(UTC)),
        "event_ids": [event["event_id"] for event in correlated],
    }
    with ExitStack() as resources:
        root_fd = _open_directory(root)
        resources.callback(os.close, root_fd)
        descriptor, pending_filename = _create_unpublished_private_file(
            root_fd, filename
        )
        resources.callback(os.close, descriptor)
        published = False
        try:
            _write_once(descriptor, _json_line(manifest))
            for event in correlated:
                _write_once(descriptor, _event_line(event))
            os.fdatasync(descriptor)
            _remove_publication_marker(root_fd, pending_filename)
            published = True
            os.fsync(root_fd)
        except BaseException:
            if not published:
                for name in (filename, pending_filename):
                    try:
                        os.unlink(name, dir_fd=root_fd)
                    except OSError:
                        pass
            raise
    return PinSummary(pin_id, session_id, event_id, label, root / filename)


def delete_session(root: Path, session_id: str) -> Path:
    root = Path(root)
    try:
        summary = _find_session(root, session_id)
    except ObservationError:
        # A journal that failed before publication, or was already deleted,
        # can still leave raw evidence behind; it must stay deletable by
        # the same identity, or a failed raw move on a prior delete would
        # strand it forever. A corrupt journal is listed under a fallback
        # id, so a delete by the true id must still remove that journal
        # file rather than report success over stranded evidence.
        unlisted_journal = root / _session_filename(session_id)
        token = _token(session_id)
        for name in (token, token.removeprefix(_SESSION_PREFIX)):
            orphan = root / "raw" / name
            if orphan.is_dir():
                if unlisted_journal.is_file():
                    destination = _move_to_trash(root, unlisted_journal)
                    _trash_raw_directory(root, orphan)
                    return destination
                return _trash_raw_directory(root, orphan)
        if unlisted_journal.is_file():
            return _move_to_trash(root, unlisted_journal)
        raise
    destination = _move_to_trash(root, summary.path)
    # Raw draw evidence lives under the same deletion rules as the journal.
    # The directory name is derived from the journal filename, not the
    # caller's identity: a corrupt journal is listed under a fallback id
    # that would otherwise silently miss its raw evidence.
    raw_dir = root / "raw" / summary.path.stem.removeprefix(_SESSION_PREFIX)
    if raw_dir.is_dir():
        _trash_raw_directory(root, raw_dir)
    return destination


def _trash_raw_directory(root: Path, raw_dir: Path) -> Path:
    _refuse_live_raw_directory(raw_dir)
    return _move_directory_to_trash(root, raw_dir)


def _refuse_live_raw_directory(raw_dir: Path) -> None:
    """Only the newest segment can be a live writer's active segment."""
    for segment in sorted(raw_dir.glob("segment-*.jsonl"), reverse=True):
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        try:
            descriptor = os.open(segment, flags)
        except OSError:
            continue
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise ObservationError(
                    f"cannot delete active raw evidence {segment.name!r}"
                ) from error
        finally:
            os.close(descriptor)
        return


def _move_directory_to_trash(root: Path, path: Path) -> Path:
    _validate_private_directory(root)
    trash = root / "trash"
    _ensure_private_directory(trash)
    destination = trash / f"raw-{path.name}.{uuid.uuid4().hex}.deleted"
    os.rename(path, destination)
    for directory in (path.parent, trash):
        descriptor = _open_directory(directory)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    return destination


def delete_pin(root: Path, pin_id: str) -> Path:
    root = Path(root)
    match = next((pin for pin in list_pins(root) if pin.pin_id == pin_id), None)
    if match is None:
        raise ObservationError(f"unknown pin {pin_id!r}")
    return _move_to_trash(root, match.path)


def _find_session(root: Path, session_id: str) -> SessionSummary:
    match = next(
        (summary for summary in list_sessions(root) if summary.session_id == session_id),
        None,
    )
    if match is None:
        raise ObservationError(f"unknown session {session_id!r}")
    return match


def _move_to_trash(root: Path, path: Path) -> Path:
    _validate_private_directory(root)
    trash = root / "trash"
    _ensure_private_directory(trash)
    destination = trash / f"{path.name}.{uuid.uuid4().hex}.deleted"
    with ExitStack() as resources:
        root_fd = _open_directory(root)
        resources.callback(os.close, root_fd)
        trash_fd = _open_directory(trash)
        resources.callback(os.close, trash_fd)
        descriptor = _open_private_file(root_fd, path.name, os.O_RDONLY)
        resources.callback(os.close, descriptor)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ObservationError(
                f"cannot delete active observation file {path.name!r}"
            ) from error
        locked_metadata = os.fstat(descriptor)
        try:
            named_metadata = os.stat(
                path.name,
                dir_fd=root_fd,
                follow_symlinks=False,
            )
        except OSError as error:
            raise ObservationError(
                f"cannot delete active observation file {path.name!r}; "
                "the path changed during deletion"
            ) from error
        if (
            locked_metadata.st_dev != named_metadata.st_dev
            or locked_metadata.st_ino != named_metadata.st_ino
        ):
            raise ObservationError(
                f"cannot delete active observation file {path.name!r}; "
                "the path changed during deletion"
            )
        os.replace(
            path.name,
            destination.name,
            src_dir_fd=root_fd,
            dst_dir_fd=trash_fd,
        )
        os.fsync(root_fd)
        os.fsync(trash_fd)
    return destination


def _validate_event(
    event: Mapping[str, Any],
    *,
    expected_previous: str | None,
    previous_sequence: int | None,
    allow_gaps: bool,
) -> str | None:
    if event.get("event_schema") != EVENT_SCHEMA:
        return "unknown event schema"
    kind = event.get("type")
    if not isinstance(kind, str) or not kind:
        return "invalid event type"
    recorded_at = event.get("recorded_at")
    if not isinstance(recorded_at, str) or not _is_utc_time(recorded_at):
        return "invalid recorded_at UTC timestamp"
    sequence = event.get("sequence")
    if not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 1:
        return "invalid event sequence"
    if kind == "session_start":
        if sequence != 1:
            return "session_start must be sequence 1"
        for field in ("target", "game", "build_id", "source_version"):
            if not isinstance(event.get(field), str) or not event.get(field):
                return f"session_start has invalid {field}"
    if kind == "session_end" and event.get("status") not in {"clean", "incomplete"}:
        return "session_end has invalid status"
    transport = _JOURNAL_TRANSPORT_FIELDS.intersection(event)
    drop_transport = _JOURNAL_DROP_FIELDS.intersection(event)
    dropped_total = event.get("journal_dropped_events_total")
    if dropped_total is not None and (
        not isinstance(dropped_total, int)
        or isinstance(dropped_total, bool)
        or dropped_total < 1
    ):
        return "journal cumulative dropped-event count is invalid"
    if previous_sequence is not None:
        if sequence <= previous_sequence:
            return "event sequence gap or regression"
        gap = sequence - previous_sequence - 1
        if not allow_gaps and gap:
            if drop_transport != _JOURNAL_DROP_FIELDS or dropped_total is None:
                return "event sequence gap lacks journal drop metadata"
            if event.get("journal_dropped_events") != gap:
                return "journal dropped-event count does not match sequence gap"
            if dropped_total < gap:
                return "journal cumulative dropped-event count is too small"
            if event.get("journal_dropped_through_sequence") != sequence - 1:
                return "journal dropped-through sequence is invalid"
            if event.get("journal_dropped_event_hash") != event.get(
                "previous_event_hash"
            ):
                return "journal dropped-event hash is invalid"
        elif not allow_gaps and drop_transport:
            return "journal drop metadata appears without a sequence gap"
    elif transport:
        return "session_start cannot carry journal drop metadata"
    if (
        not allow_gaps
        and not drop_transport
        and event.get("previous_event_hash") != expected_previous
    ):
        return "previous event hash mismatch"
    claimed = event.get("event_hash")
    unsigned = dict(event)
    unsigned.pop("event_hash", None)
    for field in _JOURNAL_TRANSPORT_FIELDS:
        unsigned.pop(field, None)
    try:
        actual = hashlib.sha256(_canonical(unsigned)).hexdigest()
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        return "event cannot be canonicalized as UTF-8 JSON"
    if claimed != actual:
        return "event hash mismatch"
    expected_id = f"{event.get('session_id')}:event:{sequence}"
    if event.get("event_id") != expected_id:
        return "event identity mismatch"
    return None


def _correlation_values(event: Mapping[str, Any]) -> set[str]:
    keys = {
        "command_id",
        "utterance_id",
        "batch_id",
        "checkpoint_id",
        "stop_id",
    }
    values = {
        str(event[key]) for key in keys if isinstance(event.get(key), str)
    }
    speaker = event.get("speaker_message")
    if isinstance(speaker, Mapping):
        values.update(
            str(speaker[key]) for key in keys if isinstance(speaker.get(key), str)
        )
    used_by = event.get("used_by_utterance_id")
    if isinstance(used_by, str):
        values.add(used_by)
    for field in ("cancelled_utterances", "source_transactions"):
        items = event.get(field)
        if isinstance(items, list):
            values.update(str(item) for item in items if isinstance(item, str))
    transaction_id = event.get("transaction_id")
    if isinstance(transaction_id, str):
        values.add(transaction_id)
    return values


def _session_filename(session_id: str) -> str:
    return f"{_SESSION_PREFIX}{_token(session_id)}{_SUFFIX}"


def _pending_filename(filename: str) -> str:
    return f".{filename}.pending"


def _pin_filename(pin_id: str) -> str:
    return f"{_PIN_PREFIX}{_token(pin_id)}{_SUFFIX}"


def _token(value: str) -> str:
    token = _SAFE_TOKEN.sub("_", value)
    if not token or token in {".", ".."}:
        raise JournalSafetyError("unsafe journal identity")
    return token


def _event_sequence(event_id: str) -> int | None:
    try:
        value = event_id.rsplit(":event:", 1)[1]
        sequence = int(value)
        return sequence if sequence > 0 else None
    except (IndexError, ValueError):
        return None


def _new_id(prefix: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    return f"{prefix}:{stamp}:{uuid.uuid4().hex}"


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ObservationError("observation clock must return a timezone-aware datetime")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _is_utc_time(value: str) -> bool:
    if not value.endswith("Z"):
        return False
    try:
        parsed = datetime.fromisoformat(value.removesuffix("Z") + "+00:00")
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() == timedelta(0)


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, datetime):
        return _utc_iso(value)
    return value


def _journal_error_text(error: BaseException) -> str:
    detail = str(error).strip()
    name = type(error).__name__
    return f"{name}: {detail}" if detail else name


def _canonical(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        _plain(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number {value}")


def _json_line(value: Mapping[str, Any]) -> bytes:
    return _canonical(value) + b"\n"


def _event_line(event: Mapping[str, Any]) -> bytes:
    return _json_line(event)


def _ensure_private_directory(path: Path) -> None:
    try:
        path.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        pass
    _validate_private_directory(path)


def _validate_private_directory(path: Path) -> None:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise JournalSafetyError(f"journal directory is unavailable: {path}") from error
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or metadata.st_uid != os.getuid()
        or stat.S_IMODE(metadata.st_mode) != 0o700
    ):
        raise JournalSafetyError(
            f"journal directory must be owned by the current user with mode 0700: {path}"
        )


def _open_directory(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise JournalSafetyError(f"journal directory is unsafe: {path}") from error
    metadata = os.fstat(descriptor)
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or metadata.st_uid != os.getuid()
        or stat.S_IMODE(metadata.st_mode) != 0o700
    ):
        os.close(descriptor)
        raise JournalSafetyError(f"journal directory is unsafe: {path}")
    return descriptor


def _create_private_file(root_fd: int, name: str) -> int:
    flags = (
        os.O_WRONLY
        | os.O_APPEND
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_CLOEXEC", 0)
    )
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, 0o600, dir_fd=root_fd)
    except OSError as error:
        raise JournalSafetyError(f"journal file is unsafe or unavailable: {name}") from error
    try:
        _validate_private_file(descriptor, name)
    except BaseException:
        try:
            os.unlink(name, dir_fd=root_fd)
        except OSError:
            pass
        raise
    return descriptor


def _create_unpublished_private_file(
    root_fd: int, filename: str
) -> tuple[int, str]:
    pending_filename = _pending_filename(filename)
    pending_fd = _create_private_file(root_fd, pending_filename)
    try:
        os.close(pending_fd)
        os.fsync(root_fd)
        descriptor = _create_private_file(root_fd, filename)
    except BaseException:
        try:
            os.unlink(pending_filename, dir_fd=root_fd)
        except OSError:
            pass
        raise
    return descriptor, pending_filename


def _remove_publication_marker(root_fd: int, pending_filename: str) -> None:
    try:
        os.unlink(pending_filename, dir_fd=root_fd)
    except FileNotFoundError:
        pass


def _publication_is_pending(path: Path) -> bool:
    try:
        (path.parent / _pending_filename(path.name)).lstat()
    except FileNotFoundError:
        return False
    return True


def _open_private_file(root_fd: int, name: str, flags: int) -> int:
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=root_fd)
    except OSError as error:
        raise JournalSafetyError(f"journal file is unsafe or unavailable: {name}") from error
    _validate_private_file(descriptor, name)
    return descriptor


def _validate_private_file(descriptor: int, name: str) -> None:
    metadata = os.fstat(descriptor)
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_uid != os.getuid()
        or stat.S_IMODE(metadata.st_mode) != 0o600
        or metadata.st_nlink != 1
    ):
        os.close(descriptor)
        raise JournalSafetyError(
            f"journal file must be a private regular file with one link: {name}"
        )


def _lock_active_file(descriptor: int, name: str) -> None:
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        raise JournalSafetyError(f"journal file is already active: {name}") from error


def _read_private_file(path: Path) -> bytes:
    root = path.parent
    _validate_private_directory(root)
    with ExitStack() as resources:
        root_fd = _open_directory(root)
        resources.callback(os.close, root_fd)
        descriptor = _open_private_file(root_fd, path.name, os.O_RDONLY)
        resources.callback(os.close, descriptor)
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)


def _write_once(descriptor: int, data: bytes) -> None:
    written = os.write(descriptor, data)
    if written != len(data):
        raise JournalWriteError(f"short journal write: {written} of {len(data)} bytes")
