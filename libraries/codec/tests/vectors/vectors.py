"""Hand-reviewed literal vectors for the codec contract.

The expected results were derived by hand. The baseline-compatible subset
was also checked against the production serializer. Expected bytes are byte
literals and expected errors list every diagnostic field.
Programs use the ops defined in FORMAT.md. Large inputs are expressed as runs
so the file stays readable; their expected sizes are arithmetic written here.
"""

MAX = 1048576
LONG_MAX = 9223372036854775807
LONG_MIN = -9223372036854775808

E_NONNULL = "non-null CLR reference"
E_INT = "integer in [-9223372036854775808, 9223372036854775807]"
E_KEY = "well-formed UTF-16 key"
E_UNIQUE = "ordinal-unique object keys"
E_DEPTH = "container depth <= 64"
E_SIZE = "encoded UTF-8 bytes <= 1048576"


def hx(s):
    """UTF-16 code units of a Python str as the vector hex form."""
    units = []
    for ch in s:
        cp = ord(ch)
        if cp >= 0x10000:
            cp -= 0x10000
            units.append(0xD800 + (cp >> 10))
            units.append(0xDC00 + (cp & 0x3FF))
        else:
            units.append(cp)
    return hu(units)


def hu(units):
    return "-" if not units else "".join("%04x" % u for u in units)


def runs(*pairs):
    return ",".join("%04x:%d" % (u, n) for u, n in pairs)


def err(code, path, actual, limit=None, observed=None, offset=None):
    expected = {
        "codec.null_argument": E_NONNULL,
        "codec.integer_range": E_INT,
        "codec.key_unicode": E_KEY,
        "codec.duplicate_key": E_UNIQUE,
        "codec.depth_limit": E_DEPTH,
        "codec.size_limit": E_SIZE,
    }[code]
    return ("error", {"code": code, "path": path, "expected": expected, "actual_kind": actual,
                      "limit": limit, "observed": observed, "utf16_offset": offset})


def ok(b):
    return ("ok", b)


V = []


def case(cid, program, expect, tags=(), legacy=None):
    V.append({"id": cid, "program": list(program), "expect": expect, "tags": list(tags), "legacy": legacy})


T = lambda s: "text " + hx(s)
M = lambda s: "member " + hx(s)

# --- scalars and tokens -----------------------------------------------------
case("null-root", ["null"], ok(b"null"), ["scalar", "baseline"], legacy=ok(b"null"))
case("bool-true", ["bool true"], ok(b"true"), ["scalar", "baseline"], legacy=ok(b"true"))
case("bool-false", ["bool false"], ok(b"false"), ["scalar", "baseline"], legacy=ok(b"false"))
case("int-zero", ["int 0"], ok(b"0"), ["integer", "baseline"], legacy=ok(b"0"))
case("int-neg-one", ["int -1"], ok(b"-1"), ["integer", "baseline"], legacy=ok(b"-1"))
case("int-min", ["int -9223372036854775808"], ok(b"-9223372036854775808"), ["integer", "baseline"], legacy=ok(b"-9223372036854775808"))
case("int-max", ["int 9223372036854775807"], ok(b"9223372036854775807"), ["integer", "baseline"], legacy=ok(b"9223372036854775807"))
case("int-2p53-plus-1", ["int 9007199254740993"], ok(b"9007199254740993"), ["integer", "baseline"], legacy=ok(b"9007199254740993"))
case("int-neg-2p53-plus-1", ["int -9007199254740993"], ok(b"-9007199254740993"), ["integer", "baseline"], legacy=ok(b"-9007199254740993"))
case("int-int32-min", ["int -2147483648"], ok(b"-2147483648"), ["integer", "baseline"], legacy=ok(b"-2147483648"))
case("int-uint32-max", ["int 4294967295"], ok(b"4294967295"), ["integer", "baseline"], legacy=ok(b"4294967295"))
case("int-leading-zero-free", ["int 1000000"], ok(b"1000000"), ["integer", "baseline"], legacy=ok(b"1000000"))
case("uint64-zero", ["uint64 0"], ok(b"0"), ["integer", "baseline"], legacy=ok(b"0"))
case("uint64-signed-max", ["uint64 9223372036854775807"], ok(b"9223372036854775807"), ["integer", "baseline"], legacy=ok(b"9223372036854775807"))
case("uint64-signed-max-plus-1", ["uint64 9223372036854775808"], err("codec.integer_range", "$", "uint64", LONG_MAX, None), ["integer", "error"], legacy=("error", "OverflowException"))
case("uint64-max", ["uint64 18446744073709551615"], err("codec.integer_range", "$", "uint64", LONG_MAX, None), ["integer", "error"], legacy=("error", "OverflowException"))

