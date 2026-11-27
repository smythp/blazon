// expect-error: CS0117
using Blazon.Source.Codec;
static class Probe { static JsonValue V() { return JsonValue.Raw("{}"); } }
