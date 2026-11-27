"""Shadow self-checks and negative controls. Runnable now, green now.

Nothing in here touches the C# library. It proves that (1) the shadow agrees
with the hand-derived literal vectors, (2) the shadow reproduces all 412
retained capture datagrams byte for byte, (3) successful output survives strict
UTF-8 decoding and duplicate-refusing JSON parsing, (4) the early byte bounds
never exceed true sizes, and (5) each planned mutation of the encoding policy
is caught by named literal vectors (the vectors have teeth).

    PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest libraries/codec/tests/shadow/test_shadow.py
"""
import hashlib
import json
import os
import random
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "..", "vectors"))
import codec_shadow as shadow  # noqa: E402
import vectors  # noqa: E402
import build_corpus  # noqa: E402
import emit_vectors  # noqa: E402


def run(program):
    return shadow.run_program(program)


# The 1 MiB vectors dominate the Python runtime. The literal tests share
# one unmutated pass. NegativeControls bypasses the cache and cannot fill
# it while a mutation is installed.
_UNMUTATED = {}
_MUTATION_ACTIVE = [False]


def run_cached(case):
    if _MUTATION_ACTIVE[0]:
        raise AssertionError("run_cached called while a shadow mutation is installed")
    r = _UNMUTATED.get(case["id"])
    if r is None:
        r = _UNMUTATED[case["id"]] = shadow.run_program(case["program"])
    return r


def expect_matches(result, expect):
    kind = expect[0]
    if kind == "ok":
        return result[0] == "ok" and result[1] == expect[1]
    if kind == "ok-size":
        return result[0] == "ok" and result[2] == expect[1] and len(result[1]) == expect[1]
    return result[0] == "error" and result[1] == expect[1]


def normalize_decoded(v):
    if isinstance(v, tuple) and v[0] == "object":
        return ("object", [(k, normalize_decoded(x)) for k, x in v[1]])
    if isinstance(v, list):
        return [normalize_decoded(x) for x in v]
    return v


# Deliberately independent of shadow._units/_scalarize (including under mutation).
from decoded_model import program_model, strict_decode_model


class LiteralVectors(unittest.TestCase):
    def test_every_literal_vector_matches_shadow(self):
        failures = []
        for c in vectors.all_cases():
            r = run_cached(c)
            if not expect_matches(r, c["expect"]):
                failures.append((c["id"], c["expect"][0], r[0], r[1] if r[0] == "error" else len(r[1])))
        self.maxDiff = None
        self.assertEqual(failures, [])
        self.assertGreaterEqual(len(vectors.all_cases()), 150)

    def test_ok_cases_decode_strictly_and_match_model(self):
        checked = 0
        for c in vectors.all_cases():
            if c["expect"][0] not in ("ok", "ok-size"):
                continue
            r = run_cached(c)
            if r[0] != "ok":
                continue  # reported by test_every_literal_vector_matches_shadow
            decoded = normalize_decoded(strict_decode_model(r[1]))
            self.assertEqual(decoded, normalize_decoded(program_model(c["program"])), c["id"])
            checked += 1
        self.assertGreater(checked, 80)

    def test_size_equals_length_for_ok_cases(self):
        for c in vectors.all_cases():
            if c["expect"][0] in ("ok", "ok-size"):
                r = run_cached(c)
                if r[0] == "ok":
                    self.assertEqual(r[2], len(r[1]), c["id"])

    def test_required_named_vectors_present(self):
        ids = {c["id"] for c in vectors.all_cases()}
        for required in ["int-2p53-plus-1", "text-u1f600", "text-high-high-low", "depth-65-arrays",
                         "size-ascii-limit", "size-ascii-limit-plus-1-length-bound", "size-quote-escape-quota",
                         "size-two-byte-exact-over", "key-lone-high", "dup-key-second", "array-single-null",
                         "object-var-null", "member-null-value", "encode-null", "size-dag-doubling-refused",
                         "size-object-key-and-value-each-fit", "size-array-count-bound", "size-object-count-bound"]:
            self.assertIn(required, ids)

    def test_literal_file_round_trips_through_format(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="blazon-codec-vec.") as d:
            path = os.path.join(d, "literal.vec")
            with open(path, "w", encoding="ascii", newline="\n") as out:
                n = emit_vectors.write_cases(out, vectors.all_cases())
            self.assertEqual(n, len(vectors.all_cases()))
            with open(path, "r", encoding="ascii") as fh:
                text = fh.read()
            self.assertEqual(text.count("\ncase ") + 1, n)
            self.assertEqual(text.count("\nend\n"), n)

    def test_exhaustive_surrogate_vectors_match_shadow(self):
        cases = emit_vectors.surrogate_cases()
        self.assertEqual(len(cases), 4096)
        failures = [c["id"] for c in cases if not expect_matches(run(c["program"]), c["expect"])]
        self.assertEqual(failures, [])


