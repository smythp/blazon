"""Offline ownership/process checks. Never install into or signal real games."""
import fcntl
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1] / "tools/cultist"
sys.path.insert(0, str(HERE))
import launcher
import install as installer
import layout
sys.path.pop(0)


def tree(path):
    return {str(p.relative_to(path)): p.read_bytes() for p in path.rglob("*") if p.is_file()}


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cultist install ")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.game = self.root / "Game With Spaces"
        self.game.mkdir()
        (self.game / "CS.x86_64").write_bytes(b"fake game")
        self.plugin = self.root / "plugin.dll"
        self.plugin.write_bytes(b"MZ-fake-managed-plugin-for-copy-test")
        self.payload = {name: (name + " content").encode() for name in layout.LOADER_FILES}
        self.archive = self.root / "unused archive.zip"
        self.lock = self.root / "install.lock"
        mocked = patch.object(installer, "game_processes", return_value=[])
        mocked.start(); self.addCleanup(mocked.stop)
        mocked = patch.object(installer, "loader_payload", return_value=self.payload.copy())
        self.payload_mock = mocked.start(); self.addCleanup(mocked.stop)

    def install(self):
        installer.install(self.game, self.plugin, self.archive, self.lock)

    def test_install_rerun_and_update_preserve_unrelated_files(self):
        user = self.game / "BepInEx/config/user.cfg"
        user.parent.mkdir(parents=True); user.write_text("keep")
        self.install()
        first = tree(self.game)
        self.install()
        self.assertEqual(tree(self.game), first)
        self.plugin.write_bytes(b"MZ-new-plugin")
        self.install()
        self.assertEqual((self.game / installer.PLUGIN).read_bytes(), b"MZ-new-plugin")
        self.assertEqual(user.read_text(), "keep")
        self.assertTrue(os.access(self.game / "run_bepinex.sh", os.X_OK))
        self.assertEqual((self.game / "run_bepinex.sh").read_bytes(), self.payload["run_bepinex.sh"])
        self.assertFalse((self.game / "UnityEngine.dll").exists())

    def test_unowned_and_modified_loader_plugin_conflicts_do_not_mutate(self):
        for name in ("libdoorstop.so", "BepInEx/core/BepInEx.dll", installer.PLUGIN):
            with self.subTest(name=name):
                target = self.game / name
                target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes(b"unowned")
                before = tree(self.game)
                with self.assertRaisesRegex(ValueError, "unowned or modified"):
                    self.install()
                self.assertEqual(tree(self.game), before)
                target.unlink()
        self.install()
        (self.game / installer.PLUGIN).write_bytes(b"user modification")
        before = tree(self.game)
        with self.assertRaises(ValueError): self.install()
        self.assertEqual(tree(self.game), before)

    def test_required_loader_option_is_created_and_repaired_without_owning_config(self):
        self.install()
        config = self.game / installer.CONFIG
        self.assertEqual(config.read_bytes(), b"[Chainloader]\nHideManagerGameObject = true\n")
        # BepInEx expands this file on first launch. User settings and comments
        # must survive subsequent installs, including CRLF and a UTF-8 BOM.
        expanded = (b"\xef\xbb\xbf# loader settings\r\n[Logging.Disk]\r\nEnabled = false\r\n"
                    b"[Chainloader]\r\n# retain this comment\r\n  HideManagerGameObject = false  \r\n"
                    b"Other = keep\r\n[Other]\r\nHideManagerGameObject = false\r\n")
        config.write_bytes(expanded)
        config.chmod(0o600)
        self.install()
        expected = expanded.replace(b"  HideManagerGameObject = false  ", b"  HideManagerGameObject = true  ")
        self.assertEqual(config.read_bytes(), expected)
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        before = tree(self.game)
        self.install()
        self.assertEqual(tree(self.game), before)
        manifest = json.loads((self.game / installer.MANIFEST).read_text())
        self.assertNotIn(installer.CONFIG, manifest["files"])

    def test_loader_option_is_inserted_in_the_correct_section(self):
        for original, expected in (
            (b"# keep\n[Other]\nEnabled = false", b"# keep\n[Other]\nEnabled = false\n[Chainloader]\nHideManagerGameObject = true\n"),
            (b"[Chainloader]\nOther = keep\n[Next]\nEnabled = false\n", b"[Chainloader]\nHideManagerGameObject = true\nOther = keep\n[Next]\nEnabled = false\n"),
            (b"[Chainloader]", b"[Chainloader]\nHideManagerGameObject = true\n"),
        ):
            with self.subTest(original=original):
                self.assertEqual(installer.persistent_manager_config(original), expected)

    def test_ambiguous_or_conflicting_config_refuses_before_payload_mutation(self):
        config = self.game / installer.CONFIG
        config.parent.mkdir(parents=True)
        for content in (
            b"[Chainloader]\nHideManagerGameObject = false\nHideManagerGameObject = true\n",
            b"[Chainloader]\n[Chainloader]\n",
            b"[Chainloader]\nHideManagerGameObject = maybe\n",
            b"\xffnot utf8",
        ):
            with self.subTest(content=content):
                config.write_bytes(content)
                before = tree(self.game)
                with self.assertRaises(ValueError): self.install()
                self.assertEqual(tree(self.game), before)
        config.unlink()
        outside = self.root / "outside.cfg"
        outside.write_text("untouched")
        config.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "Conflicting file"): self.install()
        self.assertEqual(outside.read_text(), "untouched")
        self.assertFalse((self.game / installer.MANIFEST).exists())

    def test_config_write_failure_leaves_an_install_that_can_be_retried(self):
        original = installer.atomic_write
        def fail(path, data, mode=0o644):
            if path == self.game / installer.CONFIG: raise OSError("config write failed")
            original(path, data, mode)
        with patch.object(installer, "atomic_write", side_effect=fail):
            with self.assertRaisesRegex(OSError, "config write failed"): self.install()
        self.assertTrue((self.game / installer.MANIFEST).exists())
        self.install()
        self.assertIn(b"HideManagerGameObject = true", (self.game / installer.CONFIG).read_bytes())

    def test_partial_failure_and_interrupted_update_can_be_rerun(self):
        original = installer.atomic_write
        def fail(path, data, mode=0o644):
            if path.name == "BepInEx.dll": raise OSError("simulated disk failure")
            original(path, data, mode)
        with patch.object(installer, "atomic_write", side_effect=fail):
            with self.assertRaises(OSError): self.install()
        self.assertTrue((self.game / installer.MANIFEST).exists())
        self.install()
        self.plugin.write_bytes(b"MZ-updated")
        with patch.object(installer, "atomic_write", side_effect=fail):
            with self.assertRaises(OSError): self.install()
        self.install()
        record = json.loads((self.game / installer.MANIFEST).read_text())
        self.assertTrue(all(len(hashes) == 1 for hashes in record["files"].values()))
        self.assertEqual((self.game / installer.PLUGIN).read_bytes(), b"MZ-updated")

    def test_running_refuses_before_any_mutation_or_input_read(self):
        before = tree(self.game)
        with patch.object(installer, "game_processes", return_value=[object()]):
            with self.assertRaisesRegex(ValueError, "running"): self.install()
        self.assertEqual(tree(self.game), before)
        self.assertFalse(self.lock.exists())
        self.payload_mock.assert_not_called()

    def test_missing_input_and_directory_conflict_are_preflighted(self):
        self.plugin.unlink()
        with self.assertRaises(FileNotFoundError): self.install()
        self.assertFalse((self.game / installer.MANIFEST).exists())
        self.plugin.write_bytes(b"MZ-plugin")
        (self.game / "BepInEx").symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Conflicting directory"): self.install()
        self.assertFalse((self.game / installer.MANIFEST).exists())

    def test_archive_digest_is_verified(self):
        self.archive.write_bytes(b"not the pinned archive")
        with self.assertRaisesRegex(ValueError, "SHA256"):
            layout.loader_payload(self.archive)


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cultist-launch-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.config = launcher.Config(HERE.parents[1], self.root / "Game With Spaces",
            self.root / "source with spaces.sock", self.root / "speaker.sock", self.root / "logs", self.root / "mutation.lock")
        # Every action sees only synthetic processes. No host signals possible.
        mocked = patch.object(launcher, "processes", return_value=[])
        self.procs = mocked.start(); self.addCleanup(mocked.stop)
        mocked = patch.object(launcher.os, "kill")
        self.kill = mocked.start(); self.addCleanup(mocked.stop)

    def process(self, pid, module, source):
        return launcher.Process(pid, ("/usr/bin/python3", "-B", "-m", module, str(source)), "/usr/bin/python3")

    def test_module_and_exact_first_socket_argument(self):
        own = self.process(11, "blazon.runtime", self.config.runtime_socket)
        qud = self.process(12, "blazon.runtime", "/tmp/blazon/qud.sock")
        mm = self.process(13, "blazon.runtime", "/tmp/blazon/mm7.sock")
        misleading = launcher.Process(14, ("python3", "-m", "blazon.runtime", "/other", str(self.config.runtime_socket)), "python3")
        shell = launcher.Process(15, ("sh", "-c", "python3", "-m", "blazon.runtime", str(self.config.runtime_socket)), "sh")
        prefix = self.process(16, "blazon.runtime", str(self.config.runtime_socket) + ".other")
        script = launcher.Process(17, ("python3", "script.py", "-m", "blazon.runtime", str(self.config.runtime_socket)), "python3")
        records = [own, qud, mm, misleading, shell, prefix, script]
        self.assertEqual(launcher.matching("blazon.runtime", self.config.runtime_socket, records), [own])
        self.assertEqual(launcher.matching("blazon.runtime", snapshot=records), [own, qud, mm, misleading, prefix])

    def test_socket_requires_path_and_exactly_one_binding(self):
        path = self.config.runtime_socket
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
            server.bind(str(path))
            self.assertTrue(launcher.listening(path))
            path.unlink()
            self.assertFalse(launcher.listening(path))

    def test_speaker_connection_does_not_count_as_duplicate_listener(self):
        path = self.config.speaker_socket
        self.procs.return_value = [self.process(11, "blazon.speaker", path)]
        with socket.socket(socket.AF_UNIX) as server, socket.socket(socket.AF_UNIX) as client:
            server.bind(str(path)); server.listen(1); client.connect(str(path))
            connection, _ = server.accept()
            try:
                self.assertEqual(launcher.bound_count(path), 2)
                self.assertTrue(launcher.listening(path))
                self.assertTrue(launcher.service_state("blazon.speaker", path))
            finally:
                connection.close()

    def test_duplicate_unhealthy_and_unowned_listener_refused(self):
        own = self.process(11, "blazon.runtime", self.config.runtime_socket)
        self.procs.return_value = [own, self.process(12, "blazon.runtime", self.config.runtime_socket)]
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            launcher.service_state("blazon.runtime", self.config.runtime_socket)
        self.procs.return_value = [own]
        with self.assertRaisesRegex(ValueError, "Unhealthy"):
            launcher.service_state("blazon.runtime", self.config.runtime_socket)
        self.procs.return_value = []
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
            server.bind(str(self.config.runtime_socket))
            with self.assertRaisesRegex(ValueError, "Unowned"):
                launcher.service_state("blazon.runtime", self.config.runtime_socket)
            with self.assertRaisesRegex(ValueError, "bound"):
                launcher.remove_stale_socket(self.config.runtime_socket)
        self.assertTrue(self.config.runtime_socket.exists())
        launcher.remove_stale_socket(self.config.runtime_socket)
        self.config.runtime_socket.write_text("unrelated file")
        with self.assertRaisesRegex(ValueError, "Not a socket"):
            launcher.remove_stale_socket(self.config.runtime_socket)

    def test_stop_exact_game_and_runtime_preserves_shared_speaker(self):
        own = self.process(11, "blazon.runtime", self.config.runtime_socket)
        qud = self.process(12, "blazon.runtime", "/tmp/blazon/qud.sock")
        speaker = self.process(13, "blazon.speaker", self.config.speaker_socket)
        game = launcher.Process(14, (str(self.config.game / "CS.x86_64"),), str(self.config.game / "CS.x86_64"))
        other_game = launcher.Process(15, ("CS.x86_64",), "/other/CS.x86_64")
        self.procs.return_value = [own, qud, speaker, game, other_game]
        stopped = []
        def stop(selected):
            stopped.extend(selected)
            self.procs.return_value = [p for p in self.procs.return_value if p not in selected]
        with patch.object(launcher, "stop_processes", side_effect=stop):
            launcher.stop(self.config, True)
        self.assertEqual(stopped, [game, own])
        self.assertIn(speaker, self.procs.return_value)
        self.kill.assert_not_called()

    def test_stop_without_other_runtime_stops_only_matching_speaker(self):
        speaker = self.process(13, "blazon.speaker", self.config.speaker_socket)
        other = self.process(14, "blazon.speaker", "/elsewhere.sock")
        self.procs.return_value = [speaker, other]
        stopped = []
        with patch.object(launcher, "stop_processes", side_effect=lambda selected: stopped.extend(selected)):
            launcher.stop(self.config, True)
        self.assertEqual(stopped, [speaker])

    def test_signal_selection_rechecks_process_identity(self):
        old = self.process(99, "blazon.runtime", self.config.runtime_socket)
        self.procs.return_value = [self.process(99, "blazon.runtime", "/other.sock")]
        launcher.stop_processes([old])
        self.kill.assert_not_called()
        self.procs.side_effect = [[old], []]
        launcher.stop_processes([old])
        self.kill.assert_called_once_with(99, launcher.signal.SIGTERM)

    def test_mutation_lock_serializes_other_invocations(self):
        with launcher.mutation_lock(self.config.lockfile):
            completed = subprocess.run(["flock", "-n", str(self.config.lockfile), "true"], timeout=3)
            self.assertEqual(completed.returncode, 1)
        subprocess.run(["flock", "-n", str(self.config.lockfile), "true"], check=True, timeout=3)

    def test_ensure_service_starts_in_checkout_and_waits_for_listener(self):
        self.config.logs.mkdir()
        with patch.object(launcher, "service_state", side_effect=[False, True]), \
             patch.object(launcher, "listening", return_value=True), \
             patch.object(launcher, "launch_detached") as detached:
            detached.return_value.poll.return_value = None
            launcher.ensure_service(self.config, "blazon.runtime", self.config.runtime_socket,
                                    [str(self.config.speaker_socket)], "runtime.log")
        self.assertEqual(detached.call_args.args[0], self.config.repo)
        self.assertEqual(detached.call_args.args[2], ["python3", "-m", "blazon.runtime",
                         str(self.config.runtime_socket), str(self.config.speaker_socket)])

    def test_detached_child_releases_lock_and_runs_from_requested_directory(self):
        marker = self.root / "child.txt"
        child = None
        try:
            with launcher.mutation_lock(self.config.lockfile):
                child = launcher.launch_detached(self.root, self.root / "child.log",
                    [sys.executable, "-c", "import os,time,pathlib; pathlib.Path('child.txt').write_text(os.getcwd()); time.sleep(0.5)"])
            with self.config.lockfile.open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertIsNone(child.poll())
            self.assertEqual(child.wait(timeout=3), 0)
            self.assertEqual(marker.read_text(), str(self.root))
        finally:
            if child is not None and child.poll() is None:
                child.terminate(); child.wait(timeout=3)

    def test_start_uses_own_checkout_and_explicit_game_argument(self):
        self.config.game.mkdir()
        for name in (*layout.LOADER_FILES, "CS.x86_64", installer.PLUGIN):
            path = self.config.game / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fake executable")
            path.chmod(0o755)
        with patch.object(launcher, "ensure_service") as service, \
             patch.object(launcher, "launch_detached") as detached, \
             patch.object(launcher, "wait_for_game"), \
             patch.object(launcher.subprocess, "check_output", return_value="test-sha\n"):
            launcher.start(self.config)
        self.assertEqual(service.call_args_list[1].args[3][:5],
                         [str(self.config.speaker_socket), "--target", "cultist-mod", "--game", "cultist"])
        self.assertEqual(service.call_args_list[1].args[3][-2:], ["--status-delivery", "queue"])
        self.assertEqual(detached.call_args.args[2], [str(self.config.game / "run_bepinex.sh"), str(self.config.game / "CS.x86_64")])
        self.assertEqual(detached.call_args.args[3]["BLAZON_SOCKET"], str(self.config.runtime_socket))
        completed = subprocess.run([str(HERE / "run.sh"), "repo"], capture_output=True, text=True, check=True,
                                   env={k: v for k, v in os.environ.items() if k != "BLAZON_REPO"}, timeout=5)
        self.assertEqual(completed.stdout.strip(), str(HERE.parents[1]))

    def test_running_game_refuses_before_helpers(self):
        self.procs.return_value = [launcher.Process(3, ("CS.x86_64",), "/some/CS.x86_64")]
        with patch.object(launcher, "ensure_service") as helper:
            with self.assertRaisesRegex(ValueError, "already running"):
                launcher.start(self.config)
        helper.assert_not_called()


