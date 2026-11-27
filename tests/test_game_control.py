from __future__ import annotations

import os
import socket
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from blazon.game_control import (
    ControlError,
    GameController,
    _run,
    capture_named_window,
    parse_key,
    parse_windows,
)


PNG = b"\x89PNG\r\n\x1a\nfixture"


class FakeRunner:
    def __init__(
        self,
        pid: int,
        windows: list[tuple[int, str]],
        *,
        host: str | None = None,
        focus_failures: int = 0,
        viewability: str = "Map State: IsViewable\n",
    ):
        self.pid = pid
        self.windows = windows
        self.host = host or socket.gethostname()
        self.focus_failures = focus_failures
        self.viewability = viewability
        self.active = 0
        self.commands: list[list[str]] = []

    def __call__(self, command):
        command = list(command)
        self.commands.append(command)
        if command[:2] == ["wmctrl", "-lp"]:
            output = "\n".join(
                f"0x{window_id:08x}  3 {self.pid} {self.host} {title}"
                for window_id, title in self.windows
            )
        elif command[:2] == ["wmctrl", "-ia"]:
            self.active = int(command[2], 16)
            output = ""
        elif command[:2] == ["xwininfo", "-id"]:
            output = self.viewability
        elif command == ["xdotool", "getactivewindow"]:
            if self.focus_failures:
                self.focus_failures -= 1
                raise ControlError("xdotool failed: no active window")
            output = f"{self.active}\n"
        elif command[:2] == ["xdotool", "key"]:
            output = ""
        elif command[:2] == ["import", "-window"]:
            Path(command[3]).write_bytes(PNG)
            output = ""
        else:
            raise AssertionError(f"unexpected command {command!r}")
        return subprocess.CompletedProcess(command, 0, output, "")


class GameControlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pid = os.getpid()
        self.environment = patch.dict(
            os.environ,
            {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
            clear=True,
        )
        self.commands = patch("blazon.game_control.shutil.which", return_value="/bin/tool")
        self.environment.start()
        self.commands.start()

    def tearDown(self) -> None:
        self.commands.stop()
        self.environment.stop()

    def controller(self, runner: FakeRunner, state_dir: Path) -> GameController:
        return GameController(self.pid, runner=runner, state_dir=state_dir)

    def test_parse_key_accepts_named_keys_and_rejects_shell_text(self) -> None:
        self.assertEqual(parse_key("Ctrl+R"), "ctrl+r")
        self.assertEqual(parse_key("F1"), "F1")
        self.assertEqual(parse_key("shift+enter"), "shift+Return")
        for value in (
            "ctrl",
            "ctrl++r",
            "ctrl+mouse1",
            "r;touch /tmp/x",
            "f01",
            "f١",
        ):
            with self.subTest(value=value), self.assertRaises(ControlError):
                parse_key(value)

    def test_window_parser_preserves_titles_with_spaces(self) -> None:
        windows = parse_windows(
            f"0x07000055  3 {self.pid} host Might and Magic: World of Xeen\n"
        )
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].title, "Might and Magic: World of Xeen")

    def test_resolve_rejects_ambiguous_process_windows(self) -> None:
        runner = FakeRunner(self.pid, [(0x10, "Game"), (0x11, "Error")])
        with tempfile.TemporaryDirectory() as directory:
            controller = self.controller(runner, Path(directory))
            with self.assertRaisesRegex(ControlError, "multiple X11 windows"):
                controller.resolve()

    def test_explicit_window_resolves_only_when_viewable_and_pid_owned(self) -> None:
        runner = FakeRunner(self.pid, [(0x10, "Game"), (0x11, "Error")])
        with tempfile.TemporaryDirectory() as directory:
            controller = GameController(
                self.pid,
                window_id=0x11,
                runner=runner,
                state_dir=Path(directory),
            )
            self.assertEqual(controller.resolve().title, "Error")

    def test_foreign_host_with_matching_pid_is_rejected(self) -> None:
        runner = FakeRunner(self.pid, [(0x10, "Game")], host="remote.example")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ControlError, "no top-level X11 window"):
                self.controller(runner, Path(directory)).resolve()

    def test_unmapped_window_is_rejected_even_when_title_contains_viewable(self) -> None:
        runner = FakeRunner(
            self.pid,
            [(0x10, "Map State: IsViewable")],
            viewability=(
                'xwininfo: Window id: 0x10 "Map State: IsViewable"\n'
                "  Map State: IsUnMapped\n"
            ),
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ControlError, "not viewable"):
                self.controller(runner, Path(directory)).resolve()

    def test_key_targets_exact_window_without_focus_or_modifier_clearing(self) -> None:
        runner = FakeRunner(self.pid, [(0x10, "Game")])
        runner.active = 0x99
        with tempfile.TemporaryDirectory() as directory:
            window, key = self.controller(runner, Path(directory)).key("ctrl+r")
            self.assertEqual((window.window_id, key), (0x10, "ctrl+r"))
            self.assertIn(
                ["xdotool", "key", "--window", "16", "ctrl+r"],
                runner.commands,
            )
            self.assertFalse(
                any(command[:2] == ["wmctrl", "-ia"] for command in runner.commands)
            )
            self.assertNotIn(["xdotool", "getactivewindow"], runner.commands)
            self.assertEqual(runner.active, 0x99)

    def test_focus_retries_a_transiently_missing_active_window(self) -> None:
        runner = FakeRunner(self.pid, [(0x10, "Game")], focus_failures=1)
        with tempfile.TemporaryDirectory() as directory:
            window = self.controller(runner, Path(directory)).focus()
            self.assertEqual(window.window_id, 0x10)

    def test_shot_is_png_atomic_and_never_overwrites(self) -> None:
        runner = FakeRunner(self.pid, [(0x10, "Game")])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / "game.png"
            controller = self.controller(runner, root / "state")
            _, result = controller.shot(destination)
            self.assertEqual(result.read_bytes(), PNG)
            self.assertEqual(stat.S_IMODE((root / "state").stat().st_mode), 0o700)
            with self.assertRaisesRegex(ControlError, "refusing to overwrite"):
                controller.shot(destination)

    def test_named_capture_resolves_container_window_without_process_identity(self) -> None:
        runner = FakeRunner(31415, [(0x10, "OpenEnroth - Might and Magic VII")])
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "capture.png"
            window, result = capture_named_window(
                "OpenEnroth", destination, runner=runner
            )
            screenshot = result.read_bytes()

        self.assertEqual(window.pid, 31415)
        self.assertEqual(screenshot, PNG)
        self.assertEqual(
            [command[:2] for command in runner.commands].count(["wmctrl", "-lp"]),
            2,
        )

    def test_exact_named_capture_ignores_browser_title_containing_game_name(self) -> None:
        runner = FakeRunner(
            31415,
            [
                (0x10, "Caves of Qud review | PC Gamer - Google Chrome"),
                (0x11, "CavesOfQud"),
            ],
        )
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "capture.png"
            window, result = capture_named_window(
                "CavesOfQud", destination, exact=True, runner=runner
            )
            screenshot = result.read_bytes()

        self.assertEqual(window.window_id, 0x11)
        self.assertEqual(screenshot, PNG)

    def test_exact_named_capture_rejects_browser_title_without_game_window(self) -> None:
        runner = FakeRunner(
            31415,
            [(0x10, "Caves of Qud review | PC Gamer - Google Chrome")],
        )
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "capture.png"
            with self.assertRaisesRegex(ControlError, "no top-level X11 window"):
                capture_named_window(
                    "CavesOfQud", destination, exact=True, runner=runner
                )

    def test_step_sends_then_captures_and_logs_both(self) -> None:
        runner = FakeRunner(self.pid, [(0x10, "Game")])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            controller = self.controller(runner, root / "state")
            _, key, screenshot = controller.step("f1", delay_ms=0)
            self.assertEqual(key, "F1")
            self.assertTrue(screenshot.is_file())
            log = (root / "state" / "actions.jsonl").read_text(encoding="utf-8")
            self.assertIn('"action": "key"', log)
            self.assertIn('"action": "shot"', log)
            self.assertIn('"action": "step"', log)

    def test_step_window_change_fails_without_publishing_screenshot(self) -> None:
        class ChangingRunner(FakeRunner):
            def __init__(self, pid: int):
                super().__init__(pid, [(0x10, "Game")])
                self.list_count = 0

            def __call__(self, command):
                if list(command)[:2] == ["wmctrl", "-lp"]:
                    self.list_count += 1
                    self.windows = [
                        (0x10 if self.list_count == 1 else 0x20, "Game")
                    ]
                return super().__call__(command)

        runner = ChangingRunner(self.pid)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "step.png"
            controller = self.controller(runner, Path(directory) / "state")
            with self.assertRaisesRegex(ControlError, "changed before screenshot"):
                controller.step("f1", delay_ms=0, output=destination)
            self.assertFalse(destination.exists())
            self.assertFalse(any(command[0] == "import" for command in runner.commands))

    def test_wayland_session_is_refused(self) -> None:
        runner = FakeRunner(self.pid, [(0x10, "Game")])
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"XDG_SESSION_TYPE": "wayland"}
        ):
            with self.assertRaisesRegex(ControlError, "X11-only"):
                self.controller(runner, Path(directory)).resolve()

    def test_wayland_display_without_session_type_is_refused(self) -> None:
        runner = FakeRunner(self.pid, [(0x10, "Game")])
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"},
            clear=True,
        ):
            with self.assertRaisesRegex(ControlError, "X11-only"):
                self.controller(runner, Path(directory)).resolve()

    def test_unsafe_state_directory_and_symlink_log_are_refused_before_focus(self) -> None:
        runner = FakeRunner(self.pid, [(0x10, "Game")])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            unsafe = root / "unsafe"
            unsafe.mkdir(mode=0o700)
            unsafe.chmod(0o755)
            with self.assertRaisesRegex(ControlError, "mode 0700"):
                self.controller(runner, unsafe).focus()
            self.assertFalse(any(command[:2] == ["wmctrl", "-ia"] for command in runner.commands))

            safe = root / "safe"
            safe.mkdir(mode=0o700)
            target = root / "target"
            target.write_text("unchanged", encoding="utf-8")
            (safe / "actions.jsonl").symlink_to(target)
            with self.assertRaisesRegex(ControlError, "action log is unsafe"):
                self.controller(FakeRunner(self.pid, [(0x10, "Game")]), safe).focus()
            self.assertEqual(target.read_text(encoding="utf-8"), "unchanged")

    @patch("blazon.game_control.subprocess.run", side_effect=subprocess.TimeoutExpired("wmctrl", 3))
    def test_external_command_timeout_is_reported(self, _run_command) -> None:
        with self.assertRaisesRegex(ControlError, "wmctrl timed out"):
            _run(["wmctrl", "-lp"])
        self.assertEqual(_run_command.call_args.kwargs["timeout"], 3)

    @patch("blazon.game_control.subprocess.run")
    def test_screenshot_command_has_a_longer_bounded_timeout(self, run_command) -> None:
        run_command.return_value = subprocess.CompletedProcess(
            ["import"], 0, "", ""
        )

        _run(["import", "-window", "0x00000010", "/tmp/shot.png"])

        self.assertEqual(run_command.call_args.kwargs["timeout"], 10)


if __name__ == "__main__":
    unittest.main()
