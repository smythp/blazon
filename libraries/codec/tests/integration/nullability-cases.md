# Codec compatibility cases

These comparisons describe what changes when an adapter moves from the legacy
Qud serializer to the typed JSON codec. The standalone vectors check the codec
results. `compare_legacy.py` checks recorded legacy behavior with the retained
serializer. Those checks run without a game.

## Null references and JSON null

- In `text-null-ref`, the legacy serializer writes `null` for
  `Serialize(null)`. `JsonValue.Text(null)` raises `codec.null_argument` at
  `$`.
- In `encode-null`, `JsonCodec.Encode(null)` raises `codec.null_argument`
  at `$`. Pass `JsonValue.Null` to encode the JSON literal `null`.
- In `member-null-value`, a legacy dictionary entry with a null value
  serializes as `{"x":null}`. `JsonMember.Create("x", (JsonValue)null)`
  raises `codec.null_argument` at `$.value`. Use
  `JsonMember.Create("x", JsonValue.Null)` to encode the same member.
- In `array-explicit-null-child`, the legacy list `List<object>{1,null,2}`
  serializes as `[1,null,2]`. The typed array factory rejects a null
  reference at `$[1]`. Pass `JsonValue.Null` as the middle child to encode
  the same array.

Qud's current subject names and text fields use `Value.Text`, which passes
the text to the immutable codec and rejects a null string. The check on the
412 historical datagrams establishes that their encoded data fits the codec's
profile. Nullability of incoming game strings depends on each caller.

## Object keys and integers

- In `dup-key-second`, the legacy serializer writes `{"x":1,"x":2}` if
  dictionary enumeration supplies the same key twice. The codec raises
  `codec.duplicate_key` at `$.members[1].key`.
- In `key-lone-high`, a key containing `a` followed by U+D800 becomes
  `"a�"` in the legacy output. The codec raises `codec.key_unicode` at
  `$.key` with UTF-16 offset 1. In
  `key-invalid-collision-rejected-not-merged`, keys U+D800 and U+DC00 each
  become `"�"` in the legacy output. The codec refuses the first key
  at offset 0.
- In `uint64-max`, the legacy serializer throws `OverflowException` for
  `ulong.MaxValue`. The codec raises `codec.integer_range` with limit
  9223372036854775807 and a null observed value.
- `transaction-shape` checks that `JsonValue.Integer(-1)` encodes a focus
  value of `-1`. `object-order-z-a` checks that the codec writes members in
  the order supplied, preserving the order observed in the legacy output
  when an adapter supplies them in that order.
