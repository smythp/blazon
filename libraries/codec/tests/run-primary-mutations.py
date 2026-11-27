#!/usr/bin/env python3
"""Execute the Phase 3 primary-code mutation ledger on disposable copies.

The permanent primary and independent shadow are never imported or modified.
Each mutant is compiled with the package's sole-mscorlib command, exercised
through the public conformance harness, and counted as killed only when its
complete run has the named semantic failure, with the expected child status.
Exact source diffs and full
compiler/harness output are retained under the requested work directory.
"""

import argparse
import base64
import difflib
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


MAX_SECONDS = 180


class Mutation:
    def __init__(self, name, target, edits, cultures="invariant"):
        self.name = name
        self.target = target
        self.edits = edits
        self.cultures = cultures


def edit(file_name, old, new, count=1):
    return (file_name, old, new, count)


DEPTH_ARRAY = """            int attemptedDepth = maximumChildDepth + 1;
            if (attemptedDepth > JsonCodec.MaxDepth)
            {
                throw CodecErrors.DepthLimit(\"array\", attemptedDepth);
            }

            long exactSize = copy.Length == 0 ? 2L : 2L + copy.Length - 1L;
            for (int i = 0; i < copy.Length; i++)
            {
                exactSize = checked(exactSize + copy[i].encodedByteCount);
            }
            if (exactSize > JsonCodec.MaxEncodedBytes)
            {
                throw CodecErrors.SizeLimit(\"$\", \"array\", exactSize);
            }
"""


DEPTH_ARRAY_SIZE_FIRST = """            int attemptedDepth = maximumChildDepth + 1;
            long exactSize = copy.Length == 0 ? 2L : 2L + copy.Length - 1L;
            for (int i = 0; i < copy.Length; i++)
            {
                exactSize = checked(exactSize + copy[i].encodedByteCount);
            }
            if (exactSize > JsonCodec.MaxEncodedBytes)
            {
                throw CodecErrors.SizeLimit(\"$\", \"array\", exactSize);
            }
            if (attemptedDepth > JsonCodec.MaxDepth)
            {
                throw CodecErrors.DepthLimit(\"array\", attemptedDepth);
            }
"""