class LaunchTransitionTests(unittest.TestCase):
    """Real detached fixture processes; no real game, service or host signals."""
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cultist-launch-transition-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.game = self.root / "Game With Spaces"
        self.game.mkdir()
        for name in (*layout.LOADER_FILES, installer.PLUGIN):
            path = self.game / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        self.binary = self.game / "CS.x86_64"
        shutil.copy2(shutil.which("sleep"), self.binary)
        self.loader = self.game / "run_bepinex.sh"
        self.loader.write_text('#!/bin/sh\nsleep 0.3\nexec "$1" 20\n')
        self.loader.chmod(0o755)
        self.config = launcher.Config(HERE.parents[1], self.game,
            self.root / "source.sock", self.root / "speaker.sock",
            self.root / "logs", self.root / "mutation.lock")
        self.config.logs.mkdir()
        self.children = []
        self.addCleanup(self.reap_children)

    def reap_children(self):
        for child in self.children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=3)

    def test_concurrent_starts_wait_for_loader_exec(self):
        original_launch = launcher.launch_detached
        original_games = launcher.game_processes
        def launch(*args, **kwargs):
            child = original_launch(*args, **kwargs)
            self.children.append(child)
            return child
        def start():
            try:
                launcher.start(self.config)
                return "started"
            except ValueError as error:
                return str(error)
        # Restrict observation to this fixture; never start Speaker or runtime.
        with patch.object(launcher, "game_processes", side_effect=lambda game=None: original_games(self.game)), \
             patch.object(launcher, "service_state", return_value=True), \
             patch.object(launcher, "ensure_service"), \
             patch.object(launcher, "launch_detached", side_effect=launch):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(start) for _ in range(2)]
                results = [future.result(timeout=10) for future in futures]
        self.assertEqual(results.count("started"), 1, results)
        self.assertEqual(sum("already running" in result for result in results), 1, results)
        self.assertEqual(len(original_games(self.game)), 1)
        self.assertEqual(len(self.children), 1)

    def test_failed_or_stalled_loader_is_reaped(self):
        for argv, reason in ((["sh", "-c", "exit 7"], "exited"),
                             ([shutil.which("sleep"), "20"], "did not exec")):
            with self.subTest(reason=reason):
                child = launcher.launch_detached(self.game, self.root / "failed.log", argv)
                self.children.append(child)
                with self.assertRaisesRegex(ValueError, reason):
                    launcher.wait_for_game(child, self.binary, timeout=0.15)
                self.assertIsNotNone(child.poll())

    def test_interrupted_launch_reaps_its_child(self):
        child = launcher.launch_detached(self.game, self.root / "interrupted.log",
                                        [shutil.which("sleep"), "20"])
        self.children.append(child)
        with patch.object(launcher.os, "readlink", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                launcher.wait_for_game(child, self.binary)
        self.assertIsNotNone(child.poll())


    def service_child(self, argv=None):
        child = launcher.launch_detached(self.game, self.root / "service.log",
                                        argv or [shutil.which("sleep"), "20"])
        self.children.append(child)
        return child

    def test_interrupted_service_start_reaps_owned_child(self):
        for module in ("blazon.speaker", "blazon.runtime"):
            with self.subTest(module=module):
                child = self.service_child()
                with patch.object(launcher, "service_state", return_value=False), \
                     patch.object(launcher, "launch_detached", return_value=child), \
                     patch.object(launcher, "listening", side_effect=KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        launcher.ensure_service(self.config, module, self.config.runtime_socket, [], "service.log")
                self.assertIsNotNone(child.poll())

    def test_service_disappearing_during_recheck_is_not_success(self):
        child = self.service_child()
        initial = True
        def state(*args):
            nonlocal initial
            if initial:
                initial = False
            else:
                child.terminate()
                child.wait(timeout=3)
            return False
        with patch.object(launcher, "service_state", side_effect=state), \
             patch.object(launcher, "launch_detached", return_value=child), \
             patch.object(launcher, "listening", return_value=True):
            with self.assertRaisesRegex(ValueError, "exited"):
                launcher.ensure_service(self.config, "blazon.runtime", self.config.runtime_socket, [], "service.log")
        self.assertIsNotNone(child.poll())

    def test_service_timeout_reaps_child_that_ignores_termination(self):
        ready = self.root / "ignoring-term"
        child = self.service_child([sys.executable, "-c",
            "import signal,sys,time,pathlib; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "pathlib.Path(sys.argv[1]).write_text('ready'); time.sleep(20)", str(ready)])
        deadline = time.monotonic() + 3
        while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(ready.exists(), "fixture must ignore SIGTERM before starting the timeout check")
        with patch.object(launcher, "service_state", return_value=False), \
             patch.object(launcher, "launch_detached", return_value=child), \
             patch.object(launcher, "listening", return_value=False):
            with self.assertRaisesRegex(ValueError, "did not bind"):
                launcher.ensure_service(self.config, "blazon.runtime", self.config.runtime_socket,
                                        [], "service.log", timeout=0.1)
        self.assertEqual(child.poll(), -launcher.signal.SIGKILL)


if __name__ == "__main__":
    unittest.main()