# --- text escaping and Unicode ---------------------------------------------
case("text-empty", ["text -"], ok(b'""'), ["text", "baseline"], legacy=ok(b'""'))
case("text-ascii", [T("abc")], ok(b'"abc"'), ["text", "baseline"], legacy=ok(b'"abc"'))
case("text-quote-backslash", [T('a"b\\c')], ok(b'"a\\"b\\\\c"'), ["text", "escape", "baseline"], legacy=ok(b'"a\\"b\\\\c"'))
case("text-short-escapes", [T("\n\r\t")], ok(b'"\\n\\r\\t"'), ["text", "escape", "baseline"], legacy=ok(b'"\\n\\r\\t"'))
case("text-backspace-formfeed", [T("\b\f")], ok(b'"\\u0008\\u000c"'), ["text", "escape", "baseline"], legacy=ok(b'"\\u0008\\u000c"'))
case("text-nul", [T("a\x00b")], ok(b'"a\\u0000b"'), ["text", "escape", "baseline"], legacy=ok(b'"a\\u0000b"'))
case("text-all-c0", ["text " + hu(list(range(0, 32)))],
     ok(b'"\\u0000\\u0001\\u0002\\u0003\\u0004\\u0005\\u0006\\u0007\\u0008\\t\\n\\u000b\\u000c\\r\\u000e\\u000f'
        b'\\u0010\\u0011\\u0012\\u0013\\u0014\\u0015\\u0016\\u0017\\u0018\\u0019\\u001a\\u001b\\u001c\\u001d\\u001e\\u001f"'),
     ["text", "escape", "baseline"],
     legacy=ok(b'"\\u0000\\u0001\\u0002\\u0003\\u0004\\u0005\\u0006\\u0007\\u0008\\t\\n\\u000b\\u000c\\r\\u000e\\u000f'
               b'\\u0010\\u0011\\u0012\\u0013\\u0014\\u0015\\u0016\\u0017\\u0018\\u0019\\u001a\\u001b\\u001c\\u001d\\u001e\\u001f"'))
