"""Write vector files in the FORMAT.md line format.

    python3 -B emit_vectors.py literal OUT.vec     # hand-derived literal vectors
    python3 -B emit_vectors.py property OUT.vec    # fixed-seed trees, shadow expectations
    python3 -B emit_vectors.py corpus OUT.vec      # 412 retained captures, raw bytes expected
    python3 -B emit_vectors.py surrogate OUT.vec   # every lone UTF-16 surrogate, literal expected result
    python3 -B emit_vectors.py legacy OUT.vec      # only recorded compatibility observations

Literal expectations are written from vectors.py verbatim. Property
expectations come from the shadow (primary == shadow). Corpus expectations are
the retained raw bytes (primary == history). Nothing here consults the C#
library.
"""
import base64
import hashlib
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shadow"))
sys.path.insert(0, HERE)
import codec_shadow as shadow  # noqa: E402
import vectors  # noqa: E402
import build_corpus  # noqa: E402


def b64(s):
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def fmt_expect(expect):
    kind = expect[0]
    if kind == "ok":
        return "expect ok " + (expect[1].hex() if expect[1] else "-")
    if kind == "ok-size":
        return "expect ok-size %d" % expect[1]
    f = expect[1]
    opt = lambda v: "-" if v is None else str(v)
    return "expect error %s %s %s %s %s %s %s" % (
        f["code"], f["path"], f["actual_kind"], opt(f["limit"]), opt(f["observed"]),
        opt(f["utf16_offset"]), b64(f["expected"]))


def write_cases(out, cases):
    count = 0
    seen = set()
    for c in cases:
        if c["id"] in seen:
            raise SystemExit("vector defect: duplicate case id %s" % c["id"])
        seen.add(c["id"])
        out.write("case %s %s\n" % (c["id"], " ".join(c["tags"])))
        for line in c["program"]:
            out.write(line + "\n")
        out.write(fmt_expect(c["expect"]) + "\n")
        out.write("end\n")
        count += 1
    if count == 0:
        raise SystemExit("vector defect: zero cases")
    return count


def literal_cases():
    return vectors.all_cases()


def require_legacy_inventory(ids, with_corpus=True):
    # Pin the selection independently of the expectations used to generate it.
    ids = list(ids)
    digest = hashlib.sha256(("\n".join(sorted(ids)) + "\n").encode("ascii")).hexdigest()
    count, expected = 81, "532392fedfbd1befa46aac91fd1f1c3fd906d99c18352dd70e95082f695e665b"
    if with_corpus:
        count, expected = 493, "6f4b925f02c3aba29cb1d15a27a36a63bfcedccb3ab8287ab813c412200b156e"
    if len(ids) != count or len(set(ids)) != count or digest != expected:
        raise SystemExit(f"legacy required inventory mismatch (expected {count} cases)")


def legacy_cases():
    cases = [c for c in literal_cases() if c["legacy"] is not None]
    with_corpus = build_corpus.corpus_available()
    if with_corpus:
        cases.extend(corpus_cases())
    else:
        print("SKIP: " + build_corpus.SKIP_REASON, file=sys.stderr)
    require_legacy_inventory((c["id"] for c in cases), with_corpus)
    return cases


def shadow_expect(program):
    r = shadow.run_program(program)
    if r[0] == "ok":
        return ("ok", r[1])
    return ("error", r[1])


