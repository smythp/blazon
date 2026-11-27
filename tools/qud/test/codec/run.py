#!/usr/bin/env python3
"""Build and run the focused Qud codec adapter harness under Mono and .NET 8.

All outputs live in one private temporary directory. The source inventory is
read from CodecAdapterTest.csproj, so the two runtimes compile the same files.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
PROJECT = HERE / "CodecAdapterTest.csproj"


def run(command, *, cwd=None, env=None):
    result = subprocess.run(
        [str(part) for part in command], cwd=cwd or ROOT, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        timeout=240,
    )
    if result.returncode:
        raise SystemExit(
            "command failed (%d): %s\n%s"
            % (result.returncode, " ".join(str(part) for part in command), result.stdout)
        )
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")


def sources():
    tree = ET.parse(PROJECT)
    result = []
    for item in tree.findall(".//Compile"):
        include = item.get("Include")
        if include:
            # Keep the mod symlink path as the compiler input, matching the
            # game and the explicit harness projects; abspath normalizes '..'
            # without resolving the final symlink.
            result.append(Path(os.path.abspath(HERE / include)))
    if not result or any(not path.is_file() for path in result):
        missing = [str(path) for path in result if not path.is_file()]
        raise SystemExit("codec harness source inventory missing: " + repr(missing))
    return result


def mono(work):
    work.mkdir(parents=True)
    compiler = shutil.which("mcs")
    runtime = shutil.which("mono")
    if not compiler or not runtime:
        raise SystemExit("Mono setup failure: mcs and mono are required")
    output = work / "BlazonQudCodecAdapterTest.exe"
    run([compiler, "-sdk:4.8", "-langversion:7.2", "-out:" + str(output)] + sources())
    run([runtime, output])


def net8(work):
    work.mkdir(parents=True)
    dotnet = shutil.which("dotnet")
    if not dotnet:
        raise SystemExit(".NET setup failure: dotnet is required")
    env = dict(os.environ)
    env.update({
        "DOTNET_CLI_HOME": str(work / "home"),
        "NUGET_PACKAGES": str(work / "packages"),
        "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "DOTNET_NOLOGO": "1",
        "DOTNET_MULTILEVEL_LOOKUP": "0",
        "DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE": "true",
    })
    output = work / "bin"
    intermediate = work / "obj"
    run([
        dotnet, "build", PROJECT, "-c", "Release",
        "--configfile", ROOT / "tests/unix-datagram/NuGet.Config",
        "-o", output,
        "-p:BaseIntermediateOutputPath=" + str(intermediate) + "/",
        "-p:RestoreIgnoreFailedSources=false",
    ], cwd=work, env=env)
    run([dotnet, output / "BlazonQudCodecAdapterTest.dll"], cwd=work, env=env)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", choices=("all", "mono", "net8"), default="all")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blazon-qud-codec-adapter-") as directory:
        work = Path(directory)
        if args.runtime in ("all", "mono"):
            mono(work / "mono")
        if args.runtime in ("all", "net8"):
            net8(work / "net8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