case("text-probe-escapes", [T('"\\\n\r\t\b\f\x00')], ok(b'"\\"\\\\\\n\\r\\t\\u0008\\u000c\\u0000"'), ["text", "escape", "baseline"], legacy=ok(b'"\\"\\\\\\n\\r\\t\\u0008\\u000c\\u0000"'))
case("text-slash-literal", [T("/")], ok(b'"/"'), ["text", "baseline"], legacy=ok(b'"/"'))
case("text-del", [T("\x7f")], ok(b'"\x7f"'), ["text", "unicode", "baseline"], legacy=ok(b'"\x7f"'))
case("text-u0080", [T("\x80")], ok(b'"\xc2\x80"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xc2\x80"'))
case("text-u0085", [T("\x85")], ok(b'"\xc2\x85"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xc2\x85"'))
case("text-u07ff", [T("߿")], ok(b'"\xdf\xbf"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xdf\xbf"'))
case("text-u0800", [T("ࠀ")], ok(b'"\xe0\xa0\x80"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xe0\xa0\x80"'))
case("text-line-separators", [T("  ")], ok(b'"\xe2\x80\xa8\xe2\x80\xa9"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xe2\x80\xa8\xe2\x80\xa9"'))
case("text-feff-is-text", [T("﻿a")], ok(b'"\xef\xbb\xbfa"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xef\xbb\xbfa"'))
case("text-fffd-literal", [T("�")], ok(b'"\xef\xbf\xbd"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xef\xbf\xbd"'))
case("text-uffff-noncharacter", [T("￿")], ok(b'"\xef\xbf\xbf"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xef\xbf\xbf"'))
case("text-u10000", [T("\U00010000")], ok(b'"\xf0\x90\x80\x80"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xf0\x90\x80\x80"'))
case("text-u1f600", [T("\U0001f600")], ok(b'"\xf0\x9f\x98\x80"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xf0\x9f\x98\x80"'))
case("text-u10ffff", [T("\U0010ffff")], ok(b'"\xf4\x8f\xbf\xbf"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xf4\x8f\xbf\xbf"'))
case("text-bmp-mixed", [T("é中")], ok(b'"\xc3\xa9\xe4\xb8\xad"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xc3\xa9\xe4\xb8\xad"'))
case("text-nfc-vs-nfd-distinct", [T("éé")], ok(b'"\xc3\xa9e\xcc\x81"'), ["text", "unicode", "baseline"], legacy=ok(b'"\xc3\xa9e\xcc\x81"'))
case("text-pair-a-b", [T("a\U0001f600b")], ok(b'"a\xf0\x9f\x98\x80b"'), ["text", "surrogate", "baseline"], legacy=ok(b'"a\xf0\x9f\x98\x80b"'))
case("text-lone-high", ["text 0061d8000062"], ok(b'"a\xef\xbf\xbdb"'), ["text", "surrogate", "baseline"], legacy=ok(b'"a\xef\xbf\xbdb"'))
case("text-lone-low", ["text 0061dc000062"], ok(b'"a\xef\xbf\xbdb"'), ["text", "surrogate", "baseline"], legacy=ok(b'"a\xef\xbf\xbdb"'))
case("text-high-high-low", ["text d800d800dc00"], ok(b'"\xef\xbf\xbd\xf0\x90\x80\x80"'), ["text", "surrogate", "baseline"], legacy=ok(b'"\xef\xbf\xbd\xf0\x90\x80\x80"'))
case("text-low-high-low", ["text dc00d800dc00"], ok(b'"\xef\xbf\xbd\xf0\x90\x80\x80"'), ["text", "surrogate", "baseline"], legacy=ok(b'"\xef\xbf\xbd\xf0\x90\x80\x80"'))
case("text-high-low-low", ["text d800dc00dc00"], ok(b'"\xf0\x90\x80\x80\xef\xbf\xbd"'), ["text", "surrogate", "baseline"], legacy=ok(b'"\xf0\x90\x80\x80\xef\xbf\xbd"'))
case("text-low-high", ["text dc00d800"], ok(b'"\xef\xbf\xbd\xef\xbf\xbd"'), ["text", "surrogate", "baseline"], legacy=ok(b'"\xef\xbf\xbd\xef\xbf\xbd"'))
case("text-trailing-high", ["text 0061d800"], ok(b'"a\xef\xbf\xbd"'), ["text", "surrogate", "baseline"], legacy=ok(b'"a\xef\xbf\xbd"'))
case("text-leading-low", ["text dfff0061"], ok(b'"\xef\xbf\xbda"'), ["text", "surrogate", "baseline"], legacy=ok(b'"\xef\xbf\xbda"'))
case("text-high-range-ends", ["text d800dbff"], ok(b'"\xef\xbf\xbd\xef\xbf\xbd"'), ["text", "surrogate", "baseline"], legacy=ok(b'"\xef\xbf\xbd\xef\xbf\xbd"'))
case("text-low-range-ends", ["text dc00dfff"], ok(b'"\xef\xbf\xbd\xef\xbf\xbd"'), ["text", "surrogate", "baseline"], legacy=ok(b'"\xef\xbf\xbd\xef\xbf\xbd"'))
case("text-pair-extremes", ["text d800dc00dbffdfff"], ok(b'"\xf0\x90\x80\x80\xf4\x8f\xbf\xbf"'), ["text", "surrogate", "baseline"], legacy=ok(b'"\xf0\x90\x80\x80\xf4\x8f\xbf\xbf"'))
case("text-u-escape-literal-chars", [T("\\u0061")], ok(b'"\\\\u0061"'), ["text", "escape", "baseline"], legacy=ok(b'"\\\\u0061"'))
case("text-null-ref", ["text-null"], err("codec.null_argument", "$", "null-reference"), ["text", "null", "error"], legacy=ok(b"null"))

# --- containers, order, punctuation -----------------------------------------
case("array-empty", ["array 0"], ok(b"[]"), ["array", "baseline"], legacy=ok(b"[]"))
case("object-empty", ["object 0"], ok(b"{}"), ["object", "baseline"], legacy=ok(b"{}"))
case("array-null-element", ["null", "array 1"], ok(b"[null]"), ["array", "null", "baseline"], legacy=ok(b"[null]"))
case("array-mixed", ["int 1", T("x"), "bool true", "null", "array 4"], ok(b'[1,"x",true,null]'), ["array", "baseline"], legacy=ok(b'[1,"x",true,null]'))
case("array-nested-empty", ["array 0", "object 0", "array 2"], ok(b"[[],{}]"), ["array", "baseline"], legacy=ok(b"[[],{}]"))
case("object-json-null-value", ["null", M("x"), "object 1"], ok(b'{"x":null}'), ["object", "null", "baseline"], legacy=ok(b'{"x":null}'))
case("object-order-z-a", ["int 1", M("z"), "int 2", M("a"), "object 2"], ok(b'{"z":1,"a":2}'), ["object", "order", "baseline"], legacy=ok(b'{"z":1,"a":2}'))
case("object-order-mixed-scripts", ["int 1", M("b"), "int 2", M("\U0001f600"), "int 3", M("a"), "object 3"],
     ok(b'{"b":1,"\xf0\x9f\x98\x80":2,"a":3}'), ["object", "order", "baseline"], legacy=ok(b'{"b":1,"\xf0\x9f\x98\x80":2,"a":3}'))
