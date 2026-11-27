"""Generate codec vectors from the original datagram bytes when captures are available.

Set BLAZON_CODEC_CAPTURE_DIR to use a directory containing capture-manifest.json
and its seven capture logs. Check their counts, digests and encoding before
comparing with the committed inventory.
"""
import base64
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
EVIDENCE = os.environ.get("BLAZON_CODEC_CAPTURE_DIR",
                          os.path.join(REPO, "research", "source-kit-phase1", "evidence"))
SKIP_REASON = "optional codec capture corpus absent; set BLAZON_CODEC_CAPTURE_DIR to run capture checks"
MANIFEST = os.path.join(EVIDENCE, "capture-manifest.json")
FROZEN = os.path.join(HERE, "corpus-manifest.json")
CAPTURE_ORDER = ["campfire", "cooking", "dialogue", "look", "popup-input", "probe", "sheet"]
MAX_BYTES = 1048576
MAX_DEPTH = 64


class CorpusError(Exception):
    pass


class Pairs(list):
    """An ordered object, including {}, never confused with an array."""
    pass


def _pairs_hook(pairs):
    seen = set()
    for k, _ in pairs:
        if k in seen:
            raise CorpusError("duplicate object key %r in capture record" % k)
        seen.add(k)
    return Pairs(pairs)


def _reject_constant(name):
    raise CorpusError("nonfinite constant %s in capture record" % name)


def units_hex(s):
    out = []
    for ch in s:
        cp = ord(ch)
        if cp >= 0x10000:
            cp -= 0x10000
            out.append("%04x%04x" % (0xD800 + (cp >> 10), 0xDC00 + (cp & 0x3FF)))
        else:
            out.append("%04x" % cp)
    return "".join(out) or "-"


def to_program(value, prog):
    """Append postfix ops for a decoded value; return container depth."""
    if value is None:
        prog.append("null")
        return 0
    if value is True or value is False:
        prog.append("bool %s" % ("true" if value else "false"))
        return 0
    if isinstance(value, int):
        if not (-2 ** 63 <= value <= 2 ** 63 - 1):
            raise CorpusError("integer outside signed 64-bit range: %d" % value)
        prog.append("int %d" % value)
        return 0
    if isinstance(value, str):
        prog.append("text " + units_hex(value))
        return 0
    if isinstance(value, list) and not isinstance(value, Pairs):
        d = 0
        for item in value:
            d = max(d, to_program(item, prog))
        prog.append("array %d" % len(value))
        return d + 1
    if isinstance(value, Pairs):
        d = 0
        for k, v in value:
            if not isinstance(k, str):
                raise CorpusError("non-string key")
            d = max(d, to_program(v, prog))
            prog.append("member " + units_hex(k))
        prog.append("object %d" % len(value))
        return d + 1
    raise CorpusError("out-of-domain value type %s" % type(value).__name__)


def corpus_available():
    # An explicitly configured directory or any part of the corpus must be
    # validated. Only a checkout with no capture inputs can skip them.
    if "BLAZON_CODEC_CAPTURE_DIR" in os.environ:
        return True
    try:
        files = os.listdir(EVIDENCE)
    except FileNotFoundError:
        return False
    return ("capture-manifest.json" in files or
            any(name + "-attempts.jsonl" in files for name in CAPTURE_ORDER))


def load_manifest():
    with open(MANIFEST, "rb") as fh:
        entries = json.loads(fh.read().decode("utf-8"))
    by_name = {e["capture"]: e for e in entries}
    if sorted(by_name) != sorted(CAPTURE_ORDER):
        raise CorpusError("capture-manifest names differ from the seven expected captures")
    return by_name