MUTATIONS = [
    Mutation(
        "skip_key_unicode_validation",
        "key-lone-high",
        [edit("JsonMember.cs",
              "            JsonValue.ValidateKeyUnicode(key);\n            byte[] token = JsonValue.CreateStringToken(key, false, \"$.key\");",
              "            byte[] token = JsonValue.CreateStringToken(key, true, \"$.key\");")],
    ),
    Mutation(
        "skip_duplicate_detection",
        "dup-key-second",
        [
            edit("JsonValue.cs",
                 "            Dictionary<string, bool> keys = new Dictionary<string, bool>(StringComparer.Ordinal);\n",
                 ""),
            edit("JsonValue.cs",
                 "                if (keys.ContainsKey(member.Key))\n                {\n                    throw CodecErrors.DuplicateKey(i);\n                }\n                keys.Add(member.Key, true);\n",
                 ""),
        ],
    ),
    Mutation(
        "culture_case_insensitive_keys",
        "object-keys-case-distinct",
        [edit("JsonValue.cs", "StringComparer.Ordinal", "StringComparer.CurrentCultureIgnoreCase")],
    ),
    Mutation(
        "surrogate_replacement_deleted",
        "text-lone-high",
        [edit("JsonValue.cs", "                    AppendChecked(builder, '\\uFFFD', path);\n", "")],
    ),
    Mutation(
        "surrogate_replacement_doubled",
        "text-high-high-low",
        [edit("JsonValue.cs",
              "                    AppendChecked(builder, '\\uFFFD', path);",
              "                    AppendChecked(builder, '\\uFFFD', path);\n                    AppendChecked(builder, '\\uFFFD', path);")],
    ),
    Mutation(
        "surrogate_preserved_translation",
        "text-lone-high",
        [edit("JsonValue.cs", "AppendChecked(builder, '\\uFFFD', path);", "AppendChecked(builder, c, path);")],
    ),
    Mutation(
        "surrogate_preserved_fallback_leak",
        "text-lone-high",
        [
            edit("JsonValue.cs", "AppendChecked(builder, '\\uFFFD', path);", "AppendChecked(builder, c, path);"),
            edit("JsonValue.cs",
                 "            catch (EncoderFallbackException e)\n            {\n                throw new InvalidOperationException(\"Strict UTF-8 conversion rejected a scalarized token.\", e);\n            }",
                 "            catch (EncoderFallbackException)\n            {\n                throw;\n            }"),
        ],
    ),
    Mutation(
        "surrogate_replacement_escaped",
        "text-lone-high",
        [edit("JsonValue.cs", "AppendChecked(builder, '\\uFFFD', path);", "AppendChecked(builder, \"\\\\ufffd\", path);")],
    ),
    Mutation(
        "backspace_short_escape",
        "text-backspace-formfeed",
        [edit("JsonValue.cs",
              "                else\n                {\n                    const string Hex = \"0123456789abcdef\";",
              "                else if (c == '\\b')\n                {\n                    AppendChecked(builder, \"\\\\b\", path);\n                }\n                else\n                {\n                    const string Hex = \"0123456789abcdef\";")],
    ),
    Mutation(
        "formfeed_short_escape",
        "text-backspace-formfeed",
        [edit("JsonValue.cs",
              "                else\n                {\n                    const string Hex = \"0123456789abcdef\";",
              "                else if (c == '\\f')\n                {\n                    AppendChecked(builder, \"\\\\f\", path);\n                }\n                else\n                {\n                    const string Hex = \"0123456789abcdef\";")],
    ),
    Mutation(
        "uppercase_hex_escape",
        "text-all-c0",
        [edit("JsonValue.cs", "const string Hex = \"0123456789abcdef\";", "const string Hex = \"0123456789ABCDEF\";")],
    ),
    Mutation(
        "leading_bom",
        "null-root",
        [edit("JsonCodec.cs",
              "            byte[] destination = new byte[value.EncodedByteCount];\n            int cursor = 0;",
              "            byte[] destination = new byte[value.EncodedByteCount + 3];\n            destination[0] = 0xEF; destination[1] = 0xBB; destination[2] = 0xBF;\n            int cursor = 3;")],
    ),
    Mutation(
        "trailing_nul",
        "null-root",
        [
            edit("JsonCodec.cs", "new byte[value.EncodedByteCount]", "new byte[value.EncodedByteCount + 1]"),
            edit("JsonCodec.cs",
                 "            if (cursor != destination.Length)\n",
                 "            destination[cursor++] = 0;\n            if (cursor != destination.Length)\n"),
        ],
    ),
    Mutation(
        "trailing_newline",
        "null-root",
        [
            edit("JsonCodec.cs", "new byte[value.EncodedByteCount]", "new byte[value.EncodedByteCount + 1]"),
            edit("JsonCodec.cs",
                 "            if (cursor != destination.Length)\n",
                 "            destination[cursor++] = (byte)'\\n';\n            if (cursor != destination.Length)\n"),
        ],
    ),
    Mutation(
        "integer_via_double",
        "int-2p53-plus-1",
        [edit("JsonValue.cs",
              "            string text = value.ToString(CultureInfo.InvariantCulture);",
              "            string text = ((double)value).ToString(\"R\", CultureInfo.InvariantCulture);")],
    ),
    Mutation(
        "integer_current_culture",
        "builtin-culture-custom-negative-sign",
        [edit("JsonValue.cs", "value.ToString(CultureInfo.InvariantCulture)", "value.ToString(CultureInfo.CurrentCulture)")],
    ),
    Mutation(
        "unchecked_uint64_narrowing",
        "uint64-max",
        [edit("JsonValue.cs",
              "            if (value > long.MaxValue)\n            {\n                throw CodecErrors.IntegerRange();\n            }\n            return Integer((long)value);",
              "            return Integer(unchecked((long)value));")],
    ),
    Mutation(
        "accepting_object_overload",
        "builtin-api-shape",
        [edit("JsonCodec.cs", "        private struct WriteFrame\n",
              "        public static EncodedJson Encode(object value)\n        {\n            return Encode((JsonValue)value);\n        }\n\n        private struct WriteFrame\n")],
    ),
    Mutation(
        "remove_depth_limit",
        "depth-65-arrays",
        [
            edit("JsonValue.cs",
                 "            if (attemptedDepth > JsonCodec.MaxDepth)\n            {\n                throw CodecErrors.DepthLimit(\"array\", attemptedDepth);\n            }\n",
                 ""),
            edit("JsonValue.cs",
                 "            if (attemptedDepth > JsonCodec.MaxDepth)\n            {\n                throw CodecErrors.DepthLimit(\"object\", attemptedDepth);\n            }\n",
                 ""),
            edit("JsonCodec.cs", "new WriteFrame[MaxDepth]", "new WriteFrame[value.EncodedByteCount]"),
        ],
    ),
    Mutation(
        "depth_limit_off_by_one",
        "depth-65-arrays",
        [
            edit("JsonValue.cs", "if (attemptedDepth > JsonCodec.MaxDepth)", "if (attemptedDepth > JsonCodec.MaxDepth + 1)", count=2),
            edit("JsonCodec.cs", "new WriteFrame[MaxDepth]", "new WriteFrame[MaxDepth + 1]"),
        ],
    ),
    Mutation(
        "remove_array_size_limit",
        "size-array-brackets-overflow",
        [edit("JsonValue.cs",
              "            if (exactSize > JsonCodec.MaxEncodedBytes)\n            {\n                throw CodecErrors.SizeLimit(\"$\", \"array\", exactSize);\n            }\n",
              "")],
    ),
    Mutation(
        "text_size_counts_utf16",
        "size-two-byte-exact-over",
        [edit("JsonValue.cs", "if (byteCount > JsonCodec.MaxEncodedBytes)", "if (token.Length > JsonCodec.MaxEncodedBytes)")],
    ),
    Mutation(
        "array_omits_punctuation_byte",
        "size-array-brackets-overflow",
        [edit("JsonValue.cs",
              "long exactSize = copy.Length == 0 ? 2L : 2L + copy.Length - 1L;",
              "long exactSize = copy.Length == 0 ? 2L : 1L + copy.Length - 1L;")],
    ),
    Mutation(
        "shared_node_counted_once",
        "size-shared-subtree-pair-over",
        [edit("JsonValue.cs",
              "            for (int i = 0; i < copy.Length; i++)\n            {\n                exactSize = checked(exactSize + copy[i].encodedByteCount);\n            }",
              "            for (int i = 0; i < copy.Length; i++)\n            {\n                if (i == 0 || !object.ReferenceEquals(copy[i], copy[i - 1]))\n                {\n                    exactSize = checked(exactSize + copy[i].encodedByteCount);\n                }\n            }")],
    ),
    Mutation(
        "unchecked_int_aggregate_sum",
        "size-aggregate-observed-exceeds-int32",
        [
            edit("JsonValue.cs",
                 "            long exactSize = copy.Length == 0 ? 2L : 2L + copy.Length - 1L;\n            for (int i = 0; i < copy.Length; i++)\n            {\n                exactSize = checked(exactSize + copy[i].encodedByteCount);\n            }",
                 "            int exactSize = copy.Length == 0 ? 2 : 2 + copy.Length - 1;\n            for (int i = 0; i < copy.Length; i++)\n            {\n                exactSize = unchecked(exactSize + copy[i].encodedByteCount);\n            }")],
    ),
    Mutation(
        "array_early_bound_too_large",
        "builtin-maximum-array-element-count",
        [edit("JsonValue.cs", "checked(2L * elements.Length + 1L)", "checked(2L * elements.Length + 3L)")],
    ),
    Mutation(
        "arbitrary_array_element_quota",
        "size-array-many-nulls-fit",
        [edit("JsonValue.cs",
              "            if (lowerBound > JsonCodec.MaxEncodedBytes)\n            {\n                throw CodecErrors.SizeLimit(\"$\", \"array\", lowerBound);\n            }",
              "            if (lowerBound > JsonCodec.MaxEncodedBytes || elements.Length > 100000)\n            {\n                throw CodecErrors.SizeLimit(\"$\", \"array\", Math.Max(lowerBound, JsonCodec.MaxEncodedBytes + 1L));\n            }")],
    ),
    Mutation(
        "quota_reports_chunk_end",
        "size-u0001-escape-quota",
        [edit("JsonValue.cs",
              "throw CodecErrors.SizeLimit(path, \"text\", JsonCodec.MaxEncodedBytes + 1L);",
              "throw CodecErrors.SizeLimit(path, \"text\", (long)builder.Length + addition);")],
    ),
    Mutation(
        "cached_scalar_length_up",
        "null-root",
        [edit("JsonValue.cs", "this.encodedByteCount = scalarToken.Length;", "this.encodedByteCount = scalarToken.Length + 1;")],
    ),
    Mutation(
        "cached_scalar_length_down",
        "null-root",
        [edit("JsonValue.cs", "this.encodedByteCount = scalarToken.Length;", "this.encodedByteCount = scalarToken.Length - 1;")],
    ),
    Mutation(
        "omit_value_array_clone",
        "builtin-source-array-mutation-after-construction",
        [edit("JsonValue.cs",
              "            JsonValue[] copy = new JsonValue[elements.Length];\n            System.Array.Copy(elements, 0, copy, 0, elements.Length);",
              "            JsonValue[] copy = elements;")],
    ),
    Mutation(
        "omit_member_array_clone",
        "builtin-member-array-mutation-after-construction",
        [edit("JsonValue.cs",
              "            JsonMember[] copy = new JsonMember[members.Length];\n            System.Array.Copy(members, 0, copy, 0, members.Length);",
              "            JsonMember[] copy = members;")],
    ),
    Mutation(
        "expose_encoded_buffer",
        "null-root",
        [edit("EncodedJson.cs",
              "            byte[] copy = new byte[bytes.Length];\n            Array.Copy(bytes, 0, copy, 0, bytes.Length);\n            return copy;",
              "            return bytes;")],
    ),
    Mutation(
        "copyto_partial_write",
        "builtin-copyto-invalid-arguments-no-partial-write",
        [edit("EncodedJson.cs",
              "            if (destination.Length - offset < bytes.Length)\n            {\n                throw new ArgumentException(\"The destination does not have enough remaining capacity.\");\n            }",
              "            if (destination.Length - offset < bytes.Length)\n            {\n                if (destination.Length > offset && bytes.Length > 0) destination[offset] = bytes[0];\n                throw new ArgumentException(\"The destination does not have enough remaining capacity.\");\n            }")],
    ),
    Mutation(
        "wrong_null_exception_type",
        "text-null-ref",
        [edit("JsonValue.cs",
              "            if (value == null)\n            {\n                throw CodecErrors.NullArgument(\"$\");\n            }",
              "            if (value == null)\n            {\n                throw new ArgumentException(\"mutant\");\n            }")],
    ),
    Mutation(
        "codec_exception_subclass",
        "text-null-ref",
        [
            edit("CodecException.cs", "public sealed class CodecException", "public class CodecException"),
            edit("CodecException.cs", "    internal static class CodecErrors\n",
                 "    internal sealed class MutantCodecException : CodecException\n    {\n        internal MutantCodecException(string message, string code, string path, string expected, string actualKind, long? limit, long? observed, int? offset)\n            : base(message, code, path, expected, actualKind, limit, observed, offset) { }\n    }\n\n    internal static class CodecErrors\n"),
            edit("CodecException.cs",
                 "            return new CodecException(\n                \"A non-null CLR reference is required.\",",
                 "            return new MutantCodecException(\n                \"A non-null CLR reference is required.\",")
        ],
    ),
    Mutation(
        "codec_exception_param_name",
        "text-null-ref",
        [edit("CodecException.cs", ": base(message)", ": base(message, \"mutant\")")],
    ),
    Mutation(
        "duplicate_before_null_member",
        "null-member-before-duplicate",
        [edit("JsonValue.cs",
              "            Dictionary<string, bool> keys = new Dictionary<string, bool>(StringComparer.Ordinal);",
              "            Dictionary<string, bool> preKeys = new Dictionary<string, bool>(StringComparer.Ordinal);\n            for (int p = 0; p < copy.Length; p++)\n            {\n                if (copy[p] == null) continue;\n                if (preKeys.ContainsKey(copy[p].Key)) throw CodecErrors.DuplicateKey(p);\n                preKeys.Add(copy[p].Key, true);\n            }\n            Dictionary<string, bool> keys = new Dictionary<string, bool>(StringComparer.Ordinal);")],
    ),
    Mutation(
        "key_unicode_before_length",
        "size-key-length-before-unicode",
        [edit("JsonMember.cs",
              "            long minimumSize = (long)key.Length + 2L;\n            if (minimumSize > JsonCodec.MaxEncodedBytes)\n            {\n                throw CodecErrors.SizeLimit(\"$.key\", \"text\", minimumSize);\n            }\n\n            JsonValue.ValidateKeyUnicode(key);",
              "            JsonValue.ValidateKeyUnicode(key);\n            long minimumSize = (long)key.Length + 2L;\n            if (minimumSize > JsonCodec.MaxEncodedBytes)\n            {\n                throw CodecErrors.SizeLimit(\"$.key\", \"text\", minimumSize);\n            }")],
    ),
    Mutation(
        "key_quota_before_unicode",
        "size-key-unicode-before-quota",
        [edit("JsonMember.cs",
              "            JsonValue.ValidateKeyUnicode(key);\n            byte[] token = JsonValue.CreateStringToken(key, false, \"$.key\");",
              "            byte[] token = JsonValue.CreateStringToken(key, true, \"$.key\");\n            JsonValue.ValidateKeyUnicode(key);")],
    ),
    Mutation(
        "size_before_depth",
        "depth-before-size",
        [edit("JsonValue.cs", DEPTH_ARRAY, DEPTH_ARRAY_SIZE_FIRST)],
    ),
    Mutation(
        "encode_pooled_output_buffer",
        "builtin-encoded-result-survives-next-equal-length-encode",
        [edit("JsonCodec.cs", "        public const int MaxDepth = 64;\n",
              "        public const int MaxDepth = 64;\n        private static readonly System.Collections.Generic.Dictionary<int, byte[]> Pool = new System.Collections.Generic.Dictionary<int, byte[]>();\n"),
         edit("JsonCodec.cs", "            byte[] destination = new byte[value.EncodedByteCount];\n",
              "            byte[] destination;\n            if (!Pool.TryGetValue(value.EncodedByteCount, out destination))\n            {\n                destination = new byte[value.EncodedByteCount];\n                Pool[value.EncodedByteCount] = destination;\n            }\n")],
    ),
]


