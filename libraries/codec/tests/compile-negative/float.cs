// expect-error: CS1503
using Blazon.Source.Codec;
static class Probe { static JsonValue V() { return JsonValue.Integer(1.5f); } }
