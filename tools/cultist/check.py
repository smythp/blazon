#!/usr/bin/env python3
"""One offline build/check command. Never installs or launches a real game."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
from build import build, sources
from layout import HERE, default_archive, repos


def run(*argv, **kwargs):
    subprocess.run(list(map(str, argv)), check=True, timeout=90, **kwargs)


def main():
    output = HERE / "build"
    managed = repos() / "cultist/managed"
    plugin = build(managed, default_archive(), output)
    with tempfile.TemporaryDirectory(prefix="cultist-check-") as directory:
        work = Path(directory)
        probe = work / "RegistryProbe.exe"
        run("mcs", "-sdk:4.8", "-langversion:7", "-warnaserror", "-out:" + str(probe), HERE / "tests/RegistryProbe.cs")
        run("mono", probe, managed, output / "loader/BepInEx/core", plugin)
        interface_probe = work / "InterfaceProbe.exe"
        run("mcs", "-sdk:4.8", "-langversion:7", "-warnaserror", "-out:" + str(interface_probe),
            *sources(), HERE / "tests/HostStubs.cs", HERE / "tests/InterfaceProbe.cs")
        run("mono", interface_probe)
        legacy_probe = work / "LegacyProbe.exe"
        run("mcs", "-sdk:4.8", "-langversion:7", "-warnaserror", "-out:" + str(legacy_probe),
            *sources(), HERE / "tests/HostStubs.cs", HERE / "tests/LegacyHost.cs", HERE / "tests/LegacyProbe.cs")
        run("mono", legacy_probe)
        driver = work / "Driver.exe"
        run("mcs", "-sdk:4.8", "-langversion:7", "-warnaserror", "-out:" + str(driver),
            *sources(), HERE / "tests/HostStubs.cs", HERE / "tests/MenuHost.cs",
            HERE / "tests/SituationProbe.cs", HERE / "tests/EventProbe.cs", HERE / "tests/SettingsHost.cs",
            HERE / "tests/InterfaceHost.cs", HERE / "tests/EndingHost.cs", HERE / "tests/LegacyHost.cs", HERE / "tests/Driver.cs")
        run("mono", driver, "situation")
        run("mono", driver, "event")
        run("mono", driver, "test")
        run(sys.executable, "-B", HERE / "tests/situation_maps.py", cwd=HERE.parents[1])
        run(sys.executable, "-B", HERE / "tests/event_maps.py", cwd=HERE.parents[1])
        run(sys.executable, "-B", HERE / "tests/legacy_maps.py", cwd=HERE.parents[1])
        settings = work / "SettingsDriver.exe"
        run("mcs", "-sdk:4.8", "-langversion:7", "-warnaserror", "-out:" + str(settings),
            *sources(), HERE / "tests/HostStubs.cs", HERE / "tests/SettingsHost.cs", HERE / "tests/SettingsDriver.cs")
        run("mono", settings)
        run(sys.executable, "-B", HERE / "tests/integration.py", driver)
        run(sys.executable, "-B", "-m", "unittest", "tests.test_cultist_tools", cwd=HERE.parents[1],
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    print("PASS: Cultist offline build, metadata, behavior, private runtime and operational tests")


if __name__ == "__main__":
    main()
