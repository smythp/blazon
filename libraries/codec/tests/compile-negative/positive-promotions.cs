// expect-compile
using Blazon.Source.Codec;
static class Probe
{
    static JsonValue[] V()
    {
        byte b = 255; sbyte sb = -128; short s = -32768; ushort us = 65535; int i = int.MinValue; uint u = uint.MaxValue; char c = '7';
        return new[] { JsonValue.Integer(b), JsonValue.Integer(sb), JsonValue.Integer(s), JsonValue.Integer(us), JsonValue.Integer(i), JsonValue.Integer(u), JsonValue.Integer(c), JsonValue.Integer('7') };
    }
}
