#!/usr/bin/env python3
"""Offline C# 7 compilation from the project manifest, using actual host refs."""
import argparse
import glob
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET
from layout import HERE, default_archive, loader_payload, repos


def sources():
    project = ET.parse(HERE / "Blazon.Cultist.csproj")
    result = []
    for entry in project.findall(".//Compile"):
        matches = sorted(glob.glob(str(HERE / entry.attrib["Include"])))
        if not matches:
            raise ValueError("Missing source: " + entry.attrib["Include"])
        result.extend(str(Path(path).resolve()) for path in matches)
    return result


def build(managed, archive, output):
    output = Path(output).resolve()
    payload = loader_payload(archive)
    loader = output / "loader"
    project = ET.parse(HERE / "Blazon.Cultist.csproj")
    refs = [entry.text.replace("$(ManagedDir)", str(managed)).replace(
        "$(LoaderDir)", str(loader / "BepInEx/core")) for entry in project.findall(".//HintPath")]
    for ref in refs:
        if not Path(ref).is_relative_to(loader) and not Path(ref).is_file():
            raise FileNotFoundError(ref)
    for name, data in payload.items():
        path = loader / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    command = ["mcs", "-target:library", "-langversion:7", "-warnaserror", "-nostdlib",
               "-out:" + str(output / "Blazon.Cultist.dll"), *["-r:" + ref for ref in refs], *sources()]
    (output / "compile-command.json").write_text(json.dumps(command, indent=2) + "\n")
    subprocess.run(command, check=True, timeout=60)
    print("PASS: actual-reference build: " + str(output / "Blazon.Cultist.dll"))
    return output / "Blazon.Cultist.dll"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--managed", type=Path, default=repos() / "cultist/managed")
    parser.add_argument("--archive", type=Path, default=default_archive())
    parser.add_argument("--output", type=Path, default=HERE / "build")
    args = parser.parse_args()
    build(args.managed.resolve(), args.archive, args.output)
