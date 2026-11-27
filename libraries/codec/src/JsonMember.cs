using System;

namespace Blazon.Source.Codec
{
    /// <summary>
    /// One ordered object member.
    /// </summary>
    public sealed class JsonMember
    {
        private readonly string key;
        private readonly byte[] keyToken;
        private readonly JsonValue value;

        private JsonMember(string key, byte[] keyToken, JsonValue value)
        {
            this.key = key;
            this.keyToken = keyToken;
            this.value = value;
        }

        public static JsonMember Create(string key, JsonValue value)
        {
            if (key == null)
            {
                throw CodecErrors.NullArgument("$.key");
            }
            if (value == null)
            {
                throw CodecErrors.NullArgument("$.value");
            }

            long minimumSize = (long)key.Length + 2L;
            if (minimumSize > JsonCodec.MaxEncodedBytes)
            {
                throw CodecErrors.SizeLimit("$.key", "text", minimumSize);
            }

            JsonValue.ValidateKeyUnicode(key);
            byte[] token = JsonValue.CreateStringToken(key, false, "$.key");
            return new JsonMember(key, token, value);
        }

        internal string Key { get { return key; } }
        internal byte[] KeyToken { get { return keyToken; } }
        internal JsonValue Value { get { return value; } }
    }
}
