"""Unix-socket Speaker with terminal outcomes and stop-generation rejection."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import getpass
import json
import logging
import os
import socket
import socketserver
import shutil
import stat
import tempfile
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, TextIO

from .protocol import (
    DELIVERY_ACTIONS,
    ProtocolError,
    TerminalOutcome,
    TerminalStatus,
    UtteranceIntent,
)


LOGGER = logging.getLogger(__name__)


class SpeakerProtocolError(ProtocolError):
    pass


class CapabilityError(SpeakerProtocolError):
    pass


class SpeechOperation(Protocol):
    def wait(self) -> TerminalStatus | None: ...

    def stop(self) -> bool: ...


class SpeechBackend(Protocol):
    """Start must return a handle that can prevent or stop the launched speech."""

    def start(self, text: str, category: str) -> SpeechOperation: ...


class _SpeechDispatcherClientProtocol(Protocol):
    def speak(
        self, text: str, terminal: Callable[[TerminalStatus], None]
    ) -> None: ...

    def cancel(self) -> None: ...

    def close(self) -> None: ...


@dataclass
class _CompletedSpeech:
    status: TerminalStatus

    def wait(self) -> TerminalStatus:
        return self.status

    def stop(self) -> bool:
        return False


class _SpeechDispatcherOperation:
    def __init__(self, client: _SpeechDispatcherClientProtocol):
        self._client = client
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._status: TerminalStatus | None = None
        self._stop_claimed = False

    def wait(self) -> TerminalStatus:
        self._event.wait()
        with self._lock:
            assert self._status is not None
            return self._status

    def finish(self, status: TerminalStatus) -> None:
        with self._lock:
            if self._status is None:
                self._status = status
                self._event.set()

    def stop(self) -> bool:
        with self._lock:
            if self._status is not None or self._stop_claimed:
                return False
            self._stop_claimed = True
        self._client.cancel()
        return True


_SPDCallback = ctypes.CFUNCTYPE(
    None, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_int
)
_SPDIndexMarkCallback = ctypes.CFUNCTYPE(
    None, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_int, ctypes.c_char_p
)


class _SPDConnection(ctypes.Structure):
    _fields_ = [
        ("callback_begin", _SPDCallback),
        ("callback_end", _SPDCallback),
        ("callback_cancel", _SPDCallback),
        ("callback_pause", _SPDCallback),
        ("callback_resume", _SPDCallback),
        ("callback_im", _SPDIndexMarkCallback),
    ]


class _SpeechDispatcherClient:
    """One persistent libspeechd connection; cancel is scoped to this client."""

    _MODE_THREADED = 1
    _PRIORITY_TEXT = 3
    _NOTIFY_END = 2
    _NOTIFY_CANCEL = 8

    def __init__(self) -> None:
        library_name = ctypes.util.find_library("speechd")
        if library_name is None:
            raise RuntimeError("libspeechd is not installed")
        self._library = ctypes.CDLL(library_name)
        self._configure_library()
        self._lock = threading.RLock()
        self._handlers: dict[int, Callable[[TerminalStatus], None]] = {}
        self._early_terminals: dict[int, TerminalStatus] = {}
        self._closed = False
        error = ctypes.c_char_p()
        self._connection = self._library.spd_open2(
            b"blazon",
            b"speaker",
            getpass.getuser().encode(),
            self._MODE_THREADED,
            None,
            1,
            ctypes.byref(error),
        )
        if not self._connection:
            detail = (
                error.value.decode(errors="replace")
                if error.value
                else "unknown error"
            )
            self._free_error(error)
            raise RuntimeError(f"could not open Speech Dispatcher connection: {detail}")
        self._free_error(error)

        self._on_end = _SPDCallback(self._end_callback)
        self._on_cancel = _SPDCallback(self._cancel_callback)
        self._connection.contents.callback_end = self._on_end
        self._connection.contents.callback_cancel = self._on_cancel
        for notification in (self._NOTIFY_END, self._NOTIFY_CANCEL):
            if self._library.spd_set_notification_on(
                self._connection, notification
            ) < 0:
                self.close()
                raise RuntimeError("could not enable Speech Dispatcher notifications")

    def speak(
        self, text: str, terminal: Callable[[TerminalStatus], None]
    ) -> None:
        early_terminal: TerminalStatus | None = None
        with self._lock:
            if self._closed:
                raise RuntimeError("Speech Dispatcher connection is closed")
            message_id = self._library.spd_say(
                self._connection, self._PRIORITY_TEXT, text.encode("utf-8")
            )
            if message_id < 0:
                raise RuntimeError("Speech Dispatcher rejected speech")
            early_terminal = self._early_terminals.pop(message_id, None)
            if early_terminal is None:
                self._handlers[message_id] = terminal
        if early_terminal is not None:
            terminal(early_terminal)

    def cancel(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Speech Dispatcher connection is closed")
            if self._library.spd_cancel(self._connection) < 0:
                raise RuntimeError("Speech Dispatcher failed to cancel Blazon speech")

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            connection = self._connection
            self._handlers.clear()
            self._early_terminals.clear()
        self._library.spd_close(connection)

    def _configure_library(self) -> None:
        connection_pointer = ctypes.POINTER(_SPDConnection)
        self._library.spd_open2.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_char_p),
        ]
        self._library.spd_open2.restype = connection_pointer
        self._library.spd_close.argtypes = [connection_pointer]
        self._library.spd_close.restype = None
        self._library.spd_say.argtypes = [
            connection_pointer,
            ctypes.c_int,
            ctypes.c_char_p,
        ]
        self._library.spd_say.restype = ctypes.c_int
        self._library.spd_cancel.argtypes = [connection_pointer]
        self._library.spd_cancel.restype = ctypes.c_int
        self._library.spd_set_notification_on.argtypes = [
            connection_pointer,
            ctypes.c_int,
        ]
        self._library.spd_set_notification_on.restype = ctypes.c_int

    @staticmethod
    def _free_error(error: ctypes.c_char_p) -> None:
        if not error.value:
            return
        glib_name = ctypes.util.find_library("glib-2.0")
        if glib_name is None:
            return
        glib = ctypes.CDLL(glib_name)
        glib.g_free.argtypes = [ctypes.c_void_p]
        glib.g_free(error)

    def _end_callback(self, message_id: int, client_id: int, state: int) -> None:
        self._finish(message_id, TerminalStatus.SPOKEN)

    def _cancel_callback(
        self, message_id: int, client_id: int, state: int
    ) -> None:
        self._finish(message_id, TerminalStatus.CANCELLED)

    def _finish(self, message_id: int, status: TerminalStatus) -> None:
        with self._lock:
            handler = self._handlers.pop(message_id, None)
            if handler is None:
                self._early_terminals[message_id] = status
        if handler is not None:
            handler(status)


class SpeechDispatcherBackend:
    """Use Speech Dispatcher with the user's configured voice and rate."""

    def __init__(self, client: _SpeechDispatcherClientProtocol | None = None):
        self._client = client or _SpeechDispatcherClient()

    def start(self, text: str, category: str) -> SpeechOperation:
        operation = _SpeechDispatcherOperation(self._client)
        self._client.speak(text, operation.finish)
        return operation

    def close(self) -> None:
        self._client.close()