SELECTED_IDS = sorted({m.target.removeprefix("builtin-") for m in MUTATIONS
                       if not m.target.startswith("builtin-")})


def byte_detail(payload):
    return "sha256=%s size=%d" % (hashlib.sha256(payload).hexdigest(), len(payload))


def wrong_bytes(verdict, payload):
    return ("ok", verdict, byte_detail(payload))


def diagnostic(code, path, kind, limit, observed, offset, rule):
    return "%s %s %s %s %s %s %s" % (
        code, path, kind, limit, observed, offset,
        base64.b64encode(rule.encode("utf-8")).decode("ascii"))


def size_error(path="$", kind="array", observed=1048577):
    return diagnostic("codec.size_limit", path, kind, 1048576, observed, "-",
                      "encoded UTF-8 bytes <= 1048576")


def unexpected(detail):
    return ("unexpected", "unexpected", detail)


SHORT_CACHE = "System.InvalidOperationException: Cached encoded length is smaller than the bytes to write."
LONG_CACHE = "System.InvalidOperationException: Encoded byte count does not match bytes written."
TRANSLATED_SURROGATE = "System.InvalidOperationException: Strict UTF-8 conversion rejected a scalarized token."
NULL_ALIAS = "System.NullReferenceException: Object reference not set to an instance of an object"
SUBCLASS = "Blazon.Source.Codec.MutantCodecException: A non-null CLR reference is required."
FALLBACK = r"System.Text.EncoderFallbackException: Unable to translate Unicode character \\uD800 at index 2 to specified code page."

