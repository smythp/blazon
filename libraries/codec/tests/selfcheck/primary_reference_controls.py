"""Run the strict mutation proof with alternate references; reject invalid setup.

This is a real compiler/execution check, not a mocked command-construction test.
"""
import importlib.util
import os
from pathlib import Path
import shlex
import subprocess
import sys

TESTS = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("mutations", TESTS / "run-primary-mutations.py")
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


def main():
    work = Path(sys.argv[1]).resolve()
    work.mkdir(parents=True)  # preserve previous evidence; require a fresh path
    refs = Path(os.environ.get("CODEC_REFERENCE_DIR", "/usr/lib/mono/4.8-api")).resolve()
    alternate = work / "alternate-refs"
    alternate.mkdir()
    for name in ("mscorlib.dll", "System.dll", "System.Core.dll"):
        (alternate / name).symlink_to(refs / name)

    def execute(name, reference_dir):
        command = [sys.executable, "-B", str(TESTS / "run-primary-mutations.py"), str(work / name)]
        result = subprocess.run(command, env=dict(os.environ, CODEC_REFERENCE_DIR=str(reference_dir),
                                PYTHONDONTWRITEBYTECODE="1"), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, timeout=600)
        (work / (name + ".log")).write_text("CODEC_REFERENCE_DIR=" + str(reference_dir)
            + "\n$ " + shlex.join(command) + "\n" + result.stdout + "\nexit: %d\n" % result.returncode)
        return result

    result = execute("alternate-proof", alternate)
    assert result.returncode == 0, result.stdout
    proof = work / "alternate-proof"
    logs = [proof / "001-compile-baseline.log", proof / "002-compile-harness.log"]
    logs += [proof / ("%02d-%s" % (i, mutation.name)) / "compile.log"
             for i, mutation in enumerate(driver.MUTATIONS, 1)]
    for log in logs:
        text = log.read_text()
        arguments = shlex.split(text.splitlines()[0][2:])
        expected = ["-r:" + str(alternate / "mscorlib.dll")]
        if log.name == "002-compile-harness.log":
            expected += ["-r:" + str(alternate / "System.dll"), "-r:" + str(alternate / "System.Core.dll"),
                         "-r:" + str(proof / "baseline/Blazon.Source.Codec.dll")]
        assert [a for a in arguments if a.startswith("-r:")] == expected, log
        assert text.endswith("exit: 0\n"), log
    print("alternate references: actual compiler argument sets verified=%d" % len(logs), flush=True)
    for name, invalid in (("missing-reference", work / "missing"), ("empty-reference", work / "empty")):
        if name == "empty-reference":
            invalid.mkdir()
        result = execute(name, invalid)
        assert result.returncode == 2 and "SETUP FAILURE:" in result.stdout, result.stdout
        assert "KILLED " not in result.stdout and not (work / name / "summary.txt").exists()
        assert not list((work / name).rglob("compile.log"))
        print(name + ": setup exit=2, no kills", flush=True)
    print("primary reference controls passed=3; strict mutation proof killed=%d" % len(driver.MUTATIONS))


if __name__ == "__main__":
    main()
