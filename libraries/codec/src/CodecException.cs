using System;

namespace Blazon.Source.Codec
{
    /// <summary>
    /// Domain failure of the codec contract. Code, Path, Expected and
    /// ActualKind are always non-null; the nullable fields are populated only
    /// when the corresponding rule defines them.
    /// </summary>
    public sealed class CodecException : ArgumentException
    {
        private readonly string code;
        private readonly string path;
        private readonly string expected;
        private readonly string actualKind;
        private readonly long? limit;
        private readonly long? observed;
        private readonly int? utf16Offset;

        internal CodecException(string message, string code, string path, string expected,
            string actualKind, long? limit, long? observed, int? utf16Offset)
            : base(message)
        {
            this.code = code;
            this.path = path;
            this.expected = expected;
            this.actualKind = actualKind;
            this.limit = limit;
            this.observed = observed;
            this.utf16Offset = utf16Offset;
        }

        public string Code { get { return code; } }
        public string Path { get { return path; } }
        public string Expected { get { return expected; } }
        public string ActualKind { get { return actualKind; } }
        public long? Limit { get { return limit; } }
        public long? Observed { get { return observed; } }
        public int? Utf16Offset { get { return utf16Offset; } }
    }

    internal static class CodecErrors
    {
        internal const string NonNullRule = "non-null CLR reference";
        internal const string IntegerRule = "integer in [-9223372036854775808, 9223372036854775807]";
        internal const string KeyUnicodeRule = "well-formed UTF-16 key";
        internal const string UniqueKeyRule = "ordinal-unique object keys";
        internal const string DepthRule = "container depth <= 64";
        internal const string SizeRule = "encoded UTF-8 bytes <= 1048576";

        internal static CodecException NullArgument(string path)
        {
            return new CodecException(
                "A non-null CLR reference is required.",
                "codec.null_argument", path, NonNullRule, "null-reference",
                null, null, null);
        }

        internal static CodecException IntegerRange()
        {
            return new CodecException(
                "The unsigned integer is outside the codec integer range.",
                "codec.integer_range", "$", IntegerRule, "uint64",
                long.MaxValue, null, null);
        }

        internal static CodecException KeyUnicode(int offset)
        {
            return new CodecException(
                "An object key contains an unpaired UTF-16 surrogate.",
                "codec.key_unicode", "$.key", KeyUnicodeRule, "text",
                null, null, offset);
        }

        internal static CodecException DuplicateKey(int memberIndex)
        {
            return new CodecException(
                "Object keys must be ordinal-unique.",
                "codec.duplicate_key", "$.members[" + memberIndex + "].key",
                UniqueKeyRule, "text", null, null, null);
        }

        internal static CodecException DepthLimit(string actualKind, long observed)
        {
            return new CodecException(
                "The constructed value exceeds the container-depth limit.",
                "codec.depth_limit", "$", DepthRule, actualKind,
                JsonCodec.MaxDepth, observed, null);
        }

        internal static CodecException SizeLimit(string path, string actualKind, long observed)
        {
            return new CodecException(
                "The constructed value exceeds the encoded-byte limit.",
                "codec.size_limit", path, SizeRule, actualKind,
                JsonCodec.MaxEncodedBytes, observed, null);
        }
    }
}
