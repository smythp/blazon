"""Segment-rotated raw draw evidence with a delete-oldest byte budget.

Raw draws are calibration and authoring evidence, never semantic authority.
They do not enter EvidenceStore, cannot become a Structure view, and Voice
cannot speak from them. The store is a second failure-isolated sink beside
the observation journal: append-only segment files rotate at a fixed size,
and the oldest segments across all sessions are deleted when the total
budget is exceeded. No compaction ever rewrites a segment.
"""

from __future__ import annotations

import fcntl
import json
import os
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from .observation import (
    AsyncSink,
    JournalSafetyError,
    ObservationError,
    _create_private_file,
    _ensure_private_directory,
    _json_line,
    _lock_active_file,
    _open_directory,
    _plain,
    _read_private_file,
    _reject_json_constant,
    _token,
    _utc_iso,
    _write_once,
)


RAW_SCHEMA = "blazon.raw-draws/draft-1"
_SEGMENT_PREFIX = "segment-"
_SUFFIX = ".jsonl"


class RawDrawError(ObservationError):
    pass


@dataclass(frozen=True)
class RawDrawPolicy:
    segment_bytes: int = 64 * 1024 * 1024
    max_total_bytes: int = 30 * 1024 * 1024 * 1024
    max_event_bytes: int = 1024 * 1024
    queue_size: int = 4096

    def __post_init__(self) -> None:
        for name in ("segment_bytes", "max_total_bytes", "max_event_bytes", "queue_size"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ValueError(f"raw draw {name} must be a positive integer")
        if self.max_event_bytes > self.segment_bytes:
            raise ValueError("raw draw max_event_bytes must fit inside one segment")
        if self.segment_bytes > self.max_total_bytes:
            raise ValueError("raw draw segment_bytes must fit inside the total budget")

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RawSegmentSnapshot:
    path: Path
    events: tuple[dict[str, Any], ...]
    corruption: str | None


class RefractoryFilter:
    """Admit a raw draw only when its exact text is novel against time.

    The design is deliberately non-obvious, so the reasoning lives here.

    A tapped UI repaints text constantly: the same strings recur in
    frame cycles tens of milliseconds apart, while a genuine revisit of
    a screen happens tens of seconds to minutes later. Those two
    timescales are separated by three orders of magnitude, so a single
    time threshold between them - the refractory period - cleanly
    distinguishes repaint churn from information. Anything from about
    0.5 to 5 seconds works; 2 is the insensitive middle. Measured on a
    real World of Xeen session, this reduced 48,604 captured draws to
    353 with no meaningful transition lost.

    Two properties matter more than the threshold:

    - Admission anchoring. A suppressed sighting does NOT slide the
      timestamp. Text that stays on screen therefore re-emits once per
      refractory period - a heartbeat, never silence - so "this panel
      was displayed continuously from A to B" stays reconstructable
      from the record. Anchoring to last sighting instead would record
      a persistent screen exactly once and then hide it forever.
    - No source structure. The policy keys only on the exact text.
      Window, widget, mode, and bounds ride along as description but
      never drive suppression, so the mechanism generalizes across
      games and applications unchanged.

    Each admission reports how many sightings were suppressed since the
    string's previous admission, which preserves cadence evidence (a
    fast legitimate blink shows as a heartbeat with a high count).
    Stale entries evict lazily after `evict_seconds`; eviction and
    admission are the same judgment - a string absent that long would
    be admitted as novel anyway - so they cannot disagree.

    This is flap damping (RFC 2439) reduced to a hard threshold, keyed
    on recency of admission rather than a decaying penalty.
    """

    def __init__(
        self,
        refractory_seconds: float = 2.0,
        *,
        evict_seconds: float = 300.0,
        sweep_size: int = 4096,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            not isinstance(refractory_seconds, (int, float))
            or isinstance(refractory_seconds, bool)
            or refractory_seconds < 0
        ):
            raise ValueError("refractory_seconds must be non-negative")
        if (
            not isinstance(evict_seconds, (int, float))
            or isinstance(evict_seconds, bool)
            or evict_seconds < refractory_seconds
        ):
            raise ValueError("evict_seconds must be at least refractory_seconds")
        if not isinstance(sweep_size, int) or isinstance(sweep_size, bool) or sweep_size < 1:
            raise ValueError("sweep_size must be positive")
        self.refractory_seconds = float(refractory_seconds)
        self.evict_seconds = float(evict_seconds)
        self._sweep_size = sweep_size
        self._clock = clock
        # text -> [last admission time, sightings suppressed since]
        self._admitted: dict[str, list[float]] = {}

    def admit(self, text: str) -> tuple[bool, int]:
        """Decide one sighting; returns (admitted, suppressed_since_last)."""
        now = self._clock()
        entry = self._admitted.get(text)
        if entry is not None and now - entry[0] < self.refractory_seconds:
            entry[1] += 1
            return False, int(entry[1])
        suppressed = int(entry[1]) if entry is not None else 0
        self._admitted[text] = [now, 0]
        if len(self._admitted) > self._sweep_size:
            self._sweep(now)
        return True, suppressed

    def _sweep(self, now: float) -> None:
        cutoff = now - self.evict_seconds
        self._admitted = {
            text: entry
            for text, entry in self._admitted.items()
            if entry[0] >= cutoff
        }


class RawDrawStore:
    """Single-owner append writer over rotated raw evidence segments."""

    def __init__(
        self,
        root: Path,
        session_id: str,
        policy: RawDrawPolicy | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.policy = policy or RawDrawPolicy()
        self.session_id = session_id
        self._clock = clock or (lambda: datetime.now(UTC))
        self.raw_root = Path(root) / "raw"
        _ensure_private_directory(Path(root))
        _ensure_private_directory(self.raw_root)
        self.session_dir = self.raw_root / _token(session_id)
        _ensure_private_directory(self.session_dir)
        self._dir_fd = _open_directory(self.session_dir)
        self._lock = threading.Lock()
        self._segment_index = 0
        self._segment_fd: int | None = None
        self._segment_size = 0
        self._sequence = 0
        self._closed = False
        self._failure: str | None = None
        try:
            self._open_next_segment()
            # A session that never rotates would otherwise never sweep, so
            # the budget must also hold at startup.
            self._enforce_budget()
        except BaseException:
            if self._segment_fd is not None:
                os.close(self._segment_fd)
            os.close(self._dir_fd)
            raise

    @property
    def sequence(self) -> int:
        with self._lock:
            return self._sequence

    def __call__(self, event: Mapping[str, Any]) -> None:
        """Consume one raw event; used as an AsyncSink consumer."""
        with self._lock:
            if self._closed:
                raise RawDrawError("raw draw store is closed")
            try:
                self._append(dict(_plain(event)))
            except BaseException as error:
                if self._failure is None:
                    self._failure = str(error)
                raise

    def sink(self) -> AsyncSink:
        created: list[AsyncSink] = []

        def finalize() -> None:
            # Loss at the sink layer (queue overflow, close timeout) never
            # reaches the consumer, so the end record must consult the
            # sink's own failure before claiming completeness.
            error = created[0].error if created else None
            self.close(failure=None if error is None else str(error))

        raw_sink = AsyncSink(
            self,
            name="raw-draws",
            queue_size=self.policy.queue_size,
            finalizer=finalize,
        )
        created.append(raw_sink)
        return raw_sink

    def close(self, *, failure: str | None = None) -> None:
        with self._lock:
            if self._failure is None and failure is not None:
                self._failure = failure
            if self._closed:
                return
            end: dict[str, Any] = {"type": "raw_session_end"}
            if self._failure is None:
                end["status"] = "clean"
            else:
                # An append failed earlier, so events were silently lost;
                # a clean end record would be a false completeness claim.
                end["status"] = "incomplete"
                end["reason"] = self._failure
            try:
                self._append(end, allow_rotate=False)
            except (ObservationError, OSError):
                pass
            finally:
                self._closed = True
                if self._segment_fd is not None:
                    try:
                        os.fdatasync(self._segment_fd)
                    except OSError:
                        pass
                    os.close(self._segment_fd)
                    self._segment_fd = None
                os.close(self._dir_fd)

    def _append(self, event: dict[str, Any], *, allow_rotate: bool = True) -> None:
        if self._segment_fd is None:
            raise RawDrawError("raw draw segment is unavailable")
        self._sequence += 1
        event.update(
            {
                "raw_schema": RAW_SCHEMA,
                "session_id": self.session_id,
                "raw_sequence": self._sequence,
                "recorded_at": _utc_iso(self._clock()),
            }
        )
        try:
            line = _json_line(event)
        except (TypeError, ValueError) as error:
            line = _json_line(
                {
                    "type": "raw_dropped",
                    "reason": f"unserializable event: {error}",
                    "raw_schema": RAW_SCHEMA,
                    "session_id": self.session_id,
                    "raw_sequence": self._sequence,
                    "recorded_at": _utc_iso(self._clock()),
                }
            )
        if len(line) > self.policy.max_event_bytes:
            line = _json_line(
                {
                    "type": "raw_dropped",
                    "reason": f"event exceeds {self.policy.max_event_bytes} bytes",
                    "dropped_type": event.get("type"),
                    "raw_schema": RAW_SCHEMA,
                    "session_id": self.session_id,
                    "raw_sequence": self._sequence,
                    "recorded_at": _utc_iso(self._clock()),
                }
            )
        if allow_rotate and self._segment_size + len(line) > self.policy.segment_bytes:
            self._rotate()
        _write_once(self._segment_fd, line)
        self._segment_size += len(line)

    def _rotate(self) -> None:
        assert self._segment_fd is not None
        os.fdatasync(self._segment_fd)
        os.close(self._segment_fd)
        self._segment_fd = None
        self._open_next_segment()
        self._enforce_budget()

    def _open_next_segment(self) -> None:
        self._segment_index += 1
        name = f"{_SEGMENT_PREFIX}{self._segment_index:06d}{_SUFFIX}"
        descriptor = _create_private_file(self._dir_fd, name)
        try:
            _lock_active_file(descriptor, name)
            header = _json_line(
                {
                    "type": "raw_segment_start",
                    "raw_schema": RAW_SCHEMA,
                    "session_id": self.session_id,
                    "segment_index": self._segment_index,
                    "policy": self.policy.as_dict(),
                    "started_at": _utc_iso(self._clock()),
                }
            )
            _write_once(descriptor, header)
            os.fsync(self._dir_fd)
        except BaseException:
            # Publish the descriptor only after every step succeeds, so no
            # failure here can leak a locked fd or a stray segment.
            os.close(descriptor)
            try:
                os.unlink(name, dir_fd=self._dir_fd)
            except OSError:
                pass
            raise
        self._segment_fd = descriptor
        self._segment_size = len(header)

    def _enforce_budget(self) -> None:
        segments = _all_segments(self.raw_root)
        total = sum(size for _, size in segments)
        active = self.session_dir / (
            f"{_SEGMENT_PREFIX}{self._segment_index:06d}{_SUFFIX}"
        )
        for path, size in segments:
            if total <= self.policy.max_total_bytes:
                break
            if path == active:
                continue
            if not _unlink_inactive_segment(path):
                # A live writer holds this segment; skip it and keep its
                # bytes counted so pressure falls on truly inactive data.
                continue
            total -= size
            parent = path.parent
            if parent != self.session_dir:
                try:
                    parent.rmdir()
                except OSError:
                    pass


def _unlink_inactive_segment(path: Path) -> bool:
    """Delete one segment unless a live writer still holds its lock.

    Returns True when the segment no longer occupies space: deleted here,
    or already gone. Every active segment holds an exclusive flock from
    creation, and abandoned segments are never reopened for writing, so a
    failed nonblocking flock identifies a live writer in any process.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        try:
            path.unlink()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return True
    finally:
        os.close(descriptor)


def _all_segments(raw_root: Path) -> list[tuple[Path, int]]:
    """Every segment across sessions, oldest first.

    Session identities embed a UTC stamp, so lexicographic order over
    session directory and segment names is chronological.
    """
    result: list[tuple[Path, int]] = []
    for path in sorted(raw_root.glob(f"*/{_SEGMENT_PREFIX}*{_SUFFIX}")):
        try:
            result.append((path, path.stat().st_size))
        except OSError:
            continue
    return result


def list_raw_sessions(root: Path) -> tuple[Path, ...]:
    raw_root = Path(root) / "raw"
    if not raw_root.is_dir():
        return ()
    return tuple(sorted(path for path in raw_root.iterdir() if path.is_dir()))


def read_raw_session(session_dir: Path) -> tuple[RawSegmentSnapshot, ...]:
    """Read every retained segment, tolerating a corrupt or truncated tail."""
    snapshots: list[RawSegmentSnapshot] = []
    for path in sorted(Path(session_dir).glob(f"{_SEGMENT_PREFIX}*{_SUFFIX}")):
        try:
            data = _read_private_file(path)
        except (OSError, JournalSafetyError) as error:
            snapshots.append(RawSegmentSnapshot(path, (), str(error)))
            continue
        events: list[dict[str, Any]] = []
        corruption: str | None = None
        for raw in data.splitlines(keepends=True):
            if not raw.endswith(b"\n"):
                corruption = "truncated JSON line"
                break
            try:
                value = json.loads(
                    raw.decode("utf-8"), parse_constant=_reject_json_constant
                )
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
                corruption = f"invalid JSON: {error}"
                break
            if not isinstance(value, dict):
                corruption = "raw record is not an object"
                break
            events.append(value)
        snapshots.append(RawSegmentSnapshot(path, tuple(events), corruption))
    return tuple(snapshots)


def iter_raw_events(session_dir: Path) -> Iterator[dict[str, Any]]:
    for snapshot in read_raw_session(session_dir):
        yield from snapshot.events
