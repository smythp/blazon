"""Check files in the working tree for workstation and contact details."""

import ipaddress
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
OPENENROTH_PATCHES = Path("patches/openenroth")
HOME_PATH = re.compile(r"/home/[a-zA-Z0-9_.-]+/")
EMAIL_LOCAL = r"[\w.!#$%&'*+/=?^`{|}~-]"
EMAIL = re.compile(rf"(?<!{EMAIL_LOCAL}){EMAIL_LOCAL}+@[\w-]+(?:\.[\w-]+)*\.[a-zA-Z]{{2,}}\b")
IPV4 = re.compile(r"(?<![\w.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?!\w|\.[0-9])")


def private_ipv4(line):
    for candidate in IPV4.finditer(line):
        try:
            first, second, _, _ = ipaddress.IPv4Address(candidate.group()).packed
        except ipaddress.AddressValueError:
            continue
        if first == 10 or (first == 172 and 16 <= second <= 31) or (first, second) == (192, 168):
            return True
    return False


def extra_patterns(root):
    config = root / ".hygiene-patterns"
    try:
        lines = config.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    patterns = []
    for number, line in enumerate(lines, 1):
        if line.strip():
            try:
                patterns.append((number, re.compile(line)))
            except re.error as error:
                raise ValueError(f"{config.name}:{number}: invalid regular expression: {error.msg}") from error
    return patterns


def text_findings(line, patterns, *, patch_author=False):
    if HOME_PATH.search(line):
        yield "home path"
    if not patch_author and any(
        match.group().lower() != "noreply@github.com"
        and match.group().rsplit("@", 1)[1].lower() != "users.noreply.github.com"
        for match in EMAIL.finditer(line)
    ):
        yield "email address"
    if private_ipv4(line):
        yield "private IPv4 address"
    for pattern_line, pattern in patterns:
        if pattern.search(line):
            yield f".hygiene-patterns line {pattern_line}"


def working_tree_findings(root):
    patterns = extra_patterns(root)
    paths = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z",
         "--", ".", ":(exclude)research", ":(exclude)library"],
        cwd=root,
    )
    failures = []
    for raw_path in paths.split(b"\0"):
        if not raw_path:
            continue
        path = Path(os.fsdecode(raw_path))
        file = root / path
        try:
            # Git publishes a symlink's target path, even if the link is dangling.
            if file.is_symlink():
                data = os.fsencode(os.readlink(file))
            elif file.is_file():
                data = file.read_bytes()
            else:
                continue
        except FileNotFoundError:
            continue  # The file was removed after Git listed it.
        failures.extend(f"{str(path)!r} (path): {finding}" for finding in text_findings(str(path), patterns))
        git_patch = (path.parent == OPENENROTH_PATCHES and path.suffix == ".patch"
                     and data.startswith(b"From "))
        for number, raw_line in enumerate(data.split(b"\n"), 1):
            line = raw_line.decode("utf-8", errors="replace")
            patch_author = git_patch and number == 2 and line.startswith("From: ")
            failures.extend(
                f"{path}:{number}: {finding}"
                for finding in text_findings(line, patterns, patch_author=patch_author)
            )
    return failures


class PublicHygieneTest(unittest.TestCase):
    def test_working_tree_files(self):
        checkout = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"], cwd=ROOT,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
        )
        if checkout.returncode != 0 or checkout.stdout != b"true\n":
            self.skipTest("Public hygiene scan requires a Git work tree")
        failures = working_tree_findings(ROOT)
        if failures:
            self.fail("\n" + "\n".join(failures))

    def test_deleted_tracked_and_new_untracked_files(self):
        # Keep fixture Git commands independent of the caller's index and ignore rules.
        git_env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, git_env, clear=True):
            root = Path(directory)
            subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
            home_path = Path("/home") / "sample" / "file"
            tracked = root / "tracked.txt"
            tracked.write_text(f"{home_path}\n")
            subprocess.run(["git", "add", "--", tracked.name], cwd=root, check=True)
            self.assertEqual(working_tree_findings(root), ["tracked.txt:1: home path"])

            tracked.unlink()
            self.assertEqual(working_tree_findings(root), [])

            (root / "new.txt").write_text(f"first line\n{home_path}\n")
            self.assertEqual(working_tree_findings(root), ["new.txt:2: home path"])

    def test_checks_filenames_and_private_patterns_in_patch_headers(self):
        git_env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, git_env, clear=True):
            root = Path(directory)
            subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
            (root / ".gitignore").write_text("/.hygiene-patterns\n")
            (root / ".hygiene-patterns").write_text("sample-workstation|employer[.]example\n")
            paths = {
                Path("docs") / "home" / "sample" / "file": "home path",
                Path("user@" + "example.com"): "email address",
                Path("10." + "8.0.1"): "private IPv4 address",
                Path("sample-workstation") / "notes": ".hygiene-patterns line 1",
            }
            for path in paths:
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
            subprocess.run(["git", "add", "--", "docs"], cwd=root, check=True)
            patch_file = root / OPENENROTH_PATCHES / "author.patch"
            patch_file.parent.mkdir(parents=True)
            patch_file.write_text("From abcdef Mon Sep 17 00:00:00 2001\nFrom: Example <user@" + "employer.example>\n")
            self.assertCountEqual(working_tree_findings(root), [
                *(f"{str(path)!r} (path): {finding}" for path, finding in paths.items()),
                f"{OPENENROTH_PATCHES}/author.patch:2: .hygiene-patterns line 1",
            ])