def property_cases(seed=20261103, count=400):
    """Fixed-seed random trees including invalid shapes; expectations from the shadow."""
    rng = random.Random(seed)
    cases = []
    ascii_pool = "abcXYZ 09/\\\"\n\t\x00\x1f\x7f"
    uni_pool = ["é", "\u0085", " ", "﻿", "￿", "\U0001f600", "\U0010ffff", "ࠀ", "߿"]

    def rand_units(rng, allow_lone):
        n = rng.randint(0, 12)
        units = []
        for _ in range(n):
            r = rng.random()
            if r < 0.5:
                units.append(ord(rng.choice(ascii_pool)))
            elif r < 0.8:
                ch = rng.choice(uni_pool)
                units.extend(int(x, 16) for x in [vectors.hx(ch)[i:i + 4] for i in range(0, len(vectors.hx(ch)), 4)])
            elif allow_lone and r < 0.9:
                units.append(rng.choice([0xD800, 0xDBFF, 0xDC00, 0xDFFF]))
            else:
                units.append(rng.randint(0x20, 0xD7FF))
        return units

    def gen(rng, depth, prog, invalid):
        r = rng.random()
        if depth <= 0 or r < 0.45:
            k = rng.randint(0, 5)
            if k == 0:
                prog.append("null")
            elif k == 1:
                prog.append("bool %s" % rng.choice(["true", "false"]))
            elif k == 2:
                prog.append("int %d" % rng.choice([0, -1, 1, 42, -2147483648, 2147483647, 9007199254740993,
                                                    rng.randint(-2 ** 63, 2 ** 63 - 1), 2 ** 63 - 1, -2 ** 63]))
            elif k == 3:
                v = rng.choice([0, 2 ** 63 - 1, 2 ** 63, 2 ** 64 - 1, rng.randint(0, 2 ** 64 - 1)]) if invalid else rng.randint(0, 2 ** 63 - 1)
                prog.append("uint64 %d" % v)
            else:
                prog.append("text " + vectors.hu(rand_units(rng, True)))
            return 0
        if r < 0.7:
            n = rng.randint(0, 4)
            d = 0
            for _ in range(n):
                d = max(d, gen(rng, depth - 1, prog, invalid))
            if invalid and rng.random() < 0.08:
                prog.append("array-with-null %d %d" % (n, rng.randint(0, n)))
            else:
                prog.append("array %d" % n)
            return d + 1
        n = rng.randint(0, 4)
        d = 0
        keys = []
        for _ in range(n):
            d = max(d, gen(rng, depth - 1, prog, invalid))
            if invalid and keys and rng.random() < 0.1:
                key = rng.choice(keys)
            else:
                key = rand_units(rng, invalid and rng.random() < 0.1)
            keys.append(key)
            prog.append("member " + vectors.hu(key))
        if invalid and rng.random() < 0.08:
            prog.append("object-with-null %d %d" % (n, rng.randint(0, n)))
        else:
            prog.append("object %d" % n)
        return d + 1

    for i in range(count):
        prog = []
        invalid = i % 2 == 1
        gen(rng, rng.randint(0, 8), prog, invalid)
        cases.append({"id": "prop-%04d" % i, "program": prog, "expect": shadow_expect(prog),
                      "tags": ["property", "seed-%d" % seed]})
    # deep valid/invalid random nestings
    for i in range(20):
        depth = rng.choice([60, 63, 64, 65, 66, 100])
        prog = ["int 1"]
        for _ in range(depth):
            if rng.random() < 0.5:
                prog.append("array 1")
            else:
                prog.append("member " + vectors.hx("k"))
                prog.append("object 1")
        cases.append({"id": "prop-deep-%02d" % i, "program": prog, "expect": shadow_expect(prog),
                      "tags": ["property", "depth", "seed-%d" % seed]})
    return cases


def surrogate_cases():
    """Astra-derived exhaustive contract cases with literal expectations.

    Each of the 2,048 surrogate code units is tested once as text (one U+FFFD)
    and once as the second code unit of a key (codec.key_unicode at offset 1).
    The expected bytes and diagnostic fields are fixed here, not generated by
    the shadow or the C# primary.
    """
    cases = []
    key_error = vectors.err("codec.key_unicode", "$.key", "text", None, None, 1)
    for unit in range(0xD800, 0xE000):
        cases.append({"id": "surrogate-value-%04x" % unit,
                      "program": ["text %04x" % unit],
                      "expect": ("ok", b'"\xef\xbf\xbd"'),
                      "tags": ["surrogate", "exhaustive", "value"]})
        cases.append({"id": "surrogate-key-%04x" % unit,
                      "program": ["null", "member 0061%04x" % unit],
                      "expect": key_error,
                      "tags": ["surrogate", "exhaustive", "key"]})
    return cases


def corpus_cases():
    return build_corpus.corpus_cases()


def main(argv):
    if len(argv) != 3 or argv[1] not in ("literal", "property", "corpus", "surrogate", "legacy"):
        raise SystemExit("usage: emit_vectors.py literal|property|corpus|surrogate|legacy OUT.vec")
    kind, out_path = argv[1], argv[2]
    if kind == "corpus" and not build_corpus.corpus_available():
        print("SKIP: " + build_corpus.SKIP_REASON, file=sys.stderr)
        return 77
    cases = {"literal": literal_cases, "property": property_cases,
             "corpus": corpus_cases, "surrogate": surrogate_cases, "legacy": legacy_cases}[kind]()
    with open(out_path, "w", encoding="ascii", newline="\n") as out:
        n = write_cases(out, cases)
    with open(out_path, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    print(json.dumps({"kind": kind, "cases": n, "path": out_path, "sha256": digest}))


if __name__ == "__main__":
    sys.exit(main(sys.argv))
