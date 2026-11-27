"""Read the four MM7 paths from the environment or a local config file.

The file uses NAME=value assignments with optional quotes and # comments.
Use absolute paths. OPENENROTH_BIN also accepts a filename pattern and picks
the newest matching executable. Other values are literal.
"""

import argparse
import glob
import os
from pathlib import Path
import shlex
import stat
import sys


GAME_PATHS = ("MM7_DATA", "OPENENROTH_USER_DIR", "CURSOR_THEME_DIR")
BINARY = "OPENENROTH_BIN"


def executable_stat(path):
    try:
        info = os.stat(path)
    except OSError:
        return None  # A match can be inaccessible or disappear during a rebuild.
    if stat.S_ISREG(info.st_mode) and os.access(path, os.X_OK):
        return info
    return None


def newest_binary(pattern):
    if executable_stat(pattern) is not None:
        return pattern
    candidates = []
    for path in glob.iglob(pattern):
        info = executable_stat(path)
        if info is not None:
            candidates.append((info.st_mtime_ns, path))
    if not candidates:
        raise ValueError(f"{BINARY}: no executable file matches {pattern}")
    # Path order breaks ties between builds with the same timestamp.
    return os.path.abspath(max(candidates)[1])


def load_settings(required, optional=()):
    config_home = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    config = Path(config_home) / "blazon" / "mm7.env"
    names = (*required, *optional)
    settings = {name: os.environ[name] for name in names if name in os.environ}
    from_file = set(names) - settings.keys()
    if from_file:
        try:
            lines = config.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            lines = []
        for number, line in enumerate(lines, 1):
            name, _, value = line.partition("=")
            name = name.strip()
            if name in from_file:
                try:
                    words = shlex.split(value, comments=True)
                    if len(words) > 1:
                        raise ValueError("quote paths containing spaces")
                except ValueError as error:
                    raise ValueError(f"{config}:{number}: {name}: {error}") from error
                settings[name] = words[0] if words else ""

    missing = [name for name in required if not settings.get(name)]
    if missing:
        raise ValueError(f"Set {', '.join(missing)} in the environment or in {config}")
    if glob.has_magic(settings.get(BINARY, "")):
        settings[BINARY] = newest_binary(settings[BINARY])
    return {name: settings.get(name, "") for name in names}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instrumented", action="store_true")
    args = parser.parse_args()
    try:
        if args.instrumented:
            settings = load_settings((*GAME_PATHS, BINARY))
        else:
            settings = load_settings(GAME_PATHS, optional=(BINARY,))
    except (OSError, ValueError) as error:
        sys.exit(f"MM7 configuration: {error}")
    # Emit shell assignments with fixed names and quoted values for the launchers.
    for name, value in settings.items():
        print(f"export {name}={shlex.quote(value)}")


if __name__ == "__main__":
    main()
