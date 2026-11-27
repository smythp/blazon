"""Run the shadow over vector files and write results in the harness TSV
format (plus an optional hex dump), so compare_runs.py can hold the primary
to the shadow case by case.

    python3 -B shadow_results.py --vectors A.vec [--vectors B.vec] --results OUT.tsv [--dump OUT.hex]
"""
import base64
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import codec_shadow as shadow  # noqa: E402


def read_cases(path):
    cases = []
    current = None
    with open(path, "r", encoding="ascii") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            if not line:
                continue
            if current is None:
                if not line.startswith("case "):
                    raise SystemExit("%s: expected case" % path)
                current = {"id": line.split(" ")[1], "program": [], "expect": None}
            elif line == "end":
                if current["expect"] is None:
                    raise SystemExit("%s: case %s without expect" % (path, current["id"]))
                cases.append(current)
                current = None
            elif line.startswith("expect "):
                current["expect"] = line
            else:
                current["program"].append(line)
    if current is not None:
        raise SystemExit("%s: unterminated case" % path)
    if not cases:
        raise SystemExit("%s: zero cases" % path)
    return cases


def main(argv):
    vectors, results, dump = [], None, None
    i = 1
    while i < len(argv):
        if argv[i] == "--vectors":
            vectors.append(argv[i + 1]); i += 2
        elif argv[i] == "--results":
            results = argv[i + 1]; i += 2
        elif argv[i] == "--dump":
            dump = argv[i + 1]; i += 2
        else:
            raise SystemExit("unknown argument " + argv[i])
    if not vectors or not results:
        raise SystemExit("usage: --vectors FILE... --results OUT [--dump OUT.hex]")
    total = 0
    dump_fh = open(dump, "w", encoding="ascii") if dump else None
    with open(results, "w", encoding="utf-8") as out:
        out.write("# mode=shadow runtime=python%d.%d\n" % sys.version_info[:2])
        for path in vectors:
            for c in read_cases(path):
                r = shadow.run_program(c["program"])
                total += 1
                if r[0] == "ok":
                    detail = "sha256=%s size=%d" % (hashlib.sha256(r[1]).hexdigest(), r[2])
                    if dump_fh:
                        dump_fh.write("%s\t%s\n" % (c["id"], r[1].hex()))
                    out.write("%s\tinvariant\tok\tshadow\t%s\n" % (c["id"], detail))
                else:
                    f = r[1]
                    opt = lambda v: "-" if v is None else str(v)
                    detail = "%s %s %s %s %s %s %s" % (f["code"], f["path"], f["actual_kind"], opt(f["limit"]), opt(f["observed"]),
                                                       opt(f["utf16_offset"]), base64.b64encode(f["expected"].encode("utf-8")).decode("ascii"))
                    out.write("%s\tinvariant\terror\tshadow\t%s\n" % (c["id"], detail))
    if dump_fh:
        dump_fh.close()
    print("shadow results cases=%d" % total)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
