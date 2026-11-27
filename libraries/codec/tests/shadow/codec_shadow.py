"""Independent Python shadow of the Blazon.Source.Codec contract.

The model shares no helper, table or generated expectation with the C#
library it verifies. Text
is modelled as explicit UTF-16 code-unit lists so lone surrogates are
unambiguous; objects are ordered member lists, never dicts; integers are exact
Python ints. UTF-8 is hand-encoded here rather than taken from str.encode so
the scalar-to-byte policy is a second, independent derivation.

The shadow evaluates the same postfix vector program the C# harness runs, so
evaluation order (children before parents, members left to right) and therefore
error precedence are identical at the public boundary.
"""

MAX_ENCODED_BYTES = 1048576
MAX_DEPTH = 64
LONG_MIN = -(2 ** 63)
LONG_MAX = 2 ** 63 - 1
ULONG_MAX = 2 ** 64 - 1

EXPECTED_NON_NULL = "non-null CLR reference"
EXPECTED_INTEGER = "integer in [-9223372036854775808, 9223372036854775807]"
EXPECTED_KEY = "well-formed UTF-16 key"
EXPECTED_UNIQUE = "ordinal-unique object keys"
EXPECTED_DEPTH = "container depth <= 64"
EXPECTED_SIZE = "encoded UTF-8 bytes <= 1048576"


class ShadowError(Exception):
    """A codec.* domain failure with every diagnostic field pinned."""

    def __init__(self, code, path, expected, actual_kind, limit=None, observed=None, utf16_offset=None):
        Exception.__init__(self, "%s at %s" % (code, path))
        self.fields = {
            "code": code,
            "path": path,
            "expected": expected,
            "actual_kind": actual_kind,
            "limit": limit,
            "observed": observed,
            "utf16_offset": utf16_offset,
        }


class Node(object):
    __slots__ = ("kind", "token", "depth", "size", "children", "members")

    def __init__(self, kind, token=None, depth=0, size=0, children=None, members=None):
        self.kind = kind
        self.token = token
        self.depth = depth
        self.size = size
        self.children = children
        self.members = members


class Member(object):
    __slots__ = ("key_units", "key_token", "value")

    def __init__(self, key_units, key_token, value):
        self.key_units = tuple(key_units)
        self.key_token = key_token
        self.value = value


def _null_argument(path):
    return ShadowError("codec.null_argument", path, EXPECTED_NON_NULL, "null-reference")


def _utf8(scalar):
    if scalar < 0x80:
        return bytes((scalar,))
    if scalar < 0x800:
        return bytes((0xC0 | (scalar >> 6), 0x80 | (scalar & 0x3F)))
    if scalar < 0x10000:
        return bytes((0xE0 | (scalar >> 12), 0x80 | ((scalar >> 6) & 0x3F), 0x80 | (scalar & 0x3F)))
    return bytes((0xF0 | (scalar >> 18), 0x80 | ((scalar >> 12) & 0x3F),
                  0x80 | ((scalar >> 6) & 0x3F), 0x80 | (scalar & 0x3F)))


def _is_high(u):
    return 0xD800 <= u <= 0xDBFF


def _is_low(u):
    return 0xDC00 <= u <= 0xDFFF


def first_unpaired_surrogate(units):
    """Index of the first unpaired surrogate code unit, or None."""
    i = 0
    n = len(units)
    while i < n:
        u = units[i]
        if _is_high(u):
            if i + 1 < n and _is_low(units[i + 1]):
                i += 2
                continue
            return i
        if _is_low(u):
            return i
        i += 1
    return None


def _scalarize(units):
    """Yield (scalar, utf16_unit_count) with unpaired surrogates replaced by U+FFFD."""
    i = 0
    n = len(units)
    out = []
    while i < n:
        u = units[i]
        if _is_high(u):
            if i + 1 < n and _is_low(units[i + 1]):
                out.append((0x10000 + ((u - 0xD800) << 10) + (units[i + 1] - 0xDC00), 2))
                i += 2
                continue
            out.append((0xFFFD, 1))
        elif _is_low(u):
            out.append((0xFFFD, 1))
        else:
            out.append((u, 1))
        i += 1
    return out


_SHORT = {0x22: b'\\"', 0x5C: b"\\\\", 0x0A: b"\\n", 0x0D: b"\\r", 0x09: b"\\t"}


