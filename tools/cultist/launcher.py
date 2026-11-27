#!/usr/bin/env python3
"""Cultist's bounded Linux launcher. Speaker and runtime come from this checkout."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import signal
import stat
import subprocess
import time
from layout import ROOT, LOADER_FILES


@dataclass(frozen=True)
class Process:
    pid: int
    argv: tuple[str, ...]
    executable: str


@dataclass(frozen=True)
class Config:
    repo: Path
    game: Path
    runtime_socket: Path
    speaker_socket: Path
    logs: Path
    lockfile: Path

    @classmethod
    def from_environment(cls):
        return cls(Path(os.environ.get("BLAZON_REPO", ROOT)).resolve(),
                   Path(os.environ.get("CULTIST_DIR", Path.home() / ".steam/steam/steamapps/common/Cultist Simulator")).resolve(),
                   Path(os.environ.get("CULTIST_SOCKET", "/tmp/blazon/cultist.sock")),
                   Path(os.environ.get("BLAZON_SPEAKER_SOCKET", "/tmp/blazon-speaker.sock")),
                   Path(os.environ.get("CULTIST_LOGDIR", Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "blazon/cultist")),
                   Path(os.environ.get("CULTIST_LOCKFILE", "/tmp/blazon/cultist-run.lock")))


def processes():
    result = []
    for path in Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        try:
            argv = tuple(os.fsdecode(part) for part in (path / "cmdline").read_bytes().split(b"\0") if part)
            executable = os.readlink(path / "exe")
            if argv:
                result.append(Process(int(path.name), argv, executable))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return result


def module_arguments(process, module):
    argv = process.argv
    if not argv or not Path(argv[0]).name.startswith("python"):
        return None
    # Stop at a script, -c or another execution mode. A script's arguments
    # mentioning -m must never identify that script as a Blazon runtime.
    index = 1
    while index < len(argv):
        argument = argv[index]
        if argument == "-m":
            return argv[index + 2:] if argv[index + 1:index + 2] == (module,) else None
        if argument in ("-W", "-X", "--check-hash-based-pycs"):
            index += 2
        elif argument in ("-B", "-u", "-O", "-OO", "-E", "-I", "-s", "-S", "-q", "-b", "-bb", "-v", "-vv") or argument.startswith(("-W", "-X")):
            index += 1
        else:
            return None
    return None


def matching(module, path=None, snapshot=None):
    result = []
    for process in processes() if snapshot is None else snapshot:
        args = module_arguments(process, module)
        # Both modules take their service/source socket as first positional.
        if args is not None and (path is None or args[:1] == (str(path),)):
            result.append(process)
    return result


def game_processes(game=None):
    return [p for p in processes() if
            (p.executable.removesuffix(" (deleted)") == str(game / "CS.x86_64") if game is not None else
             Path(p.executable.removesuffix(" (deleted)")).name == "CS.x86_64")]


def bound_count(path, *, listeners_only=False):
    count = 0
    for line in Path("/proc/net/unix").read_text().splitlines()[1:]:
        fields = line.split(maxsplit=7)
        if len(fields) == 8 and fields[7] == str(path):
            # Accepted stream connections retain the listener's pathname too.
            # Count listening streams or bound datagrams for service health;
            # cleanup remains conservative and counts every bound endpoint.
            if not listeners_only or fields[4] == "0002" or int(fields[3], 16) & 0x10000:
                count += 1
    return count


def socket_file(path):
    try:
        return stat.S_ISSOCK(path.lstat().st_mode)
    except FileNotFoundError:
        return False


def listening(path):
    return socket_file(path) and bound_count(path, listeners_only=True) == 1


@contextmanager
def mutation_lock(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def launch_detached(directory, logfile, argv, env=None):
    with Path(logfile).open("ab") as output:
        return subprocess.Popen(argv, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                stdout=output, stderr=subprocess.STDOUT,
                                start_new_session=True, close_fds=True)


def reap_failed_start(child):
    """Only for a new child owned by this invocation, never a borrowed service."""
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=2)


def wait_for_game(child, binary, timeout=5):
    """Keep the caller's mutation lock through the packaged loader's exec.

    The pinned loader execs CS.x86_64 in its own PID. Until that transition,
    neither another start nor the installer/stop can see a running game.
    On failure, reap only this invocation's child before releasing the lock.
    """
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if child.poll() is not None:
                raise ValueError("Cultist loader exited before starting the game; inspect game.log")
            try:
                if os.readlink("/proc/" + str(child.pid) + "/exe") == str(binary):
                    return
            except FileNotFoundError:
                pass
            time.sleep(0.05)
        raise ValueError("Cultist loader did not exec the game; inspect game.log")
    except BaseException:
        # Includes Ctrl+C while waiting, so an abandoned loader cannot launch
        # the game after the mutation lock has been released.
        reap_failed_start(child)
        raise


def remove_stale_socket(path):
    if bound_count(path):
        raise ValueError("Refusing to unlink a bound socket: " + str(path))
    if path.exists() or path.is_symlink():
        if not socket_file(path):
            raise ValueError("Not a socket: " + str(path))
        path.unlink()


def service_state(module, path):
    found = matching(module, path)
    if len(found) > 1:
        raise ValueError("Duplicate " + module + " for " + str(path))
    count = bound_count(path, listeners_only=True)
    if found:
        if count != 1 or not socket_file(path):
            raise ValueError("Unhealthy " + module + " for " + str(path))
        return True
    if bound_count(path):
        raise ValueError("Unowned listener at " + str(path))
    if (path.exists() or path.is_symlink()) and not socket_file(path):
        raise ValueError("Not a socket: " + str(path))
    return False


def ensure_service(config, module, path, extra, logfile, timeout=5):
    if service_state(module, path):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    remove_stale_socket(path)
    child = launch_detached(config.repo, config.logs / logfile,
                            ["python3", "-m", module, str(path), *extra])
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if child.poll() is not None:
                raise ValueError(module + " exited; inspect " + str(config.logs / logfile))
            # A disappearing service can make the recheck return False even
            # after listening observed a socket. Only True establishes success.
            if listening(path) and service_state(module, path):
                return
            time.sleep(0.05)
        raise ValueError(module + " did not bind " + str(path))
    except BaseException:
        reap_failed_start(child)
        raise


def stop_processes(selected):
    current = {p.pid: p for p in processes()}
    for process in selected:
        if current.get(process.pid) == process:
            try:
                os.kill(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        alive = {p.pid: p for p in processes()}
        if not any(alive.get(p.pid) == p for p in selected):
            return
        time.sleep(0.05)
    raise ValueError("Processes did not exit after SIGTERM; leaving sockets intact")


def start(config):
    with mutation_lock(config.lockfile):
        if game_processes():
            raise ValueError("CS.x86_64 is already running; socket cannot be injected after launch")
        binary = config.game / "CS.x86_64"
        loader = config.game / "run_bepinex.sh"
        for name in (*LOADER_FILES, "CS.x86_64", "BepInEx/plugins/Blazon.Cultist/Blazon.Cultist.dll"):
            if not (config.game / name).is_file():
                raise ValueError("Missing installed input: " + str(config.game / name))
        if not os.access(binary, os.X_OK) or not os.access(loader, os.X_OK):
            raise ValueError("Game and run_bepinex.sh must be executable")
        # Check both services before starting either one.
        service_state("blazon.speaker", config.speaker_socket)
        service_state("blazon.runtime", config.runtime_socket)
        config.logs.mkdir(parents=True, exist_ok=True)
        ensure_service(config, "blazon.speaker", config.speaker_socket, ["--backend", "espeak"], "speaker.log")
        sha = subprocess.check_output(["git", "-C", str(config.repo), "rev-parse", "--short", "HEAD"], text=True).strip()
        ensure_service(config, "blazon.runtime", config.runtime_socket,
                       [str(config.speaker_socket), "--target", "cultist-mod", "--game", "cultist",
                        "--build-id", "blazon/0.0.1+" + sha, "--status-delivery", "queue"], "runtime.log")
        env = dict(os.environ, BLAZON_SOCKET=str(config.runtime_socket))
        child = launch_detached(config.game, config.logs / "game.log", [str(loader), str(binary)], env)
        wait_for_game(child, binary)
        print("Started Cultist source; inspect game.log and the observation journal")


def stop(config, all_services=False):
    with mutation_lock(config.lockfile):
        stop_processes(game_processes(config.game))
        if not all_services:
            return
        stop_processes(matching("blazon.runtime", config.runtime_socket))
        remove_stale_socket(config.runtime_socket)
        others = [p for p in matching("blazon.runtime")
                  if module_arguments(p, "blazon.runtime")[:1] != (str(config.runtime_socket),)]
        if others:
            print("Leaving shared Speaker running: another Blazon runtime exists")
            return
        stop_processes(matching("blazon.speaker", config.speaker_socket))
        remove_stale_socket(config.speaker_socket)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", default="start", choices=("start", "stop", "status", "repo", "logs"))
    parser.add_argument("scope", nargs="?", choices=("all",))
    args = parser.parse_args()
    config = Config.from_environment()
    try:
        if args.command == "start":
            start(config)
        elif args.command == "stop":
            stop(config, args.scope == "all")
        elif args.command == "repo":
            print(config.repo)
        elif args.command == "logs":
            os.execvp("tail", ["tail", "-f", str(config.logs / "game.log")])
        else:
            for label, found in (("speaker", matching("blazon.speaker", config.speaker_socket)),
                                 ("runtime", matching("blazon.runtime", config.runtime_socket)),
                                 ("game", game_processes(config.game))):
                print(label + ": " + (", ".join(str(p.pid) for p in found) or "down"))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
