// expect-error: CS1503
using System.Collections.Generic;
using Blazon.Source.Codec;
static class Probe { static JsonValue V() { return JsonValue.Array(new List<JsonValue>()); } }
