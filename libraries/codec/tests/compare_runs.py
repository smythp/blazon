"""Fail-closed comparison of complete inventories, leg exits and byte evidence."""
import argparse
import hashlib
import os
import re
import sys
from decoded_model import strict_decode_model, program_model
from shadow.shadow_results import read_cases

ABSENT = "PRIMARY_ABSENT Blazon.Source.Codec.Phase3AbsentException: Blazon.Source.Codec Phase 3 has not been implemented:"

def read_results(path):
    rows = {}; header = None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if line.startswith("#"):
                if header is not None: raise ValueError("duplicate header")
                header = line
                continue
            if not line: continue
            parts = line.split("\t")
            if len(parts) != 5: raise ValueError("malformed row")
            cid, culture, kind, verdict, detail = parts
            if (cid, culture) in rows: raise ValueError("duplicate row")
            rows[cid, culture] = kind, verdict, detail
    if header is None or not rows: raise ValueError("no header/rows")
    return header, rows

strict_decode = strict_decode_model

def classify(rows):
    """Count verdict classes so an expected-red run can be told apart from a
    harness, fixture or assertion failure: a scaffold-only library yields
    'unexpected' verdicts whose detail carries the harness's origin-checked
    PRIMARY_ABSENT marker. A test-owned NotImplementedException is "other"."""
    classes = {"pass": 0, "fail": 0, "nie": 0, "other": 0}
    for _kind, verdict, detail in rows.values():
        if verdict == "pass":
            classes["pass"] += 1
        elif verdict == "unexpected":
            if _kind == "unexpected" and detail.startswith("PRIMARY_ABSENT Blazon.Source.Codec.Phase3AbsentException: Blazon.Source.Codec Phase 3 has not been implemented:"):
                classes["nie"] += 1
            else:
                classes["other"] += 1
        else:
            classes["fail"] += 1
    return classes