# Explicit discriminators, derived from the edits and literal inputs, not from
# the child output. No default 'non-pass is killed', type substring or wildcard
# target. Byte expectations below describe only the deliberately changed cases;
# they do not implement or import the independent shadow.
KILL_EXPECTATIONS = {
    "skip_key_unicode_validation": wrong_bytes("fail expected-error got-ok", b'{"a\xef\xbf\xbd":1}'),
    "skip_duplicate_detection": wrong_bytes("fail expected-error got-ok", b'{"x":1,"x":2}'),
    "culture_case_insensitive_keys": (
        "error", "fail expected-ok got-error codec.duplicate_key $.members[1].key",
        diagnostic("codec.duplicate_key", "$.members[1].key", "text", "-", "-", "-",
                   "ordinal-unique object keys")),
    "surrogate_replacement_deleted": wrong_bytes("fail bytes-differ expected=7 actual=4", b'"ab"'),
    "surrogate_replacement_doubled": wrong_bytes("fail bytes-differ expected=9 actual=12",
                                               bytes.fromhex("22efbfbdefbfbdf090808022")),
    "surrogate_preserved_translation": unexpected(TRANSLATED_SURROGATE),
    "surrogate_preserved_fallback_leak": unexpected(FALLBACK),
    "surrogate_replacement_escaped": wrong_bytes("fail bytes-differ expected=7 actual=10", b'"a\\ufffdb"'),
    "backspace_short_escape": wrong_bytes("fail bytes-differ expected=14 actual=10", b'"\\b\\u000c"'),
    "formfeed_short_escape": wrong_bytes("fail bytes-differ expected=14 actual=10", b'"\\u0008\\f"'),
    "uppercase_hex_escape": wrong_bytes("fail bytes-differ expected=182 actual=182",
        b'"\\u0000\\u0001\\u0002\\u0003\\u0004\\u0005\\u0006\\u0007\\u0008\\t\\n\\u000B\\u000C\\r\\u000E\\u000F'
        b'\\u0010\\u0011\\u0012\\u0013\\u0014\\u0015\\u0016\\u0017\\u0018\\u0019\\u001A\\u001B\\u001C\\u001D\\u001E\\u001F"'),
    "leading_bom": unexpected("contract-violation length disagreement count=4 Length=7 ToArray=7"),
    "trailing_nul": unexpected("contract-violation length disagreement count=4 Length=5 ToArray=5"),
    "trailing_newline": unexpected("contract-violation length disagreement count=4 Length=5 ToArray=5"),
    "integer_via_double": wrong_bytes("fail bytes-differ expected=16 actual=16", b"9007199254740992"),
    "integer_current_culture": unexpected("contract-violation expected -123 got NEG123"),
    "unchecked_uint64_narrowing": wrong_bytes("fail expected-error got-ok", b"-1"),
    "accepting_object_overload": unexpected("contract-violation JsonCodec.Encode accepts Object"),
    "remove_depth_limit": wrong_bytes("fail expected-error got-ok", b"[" * 65 + b"1" + b"]" * 65),
    "depth_limit_off_by_one": wrong_bytes("fail expected-error got-ok", b"[" * 65 + b"1" + b"]" * 65),
    "remove_array_size_limit": wrong_bytes("fail expected-error got-ok", b'["' + b"a" * 1048573 + b'"]'),
    "text_size_counts_utf16": wrong_bytes("fail expected-error got-ok", b'"' + b"\xc3\xa9" * 524288 + b'"'),
    "array_omits_punctuation_byte": unexpected(SHORT_CACHE),
    "shared_node_counted_once": unexpected(SHORT_CACHE),
    "unchecked_int_aggregate_sum": unexpected(SHORT_CACHE),
    "array_early_bound_too_large": ("error", "fail", size_error()),
    "arbitrary_array_element_quota": ("error", "fail expected-ok got-error codec.size_limit $", size_error()),
    "quota_reports_chunk_end": ("error", "fail observed 1048579!=1048577", size_error(kind="text", observed=1048579)),
    "cached_scalar_length_up": unexpected(LONG_CACHE),
    "cached_scalar_length_down": unexpected(SHORT_CACHE),
    # The permanent ownership built-ins replace caller elements with null after
    # construction. An omitted clone exposes those nulls to the writer. Only
    # this exact exception at the named ownership case is an intentional kill.
    "omit_value_array_clone": unexpected(NULL_ALIAS),
    "omit_member_array_clone": unexpected(NULL_ALIAS),
    "expose_encoded_buffer": unexpected("contract-violation ToArray returned the same array twice"),
    "copyto_partial_write": unexpected("contract-violation partial write on invalid CopyTo"),
    "wrong_null_exception_type": unexpected("System.ArgumentException: mutant"),
    "codec_exception_subclass": unexpected(SUBCLASS),
    "codec_exception_param_name": ("error", "fail paramname-not-null",
        diagnostic("codec.null_argument", "$", "null-reference", "-", "-", "-", "non-null CLR reference")),
    "duplicate_before_null_member": ("error", "fail code codec.duplicate_key!=codec.null_argument",
        diagnostic("codec.duplicate_key", "$.members[2].key", "text", "-", "-", "-", "ordinal-unique object keys")),
    "key_unicode_before_length": ("error", "fail code codec.key_unicode!=codec.size_limit",
        diagnostic("codec.key_unicode", "$.key", "text", "-", "-", 0, "well-formed UTF-16 key")),
    "key_quota_before_unicode": ("error", "fail code codec.size_limit!=codec.key_unicode", size_error("$.key", "text")),
    "size_before_depth": ("error", "fail code codec.size_limit!=codec.depth_limit", size_error(observed=1048578)),
    "encode_pooled_output_buffer": unexpected("contract-violation retained result changed after equal-length Encode"),
}

