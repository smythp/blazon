"""Check compiled sources against the source-inclusion manifest.

Compares the library-source Compile items of the net48 library project and
the net8 source-inclusion harness project against `libraries/codec/sources.txt`:
normalized paths, exact file membership, and SHA-256 content equality of the
file each Compile item resolves to versus the canonical file. Harness-only
files are an explicit allowlist. Missing, duplicate, stale (hash differs) or
extra library files fail.

    python3 -B libraries/codec/tests/verify-source-inclusion.py [--staged DIR]

--staged DIR additionally verifies a flat staged copy of the sources (a game's
compile glob) against the same manifest.
"""
import hashlib
import os
import posixpath
import json
import subprocess
import tempfile
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CODEC = os.path.abspath(os.path.join(HERE, ".."))
MANIFEST = os.path.join(CODEC, "sources.txt")
PROJECTS = {
    os.path.join(CODEC, "Blazon.Source.Codec.csproj"): set(),
    os.path.join(HERE, "harness", "Conformance.Net8.csproj"): {"Conformance.cs"},
}


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def read_manifest():
    with open(MANIFEST, "r", encoding="ascii") as fh:
        entries = [line.strip() for line in fh if line.strip()]
    if entries != sorted(entries):
        raise SystemExit("manifest not sorted")
    if len(set(entries)) != len(entries):
        raise SystemExit("manifest has duplicate entries")
    if not entries:
        raise SystemExit("manifest is empty")
    for e in entries:
        if not e.startswith("src/") or not e.endswith(".cs"):
            raise SystemExit("manifest entry outside src/: %s" % e)
        if not os.path.exists(os.path.join(CODEC, e)):
            raise SystemExit("manifest names a missing canonical file: %s" % e)
    on_disk = sorted("src/" + f for f in os.listdir(os.path.join(CODEC, "src")) if f.endswith(".cs"))
    if on_disk != entries:
        raise SystemExit("manifest %s != canonical src/ listing %s" % (entries, on_disk))
    return {e: sha256(os.path.join(CODEC, e)) for e in entries}


def compile_items(project):
    # Match both SDK builds' Release configuration. Evaluation only: no
    # restore or package sources, fresh per-project outputs.
    with tempfile.TemporaryDirectory(prefix="codec-evaluate.") as work:
        env = dict(os.environ, DOTNET_CLI_HOME=work, NUGET_PACKAGES=work + "/packages",
                   DOTNET_SKIP_FIRST_TIME_EXPERIENCE="1", DOTNET_NOLOGO="1",
                   DOTNET_CLI_TELEMETRY_OPTOUT="1", MSBUILDDISABLENODEREUSE="1")
        command = ["timeout", "-k", "5s", "60s", "dotnet", "msbuild", project,
                   "-nologo", "-v:q", "-p:Configuration=Release", "-getItem:Compile",
                   "-p:CodecReferenceDirectory=" + os.environ.get("CODEC_REFERENCE_DIR", "/usr/lib/mono/4.8-api"),
                   "-p:BaseIntermediateOutputPath=" + work + "/obj/",
                   "-p:MSBuildProjectExtensionsPath=" + work + "/obj/"]
        result = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=70)
        if result.returncode:
            raise SystemExit("evaluation failed exit=%d: %s" % (result.returncode, result.stdout.decode()))
        data = result.stdout.decode()
        return json.loads(data[data.index("{"):])["Items"]["Compile"]


def check_project(project, allow, canonical):
    problems = []
    seen = {}
    harness_seen = set()
    for item in compile_items(project):
        include = item["FullPath"]
        rel = posixpath.normpath(os.path.relpath(include, os.path.dirname(project)).replace("\\", "/"))
        if rel in allow:
            if rel in harness_seen or not os.path.isfile(include):
                problems.append("duplicate/missing harness input " + rel)
            harness_seen.add(rel)
            continue
        resolved = os.path.realpath(include)
        link = item.get("Link", "").replace("\\", "/")
        if link and posixpath.normpath(link) not in canonical:
            problems.append("unexpected Link metadata: " + link)
        try:
            rel_codec = posixpath.normpath(os.path.relpath(resolved, CODEC).replace("\\", "/"))
        except ValueError:
            rel_codec = resolved
        if rel_codec in seen:
            problems.append("duplicate Compile item %s" % rel_codec)
            continue
        seen[rel_codec] = resolved
        if rel_codec not in canonical:
            problems.append("extra library file not in manifest: %s" % rel_codec)
            continue
        if not os.path.exists(resolved):
            problems.append("Compile item resolves to a missing file: %s" % resolved)
            continue
        if sha256(resolved) != canonical[rel_codec]:
            problems.append("stale content for %s" % rel_codec)
    for name in canonical:
        if name not in seen:
            problems.append("manifest file missing from project: %s" % name)
    if harness_seen != allow:
        problems.append("harness input inventory differs")
    return problems


def check_staged(directory, canonical):
    problems = []
    files = sorted(f for f in os.listdir(directory) if f.endswith(".cs"))
    expected = sorted(posixpath.basename(n) for n in canonical)
    if files != expected:
        problems.append("staged set %s != manifest basenames %s" % (files, expected))
    for name, digest in canonical.items():
        staged = os.path.join(directory, posixpath.basename(name))
        if os.path.exists(staged) and sha256(staged) != digest:
            problems.append("staged %s hash differs from canonical" % name)
    return problems


def main(argv):
    canonical = read_manifest()
    problems = []
    for project, allow in PROJECTS.items():
        if not os.path.exists(project):
            problems.append("project missing: %s" % project)
            continue
        problems.extend("%s: %s" % (os.path.relpath(project, CODEC), p) for p in check_project(project, allow, canonical))
    if len(argv) == 3 and argv[1] == "--staged":
        problems.extend("staged: %s" % p for p in check_staged(argv[2], canonical))
    elif len(argv) != 1:
        raise SystemExit("usage: verify-source-inclusion.py [--staged DIR]")
    if problems:
        for p in problems:
            print("source-inclusion check failed: " + p)
        return 1
    print("source-inclusion check ok: %d canonical files, %d projects" % (len(canonical), len(PROJECTS)))
    for name, digest in sorted(canonical.items()):
        print("  %s %s" % (digest, name))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
