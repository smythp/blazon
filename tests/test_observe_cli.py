from __future__ import annotations

import io
import json
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from blazon.cli import main
from blazon.observation import (
    ObservationPolicy,
    ObservationSession,
    SessionMetadata,
    list_pins,
    list_sessions,
)


ROOT = Path(__file__).resolve().parents[1]


def make_session(root: Path) -> tuple[ObservationSession, dict]:
    session = ObservationSession(
        SessionMetadata(
            target="scummvm-xeen",
            game="worldofxeen",
            build_id="test-build",
            source_version="blazon.semantic-pieces/draft-1",
        ),
        root=root,
        session_id="session:cli",
    )
    event = session.emit(
        {
            "type": "utterance_terminal",
            "utterance_id": "utterance:cli",
            "command_id": "command:cli",
            "status": "cancelled",
            "reason": "stopped",
        }
    )
    session.close()
    return session, event


class ObserveCliTests(unittest.TestCase):
    def run_cli(self, arguments: list[str]) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            result = main(arguments)
        return result, output.getvalue()

    def test_package_exposes_blazon_command(self) -> None:
        with (ROOT / "pyproject.toml").open("rb") as handle:
            scripts = tomllib.load(handle)["project"]["scripts"]
        self.assertEqual(scripts["blazon"], "blazon.cli:main")

    def test_observe_human_and_json_are_read_only_bounded_replay(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session, event = make_session(root)

            status, human = self.run_cli(
                [
                    "observe",
                    "--root",
                    str(root),
                    "--session",
                    session.session_id,
                    "--no-follow",
                ]
            )
            json_status, raw = self.run_cli(
                [
                    "observe",
                    "--root",
                    str(root),
                    "--session",
                    session.session_id,
                    "--no-follow",
                    "--json",
                ]
            )

            self.assertEqual(status, 0)
            self.assertEqual(json_status, 0)
            self.assertIn("utterance cancelled", human)
            self.assertIn("utterance:cli", human)
            self.assertIn(event["event_id"], raw)
            self.assertEqual(len(list_sessions(root)), 1)

    def test_observe_returns_valid_prefix_and_reports_a_corrupt_tail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session, _event = make_session(root)
            with session.journal_path.open("ab") as handle:
                handle.write(b'{"type":"torn"')
            output = io.StringIO()
            errors = io.StringIO()

            with redirect_stdout(output), redirect_stderr(errors):
                status = main(
                    [
                        "observe",
                        "--root",
                        str(root),
                        "--session",
                        session.session_id,
                        "--no-follow",
                    ]
                )

            self.assertEqual(status, 0)
            self.assertIn("utterance cancelled", output.getvalue())
            self.assertIn("truncated JSON line", errors.getvalue())

    def test_observe_returns_prefix_when_tail_corrupts_after_session_selection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session, _event = make_session(root)
            output = io.StringIO()
            errors = io.StringIO()

            def select_then_corrupt(selected_root: Path):
                sessions = list_sessions(selected_root)
                with session.journal_path.open("ab") as handle:
                    handle.write(b'{"type":"torn"')
                return sessions

            with (
                patch("blazon.cli.list_sessions", side_effect=select_then_corrupt),
                redirect_stdout(output),
                redirect_stderr(errors),
            ):
                status = main(
                    [
                        "observe",
                        "--root",
                        str(root),
                        "--session",
                        session.session_id,
                        "--no-follow",
                    ]
                )

            self.assertEqual(status, 0)
            self.assertIn("utterance cancelled", output.getvalue())
            self.assertIn("truncated JSON line", errors.getvalue())

    def test_sessions_list_is_plain_one_item_per_line(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session, _event = make_session(root)

            status, output = self.run_cli(["sessions", "--root", str(root)])

            self.assertEqual(status, 0)
            lines = output.splitlines()
            self.assertEqual(len(lines), 1)
            self.assertIn("worldofxeen clean", lines[0])
            self.assertTrue(lines[0].endswith(session.session_id))

    def test_sessions_and_observe_surface_recovered_journal_reason_and_drops(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session = ObservationSession(
                SessionMetadata(
                    target="scummvm-xeen",
                    game="worldofxeen",
                    build_id="test-build",
                    source_version="blazon.semantic-pieces/draft-1",
                ),
                root=root,
                session_id="session:cli-journal-recovery",
                policy=ObservationPolicy(
                    max_bytes=3000,
                    max_event_bytes=1800,
                ),
            )
            session.emit({"type": "probe", "text": "a" * 900})
            self.assertTrue(session.flush())
            with patch(
                "blazon.observation.os.replace",
                side_effect=PermissionError("replace denied"),
            ):
                session.emit({"type": "probe", "text": "b" * 900})
                self.assertTrue(session.flush())
            session.emit({"type": "probe", "text": "resumed"})
            self.assertTrue(session.close())

            status, listed = self.run_cli(["sessions", "--root", str(root)])
            json_status, raw_listed = self.run_cli(
                ["sessions", "--root", str(root), "--json"]
            )
            observe_status, observed = self.run_cli(
                [
                    "observe",
                    "--root",
                    str(root),
                    "--session",
                    session.session_id,
                    "--no-follow",
                ]
            )

            self.assertEqual((status, json_status, observe_status), (0, 0, 0))
            self.assertIn("journal recovered", listed)
            self.assertIn("replace denied", listed)
            self.assertIn("dropped 1 events", listed)
            summary = json.loads(raw_listed)
            self.assertEqual(summary["journal_status"], "recovered")
            self.assertEqual(summary["dropped_events"], 1)
            self.assertIn("replace denied", summary["journal_error"])
            self.assertIn("journal recovered", observed)
            self.assertIn("replace denied", observed)

    def test_pin_and_delete_are_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "observation"
            session, event = make_session(root)

            pin_status, output = self.run_cli(
                [
                    "pin",
                    "--root",
                    str(root),
                    session.session_id,
                    event["event_id"],
                    "--label",
                    "cancelled overview",
                ]
            )
            pin_id = output.strip().split()[-1]
            self.assertEqual(pin_status, 0)
            self.assertEqual(len(list_pins(root)), 1)

            delete_pin_status, _ = self.run_cli(
                ["delete", "--root", str(root), "pin", pin_id]
            )
            delete_session_status, _ = self.run_cli(
                ["delete", "--root", str(root), "session", session.session_id]
            )

            self.assertEqual(delete_pin_status, 0)
            self.assertEqual(delete_session_status, 0)
            self.assertEqual(list_pins(root), [])
            self.assertEqual(list_sessions(root), [])


if __name__ == "__main__":
    unittest.main()
