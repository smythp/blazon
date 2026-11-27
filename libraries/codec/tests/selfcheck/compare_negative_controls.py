"""Negative controls for compare_runs.py: a removed comparison leg, a swallowed
exception, a skipped culture, an empty inventory, a shadow disagreement, an
inventory mismatch between hosts and a non-decodable payload must each FAIL
the comparison; the consistent set must pass. Runnable now.

    python3 -B compare_negative_controls.py WORKDIR
"""
import contextlib
import hashlib
import importlib.util
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
spec = importlib.util.spec_from_file_location("compare_runs", os.path.join(HERE, "..", "compare_runs.py"))
compare_runs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare_runs)

OK_NULL = "sha256=74234e98afe7498fb5daf1f36ac2d78acc339464f950703b8c019892f982b90b size=4"
ERR = "codec.depth_limit $ array 64 65 - Y29udGFpbmVyIGRlcHRoIDw9IDY0"


def write(path, header, rows):
    with open(path, "w") as fh:
        fh.write(header + "\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")


def run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            rc = compare_runs.main(["x"] + args)
        except SystemExit as e:
            rc = 1
            buf.write(str(e))
    return rc, buf.getvalue()


def main(argv):
    work = argv[1]
    sys.path.insert(0, os.path.dirname(HERE))
    cultures = "invariant,fr-FR"
    shadow = os.path.join(work, "cmp-shadow.tsv")
    write(shadow, "# mode=shadow", [("a", "invariant", "ok", "shadow", OK_NULL), ("b", "invariant", "error", "shadow", ERR)])

    def primary(name, rows):
        p = os.path.join(work, "cmp-" + name + ".tsv")
        write(p, "# mode=dll runtime=mono", rows)
        return p

    good_rows = [("a", "invariant", "ok", "pass", OK_NULL), ("b", "invariant", "error", "pass", ERR),
                 ("a", "fr-FR", "ok", "pass", OK_NULL), ("b", "fr-FR", "error", "pass", ERR),
                 ("builtin-x", "invariant", "ok", "pass", "sha256=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 size=0"),
                 ("builtin-x", "fr-FR", "ok", "pass", "sha256=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 size=0")]
    good = primary("good", good_rows)
    dump = os.path.join(work, "cmp-good.hex")
    open(dump, "w").write("a\t6e756c6c\n")
    checks, fired = 0, 0

    def expect(name, args, want, category=None, reason=None):
        nonlocal checks, fired
        rc, out = run(args)
        ok = (rc == 0) == want and (category is None or ("compare cause = " + category) in out)
        ok = ok and (reason is None or reason in out)
        checks += 1
        fired += ok
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else "\n" + out))

    builtins = os.path.join(work, "cmp-builtins.txt")
    open(builtins, "w").write("builtin-x\n")
    base = ["--builtins", builtins,"--shadow", shadow, "--cultures", cultures, "--min-cases", "2"]
    exact_absent = "PRIMARY_ABSENT Blazon.Source.Codec.Phase3AbsentException: Blazon.Source.Codec Phase 3 has not been implemented: JsonValue.Null"
    lookalike = "System.NotImplementedException: Blazon.Source.Codec Phase 3 has not been implemented: test lookalike"
    checks += 1
    classified = compare_runs.classify({("x", "invariant"): ("unexpected", "unexpected", exact_absent)})
    ok = classified["nie"] == 1 and classified["other"] == 0
    fired += ok
    print(("ok   " if ok else "FAIL ") + "exact origin-checked scaffold absence is classified separately")
    checks += 1
    classified = compare_runs.classify({("x", "invariant"): ("unexpected", "unexpected", lookalike)})
    ok = classified["nie"] == 0 and classified["other"] == 1
    fired += ok
    print(("ok   " if ok else "FAIL ") + "test-owned NotImplementedException lookalike is not primary absence")
    expect("consistent runs pass", base + ["--run", "m=" + good, "--run", "n=" + good, "--dump", "m=" + dump], True)
    expect("swallowed exception (ok where shadow errors) fails", base + ["--run", "m=" + primary("swallow", [r if r[0] != "b" else (r[0], r[1], "ok", "pass", OK_NULL) for r in good_rows])], False)
    expect("failed verdict fails", base + ["--run", "m=" + primary("verdict", [r if r[0] != "a" else (r[0], r[1], "ok", "fail bytes-differ", OK_NULL) for r in good_rows])], False)
    expect("skipped culture fails", base + ["--run", "m=" + primary("culture", [r for r in good_rows if r[1] != "fr-FR"])], False)
    expect("missing case fails", base + ["--run", "m=" + primary("missing", [r for r in good_rows if r[0] != "b"])], False)
    expect("shadow disagreement on bytes fails", base + ["--run", "m=" + primary("sha", [r if r[0] != "a" else (r[0], r[1], "ok", "pass", OK_NULL.replace("74234", "00000")) for r in good_rows])], False)
    expect("shadow disagreement on a diagnostic field fails", base + ["--run", "m=" + primary("field", [r if r[0] != "b" else (r[0], r[1], "error", "pass", ERR.replace(" 65 ", " 64 ")) for r in good_rows])], False)
    expect("no built-in cases fails", base + ["--run", "m=" + primary("nobuiltin", [r for r in good_rows if not r[0].startswith("builtin")])], False)
    expect("inventory mismatch between hosts fails", base + ["--run", "m=" + good, "--run", "n=" + primary("inv", good_rows + [("extra", "invariant", "ok", "pass", OK_NULL)])], False)
    empty = os.path.join(work, "cmp-empty.tsv"); open(empty, "w").write("")
    expect("empty results file fails (evidence missing)", base + ["--run", "m=" + empty], False)
    expect("insufficient inventory fails", ["--shadow", shadow, "--cultures", cultures, "--min-cases", "3", "--run", "m=" + good], False)
    bad_dump = os.path.join(work, "cmp-bad.hex"); open(bad_dump, "w").write("a\tff\n")
    expect("dump hash corruption fails before decoding", base + ["--run", "m=" + good, "--dump", "m=" + bad_dump],
           False, "evidence/setup failure", "dump/result hash mismatch a")
    for name, payload, reason in (("non-UTF-8", b'\xff', "invalid start byte"),
                                   ("duplicate-key", b'{"x":1,"x":2}', "duplicate key"),
                                   ("nonfinite", b'NaN', "out-of-domain JSON number NaN")):
        # Coherent hashes/lengths make strict decoding the only failing check.
        detail = "sha256=%s size=%d" % (hashlib.sha256(payload).hexdigest(), len(payload))
        malformed_shadow = os.path.join(work, "cmp-" + name + "-shadow.tsv")
        write(malformed_shadow, "# mode=shadow", [("a", "invariant", "ok", "shadow", detail),
                                                  ("b", "invariant", "error", "shadow", ERR)])
        malformed_run = primary(name, [r if r[0] != "a" else (r[0], r[1], "ok", "pass", detail) for r in good_rows])
        malformed_dump = os.path.join(work, "cmp-" + name + ".hex")
        with open(malformed_dump, "w") as fh:
            fh.write("a\t" + payload.hex() + "\n")
        args = ["--builtins", builtins, "--shadow", malformed_shadow, "--cultures", cultures,
                "--min-cases", "2", "--run", "m=" + malformed_run, "--dump", "m=" + malformed_dump]
        expect(name + " payload fails strict decode", args, False, "evidence/setup failure", reason)
    absent_rows = [r if r[0].startswith("builtin") else (r[0], r[1], "unexpected", "unexpected", exact_absent) for r in good_rows]
    empty_dump = os.path.join(work, "cmp-absence.hex"); open(empty_dump, "w").close()
    absent = primary("absent", absent_rows)
    full = base + ["--run", "m=" + absent, "--dump", "m=" + empty_dump]
    expect("complete absence classified", full, False, "absent primary")
    expect("absence plus missing row classified", base + ["--run", "m=" + primary("absent-missing", absent_rows[1:]), "--dump", "m=" + empty_dump], False, "evidence/setup failure")
    expect("absence plus bad dump classified", base + ["--run", "m=" + absent, "--dump", "m=" + bad_dump], False, "evidence/setup failure")
    expect("absence plus missing dump classified", base + ["--run", "m=" + absent, "--dump", "m=" + empty_dump + ".missing"], False, "evidence/setup failure")
    summary = os.path.join(work, "cmp-summary"); open(summary,"w").write("summary cases=6 passed=2 failed=0 unexpected=4\n")
    expect("absence plus child exit 7 classified", full + ["--leg", "m=7:" + summary], False, "evidence/setup failure")
    open(summary,"w").write("no completion\n")
    expect("absence plus incomplete summary classified", full + ["--leg", "m=1:" + summary], False, "evidence/setup failure")
    expect("missing result classified", base + ["--run", "m=" + absent + ".missing", "--dump", "m=" + empty_dump], False, "evidence/setup failure")
    with open(os.path.join(HERE, "..", "builtin-inventory.txt")) as fh:
        mandatory = fh.read().splitlines()
    full_rows = [r for r in good_rows if not r[0].startswith("builtin")]
    full_rows += [(cid, culture, "ok", "pass", good_rows[-1][-1]) for cid in mandatory for culture in cultures.split(",")]
    full_path = primary("full-builtins", full_rows)
    full_base = ["--shadow", shadow, "--cultures", cultures, "--dump", "m=" + dump]
    expect("complete mandatory builtins pass", full_base + ["--run", "m=" + full_path, "--run", "n=" + full_path], True)
    for cid in ("builtin-concurrent-encode-identical", "builtin-maximum-array-element-count",
                "builtin-encoded-result-survives-next-equal-length-encode",
                "builtin-copyto-invalid-arguments-no-partial-write", "builtin-source-array-mutation-after-construction"):
        removed = primary("removed-" + cid, [r for r in full_rows if r[0] != cid])
        expect("same missing builtin in both modes " + cid, full_base + ["--run", "m=" + removed, "--run", "n=" + removed],
               False, "evidence/setup failure")
    print("compare negative controls checks=%d fired=%d" % (checks, fired))
    return 0 if checks == fired and checks > 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