case("object-key-escapes", ["int 1", M('"\\\n\x00'), "object 1"], ok(b'{"\\"\\\\\\n\\u0000":1}'), ["object", "key", "baseline"], legacy=ok(b'{"\\"\\\\\\n\\u0000":1}'))
case("object-key-empty", ["int 1", "member -", "object 1"], ok(b'{"":1}'), ["object", "key", "baseline"], legacy=ok(b'{"":1}'))
case("object-key-nul-only", ["int 1", M("\x00"), "object 1"], ok(b'{"\\u0000":1}'), ["object", "key", "baseline"], legacy=ok(b'{"\\u0000":1}'))
case("object-key-noncharacter", ["int 1", M("￿"), "object 1"], ok(b'{"\xef\xbf\xbf":1}'), ["object", "key", "baseline"], legacy=ok(b'{"\xef\xbf\xbf":1}'))
case("object-key-pair", ["int 1", M("a\U0001f600b"), "object 1"], ok(b'{"a\xf0\x9f\x98\x80b":1}'), ["object", "key", "baseline"], legacy=ok(b'{"a\xf0\x9f\x98\x80b":1}'))
case("object-key-escape-looking-not-a", ["int 1", M("\\u0061"), "int 2", M("a"), "object 2"], ok(b'{"\\\\u0061":1,"a":2}'), ["object", "key", "order", "baseline"], legacy=ok(b'{"\\\\u0061":1,"a":2}'))
case("object-keys-nfc-nfd-distinct", ["int 1", M("é"), "int 2", M("é"), "object 2"], ok(b'{"\xc3\xa9":1,"e\xcc\x81":2}'), ["object", "key", "baseline"], legacy=ok(b'{"\xc3\xa9":1,"e\xcc\x81":2}'))
case("object-keys-case-distinct", ["int 1", M("a"), "int 2", M("A"), "object 2"], ok(b'{"a":1,"A":2}'), ["object", "key", "baseline"], legacy=ok(b'{"a":1,"A":2}'))
case("object-keys-turkish-i-distinct", ["int 1", M("i"), "int 2", M("I"), "int 3", M("ı"), "int 4", M("İ"), "object 4"],
     ok(b'{"i":1,"I":2,"\xc4\xb1":3,"\xc4\xb0":4}'), ["object", "key", "culture", "baseline"], legacy=ok(b'{"i":1,"I":2,"\xc4\xb1":3,"\xc4\xb0":4}'))
case("object-keys-empty-and-nul-distinct", ["int 1", "member -", "int 2", M("\x00"), "object 2"], ok(b'{"":1,"\\u0000":2}'), ["object", "key", "baseline"], legacy=ok(b'{"":1,"\\u0000":2}'))
case("nested-depth-3", ["int 1", "array 1", M("a"), "object 1", "array 1"], ok(b'[{"a":[1]}]'), ["depth", "baseline"], legacy=ok(b'[{"a":[1]}]'))
case("transaction-shape", [T("transaction"), M("type"), "int 7", M("sequence"), T("talk"), M("op"), "int -1", M("focus"), "object 2", "array 1", M("operations"), "object 3"],
     ok(b'{"type":"transaction","sequence":7,"operations":[{"op":"talk","focus":-1}]}'), ["object", "baseline"],
     legacy=ok(b'{"type":"transaction","sequence":7,"operations":[{"op":"talk","focus":-1}]}'))

