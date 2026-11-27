using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace Blazon
{
    /// <summary>
    /// Minimal JSON serializer for the datagram envelope: null, bool, string,
    /// integral numbers, Dictionary&lt;string, object&gt; and List&lt;object&gt;.
    /// Hand-rolled so the bridge has no serializer dependency and its output is
    /// deterministic. Invalid UTF-16 (lone surrogates) is replaced rather than
    /// thrown, mirroring the OpenEnroth bridge's error_handler_t::replace.
    /// </summary>
    public static class BlazonJson
    {
        public static string Serialize(object value)
        {
            StringBuilder builder = new StringBuilder(256);
            Write(builder, value);
            return builder.ToString();
        }

        private static void Write(StringBuilder builder, object value)
        {
            if (value == null)
            {
                builder.Append("null");
                return;
            }
            if (value is bool flag)
            {
                builder.Append(flag ? "true" : "false");
                return;
            }
            if (value is string text)
            {
                WriteString(builder, text);
                return;
            }
            if (value is int || value is long || value is uint || value is ulong
                || value is short || value is ushort || value is byte || value is sbyte)
            {
                builder.Append(System.Convert.ToInt64(value).ToString(CultureInfo.InvariantCulture));
                return;
            }
            if (value is double number)
            {
                builder.Append(number.ToString("R", CultureInfo.InvariantCulture));
                return;
            }
            if (value is IDictionary<string, object> map)
            {
                builder.Append('{');
                bool first = true;
                foreach (KeyValuePair<string, object> entry in map)
                {
                    if (!first)
                    {
                        builder.Append(',');
                    }
                    first = false;
                    WriteString(builder, entry.Key);
                    builder.Append(':');
                    Write(builder, entry.Value);
                }
                builder.Append('}');
                return;
            }
            if (value is IEnumerable sequence)
            {
                builder.Append('[');
                bool first = true;
                foreach (object item in sequence)
                {
                    if (!first)
                    {
                        builder.Append(',');
                    }
                    first = false;
                    Write(builder, item);
                }
                builder.Append(']');
                return;
            }
            WriteString(builder, value.ToString());
        }

        private static void WriteString(StringBuilder builder, string text)
        {
            builder.Append('"');
            for (int i = 0; i < text.Length; i++)
            {
                char c = text[i];
                switch (c)
                {
                    case '"':
                        builder.Append("\\\"");
                        break;
                    case '\\':
                        builder.Append("\\\\");
                        break;
                    case '\n':
                        builder.Append("\\n");
                        break;
                    case '\r':
                        builder.Append("\\r");
                        break;
                    case '\t':
                        builder.Append("\\t");
                        break;
                    default:
                        if (c < ' ')
                        {
                            builder.Append("\\u").Append(((int)c).ToString("x4"));
                        }
                        else if (char.IsHighSurrogate(c))
                        {
                            if (i + 1 < text.Length && char.IsLowSurrogate(text[i + 1]))
                            {
                                builder.Append(c).Append(text[i + 1]);
                                i++;
                            }
                            else
                            {
                                builder.Append('�');
                            }
                        }
                        else if (char.IsLowSurrogate(c))
                        {
                            builder.Append('�');
                        }
                        else
                        {
                            builder.Append(c);
                        }
                        break;
                }
            }
            builder.Append('"');
        }
    }
}
