"""Bounded accounting controls; synthetic children, never new codec semantics.

The real compile/execution proof is run-primary-mutations.py. These fixtures
exercise its shared baseline/mutant parser and main's accounting boundary.
Every fixture and the decision it produced are retained in a fresh workdir.
"""
import contextlib
import importlib.util
import io
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch

TESTS = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("primary_mutations", TESTS / "run-primary-mutations.py")
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


def fixture(directory, rows, mode, damage=None):
    """Write harness-shaped evidence; alter exactly the named accounting fact."""
    directory.mkdir()
    path = directory / "results.tsv"
    rows = dict(rows)
    keys = list(rows)
    if damage == "missing-target":
        rows.pop(keys[0])
    elif damage == "missing-unrelated":
        rows.pop(keys[-1])
    elif damage == "wrong-culture":
        rows[keys[0][0], "wrong-culture"] = rows.pop(keys[0])
    elif damage == "missing-culture":
        rows = {key: value for key, value in rows.items() if key[1] != "tr-TR"}
    elif damage == "extra-id":
        rows["unknown-case", "invariant"] = rows[keys[0]]
    elif damage == "bad-kind":
        rows[keys[0]] = ("mutation-injected", "unexpected", "unrelated probe failure")
    elif damage == "bad-verdict":
        rows[keys[0]] = ("unexpected", "unexpected System.InvalidOperationException", "unrelated probe failure")
    elif damage == "unrelated-exception":
        rows[keys[0]] = ("unexpected", "unexpected", "System.InvalidOperationException: unrelated probe failure")
    elif damage == "collateral-exception":
        rows[keys[-1]] = ("unexpected", "unexpected", "System.InvalidOperationException: unrelated probe failure")
    elif damage == "false-pass":
        rows[keys[0]] = ("ok", "pass", driver.byte_detail(b"wrong"))
    elif damage == "false-builtin-pass":
        key = next(k for k in rows if k[0].startswith("builtin-"))
        rows[key] = ("ok", "pass", driver.byte_detail(b"wrong"))
    elif damage == "wrong-detail":
        kind, verdict, detail = rows[keys[0]]
        # Keep the field valid: prove semantic matching, not just row parsing.
        if kind == "ok":
            detail = driver.byte_detail(b"unrelated")
        elif kind == "error":
            detail = "codec.unrelated " + detail.split(" ", 1)[1]
        else:
            detail += " unrelated"
        rows[keys[0]] = (kind, verdict, detail)
    passed = sum(v[1] == "pass" for v in rows.values())
    unexpected = sum(v[1] == "unexpected" for v in rows.values())
    failed = len(rows) - passed - unexpected
    summary = "summary cases=%d passed=%d failed=%d unexpected=%d\n" % (len(rows), passed, failed, unexpected)
    status = 1 if failed + unexpected else 0
    header = "# mode=%s runtime=mono clr=4.0.30319.42000\n" % mode
    body = ["\t".join(key + value) + "\n" for key, value in rows.items()]
    if damage == "duplicate-row":
        body.append(body[0])
    elif damage == "short-row":
        body[0] = "\t".join(body[0].split("\t")[:3]) + "\n"
    if damage == "wrong-mode":
        header = header.replace(mode, "wrong-mode")
    elif damage == "wrong-runtime":
        header = header.replace("runtime=mono", "runtime=dotnet")
    elif damage == "missing-header":
        header = ""
    elif damage == "duplicate-header":
        header += header
    output = header + "".join(body)
    if damage == "empty":
        output = ""
    elif damage == "header-only":
        output = header
    elif damage == "root-reproducer":
        output = keys[0][0] + "\tinvariant\tmutation-injected\tunexpected System.InvalidOperationException\tunrelated probe failure\n"
        status, summary = 99, "deliberate incomplete-child control\n"
    if damage == "missing-summary":
        summary = ""
    elif damage == "duplicate-summary":
        summary += summary
    elif damage == "wrong-summary":
        summary = "summary cases=0 passed=0 failed=0 unexpected=0\n"
    elif damage and damage.startswith("exit-"):
        status = int(damage[5:])
    if damage != "missing-file":
        path.write_text(output, encoding="utf-8")
    (directory / "child.log").write_text(summary + "exit: %d\n" % status, encoding="utf-8")
    return path, subprocess.CompletedProcess(["synthetic-child", damage or "valid"], status, summary)