# --- duplicate and invalid keys ----------------------------------------------
case("dup-key-second", ["int 1", M("x"), "int 2", M("x"), "object 2"], err("codec.duplicate_key", "$.members[1].key", "text"), ["object", "key", "error"], legacy=ok(b'{"x":1,"x":2}'))
case("dup-key-third-of-three", ["int 1", M("a"), "int 2", M("b"), "int 3", M("a"), "object 3"], err("codec.duplicate_key", "$.members[2].key", "text"), ["object", "key", "error"])
case("dup-key-empty", ["int 1", "member -", "int 2", "member -", "object 2"], err("codec.duplicate_key", "$.members[1].key", "text"), ["object", "key", "error"])
case("dup-key-supplementary", ["int 1", M("\U0001f600"), "int 2", M("\U0001f600"), "object 2"], err("codec.duplicate_key", "$.members[1].key", "text"), ["object", "key", "error"])
case("dup-key-reports-first-duplicate-not-later-null", ["int 1", M("x"), "int 2", M("x"), "object-with-null 2 2"], err("codec.duplicate_key", "$.members[1].key", "text"), ["object", "key", "precedence", "error"])
case("null-member-before-duplicate", ["int 1", M("x"), "int 2", M("x"), "object-with-null 2 1"], err("codec.null_argument", "$.members[1]", "null-reference"), ["object", "null", "precedence", "error"])
case("key-lone-high", ["int 1", "member 0061d800", "object 1"], err("codec.key_unicode", "$.key", "text", None, None, 1), ["key", "surrogate", "error"], legacy=ok(b'{"a\xef\xbf\xbd":1}'))
case("key-lone-low-first", ["int 1", "member dc000061", "object 1"], err("codec.key_unicode", "$.key", "text", None, None, 0), ["key", "surrogate", "error"])
case("key-high-high-low-offset-0", ["int 1", "member d800d800dc00", "object 1"], err("codec.key_unicode", "$.key", "text", None, None, 0), ["key", "surrogate", "error"])
case("key-pair-then-lone-offset-2", ["int 1", "member d83dde00dbff", "object 1"], err("codec.key_unicode", "$.key", "text", None, None, 2), ["key", "surrogate", "error"])
case("key-invalid-collision-rejected-not-merged", ["int 1", "member d800", "int 2", "member dc00", "object 2"], err("codec.key_unicode", "$.key", "text", None, None, 0), ["key", "surrogate", "error"], legacy=ok(b'{"\xef\xbf\xbd":1,"\xef\xbf\xbd":2}'))
case("key-valid-pair-accepted", ["int 1", "member d800dc00", "object 1"], ok(b'{"\xf0\x90\x80\x80":1}'), ["key", "surrogate", "baseline"], legacy=ok(b'{"\xf0\x90\x80\x80":1}'))
case("value-lone-surrogate-not-key-error", ["text d800", M("k"), "object 1"], ok(b'{"k":"\xef\xbf\xbd"}'), ["text", "surrogate", "baseline"], legacy=ok(b'{"k":"\xef\xbf\xbd"}'))

# --- null-reference call shapes ---------------------------------------------
case("array-params-null", ["array-params-null"], err("codec.null_argument", "$", "null-reference"), ["null", "shape", "error"])
case("array-literal-null", ["array-literal-null"], err("codec.null_argument", "$", "null-reference"), ["null", "shape", "error"])
case("array-single-null", ["array-single-null"], err("codec.null_argument", "$[0]", "null-reference"), ["null", "shape", "error"])
case("array-x-null", ["int 1", "array-x-null"], err("codec.null_argument", "$[1]", "null-reference"), ["null", "shape", "error"])
case("array-explicit-null-child", ["int 1", "int 2", "array-with-null 2 1"], err("codec.null_argument", "$[1]", "null-reference"), ["null", "shape", "error"], legacy=ok(b"[1,null,2]"))
case("array-explicit-null-first", ["int 1", "array-with-null 1 0"], err("codec.null_argument", "$[0]", "null-reference"), ["null", "shape", "error"])
case("object-params-null", ["object-params-null"], err("codec.null_argument", "$", "null-reference"), ["null", "shape", "error"])
case("object-literal-null", ["object-literal-null"], err("codec.null_argument", "$", "null-reference"), ["null", "shape", "error"])
case("object-single-null", ["object-single-null"], err("codec.null_argument", "$.members[0]", "null-reference"), ["null", "shape", "error"])
case("object-var-null", ["object-var-null"], err("codec.null_argument", "$.members[0]", "null-reference"), ["null", "shape", "error"])
case("object-m-null", ["int 1", M("m"), "object-m-null"], err("codec.null_argument", "$.members[1]", "null-reference"), ["null", "shape", "error"])
case("object-explicit-null-member", ["int 1", M("a"), "int 2", M("b"), "object-with-null 2 1"], err("codec.null_argument", "$.members[1]", "null-reference"), ["null", "shape", "error"])
case("member-null-key", ["null", "member-nullkey"], err("codec.null_argument", "$.key", "null-reference"), ["null", "shape", "error"])
case("member-null-value", ["member-nullvalue " + hx("x")], err("codec.null_argument", "$.value", "null-reference"), ["null", "shape", "error"], legacy=ok(b'{"x":null}'))
case("member-null-key-and-value-reports-key", ["member-nullkey-nullvalue"], err("codec.null_argument", "$.key", "null-reference"), ["null", "precedence", "error"])
case("encode-null", ["encode-null"], err("codec.null_argument", "$", "null-reference"), ["null", "shape", "error"], legacy=ok(b"null"))

