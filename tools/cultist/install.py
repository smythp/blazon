#!/usr/bin/env python3
"""Install owned Cultist bootstrap files. No deletion or adoption of existing files."""
import argparse
import json
import os
from pathlib import Path
import tempfile
from layout import HERE, default_archive, digest, loader_payload
from launcher import Config, game_processes, mutation_lock

MANIFEST = ".blazon-cultist-owned.json"
PLUGIN = "BepInEx/plugins/Blazon.Cultist/Blazon.Cultist.dll"
CONFIG = "BepInEx/config/BepInEx.cfg"


def persistent_manager_config(data):
    """Set the required loader option without rewriting unrelated UTF-8 config."""
    text = data.decode("utf-8-sig")
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in text else "\n"
    section = None
    header = key = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1]
            if section == "Chainloader":
                if header is not None:
                    raise ValueError("Duplicate [Chainloader] section in " + CONFIG)
                header = index
        elif section == "Chainloader" and "=" in stripped:
            name, value = stripped.split("=", 1)
            if name.strip() == "HideManagerGameObject":
                if key is not None or value.strip().lower() not in ("true", "false"):
                    raise ValueError("Ambiguous HideManagerGameObject setting in " + CONFIG)
                key = index
    if key is not None:
        prefix, separator, value = lines[key].partition("=")
        lines[key] = prefix + separator + value.replace(value.strip(), "true", 1)
    elif header is not None:
        if not lines[header].endswith(("\n", "\r")):
            lines[header] += newline
        lines.insert(header + 1, "HideManagerGameObject = true" + newline)
    else:
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += newline
        lines.append("[Chainloader]" + newline + "HideManagerGameObject = true" + newline)
    bom = b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b""
    return bom + "".join(lines).encode("utf-8")


def atomic_write(path, data, mode=0o644):
    fd, temporary = tempfile.mkstemp(prefix=".blazon-write-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), mode)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def regular_destination(game, relative):
    path = game / relative
    for parent in path.parents:
        if parent == game:
            break
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ValueError("Conflicting directory: " + str(parent))
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Conflicting file: " + str(path))
    return path


def install(game, plugin, archive, lockfile):
    game = Path(game).resolve()
    # Refuse before even creating the lock or reading package inputs.
    if game_processes():
        raise ValueError("CS.x86_64 is running; exit the game before installing")
    if not (game / "CS.x86_64").is_file():
        raise ValueError("No CS.x86_64 at " + str(game))
    payload = loader_payload(archive)
    plugin_bytes = Path(plugin).read_bytes()
    if not plugin_bytes.startswith(b"MZ"):
        raise ValueError("Plugin is not a compiled managed DLL")
    payload[PLUGIN] = plugin_bytes
    with mutation_lock(lockfile):
        if game_processes():
            raise ValueError("CS.x86_64 is running; exit the game before installing")
        manifest = regular_destination(game, MANIFEST)
        previous = {}
        if manifest.exists():
            record = json.loads(manifest.read_text())
            if not isinstance(record, dict) or record.get("version") != 1 or not isinstance(record.get("files"), dict):
                raise ValueError("Unsupported ownership manifest")
            previous = record["files"]
            if set(previous) != set(payload):
                raise ValueError("Ownership file set differs; manual review required")
            if any(not isinstance(hashes, list) or not hashes or
                   any(not isinstance(h, str) or len(h) != 64 for h in hashes)
                   for hashes in previous.values()):
                raise ValueError("Invalid ownership hashes")
        pending = {}
        # Complete preflight before changing any file in the game tree.
        for name, data in payload.items():
            destination = regular_destination(game, name)
            allowed = previous.get(name, [])
            if destination.exists() and digest(destination.read_bytes()) not in allowed:
                raise ValueError("Refusing unowned or modified file: " + str(destination))
            pending[name] = sorted(set(allowed + [digest(data)]))
        # BepInEx rewrites its own configuration, so own this one setting, not
        # the file hash. Preflight it before recording or copying any payload.
        config = regular_destination(game, CONFIG)
        old_config = config.read_bytes() if config.exists() else b""
        new_config = persistent_manager_config(old_config)
        config_mode = config.stat().st_mode & 0o777 if config.exists() else 0o644
        if game_processes():
            raise ValueError("CS.x86_64 started during preflight; refusing install")
        # Write-ahead hashes make partial installation/update restartable. A
        # completed install collapses each entry to only the current hash.
        def record(files):
            atomic_write(manifest, (json.dumps({"version": 1, "files": files}, indent=2) + "\n").encode())
        record(pending)
        for name, data in payload.items():
            destination = game / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(destination, data, 0o755 if name in ("run_bepinex.sh", "libdoorstop.so") else 0o644)
        if new_config != old_config:
            config.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(config, new_config, config_mode)
        record({name: [digest(data)] for name, data in payload.items()})
    print("Installed owned loader runtime files and " + PLUGIN)
    print("Configured [Chainloader] HideManagerGameObject = true in " + CONFIG)


if __name__ == "__main__":
    config = Config.from_environment()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-dir", type=Path, default=config.game)
    parser.add_argument("--plugin", type=Path, default=HERE / "build/Blazon.Cultist.dll")
    parser.add_argument("--archive", type=Path, default=default_archive())
    parser.add_argument("--lockfile", type=Path, default=config.lockfile)
    args = parser.parse_args()
    try:
        install(args.game_dir, args.plugin, args.archive, args.lockfile)
    except (OSError, ValueError) as error:
        parser.exit(1, str(error) + "\n")