class _EspeakProcess(Protocol):
    returncode: int | None

    def communicate(self, input: str) -> tuple[None, str | None]: ...

    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...


def _launch_espeak(command: list[str]) -> _EspeakProcess:
    return subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )


class _EspeakOperation:
    """Terminal status for one owned espeak process.

    Invariant: every deliberate kill sets ``_stopped`` under ``_lock`` before
    its signal is sent, and ``wait`` reads the flag only after the process has
    died and been reaped, so a stop can never be misread as a failure. A
    signal death observed with ``_stopped`` False therefore proves the signal
    came from outside the Speaker, for example from ``killall espeak`` or
    ``pkill espeak``. The Speaker reports it as a backend failure.
    """

    def __init__(
        self,
        process: _EspeakProcess,
        text: str,
        terminate_grace: float,
    ):
        self._process = process
        self._text = text
        self._terminate_grace = terminate_grace
        self._lock = threading.Lock()
        self._stopped = False
        self._kill_timer: threading.Timer | None = None

    def wait(self) -> TerminalStatus:
        _, stderr = self._process.communicate(self._text)
        returncode = self._process.returncode
        if returncode is None:
            raise RuntimeError("espeak did not report an exit status")
        with self._lock:
            stopped = self._stopped
            kill_timer = self._kill_timer
            self._kill_timer = None
        if kill_timer is not None:
            kill_timer.cancel()
        if returncode == 0:
            return TerminalStatus.SPOKEN
        if stopped:
            return TerminalStatus.CANCELLED
        detail = (stderr or "").strip()
        suffix = f": {detail[:500]}" if detail else ""
        raise RuntimeError(f"espeak exited with status {returncode}{suffix}")

    def stop(self) -> bool:
        with self._lock:
            if self._stopped or self._process.poll() is not None:
                return False
            self._stopped = True
            try:
                self._process.terminate()
            except ProcessLookupError:
                self._stopped = False
                return False
            kill_timer = threading.Timer(
                self._terminate_grace, self._kill_if_running
            )
            kill_timer.daemon = True
            self._kill_timer = kill_timer
            kill_timer.start()
            return True

    def _kill_if_running(self) -> None:
        with self._lock:
            if self._process.poll() is not None:
                return
            try:
                self._process.kill()
            except ProcessLookupError:
                pass


SHIELD_NAME = "blazon-synth"


@dataclass(frozen=True)
class _ShieldDirectoryIdentity:
    device: int
    inode: int
    owner: int
    mode: int

    @classmethod
    def record(cls, directory: Path) -> _ShieldDirectoryIdentity:
        status = os.stat(directory, follow_symlinks=False)
        owner = os.getuid()
        mode = stat.S_IMODE(status.st_mode)
        if not stat.S_ISDIR(status.st_mode) or status.st_uid != owner or mode != 0o700:
            raise RuntimeError(
                f"espeak shield directory {directory} is not owned 0700 storage"
            )
        return cls(status.st_dev, status.st_ino, owner, mode)

    def matches(self, directory: Path) -> bool:
        try:
            status = os.stat(directory, follow_symlinks=False)
        except OSError:
            return False
        return (
            stat.S_ISDIR(status.st_mode)
            and status.st_dev == self.device
            and status.st_ino == self.inode
            and status.st_uid == self.owner
            and status.st_uid == os.getuid()
            and stat.S_IMODE(status.st_mode) == self.mode == 0o700
        )