# --- depth --------------------------------------------------------------------
case("depth-64-arrays", ["int 1"] + ["array 1"] * 64, ok(b"[" * 64 + b"1" + b"]" * 64), ["depth", "boundary"])
case("depth-64-empty-array-root", ["array 0"] + ["array 1"] * 63, ok(b"[" * 64 + b"]" * 64), ["depth", "boundary"])
case("depth-65-arrays", ["int 1"] + ["array 1"] * 65, err("codec.depth_limit", "$", "array", 64, 65), ["depth", "boundary", "error"])
case("depth-65-object-wrapper", ["int 1"] + ["array 1"] * 64 + [M("k"), "object 1"], err("codec.depth_limit", "$", "object", 64, 65), ["depth", "boundary", "error"])
case("depth-64-objects", ["int 1"] + [M("k"), "object 1"] * 64, ok(b'{"k":' * 64 + b"1" + b"}" * 64), ["depth", "boundary"])
case("depth-65-objects", ["int 1"] + [M("k"), "object 1"] * 65, err("codec.depth_limit", "$", "object", 64, 65), ["depth", "boundary", "error"])
case("depth-keys-do-not-count", ["int 1"] + [M("kkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkk"), "object 1"] + ["array 1"] * 63,
     ok(b"[" * 63 + b'{"' + b"k" * 100 + b'":1}' + b"]" * 63), ["depth", "boundary"])
case("depth-uses-max-child", ["int 1"] + ["array 1"] * 63 + ["int 2", "array 2"], ok(b"[" + b"[" * 63 + b"1" + b"]" * 63 + b",2]"), ["depth", "boundary"])
case("depth-uses-max-child-refused", ["int 2", "int 1"] + ["array 1"] * 64 + ["array 2"], err("codec.depth_limit", "$", "array", 64, 65), ["depth", "boundary", "error"])
case("depth-much-deeper-fails-at-65", ["int 1"] + ["array 1"] * 10000, err("codec.depth_limit", "$", "array", 64, 65), ["depth", "iterative", "error"])
case("depth-before-size", ["text-runs 0061:1048446"] + ["array 1"] * 65, err("codec.depth_limit", "$", "array", 64, 65), ["depth", "precedence", "error"])

# --- size: text tokens ------------------------------------------------------------
case("size-ascii-limit-minus-1", ["text-runs 0061:1048573"], ok(b'"' + b"a" * 1048573 + b'"'), ["size", "boundary"])
case("size-ascii-limit", ["text-runs 0061:1048574"], ok(b'"' + b"a" * 1048574 + b'"'), ["size", "boundary"])
case("size-ascii-limit-plus-1-length-bound", ["text-runs 0061:1048575"], err("codec.size_limit", "$", "text", MAX, 1048577), ["size", "boundary", "error"])
case("size-ascii-way-over-length-bound", ["text-runs 0061:2000000"], err("codec.size_limit", "$", "text", MAX, 2000002), ["size", "boundary", "error"])
case("size-quote-escape-quota", ["text-runs 0022:524288"], err("codec.size_limit", "$", "text", MAX, 1048577), ["size", "quota", "error"])
case("size-quote-escape-at-limit", ["text-runs 0022:524287"], ok(b'"' + b'\\"' * 524287 + b'"'), ["size", "boundary"])
case("size-u0001-escape-at-limit-minus-2", ["text-runs 0001:174762"], ok(b'"' + b"\\u0001" * 174762 + b'"'), ["size", "boundary"])
case("size-u0001-escape-quota", ["text-runs 0001:174763"], err("codec.size_limit", "$", "text", MAX, 1048577), ["size", "quota", "error"])
case("size-two-byte-exact-over", ["text-runs 00e9:524288"], err("codec.size_limit", "$", "text", MAX, 1048578), ["size", "multibyte", "error"])
case("size-two-byte-at-limit", ["text-runs 00e9:524287"], ok(b'"' + b"\xc3\xa9" * 524287 + b'"'), ["size", "boundary"])
case("size-three-byte-exact-over", ["text-runs 4e2d:349526"], err("codec.size_limit", "$", "text", MAX, 1048580), ["size", "multibyte", "error"])
case("size-replacement-exact-over", ["text-runs d800:349526"], err("codec.size_limit", "$", "text", MAX, 1048580), ["size", "replacement", "error"])
case("size-replacement-at-limit-minus-2", ["text-runs d800:349524"], ok(b'"' + b"\xef\xbf\xbd" * 349524 + b'"'), ["size", "boundary"])
case("size-four-byte-exact-over", ["text-runs d83d:1,de00:1," + "d83d:1,de00:1," * 262143 + "0061:1"], err("codec.size_limit", "$", "text", MAX, 1048579), ["size", "multibyte", "error"])
case("size-pairs-at-limit-minus-2", ["text-runs " + ",".join(["d83d:1,de00:1"] * 262143)], ok(b'"' + b"\xf0\x9f\x98\x80" * 262143 + b'"'), ["size", "boundary"])