class Corpus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not build_corpus.corpus_available():
            raise unittest.SkipTest(build_corpus.SKIP_REASON)
        cls.cases = build_corpus.corpus_cases()

    def test_412_records_verified_against_manifest(self):
        self.assertEqual(len(self.cases), 412)
        tags = {}
        for c in self.cases:
            tags[c["tags"][1]] = tags.get(c["tags"][1], 0) + 1
        self.assertEqual(tags, {"campfire": 46, "cooking": 60, "dialogue": 83, "look": 73,
                                "popup-input": 23, "probe": 100, "sheet": 27})
        self.assertEqual(sum(1 for c in self.cases if c["tags"][2] == "refused"), 19)
        self.assertEqual(max(len(c["expect"][1]) for c in self.cases), 601284)

    def test_shadow_reproduces_every_retained_datagram(self):
        mismatches = []
        for c in self.cases:
            r = run(c["program"])
            if r[0] != "ok" or r[1] != c["expect"][1] or r[2] != len(c["expect"][1]):
                mismatches.append(c["id"])
        self.assertEqual(mismatches, [])

    def test_refused_large_payload_is_a_codec_vector(self):
        big = [c for c in self.cases if len(c["expect"][1]) == 601284]
        self.assertEqual(len(big), 1)
        self.assertEqual(big[0]["tags"][2], "refused")
        r = run(big[0]["program"])
        self.assertEqual(r[0], "ok")
        self.assertEqual(hashlib.sha256(r[1]).hexdigest(), big[0]["raw_sha256"])

    def test_corpus_strict_decode_matches_model(self):
        for c in self.cases:
            decoded = normalize_decoded(strict_decode_model(c["expect"][1]))
            self.assertEqual(decoded, normalize_decoded(program_model(c["program"])), c["id"])

    def test_corpus_preparation_fails_closed_on_drift(self):
        original = build_corpus.FROZEN
        try:
            import tempfile
            with tempfile.TemporaryDirectory(prefix="blazon-codec-corpus.") as d:
                tampered = os.path.join(d, "corpus-manifest.json")
                with open(original, "r", encoding="utf-8") as fh:
                    m = json.load(fh)
                m["records"][0]["raw_sha256"] = "0" * 64
                with open(tampered, "w", encoding="utf-8") as fh:
                    json.dump(m, fh)
                build_corpus.FROZEN = tampered
                with self.assertRaises(build_corpus.CorpusError):
                    build_corpus.corpus_cases()
        finally:
            build_corpus.FROZEN = original


class CorpusDecoder(unittest.TestCase):
    def test_corpus_preparation_refuses_duplicate_keys_and_floats(self):
        with self.assertRaises(build_corpus.CorpusError):
            json.loads('{"a":1,"a":2}', object_pairs_hook=build_corpus._pairs_hook)
        with self.assertRaises(build_corpus.CorpusError):
            json.loads('NaN', parse_constant=build_corpus._reject_constant)
        with self.assertRaises(build_corpus.CorpusError):
            build_corpus.to_program(1.5, [])
        with self.assertRaises(build_corpus.CorpusError):
            build_corpus.to_program(2 ** 63, [])


class EarlyBounds(unittest.TestCase):
    def test_count_bounds_never_exceed_true_size(self):
        rng = random.Random(7)
        for _ in range(500):
            n = rng.randint(1, 30)
            children = [shadow.null() for _ in range(n)]
            a = shadow.array(children)
            self.assertLessEqual(2 * n + 1, a.size)
            members = [shadow.member([ord(c) for c in str(i)], shadow.null()) for i in range(n)]
            o = shadow.obj(members)
            self.assertLessEqual(5 * n + 1, o.size)

    def test_object_bound_is_not_achievable_for_two_unique_keys(self):
        o = shadow.obj([shadow.member([], shadow.null()), shadow.member([0x61], shadow.null())])
        self.assertGreater(o.size, 5 * 2 + 1)

    def test_text_bound_never_exceeds_true_size(self):
        rng = random.Random(11)
        for _ in range(300):
            units = [rng.choice([0x61, 0x22, 0x0A, 0x01, 0xE9, 0x4E2D, 0xD800, 0xD83D, 0xDE00]) for _ in range(rng.randint(0, 40))]
            t = shadow.text(units)
            self.assertLessEqual(len(units) + 2, t.size)


