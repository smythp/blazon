"""Focused legacy selection/inventory controls; never serialize stress cases.

Run after the safe legacy target: legacy_controls.py WORKDIR.
"""
import contextlib
import io
from pathlib import Path
import sys

TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TESTS / "vectors"))
sys.path.insert(0, str(TESTS / "integration"))
import emit_vectors
import compare_legacy


def main(work):
    work = Path(work)
    literals = emit_vectors.literal_cases()
    selected = emit_vectors.legacy_cases()
    ids = {c["id"] for c in selected}
    excluded = {c["id"] for c in literals if c["legacy"] is None}
    with_corpus = emit_vectors.build_corpus.corpus_available()
    assert len(excluded) == 105 and not ids & excluded
    assert "size-aggregate-observed-exceeds-int32" in excluded
    actual = [c["id"] for c in compare_legacy.shadow_results.read_cases(str(work / "legacy-input.vec"))]
    emit_vectors.require_legacy_inventory(actual, with_corpus)
    assert set(actual) == ids
    print(f"ok exact emitted inventory: {len(ids)} cases; all 105 unasserted literals excluded")
    for name, altered in (("missing selection", actual[1:]),
                          ("forbidden stress selection", actual + ["size-aggregate-observed-exceeds-int32"])):
        try:
            emit_vectors.require_legacy_inventory(altered, with_corpus)
        except SystemExit as e:
            assert "required inventory mismatch" in str(e)
        else:
            raise AssertionError(name)
        print("ok " + name + " rejected")
    # A removed explicit expectation must not silently reduce compatibility proof.
    original = emit_vectors.literal_cases
    emit_vectors.literal_cases = lambda: [dict(c, legacy=None) if c["id"] == "null-root" else c for c in literals]
    try:
        try:
            emit_vectors.legacy_cases()
        except SystemExit as e:
            assert "required inventory mismatch" in str(e)
        else:
            raise AssertionError("removed legacy expectation accepted")
    finally:
        emit_vectors.literal_cases = original
    print("ok removed legacy expectation rejected")
    rows = (work / "legacy.tsv").read_text().splitlines(keepends=True)
    body = [r for r in rows if not r.startswith("#") and r.strip()]
    assert "member-null-value\tna\troot is a member\n" in body
    trials = (("positive", body, None),
              ("missing-literal", [r for r in body if not r.startswith("null-root\t")], "inventory mismatch"),
              ("extra-stress", body + ["size-aggregate-observed-exceeds-int32\terror\tOutOfMemoryException\n"], "inventory mismatch"),
              ("duplicate", body + [body[0]], "duplicate legacy observation"))
    selection = ["--literals-only"]
    if with_corpus:
        selection = ["--corpus", str(work / "corpus.vec")]
        trials += (("missing-capture", [r for r in body if not r.startswith("corpus-campfire-001\t")],
                    "inventory mismatch"),)
    trials += tuple(("unexpected-na-" + cid,
                     [cid + "\tna\t" + detail + "\n" if r.startswith(cid + "\t") else r for r in body],
                     cid + ": unexpected legacy na")
                    for cid, detail in (("null-root", "probe-unexpected-refusal"),
                                        ("encode-null", "probe-unexpected-refusal"),
                                        ("text-null-ref", "probe-unexpected-refusal"),
                                        ("member-null-value", "unknown op omitted-by-probe")))
    for name, changed, reason in trials:
        path = work / ("legacy-control-" + name + ".tsv")
        path.write_text("".join(changed))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            try:
                rc = compare_legacy.main(["compare", "--results", str(path), *selection])
            except SystemExit as e:
                rc = 1
                print(str(e))
        assert (rc == 0) == (reason is None), output.getvalue()
        assert reason is None or reason in output.getvalue(), output.getvalue()
        print("ok observation " + name)
    print("legacy controls passed")


if __name__ == "__main__":
    main(sys.argv[1])
