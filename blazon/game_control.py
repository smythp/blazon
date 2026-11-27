"""Fail-closed X11 control and screenshots for one game process."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable, Sequence


MODIFIERS = {"alt", "ctrl", "shift"}
FUNCTION_KEYS = {f"f{number}" for number in range(1, 13)}
KEY_NAMES = {
    "backspace": "BackSpace",
    "delete": "Delete",
    "down": "Down",
    "end": "End",
    "enter": "Return",
    "escape": "Escape",
    "home": "Home",
    "insert": "Insert",
    "left": "Left",
    "pagedown": "Page_Down",
    "pageup": "Page_Up",
    "return": "Return",
    "right": "Right",
    "space": "space",
    "tab": "Tab",
    "up": "Up",
}


class ControlError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    uid: int
    start_time: str


@dataclass(frozen=True)
class GameWindow:
    window_id: int
    desktop: str
    pid: int
    host: str
    title: str

    @property
    def hex_id(self) -> str:
        return f"0x{self.window_id:08x}"


RunCommand = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
CONTROL_TIMEOUT_SECONDS = 3
SCREENSHOT_TIMEOUT_SECONDS = 10


def _run(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    timeout = (
        SCREENSHOT_TIMEOUT_SECONDS
        if command and command[0] == "import"
        else CONTROL_TIMEOUT_SECONDS
    )
    try:
        return subprocess.run(
            list(command),
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as error:
        raise ControlError(f"required command is unavailable: {command[0]}") from error
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or "no diagnostic").strip()
        raise ControlError(f"{command[0]} failed: {detail}") from error
    except subprocess.TimeoutExpired as error:
        raise ControlError(f"{command[0]} timed out") from error


def process_identity(pid: int) -> ProcessIdentity:
    if pid <= 0:
        raise ControlError("pid must be a positive integer")
    proc = Path("/proc") / str(pid)
    try:
        stat = proc.stat()
        raw_stat = (proc / "stat").read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError, OSError) as error:
        raise ControlError(f"process {pid} is unavailable") from error
    if stat.st_uid != os.getuid():
        raise ControlError(f"process {pid} is not owned by the current user")
    command_end = raw_stat.rfind(")")
    fields_after_command = raw_stat[command_end + 2 :].split()
    if command_end < 0 or len(fields_after_command) < 20:
        raise ControlError(f"process {pid} has an unreadable identity")
    return ProcessIdentity(pid=pid, uid=stat.st_uid, start_time=fields_after_command[19])


def default_state_dir() -> Path:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        return Path(runtime_dir) / "blazon-game-control"
    return Path("/tmp") / f"blazon-game-control-{os.getuid()}"


def parse_key(value: str) -> str:
    parts = [part.strip().lower() for part in value.split("+")]
    if not parts or any(not part for part in parts):
        raise ControlError(f"invalid key {value!r}")
    modifiers = parts[:-1]
    base = parts[-1]
    if len(set(modifiers)) != len(modifiers) or any(
        modifier not in MODIFIERS for modifier in modifiers
    ):
        raise ControlError(f"invalid key modifiers in {value!r}")
    if base in MODIFIERS:
        raise ControlError("a modifier cannot be sent without a base key")
    if len(base) == 1 and base.isascii() and base.isalnum():
        normalized_base = base
    elif base in KEY_NAMES:
        normalized_base = KEY_NAMES[base]
    elif base in FUNCTION_KEYS:
        normalized_base = base.upper()
    else:
        raise ControlError(f"unsupported named key {base!r}")
    return "+".join([*modifiers, normalized_base])


def parse_windows(output: str) -> list[GameWindow]:
    windows: list[GameWindow] = []
    for line in output.splitlines():
        fields = line.split(maxsplit=4)
        if len(fields) < 4:
            continue
        raw_id, desktop, raw_pid, host = fields[:4]
        title = fields[4] if len(fields) == 5 else ""
        try:
            window_id = int(raw_id, 16)
            pid = int(raw_pid)
        except ValueError:
            continue
        windows.append(GameWindow(window_id, desktop, pid, host, title))
    return windows


def _check_x11_environment(*commands: str) -> None:
    if not os.environ.get("DISPLAY"):
        raise ControlError("DISPLAY is unset; X11 control is unavailable")
    session_type = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if os.environ.get("WAYLAND_DISPLAY") or (
        session_type and session_type != "x11"
    ):
        raise ControlError(
            "this helper refuses Wayland sessions; it is X11-only"
        )
    missing = [command for command in commands if shutil.which(command) is None]
    if missing:
        raise ControlError(f"required command is unavailable: {', '.join(missing)}")


def resolve_named_window(
    name: str, *, exact: bool = False, runner: RunCommand = _run
) -> GameWindow:
    """Resolve one visible top-level X11 window by title, independent of PID.

    Substring matching supports launchers whose title carries a game suffix.
    Exact matching is for short product titles that may also occur in browser
    tabs or other unrelated windows.
    """
    if not name:
        raise ControlError("window name must not be empty")
    _check_x11_environment("wmctrl", "xwininfo")
    folded = name.casefold()
    candidates = [
        window
        for window in parse_windows(runner(["wmctrl", "-lp"]).stdout)
        if (
            window.title.casefold() == folded
            if exact
            else folded in window.title.casefold()
        )
    ]
    if not candidates:
        raise ControlError(f"no top-level X11 window matches name {name!r}")
    if len(candidates) != 1:
        choices = "; ".join(
            f"{window.hex_id} {window.title!r}" for window in candidates
        )
        raise ControlError(
            f"multiple X11 windows match name {name!r}: {choices}"
        )
    window = candidates[0]
    _require_viewable(window, runner)
    return window


def capture_named_window(
    name: str,
    output: Path,
    *,
    exact: bool = False,
    runner: RunCommand = _run,
) -> tuple[GameWindow, Path]:
    """Capture one title-resolved window without trusting its container PID."""
    _check_x11_environment("wmctrl", "xwininfo", "import")
    window = resolve_named_window(name, exact=exact, runner=runner)
    destination = _capture_window(
        window,
        output,
        runner=runner,
        verify=lambda: resolve_named_window(name, exact=exact, runner=runner),
    )
    return window, destination


def _require_viewable(window: GameWindow, runner: RunCommand) -> None:
    info = runner(["xwininfo", "-id", window.hex_id]).stdout
    if re.search(r"^\s*Map State:\s+IsViewable\s*$", info, re.MULTILINE) is None:
        raise ControlError(f"window {window.hex_id} is not viewable")


def _capture_window(
    window: GameWindow,
    output: Path,
    *,
    runner: RunCommand,
    verify: Callable[[], GameWindow],
) -> Path:
    destination = output.expanduser().resolve()
    if destination.suffix.lower() != ".png":
        raise ControlError("screenshot output must end in .png")
    if destination.exists():
        raise ControlError(f"refusing to overwrite screenshot {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp.png",
            delete=False,
        ) as temporary:
            temporary_name = temporary.name
        runner(["import", "-window", window.hex_id, temporary_name])
        temporary_path = Path(temporary_name)
        if not temporary_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
            raise ControlError("window capture did not produce a PNG")
        verified = verify()
        if verified.window_id != window.window_id:
            raise ControlError("game window changed during screenshot")
        try:
            os.link(temporary_path, destination)
        except FileExistsError as error:
            raise ControlError(f"refusing to overwrite screenshot {destination}") from error
    finally:
        if temporary_name is not None:
            Path(temporary_name).unlink(missing_ok=True)
    return destination


class GameController:
    def __init__(
        self,
        pid: int,
        *,
        window_id: int | None = None,
        runner: RunCommand = _run,
        state_dir: Path | None = None,
    ):
        self.identity = process_identity(pid)
        self.requested_window_id = window_id
        self.runner = runner
        self.state_dir = state_dir or default_state_dir()
        self.local_hosts = {
            name.casefold().rstrip(".")
            for name in (socket.gethostname(), socket.getfqdn())
            if name
        }

    def resolve(self) -> GameWindow:
        self._check_environment("wmctrl", "xwininfo")
        if process_identity(self.identity.pid) != self.identity:
            raise ControlError(f"process identity changed for pid {self.identity.pid}")
        candidates = [
            window
            for window in parse_windows(self.runner(["wmctrl", "-lp"]).stdout)
            if window.pid == self.identity.pid
            and window.host.casefold().rstrip(".") in self.local_hosts
            and (
                self.requested_window_id is None
                or window.window_id == self.requested_window_id
            )
        ]
        if not candidates:
            detail = (
                f" and window 0x{self.requested_window_id:x}"
                if self.requested_window_id is not None
                else ""
            )
            raise ControlError(f"no top-level X11 window matches pid {self.identity.pid}{detail}")
        if len(candidates) != 1:
            choices = "; ".join(
                f"{window.hex_id} {window.title!r}" for window in candidates
            )
            raise ControlError(
                f"pid {self.identity.pid} has multiple X11 windows; "
                f"pass --window-id explicitly: {choices}"
            )
        window = candidates[0]
        _require_viewable(window, self.runner)
        return window

    def is_active(self, window: GameWindow) -> bool:
        self._check_environment("xdotool")
        raw = self.runner(["xdotool", "getactivewindow"]).stdout.strip()
        try:
            return int(raw, 0) == window.window_id
        except ValueError as error:
            raise ControlError(f"xdotool returned an invalid active window {raw!r}") from error

    def focus(self, *, timeout: float = 1.0) -> GameWindow:
        self._prepare_logging()
        window = self.resolve()
        self._check_environment("wmctrl", "xdotool")
        self.runner(["wmctrl", "-ia", window.hex_id])
        deadline = time.monotonic() + timeout
        while True:
            try:
                active = self.is_active(window)
            except ControlError:
                active = False
            if active:
                break
            if time.monotonic() >= deadline:
                raise ControlError(f"window {window.hex_id} did not become active")
            time.sleep(0.05)
        self._log("focus", window)
        return window

    def key(self, key: str) -> tuple[GameWindow, str]:
        normalized = parse_key(key)
        self._prepare_logging()
        window = self.resolve()
        self._check_environment("xdotool")
        self.runner(
            [
                "xdotool",
                "key",
                "--window",
                str(window.window_id),
                normalized,
            ]
        )
        self._log("key", window, key=normalized)
        return window, normalized

    def shot(
        self,
        output: Path | None = None,
        *,
        expected_window_id: int | None = None,
    ) -> tuple[GameWindow, Path]:
        self._prepare_logging()
        window = self.resolve()
        if expected_window_id is not None and window.window_id != expected_window_id:
            raise ControlError("game window changed before screenshot")
        self._check_environment("import")
        destination = output or self._default_screenshot_path(window)
        destination = _capture_window(
            window,
            destination,
            runner=self.runner,
            verify=self.resolve,
        )
        self._log("shot", window, screenshot=str(destination))
        return window, destination

    def step(
        self, key: str, *, delay_ms: int = 250, output: Path | None = None
    ) -> tuple[GameWindow, str, Path]:
        if not 0 <= delay_ms <= 10_000:
            raise ControlError("delay must be between 0 and 10000 milliseconds")
        window, normalized = self.key(key)
        time.sleep(delay_ms / 1000)
        shot_window, screenshot = self.shot(
            output, expected_window_id=window.window_id
        )
        self._log("step", window, key=normalized, screenshot=str(screenshot))
        return window, normalized, screenshot

    def _check_environment(self, *commands: str) -> None:
        _check_x11_environment(*commands)

    def _default_screenshot_path(self, window: GameWindow) -> Path:
        self._ensure_private_directory(self.state_dir / "shots")
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
        return self.state_dir / "shots" / f"{stamp}-{window.window_id:x}.png"

    def _log(self, action: str, window: GameWindow, **details: str) -> None:
        record = {
            "timestamp": datetime.now(UTC).isoformat(),
            "action": action,
            "pid": window.pid,
            "window_id": window.hex_id,
            "title": window.title,
            **details,
        }
        descriptor = self._open_log()
        try:
            os.write(descriptor, (json.dumps(record, sort_keys=True) + "\n").encode())
        finally:
            os.close(descriptor)

    def _prepare_logging(self) -> None:
        self._ensure_private_directory(self.state_dir)
        descriptor = self._open_log()
        os.close(descriptor)

    def _ensure_private_directory(self, path: Path) -> None:
        if path == self.state_dir:
            parent = path.parent
        else:
            self._ensure_private_directory(self.state_dir)
            parent = path.parent
        if not parent.is_dir():
            raise ControlError(f"state directory parent is unavailable: {parent}")
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
        try:
            metadata = path.lstat()
        except OSError as error:
            raise ControlError(f"state directory is unavailable: {path}") from error
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != os.getuid()
            or stat.S_IMODE(metadata.st_mode) != 0o700
        ):
            raise ControlError(
                f"state directory must be owned by the current user with mode 0700: {path}"
            )

    def _open_log(self) -> int:
        flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        path = self.state_dir / "actions.jsonl"
        try:
            descriptor = os.open(path, flags, 0o600)
        except OSError as error:
            raise ControlError(f"action log is unsafe or unavailable: {path}") from error
        metadata = os.fstat(descriptor)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.getuid()
            or stat.S_IMODE(metadata.st_mode) != 0o600
            or metadata.st_nlink != 1
        ):
            os.close(descriptor)
            raise ControlError(
                f"action log must be a private regular file with one link: {path}"
            )
        return descriptor


def _window_id(value: str) -> int:
    try:
        parsed = int(value, 0)
    except ValueError as error:
        raise argparse.ArgumentTypeError("window id must be decimal or 0x-prefixed") from error
    if parsed <= 0:
        raise argparse.ArgumentTypeError("window id must be positive")
    return parsed


def _print_window(window: GameWindow, *, active: bool | None = None) -> None:
    print(f"window {window.hex_id}")
    print(f"pid {window.pid}")
    print(f"title {window.title}")
    if active is not None:
        print(f"active {'yes' if active else 'no'}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", required=True, type=int, help="game process id")
    parser.add_argument(
        "--window-id",
        type=_window_id,
        help="exact X11 window id when the process owns more than one",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("status", help="resolve and describe the game window")
    subparsers.add_parser("focus", help="activate and verify the game window")
    key_parser = subparsers.add_parser(
        "key", help="send one named key without activating the window"
    )
    key_parser.add_argument("key")
    shot_parser = subparsers.add_parser("shot", help="capture only the game window")
    shot_parser.add_argument("--output", type=Path)
    step_parser = subparsers.add_parser(
        "step", help="send one key and then capture the game window"
    )
    step_parser.add_argument("key")
    step_parser.add_argument("--delay-ms", type=int, default=250)
    step_parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    try:
        controller = GameController(
            args.pid,
            window_id=args.window_id,
        )
        if args.command == "status":
            window = controller.resolve()
            _print_window(window, active=controller.is_active(window))
        elif args.command == "focus":
            _print_window(controller.focus(), active=True)
        elif args.command == "key":
            window, normalized = controller.key(args.key)
            _print_window(window)
            print(f"key {normalized}")
        elif args.command == "shot":
            window, screenshot = controller.shot(args.output)
            _print_window(window)
            print(f"screenshot {screenshot}")
        else:
            window, normalized, screenshot = controller.step(
                args.key, delay_ms=args.delay_ms, output=args.output
            )
            _print_window(window)
            print(f"key {normalized}")
            print(f"screenshot {screenshot}")
    except ControlError as error:
        parser.exit(2, f"blazon-game: {error}\n")


if __name__ == "__main__":
    main()
