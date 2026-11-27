using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace Blazon.Source.Codec
{
    internal enum JsonValueKind
    {
        Scalar,
        Array,
        Object
    }

    /// <summary>
    /// Closed immutable JSON value. There is deliberately no open-ended object,
    /// numeric, enumerable, byte-array or raw-JSON accepting surface.
    /// </summary>
    public sealed class JsonValue
    {
        private static readonly byte[] NullToken = { (byte)'n', (byte)'u', (byte)'l', (byte)'l' };
        private static readonly byte[] TrueToken = { (byte)'t', (byte)'r', (byte)'u', (byte)'e' };
        private static readonly byte[] FalseToken = { (byte)'f', (byte)'a', (byte)'l', (byte)'s', (byte)'e' };
        private static readonly JsonValue NullValue = new JsonValue(NullToken);

        private readonly JsonValueKind kind;
        private readonly byte[] scalarToken;
        private readonly JsonValue[] elements;
        private readonly JsonMember[] members;
        private readonly int encodedByteCount;
        private readonly int depth;

        private JsonValue(byte[] scalarToken)
        {
            this.kind = JsonValueKind.Scalar;
            this.scalarToken = scalarToken;
            this.elements = null;
            this.members = null;
            this.encodedByteCount = scalarToken.Length;
            this.depth = 0;
        }

        private JsonValue(JsonValue[] elements, int encodedByteCount, int depth)
        {
            this.kind = JsonValueKind.Array;
            this.scalarToken = null;
            this.elements = elements;
            this.members = null;
            this.encodedByteCount = encodedByteCount;
            this.depth = depth;
        }

        private JsonValue(JsonMember[] members, int encodedByteCount, int depth)
        {
            this.kind = JsonValueKind.Object;
            this.scalarToken = null;
            this.elements = null;
            this.members = members;
            this.encodedByteCount = encodedByteCount;
            this.depth = depth;
        }

        public static JsonValue Null
        {
            get
            {
                return NullValue;
            }
        }

        public static JsonValue Boolean(bool value)
        {
            return new JsonValue(value ? TrueToken : FalseToken);
        }

        public static JsonValue Integer(long value)
        {
            string text = value.ToString(CultureInfo.InvariantCulture);
            return new JsonValue(Encoding.ASCII.GetBytes(text));
        }

        public static JsonValue FromUInt64(ulong value)
        {
            if (value > long.MaxValue)
            {
                throw CodecErrors.IntegerRange();
            }
            return Integer((long)value);
        }

        public static JsonValue Text(string value)
        {
            if (value == null)
            {
                throw CodecErrors.NullArgument("$");
            }
            long minimumSize = (long)value.Length + 2L;
            if (minimumSize > JsonCodec.MaxEncodedBytes)
            {
                throw CodecErrors.SizeLimit("$", "text", minimumSize);
            }
            return new JsonValue(CreateStringToken(value, true, "$"));
        }

        public static JsonValue Array(params JsonValue[] elements)
        {
            if (elements == null)
            {
                throw CodecErrors.NullArgument("$");
            }

            long lowerBound = elements.Length == 0 ? 2L : checked(2L * elements.Length + 1L);
            if (lowerBound > JsonCodec.MaxEncodedBytes)
            {
                throw CodecErrors.SizeLimit("$", "array", lowerBound);
            }

            JsonValue[] copy = new JsonValue[elements.Length];
            System.Array.Copy(elements, 0, copy, 0, elements.Length);
            int maximumChildDepth = 0;
            for (int i = 0; i < copy.Length; i++)
            {
                if (copy[i] == null)
                {
                    throw CodecErrors.NullArgument("$[" + i + "]");
                }
                if (copy[i].depth > maximumChildDepth)
                {
                    maximumChildDepth = copy[i].depth;
                }
            }

            int attemptedDepth = maximumChildDepth + 1;
            if (attemptedDepth > JsonCodec.MaxDepth)
            {
                throw CodecErrors.DepthLimit("array", attemptedDepth);
            }

            long exactSize = copy.Length == 0 ? 2L : 2L + copy.Length - 1L;
            for (int i = 0; i < copy.Length; i++)
            {
                exactSize = checked(exactSize + copy[i].encodedByteCount);
            }
            if (exactSize > JsonCodec.MaxEncodedBytes)
            {
                throw CodecErrors.SizeLimit("$", "array", exactSize);
            }
            return new JsonValue(copy, (int)exactSize, attemptedDepth);
        }

        public static JsonValue Object(params JsonMember[] members)
        {
            if (members == null)
            {
                throw CodecErrors.NullArgument("$");
            }

            long lowerBound = members.Length == 0 ? 2L : checked(5L * members.Length + 1L);
            if (lowerBound > JsonCodec.MaxEncodedBytes)
            {
                throw CodecErrors.SizeLimit("$", "object", lowerBound);
            }

            JsonMember[] copy = new JsonMember[members.Length];
            System.Array.Copy(members, 0, copy, 0, members.Length);
            Dictionary<string, bool> keys = new Dictionary<string, bool>(StringComparer.Ordinal);
            int maximumChildDepth = 0;
            for (int i = 0; i < copy.Length; i++)
            {
                JsonMember member = copy[i];
                if (member == null)
                {
                    throw CodecErrors.NullArgument("$.members[" + i + "]");
                }
                if (keys.ContainsKey(member.Key))
                {
                    throw CodecErrors.DuplicateKey(i);
                }
                keys.Add(member.Key, true);
                if (member.Value.depth > maximumChildDepth)
                {
                    maximumChildDepth = member.Value.depth;
                }
            }

            int attemptedDepth = maximumChildDepth + 1;
            if (attemptedDepth > JsonCodec.MaxDepth)
            {
                throw CodecErrors.DepthLimit("object", attemptedDepth);
            }

            long exactSize = copy.Length == 0 ? 2L : 2L + copy.Length - 1L + copy.Length;
            for (int i = 0; i < copy.Length; i++)
            {
                exactSize = checked(exactSize + copy[i].KeyToken.Length);
                exactSize = checked(exactSize + copy[i].Value.encodedByteCount);
            }
            if (exactSize > JsonCodec.MaxEncodedBytes)
            {
                throw CodecErrors.SizeLimit("$", "object", exactSize);
            }
            return new JsonValue(copy, (int)exactSize, attemptedDepth);
        }

        public int EncodedByteCount
        {
            get
            {
                return encodedByteCount;
            }
        }

        internal JsonValueKind Kind { get { return kind; } }
        internal byte[] ScalarToken { get { return scalarToken; } }
        internal JsonValue[] Elements { get { return elements; } }
        internal JsonMember[] Members { get { return members; } }

        internal static void ValidateKeyUnicode(string value)
        {
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                if (c >= '\uD800' && c <= '\uDBFF')
                {
                    if (i + 1 >= value.Length || value[i + 1] < '\uDC00' || value[i + 1] > '\uDFFF')
                    {
                        throw CodecErrors.KeyUnicode(i);
                    }
                    i++;
                }
                else if (c >= '\uDC00' && c <= '\uDFFF')
                {
                    throw CodecErrors.KeyUnicode(i);
                }
            }
        }

        internal static byte[] CreateStringToken(string value, bool replaceInvalidSurrogates, string path)
        {
            StringBuilder builder = new StringBuilder(value.Length + 2);
            AppendChecked(builder, '"', path);
            int segmentStart = 0;
            int i = 0;
            while (i < value.Length)
            {
                char c = value[i];
                bool validPair = c >= '\uD800' && c <= '\uDBFF'
                    && i + 1 < value.Length
                    && value[i + 1] >= '\uDC00' && value[i + 1] <= '\uDFFF';
                bool invalidSurrogate = (c >= '\uD800' && c <= '\uDFFF') && !validPair;
                bool escaped = c == '"' || c == '\\' || c == '\n' || c == '\r' || c == '\t' || c < '\u0020';

                if (validPair)
                {
                    i += 2;
                    continue;
                }
                if (!invalidSurrogate && !escaped)
                {
                    i++;
                    continue;
                }

                AppendChecked(builder, value, segmentStart, i - segmentStart, path);
                if (invalidSurrogate)
                {
                    if (!replaceInvalidSurrogates)
                    {
                        throw new InvalidOperationException("Validated object key became malformed before encoding.");
                    }
                    AppendChecked(builder, '\uFFFD', path);
                }
                else if (c == '"')
                {
                    AppendChecked(builder, "\\\"", path);
                }
                else if (c == '\\')
                {
                    AppendChecked(builder, "\\\\", path);
                }
                else if (c == '\n')
                {
                    AppendChecked(builder, "\\n", path);
                }
                else if (c == '\r')
                {
                    AppendChecked(builder, "\\r", path);
                }
                else if (c == '\t')
                {
                    AppendChecked(builder, "\\t", path);
                }
                else
                {
                    const string Hex = "0123456789abcdef";
                    EnsureAppendCapacity(builder, 6, path);
                    builder.Append('\\');
                    builder.Append('u');
                    builder.Append(Hex[(c >> 12) & 0xF]);
                    builder.Append(Hex[(c >> 8) & 0xF]);
                    builder.Append(Hex[(c >> 4) & 0xF]);
                    builder.Append(Hex[c & 0xF]);
                }
                i++;
                segmentStart = i;
            }
            AppendChecked(builder, value, segmentStart, value.Length - segmentStart, path);
            AppendChecked(builder, '"', path);

            string token = builder.ToString();
            try
            {
                UTF8Encoding utf8 = new UTF8Encoding(false, true);
                int byteCount = utf8.GetByteCount(token);
                if (byteCount > JsonCodec.MaxEncodedBytes)
                {
                    throw CodecErrors.SizeLimit(path, "text", byteCount);
                }
                byte[] bytes = utf8.GetBytes(token);
                if (bytes.Length != byteCount)
                {
                    throw new InvalidOperationException("Strict UTF-8 conversion length mismatch.");
                }
                return bytes;
            }
            catch (EncoderFallbackException e)
            {
                throw new InvalidOperationException("Strict UTF-8 conversion rejected a scalarized token.", e);
            }
        }

        private static void AppendChecked(StringBuilder builder, char value, string path)
        {
            EnsureAppendCapacity(builder, 1, path);
            builder.Append(value);
        }

        private static void AppendChecked(StringBuilder builder, string value, string path)
        {
            EnsureAppendCapacity(builder, value.Length, path);
            builder.Append(value);
        }

        private static void AppendChecked(StringBuilder builder, string value, int start, int length, string path)
        {
            EnsureAppendCapacity(builder, length, path);
            builder.Append(value, start, length);
        }

        private static void EnsureAppendCapacity(StringBuilder builder, int addition, string path)
        {
            if ((long)builder.Length + addition > JsonCodec.MaxEncodedBytes)
            {
                throw CodecErrors.SizeLimit(path, "text", JsonCodec.MaxEncodedBytes + 1L);
            }
        }
    }
}