def corpus_cases():
    manifest = load_manifest()
    cases = []
    per_capture = {}
    for name in CAPTURE_ORDER:
        entry = manifest[name]
        path = os.path.join(EVIDENCE, "%s-attempts.jsonl" % name)
        if not os.path.exists(path):
            raise CorpusError("missing capture file %s" % path)
        with open(path, "rb") as fh:
            data = fh.read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != entry["attempts_sha256"]:
            raise CorpusError("hash drift for %s: %s != manifest %s" % (name, digest, entry["attempts_sha256"]))
        lines = data.decode("utf-8").splitlines()
        if len(lines) != entry["attempts"]:
            raise CorpusError("count drift for %s: %d != manifest %d" % (name, len(lines), entry["attempts"]))
        max_depth = 0
        max_size = 0
        for idx, line in enumerate(lines, 1):
            record = json.loads(line)
            raw = base64.b64decode(record["raw_base64"], validate=True)
            if record.get("byte_length") != len(raw):
                raise CorpusError("%s attempt %d byte_length %r != %d" % (name, idx, record.get("byte_length"), len(raw)))
            if record.get("sha256") != hashlib.sha256(raw).hexdigest():
                raise CorpusError("%s attempt %d raw sha256 mismatch" % (name, idx))
            text = raw.decode("utf-8", errors="strict")
            value = json.loads(text, object_pairs_hook=_pairs_hook, parse_constant=_reject_constant,
                               parse_float=lambda s: (_ for _ in ()).throw(CorpusError("float %s in corpus" % s)))
            prog = []
            depth = to_program(value, prog)
            if depth > MAX_DEPTH:
                raise CorpusError("%s attempt %d depth %d exceeds 64" % (name, idx, depth))
            if len(raw) > MAX_BYTES:
                raise CorpusError("%s attempt %d size %d exceeds 1 MiB" % (name, idx, len(raw)))
            max_depth = max(max_depth, depth)
            max_size = max(max_size, len(raw))
            cases.append({
                "id": "corpus-%s-%03d" % (name, idx),
                "program": prog,
                "expect": ("ok", raw),
                "tags": ["corpus", name, record.get("outcome", "unknown")],
                "raw_sha256": record["sha256"],
            })
        per_capture[name] = {"attempts": len(lines), "max_depth": max_depth, "max_bytes": max_size,
                             "attempts_sha256": entry["attempts_sha256"]}
    if len(cases) != 412:
        raise CorpusError("corpus total %d != 412" % len(cases))
    frozen = {"total": len(cases), "captures": per_capture,
              "records": [{"id": c["id"], "raw_sha256": c["raw_sha256"], "bytes": len(c["expect"][1])} for c in cases]}
    if os.path.exists(FROZEN):
        with open(FROZEN, "rb") as fh:
            prior = json.loads(fh.read().decode("utf-8"))
        if prior != frozen:
            raise CorpusError("corpus drift: prepared corpus differs from frozen corpus-manifest.json")
    return cases


def main(argv):
    if len(argv) == 2 and argv[1] == "--freeze":
        if os.path.exists(FROZEN):
            raise SystemExit("refusing to overwrite frozen corpus-manifest.json; delete it deliberately first")
        cases = corpus_cases()
        manifest = load_manifest()
        frozen = {"total": len(cases), "captures": {}, "records": []}
        for name in CAPTURE_ORDER:
            subset = [c for c in cases if c["tags"][1] == name]
            frozen["captures"][name] = {"attempts": len(subset),
                                        "max_depth": max(_program_depth(c["program"]) for c in subset),
                                        "max_bytes": max(len(c["expect"][1]) for c in subset),
                                        "attempts_sha256": manifest[name]["attempts_sha256"]}
        frozen["records"] = [{"id": c["id"], "raw_sha256": c["raw_sha256"], "bytes": len(c["expect"][1])} for c in cases]
        with open(FROZEN, "w", encoding="ascii", newline="\n") as fh:
            json.dump(frozen, fh, indent=1, sort_keys=True)
            fh.write("\n")
        print(json.dumps({"frozen": FROZEN, "total": frozen["total"],
                          "captures": {k: v["attempts"] for k, v in frozen["captures"].items()}}))
        return
    if not corpus_available():
        print("SKIP: " + SKIP_REASON)
        return
    cases = corpus_cases()
    print(json.dumps({"total": len(cases), "max_bytes": max(len(c["expect"][1]) for c in cases)}))


def _program_depth(prog):
    stack = []
    for op in prog:
        parts = op.split(" ")
        if parts[0] in ("array", "object"):
            n = int(parts[1])
            children = stack[len(stack) - n:] if n else []
            del stack[len(stack) - n:]
            stack.append(1 + max(children or [0]))
        elif parts[0] == "member":
            pass
        else:
            stack.append(0)
    return stack[0]


if __name__ == "__main__":
    try:
        main(sys.argv)
    except CorpusError as e:
        print("corpus preparation failed: %s" % e, file=sys.stderr)
        sys.exit(2)
