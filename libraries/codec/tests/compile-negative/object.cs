// expect-error: CS1503
using Blazon.Source.Codec;
static class Probe { static EncodedJson V() { return JsonCodec.Encode(new object()); } }
