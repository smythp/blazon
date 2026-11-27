// expect-error: CS1503
using Blazon.Source.Codec;
static class Probe { static JsonValue V() { return JsonValue.Boolean("true"); } }