# Some edits intentionally trip the same writer guard in additional cases.
# These exact messages are permitted collateral failures, never discriminators.
# Harness 'contract-violation' assertions are not CLR exceptions; the target
# assertion is still matched exactly above. All other CLR exceptions are fatal
# to the proof, including ones in non-target rows after a genuine target kill.
COLLATERAL_EXCEPTIONS = {
    "surrogate_preserved_translation": {TRANSLATED_SURROGATE},
    "surrogate_preserved_fallback_leak": {
        FALLBACK,
        r"System.Text.EncoderFallbackException: Unable to translate Unicode character \\uD800 at index 1 to specified code page."},
    "leading_bom": {"System.ArgumentException: The destination does not have enough remaining capacity."},
    "trailing_nul": {"System.ArgumentException: The destination does not have enough remaining capacity."},
    "trailing_newline": {"System.ArgumentException: The destination does not have enough remaining capacity."},
    "remove_array_size_limit": {SHORT_CACHE},
    "array_omits_punctuation_byte": {SHORT_CACHE},
    "shared_node_counted_once": {SHORT_CACHE},
    "cached_scalar_length_up": {LONG_CACHE},
    "cached_scalar_length_down": {SHORT_CACHE},
    "codec_exception_subclass": {SUBCLASS},
}


