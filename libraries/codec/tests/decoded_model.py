"""Decoded semantics, independent of codec_shadow and its encoding helpers.

Python's strict UTF-8/JSON reader and UTF-16BE replacement decoder are a
third implementation, not an oracle for the required wire spelling.
"""
import json


def typed(value):
    # Python considers True == 1; JSON does not. Preserve primitive identity
    # when comparing decoded trees, just as objects and arrays stay distinct.
    if type(value) is bool: return ("boolean", value)
    if type(value) is int: return ("integer", value)
    if isinstance(value, list): return [typed(v) for v in value]
    if isinstance(value, tuple): return tuple(typed(v) for v in value)
    return value


def text_model(spec, runs=False):
    if spec == "-":
        return ""
    if runs:
        raw = b"".join(bytes.fromhex(unit) * int(count)
                       for unit, count in (p.split(":") for p in spec.split(",")))
    else:
        raw = bytes.fromhex(spec)
    return raw.decode("utf-16-be", errors="replace")


def strict_decode_model(payload):
    def pairs(items):
        if len({k for k, _ in items}) != len(items):
            raise ValueError("duplicate key")
        return ("object", items)

    def reject(value):
        raise ValueError("out-of-domain JSON number " + value)
    return typed(json.loads(payload.decode("utf-8", errors="strict"),
                            object_pairs_hook=pairs, parse_float=reject, parse_constant=reject))


def program_model(program):
    stack = []
    for line in program:
        p = line.split(" "); op = p[0]
        if op == "null": stack.append(None)
        elif op == "bool": stack.append(p[1] == "true")
        elif op in ("int", "uint64"): stack.append(int(p[1]))
        elif op in ("text", "text-runs"):
            stack.append(text_model(p[1], op.endswith("-runs")))
        elif op in ("member", "member-runs"):
            value = stack.pop()
            stack.append(("member", text_model(p[1], op.endswith("-runs")), value))
        elif op == "member-index-repeat":
            value = stack.pop()
            stack.extend(("member", str(i), value) for i in range(int(p[1])))
        elif op == "dup": stack.append(stack[-1])
        elif op == "null-repeat": stack.extend([None] * int(p[1]))
        elif op in ("array", "object"):
            n = int(p[1]); items = stack[-n:] if n else []
            if n: del stack[-n:]
            stack.append(items if op == "array" else ("object", [(m[1], m[2]) for m in items]))
        else: raise ValueError("error-only or unknown model op " + op)
    if len(stack) != 1: raise ValueError("model stack shape")
    return typed(stack[0])
