#!/usr/bin/env python3
"""Exact production-byte parity with the immutable pre-extraction git baseline.

Neither run opens sockets. Artifacts are retained under the printed /tmp path.
The identical driver runs each production implementation over a scripted sender.
"""
import os
import json
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
BASELINE = "deabbfbabd887403cc7bc85a8c693f173446050e"


def run(args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, timeout=120, **kwargs)


def historical(path):
    # Resolve the flat mod's source symlinks at the pinned baseline, not at HEAD.
    raw = subprocess.check_output(["git", "show", f"{BASELINE}:{path}"], cwd=ROOT)
    if raw.startswith(b"../") and b"\n" not in raw:
        path = Path(os.path.normpath(Path(path).parent / raw.decode()))
        return historical(path)
    return raw


def main():
    work = Path(tempfile.mkdtemp(prefix="blazon-source-parity-"))
    print(f"Parity artifacts: {work}", flush=True)
    project_path = Path("tools/qud/test/codec/CodecAdapterTest.csproj")
    current_project = ET.parse(ROOT / project_path)
    current = [ROOT / project_path.parent / node.attrib["Include"]
               for node in current_project.findall(".//Compile")
               if node.attrib["Include"] != "CodecAdapterTest.cs"]
    implementations = {"current": current}
    commit = subprocess.run(["git", "rev-parse", "--verify", "--quiet", BASELINE + "^{commit}"],
                            cwd=ROOT, env=dict(os.environ, LC_ALL="C"), stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, timeout=30)
    if commit.returncode == 1 or (commit.returncode == 128 and
                                  commit.stderr.startswith(b"fatal: not a git repository (")):
        print(f"SKIP historical byte comparison: commit {BASELINE} is absent", flush=True)
    else:
        commit.check_returncode()
        old = work / "baseline"
        old.mkdir()
        baseline = []
        for node in ET.fromstring(historical(project_path)).findall(".//Compile"):
            include = node.attrib["Include"]
            if include != "CodecAdapterTest.cs":
                path = Path(os.path.normpath(project_path.parent / include))
                target = old / path.name
                target.write_bytes(historical(path))
                baseline.append(target)
        implementations["baseline"] = baseline

    for name, sources in implementations.items():
        exe = work / (name + ".exe")
        run(["mcs", "-sdk:4.8", "-langversion:7", "-out:" + str(exe)] +
            (["-define:PRODUCTION_SESSION"] if name == "current" else []) + [HERE / "Parity.cs"] + sources)
        with (work / (name + ".txt")).open("w") as output:
            run(["mono", exe], stdout=output)
    dotnet = os.environ.get("DOTNET", "dotnet")
    for name, sources in implementations.items():
        project_dir = work / (name + "-net8")
        project_dir.mkdir()
        project = ET.Element("Project", Sdk="Microsoft.NET.Sdk")
        props = ET.SubElement(project, "PropertyGroup")
        for key, value in {"TargetFramework": "net8.0", "LangVersion": "7.0", "OutputType": "Exe",
                           "EnableDefaultCompileItems": "false", "AssemblyName": "Parity", "UseAppHost": "false",
                           "DefineConstants": "PRODUCTION_SESSION" if name == "current" else "BASELINE"}.items():
            ET.SubElement(props, key).text = value
        items = ET.SubElement(project, "ItemGroup")
        for source in [HERE / "Parity.cs", *sources]:
            ET.SubElement(items, "Compile", Include=str(source))
        project_path = project_dir / "Parity.csproj"
        ET.ElementTree(project).write(project_path)
        env = dict(os.environ, DOTNET_CLI_HOME=str(work / "dotnet-home"), DOTNET_NOLOGO="1", DOTNET_CLI_TELEMETRY_OPTOUT="1")
        run([dotnet, "build", project_path, "--configfile", ROOT / "tests/unix-datagram/NuGet.Config", "-v:q"], env=env)
        with (work / (name + "-net8.txt")).open("w") as output:
            run([dotnet, project_dir / "bin/Debug/net8.0/Parity.dll"], stdout=output, env=env)
    before = (work / "current.txt").read_bytes()
    comparisons = ["current-net8"]
    if "baseline" in implementations:
        comparisons.extend(["baseline", "baseline-net8"])
    for name in comparisons:
        after = (work / (name + ".txt")).read_bytes()
        if before != after:
            with (work / (name + ".diff")).open("w") as output:
                subprocess.run(["diff", "-u", work / "current.txt", work / (name + ".txt")], stdout=output, timeout=10)
            raise AssertionError(f"byte mismatch: {work / (name + '.diff')}")
    kinds = {op["collection"]["kind"] for line in before.splitlines() if line.startswith(b"Accepted\t")
             for op in json.loads(line.split(b"\t", 1)[1]).get("operations", []) if op["op"] == "replace"}
    assert len(kinds) == 39, kinds  # 37 slots: world-generation has two collections; points changes kind.
    builds = " and ".join(implementations)
    print(f"PASS: {len(before.splitlines())} identical {builds} lines on Mono and .NET 8, covering all 37 replay groups (39 collection kinds).", flush=True)
    run([os.environ.get("PYTHON", "python3"), "-B", HERE / "verify_startup.py", work / "current.txt"])
    return work


if __name__ == "__main__":
    main()
