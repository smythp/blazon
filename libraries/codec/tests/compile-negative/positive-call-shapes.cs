// expect-compile
using Blazon.Source.Codec;
static class Probe
{
    static void V()
    {
        JsonMember m = null;
        JsonValue x = JsonValue.Null;
        JsonValue[] a = { JsonValue.Array(), JsonValue.Array(null), JsonValue.Array((JsonValue[])null), JsonValue.Array((JsonValue)null), JsonValue.Array(x, null),
            JsonValue.Object(), JsonValue.Object(null), JsonValue.Object((JsonMember[])null), JsonValue.Object((JsonMember)null), JsonValue.Object(m), JsonValue.Object(m, null),
            JsonValue.Text((string)null), JsonValue.Array(JsonValue.Null), JsonValue.Object(JsonMember.Create("x", JsonValue.Null)) };
        JsonMember[] ms = { JsonMember.Create(null, JsonValue.Null), JsonMember.Create("x", (JsonValue)null) };
        EncodedJson e = JsonCodec.Encode(null);
        int n = JsonCodec.MaxEncodedBytes + JsonCodec.MaxDepth + a.Length + ms.Length;
        long? l = ((CodecException)null).Limit;
    }
}