class Property(unittest.TestCase):
    def test_property_vectors_are_valid_programs(self):
        cases = emit_vectors.property_cases()
        self.assertEqual(len(cases), 420)
        kinds = {"ok": 0, "error": 0}
        for c in cases:
            kinds[c["expect"][0]] += 1
            if c["expect"][0] == "ok":
                self.assertEqual(strict_decode_model(c["expect"][1]), program_model(c["program"]), c["id"])
        self.assertGreater(kinds["ok"], 100)
        self.assertGreater(kinds["error"], 50)

    def test_property_generation_is_deterministic(self):
        a = emit_vectors.property_cases()
        b = emit_vectors.property_cases()
        self.assertEqual([(c["id"], c["program"], c["expect"]) for c in a], [(c["id"], c["program"], c["expect"]) for c in b])


class NegativeControls(unittest.TestCase):
    """Each mutation of the shadow's policy must be caught by the named literal
    vectors. This demonstrates the vectors detect the mutation classes the
    plan's failure-injection section names, before any primary exists. The
    1 MiB vectors are slow in pure Python, so each control runs the small
    vectors plus the named large ones, and restoration is proved by object
    identity plus a fresh re-run of the named vectors rather than by another
    full pass."""

    HEAVY = ("size", "bound", "iterative")

    def failing_ids(self, extra):
        """Ids whose vector no longer matches; an exception from the mutated
        shadow (its own cached-size self-check firing) also counts as caught."""
        failed = set()
        for c in vectors.all_cases():
            heavy = any(t in self.HEAVY for t in c["tags"])
            if heavy and c["id"] not in extra:
                continue
            try:
                if not expect_matches(run(c["program"]), c["expect"]):
                    failed.add(c["id"])
            except AssertionError as e:
                # Only the shadow's explicit cached-size invariant is a kill.
                if "cached size" not in str(e):
                    raise
                failed.add(c["id"])
        return failed

    def _mutant(self, old, new, names):
        with open(shadow.__file__, "r", encoding="utf-8") as fh:
            source = fh.read()
        if old not in source:
            raise AssertionError("mutation anchor missing: %r" % old)
        ns = {}
        exec(compile(source.replace(old, new), shadow.__file__, "exec"), ns)
        # the mutant must raise and build the real module's classes so the
        # unmutated interpreter still recognises them
        for shared in ("ShadowError", "Node", "Member"):
            ns[shared] = getattr(shadow, shared)
        originals = {n: getattr(shadow, n) for n in names}

        def mutate():
            _MUTATION_ACTIVE[0] = True
            for n in names:
                setattr(shadow, n, ns[n])

        def restore():
            for n in names:
                setattr(shadow, n, originals[n])
            _MUTATION_ACTIVE[0] = False
        return mutate, restore, originals

    def assert_caught(self, old, new, names, must_include):
        by_id = {c["id"]: c for c in vectors.all_cases()}
        for cid in must_include:
            self.assertIn(cid, by_id, "control names a vector that does not exist")
        mutate, restore, originals = self._mutant(old, new, names)
        mutate()
        try:
            failed = self.failing_ids(set(must_include))
        finally:
            restore()
        for cid in must_include:
            self.assertIn(cid, failed, "mutation not caught by %s" % cid)
        # restoration proof: every swapped attribute is the original object
        # again, and each vector that failed under mutation passes on a fresh
        # (uncached) run of the restored shadow
        for n in names:
            self.assertIs(getattr(shadow, n), originals[n], "shadow attribute %s not restored" % n)
        for cid in must_include:
            c = by_id[cid]
            self.assertTrue(expect_matches(run(c["program"]), c["expect"]), "%s does not pass after restore" % cid)

    def test_skip_key_unicode_validation(self):
        self.assert_caught("    bad = first_unpaired_surrogate(key_units)", "    bad = None", ["member"],
                           ["key-lone-high", "key-invalid-collision-rejected-not-merged", "key-pair-then-lone-offset-2"])

    def test_exact_token_max_plus_one(self):
        self.assert_caught("if len(token) > MAX_ENCODED_BYTES:",
                           "if len(token) > MAX_ENCODED_BYTES + 1:", ["_quoted_token"],
                           ["size-replacement-mixed-plus-1", "size-key-three-byte-mixed-plus-1"])

    def test_model_does_not_use_shadow_scalarizer(self):
        original = shadow._scalarize
        try:
            shadow._scalarize = lambda units: []
            self.assertEqual(program_model(["text d800"]), "\ufffd")
        finally:
            shadow._scalarize = original

    def test_skip_duplicate_detection(self):
        self.assert_caught("        if m.key_units in seen:", "        if False:", ["obj"],
                           ["dup-key-second", "dup-key-empty", "dup-key-supplementary"])

    def test_case_insensitive_duplicate_comparison(self):
        self.assert_caught(
            "        if m.key_units in seen:\n            raise ShadowError(\"codec.duplicate_key\", \"$.members[%d].key\" % i, EXPECTED_UNIQUE, \"text\")\n        seen.add(m.key_units)",
            "        folded = tuple(u | 0x20 if 0x41 <= u <= 0x5A else u for u in m.key_units)\n        if folded in seen:\n            raise ShadowError(\"codec.duplicate_key\", \"$.members[%d].key\" % i, EXPECTED_UNIQUE, \"text\")\n        seen.add(folded)",
            ["obj"], ["object-keys-case-distinct", "object-keys-turkish-i-distinct"])

    def test_replacement_as_deletion(self):
        self.assert_caught("            out.append((0xFFFD, 1))\n        elif _is_low(u):\n            out.append((0xFFFD, 1))",
                           "            pass\n        elif _is_low(u):\n            pass", ["_scalarize"],
                           ["text-lone-high", "text-lone-low", "text-high-high-low", "size-replacement-exact-over"])

    def test_replacement_doubled(self):
        self.assert_caught("            out.append((0xFFFD, 1))\n        elif _is_low(u):",
                           "            out.append((0xFFFD, 1)); out.append((0xFFFD, 1))\n        elif _is_low(u):", ["_scalarize"],
                           ["text-lone-high", "text-high-high-low", "text-trailing-high"])

    def test_surrogate_preserved(self):
        self.assert_caught("        elif _is_low(u):\n            out.append((0xFFFD, 1))", "        elif _is_low(u):\n            out.append((u, 1))",
                           ["_scalarize"], ["text-lone-low", "text-low-high", "text-leading-low"])

    def test_surrogate_escaped(self):
        self.assert_caught("        elif _is_low(u):\n            out.append((0xFFFD, 1))", "        elif _is_low(u):\n            out.append((0x1F, 1))",
                           ["_scalarize"], ["text-lone-low", "text-low-high"])

    def test_control_escape_changed_to_short_b(self):
        self.assert_caught("_SHORT = {0x22:", "_SHORT = {0x08: b'\\\\b', 0x22:", ["_SHORT"],
                           ["text-backspace-formfeed", "text-all-c0", "text-probe-escapes"])

    def test_uppercase_hex_escape(self):
        self.assert_caught('"\\\\u%04x"', '"\\\\u%04X"', ["_quoted_token"], ["text-all-c0"])

    def test_bom_inserted(self):
        self.assert_caught("    out = bytearray()\n    stack = [(\"value\", node)]", "    out = bytearray(b'\\xef\\xbb\\xbf')\n    node.size += 3\n    stack = [(\"value\", node)]",
                           ["encode"], ["null-root", "text-empty", "array-empty"])

    def test_count_utf16_units_instead_of_utf8(self):
        self.assert_caught("    if len(token) > MAX_ENCODED_BYTES:\n        raise ShadowError(\"codec.size_limit\", path, EXPECTED_SIZE, \"text\",\n                          MAX_ENCODED_BYTES, len(token))\n    return bytes(token)",
                           "    return bytes(token)", ["_quoted_token"],
                           ["size-two-byte-exact-over", "size-replacement-exact-over", "size-four-byte-exact-over", "size-key-exact-over"])

    def test_omit_punctuation_byte(self):
        self.assert_caught("size = 2 if n == 0 else 2 + (n - 1) + sum(c.size for c in copy)", "size = 2 if n == 0 else 1 + (n - 1) + sum(c.size for c in copy)",
                           ["array"], ["size-array-brackets-overflow", "array-mixed", "nested-depth-3"])

    def test_shared_node_counted_once(self):
        self.assert_caught("size = 2 if n == 0 else 2 + (n - 1) + sum(c.size for c in copy)",
                           "size = 2 if n == 0 else 2 + (n - 1) + sum(c.size for c in {id(c): c for c in copy}.values())",
                           ["array"], ["size-shared-subtree-pair-over", "size-dag-doubling-refused"])

    def test_remove_depth_check(self):
        self.assert_caught("    if depth > MAX_DEPTH:\n        raise ShadowError(\"codec.depth_limit\", \"$\", EXPECTED_DEPTH, \"array\", MAX_DEPTH, depth)", "    pass",
                           ["array"], ["depth-65-arrays", "depth-much-deeper-fails-at-65", "depth-before-size"])

    def test_off_by_one_depth(self):
        self.assert_caught("    if depth > MAX_DEPTH:\n        raise ShadowError(\"codec.depth_limit\", \"$\", EXPECTED_DEPTH, \"array\", MAX_DEPTH, depth)",
                           "    if depth >= MAX_DEPTH:\n        raise ShadowError(\"codec.depth_limit\", \"$\", EXPECTED_DEPTH, \"array\", MAX_DEPTH, depth)",
                           ["array"], ["depth-64-arrays", "depth-64-empty-array-root"])

    def test_remove_size_check(self):
        self.assert_caught("    if size > MAX_ENCODED_BYTES:\n        raise ShadowError(\"codec.size_limit\", \"$\", EXPECTED_SIZE, \"array\", MAX_ENCODED_BYTES, size)", "    pass",
                           ["array"], ["size-array-brackets-overflow", "size-array-comma-overflow"])

    def test_keys_counted_as_depth(self):
        self.assert_caught("    depth = 1 + max([m.value.depth for m in copy] or [0])", "    depth = 2 + max([m.value.depth for m in copy] or [0])",
                           ["obj"], ["depth-keys-do-not-count", "depth-64-objects"])

    def test_unchecked_uint64_narrowing(self):
        self.assert_caught("    if value > LONG_MAX:\n        raise ShadowError(\"codec.integer_range\", \"$\", EXPECTED_INTEGER, \"uint64\", LONG_MAX, None)\n    return integer(value)",
                           "    value = value - 2 ** 64 if value > LONG_MAX else value\n    return integer(value)",
                           ["from_uint64"], ["uint64-max", "uint64-signed-max-plus-1"])

    def test_sorted_keys(self):
        self.assert_caught("    return Node(\"object\", None, depth, size, members=copy)", "    return Node(\"object\", None, depth, size, members=sorted(copy, key=lambda m: m.key_units))",
                           ["obj"], ["object-order-z-a", "object-order-mixed-scripts", "transaction-shape"])

    def test_null_child_path_wrong(self):
        self.assert_caught('            raise _null_argument("$[%d]" % i)', '            raise _null_argument("$")', ["array"],
                           ["array-single-null", "array-x-null", "array-explicit-null-child"])

    def test_null_members_silently_skipped(self):
        self.assert_caught("    for i, m in enumerate(copy):\n        if m is None:\n            raise _null_argument(\"$.members[%d]\" % i)",
                           "    copy = [m for m in copy if m is not None]\n    n = len(copy)\n    for i, m in enumerate(copy):\n        if m is None:\n            continue",
                           ["obj"], ["object-single-null", "object-m-null"])

    def test_quota_reports_chunk_size_instead_of_lower_bound(self):
        self.assert_caught("        if token_units + piece_units > MAX_ENCODED_BYTES:\n            raise ShadowError(\"codec.size_limit\", path, EXPECTED_SIZE, \"text\",\n                              MAX_ENCODED_BYTES, MAX_ENCODED_BYTES + 1)",
                           "        if token_units + piece_units > MAX_ENCODED_BYTES:\n            raise ShadowError(\"codec.size_limit\", path, EXPECTED_SIZE, \"text\",\n                              MAX_ENCODED_BYTES, token_units + piece_units)",
                           ["_quoted_token"], ["size-u0001-escape-quota"])

    def test_harness_expectation_comparator_rejects_wrong_results(self):
        self.assertFalse(expect_matches(("ok", b"nul", 3), ("ok", b"null")))
        self.assertFalse(expect_matches(("ok", b"null", 3), ("ok-size", 4)))
        self.assertFalse(expect_matches(("error", {"code": "x"}), ("ok", b"null")))
        e = vectors.err("codec.depth_limit", "$", "array", 64, 65)[1]
        self.assertFalse(expect_matches(("error", dict(e, observed=64)), ("error", e)))
        self.assertFalse(expect_matches(("error", dict(e, utf16_offset=0)), ("error", e)))
        self.assertTrue(expect_matches(("error", dict(e)), ("error", e)))


if __name__ == "__main__":
    unittest.main()