def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--shadow", required=True)
    parser.add_argument("--run", action="append", default=[])
    parser.add_argument("--dump", action="append", default=[])
    parser.add_argument("--leg", action="append", default=[])
    parser.add_argument("--vectors", action="append", default=[])
    parser.add_argument("--required-runs")
    parser.add_argument("--builtins", default=os.path.join(os.path.dirname(__file__), "builtin-inventory.txt"))
    parser.add_argument("--cultures", default="invariant")
    parser.add_argument("--min-cases", type=int, default=1)
    a = parser.parse_args(argv[1:])
    faults = []; semantic = []; classes = {}; results = {}
    def evidence(message): faults.append(message)
    def read(path):
        try: return read_results(path)
        except (OSError, ValueError) as e:
            evidence("evidence-missing/corrupt %s: %s" % (path, e)); return "", {}
    def mappings(values):
        out = {}
        for value in values:
            name, path = value.split("=", 1)
            if name in out: evidence("duplicate evidence name " + name)
            out[name] = path
        return out
    runs = mappings(a.run); dumps = mappings(a.dump); legs = mappings(a.leg)
    if not runs: evidence("no primary runs")
    if a.required_runs and set(runs) != set(a.required_runs.split(",")): evidence("required run inventory differs")
    cultures = a.cultures.split(",")
    if len(set(cultures)) != len(cultures): evidence("duplicate cultures")
    with open(a.builtins) as fh: builtin_ids = set(fh.read().splitlines())
    programs = {}; expectations = {}
    for path in a.vectors:
        for case in read_cases(path):
            if case["id"] in programs: evidence("duplicate input case " + case["id"])
            programs[case["id"]] = case["program"]
            expectations[case["id"]] = case["expect"]
    shadow_header, shadow = read(a.shadow)
    if not shadow_header.startswith("# mode=shadow"): evidence("shadow header differs")
    shadow_ids = {cid for cid, _ in shadow}
    if len(shadow_ids) < a.min_cases: evidence("insufficient shadow inventory")
    if set(shadow) != {(cid, "invariant") for cid in shadow_ids}: evidence("shadow cultures differ")
    if programs and set(programs) != shadow_ids: evidence("shadow/input inventory differs")
    if any(v[0] not in ("ok", "error") or v[1] != "shadow" for v in shadow.values()): evidence("invalid shadow verdict")
    for cid, expectation in expectations.items():
        kind, _, detail = shadow.get((cid, "invariant"), ("", "", ""))
        parts = expectation.split(" ")
        if parts[1] == "ok":
            payload = bytes.fromhex(parts[2]) if parts[2] != "-" else b""
            wanted = "sha256=%s size=%d" % (hashlib.sha256(payload).hexdigest(), len(payload))
            if kind != "ok" or detail != wanted: evidence("shadow/input bytes differ " + cid)
        elif parts[1] == "ok-size":
            if kind != "ok" or not re.fullmatch(r"sha256=[0-9a-f]{64} size=" + parts[2], detail): evidence("shadow/input size differs " + cid)
        elif kind != "error" or detail != " ".join(parts[2:]): evidence("shadow/input error differs " + cid)
    required = {(cid, c) for cid in shadow_ids | builtin_ids for c in cultures}
    for name, path in runs.items():
        header, rows = read(path); results[name] = rows
        host_headers = {"mono-dll": ("mode=dll", "runtime=mono"), "mono-source": ("mode=source", "runtime=mono"), "net8-source": ("mode=source", "runtime=dotnet")}
        if a.required_runs and name in host_headers and any(token not in header.split() for token in host_headers[name]):
            evidence(name + ": host/mode header differs")
        if set(rows) != required:
            evidence("%s: inventory missing=%r extra=%r" % (name, sorted(required-set(rows))[:5], sorted(set(rows)-required)[:5]))
        c = classes[name] = classify(rows)
        print("%s: verdicts pass=%d fail=%d unexpected-notimplemented=%d unexpected-other=%d rows=%d" %
              (name, c["pass"], c["fail"], c["nie"], c["other"], len(rows)))
        for (cid, culture), (kind, verdict, detail) in rows.items():
            absent = kind == "unexpected" and verdict == "unexpected" and detail.startswith(ABSENT)
            if not absent and verdict != "pass": semantic.append("%s %s/%s: %s %s" % (name,cid,culture,verdict,detail))
            if cid in builtin_ids and verdict == "pass" and (kind != "ok" or detail != "sha256=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 size=0"):
                semantic.append(name + ": invalid built-in success " + cid)
            if not absent and cid in shadow_ids and (kind, detail) != (shadow.get((cid,"invariant"), ("", "", ""))[0], shadow.get((cid,"invariant"), ("", "", ""))[2]):
                semantic.append("%s %s/%s: primary %s %s != shadow %r" % (name,cid,culture,kind,detail,shadow.get((cid,"invariant"))))
        if a.required_runs or legs:
            if name not in legs: evidence(name + ": missing leg status"); continue
            try:
                status, summary_path = legs[name].split(":",1)
                with open(summary_path) as fh: summary = fh.read()
                matches = re.findall(r"^summary cases=(\d+) passed=(\d+) failed=(\d+) unexpected=(\d+)$", summary, re.M)
                want = (len(rows), c["pass"], c["fail"], c["nie"]+c["other"])
                if len(matches) != 1 or tuple(map(int,matches[0])) != want: evidence(name + ": incomplete/mismatched summary")
                expected_exit = 1 if c["fail"]+c["nie"]+c["other"] else 0
                if int(status) != expected_exit: evidence(name + ": unexpected child exit=" + status)
            except (ValueError,OSError) as e: evidence(name + ": missing/corrupt leg " + str(e))
    if not dumps: evidence("missing dump evidence")
    if set(dumps) - set(runs): evidence("dump for unknown run")
    if runs and next(iter(runs)) not in dumps: evidence("first run dump missing")
    for name,path in dumps.items():
        rows = results.get(name, {})
        expected_dump = {cid for (cid,culture), value in rows.items() if cid in shadow_ids and culture == cultures[0] and value[0] == "ok"}
        seen = set()
        try:
            with open(path, encoding="ascii") as fh:
                for line in fh:
                    cid, data = line.rstrip("\n").split("\t")
                    if cid in seen: raise ValueError("duplicate dump id")
                    seen.add(cid); payload = bytes.fromhex(data)
                    detail = "sha256=%s size=%d" % (hashlib.sha256(payload).hexdigest(), len(payload))
                    if rows.get((cid,cultures[0]), ("","",""))[2] != detail: raise ValueError("dump/result hash mismatch " + cid)
                    decoded = strict_decode_model(payload)
                    if programs and decoded != program_model(programs[cid]): raise ValueError("decoded model mismatch " + cid)
            if seen != expected_dump: evidence(name + ": dump inventory differs")
        except (OSError,ValueError,KeyError,UnicodeError) as e: evidence(name + ": corrupt/missing dump " + str(e))
        print("%s: strict-decoded payload inventory=%d" % (name,len(seen)))
    absent = sum(c["nie"] for c in classes.values())
    if faults: category = "evidence/setup failure: NOT solely absent primary"
    elif semantic: category = "semantic failure: NOT solely absent primary"
    elif absent: category = "absent primary: complete evidence; exact scaffold exceptions only"
    else: category = "success"
    for p in faults[:30]: print("compare evidence failed: " + p)
    for p in semantic[:20]: print("compare semantic failed: " + p)
    print("compare cause = " + category)
    print("compare totals evidence=%d semantic=%d absent=%d" % (len(faults),len(semantic),absent))
    return 1 if faults or semantic or absent else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
