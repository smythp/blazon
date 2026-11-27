"""Private authoring bundles captured from the live Reader state."""

from __future__ import annotations

import json
import os
import stat
import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .game_control import capture_named_window
from .observation import (
    JournalSafetyError,
    ObservationError,
    _create_private_file,
    _ensure_private_directory,
    _json_line,
    _open_directory,
    _open_private_file,
    _read_private_file,
    _reject_json_constant,
    _token,
    _validate_private_directory,
    _validate_private_file,
    _write_once,
)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
RAW_READ_CHUNK = 64 * 1024


class CaptureError(ObservationError):
    pass


@dataclass(frozen=True)
class CaptureSummary:
    capture_id: str
    captured_at: str
    session_id: str
    screen: int | None
    built_maps: tuple[str, ...]
    screenshot: bool
    note: str
    path: Path
    corruption: str | None = None


@dataclass(frozen=True)
class CaptureWriteResult:
    path: Path
    screenshot: Mapping[str, Any]
    errors: tuple[str, ...]


Screenshotter = Callable[[Path], Mapping[str, Any] | None]

TARGET_WINDOWS = {
    "openenroth": ("OpenEnroth", False),
    "openenroth-mm7": ("OpenEnroth", False),
    "qud": ("CavesOfQud", True),
    "qud-mod": ("CavesOfQud", True),
    "cultist-mod": ("Cultist Simulator", True),
}


def utc_now() -> datetime:
    return datetime.now(UTC)


def utc_iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def capture_openenroth_window(destination: Path) -> Mapping[str, Any]:
    return capture_game_window(destination, "OpenEnroth")


def capture_game_window(
    destination: Path, name: str, *, exact: bool = False
) -> Mapping[str, Any]:
    window, _path = capture_named_window(name, destination, exact=exact)
    return {"window_id": window.hex_id, "window_title": window.title}


def screenshotter_for_target(target: str) -> Screenshotter:
    name, exact = TARGET_WINDOWS.get(target, ("OpenEnroth", False))

    def screenshot(destination: Path) -> Mapping[str, Any]:
        return capture_game_window(destination, name, exact=exact)

    return screenshot


def raw_tail(
    session_dir: Path | None,
    captured_at: datetime,
    *,
    seconds: float = 5.0,
) -> list[dict[str, Any]]:
    """Return raw draws recorded during the requested window.

    The raw sink is flushed by the caller first. Only draw records belong in
    the bundle tail; the capture marker remains in the authoritative raw
    stream beside them.
    """
    if session_dir is None:
        return []
    cutoff = captured_at.astimezone(UTC) - timedelta(seconds=seconds)
    return _read_active_raw_tail(session_dir, cutoff)