def resolve_espeak(executable: str | None = None) -> str:
    """Pick the synthesizer binary: an explicit path, else espeak-ng, else espeak."""
    if executable:
        found = shutil.which(executable)
        if found is None:
            raise FileNotFoundError(f"espeak executable {executable!r} was not found")
        return found
    for candidate in ("espeak-ng", "espeak"):
        found = shutil.which(candidate)
        if found is not None:
            return found
    raise FileNotFoundError("neither espeak-ng nor espeak is installed")


def shield_directory() -> Path:
    """Make one private directory for this Speaker process, mode 0700.

    Under ``XDG_RUNTIME_DIR`` when the session has one, else the default
    temporary directory. It is always a fresh directory: a name this process
    did not create says nothing about who owns it or what else may write there,
    and the shared temporary directory itself is writable by everyone. If the
    runtime directory has already been cleared out from under this session,
    fall back rather than refuse to start, because a Speaker that cannot start
    is the failure this whole path exists to avoid.
    """
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        try:
            private = Path(tempfile.mkdtemp(prefix="blazon-", dir=runtime_dir))
            private.chmod(0o700)
            return private
        except OSError as error:
            LOGGER.warning(
                "XDG_RUNTIME_DIR %s is unusable (%s); using the temporary directory",
                runtime_dir,
                error,
            )
    private = Path(tempfile.mkdtemp(prefix="blazon-"))
    private.chmod(0o700)
    return private


def shield_executable(
    path: str, name: str = SHIELD_NAME, *, directory: Path | None = None
) -> str:
    """Return a private symlink to ``path`` whose name contains no 'espeak'.

    A process is named by the path it was executed through, so launching the
    synthesizer via this link keeps it out of reach of name-based kills and
    pauses (``killall espeak``, ``pkill espeak``, ``kill -stop $(pgrep espeak)``)
    that other desktop tools use to manage their own speech. Blazon's own stop
    still works because it signals the exact process it owns.

    The link lives in a directory this process made and removes. Pass one back
    in to rebuild the link inside a directory that is still there.
    """
    private = shield_directory() if directory is None else directory
    link = private / name
    target = os.path.realpath(path)
    if link.is_symlink() and os.readlink(link) == target:
        return str(link)
    if link.exists() or link.is_symlink():
        link.unlink()
    link.symlink_to(target)
    return str(link)


class EspeakBackend:
    """Speak through one owned espeak-ng or espeak process per utterance."""

    def __init__(
        self,
        executable: str | None = None,
        launcher: Callable[[list[str]], _EspeakProcess] = _launch_espeak,
        terminate_grace: float = 1.0,
        shield: bool = False,
    ):
        if terminate_grace < 0:
            raise ValueError("espeak terminate grace must be non-negative")
        self._executable = executable if executable is not None else "espeak"
        self._shield_target: str | None = None
        self._shield_directory: Path | None = None
        self._shield_identity: _ShieldDirectoryIdentity | None = None
        self._link_lost = False
        if shield or executable is None and launcher is _launch_espeak:
            resolved = resolve_espeak(executable)
            if shield:
                self._shield_target = resolved
                self._executable = shield_executable(resolved)
                self._shield_directory = Path(self._executable).parent
                self._shield_identity = _ShieldDirectoryIdentity.record(
                    self._shield_directory
                )
            else:
                self._executable = resolved
            LOGGER.info(
                "espeak backend: %s%s", resolved,
                f" shielded as {self._executable}" if shield else "",
            )
        self._launcher = launcher
        self._terminate_grace = terminate_grace

    @property
    def executable(self) -> str:
        return self._executable

    def start(self, text: str, category: str) -> SpeechOperation:
        self._restore_shield()
        process = self._launcher([self._executable, "--stdin"])
        # espeak-ng 1.50 drops the last character of stdin text that has no
        # trailing newline ("Hire" becomes "her"). Classic espeak does not.
        return _EspeakOperation(process, text + "\n", self._terminate_grace)

    def _restore_shield(self) -> None:
        """Rebuild the private link if it has gone, and say so once.

        logind clears /run/user/UID at last logout while this process keeps
        serving. A path resolved once and cached costs every remaining
        utterance of the session; checking here costs at most the one utterance
        that races the removal.
        """
        if self._shield_target is None or os.path.lexists(self._executable):
            return
        directory = self._shield_directory
        identity = self._shield_identity
        reusable = (
            directory
            if directory is not None
            and identity is not None
            and identity.matches(directory)
            else None
        )
        executable = shield_executable(
            self._shield_target,
            directory=reusable,
        )
        shield_directory_path = Path(executable).parent
        shield_identity = _ShieldDirectoryIdentity.record(shield_directory_path)
        self._executable = executable
        self._shield_directory = shield_directory_path
        self._shield_identity = shield_identity
        if not self._link_lost:
            self._link_lost = True
            LOGGER.warning(
                "espeak shield link had gone; speaking through %s", self._executable
            )

    def close(self) -> None:
        """Remove the private directory this backend made."""
        directory = self._shield_directory
        identity = self._shield_identity
        self._shield_directory = None
        self._shield_identity = None
        if (
            directory is not None
            and identity is not None
            and identity.matches(directory)
        ):
            shutil.rmtree(directory, ignore_errors=True)
        elif directory is not None:
            LOGGER.warning(
                "espeak shield directory identity changed; leaving %s untouched",
                directory,
            )