# Exact mixed-run boundaries: wire expectations derived from fixed UTF-8 literals.
for _name, _runs, _wire in (
    ("two-byte", "00e9:524286", b"\xc3\xa9" * 524286),
    ("three-byte", "4e2d:349524", b"\xe4\xb8\xad" * 349524),
    ("replacement", "d800:349524", b"\xef\xbf\xbd" * 349524),
    ("four-byte", ",".join(["d83d:1,de00:1"] * 262143), b"\xf0\x9f\x98\x80" * 262143),
    ("escape", "0001:174762", b"\\u0001" * 174762),
):
    for _delta, _suffix in ((-1, "minus-1"), (0, "limit"), (1, "plus-1")):
        _size = MAX + _delta
        _ascii = _size - 2 - len(_wire)
        _program = _runs + ",0061:" + str(_ascii)
        case("size-" + _name + "-mixed-" + _suffix, ["text-runs " + _program],
             ok(b'"' + _wire + b"a" * _ascii + b'"') if _delta <= 0 else err("codec.size_limit", "$", "text", MAX, _size),
             ["size", "boundary", "mixed"])
        if _name != "replacement":
            # A legal standalone member token can exceed the eventual object's
            # limit: that later aggregate refusal must have the root path/kind.
            case("size-key-" + _name + "-mixed-" + _suffix,
                 ["int 0", "member-runs " + _program, "object 1"],
                 err("codec.size_limit", "$", "object", MAX, _size + 4) if _delta <= 0
                 else err("codec.size_limit", "$.key", "text", MAX, _size),
                 ["size", "boundary", "key"])
case("size-opening-quote-quota", ["text-runs 0061:1048572,000a:1,00e9:1"],
     err("codec.size_limit", "$", "text", MAX, 1048577), ["size", "quota", "error"])
case("null-before-depth", ["int 0"] + ["array 1"] * 64 + ["array-with-null 1 1"],
     err("codec.null_argument", "$[1]", "null-reference"), ["depth", "precedence"])
case("duplicate-before-depth", ["int 0"] + ["array 1"] * 64 + [M("k"), "null", M("k"), "object 2"],
     err("codec.duplicate_key", "$.members[1].key", "text"), ["depth", "precedence"])
case("member-null-before-depth", ["int 0"] + ["array 1"] * 64 + [M("k"), "object-with-null 1 1"],
     err("codec.null_argument", "$.members[1]", "null-reference"), ["depth", "precedence"])

# --- size: keys ---------------------------------------------------------------------
case("size-key-length-bound", ["int 1", "member-runs 0061:1048575"], err("codec.size_limit", "$.key", "text", MAX, 1048577), ["size", "key", "error"])
case("size-key-quota", ["int 1", "member-runs 0022:524288"], err("codec.size_limit", "$.key", "text", MAX, 1048577), ["size", "key", "quota", "error"])
case("size-key-exact-over", ["int 1", "member-runs 00e9:524288"], err("codec.size_limit", "$.key", "text", MAX, 1048578), ["size", "key", "multibyte", "error"])
case("size-key-null-value-before-length", ["member-nullvalue-runs 0061:1048575"], err("codec.null_argument", "$.value", "null-reference"), ["size", "key", "precedence", "error"])
case("size-key-length-before-unicode", ["int 1", "member-runs d800:1048575"], err("codec.size_limit", "$.key", "text", MAX, 1048577), ["size", "key", "precedence", "error"])
case("size-key-unicode-before-quota", ["int 1", "member-runs 0022:524288,d800:1"], err("codec.key_unicode", "$.key", "text", None, None, 524288), ["size", "key", "precedence", "error"])

