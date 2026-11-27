"""The Caves of Qud mod installer, driven against a throwaway tree.

The game reads scripting-mod approval from config_dir/Local/PlayerOptions.json:
XRL.UI.Options builds its NameValueBag at
DataManager.LocalPath("PlayerOptions.json"), and XRLCore.LocalPath is
SavePath/Local (XRL.UI/Options.cs:1499 and XRL.Core/XRLCore.cs:480).
An installer writing config_dir/PlayerOptions.json leaves the mod disabled.

These tests run the real install-mod.sh with BLAZON_QUD_PATHS pointing at a
temporary PATHS file and a stubbed pgrep on PATH, so the real game install,
Mods directory, and PlayerOptions.json are never touched.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "qud" / "install-mod.sh"


class InstallModTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        self.config = base / "config"
        self.mods = self.config / "Mods"
        self.config.mkdir()
        self.paths_file = base / "PATHS"
        self.paths_file.write_text(
            f"mods_dir={self.mods}\nconfig_dir={self.config}\n", encoding="utf-8"
        )
        self.stub_bin = base / "bin"
        self.stub_bin.mkdir()
        self.stub_pgrep(running=False)

    def stub_pgrep(self, *, running: bool) -> None:
        pgrep = self.stub_bin / "pgrep"
        pgrep.write_text(f"#!/bin/sh\nexit {0 if running else 1}\n", encoding="utf-8")
        pgrep.chmod(0o755)

    def run_script(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["BLAZON_QUD_PATHS"] = str(self.paths_file)
        env["PATH"] = f"{self.stub_bin}:{env['PATH']}"
        return subprocess.run(
            ["bash", str(SCRIPT), *args],
            capture_output=True,
            text=True,
            env=env,
        )

    def options_path(self) -> Path:
        return self.config / "Local" / "PlayerOptions.json"

    def test_install_writes_the_options_file_the_game_reads(self) -> None:
        result = self.run_script()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(
            self.options_path().exists(),
            "OptionAllowCSMods must land in Local/PlayerOptions.json, the "
            "file DataManager.LocalPath resolves to",
        )
        self.assertEqual(
            json.loads(self.options_path().read_text(encoding="utf-8")),
            {"OptionAllowCSMods": "Yes"},
        )
        self.assertFalse(
            (self.config / "PlayerOptions.json").exists(),
            "the config root is not where the game looks; writing there "
            "leaves the scripting mod disabled",
        )
        for name in ("blazon", "blazon-contrast"):
            link = self.mods / name
            self.assertTrue(link.is_symlink(), name)
            self.assertEqual(
                link.resolve(), (ROOT / "tools" / "qud" / "mod" / name).resolve()
            )

    def test_existing_options_are_backed_up_and_other_keys_kept(self) -> None:
        self.options_path().parent.mkdir(parents=True)
        self.options_path().write_text(
            json.dumps({"OptionMusic": "No"}), encoding="utf-8"
        )

        result = self.run_script()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(self.options_path().read_text(encoding="utf-8")),
            {"OptionMusic": "No", "OptionAllowCSMods": "Yes"},
        )
        backups = list(
            self.options_path().parent.glob("PlayerOptions.json.blazon-backup-*")
        )
        self.assertEqual(len(backups), 1)
        self.assertEqual(
            json.loads(backups[0].read_text(encoding="utf-8")),
            {"OptionMusic": "No"},
        )

    def test_a_running_game_refuses_and_leaves_the_options_alone(self) -> None:
        self.stub_pgrep(running=True)

        result = self.run_script()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not touching", result.stderr)
        self.assertFalse(self.options_path().exists())

    def test_uninstall_removes_the_symlinks_and_leaves_options_alone(self) -> None:
        self.run_script()

        result = self.run_script("uninstall")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.mods / "blazon").exists())
        self.assertFalse((self.mods / "blazon-contrast").exists())
        self.assertTrue(self.options_path().exists())


if __name__ == "__main__":
    unittest.main()