class LogBackend:
    def __init__(
        self,
        stream: TextIO | None = None,
        outcome: TerminalStatus = TerminalStatus.SPOKEN,
    ):
        self.stream = stream
        self.outcome = outcome
        self.records: list[dict[str, str]] = []
        self._lock = threading.Lock()

    def start(self, text: str, category: str) -> SpeechOperation:
        record = {"text": text, "category": category}
        with self._lock:
            self.records.append(record)
            if self.stream is not None:
                print(json.dumps(record, sort_keys=True), file=self.stream, flush=True)
        return _CompletedSpeech(self.outcome)


@dataclass(frozen=True)
class DeliveryRequest:
    text: str
    category: str
    delivery: str
    semantic_key: str
    explicit: bool
    command_id: str | None
    trigger_id: str | None
    batch_id: str
    utterance_id: str
    cancellation_generation: int | None

    @classmethod
    def from_message(cls, message: Mapping[str, Any]) -> DeliveryRequest:
        explicit = message.get("explicit")
        if not isinstance(explicit, bool):
            raise SpeakerProtocolError("utterance.explicit must be boolean")
        command_id = _optional_string(message.get("command_id"), "command_id")
        trigger_id = _optional_string(message.get("trigger_id"), "trigger_id")
        generation = message.get("cancellation_generation")
        if explicit:
            if command_id is None:
                raise SpeakerProtocolError("explicit utterance requires command_id")
            if trigger_id is not None:
                raise SpeakerProtocolError("explicit utterance cannot carry trigger_id")
            if not isinstance(generation, int) or isinstance(generation, bool) or generation < 0:
                raise SpeakerProtocolError(
                    "explicit utterance requires a non-negative cancellation_generation"
                )
        else:
            if trigger_id is None:
                raise SpeakerProtocolError("automatic utterance requires trigger_id")
            if command_id is not None:
                raise SpeakerProtocolError(
                    "automatic utterance cannot carry command_id"
                )
            if generation is not None and (
                not isinstance(generation, int)
                or isinstance(generation, bool)
                or generation < 0
            ):
                raise SpeakerProtocolError(
                    "automatic utterance cancellation_generation must be non-negative"
                )
        delivery = _string(message.get("delivery"), "delivery")
        if delivery not in DELIVERY_ACTIONS:
            raise SpeakerProtocolError(f"unsupported delivery action {delivery!r}")
        return cls(
            text=_string(message.get("text"), "text"),
            category=_string(message.get("category"), "category"),
            delivery=delivery,
            semantic_key=_string(message.get("semantic_key"), "semantic_key"),
            explicit=explicit,
            command_id=command_id,
            trigger_id=trigger_id,
            batch_id=_string(message.get("batch_id"), "batch_id"),
            utterance_id=_string(message.get("utterance_id"), "utterance_id"),
            cancellation_generation=generation,
        )

    def outcome(self, status: TerminalStatus, reason: str | None = None) -> TerminalOutcome:
        return TerminalOutcome(
            status=status,
            utterance_id=self.utterance_id,
            batch_id=self.batch_id,
            command_id=self.command_id,
            trigger_id=self.trigger_id,
            cancellation_generation=self.cancellation_generation,
            reason=reason,
        )


class DeliveryTicket:
    def __init__(self, request: DeliveryRequest, accepted: bool):
        self.request = request
        self.accepted = accepted
        self._event = threading.Event()
        self._outcome: TerminalOutcome | None = None

    def finish(self, outcome: TerminalOutcome) -> None:
        if not self._event.is_set():
            self._outcome = outcome
            self._event.set()

    def wait(self, timeout: float | None = None) -> TerminalOutcome:
        if not self._event.wait(timeout):
            raise TimeoutError("Speaker did not report a terminal outcome")
        assert self._outcome is not None
        return self._outcome


@dataclass
class _Pending:
    request: DeliveryRequest
    ticket: DeliveryTicket
    cancel_reason: str | None = None