def _quoted_token(units, path):
    """Quoted, escaped UTF-8 token for a well-formed-or-replaced unit list.

    Enforces the character append quota (token UTF-16 length <= MAX, refusal
    observed MAX+1) and then the exact byte ceiling (refusal observed exact).
    """
    token = bytearray(b'"')
    token_units = 1
    for scalar, _ in _scalarize(units):
        if scalar in _SHORT:
            piece = _SHORT[scalar]
            piece_units = 2
        elif scalar < 0x20:
            piece = ("\\u%04x" % scalar).encode("ascii")
            piece_units = 6
        else:
            piece = _utf8(scalar)
            piece_units = 2 if scalar >= 0x10000 else 1
        if token_units + piece_units > MAX_ENCODED_BYTES:
            raise ShadowError("codec.size_limit", path, EXPECTED_SIZE, "text",
                              MAX_ENCODED_BYTES, MAX_ENCODED_BYTES + 1)
        token += piece
        token_units += piece_units
    if token_units + 1 > MAX_ENCODED_BYTES:
        raise ShadowError("codec.size_limit", path, EXPECTED_SIZE, "text",
                          MAX_ENCODED_BYTES, MAX_ENCODED_BYTES + 1)
    token += b'"'
    if len(token) > MAX_ENCODED_BYTES:
        raise ShadowError("codec.size_limit", path, EXPECTED_SIZE, "text",
                          MAX_ENCODED_BYTES, len(token))
    return bytes(token)


def null():
    return Node("null", b"null", 0, 4)


def boolean(value):
    token = b"true" if value else b"false"
    return Node("boolean", token, 0, len(token))


def integer(value):
    if not (LONG_MIN <= value <= LONG_MAX):
        raise ValueError("vector defect: Integer outside signed 64-bit range")
    token = str(value).encode("ascii")
    return Node("integer", token, 0, len(token))


def from_uint64(value):
    if not (0 <= value <= ULONG_MAX):
        raise ValueError("vector defect: FromUInt64 outside unsigned 64-bit range")
    if value > LONG_MAX:
        raise ShadowError("codec.integer_range", "$", EXPECTED_INTEGER, "uint64", LONG_MAX, None)
    return integer(value)


def text(units):
    if units is None:
        raise _null_argument("$")
    n = len(units)
    if n + 2 > MAX_ENCODED_BYTES:
        raise ShadowError("codec.size_limit", "$", EXPECTED_SIZE, "text", MAX_ENCODED_BYTES, n + 2)
    token = _quoted_token(units, "$")
    return Node("text", token, 0, len(token))


def member(key_units, value):
    if key_units is None:
        raise _null_argument("$.key")
    if value is None:
        raise _null_argument("$.value")
    n = len(key_units)
    if n + 2 > MAX_ENCODED_BYTES:
        raise ShadowError("codec.size_limit", "$.key", EXPECTED_SIZE, "text", MAX_ENCODED_BYTES, n + 2)
    bad = first_unpaired_surrogate(key_units)
    if bad is not None:
        raise ShadowError("codec.key_unicode", "$.key", EXPECTED_KEY, "text", None, None, bad)
    token = _quoted_token(key_units, "$.key")
    return Member(key_units, token, value)


def array(elements):
    if elements is None:
        raise _null_argument("$")
    n = len(elements)
    if n > 0 and 2 * n + 1 > MAX_ENCODED_BYTES:
        raise ShadowError("codec.size_limit", "$", EXPECTED_SIZE, "array", MAX_ENCODED_BYTES, 2 * n + 1)
    copy = list(elements)
    for i, child in enumerate(copy):
        if child is None:
            raise _null_argument("$[%d]" % i)
    depth = 1 + max([c.depth for c in copy] or [0])
    if depth > MAX_DEPTH:
        raise ShadowError("codec.depth_limit", "$", EXPECTED_DEPTH, "array", MAX_DEPTH, depth)
    size = 2 if n == 0 else 2 + (n - 1) + sum(c.size for c in copy)
    if size > MAX_ENCODED_BYTES:
        raise ShadowError("codec.size_limit", "$", EXPECTED_SIZE, "array", MAX_ENCODED_BYTES, size)
    return Node("array", None, depth, size, children=copy)


def obj(members):
    if members is None:
        raise _null_argument("$")
    n = len(members)
    if n > 0 and 5 * n + 1 > MAX_ENCODED_BYTES:
        raise ShadowError("codec.size_limit", "$", EXPECTED_SIZE, "object", MAX_ENCODED_BYTES, 5 * n + 1)
    copy = list(members)
    seen = set()
    for i, m in enumerate(copy):
        if m is None:
            raise _null_argument("$.members[%d]" % i)
        if m.key_units in seen:
            raise ShadowError("codec.duplicate_key", "$.members[%d].key" % i, EXPECTED_UNIQUE, "text")
        seen.add(m.key_units)
    depth = 1 + max([m.value.depth for m in copy] or [0])
    if depth > MAX_DEPTH:
        raise ShadowError("codec.depth_limit", "$", EXPECTED_DEPTH, "object", MAX_DEPTH, depth)
    if n == 0:
        size = 2
    else:
        size = 2 + (n - 1) + n + sum(len(m.key_token) + m.value.size for m in copy)
    if size > MAX_ENCODED_BYTES:
        raise ShadowError("codec.size_limit", "$", EXPECTED_SIZE, "object", MAX_ENCODED_BYTES, size)
    return Node("object", None, depth, size, members=copy)