# --- size: aggregates -------------------------------------------------------------
case("size-array-one-max-text", ["text-runs 0061:1048572", "array 1"], ok(b'["' + b"a" * 1048572 + b'"]'), ["size", "aggregate", "boundary"])
case("size-array-brackets-overflow", ["text-runs 0061:1048573", "array 1"], err("codec.size_limit", "$", "array", MAX, 1048577), ["size", "aggregate", "error"])
case("size-array-comma-overflow", ["text-runs 0061:524286", "text-runs 0061:524284", "array 2"], err("codec.size_limit", "$", "array", MAX, 1048577), ["size", "aggregate", "error"])
case("size-array-two-fit", ["text-runs 0061:524284", "text-runs 0061:524285", "array 2"], ok(b'["' + b"a" * 524284 + b'","' + b"a" * 524285 + b'"]'), ["size", "aggregate", "boundary"])
case("size-object-key-and-value-each-fit", ["text-runs 0061:524286", "member-runs 0062:524286", "object 1"], err("codec.size_limit", "$", "object", MAX, 1048579), ["size", "aggregate", "error"])
case("size-object-key-and-value-fit-together", ["text-runs 0061:524284", "member-runs 0062:524285", "object 1"], ok(b'{"' + b"b" * 524285 + b'":"' + b"a" * 524284 + b'"}'), ["size", "aggregate", "boundary"])
case("size-object-colon-overflow", ["text-runs 0061:524285", "member-runs 0062:524285", "object 1"], err("codec.size_limit", "$", "object", MAX, 1048577), ["size", "aggregate", "error"])
case("size-shared-subtree-pair-over", ["text-runs 0061:524285", "dup", "array 2"], err("codec.size_limit", "$", "array", MAX, 1048577), ["size", "dag", "error"])
case("size-shared-subtree-pair-fit", ["text-runs 0061:524284", "dup", "array 2"], ok(b'["' + b"a" * 524284 + b'","' + b"a" * 524284 + b'"]'), ["size", "dag", "boundary"])
case("size-valid-subtree-fails-in-envelope", ["text-runs 0061:1048570", "array 1", M("k"), "object 1"], err("codec.size_limit", "$", "object", MAX, 1048580), ["size", "aggregate", "error"])
case("size-aggregate-observed-exceeds-int32",
     ["text-runs 0061:1048574"] + ["dup"] * 4095 + ["array 4096"],
     err("codec.size_limit", "$", "array", MAX, 4294971393),
     ["size", "aggregate", "checked-long", "error"])


def _dag_sizes():
    s = [3]
    for _ in range(20):
        s.append(2 + 1 + 2 * s[-1])
    return s


_DAG = _dag_sizes()
_DAG_FAIL_LEVEL = next(i for i, v in enumerate(_DAG) if v > MAX)
case("size-dag-doubling-refused", ["text 0061"] + ["dup", "array 2"] * _DAG_FAIL_LEVEL,
     err("codec.size_limit", "$", "array", MAX, _DAG[_DAG_FAIL_LEVEL]), ["size", "dag", "error"])
case("size-dag-doubling-fits", ["text 0061"] + ["dup", "array 2"] * (_DAG_FAIL_LEVEL - 1),
     ("ok-size", _DAG[_DAG_FAIL_LEVEL - 1]), ["size", "dag", "boundary"])

# count-based early bounds
case("size-array-count-bound", ["null-repeat 524288", "array 524288"], err("codec.size_limit", "$", "array", MAX, 1048577), ["size", "bound", "error"])
case("size-array-count-bound-passes-then-exact", ["null-repeat 524287", "array 524287"], err("codec.size_limit", "$", "array", MAX, 2 + 524286 + 4 * 524287), ["size", "bound", "error"])
case("size-array-count-bound-null-child-after-bound", ["null-repeat 524287", "array-with-null 524287 0"], err("codec.size_limit", "$", "array", MAX, 1048577), ["size", "bound", "precedence", "error"])
case("size-array-null-child-before-exact", ["null-repeat 300000", "array-with-null 300000 5"], err("codec.null_argument", "$[5]", "null-reference"), ["size", "bound", "precedence", "error"])
case("size-object-count-bound", ["null", "member-index-repeat 209716", "object 209716"], err("codec.size_limit", "$", "object", MAX, 1048581), ["size", "bound", "error"])


def _index_keys_bytes(n):
    return sum(len(str(i)) + 2 for i in range(n))


case("size-object-count-bound-passes-then-exact", ["null", "member-index-repeat 209715", "object 209715"],
     err("codec.size_limit", "$", "object", MAX, 2 + 209714 + 209715 + _index_keys_bytes(209715) + 4 * 209715), ["size", "bound", "error"])
case("size-object-many-small-members-fit", ["null", "member-index-repeat 80000", "object 80000"],
     ("ok-size", 2 + 79999 + 80000 + _index_keys_bytes(80000) + 4 * 80000), ["size", "bound", "boundary"])
case("size-array-many-nulls-fit", ["null-repeat 200000", "array 200000"], ok(b"[" + b",".join([b"null"] * 200000) + b"]"), ["size", "bound", "boundary"])


def all_cases():
    return list(V)
