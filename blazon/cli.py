"""Local read-only observation and bounded journal management commands."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Mapping, TextIO

from .captures import CaptureError, list_captures, read_capture
from .observation import (
    JournalFollower,
    JournalReader,
    ObservationError,
    default_state_root,
    delete_pin,
    delete_session,
    list_pins,
    list_sessions,
    pin_event,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="blazon", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    observe = subparsers.add_parser("observe", help="replay and follow observation events")
    _root_argument(observe)
    observe.add_argument("--session", help="session identity; defaults to latest")
    observe.add_argument("--json", action="store_true", help="emit full JSON events")
    observe.add_argument(
        "--no-follow", action="store_true", help="print bounded replay and exit"
    )
    observe.add_argument("--poll-interval", type=float, default=0.2)

    sessions = subparsers.add_parser("sessions", help="list retained sessions")
    _root_argument(sessions)
    sessions.add_argument("--json", action="store_true")

    pins = subparsers.add_parser("pins", help="list explicitly promoted evidence")
    _root_argument(pins)
    pins.add_argument("--json", action="store_true")

    pin = subparsers.add_parser("pin", help="promote one correlated interaction")
    _root_argument(pin)
    pin.add_argument("session_id")
    pin.add_argument("event_id")
    pin.add_argument("--label")

    delete = subparsers.add_parser("delete", help="remove a retained session or pin")
    _root_argument(delete)
    delete.add_argument("kind", choices=("session", "pin"))
    delete.add_argument("identity")

    captures = subparsers.add_parser(
        "captures", help="list authoring captures newest first"
    )
    _root_argument(captures)

    capture = subparsers.add_parser(
        "capture", help="print one captured Reader state"
    )
    _root_argument(capture)
    capture.add_argument("capture_id")

    args = parser.parse_args(argv)
    try:
        if args.command == "observe":
            return _observe(args, sys.stdout, sys.stderr)
        if args.command == "sessions":
            return _sessions(args, sys.stdout)
        if args.command == "pins":
            return _pins(args, sys.stdout)
        if args.command == "pin":
            promoted = pin_event(
                args.root,
                session_id=args.session_id,
                event_id=args.event_id,
                label=args.label,
            )
            print(f"pinned {promoted.label or promoted.event_id} {promoted.pin_id}")
            return 0
        if args.command == "delete":
            if args.kind == "session":
                delete_session(args.root, args.identity)
            else:
                delete_pin(args.root, args.identity)
            print(f"deleted {args.kind} {args.identity}")
            return 0
        if args.command == "captures":
            return _captures(args, sys.stdout)
        if args.command == "capture":
            return _capture(args, sys.stdout)
    except (OSError, ObservationError) as error:
        print(f"blazon: {error}", file=sys.stderr)
        return 1
    raise AssertionError(f"unhandled command {args.command!r}")


def _root_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--root", type=Path, default=default_state_root())


def _observe(
    args: argparse.Namespace,
    stream: TextIO,
    error_stream: TextIO,
) -> int:
    sessions = list_sessions(args.root)
    if not sessions:
        raise ObservationError("no retained observation sessions")
    if args.session is None:
        selected = sessions[-1]
    else:
        selected = next(
            (session for session in sessions if session.session_id == args.session),
            None,
        )
        if selected is None:
            raise ObservationError(f"unknown session {args.session!r}")
    if selected.corruption is not None:
        snapshot = JournalReader(selected.path).read()
        for event in snapshot.events:
            _print_event(event, stream, as_json=args.json)
        print(
            f"blazon: session {selected.session_id!r} stopped at corruption: "
            f"{selected.corruption}",
            file=error_stream,
        )
        return 0
    follower = JournalFollower(selected.path, allow_corrupt_prefix=True)
    while True:
        events = follower.poll()
        for event in events:
            _print_event(event, stream, as_json=args.json)
        if follower.corruption is not None:
            print(
                f"blazon: session {selected.session_id!r} stopped at corruption: "
                f"{follower.corruption.reason}",
                file=error_stream,
            )
            return 0
        ended = any(event.get("type") == "session_end" for event in events)
        if args.no_follow or ended:
            return 0
        time.sleep(args.poll_interval)


def _sessions(args: argparse.Namespace, stream: TextIO) -> int:
    for session in list_sessions(args.root):
        if args.json:
            print(
                json.dumps(
                    {
                        "session_id": session.session_id,
                        "target": session.target,
                        "game": session.game,
                        "started_at": session.started_at,
                        "status": session.status,
                        "path": str(session.path),
                        "corruption": session.corruption,
                        "journal_status": session.journal_status,
                        "journal_error": session.journal_error,
                        "dropped_events": session.dropped_events,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                file=stream,
            )
        else:
            journal = ""
            if session.journal_error is not None:
                journal = (
                    f" journal {session.journal_status}: {session.journal_error}"
                )
            if session.dropped_events:
                journal += f" dropped {session.dropped_events} events"
            print(
                f"{session.game} {session.status} {session.started_at}"
                f"{journal} {session.session_id}",
                file=stream,
            )
    return 0


def _pins(args: argparse.Namespace, stream: TextIO) -> int:
    for pin in list_pins(args.root):
        if args.json:
            print(
                json.dumps(
                    {
                        "pin_id": pin.pin_id,
                        "session_id": pin.session_id,
                        "event_id": pin.event_id,
                        "label": pin.label,
                        "path": str(pin.path),
                        "corruption": pin.corruption,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                file=stream,
            )
        else:
            description = pin.label or pin.event_id or "corrupt pin"
            if pin.corruption is not None:
                description = f"{description} corrupt: {pin.corruption}"
            print(f"{description} {pin.pin_id}", file=stream)
    return 0


def _captures(args: argparse.Namespace, stream: TextIO) -> int:
    for capture in list_captures(args.root):
        if capture.corruption is not None:
            print(
                f"corrupt: {capture.corruption} {capture.capture_id}",
                file=stream,
            )
            continue
        screen = "unknown" if capture.screen is None else str(capture.screen)
        maps = ",".join(capture.built_maps) or "none"
        screenshot = "yes" if capture.screenshot else "no"
        print(
            f"{capture.capture_id} {capture.captured_at} screen={screen} "
            f"maps={maps} screenshot={screenshot} note={json.dumps(capture.note)}",
            file=stream,
        )
    return 0


def _capture(args: argparse.Namespace, stream: TextIO) -> int:
    state = read_capture(args.root, args.capture_id)
    try:
        rendered = json.dumps(state, indent=2, sort_keys=True)
    except RecursionError as error:
        raise CaptureError(
            f"capture {args.capture_id!r} has unreadable state"
        ) from error
    print(rendered, file=stream)
    return 0


def _print_event(event: Mapping[str, Any], stream: TextIO, *, as_json: bool) -> None:
    if as_json:
        print(
            json.dumps(event, sort_keys=True, separators=(",", ":")),
            file=stream,
            flush=True,
        )
    else:
        print(_render_event(event), file=stream, flush=True)


def _render_event(event: Mapping[str, Any]) -> str:
    sequence = event.get("sequence", "?")
    kind = event.get("type", "unknown")
    prefix = f"{sequence} {event.get('recorded_at', '')}"
    if kind == "session_start":
        return f"{prefix} session started {event.get('game')} {event.get('session_id')}"
    if kind == "session_end":
        return f"{prefix} session ended {event.get('status')}"
    if kind == "journal_unhealthy":
        return (
            f"journal {event.get('status')} {event.get('recorded_at', '')} "
            f"dropped {event.get('dropped_events', 0)} events reason "
            f"{event.get('reason')}"
        )
    if kind == "command_received":
        identity = event.get("command_id") or event.get("stop_id")
        return f"{prefix} command {event.get('verb')} {identity}"
    if kind == "source_transaction":
        return (
            f"{prefix} source transaction {event.get('status')} "
            f"{event.get('transaction_id')}"
        )
    if kind == "state_checkpoint":
        return f"{prefix} historical checkpoint {event.get('checkpoint_id')}"
    if kind == "utterance_intended":
        message = event.get("speaker_message")
        text = message.get("text") if isinstance(message, Mapping) else ""
        return f"{prefix} utterance intended {event.get('utterance_id')} {text}"
    if kind == "speaker_accepted":
        accepted = "accepted" if event.get("accepted") else "rejected at acceptance"
        return f"{prefix} speaker {accepted} {event.get('utterance_id')}"
    if kind == "utterance_terminal":
        reason = f" reason {event['reason']}" if event.get("reason") else ""
        return (
            f"{prefix} utterance {event.get('status')} "
            f"{event.get('utterance_id')}{reason}"
        )
    if kind == "stop_completed":
        cancelled = ",".join(str(item) for item in event.get("cancelled_utterances", []))
        return f"{prefix} stop completed {event.get('stop_id')} cancelled {cancelled}"
    if kind in {"command_outcome", "command_terminal"}:
        return (
            f"{prefix} command outcome {event.get('status')} "
            f"{event.get('command_id')}"
        )
    if kind in {"runtime_error", "input_error"}:
        return f"{prefix} {kind.replace('_', ' ')} {event.get('error')}"
    return f"{prefix} {kind} {event.get('event_id')}"


if __name__ == "__main__":
    raise SystemExit(main())