def run(command, cwd, log_path, timeout=MAX_SECONDS):
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        completed = subprocess.run(
            command, cwd=cwd, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        output = error.stdout or b""
        if isinstance(output, bytes):
            output = output.decode("utf-8", "replace")
        log_path.write_text("$ " + " ".join(map(str, command)) + "\n" + output
                            + "\nTIMEOUT after %s seconds; no completed child status\n" % timeout,
                            encoding="utf-8")
        raise
    rendered = "$ " + " ".join(str(x) for x in command) + "\n" + completed.stdout
    rendered += "\nexit: " + str(completed.returncode) + "\n"
    log_path.write_text(rendered, encoding="utf-8")
    return completed


def select_vectors(source, destination):
    wanted = set(SELECTED_IDS)
    selected = []
    block = []
    current = None
    for line in source.read_text(encoding="utf-8").splitlines(keepends=True):
        if line.startswith("case "):
            current = line.split()[1]
            block = [line]
        elif current is not None:
            block.append(line)
            if line.rstrip("\n") == "end":
                if current in wanted:
                    selected.extend(block)
                    selected.append("\n")
                    wanted.remove(current)
                current = None
                block = []
    if wanted:
        raise RuntimeError("selected vector ids missing: " + ", ".join(sorted(wanted)))
    destination.write_text("".join(selected), encoding="utf-8")


def apply_mutation(source_dir, mutant_dir, mutation):
    originals = {}
    changed = set()
    for source in source_dir.glob("*.cs"):
        text = source.read_text(encoding="utf-8")
        originals[source.name] = text
        (mutant_dir / source.name).write_text(text, encoding="utf-8")
    for file_name, old, new, expected_count in mutation.edits:
        path = mutant_dir / file_name
        text = path.read_text(encoding="utf-8")
        actual = text.count(old)
        if actual != expected_count:
            raise RuntimeError(
                "%s: edit in %s matched %d times, expected %d"
                % (mutation.name, file_name, actual, expected_count)
            )
        path.write_text(text.replace(old, new), encoding="utf-8")
        changed.add(file_name)
    diff = []
    for file_name in sorted(changed):
        mutated = (mutant_dir / file_name).read_text(encoding="utf-8")
        diff.extend(difflib.unified_diff(
            originals[file_name].splitlines(keepends=True),
            mutated.splitlines(keepends=True),
            fromfile="primary/" + file_name,
            tofile="mutant/" + file_name,
        ))
    (mutant_dir / "mutation.patch").write_text("".join(diff), encoding="utf-8")


def read_expectations(vectors, builtins):
    """Read literal expectations only; do not evaluate programs or the shadow."""
    expected = {}
    current = None
    expectation = None
    for line in vectors.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        if line.startswith("case "):
            if current is not None:
                raise ValueError("nested vector case")
            current = line.split()[1]
            if current in expected:
                raise ValueError("duplicate vector case " + current)
        elif line.startswith("expect "):
            if current is None or expectation is not None:
                raise ValueError("misplaced/duplicate vector expectation")
            _, kind, detail = line.split(" ", 2)
            if kind == "ok":
                detail = byte_detail(bytes.fromhex(detail) if detail != "-" else b"")
            elif kind == "ok-size":
                if not re.fullmatch(r"[0-9]+", detail):
                    raise ValueError("invalid expected size")
            elif kind != "error":
                raise ValueError("invalid vector expectation")
            expectation = kind, detail
        elif line == "end":
            if current is None or expectation is None:
                raise ValueError("incomplete vector case")
            expected[current] = expectation
            current = expectation = None
        elif current is None:
            raise ValueError("text outside vector case")
    if current is not None or not expected:
        raise ValueError("incomplete/empty vector inventory")
    ids = builtins.read_text(encoding="utf-8").splitlines()
    if not ids or len(set(ids)) != len(ids) or any(not c.startswith("builtin-") for c in ids):
        raise ValueError("invalid built-in inventory")
    for cid in ids:
        if cid in expected:
            raise ValueError("overlapping vector/built-in id " + cid)
        expected[cid] = "ok", byte_detail(b"")
    return expected


def matches_success(row, expectation):
    kind, verdict, detail = row
    expected_kind, expected_detail = expectation
    if verdict != "pass":
        return False
    if expected_kind == "ok-size":
        return kind == "ok" and re.fullmatch(r"sha256=[0-9a-f]{64} size=" + expected_detail, detail) is not None
    return (kind, detail) == expectation


def validate_results(results_path, executed, mode, cultures, expected):
    """One fail-closed inventory/status parser for both baseline and mutants.

    Uses the permanent comparator's five fields, (id, culture) keys, summary
    counts and exit convention. A parse/setup failure is never a semantic kill.
    """
    culture_list = cultures.split(",")
    if not all(culture_list) or len(set(culture_list)) != len(culture_list):
        raise ValueError("invalid requested cultures")
    required = {(cid, c) for cid in expected for c in culture_list}
    lines = results_path.read_text(encoding="utf-8").splitlines()
    if not lines or not re.fullmatch(r"# mode=" + re.escape(mode) + r" runtime=mono clr=[0-9.]+", lines[0]):
        raise ValueError("missing/wrong mode/runtime header")
    rows = {}
    for line in lines[1:]:
        fields = line.split("\t")
        if len(fields) != 5:
            raise ValueError("malformed row or duplicate header")
        cid, culture, kind, verdict, detail = fields
        key = cid, culture
        if key in rows:
            raise ValueError("duplicate row " + repr(key))
        if key not in required:
            raise ValueError("unexpected case/culture " + repr(key))
        if kind == "ok":
            if not re.fullmatch(r"sha256=[0-9a-f]{64} size=[0-9]+", detail):
                raise ValueError("invalid byte detail " + repr(key))
        elif kind == "error":
            parts = detail.split(" ")
            # ExpectError in the permanent harness emits this synthetic error
            # when a built-in's call wrongly *does not* throw. It is not a
            # CodecException or an unexpected CLR exception.
            no_error = detail == "none - - - - - " and verdict == "fail" and cid in (
                "builtin-null-placeholder-then-fixed",
                "builtin-failure-leaves-previous-value-usable",
                "builtin-deep-iterative-64-ok-65-refused-repeatedly")
            if not no_error:
                if len(parts) != 7 or not re.fullmatch(r"codec\.[a-z_]+", parts[0]) or not parts[1].startswith("$"):
                    raise ValueError("invalid diagnostic " + repr(key))
                if not all(re.fullmatch(r"-|[0-9]+", v) for v in parts[3:6]):
                    raise ValueError("invalid numeric diagnostic " + repr(key))
                base64.b64decode(parts[6], validate=True).decode("utf-8")
        elif kind != "unexpected" or not detail:
            raise ValueError("invalid outcome kind/detail " + repr(key))
        if kind == "unexpected":
            if verdict != "unexpected":
                raise ValueError("invalid unexpected verdict " + repr(key))
        elif verdict == "pass":
            if not matches_success((kind, verdict, detail), expected[cid]):
                raise ValueError("pass disagrees with literal/built-in " + repr(key))
        elif not re.fullmatch(
                r"fail(?: expected-error got-ok| expected-ok got-error codec\.[a-z_]+ \S+"
                r"| (?:bytes-differ|size-differs) expected=[0-9]+ actual=[0-9]+"
                r"| (?:code|path|actualkind|limit|observed|utf16offset) \S+!=\S+"
                r"| expected-rule| paramname-not-null)?", verdict):
            raise ValueError("invalid failure verdict " + repr(key))
        rows[key] = kind, verdict, detail
    if set(rows) != required or not rows:
        raise ValueError("incomplete inventory missing=" + repr(sorted(required - set(rows))))
    passed = sum(v[1] == "pass" for v in rows.values())
    unforeseen = sum(v[1] == "unexpected" for v in rows.values())
    failed = len(rows) - passed - unforeseen
    summaries = re.findall(r"^summary cases=(\d+) passed=(\d+) failed=(\d+) unexpected=(\d+)$",
                           executed.stdout, re.M)
    if len(summaries) != 1 or tuple(map(int, summaries[0])) != (len(rows), passed, failed, unforeseen):
        raise ValueError("incomplete/mismatched summary")
    expected_exit = 1 if failed + unforeseen else 0
    if executed.returncode != expected_exit:
        raise ValueError("unexpected child exit=%s expected=%d" % (executed.returncode, expected_exit))
    return rows


def validate_baseline(results_path, executed, cultures, expected):
    rows = validate_results(results_path, executed, "mutation-baseline", cultures, expected)
    if any(row[1] != "pass" for row in rows.values()):
        raise ValueError("selected primary baseline was not green")
    return rows


def validate_mutant(results_path, executed, mutation, expected):
    rows = validate_results(results_path, executed, "mutation-" + mutation.name, mutation.cultures, expected)
    wanted = KILL_EXPECTATIONS[mutation.name]
    for culture in mutation.cultures.split(","):
        row = rows[mutation.target, culture]
        if row != wanted:
            raise ValueError("named discriminator missing %s/%s wanted=%r got=%r"
                             % (mutation.target, culture, wanted, row))
    for (cid, culture), row in rows.items():
        kind, verdict, detail = row
        if kind != "unexpected" or detail.startswith("contract-violation "):
            continue
        if cid == mutation.target and row == wanted:
            continue
        if detail not in COLLATERAL_EXCEPTIONS.get(mutation.name, set()):
            raise ValueError("unrelated exception %s/%s: %s" % (cid, culture, detail))
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    args = parser.parse_args()

    tests_dir = Path(__file__).resolve().parent
    codec_dir = tests_dir.parent
    repo = codec_dir.parent.parent
    source_dir = codec_dir / "src"
    work = args.work.resolve()
    if work.exists() and any(work.iterdir()):
        raise SystemExit("work directory must be absent or empty: " + str(work))
    work.mkdir(parents=True, exist_ok=True)

    refs = Path(os.environ.get("CODEC_REFERENCE_DIR", "/usr/lib/mono/4.8-api")).resolve()
    references = [refs / name for name in ("mscorlib.dll", "System.dll", "System.Core.dll")]
    missing = [str(path) for path in references if not path.is_file()]
    if missing:
        message = "SETUP FAILURE: missing reference assemblies (no package fallback): " + ", ".join(missing)
        (work / "000-setup.log").write_text(message + "\nexit: 2\n", encoding="utf-8")
        print(message)
        return 2
    (work / "reference-assemblies.sha256").write_text("".join(
        hashlib.sha256(path.read_bytes()).hexdigest() + "  " + str(path) + "\n" for path in references), encoding="utf-8")

    literal = work / "literal.vec"
    emitted = run(
        [sys.executable, "-B", str(tests_dir / "vectors" / "emit_vectors.py"), "literal", str(literal)],
        repo,
        work / "000-emit-literal.log",
    )
    if emitted.returncode != 0:
        raise SystemExit("literal vector generation failed")
    selected = work / "selected.vec"
    select_vectors(literal, selected)
    expected = read_expectations(selected, tests_dir / "builtin-inventory.txt")
    if {cid for cid in expected if not cid.startswith("builtin-")} != set(SELECTED_IDS):
        raise SystemExit("selected vector inventory differs")
    if not MUTATIONS or len({m.name for m in MUTATIONS}) != len(MUTATIONS):
        raise SystemExit("empty/duplicate mutation inventory")
    if any(m.name not in KILL_EXPECTATIONS or m.target not in expected for m in MUTATIONS):
        raise SystemExit("missing mutation discriminator/target")

    baseline_dir = work / "baseline"
    baseline_dir.mkdir()
    baseline_dll = baseline_dir / "Blazon.Source.Codec.dll"
    source_names = [p.name for p in source_dir.glob("*.cs")]
    source_names.sort()
    compile_baseline = run(
        ["/usr/bin/mcs", "-target:library", "-langversion:7", "-nostdlib",
         "-r:" + str(refs / "mscorlib.dll"), "-warnaserror",
         "-out:" + str(baseline_dll)] + [str(source_dir / n) for n in source_names],
        repo,
        work / "001-compile-baseline.log",
    )
    if compile_baseline.returncode != 0:
        print("SETUP FAILURE: baseline library compile failed")
        return 2
    harness = baseline_dir / "Conformance.exe"
    compile_harness = run(
        ["/usr/bin/mcs", "-nostdlib", "-r:" + str(refs / "mscorlib.dll"),
         "-r:" + str(refs / "System.dll"), "-r:" + str(refs / "System.Core.dll"),
         "-langversion:7", "-warnaserror", "-r:" + str(baseline_dll),
         "-out:" + str(harness), str(tests_dir / "harness" / "Conformance.cs")],
        repo,
        work / "002-compile-harness.log",
    )
    if compile_harness.returncode != 0:
        print("SETUP FAILURE: baseline harness compile failed")
        return 2
    baseline_results = baseline_dir / "results.tsv"
    baseline = run(
        ["/usr/bin/mono", str(harness), "--vectors", str(selected), "--results",
         str(baseline_results), "--cultures", "invariant,tr-TR", "--mode", "mutation-baseline"],
        baseline_dir,
        work / "003-baseline.log",
    )
    try:
        validate_baseline(baseline_results, baseline, "invariant,tr-TR", expected)
    except (OSError, ValueError) as error:
        raise SystemExit("FAIL baseline " + str(error))

    killed = 0
    summary = []
    for index, mutation in enumerate(MUTATIONS, 1):
        mutant_dir = work / ("%02d-%s" % (index, mutation.name))
        mutant_dir.mkdir()
        apply_mutation(source_dir, mutant_dir, mutation)
        dll = mutant_dir / "Blazon.Source.Codec.dll"
        compiled = run(
            ["/usr/bin/mcs", "-target:library", "-langversion:7", "-nostdlib",
             "-r:" + str(refs / "mscorlib.dll"), "-warnaserror",
             "-out:" + str(dll)] + [str(mutant_dir / n) for n in source_names],
            repo,
            mutant_dir / "compile.log",
        )
        if compiled.returncode != 0:
            summary.append("FAIL %s compile=%d" % (mutation.name, compiled.returncode))
            continue
        shutil.copy2(harness, mutant_dir / "Conformance.exe")
        results = mutant_dir / "results.tsv"
        try:
            executed = run(
                ["/usr/bin/mono", str(mutant_dir / "Conformance.exe"), "--vectors", str(selected),
                 "--results", str(results), "--cultures", mutation.cultures,
                 "--mode", "mutation-" + mutation.name],
                mutant_dir,
                mutant_dir / "run.log",
            )
            rows = validate_mutant(results, executed, mutation, expected)
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            summary.append("FAIL %s %s" % (mutation.name, error))
            continue
        killed += 1
        row = rows[mutation.target, mutation.cultures.split(",")[0]]
        summary.append("KILLED %s target=%s cultures=%s rows=%d exit=%d verdict=%s detail=%s"
                       % (mutation.name, mutation.target, mutation.cultures, len(rows), executed.returncode, row[1], row[2]))

    summary.append("mutation totals killed=%d total=%d not-killed=%d"
                   % (killed, len(MUTATIONS), len(MUTATIONS) - killed))
    (work / "summary.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    print("\n".join(summary))
    return 0 if killed == len(MUTATIONS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
