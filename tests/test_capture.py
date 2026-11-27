from __future__ import annotations

import io
import json
import os
import stat
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import blazon.captures as captures_module
from blazon.captures import (
    CaptureStore,
    PNG_SIGNATURE,
    list_captures,
    raw_tail,
    read_capture,
    utc_now,
)
from blazon.cli import main as cli_main
from blazon.map_loader import load_map
from blazon.observation import JournalReader, ObservationSession, SessionMetadata
from blazon.rawdraws import RawDrawPolicy, RawDrawStore, iter_raw_events
from blazon.reader import Reader
from blazon.runtime import Capture, Commander, RuntimeCoordinator, RuntimeProtocolError
from blazon.speaker import LogBackend, SpeakerServer


ROOT = Path(__file__).resolve().parents[1]
MAP_PATH = ROOT / "blazon" / "maps" / "world-of-xeen" / "character-info.json"
FIXTURE_PATH = ROOT / "blazon" / "fixtures" / "xeen-character-info.phase1.json"


def fixture() -> dict:
    with FIXTURE_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def capture_input(*, screen: int | None = 13, number: int = 1) -> dict:
    message = {
        "type": "input",
        "action": "capture",
        "source_run": "xeen-test-run-1",
        "input_id": f"xeen-test-run-1:input:{number}",
    }
    if screen is not None:
        message["screen"] = screen
    return message


def metadata() -> SessionMetadata:
    return SessionMetadata(
        target="scummvm-xeen",
        game="worldofxeen",
        build_id="capture-test",
        source_version="blazon.semantic-pieces/draft-1",
    )