def main():
    work = Path(sys.argv[1]).resolve()
    work.mkdir(parents=True)  # fresh evidence only
    literal = work / "literal.vec"
    generated = driver.run([sys.executable, "-B", str(TESTS / "vectors" / "emit_vectors.py"), "literal", str(literal)],
                           TESTS, work / "emit.log")
    assert generated.returncode == 0
    selected = work / "selected.vec"
    driver.select_vectors(literal, selected)
    expected = driver.read_expectations(selected, TESTS / "builtin-inventory.txt")
    # This selected inventory currently has only byte-literal/error expectations.
    assert all(kind in ("ok", "error") for kind, _ in expected.values())
    assert set(driver.KILL_EXPECTATIONS) == {m.name for m in driver.MUTATIONS}
    first = driver.MUTATIONS[0]
    # Put the discriminator first so damages below address it, not another row.
    ids = [first.target] + sorted(set(expected) - {first.target})
    baseline = {(cid, c): (expected[cid][0], "pass", expected[cid][1])
                for cid in ids for c in ("invariant", "tr-TR")}
    mutant = dict(baseline)
    for c in ("invariant", "tr-TR"):
        mutant[first.target, c] = driver.KILL_EXPECTATIONS[first.name]
    two_culture = driver.Mutation(first.name, first.target, first.edits, "invariant,tr-TR")
    count = 0

    def check(name, rows, mutation=None, damage=None, accept=False):
        nonlocal count
        mode = "mutation-" + mutation.name if mutation else "mutation-baseline"
        directory = work / name
        path, child = fixture(directory, rows, mode, damage)
        try:
            if mutation:
                driver.validate_mutant(path, child, mutation, expected)
            else:
                driver.validate_baseline(path, child, "invariant,tr-TR", expected)
        except (ValueError, OSError) as error:
            outcome = "rejected: " + str(error)
            accepted = False
        else:
            outcome, accepted = "accepted", True
        (directory / "decision.txt").write_text(outcome + "\n", encoding="utf-8")
        assert accepted == accept, name + ": " + outcome
        count += 1
        print("ok " + name, flush=True)

    check("complete-baseline", baseline, accept=True)
    check("complete-two-culture-kill", mutant, two_culture, accept=True)
    shared = ("missing-file", "empty", "header-only", "missing-header", "duplicate-header",
              "wrong-mode", "wrong-runtime", "missing-target", "missing-unrelated", "missing-culture",
              "wrong-culture", "extra-id", "duplicate-row", "short-row", "bad-kind", "bad-verdict",
              "missing-summary", "duplicate-summary", "wrong-summary", "exit-99", "exit--9", "exit-124",
              "unrelated-exception", "collateral-exception", "false-pass", "false-builtin-pass")
    for damage in shared:
        check("baseline-" + damage, baseline, damage=damage)
        check("mutant-" + damage, mutant, two_culture, damage)
    check("baseline-nonpass-with-normal-exit-one", mutant)
    check("baseline-wrong-exit-one", baseline, damage="exit-1")
    check("mutant-wrong-exit-zero", mutant, two_culture, "exit-0")
    check("root-reproducer", mutant, two_culture, "root-reproducer")
    check("surviving-target", baseline, two_culture)
    one_survivor = dict(mutant)
    one_survivor[first.target, "tr-TR"] = baseline[first.target, "tr-TR"]
    check("target-survives-in-second-culture", one_survivor, two_culture)

    # Every named discriminator accepts its intended result and refuses an
    # altered detail, including exact intentional-exception types/messages.
    for mutation in driver.MUTATIONS:
        rows = {(cid, "invariant"): (kind, "pass", detail) for cid, (kind, detail) in expected.items()}
        rows = {(mutation.target, "invariant"): driver.KILL_EXPECTATIONS[mutation.name], **{
            key: value for key, value in rows.items() if key[0] != mutation.target}}
        check("kill-" + mutation.name, rows, mutation, accept=True)
        check("wrong-detail-" + mutation.name, rows, mutation, "wrong-detail")

    # The permanent ExpectError helper's non-throw sentinel and the concurrent
    # built-in's deliberate malformed text also occur outside named targets.
    by_name = {m.name: m for m in driver.MUTATIONS}
    for name, cid in (("skip_duplicate_detection", "builtin-failure-leaves-previous-value-usable"),
                      ("remove_depth_limit", "builtin-deep-iterative-64-ok-65-refused-repeatedly"),
                      ("depth_limit_off_by_one", "builtin-deep-iterative-64-ok-65-refused-repeatedly")):
        mutation = by_name[name]
        rows = {(cid, "invariant"): (kind, "pass", detail) for cid, (kind, detail) in expected.items()}
        rows[mutation.target, "invariant"] = driver.KILL_EXPECTATIONS[name]
        rows[cid, "invariant"] = ("error", "fail", "none - - - - - ")
        check("nonthrow-sentinel-" + name, rows, mutation, accept=True)
    rows["null-root", "invariant"] = ("error", "fail", "none - - - - - ")
    check("nonthrow-sentinel-on-literal-refused", rows, mutation)
    mutation = by_name["surrogate_preserved_fallback_leak"]
    rows = {(cid, "invariant"): (kind, "pass", detail) for cid, (kind, detail) in expected.items()}
    rows[mutation.target, "invariant"] = driver.KILL_EXPECTATIONS[mutation.name]
    rows["builtin-concurrent-encode-identical", "invariant"] = driver.unexpected(driver.FALLBACK)
    check("intentional-concurrent-fallback", rows, mutation, accept=True)
    rows["builtin-concurrent-encode-identical", "invariant"] = driver.unexpected(driver.FALLBACK.replace("index 2", "index 3"))
    check("unrelated-concurrent-fallback-refused", rows, mutation)

    # Test main's use of the validator too. No compiler/CLR is invoked here;
    # the original coordinator probe separately uses real baseline/builds.
    for boundary, damage, wanted in (("mutant", "root-reproducer", 1), ("baseline", "missing-unrelated", 1),
                                    ("baseline", "false-pass", 1), ("mutant", "unrelated-exception", 1),
                                    ("mutant", "exit-99", 1), ("mutant", None, 0)):
        directory = work / ("main-" + boundary + "-" + str(damage))
        directory.mkdir()
        driver_work = directory / "driver"
        small_expected = {cid: value for cid, value in expected.items() if cid == first.target or cid.startswith("builtin-")}
        def child(command, cwd, log_path, timeout=driver.MAX_SECONDS):
            if "literal" in command:
                shutil.copy2(literal, command[-1])
            elif "--mode" in command:
                mode = command[command.index("--mode") + 1]
                is_baseline = mode == "mutation-baseline"
                cultures = command[command.index("--cultures") + 1].split(",")
                rows = {(cid, c): (kind, "pass", detail) for cid, (kind, detail) in small_expected.items() for c in cultures}
                if not is_baseline:
                    rows[first.target, "invariant"] = driver.KILL_EXPECTATIONS[first.name]
                bad = damage if (boundary == "baseline") == is_baseline else None
                path, result = fixture(directory / mode, rows, mode, bad)
                if path.exists():
                    shutil.copy2(path, command[command.index("--results") + 1])
                log_path.write_text("synthetic child\n" + result.stdout + "exit: %d\n" % result.returncode)
                return result
            else:
                output = next(arg[5:] for arg in command if arg.startswith("-out:"))
                Path(output).write_bytes(b"synthetic build; never executed")
            log_path.write_text("synthetic emitter/build: exit 0\n")
            return subprocess.CompletedProcess(command, 0, "")
        captured = io.StringIO()
        with patch.object(driver, "run", child), patch.object(driver, "MUTATIONS", [first]), \
                patch.object(driver, "SELECTED_IDS", [first.target]), \
                patch.object(sys, "argv", [str(TESTS / "run-primary-mutations.py"), str(driver_work)]), \
                contextlib.redirect_stdout(captured):
            try:
                status = driver.main()
            except SystemExit as error:
                status = error.code if isinstance(error.code, int) else 1
                print(error)
        (directory / "main.log").write_text(captured.getvalue() + "exit: %d\n" % status)
        assert status == wanted, directory.name + ": " + captured.getvalue()
        if wanted:
            assert "KILLED " not in captured.getvalue()
        count += 1
        print("ok " + directory.name, flush=True)
    # Exercise the real bounded subprocess helper's timeout path, retaining the
    # partial output. This is a sleeping test child, not a codec stress run.
    timeout_log = work / "bounded-child-timeout.log"
    try:
        driver.run([sys.executable, "-c", "import time; print('before timeout', flush=True); time.sleep(10)"],
                   work, timeout_log, timeout=1)
    except subprocess.TimeoutExpired:
        output = timeout_log.read_text()
        assert "before timeout" in output and "no completed child status" in output
    else:
        raise AssertionError("bounded child unexpectedly completed")
    count += 1
    print("ok bounded-child-timeout")
    print("primary mutation accounting controls passed=%d" % count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