class CaptureStore:
    """Write and inspect capture bundles under one observation root."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.captures_root = self.root / "captures"

    def write(
        self,
        *,
        capture_id: str,
        state: Mapping[str, Any],
        tail: Iterable[Mapping[str, Any]],
        flag: Mapping[str, Any],
        screenshotter: Screenshotter | None,
    ) -> CaptureWriteResult:
        _ensure_private_directory(self.root)
        _ensure_private_directory(self.captures_root)
        path = self._create_staging_directory(capture_id)
        errors: list[str] = []

        screenshot = self._write_screenshot(path, screenshotter)
        state_document = dict(state)
        state_document["screenshot"] = dict(screenshot)

        for name, encode in (
            ("state.json", lambda: _json_line(state_document)),
            (
                "raw-tail.jsonl",
                lambda: b"".join(_json_line(dict(event)) for event in tail),
            ),
            ("flag.json", lambda: _json_line(flag)),
        ):
            try:
                self._write_file(path, name, encode())
            except (OSError, ObservationError, TypeError, ValueError, UnicodeError) as error:
                errors.append(f"{name}: {error}")

        if not errors:
            path = self._publish(path, capture_id)
        return CaptureWriteResult(path, screenshot, tuple(errors))

    def _create_staging_directory(self, capture_id: str) -> Path:
        name = f".pending-{_token(capture_id)}-{uuid.uuid4().hex}"
        parent_fd = _open_directory(self.captures_root)
        try:
            try:
                os.mkdir(name, mode=0o700, dir_fd=parent_fd)
            except OSError as error:
                raise CaptureError(
                    f"capture bundle is unsafe or unavailable: {capture_id}"
                ) from error
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
        path = self.captures_root / name
        _validate_private_directory(path)
        return path

    def _publish(self, staging: Path, capture_id: str) -> Path:
        name = _token(capture_id)
        parent_fd = _open_directory(self.captures_root)
        try:
            try:
                os.rename(
                    staging.name,
                    name,
                    src_dir_fd=parent_fd,
                    dst_dir_fd=parent_fd,
                )
            except OSError as error:
                raise CaptureError(
                    f"capture bundle cannot be published: {capture_id}"
                ) from error
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
        path = self.captures_root / name
        _validate_private_directory(path)
        return path

    def _write_screenshot(
        self, path: Path, screenshotter: Screenshotter | None
    ) -> dict[str, Any]:
        if screenshotter is None:
            return {"status": "unavailable", "reason": "screenshot capture is disabled"}
        destination = path / "screenshot.png"
        try:
            details = screenshotter(destination)
            metadata = destination.lstat()
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid():
                raise JournalSafetyError("screenshot is not a user-owned regular file")
            with ExitStack() as resources:
                directory_fd = _open_directory(path)
                resources.callback(os.close, directory_fd)
                descriptor = os.open(
                    destination.name,
                    os.O_RDONLY
                    | getattr(os, "O_CLOEXEC", 0)
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=directory_fd,
                )
                try:
                    os.fchmod(descriptor, 0o600)
                except BaseException:
                    os.close(descriptor)
                    raise
                _validate_private_file(descriptor, destination.name)
                resources.callback(os.close, descriptor)
            if not _read_private_file(destination).startswith(PNG_SIGNATURE):
                raise CaptureError("window capture did not produce a PNG")
        except Exception as error:
            destination.unlink(missing_ok=True)
            return {"status": "unavailable", "reason": str(error)}
        try:
            result: dict[str, Any] = {
                "status": "captured",
                "path": destination.name,
            }
            if details is not None:
                result.update(dict(details))
            return result
        except (TypeError, ValueError) as error:
            destination.unlink(missing_ok=True)
            return {"status": "unavailable", "reason": str(error)}

    @staticmethod
    def _write_file(directory: Path, name: str, data: bytes) -> None:
        directory_fd = _open_directory(directory)
        descriptor: int | None = None
        created = False
        complete = False
        try:
            descriptor = _create_private_file(directory_fd, name)
            created = True
            _write_once(descriptor, data)
            os.fdatasync(descriptor)
            os.close(descriptor)
            descriptor = None
            os.fsync(directory_fd)
            complete = True
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if created and not complete:
                try:
                    os.unlink(name, dir_fd=directory_fd)
                except FileNotFoundError:
                    pass
            os.close(directory_fd)


def list_captures(
    root: Path,
    *,
    session_id: str | None = None,
    screen: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[CaptureSummary]:
    """List captures newest first, with query seams for later CLI filters."""
    paths = _capture_directories(root)
    summaries: list[CaptureSummary] = []
    for path in paths:
        state: Mapping[str, Any] | None = None
        try:
            _validate_private_directory(path)
            state = _read_json(path / "state.json")
            flag = _read_json(path / "flag.json")
            summary = _summary(path, state, flag)
        except (OSError, ObservationError) as error:
            summaries.append(_corrupt_summary(path, error, state))
            continue
        captured = _parse_time(summary.captured_at)
        if session_id is not None and summary.session_id != session_id:
            continue
        if screen is not None and summary.screen != screen:
            continue
        if since is not None and captured < since.astimezone(UTC):
            continue
        if until is not None and captured > until.astimezone(UTC):
            continue
        summaries.append(summary)
    return sorted(summaries, key=lambda item: _parse_time(item.captured_at), reverse=True)


def read_capture(root: Path, capture_id: str) -> dict[str, Any]:
    root = Path(root)
    if not root.exists():
        raise CaptureError(f"unknown capture {capture_id!r}")
    _validate_private_directory(root)
    captures_root = root / "captures"
    if not captures_root.exists():
        raise CaptureError(f"unknown capture {capture_id!r}")
    _validate_private_directory(captures_root)
    path = captures_root / _token(capture_id)
    try:
        _validate_private_directory(path)
        state = _read_json(path / "state.json")
    except (OSError, ObservationError) as error:
        raise CaptureError(f"unknown or unreadable capture {capture_id!r}") from error
    if state.get("capture_id") != capture_id:
        raise CaptureError(f"unknown capture {capture_id!r}")
    return state


def _capture_directories(root: Path) -> tuple[Path, ...]:
    root = Path(root)
    if not root.exists():
        return ()
    _validate_private_directory(root)
    captures_root = root / "captures"
    if not captures_root.exists():
        return ()
    _validate_private_directory(captures_root)
    paths: list[Path] = []
    for path in captures_root.iterdir():
        if path.name.startswith(".pending-"):
            continue
        paths.append(path)
    return tuple(paths)


def _read_active_raw_tail(
    session_dir: Path, cutoff: datetime
) -> list[dict[str, Any]]:
    session_dir = Path(session_dir)
    _validate_private_directory(session_dir)
    paths = sorted(session_dir.glob("segment-*.jsonl"))
    if not paths:
        return []
    path = paths[-1]
    directory_fd = _open_directory(session_dir)
    descriptor: int | None = None
    try:
        descriptor = _open_private_file(directory_fd, path.name, os.O_RDONLY)
        position = os.lseek(descriptor, 0, os.SEEK_END)
        discarding_truncated_tail = True
        partial = b""
        newest_first: list[dict[str, Any]] = []
        reached_cutoff = False
        while position > 0 and not reached_cutoff:
            start = max(0, position - RAW_READ_CHUNK)
            chunk = os.pread(descriptor, position - start, start)
            if len(chunk) != position - start:
                raise CaptureError(f"short raw tail read from {path}")
            position = start
            parts = (chunk + partial).split(b"\n")
            if discarding_truncated_tail:
                if len(parts) == 1:
                    # This entire chunk belongs to one incomplete final
                    # record. Keep walking backward without retaining it.
                    partial = b""
                    continue
                parts.pop()
                discarding_truncated_tail = False
            partial = parts.pop(0) if position > 0 else b""
            for raw in reversed(parts):
                if not raw:
                    continue
                try:
                    event = json.loads(
                        raw.decode("utf-8"),
                        parse_constant=_reject_json_constant,
                    )
                except (UnicodeError, ValueError) as error:
                    raise CaptureError(f"invalid raw tail record in {path}") from error
                if not isinstance(event, dict) or event.get("type") != "raw_draw":
                    continue
                recorded_at = event.get("recorded_at")
                if not isinstance(recorded_at, str):
                    continue
                try:
                    recorded = datetime.fromisoformat(
                        recorded_at.replace("Z", "+00:00")
                    )
                except ValueError:
                    continue
                if recorded < cutoff:
                    reached_cutoff = True
                    break
                newest_first.append(event)
        return list(reversed(newest_first))
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(directory_fd)


def _corrupt_summary(
    path: Path,
    error: BaseException,
    state: Mapping[str, Any] | None = None,
) -> CaptureSummary:
    capture_id = state.get("capture_id") if state is not None else None
    if not isinstance(capture_id, str) or not capture_id:
        capture_id = path.name
    captured_value = state.get("captured_at") if state is not None else None
    try:
        captured_at = (
            _parse_time(captured_value)
            if isinstance(captured_value, str)
            else datetime.fromtimestamp(path.lstat().st_mtime, tz=UTC)
        )
    except (OSError, ObservationError, ValueError, OverflowError):
        captured_at = datetime.fromtimestamp(0, tz=UTC)
    session_id = state.get("session_id") if state is not None else None
    if not isinstance(session_id, str) or not session_id:
        session_id = "unknown"
    screen = state.get("screen") if state is not None else None
    if not isinstance(screen, int) or isinstance(screen, bool):
        screen = None
    return CaptureSummary(
        capture_id=capture_id,
        captured_at=utc_iso(captured_at),
        session_id=session_id,
        screen=screen,
        built_maps=(),
        screenshot=False,
        note="",
        path=path,
        corruption=str(error),
    )


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(
            _read_private_file(path).decode("utf-8"),
            parse_constant=_reject_json_constant,
        )
    except (
        OSError,
        UnicodeError,
        ValueError,
        RecursionError,
        JournalSafetyError,
    ) as error:
        raise CaptureError(f"capture file is unreadable: {path}") from error
    if not isinstance(value, dict):
        raise CaptureError(f"capture file is not an object: {path}")
    return value


def _summary(
    path: Path, state: Mapping[str, Any], flag: Mapping[str, Any]
) -> CaptureSummary:
    capture_id = _required_string(state.get("capture_id"), "capture_id")
    captured_at = _required_string(state.get("captured_at"), "captured_at")
    _parse_time(captured_at)
    session_id = _required_string(state.get("session_id"), "session_id")
    screen = state.get("screen")
    if screen is not None and (not isinstance(screen, int) or isinstance(screen, bool)):
        raise CaptureError(f"capture {capture_id!r} has an invalid screen")
    maps = state.get("maps")
    if not isinstance(maps, list):
        raise CaptureError(f"capture {capture_id!r} has invalid map results")
    built_maps = tuple(
        _required_string(item.get("map_id"), "maps[].map_id")
        for item in maps
        if isinstance(item, Mapping) and item.get("builds") is True
    )
    screenshot = state.get("screenshot")
    has_screenshot = False
    screenshot_path = path / "screenshot.png"
    if isinstance(screenshot, Mapping) and screenshot.get("status") == "captured":
        try:
            screenshot_path.lstat()
        except FileNotFoundError:
            pass
        else:
            if not _read_private_file(screenshot_path).startswith(PNG_SIGNATURE):
                raise CaptureError(
                    f"capture {capture_id!r} screenshot is not a PNG"
                )
            has_screenshot = True
    note = flag.get("note")
    if not isinstance(note, str):
        raise CaptureError(f"capture {capture_id!r} has an invalid note")
    return CaptureSummary(
        capture_id=capture_id,
        captured_at=captured_at,
        session_id=session_id,
        screen=screen,
        built_maps=built_maps,
        screenshot=has_screenshot,
        note=note,
        path=path,
    )


def _required_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise CaptureError(f"capture {field} must be a nonempty string")
    return value


def _parse_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise CaptureError(f"capture time is not UTC: {value!r}")
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError) as error:
        raise CaptureError(f"capture time is invalid: {value!r}") from error
