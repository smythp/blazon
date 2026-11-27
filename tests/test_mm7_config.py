import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.openenroth.mm7_config import BINARY, load_settings


class MM7BinaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / "blazon" / "mm7.env"
        self.config.parent.mkdir()
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": temp.name}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def executable(self, name, mtime):
        path = self.root / name
        path.touch()
        path.chmod(0o755)
        os.utime(path, (mtime, mtime))
        return path

    def test_exact_path_from_environment_overrides_file_glob(self):
        binary = self.executable("engine-one", 1)
        self.executable("engine-two", 2)
        self.config.write_text(f"OPENENROTH_BIN={self.root}/engine-*\n")
        os.environ[BINARY] = str(binary)
        self.assertEqual(load_settings((BINARY,))[BINARY], str(binary))

    def test_exact_executable_with_brackets_takes_precedence_over_glob(self):
        binary = self.executable("engine[a]", 1)
        self.executable("enginea", 2)
        self.config.write_text(f'OPENENROTH_BIN="{binary}"\n')
        self.assertEqual(load_settings((BINARY,))[BINARY], str(binary))

    def test_glob_selects_newest_executable_file(self):
        newest = self.executable("engine-a", 2)
        self.executable("engine-b", 1)
        self.executable("engine-c", 3).chmod(0o644)
        (self.root / "engine-d").mkdir()
        (self.root / "engine-e").symlink_to("engine-e")
        for suffix in ("*", "?", "[abcde]"):
            with self.subTest(suffix=suffix):
                self.config.write_text(f"OPENENROTH_BIN={self.root}/engine-{suffix}\n")
                self.assertEqual(load_settings((), optional=(BINARY,))[BINARY], str(newest))

    def test_glob_without_executable_reports_setting_and_pattern(self):
        self.executable("unfinished-build", 1).chmod(0o644)
        for name in ("missing-*", "unfinished-*"):
            with self.subTest(name=name):
                pattern = str(self.root / name)
                os.environ[BINARY] = pattern
                with self.assertRaises(ValueError) as raised:
                    load_settings((BINARY,))
                self.assertIn(BINARY, str(raised.exception))
                self.assertIn(pattern, str(raised.exception))

    def test_quoted_path_with_spaces_and_literal_game_path(self):
        binary = self.executable("engine with spaces", 1)
        self.config.write_text(f'OPENENROTH_BIN="{binary}"\nMM7_DATA="$HOME/game-*"\n')
        settings = load_settings((BINARY, "MM7_DATA"))
        self.assertEqual(settings[BINARY], str(binary))
        self.assertEqual(settings["MM7_DATA"], "$HOME/game-*")


class MM7LauncherTests(unittest.TestCase):
    def test_run_through_symlink_loads_configuration_from_real_script(self):
        script = Path(__file__).resolve().parents[1] / "tools/openenroth/run.sh"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            (root / "launcher").symlink_to(script)
            shortcut = bin_dir / "mm7-launcher"
            shortcut.symlink_to("../launcher")
            for name, body in {
                "docker": 'if [ "$1" = inspect ]; then echo true; fi\n',
                "sleep": "exit 0\n",
                "xhost": "exit 0\n",
            }.items():
                stub = bin_dir / name
                stub.write_text("#!/bin/sh\n" + body)
                stub.chmod(0o755)

            game_data = root / "game data"
            (game_data / "DATA").mkdir(parents=True)
            user_dir = root / "player settings"
            config = root / "blazon/mm7.env"
            config.parent.mkdir()
            config.write_text(
                f'MM7_DATA="{game_data}"\nOPENENROTH_USER_DIR="{user_dir}"\n'
                f'CURSOR_THEME_DIR="{root / "cursors"}"\n'
            )
            cookie = root / "cookie"
            cookie.touch()
            pulse_socket = root / "pulse.sock"
            env = {
                "HOME": directory,
                "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                "XDG_CONFIG_HOME": directory,
                "DISPLAY": ":100",
                "PULSE_SOCKET": str(pulse_socket),
                "PULSE_COOKIE_FILE": str(cookie),
                "BLAZON_SOCKET_DIR": str(root / "runtime"),
            }
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as pulse:
                pulse.bind(str(pulse_socket))
                result = subprocess.run(
                    [str(shortcut)], cwd=root, env=env, capture_output=True, text=True, timeout=10,
                )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((user_dir / "openenroth.ini").is_file())
