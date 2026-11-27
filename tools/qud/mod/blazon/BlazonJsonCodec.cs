using System;
using System.Collections.Generic;
using Blazon.Source.Codec;

namespace Blazon
{
    /// <summary>
    /// A Qud-local adapter from the bridge's deliberately small CLR value
    /// vocabulary to the closed immutable JSON codec. It accepts only the
    /// concrete containers the bridge builds; it never dispatches through
    /// IEnumerable, reflection or ToString.
    /// </summary>
    internal static class BlazonJsonCodec
    {
        internal static byte[] Encode(object value)
        {
            JsonValue converted = Convert(value, "$", new List<object>());
            try
            {
                return JsonCodec.Encode(converted).ToArray();
            }
            catch (CodecException error)
            {
                throw BlazonJsonConversionException.FromCodec(error, "$", error);
            }
        }

        private static JsonValue Convert(object value, string path, List<object> ancestors)
        {
            if (value == null)
            {
                throw BlazonJsonConversionException.Create(
                    "codec.null_argument", path, "non-null CLR reference", "null-reference");
            }

            Type type = value.GetType();
            if (type == typeof(string))
            {
                return CreateValue(delegate { return JsonValue.Text((string)value); }, path);
            }
            if (type == typeof(bool))
            {
                return JsonValue.Boolean((bool)value);
            }
            if (type == typeof(sbyte))
            {
                return JsonValue.Integer((sbyte)value);
            }
            if (type == typeof(byte))
            {
                return JsonValue.Integer((byte)value);
            }
            if (type == typeof(short))
            {
                return JsonValue.Integer((short)value);
            }
            if (type == typeof(ushort))
            {
                return JsonValue.Integer((ushort)value);
            }
            if (type == typeof(int))
            {
                return JsonValue.Integer((int)value);
            }
            if (type == typeof(uint))
            {
                return JsonValue.Integer((uint)value);
            }
            if (type == typeof(long))
            {
                return JsonValue.Integer((long)value);
            }
            if (type == typeof(ulong))
            {
                return CreateValue(delegate { return JsonValue.FromUInt64((ulong)value); }, path);
            }
            if (type == typeof(Dictionary<string, object>))
            {
                return ConvertObject((Dictionary<string, object>)value, path, ancestors);
            }
            if (type == typeof(List<object>))
            {
                return ConvertArray((List<object>)value, path, ancestors);
            }

            throw BlazonJsonConversionException.Create(
                "codec.unsupported_type", path,
                "string, boolean, integral CLR value, concrete Dictionary<string, object>, or concrete List<object>",
                type.FullName ?? type.Name);
        }

        private static JsonValue ConvertObject(
            Dictionary<string, object> value, string path, List<object> ancestors)
        {
            EnterContainer(value, path, "object", ancestors);
            try
            {
                JsonMember[] members = new JsonMember[value.Count];
                int index = 0;
                foreach (KeyValuePair<string, object> pair in value)
                {
                    string memberPath = path + ".members[" + index + "]";
                    JsonValue child = Convert(pair.Value, memberPath + ".value", ancestors);
                    try
                    {
                        members[index] = JsonMember.Create(pair.Key, child);
                    }
                    catch (CodecException error)
                    {
                        string errorPath = error.Path == "$.key"
                            ? memberPath + ".key"
                            : memberPath + ".value";
                        throw BlazonJsonConversionException.FromCodec(error, errorPath, error);
                    }
                    index++;
                }
                return CreateValue(delegate { return JsonValue.Object(members); }, path);
            }
            finally
            {
                ancestors.RemoveAt(ancestors.Count - 1);
            }
        }

        private static JsonValue ConvertArray(List<object> value, string path, List<object> ancestors)
        {
            EnterContainer(value, path, "array", ancestors);
            try
            {
                JsonValue[] elements = new JsonValue[value.Count];
                for (int i = 0; i < value.Count; i++)
                {
                    elements[i] = Convert(value[i], path + "[" + i + "]", ancestors);
                }
                return CreateValue(delegate { return JsonValue.Array(elements); }, path);
            }
            finally
            {
                ancestors.RemoveAt(ancestors.Count - 1);
            }
        }

        private static void EnterContainer(
            object value, string path, string kind, List<object> ancestors)
        {
            // Reject the 65th container before recursing into it. This bounds
            // adapter stack use independently of the immutable codec's own
            // construction-time depth check.
            if (ancestors.Count >= JsonCodec.MaxDepth)
            {
                throw BlazonJsonConversionException.Create(
                    "codec.depth_limit", path, "container depth <= 64", kind,
                    JsonCodec.MaxDepth, ancestors.Count + 1L, null);
            }
            for (int i = 0; i < ancestors.Count; i++)
            {
                if (object.ReferenceEquals(ancestors[i], value))
                {
                    throw BlazonJsonConversionException.Create(
                        "codec.cycle", path,
                        "acyclic concrete Dictionary<string, object>/List<object> graph", kind);
                }
            }
            ancestors.Add(value);
        }

        private static JsonValue CreateValue(Func<JsonValue> create, string path)
        {
            try
            {
                return create();
            }
            catch (CodecException error)
            {
                throw BlazonJsonConversionException.FromCodec(error, path, error);
            }
        }
    }

    /// <summary>A path-bearing local refusal from the Qud CLR adapter.</summary>
    internal sealed class BlazonJsonConversionException : ArgumentException
    {
        private BlazonJsonConversionException(
            string message, string code, string path, string expected, string actualKind,
            long? limit, long? observed, int? utf16Offset, Exception inner)
            : base(message, inner)
        {
            Code = code;
            Path = path;
            Expected = expected;
            ActualKind = actualKind;
            Limit = limit;
            Observed = observed;
            Utf16Offset = utf16Offset;
        }

        internal string Code { get; private set; }
        internal string Path { get; private set; }
        internal string Expected { get; private set; }
        internal string ActualKind { get; private set; }
        internal long? Limit { get; private set; }
        internal long? Observed { get; private set; }
        internal int? Utf16Offset { get; private set; }

        internal static BlazonJsonConversionException Create(
            string code, string path, string expected, string actualKind)
        {
            return Create(code, path, expected, actualKind, null, null, null);
        }

        internal static BlazonJsonConversionException Create(
            string code, string path, string expected, string actualKind,
            long? limit, long? observed, int? utf16Offset)
        {
            return new BlazonJsonConversionException(
                Describe(code, path, expected, actualKind, limit, observed, utf16Offset),
                code, path, expected, actualKind, limit, observed, utf16Offset, null);
        }

        internal static BlazonJsonConversionException FromCodec(
            CodecException error, string path, Exception inner)
        {
            return new BlazonJsonConversionException(
                Describe(error.Code, path, error.Expected, error.ActualKind,
                    error.Limit, error.Observed, error.Utf16Offset),
                error.Code, path, error.Expected, error.ActualKind,
                error.Limit, error.Observed, error.Utf16Offset, inner);
        }

        private static string Describe(
            string code, string path, string expected, string actualKind,
            long? limit, long? observed, int? utf16Offset)
        {
            string message = code + " at " + path + ": expected " + expected
                + ", got " + actualKind;
            if (limit.HasValue)
            {
                message += ", limit " + limit.Value;
            }
            if (observed.HasValue)
            {
                message += ", observed " + observed.Value;
            }
            if (utf16Offset.HasValue)
            {
                message += ", UTF-16 offset " + utf16Offset.Value;
            }
            return message;
        }
    }
}