class CaptureRuntimeTests(unittest.TestCase):
    def run_capture(
        self,
        screenshotter,
        *,
        screen: int | None = 13,
        before_capture=(),
        spoken_before_capture: int = 0,
    ):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name) / "observation"
        backend = LogBackend()
        speaker = SpeakerServer(Path(directory.name) / "speaker.sock", backend)
        speaker.start()
        self.addCleanup(speaker.close)
        observation = ObservationSession(
            metadata(),
            root=root,
            session_id="session:capture-test",
        )
        raw_store = RawDrawStore(root, observation.session_id)
        raw_sink = raw_store.sink()
        coordinator = RuntimeCoordinator(
            Reader(load_map(MAP_PATH)),
            speaker.socket_path,
            observation=observation,
            raw_sink=raw_sink,
            capture_root=root,
            raw_session_dir=raw_store.session_dir,
            screenshotter=screenshotter,
        )
        coordinator.handle(fixture())
        coordinator.handle(
            {
                "type": "raw_draw",
                "text": "Character Information",
                "window": "character-info",
            }
        )
        for message in before_capture:
            coordinator.handle(message)
        # Commands are evaluated on the reader's worker and finish on terminal
        # waiters. A test that means the player already heard their speech must
        # wait for that terminal, not merely for the backend to start it.
        deadline = time.monotonic() + 5
        while sum(
            record["status"] != "pending"
            for record in coordinator.recent_speech()
        ) < spoken_before_capture:
            self.assertLess(time.monotonic(), deadline, "speech before the capture")
            time.sleep(0.01)
        coordinator.handle(capture_input(screen=screen))
        coordinator.close()
        return root, observation, raw_store.session_dir, backend

    def test_capture_writes_bundle_marker_journal_and_confirmation(self) -> None:
        def screenshot(destination: Path):
            destination.write_bytes(PNG_SIGNATURE + b"capture")
            return {"window_id": "0x01020304", "window_title": "OpenEnroth"}

        root, observation, raw_session, backend = self.run_capture(screenshot)
        captures = list_captures(root)

        self.assertEqual(len(captures), 1)
        summary = captures[0]
        self.assertEqual(summary.capture_id, "capture:xeen-test-run-1:input:1")
        self.assertEqual(summary.screen, 13)
        self.assertTrue(summary.screenshot)
        self.assertEqual(summary.note, "")
        self.assertEqual(
            set(path.name for path in summary.path.iterdir()),
            {"state.json", "raw-tail.jsonl", "screenshot.png", "flag.json"},
        )
        self.assertEqual(stat.S_IMODE(summary.path.stat().st_mode), 0o700)
        for path in summary.path.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

        state = json.loads((summary.path / "state.json").read_text(encoding="utf-8"))
        flag = json.loads((summary.path / "flag.json").read_text(encoding="utf-8"))
        tail = [
            json.loads(line)
            for line in (summary.path / "raw-tail.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(state["session_id"], "session:capture-test")
        self.assertEqual(state["source_run"], "xeen-test-run-1")
        self.assertEqual(state["source_sequence"], 1)
        self.assertEqual(state["screen"], 13)
        self.assertTrue(state["collections"])
        self.assertTrue(state["collections"][0]["pieces"])
        piece_ids = {
            piece["data"]["id"] for piece in state["collections"][0]["pieces"]
        }
        self.assertIn("xeen/character/7", piece_ids)
        self.assertIn("xeen/character-info/1/focus", piece_ids)
        self.assertEqual(len(state["maps"]), 1)
        self.assertTrue(state["maps"][0]["builds"])
        self.assertIn("view", state["maps"][0])
        self.assertEqual(state["screenshot"]["status"], "captured")
        # Nothing had spoken yet: the capture carries an empty speech tail,
        # and "Captured." itself is spoken after the bundle is written.
        self.assertEqual(state["recent_speech"], [])
        self.assertEqual([event["text"] for event in tail], ["Character Information"])
        self.assertEqual(
            flag,
            {
                "capture_id": "capture:xeen-test-run-1:input:1",
                "needs_update": True,
                "note": "",
                "screen": 13,
            },
        )

        raw = list(iter_raw_events(raw_session))
        marker = next(event for event in raw if event.get("verb") == "capture")
        self.assertEqual(marker["capture_id"], summary.capture_id)
        journal = JournalReader(observation.journal_path).read()
        received = next(event for event in journal.events if event["type"] == "capture_received")
        self.assertEqual(
            (received["capture_id"], received["screen"], received["source_sequence"]),
            (summary.capture_id, 13, 1),
        )
        self.assertEqual(received["recent_speech"], [])
        self.assertEqual([record["text"] for record in backend.records], ["Captured."])

        output = io.StringIO()
        with redirect_stdout(output):
            status = cli_main(["captures", "--root", str(root)])
        self.assertEqual(status, 0)
        line = output.getvalue().strip()
        self.assertIn(summary.capture_id, line)
        self.assertIn("screen=13", line)
        self.assertIn(f"maps={state['maps'][0]['map_id']}", line)
        self.assertIn("screenshot=yes", line)
        self.assertIn('note=""', line)

        output = io.StringIO()
        with redirect_stdout(output):
            status = cli_main(
                ["capture", "--root", str(root), summary.capture_id]
            )
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output.getvalue()), state)
        self.assertIn("\n  \"capture_id\"", output.getvalue())

    def test_capture_carries_the_recent_speech_with_outcomes(self) -> None:
        # The player presses capture because of what was just heard: the
        # bundle and the journal receipt carry the last utterances handed to
        # the speaker, oldest first, with their terminal outcomes.
        def screenshot(destination: Path):
            destination.write_bytes(PNG_SIGNATURE + b"capture")
            return {"window_id": "0x01020304", "window_title": "OpenEnroth"}

        read = {
            "type": "input",
            "action": "read_collection",
            "source_run": "xeen-test-run-1",
            "input_id": "xeen-test-run-1:input:1",
            "screen": 13,
        }
        root, observation, _raw_session, backend = self.run_capture(
            screenshot, before_capture=[read], spoken_before_capture=1
        )
        summary = list_captures(root)[0]
        state = json.loads((summary.path / "state.json").read_text(encoding="utf-8"))
        journal = JournalReader(observation.journal_path).read()
        received = next(
            event for event in journal.events if event["type"] == "capture_received"
        )

        spoken_before = backend.records[0]["text"]
        self.assertEqual(backend.records[-1]["text"], "Captured.")
        self.assertEqual(len(state["recent_speech"]), 1)
        record = state["recent_speech"][0]
        self.assertEqual(record["text"], spoken_before)
        self.assertEqual(record["status"], "spoken")
        self.assertIsNone(record["reason"])
        self.assertTrue(record["explicit"])
        self.assertEqual(record["command_id"], "command:xeen-test-run-1:input:1")
        self.assertIsNone(record["trigger_id"])
        self.assertEqual(record["category"], backend.records[0]["category"])
        for key in ("utterance_id", "at", "delivery"):
            self.assertIn(key, record)
        # The lineage travels with the record, as OBSERVATION.md promises.
        intended = next(
            event for event in journal.events
            if event["type"] == "utterance_intended"
            and event["utterance_id"] == record["utterance_id"]
        )
        self.assertEqual(record["trace"], intended["speaker_message"]["trace"])
        self.assertEqual(received["recent_speech"], state["recent_speech"])

    def test_a_handoff_that_never_reached_the_speaker_is_not_pending(self) -> None:
        # runtime_error carries the command or trigger, never the utterance:
        # the ring marks the record it belongs to as failed with the error.
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        backend = LogBackend()
        speaker = SpeakerServer(Path(directory.name) / "speaker.sock", backend)
        speaker.start()
        self.addCleanup(speaker.close)
        coordinator = RuntimeCoordinator(Reader(load_map(MAP_PATH)), speaker.socket_path)
        self.addCleanup(coordinator.close)
        for utterance, command, trigger in (
            ("utterance:1", "command:1", None),
            ("utterance:2", None, "transaction:7/transition:x"),
        ):
            coordinator._note_speech(
                {
                    "type": "utterance_intended",
                    "utterance_id": utterance,
                    "command_id": command,
                    "trigger_id": trigger,
                    "speaker_message": {"text": "x", "category": "status",
                                        "delivery": "interrupt", "explicit": command is not None,
                                        "trace": {"utterance_id": utterance}},
                }
            )
        # A follow-up shares its parent's trigger. The error names the exact
        # utterance the ring should mark.
        coordinator._note_speech(
            {
                "type": "utterance_intended",
                "utterance_id": "utterance:3",
                "command_id": None,
                "trigger_id": "transaction:7/transition:x",
                "speaker_message": {"text": "followup", "category": "status",
                                    "delivery": "queue", "explicit": False,
                                    "trace": {"utterance_id": "utterance:3"}},
            }
        )
        coordinator._note_speech(
            {"type": "runtime_error", "command_id": "command:1", "error": "speaker refused"}
        )
        coordinator._note_speech(
            {"type": "runtime_error", "trigger_id": "transaction:7/transition:x",
             "utterance_id": "utterance:2", "error": "connection reset"}
        )
        self.assertEqual(
            [(r["utterance_id"], r["status"], r["reason"]) for r in coordinator.recent_speech()],
            [("utterance:1", "failed", "speaker refused"),
             ("utterance:2", "failed", "connection reset"),
             ("utterance:3", "pending", None)],
        )
        # A runtime_error naming an utterance the ring never saw marks nothing.
        coordinator._note_speech(
            {"type": "runtime_error", "trigger_id": "transaction:7/transition:x",
             "utterance_id": "utterance:9", "error": "late"}
        )
        self.assertEqual(coordinator.recent_speech()[2]["status"], "pending")

    def test_capture_confirmation_survives_runtime_restart(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        speaker_path = Path(directory.name) / "speaker.sock"
        backend = LogBackend()
        with SpeakerServer(speaker_path, backend):
            first = RuntimeCoordinator(Reader(load_map(MAP_PATH)), speaker_path)
            try:
                for number in range(1, 6):
                    first.handle(
                        {
                            "type": "input",
                            "action": "stop",
                            "source_run": "xeen-test-run-1",
                            "input_id": f"xeen-test-run-1:input:{number}",
                        }
                    )
            finally:
                first.close()

            restarted = RuntimeCoordinator(Reader(load_map(MAP_PATH)), speaker_path)
            try:
                self.assertEqual(
                    restarted.commander.generation, first.commander.generation
                )
                restarted.handle(fixture())
                restarted.handle(capture_input(number=6))
            finally:
                restarted.close()

        self.assertEqual([record["text"] for record in backend.records], ["Captured."])

    def test_screenshot_failure_keeps_state_raw_tail_flag_and_confirmation(self) -> None:
        def screenshot(_destination: Path):
            raise RuntimeError("DISPLAY is unavailable")

        root, _observation, _raw_session, backend = self.run_capture(screenshot)
        summary = list_captures(root)[0]

        self.assertEqual(
            set(path.name for path in summary.path.iterdir()),
            {"state.json", "raw-tail.jsonl", "flag.json"},
        )
        state = json.loads((summary.path / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["screenshot"]["status"], "unavailable")
        self.assertIn("DISPLAY is unavailable", state["screenshot"]["reason"])
        self.assertFalse(summary.screenshot)
        self.assertEqual([record["text"] for record in backend.records], ["Captured."])

    def test_dangling_member_preserves_resolved_evidence_and_map_failure(self) -> None:
        might = deepcopy(
            next(
                piece
                for operation in fixture()["operations"]
                if operation["op"] == "replace"
                for piece in operation["pieces"]
                if piece["key"] == "might"
            )
        )
        might["lifetime"] = {"kind": "probe", "id": "temporary-might"}
        transactions = (
            {
                "type": "transaction",
                "schema": "blazon.semantic-pieces/draft-1",
                "source_run": "xeen-test-run-1",
                "transaction_id": "xeen-test-run-1:transaction:2",
                "sequence": 2,
                "operations": [{"op": "upsert", "pieces": [might]}],
            },
            {
                "type": "transaction",
                "schema": "blazon.semantic-pieces/draft-1",
                "source_run": "xeen-test-run-1",
                "transaction_id": "xeen-test-run-1:transaction:3",
                "sequence": 3,
                "operations": [
                    {
                        "op": "end_lifetime",
                        "lifetime": {"kind": "probe", "id": "temporary-might"},
                    }
                ],
            },
        )

        root, observation, _raw_session, _backend = self.run_capture(
            None, before_capture=transactions
        )
        state = read_capture(root, "capture:xeen-test-run-1:input:1")
        collection = state["collections"][0]
        piece_ids = {piece["data"]["id"] for piece in collection["pieces"]}

        self.assertIn("unresolved member", collection["error"])
        self.assertNotIn(might["id"], piece_ids)
        self.assertIn("xeen/character/7", piece_ids)
        self.assertIn("xeen/character-info/1/focus", piece_ids)
        self.assertFalse(state["maps"][0]["builds"])
        events = JournalReader(observation.journal_path).read().events
        self.assertFalse(
            any(
                event["type"] == "capture_step_failed"
                and event.get("step") == "state"
                for event in events
            )
        )


class CaptureProtocolTests(unittest.TestCase):
    def test_capture_accepts_integer_screen_and_tolerates_absence(self) -> None:
        commander = Commander()
        with_screen = commander.normalize(capture_input(screen=7))
        without_screen = commander.normalize(capture_input(screen=None, number=2))

        self.assertIsInstance(with_screen, Capture)
        self.assertEqual(with_screen.screen, 7)
        self.assertIsInstance(without_screen, Capture)
        self.assertIsNone(without_screen.screen)

    def test_capture_rejects_noninteger_screen(self) -> None:
        message = capture_input()
        message["screen"] = True
        with self.assertRaisesRegex(RuntimeProtocolError, "screen must be an integer"):
            Commander().normalize(message)

    def test_screenshotter_targets_the_game_window_for_the_runtime_target(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "shot.png"

            def capture(name: str, output: Path, *, exact: bool = False):
                output.write_bytes(PNG_SIGNATURE + b"capture")
                window = type("Window", (), {
                    "hex_id": "0x01020304",
                    "title": name,
                })()
                return window, output

            with patch("blazon.captures.capture_named_window", side_effect=capture) as calls:
                qud = captures_module.screenshotter_for_target("qud-mod")
                result = qud(destination)
                cultist = captures_module.screenshotter_for_target("cultist-mod")
                cultist_result = cultist(destination.with_name("cultist.png"))
                fallback = captures_module.screenshotter_for_target("unknown-target")
                fallback(destination.with_name("fallback.png"))

            self.assertEqual(result["window_title"], "CavesOfQud")
            self.assertEqual(cultist_result["window_title"], "Cultist Simulator")
            self.assertEqual(
                [call.args[0] for call in calls.call_args_list],
                ["CavesOfQud", "Cultist Simulator", "OpenEnroth"],
            )
            self.assertEqual(
                [call.kwargs["exact"] for call in calls.call_args_list],
                [True, True, False],
            )


class CaptureStoreTests(unittest.TestCase):
    def test_screenshot_validation_failure_closes_descriptor_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "bundle"
            bundle.mkdir(mode=0o700)
            extra_link = root / "screenshot-link.png"
            validated: list[int] = []
            closed: list[int] = []
            real_validate = captures_module._validate_private_file
            real_close = os.close

            def screenshot(destination: Path):
                destination.write_bytes(PNG_SIGNATURE + b"capture")
                os.link(destination, extra_link)
                return None

            def validate(descriptor: int, name: str) -> None:
                validated.append(descriptor)
                real_validate(descriptor, name)

            def close(descriptor: int) -> None:
                closed.append(descriptor)
                real_close(descriptor)

            with (
                patch("blazon.captures._validate_private_file", side_effect=validate),
                patch("blazon.captures.os.close", side_effect=close),
            ):
                result = CaptureStore(root)._write_screenshot(bundle, screenshot)

            self.assertEqual(result["status"], "unavailable")
            self.assertEqual(len(validated), 1)
            self.assertEqual(closed.count(validated[0]), 1)

    def test_hostile_metadata_does_not_hide_sound_capture(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            store = CaptureStore(root)
            for capture_id, captured_at in (
                ("capture:sound", "2026-08-28T12:00:00.000000Z"),
                ("capture:overflow", "9999-12-31T23:59:59-01:00"),
                ("capture:recursive", "2026-08-28T12:00:01.000000Z"),
            ):
                store.write(
                    capture_id=capture_id,
                    state={
                        "capture_id": capture_id,
                        "captured_at": captured_at,
                        "session_id": "session:hostile",
                        "screen": 13,
                        "maps": [],
                    },
                    tail=[],
                    flag={"note": ""},
                    screenshotter=None,
                )
            recursive_state = (
                root / "captures" / "capture_recursive" / "state.json"
            )
            recursive_state.write_text(
                '{"nested":' + "[" * 2_000 + "0" + "]" * 2_000 + "}\n",
                encoding="utf-8",
            )

            summaries = list_captures(root)

            self.assertIn(
                "capture:sound",
                [item.capture_id for item in summaries if item.corruption is None],
            )
            self.assertEqual(
                len([item for item in summaries if item.corruption is not None]),
                2,
            )

    def test_out_of_range_corrupt_directory_mtime_is_reported_per_entry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            store = CaptureStore(root)
            store.write(
                capture_id="capture:sound",
                state={
                    "capture_id": "capture:sound",
                    "captured_at": "2026-08-28T12:00:00.000000Z",
                    "session_id": "session:hostile-mtime",
                    "screen": 13,
                    "maps": [],
                },
                tail=[],
                flag={"note": ""},
                screenshotter=None,
            )
            corrupt = root / "captures" / "capture_bad_mtime"
            corrupt.mkdir(mode=0o700)
            corrupt_mtime = corrupt.lstat().st_mtime

            def fromtimestamp(value, tz=None):
                if value == corrupt_mtime:
                    raise OverflowError("timestamp out of range")
                return datetime.fromtimestamp(value, tz=tz)

            with patch("blazon.captures.datetime", wraps=datetime) as clock:
                clock.fromtimestamp.side_effect = fromtimestamp
                summaries = list_captures(root)

            self.assertEqual(
                [item.capture_id for item in summaries if item.corruption is None],
                ["capture:sound"],
            )
            corrupt_summary = next(
                item for item in summaries if item.capture_id == "capture_bad_mtime"
            )
            self.assertIsNotNone(corrupt_summary.corruption)
            self.assertEqual(
                corrupt_summary.captured_at,
                "1970-01-01T00:00:00.000000Z",
            )

    def test_deeply_nested_capture_state_is_reported_unreadable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            store = CaptureStore(root)
            store.write(
                capture_id="capture:deep",
                state={
                    "capture_id": "capture:deep",
                    "captured_at": "2026-08-28T12:00:00.000000Z",
                    "session_id": "session:deep",
                    "screen": 13,
                    "maps": [],
                },
                tail=[],
                flag={"note": ""},
                screenshotter=None,
            )
            state_path = root / "captures" / "capture_deep" / "state.json"
            state_path.write_text(
                '{"capture_id":"capture:deep","nested":'
                + "[" * 1_000
                + "0"
                + "]" * 1_000
                + "}\n",
                encoding="utf-8",
            )
            output = io.StringIO()
            errors = io.StringIO()

            with redirect_stdout(output), redirect_stderr(errors):
                status = cli_main(
                    ["capture", "--root", str(root), "capture:deep"]
                )

            self.assertEqual(status, 1)
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(
                errors.getvalue(),
                "blazon: capture 'capture:deep' has unreadable state\n",
            )

    def test_listing_is_newest_first_and_queryable_without_cli_restructure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            store = CaptureStore(root)
            for capture_id, captured_at, session_id, screen in (
                ("capture:old", "2026-08-28T12:00:00.000000Z", "session:one", 2),
                ("capture:new", "2026-08-28T12:00:01.000000Z", "session:two", 3),
            ):
                store.write(
                    capture_id=capture_id,
                    state={
                        "capture_id": capture_id,
                        "captured_at": captured_at,
                        "session_id": session_id,
                        "screen": screen,
                        "maps": [],
                    },
                    tail=[],
                    flag={"note": ""},
                    screenshotter=None,
                )

            self.assertEqual(
                [capture.capture_id for capture in list_captures(root)],
                ["capture:new", "capture:old"],
            )
            self.assertEqual(
                [
                    capture.capture_id
                    for capture in list_captures(root, session_id="session:one")
                ],
                ["capture:old"],
            )
            self.assertEqual(
                [capture.capture_id for capture in list_captures(root, screen=3)],
                ["capture:new"],
            )

            orphan = root / "captures" / "capture_orphan"
            orphan.mkdir(mode=0o700)

            def interrupt(_destination: Path):
                raise KeyboardInterrupt

            with self.assertRaises(KeyboardInterrupt):
                store.write(
                    capture_id="capture:interrupted",
                    state={
                        "capture_id": "capture:interrupted",
                        "captured_at": "2026-08-28T12:00:02.000000Z",
                        "session_id": "session:two",
                        "screen": 3,
                        "maps": [],
                    },
                    tail=[],
                    flag={"note": ""},
                    screenshotter=interrupt,
                )

            self.assertTrue(
                any(
                    path.name.startswith(".pending-capture_interrupted-")
                    for path in (root / "captures").iterdir()
                )
            )
            listed = list_captures(root)
            self.assertEqual(
                [capture.capture_id for capture in listed if capture.corruption is None],
                ["capture:new", "capture:old"],
            )
            self.assertEqual(
                [capture.capture_id for capture in listed if capture.corruption],
                ["capture_orphan"],
            )
            self.assertEqual(read_capture(root, "capture:old")["screen"], 2)

            old_flag = root / "captures" / "capture_old" / "flag.json"
            old_flag.write_text('{"note":"needs commas",}\n', encoding="utf-8")
            listed = list_captures(root)
            self.assertIn(
                "capture:new",
                [capture.capture_id for capture in listed if capture.corruption is None],
            )
            self.assertIn(
                "capture:old",
                [capture.capture_id for capture in listed if capture.corruption],
            )
            self.assertEqual(read_capture(root, "capture:new")["screen"], 3)

            output = io.StringIO()
            with redirect_stdout(output):
                status = cli_main(["captures", "--root", str(root)])
            self.assertEqual(status, 0)
            self.assertIn("capture:new", output.getvalue())
            self.assertIn("corrupt:", output.getvalue())

            old_flag.write_text('{"note":"fixed"}\n', encoding="utf-8")
            old_flag.chmod(0o644)
            old = next(
                capture
                for capture in list_captures(root)
                if capture.capture_id == "capture:old"
            )
            self.assertIsNotNone(old.corruption)

    def test_raw_tail_reverse_scans_only_the_newest_segment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            store = RawDrawStore(
                root,
                "session:raw-tail",
                RawDrawPolicy(
                    segment_bytes=100_000,
                    max_total_bytes=400_000,
                    max_event_bytes=90_000,
                ),
            )
            store({"type": "raw_draw", "text": "old-" + "x" * 70_000})
            store({"type": "raw_draw", "text": "new-" + "y" * 70_000})
            store.close()
            segments = sorted(store.session_dir.glob("segment-*.jsonl"))
            self.assertEqual(len(segments), 2)
            with segments[-1].open("ab") as handle:
                handle.write(b'{"type":"raw_draw","text":"' + b"z" * 100_000)
            segments[0].chmod(0o000)

            tail = raw_tail(store.session_dir, utc_now())

            self.assertEqual(len(tail), 1)
            self.assertTrue(tail[0]["text"].startswith("new-"))


if __name__ == "__main__":
    unittest.main()
