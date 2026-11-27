# Codec vector program format

One file holds many cases. Each case is a postfix program over the public
factories, so the C# harness and the Python shadow evaluate the same calls in
the same order and therefore surface the same first failure.

    case <id> [tag ...]
    <op> [arg ...]
    ...
    <expectation>
    end

Operations act on the stack. Text and keys use four hex digits per UTF-16
code unit, so a lone surrogate has an unambiguous spelling. Use `-` for the
empty string.

    null                       push JsonValue.Null
    bool true|false            push JsonValue.Boolean
    int <decimal>              push JsonValue.Integer(long)
    uint64 <decimal>           push JsonValue.FromUInt64(ulong)
    text <hex>                 push JsonValue.Text(string)
    text-null                  JsonValue.Text((string)null)
    member <hex>               pop value; push JsonMember.Create(key, value)
    member-nullkey             pop value; JsonMember.Create(null, value)
    member-nullvalue <hex>     JsonMember.Create(key, (JsonValue)null)
    array <n>                  pop n values; push JsonValue.Array(new JsonValue[]{...})
    array-params-null          JsonValue.Array((JsonValue[])null)
    array-literal-null         JsonValue.Array(null)
    array-single-null          JsonValue.Array((JsonValue)null)
    array-x-null               pop x; JsonValue.Array(x, null)
    array-with-null <n> <i>    pop n values; explicit array of n+1 with null at i
    object <n>                 pop n members; push JsonValue.Object(new JsonMember[]{...})
    object-params-null         JsonValue.Object((JsonMember[])null)
    object-literal-null        JsonValue.Object(null)
    object-single-null         JsonValue.Object((JsonMember)null)
    object-var-null            JsonMember m = null; JsonValue.Object(m)
    object-m-null              pop m; JsonValue.Object(m, null)
    object-with-null <n> <i>   pop n members; explicit member array of n+1 with null at i
    encode-null                JsonCodec.Encode(null)
    text-runs <u:n,...>        push JsonValue.Text of repeated code-unit runs
    member-runs <u:n,...>      pop value; JsonMember.Create(run key, value)
    member-nullvalue-runs <r>  JsonMember.Create(run key, (JsonValue)null)
    member-nullkey-nullvalue   JsonMember.Create(null, (JsonValue)null)
    member-index-repeat <n>    pop value; push n members keyed "0".."n-1" (invariant decimal), all sharing value
    dup                        push the top-of-stack reference again (shared subtree)
    null-repeat <n>            push n references to one JsonValue.Null

Use one expectation per case. `expect ok <hex>` specifies the output bytes.
For outputs too large to store literally, `expect ok-size <n>` specifies their
length. The harness records the output SHA-256 for comparison with the shadow.
For an expected error, give the diagnostic fields in the following order.

```text
expect error <code> <path> <actualKind> <limit|-> <observed|-> <utf16Offset|-> <expected-rule-b64>
```

Use `-` for an absent limit, observed value or UTF-16 offset. Encode the
expected rule in Base64.

A program that completes leaves exactly one `JsonValue`. The harness checks
that `EncodedByteCount`, `Encode(v).Length` and `ToArray().Length` agree, then
compares the bytes from two `Encode` calls and checks the expectation. For
a `CodecException` at any operation, the harness compares each diagnostic
field with `expect error`. Other exceptions are reported by CLR type. The
harness classifies an exact `NotImplementedException` marker as expected
absence only if the throwing member belongs to the codec scaffold. A
test-owned exception with the same marker is an unexpected failure.
