"""Process identity of tools/qud/run.sh.

The MM7 launcher runs its own `python3 -m blazon.runtime` and shares the
speaker socket, so matching by module name alone made `status` report the
MM7 runtime as the qud runtime and `stop all` kill it. The script's `match`
subcommand exposes exactly the matcher `status`/`ensure_*`/`stop` use,
driven here with fabricated `ps -eo pid,args` tables - no live processes.
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

RUN_SH = Path(__file__).resolve().parents[1] / "tools" / "qud" / "run.sh"

QUD_RUNTIME = (" 1234 python3 -m blazon.runtime /tmp/blazon/qud.sock"
               " /tmp/blazon-speaker.sock --target qud-mod --game qud")
MM7_RUNTIME = (" 2345 python3 -m blazon.runtime /tmp/blazon/mm7.sock"
               " /tmp/blazon-speaker.sock --target openenroth --game mm7")
SPEAKER = " 3456 python3 -m blazon.speaker /tmp/blazon-speaker.sock --backend espeak"
FULL_PATH_RUNTIME = (" 4567 /usr/bin/python3 -m blazon.runtime"
                     " /tmp/blazon/qud.sock /tmp/blazon-speaker.sock")
# The matcher's own awk process carries the module name inside -v m=...
# fields; matching it would report the matcher as the runtime.
AWK_SELF = (" 5678 awk -v m=blazon.runtime -v s=/tmp/blazon/qud.sock"
            " { print }")
UNRELATED = " 6789 python3 -m http.server 8000"


def match(kind: str, *lines: str) -> list[str]:
    completed = subprocess.run(
        [str(RUN_SH), "match", kind],
        input="".join(line + "\n" for line in lines),
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.split()


class RunnerMatchTests(unittest.TestCase):
    def test_the_qud_runtime_is_matched_by_module_and_socket(self) -> None:
        self.assertEqual(
            match("runtime", QUD_RUNTIME, MM7_RUNTIME, SPEAKER, UNRELATED),
            ["1234"],
        )

    def test_every_duplicate_qud_runtime_is_returned_for_status_and_stop(self) -> None:
        duplicate = QUD_RUNTIME.replace("1234", "1235", 1)
        self.assertEqual(
            match("runtime", QUD_RUNTIME, duplicate, MM7_RUNTIME),
            ["1234", "1235"],
        )

    def test_the_mm7_runtime_is_never_reported_as_the_qud_runtime(self) -> None:
        self.assertEqual(match("runtime", MM7_RUNTIME, SPEAKER), [])

    def test_a_full_interpreter_path_still_matches(self) -> None:
        self.assertEqual(match("runtime", FULL_PATH_RUNTIME), ["4567"])

    def test_the_matcher_never_matches_its_own_awk(self) -> None:
        self.assertEqual(match("runtime", AWK_SELF), [])
        self.assertEqual(match("any-runtime", AWK_SELF), [])

    def test_the_shared_speaker_is_matched_by_its_socket(self) -> None:
        self.assertEqual(
            match("speaker", QUD_RUNTIME, MM7_RUNTIME, SPEAKER), ["3456"]
        )
        self.assertEqual(
            match("speaker", " 7890 python3 -m blazon.speaker /tmp/other.sock"),
            [],
        )

    def test_any_runtime_lists_every_blazon_runtime_for_the_stop_guard(self) -> None:
        # `stop all` leaves the shared speaker up while any other
        # blazon.runtime is still using it.
        self.assertEqual(
            match("any-runtime", QUD_RUNTIME, MM7_RUNTIME, SPEAKER, UNRELATED),
            ["1234", "2345"],
        )

    def test_other_runtime_excludes_all_qud_duplicates_from_the_speaker_guard(self) -> None:
        duplicate = QUD_RUNTIME.replace("1234", "1235", 1)
        self.assertEqual(
            match("other-runtime", QUD_RUNTIME, duplicate, MM7_RUNTIME, SPEAKER),
            ["2345"],
        )
        self.assertEqual(match("other-runtime", QUD_RUNTIME, duplicate), [])

    def test_detached_children_do_not_retain_the_mutation_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lockfile = Path(directory) / "qud-run.lock"
            ready = Path(directory) / "ready"
            environment = os.environ.copy()
            environment["QUD_RUN_LOCKFILE"] = str(lockfile)
            environment["QUD_LOCK_PROBE_READY"] = str(ready)

            subprocess.run(
                [str(RUN_SH), "lock-probe"],
                env=environment,
                check=True,
                timeout=2,
            )
            deadline = time.monotonic() + 1
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(ready.read_text(), "ready")
            subprocess.run(
                ["flock", "-n", str(lockfile), "true"],
                check=True,
                timeout=1,
            )


def run_sh(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(RUN_SH), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )


class RunnerLivenessTests(unittest.TestCase):
    def test_a_socket_is_live_only_while_its_path_exists(self) -> None:
        # `ss -xl` keeps listing a listener whose path was unlinked. Two
        # orphaned speakers bound to an unlinked /tmp/blazon-speaker.sock
        # passed the old check, so start declared the speaker healthy and the
        # runtime died on ENOENT. The launcher's own definition of live is
        # file present AND listener bound.
        directory = tempfile.mkdtemp(dir="/tmp")
        path = Path(directory) / "s.sock"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(path))
            server.listen(1)
            self.assertEqual(run_sh("listening", str(path)).returncode, 0)
            path.unlink()
            self.assertEqual(run_sh("listening", str(path)).returncode, 1)
        finally:
            server.close()
            path.unlink(missing_ok=True)
            os.rmdir(directory)

    def test_the_runtime_comes_from_the_launchers_own_checkout(self) -> None:
        # The mod is symlinked from a worktree. The runtime and its maps must
        # come from that same checkout.
        environment = {k: v for k, v in os.environ.items() if k != "BLAZON_REPO"}
        completed = run_sh("repo", env=environment)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), str(RUN_SH.resolve().parents[2]))

        environment["BLAZON_REPO"] = "/elsewhere/blazon"
        completed = run_sh("repo", env=environment)
        self.assertEqual(completed.stdout.strip(), "/elsewhere/blazon")


class RunnerStopTests(unittest.TestCase):
    # A hung CoQ.x86_64 stayed up after stop sent SIGTERM and printed
    # "stopped game". The stand-in game is this test's own unreaped child, so
    # its pid cannot be reused, and the fake pgrep first on PATH lists only it.
    def stop_stand_in(self, ignore_term: bool, list_zombie: bool = False):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        code = "import signal,time\n" + ("signal.signal(signal.SIGTERM, signal.SIG_IGN)\n" * ignore_term)
        game = subprocess.Popen([sys.executable, "-c", code + "print(flush=True)\ntime.sleep(60)"],
                                stdout=subprocess.PIPE)
        self.addCleanup(lambda: (game.stdout.close(), game.poll() is None and (game.kill(), game.wait())))
        game.stdout.readline()
        (directory / "pgrep").write_text(
            '#!/bin/sh\n[ "$*" = "-x CoQ.x86_64" ] || exit 2\ncase $(ps -o stat= -p %d) in %s) echo %d ;; esac\n'
            % (game.pid, "*" if list_zombie else "''|Z*) ;; *", game.pid))
        (directory / "pgrep").chmod(0o755)
        environment = {**os.environ, "PATH": f"{directory}:{os.environ['PATH']}",
                       "QUD_RUN_LOCKFILE": str(directory / "lock"), "XDG_STATE_HOME": str(directory)}
        completed = run_sh("stop", env=environment)
        return completed.returncode, game.wait(timeout=1), completed.stdout + completed.stderr, game.pid

    def test_stop_waits_for_exit_and_kills_a_game_that_ignores_sigterm(self) -> None:
        status, code, output, pid = self.stop_stand_in(ignore_term=False)
        self.assertEqual((status, code, output), (0, -signal.SIGTERM, f"stopped game ({pid})\n"))
        status, code, output, pid = self.stop_stand_in(ignore_term=True)
        self.assertEqual((status, code, output), (0, -signal.SIGKILL, f"stopped game ({pid}) with SIGKILL after 5 s\n"))

    def test_stop_fails_while_the_game_is_still_listed(self) -> None:
        status, code, output, pid = self.stop_stand_in(ignore_term=True, list_zombie=True)
        self.assertEqual((status, code, output), (1, -signal.SIGKILL, f"game still running after SIGKILL ({pid})\n"))


if __name__ == "__main__":
    unittest.main()
