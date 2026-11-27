"""Hold the legacy baseline observations against recorded expectations.

    python3 -B compare_legacy.py --results LEGACY.tsv --corpus CORPUS.vec

For every literal vector carrying a `legacy` expectation in vectors.py the
observed legacy sha256/size (or exception type) must match. For corpus cases
the legacy serializer must reproduce the retained raw bytes exactly when fed
the same ordered members (present legacy observation, not primary proof).
Prints the differential rows where the new contract deliberately departs.
"""
import argparse
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vectors"))
sys.path.insert(0, os.path.join(HERE, "..", "shadow"))
import vectors  # noqa: E402
import shadow_results  # noqa: E402
from emit_vectors import require_legacy_inventory  # noqa: E402


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", required=True)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--corpus")
    selection.add_argument("--literals-only", action="store_true")
    args = parser.parse_args(argv[1:])
    results, corpus = args.results, args.corpus
    literals = [c for c in vectors.all_cases() if c["legacy"] is not None]
    corpus_cases = list(shadow_results.read_cases(corpus)) if corpus else []
    required = [c["id"] for c in literals + corpus_cases]
    require_legacy_inventory(required, with_corpus=bool(corpus))
    observed = {}
    with open(results, "r", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            cid, kind, detail = line.rstrip("\n").split("\t")
            if cid in observed:
                raise SystemExit("duplicate legacy observation: " + cid)
            observed[cid] = (kind, detail)
    if not observed:
        raise SystemExit("no legacy observations (evidence missing)")
    if set(observed) != set(required):
        raise SystemExit("legacy observation inventory mismatch: missing=%r extra=%r" % (
            sorted(set(required) - set(observed)), sorted(set(observed) - set(required))))
    problems, compared, differential, not_expressible = [], 0, [], []
    for c in literals:
        if c["id"] not in observed:
            problems.append("missing legacy observation for %s" % c["id"])
            continue
        kind, detail = observed[c["id"]]
        if kind == "na":
            # Only the established member-root observation is unexpressible.
            # Unknown operations or broken ordinary programs must not waive proof.
            if (c["id"], detail) == ("member-null-value", "root is a member"):
                not_expressible.append((c["id"], detail))
            else:
                problems.append("%s: unexpected legacy na (%s)" % (c["id"], detail))
            continue
        exp = c["legacy"]
        if exp[0] == "ok":
            want = "%s %d" % (hashlib.sha256(exp[1]).hexdigest(), len(exp[1]))
            if (kind, detail) != ("ok", want):
                problems.append("%s: legacy %s %s != expected ok %s" % (c["id"], kind, detail, want))
        else:
            if (kind, detail) != ("error", exp[1]):
                problems.append("%s: legacy %s %s != expected error %s" % (c["id"], kind, detail, exp[1]))
        compared += 1
        if c["expect"][0] != exp[0] or (exp[0] == "ok" and c["expect"][0] == "ok" and c["expect"][1] != exp[1]):
            differential.append(c["id"])
    corpus_checked = 0
    if corpus:
        for c in corpus_cases:
            exp = c["expect"].split(" ")
            raw = bytes.fromhex(exp[2]) if exp[2] != "-" else b""
            want = "%s %d" % (hashlib.sha256(raw).hexdigest(), len(raw))
            if observed.get(c["id"]) != ("ok", want):
                problems.append("%s: legacy does not reproduce retained bytes: %r" % (c["id"], observed.get(c["id"])))
            corpus_checked += 1
        if corpus_checked != 412:
            problems.append("corpus legacy check covered %d records, expected 412" % corpus_checked)
    print("legacy literal comparisons=%d corpus=%d differential=%d not-expressible=%d" % (
        compared, corpus_checked, len(differential), len(not_expressible)))
    for d in differential:
        print("  differential (new contract departs from legacy): " + d)
    for cid, why in not_expressible:
        print("  not expressible in the legacy API (recorded, not compared): %s (%s)" % (cid, why))
    if compared < 60:
        problems.append("too few legacy comparisons: %d" % compared)
    if problems:
        for p in problems[:40]:
            print("legacy compare failed: " + p)
        return 1
    print("legacy compare ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