class DeliveryController:
    """Own queue state; emit exactly one terminal result for every request."""

    def __init__(
        self,
        backend: SpeechBackend,
        generation_clock: Callable[[], int] | None = None,
        *,
        initial_cutoff: int = 0,
    ):
        if (
            not isinstance(initial_cutoff, int)
            or isinstance(initial_cutoff, bool)
            or initial_cutoff < 0
        ):
            raise SpeakerProtocolError(
                "initial cutoff must be a non-negative integer"
            )
        self.backend = backend
        self._generation_clock = generation_clock
        self._condition = threading.Condition()
        self._queue: deque[_Pending] = deque()
        self._current: _Pending | None = None
        self._current_operation: SpeechOperation | None = None
        self._closed = False
        self._backend_closed = False
        self._failure: BaseException | None = None
        self._explicit_cutoff = initial_cutoff
        self._category_cutoffs: dict[str, int] = {}
        self._worker = threading.Thread(
            target=self._run, name="blazon-speaker", daemon=True
        )
        self._worker.start()

    @property
    def explicit_cutoff(self) -> int:
        with self._condition:
            return self._explicit_cutoff

    @property
    def category_cutoffs(self) -> dict[str, int]:
        with self._condition:
            return dict(self._category_cutoffs)

    def deliver(self, request: DeliveryRequest) -> DeliveryTicket:
        with self._condition:
            self._raise_failure()
            if self._closed:
                raise RuntimeError("delivery controller is closed")
            if self._is_stale(request):
                return self._reject(request, "stopped_generation")
            busy = self._current is not None or bool(self._queue)
            if request.delivery == "drop" and busy:
                return self._reject(request, "dropped_while_busy")
            if not request.explicit and request.delivery.endswith("_no_repeat"):
                previous = self._queue[-1] if self._queue else self._current
                if previous is not None and previous.request.text == request.text:
                    return self._reject(request, "speaker_no_repeat")

            ticket = DeliveryTicket(request, accepted=True)
            pending = _Pending(request, ticket)
            if request.delivery.startswith("interrupt"):
                self._cancel_queued("superseded")
                if self._current is not None:
                    self._stop_current("superseded")
                self._queue.appendleft(pending)
            elif request.delivery == "supplant":
                # Category-scoped: the newest of a category replaces the
                # earlier ones of that category only, queued or in flight,
                # and waits its turn behind every other category.
                self._cancel_queued_in(request.category, "supplanted")
                if (
                    self._current is not None
                    and self._current.request.category == request.category
                ):
                    self._stop_current("supplanted")
                self._queue.append(pending)
            else:
                self._queue.append(pending)
            self._condition.notify_all()
            return ticket

    def synchronize_cutoffs(
        self, global_cutoff: int, category_cutoffs: Mapping[str, int]
    ) -> None:
        """Merge a runtime's retained fences before accepting its next message.

        This is idempotent recovery state, not a new stop: it never advances a
        boundary beyond the supplied values. It does retire fenced generated
        messages that another connection managed to enqueue first after a
        Speaker restart. Legacy automatic messages have no generation to test
        and retain their compatibility behavior.
        """
        if global_cutoff < 0:
            raise SpeakerProtocolError("global cutoff must be non-negative")
        with self._condition:
            self._raise_failure()
            self._explicit_cutoff = max(self._explicit_cutoff, global_cutoff)
            for category, cutoff in category_cutoffs.items():
                self._category_cutoffs[category] = max(
                    self._category_cutoffs.get(category, 0), cutoff
                )
            kept: deque[_Pending] = deque()
            while self._queue:
                pending = self._queue.popleft()
                if self._is_stale(pending.request):
                    pending.ticket.finish(
                        pending.request.outcome(TerminalStatus.CANCELLED, "stopped")
                    )
                else:
                    kept.append(pending)
            self._queue = kept
            if self._current is not None and self._is_stale(self._current.request):
                self._stop_current("stopped")
            self._condition.notify_all()

    def stop(self, cutoff: int, category: str | None = None) -> tuple[str, ...]:
        _, cancelled = self.stop_boundary(cutoff, category)
        return cancelled

    def stop_boundary(
        self, cutoff: int, category: str | None = None
    ) -> tuple[int, tuple[str, ...]]:
        """Advance one cancellation boundary and return its effective cutoff.

        Several game runtimes share one Speaker and can arrive with stale local
        generations. Production stamps every actual stop in the same-host clock
        domain used to create work, then advances past every cutoff the Speaker
        already knows. A scoped stop records that new boundary only for its
        category; the shared floor is chronology, not global cancellation.
        """
        if cutoff < 0:
            raise SpeakerProtocolError("stop cutoff must be non-negative")
        if category is not None and not category:
            raise SpeakerProtocolError("stop category must be nonempty")
        with self._condition:
            self._raise_failure()
            if self._generation_clock is not None:
                stamp = self._generation_clock()
                if (
                    not isinstance(stamp, int)
                    or isinstance(stamp, bool)
                    or stamp < 0
                ):
                    raise SpeakerProtocolError(
                        "generation clock must return a non-negative integer"
                    )
                cutoff = max(cutoff, stamp)
            known = max(
                (self._explicit_cutoff, *self._category_cutoffs.values())
            )
            effective_cutoff = max(cutoff, known + 1)
            if category is None:
                self._explicit_cutoff = effective_cutoff
                cancelled = [pending.request.utterance_id for pending in self._queue]
                self._cancel_queued("stopped")
                if self._current is not None:
                    if self._stop_current("stopped"):
                        cancelled.append(self._current.request.utterance_id)
            else:
                self._category_cutoffs[category] = effective_cutoff
                cancelled = list(self._cancel_queued_in(category, "stopped"))
                if (
                    self._current is not None
                    and self._current.request.category == category
                    and self._stop_current("stopped")
                ):
                    cancelled.append(self._current.request.utterance_id)
            self._condition.notify_all()
            return effective_cutoff, tuple(cancelled)

    def drain(self, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        with self._condition:
            while self._current is not None or self._queue:
                self._raise_failure()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("speaker did not drain before timeout")
                self._condition.wait(remaining)
            self._raise_failure()

    def close(self) -> None:
        failure: BaseException | None = None
        with self._condition:
            if not self._closed:
                self._closed = True
                self._cancel_queued("speaker_closed")
                if self._current is not None:
                    try:
                        self._stop_current("speaker_closed")
                    except BaseException as error:
                        failure = error
                self._condition.notify_all()
        self._worker.join(2)
        if self._worker.is_alive():
            raise TimeoutError("speaker worker did not stop during close")
        with self._condition:
            close_backend = (
                None
                if self._backend_closed
                else getattr(self.backend, "close", None)
            )
            self._backend_closed = True
        if close_backend is not None:
            try:
                close_backend()
            except BaseException as error:
                failure = failure or error
        if failure is not None:
            raise RuntimeError("speaker backend failed during close") from failure
        if self._failure is not None:
            raise RuntimeError("speaker backend failed") from self._failure

    def _reject(self, request: DeliveryRequest, reason: str) -> DeliveryTicket:
        ticket = DeliveryTicket(request, accepted=False)
        ticket.finish(request.outcome(TerminalStatus.REJECTED, reason))
        return ticket

    def _is_stale(self, request: DeliveryRequest) -> bool:
        generation = request.cancellation_generation
        return generation is not None and (
            generation < self._explicit_cutoff
            or generation < self._category_cutoffs.get(request.category, 0)
        )

    def _cancel_queued(self, reason: str) -> None:
        while self._queue:
            pending = self._queue.popleft()
            pending.ticket.finish(
                pending.request.outcome(TerminalStatus.CANCELLED, reason)
            )

    def _cancel_queued_in(self, category: str, reason: str) -> tuple[str, ...]:
        """Cancel the queued utterances of one category, keeping the rest in
        their order."""
        kept: deque[_Pending] = deque()
        cancelled: list[str] = []
        while self._queue:
            pending = self._queue.popleft()
            if pending.request.category == category:
                cancelled.append(pending.request.utterance_id)
                pending.ticket.finish(
                    pending.request.outcome(TerminalStatus.CANCELLED, reason)
                )
            else:
                kept.append(pending)
        self._queue = kept
        return tuple(cancelled)

    def _stop_current(self, reason: str) -> bool:
        try:
            if self._current_operation is None:
                raise RuntimeError("current speech has not been started")
            stopped = self._current_operation.stop()
            if stopped and self._current is not None:
                self._current.cancel_reason = reason
            return stopped
        except BaseException as error:
            self._failure = error
            self._closed = True
            self._cancel_queued("backend_stop_failed")
            if self._current is not None:
                self._current.ticket.finish(
                    self._current.request.outcome(
                        TerminalStatus.REJECTED, "backend_stop_failed"
                    )
                )
            self._condition.notify_all()
            raise RuntimeError("speaker backend failed to stop speech") from error

    def _run(self) -> None:
        while True:
            with self._condition:
                while not self._queue and not self._closed:
                    self._condition.wait()
                if self._closed and not self._queue:
                    return
                pending = self._queue.popleft()
                self._current = pending
                try:
                    operation = self.backend.start(
                        pending.request.text, pending.request.category
                    )
                except BaseException:
                    # One utterance failed to start. Report it and keep serving,
                    # the next request starts a fresh backend operation.
                    LOGGER.exception("speaker backend failed to start")
                    pending.ticket.finish(
                        pending.request.outcome(TerminalStatus.REJECTED, "backend_failed")
                    )
                    self._current = None
                    self._condition.notify_all()
                    continue
                self._current_operation = operation
            try:
                backend_status = operation.wait()
                if backend_status is None:
                    backend_status = TerminalStatus.SPOKEN
                if not isinstance(backend_status, TerminalStatus):
                    raise RuntimeError(
                        f"backend returned unsupported terminal status {backend_status!r}"
                    )
            except BaseException:
                # The backend died under this utterance, for example an external
                # kill of the synthesizer. That utterance failed. The speaker
                # stays open so the next request speaks again.
                LOGGER.exception("speaker backend failed")
                with self._condition:
                    pending.ticket.finish(
                        pending.request.outcome(TerminalStatus.REJECTED, "backend_failed")
                    )
                    self._current = None
                    self._current_operation = None
                    self._condition.notify_all()
                continue
            with self._condition:
                outcome = pending.request.outcome(
                    backend_status,
                    pending.cancel_reason
                    if backend_status is TerminalStatus.CANCELLED
                    else None,
                )
                pending.ticket.finish(outcome)
                self._current = None
                self._current_operation = None
                self._condition.notify_all()

    def _raise_failure(self) -> None:
        if self._failure is not None:
            raise RuntimeError("speaker backend failed") from self._failure


class _ThreadingUnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = False


class SpeakerServer:
    def __init__(
        self,
        socket_path: str | Path,
        backend: SpeechBackend,
        supported_actions: frozenset[str] = DELIVERY_ACTIONS,
        generation_clock: Callable[[], int] = time.monotonic_ns,
    ):
        self.socket_path = Path(socket_path)
        self.supported_actions = supported_actions
        if self.socket_path.exists():
            raise FileExistsError(
                f"refusing to replace existing socket path {self.socket_path}"
            )
        self._server = _ThreadingUnixServer(str(self.socket_path), _SpeakerHandler)
        try:
            # A Speaker replacement loses its owned queue. Fence work still in
            # transit from before this instance in the same lifecycle step.
            self.controller = DeliveryController(
                backend,
                generation_clock,
                initial_cutoff=generation_clock(),
            )
        except BaseException:
            self._server.server_close()
            self.socket_path.unlink(missing_ok=True)
            raise
        self._server.service = self  # type: ignore[attr-defined]
        self._thread: threading.Thread | None = None

    def serve_forever(self) -> None:
        self._server.serve_forever()

    def start(self) -> threading.Thread:
        thread = threading.Thread(
            target=self.serve_forever, name="blazon-socket", daemon=True
        )
        thread.start()
        self._thread = thread
        return thread

    def close(self) -> None:
        failure: BaseException | None = None
        if self._thread is not None and self._thread.is_alive():
            self._server.shutdown()
        self._server.server_close()
        try:
            self.controller.close()
        except BaseException as error:
            failure = error
        self.socket_path.unlink(missing_ok=True)
        if failure is not None:
            raise failure

    def __enter__(self) -> SpeakerServer:
        self.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class _SpeakerHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        service: SpeakerServer = self.server.service  # type: ignore[attr-defined]
        try:
            hello = self._read_message()
            if hello.get("type") != "hello":
                raise SpeakerProtocolError("first message must be hello")
            declared = hello.get("actions")
            if not isinstance(declared, list) or not all(
                isinstance(action, str) for action in declared
            ):
                raise SpeakerProtocolError("hello.actions must be an array of strings")
            unsupported = sorted(set(declared) - service.supported_actions)
            if unsupported:
                self._write_message(
                    {
                        "type": "error",
                        "error": f"unsupported delivery actions: {', '.join(unsupported)}",
                    }
                )
                return
            global_cutoff = hello.get("global_cutoff", 0)
            if (
                not isinstance(global_cutoff, int)
                or isinstance(global_cutoff, bool)
                or global_cutoff < 0
            ):
                raise SpeakerProtocolError("hello.global_cutoff must be non-negative")
            category_cutoffs = _category_cutoff_mapping(
                hello.get("category_cutoffs", {}), "hello.category_cutoffs"
            )
            service.controller.synchronize_cutoffs(global_cutoff, category_cutoffs)
            self._write_message(
                {
                    "type": "ready",
                    "actions": sorted(service.supported_actions),
                    "explicit_cutoff": service.controller.explicit_cutoff,
                    "global_cutoff": service.controller.explicit_cutoff,
                    "category_cutoffs": service.controller.category_cutoffs,
                }
            )
            while True:
                message = self._read_message(allow_eof=True)
                if message is None:
                    return
                if message.get("type") == "utterance":
                    request = DeliveryRequest.from_message(message)
                    if request.delivery not in service.supported_actions:
                        raise SpeakerProtocolError(
                            f"utterance.delivery is unsupported: {request.delivery!r}"
                        )
                    ticket = service.controller.deliver(request)
                    self._write_message(
                        {
                            "type": "accepted",
                            "accepted": ticket.accepted,
                            "utterance_id": request.utterance_id,
                            "batch_id": request.batch_id,
                            "command_id": request.command_id,
                            "trigger_id": request.trigger_id,
                            "cancellation_generation": request.cancellation_generation,
                        }
                    )
                    self._write_message(ticket.wait().as_message())
                elif message.get("type") == "stop":
                    cutoff = message.get("cancellation_generation")
                    if not isinstance(cutoff, int) or isinstance(cutoff, bool) or cutoff < 0:
                        raise SpeakerProtocolError(
                            "stop.cancellation_generation must be non-negative"
                        )
                    category = _optional_string(message.get("category"), "category")
                    effective_cutoff, cancelled = service.controller.stop_boundary(
                        cutoff, category
                    )
                    response = {
                        "type": "stopped",
                        "cancellation_generation": effective_cutoff,
                        "cancelled_utterances": list(cancelled),
                    }
                    if category is not None:
                        response["category"] = category
                    self._write_message(response)
                else:
                    raise SpeakerProtocolError("expected utterance or stop message")
        except (
            json.JSONDecodeError,
            SpeakerProtocolError,
            UnicodeDecodeError,
            RuntimeError,
        ) as error:
            self._write_message({"type": "error", "error": str(error)})

    def _read_message(self, allow_eof: bool = False) -> dict[str, Any] | None:
        line = self.rfile.readline(1_048_577)
        if not line:
            if allow_eof:
                return None
            raise SpeakerProtocolError("connection closed before hello")
        if len(line) > 1_048_576 or not line.endswith(b"\n"):
            raise SpeakerProtocolError("message exceeds 1 MiB")
        value = json.loads(line.decode("utf-8"))
        if not isinstance(value, dict):
            raise SpeakerProtocolError("message must be a JSON object")
        return value

    def _write_message(self, message: Mapping[str, Any]) -> None:
        self.wfile.write(json.dumps(message, sort_keys=True).encode("utf-8") + b"\n")
        self.wfile.flush()


class SpeakerClient:
    def __init__(
        self,
        socket_path: str | Path,
        required_actions: frozenset[str] = DELIVERY_ACTIONS,
        *,
        global_cutoff: int = 0,
        category_cutoffs: Mapping[str, int] | None = None,
        require_generation_fences: bool = False,
    ):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.connect(os.fspath(socket_path))
        self.reader = self.socket.makefile("rb")
        self.writer = self.socket.makefile("wb")
        self._write(
            {
                "type": "hello",
                "actions": sorted(required_actions),
                "global_cutoff": global_cutoff,
                "category_cutoffs": dict(category_cutoffs or {}),
            }
        )
        response = self._read()
        if response.get("type") != "ready":
            self.close()
            raise CapabilityError(str(response.get("error", "speaker rejected hello")))
        if require_generation_fences and not (
            "global_cutoff" in response and "category_cutoffs" in response
        ):
            self.close()
            raise CapabilityError("Speaker lacks cancellation fences; restart the Speaker with this checkout")
        explicit_cutoff = response.get("explicit_cutoff", 0)
        if (
            not isinstance(explicit_cutoff, int)
            or isinstance(explicit_cutoff, bool)
            or explicit_cutoff < 0
        ):
            self.close()
            raise SpeakerProtocolError("ready.explicit_cutoff must be non-negative")
        self.explicit_cutoff = explicit_cutoff
        reported_global_cutoff = response.get("global_cutoff", explicit_cutoff)
        if reported_global_cutoff != explicit_cutoff:
            self.close()
            raise SpeakerProtocolError(
                "ready.global_cutoff must equal ready.explicit_cutoff"
            )
        self.global_cutoff = explicit_cutoff
        self.category_cutoffs = _category_cutoff_mapping(
            response.get("category_cutoffs", {}), "ready.category_cutoffs"
        )
        self.maximum_cutoff = max(
            (self.explicit_cutoff, *self.category_cutoffs.values())
        )
        self._awaiting_terminal = False

    def begin_send(
        self, intent: UtteranceIntent | Mapping[str, Any]
    ) -> Mapping[str, Any]:
        if self._awaiting_terminal:
            raise SpeakerProtocolError("previous utterance still awaits a terminal outcome")
        message = intent.as_message() if isinstance(intent, UtteranceIntent) else dict(intent)
        self._write(message)
        accepted = self._read()
        if accepted.get("type") == "error":
            raise SpeakerProtocolError(str(accepted.get("error")))
        if accepted.get("type") != "accepted":
            raise SpeakerProtocolError(f"unexpected Speaker response {accepted!r}")
        self._awaiting_terminal = True
        return accepted

    def wait_terminal(self) -> TerminalOutcome:
        if not self._awaiting_terminal:
            raise SpeakerProtocolError("no utterance awaits a terminal outcome")
        try:
            return TerminalOutcome.from_message(self._read())
        finally:
            self._awaiting_terminal = False

    def send(self, intent: UtteranceIntent | Mapping[str, Any]) -> tuple[Mapping[str, Any], TerminalOutcome]:
        accepted = self.begin_send(intent)
        return accepted, self.wait_terminal()

    def stop(self, cutoff: int, category: str | None = None) -> Mapping[str, Any]:
        message: dict[str, Any] = {
            "type": "stop",
            "cancellation_generation": cutoff,
        }
        if category is not None:
            message["category"] = category
        self._write(message)
        response = self._read()
        if response.get("type") == "error":
            raise SpeakerProtocolError(str(response.get("error")))
        if response.get("type") != "stopped":
            raise SpeakerProtocolError(f"unexpected Speaker response {response!r}")
        effective_cutoff = response.get("cancellation_generation")
        if (
            not isinstance(effective_cutoff, int)
            or isinstance(effective_cutoff, bool)
            or effective_cutoff < cutoff
        ):
            raise SpeakerProtocolError(
                "stopped.cancellation_generation must not precede the requested cutoff"
            )
        return response

    def close(self) -> None:
        for stream in (getattr(self, "reader", None), getattr(self, "writer", None)):
            if stream is not None:
                stream.close()
        self.socket.close()

    def __enter__(self) -> SpeakerClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _write(self, message: Mapping[str, Any]) -> None:
        self.writer.write(json.dumps(message, sort_keys=True).encode("utf-8") + b"\n")
        self.writer.flush()

    def _read(self) -> Mapping[str, Any]:
        line = self.reader.readline()
        if not line:
            raise SpeakerProtocolError("Speaker closed the connection")
        response = json.loads(line.decode("utf-8"))
        if not isinstance(response, dict):
            raise SpeakerProtocolError("Speaker response was not an object")
        return response


def _string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise SpeakerProtocolError(f"utterance.{field} must be a nonempty string")
    return value


def _optional_string(value: Any, field: str) -> str | None:
    if value is None:
        return None
    return _string(value, field)


def _category_cutoff_mapping(value: Any, field: str) -> dict[str, int]:
    if not isinstance(value, dict) or any(
        not isinstance(category, str)
        or not category
        or not isinstance(cutoff, int)
        or isinstance(cutoff, bool)
        or cutoff < 0
        for category, cutoff in value.items()
    ):
        raise SpeakerProtocolError(
            f"{field} must map nonempty strings to non-negative integers"
        )
    return dict(value)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the Blazon Speaker daemon")
    parser.add_argument("socket", type=Path)
    parser.add_argument(
        "--backend",
        choices=("speech-dispatcher", "espeak", "log"),
        default="speech-dispatcher",
    )
    parser.add_argument(
        "--espeak-binary",
        default=None,
        help="synthesizer for the espeak backend (default: espeak-ng, else espeak)",
    )
    parser.add_argument(
        "--no-shield",
        action="store_true",
        help="launch the synthesizer under its own name instead of a private "
        "link named without 'espeak', exposing it to name-based kills",
    )
    args = parser.parse_args(argv)
    if args.backend == "speech-dispatcher":
        backend: SpeechBackend = SpeechDispatcherBackend()
    elif args.backend == "espeak":
        backend = EspeakBackend(executable=args.espeak_binary, shield=not args.no_shield)
    else:
        backend = LogBackend(sys.stdout)
    server = SpeakerServer(args.socket, backend)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()


if __name__ == "__main__":
    main()