def encode(node):
    """Iterative writer: explicit stack, no recursion, exact-size output."""
    if node is None:
        raise _null_argument("$")
    out = bytearray()
    stack = [("value", node)]
    while stack:
        tag, item = stack.pop()
        if tag == "raw":
            out += item
        elif tag == "value":
            if item.kind in ("null", "boolean", "integer", "text"):
                out += item.token
            elif item.kind == "array":
                out += b"["
                pieces = [("raw", b"]")]
                for i in range(len(item.children) - 1, -1, -1):
                    pieces.append(("value", item.children[i]))
                    if i > 0:
                        pieces.append(("raw", b","))
                stack.extend(pieces)
            else:
                out += b"{"
                pieces = [("raw", b"}")]
                for i in range(len(item.members) - 1, -1, -1):
                    m = item.members[i]
                    pieces.append(("value", m.value))
                    pieces.append(("raw", m.key_token + b":"))
                    if i > 0:
                        pieces.append(("raw", b","))
                stack.extend(pieces)
    if len(out) != node.size:
        raise AssertionError("shadow defect: cached size %d != written %d" % (node.size, len(out)))
    return bytes(out)


# ---------------------------------------------------------------------------
# Vector program interpreter. The program format is defined in
# libraries/codec/tests/vectors/FORMAT.md; the C# harness runs the same lines
# through the public factories.


def _units(hexstring):
    if hexstring == "-":
        return []
    if len(hexstring) % 4:
        raise ValueError("vector defect: odd UTF-16 hex %r" % hexstring)
    return [int(hexstring[i:i + 4], 16) for i in range(0, len(hexstring), 4)]


def _run_units(spec):
    units = []
    for piece in spec.split(","):
        unit, count = piece.split(":")
        units.extend([int(unit, 16)] * int(count))
    return units


def run_program(lines):
    """Evaluate program lines; return ("ok", bytes, size) or ("error", fields)."""
    stack = []
    try:
        for line in lines:
            parts = line.split(" ")
            op = parts[0]
            if op == "null":
                stack.append(null())
            elif op == "bool":
                stack.append(boolean(parts[1] == "true"))
            elif op == "int":
                stack.append(integer(int(parts[1])))
            elif op == "uint64":
                stack.append(from_uint64(int(parts[1])))
            elif op == "text":
                stack.append(text(_units(parts[1])))
            elif op == "text-null":
                stack.append(text(None))
            elif op == "text-runs":
                stack.append(text(_run_units(parts[1])))
            elif op == "member-runs":
                value = stack.pop()
                stack.append(member(_run_units(parts[1]), value))
            elif op == "member-nullvalue-runs":
                stack.append(member(_run_units(parts[1]), None))
            elif op == "member-nullkey-nullvalue":
                stack.append(member(None, None))
            elif op == "member-index-repeat":
                value = stack.pop()
                for i in range(int(parts[1])):
                    stack.append(member([ord(c) for c in str(i)], value))
            elif op == "dup":
                stack.append(stack[-1])
            elif op == "null-repeat":
                shared = null()
                for _ in range(int(parts[1])):
                    stack.append(shared)
            elif op == "member":
                value = stack.pop()
                stack.append(member(_units(parts[1]), value))
            elif op == "member-nullkey":
                value = stack.pop()
                stack.append(member(None, value))
            elif op == "member-nullvalue":
                stack.append(member(_units(parts[1]), None))
            elif op == "array":
                n = int(parts[1])
                items = stack[len(stack) - n:] if n else []
                del stack[len(stack) - n:]
                stack.append(array(items))
            elif op in ("array-params-null", "array-literal-null"):
                stack.append(array(None))
            elif op == "array-single-null":
                stack.append(array([None]))
            elif op == "array-x-null":
                x = stack.pop()
                stack.append(array([x, None]))
            elif op == "array-with-null":
                n, i = int(parts[1]), int(parts[2])
                items = stack[len(stack) - n:] if n else []
                del stack[len(stack) - n:]
                items.insert(i, None)
                stack.append(array(items))
            elif op == "object":
                n = int(parts[1])
                items = stack[len(stack) - n:] if n else []
                del stack[len(stack) - n:]
                stack.append(obj(items))
            elif op in ("object-params-null", "object-literal-null"):
                stack.append(obj(None))
            elif op in ("object-single-null", "object-var-null"):
                stack.append(obj([None]))
            elif op == "object-m-null":
                m = stack.pop()
                stack.append(obj([m, None]))
            elif op == "object-with-null":
                n, i = int(parts[1]), int(parts[2])
                items = stack[len(stack) - n:] if n else []
                del stack[len(stack) - n:]
                items.insert(i, None)
                stack.append(obj(items))
            elif op == "encode-null":
                encode(None)
                raise AssertionError("shadow defect: encode(None) returned")
            else:
                raise ValueError("vector defect: unknown op %r" % op)
        if len(stack) != 1:
            raise ValueError("vector defect: program left %d stack entries" % len(stack))
        root = stack[0]
        if isinstance(root, Member):
            return ("accepted-invalid-member", None)
        payload = encode(root)
        return ("ok", payload, root.size)
    except ShadowError as e:
        return ("error", e.fields)
