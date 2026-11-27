# Codec failure-injection checks

The [codec test guide](README.md) gives the commands. `run-selfchecks.sh`
runs controls against the independent implementation, harness, verifiers
and comparator. `run-primary-mutations.py` checks 42 defects in disposable
copies of the production codec. The separate `run-standalone.sh` runs the
unmodified codec in all three modes and four cultures.

## How the mutation runner counts detections

The runner requires 92 passing baseline results, covering 22 selected literals
and 24 built-ins in invariant and tr-TR cultures. Each mutant runs in invariant
culture and must produce 46 results. The custom negative-sign built-in sets
its own culture. The codec builds with C# 7 and a single `mscorlib` reference.
The runner retains the exact edit, compiler output, child output and results.

Every result must have the expected culture and inventory, with a valid
header, unique rows and a matching summary. The baseline must exit with 0
and the mutant with 1. The named result must match the exact expected kind,
verdict and diagnostic detail. Missing, malformed or duplicate results,
unexpected exits, unrelated exceptions and surviving mutations fail the
run. The harness fails when zero cases run, and the full comparator requires
a minimum inventory through `--min-cases`.

`selfcheck/primary_mutation_controls.py` runs 157 accounting controls,
including a bounded timeout child. `selfcheck/primary_reference_controls.py`
verifies that alternate framework references reach all 44 compiler
invocations. Missing and empty reference directories must fail setup with
exit 2.

## Shadow mutations

`shadow/test_shadow.py::NegativeControls` checks these changes.

- Skip key Unicode validation. Detected by `key-lone-high`, `key-invalid-collision-rejected-not-merged`, `key-pair-then-lone-offset-2`.
- Skip duplicate detection. Detected by `dup-key-second`, `dup-key-empty`, `dup-key-supplementary`.
- Case-folding (culture-like) duplicate comparison. Detected by `object-keys-case-distinct`, `object-keys-turkish-i-distinct`.
- Replacement as deletion. Detected by `text-lone-high`, `text-lone-low`, `text-high-high-low`, `size-replacement-exact-over`.
- Replacement doubled. Detected by `text-lone-high`, `text-high-high-low`, `text-trailing-high`.
- Lone surrogate preserved. Detected by `text-lone-low`, `text-low-high`, `text-leading-low`.
- Lone surrogate turned into an escape. Detected by `text-lone-low`, `text-low-high`.
- Use the short escape `\b` in place of `\u0008`. Detected by `text-backspace-formfeed`, `text-all-c0`, `text-probe-escapes`.
- Uppercase hex escape. Detected by `text-all-c0`.
- BOM inserted. Detected by `null-root`, `text-empty`, `array-empty`.
- Allow a token one byte beyond the size limit. Detected by `size-replacement-mixed-plus-1`, `size-key-three-byte-mixed-plus-1`.
- Count UTF-16 units in place of UTF-8 bytes. Detected by `size-two-byte-exact-over`, `size-replacement-exact-over`, `size-four-byte-exact-over`, `size-key-exact-over`.
- Omit a punctuation byte. Detected by `size-array-brackets-overflow`, `array-mixed`, `nested-depth-3` (shadow's own write/length self-check fires).
- Count a shared node once. Detected by `size-shared-subtree-pair-over`, `size-dag-doubling-refused`.
- Remove the depth check. Detected by `depth-65-arrays`, `depth-much-deeper-fails-at-65`, `depth-before-size`.
- Depth off by one. Detected by `depth-64-arrays`, `depth-64-empty-array-root`.
- Remove the size check. Detected by `size-array-brackets-overflow`, `size-array-comma-overflow`.
- Keys counted as a container level. Detected by `depth-keys-do-not-count`, `depth-64-objects`.
- Unchecked uint64 narrowing. Detected by `uint64-max`, `uint64-signed-max-plus-1`.
- Sorted keys. Detected by `object-order-z-a`, `object-order-mixed-scripts`, `transaction-shape`.
- Wrong null-child path. Detected by `array-single-null`, `array-x-null`, `array-explicit-null-child`.
- Null member skipped (precedence). Detected by `object-single-null`, `object-m-null`.
- Report the chunk size in the quota refusal, where the expected value is 1,048,577. Detected by `size-u0001-escape-quota`.

## Harness and verifier controls

- `Conformance.exe --selftest` checks rejection of wrong bytes, swallowed
  errors, unexpected success, mismatches in each diagnostic field, a set
  `ParamName` and an incorrect size. Its exception controls require the exact
  scaffold marker and an origin in the codec. A test-owned lookalike must
  fail. The harness rejects missing, empty, malformed and duplicate-ID
  vector input with exit 2.
- The 30 controls in `selfcheck/compare_negative_controls.py` cover removed
  runs, swallowed exceptions, skipped cultures, missing cases and built-ins,
  shadow disagreements, mismatched or empty inventories and inventories below
  the required size. They also cover invalid UTF-8, duplicate keys, nonfinite
  payloads with valid hashes and hash corruption. The comparator reports
  each verdict class and gives a cause for non-passing runs.
- The 16 controls in `selfcheck/verify_negative_controls.py` cover missing,
  duplicate, stale and extra sources and compile items. They include
  Release-only extras in both SDK projects, unsorted manifests and changed
  or incomplete staged files.
- `compile-negative/run.sh` uses 15 files. Forbidden overloads must fail with
  the named compiler error, and allowed call shapes must compile.
  `verify-dependencies.py` checks the `mscorlib` dependency, pinned project
  settings, an empty isolated package cache and the absence of package
  references.
- The corpus preparation controls in `shadow/test_shadow.py` check manifest
  counts and hashes, record hashes, duplicate keys, floats, nonfinite constants
  and out-of-range integers. `run-selfchecks.sh` checks the retained legacy
  serializer's hash before compiling it. The bounded legacy check covers 493
  observations and has 13 controls.
- The eight checks in `selfcheck/runner_negative_controls.sh` include a nested
  run with a fake `mono` that fails the DLL leg and hangs the source leg past
  `CODEC_LEG_TIMEOUT`. The runner must retain both leg statuses and exit 1.
  A separate control shows how piping the child through `tee` under POSIX
  `sh` can hide the child's failure.
- `selfcheck/repair_controls.py` runs 30 controls. They cover accepting
  compiled fixtures, exposed child state, legal Object overrides, exact
  argument exceptions, malformed input, object identity, alternate
  references and termination of a child that ignores TERM. They also check
  exact edit anchors, complete inventories and the origin of absence
  exceptions. The independent model checks successful literal, property
  and corpus cases. The full shadow suite has 42 tests, including 23
  semantic shadow mutations.

## Production mutations

`KILL_EXPECTATIONS` in the runner pins the exact failure for each edit,
including byte hashes and diagnostic fields where applicable. For ownership
tests, the built-ins replace caller array elements with null. A missing clone
produces the exact `NullReferenceException` before byte comparison. When an
expected exception is absent, the harness's `ExpectError` helper emits the
sentinel `none - - - - - `. The runner counts that sentinel only with the
matching named assertion and complete results.

1. `skip_key_unicode_validation`: `key-lone-high`; expected an error and got bytes `{"a�":1}`.
2. `skip_duplicate_detection`: `dup-key-second`; expected an error and got bytes `{"x":1,"x":2}`.
3. `culture_case_insensitive_keys`: `object-keys-case-distinct`; CurrentCultureIgnoreCase produces `codec.duplicate_key $.members[1].key` under invariant culture, where the keys should be distinct.
4. `surrogate_replacement_deleted`: `text-lone-high`; bytes differ, expected 7, actual 4 (`"ab"`).
5. `surrogate_replacement_doubled`: `text-high-high-low`; bytes differ, expected 9, actual 12 (`22efbfbdefbfbdf090808022`).
6. `surrogate_preserved_translation`: `text-lone-high`; exact `System.InvalidOperationException: Strict UTF-8 conversion rejected a scalarized token.`
7. `surrogate_preserved_fallback_leak`: `text-lone-high`; exact `System.Text.EncoderFallbackException: Unable to translate Unicode character \\uD800 at index 2 to specified code page.`
8. `surrogate_replacement_escaped`: `text-lone-high`; bytes differ, expected 7, actual 10 (`"a\ufffdb"` as escaped ASCII bytes).
9. `backspace_short_escape`: `text-backspace-formfeed`; bytes differ, expected 14, actual 10 (`"\b\u000c"`).
10. `formfeed_short_escape`: `text-backspace-formfeed`; bytes differ, expected 14, actual 10 (`"\u0008\f"`).
11. `uppercase_hex_escape`: `text-all-c0`; bytes differ despite equal length 182; exact changed-byte hash pinned in the driver.
12. `leading_bom`: `null-root`; `contract-violation length disagreement count=4 Length=7 ToArray=7`.
13. `trailing_nul`: `null-root`; `contract-violation length disagreement count=4 Length=5 ToArray=5`.
14. `trailing_newline`: `null-root`; the same exact 4/5/5 length disagreement.
15. `integer_via_double`: `int-2p53-plus-1`; bytes differ, expected/actual length 16, mutated bytes `9007199254740992`.
16. `integer_current_culture`: `builtin-culture-custom-negative-sign`; `contract-violation expected -123 got NEG123`.
17. `unchecked_uint64_narrowing`: `uint64-max`; expected an error and got bytes `-1`.
18. `accepting_object_overload`: `builtin-api-shape`; `contract-violation JsonCodec.Encode accepts Object`. The harness checks the exposed API here. The 15 compile checks use the unmutated codec.
19. `remove_depth_limit`: `depth-65-arrays`; expected an error and got 131-byte nested-array output.
20. `depth_limit_off_by_one`: `depth-65-arrays`; the same exact invalid 131-byte output.
21. `remove_array_size_limit`: `size-array-brackets-overflow`; expected an error and got 1,048,577-byte output. The edit removes the array exact-size check and leaves the text early bound active.
22. `text_size_counts_utf16`: `size-two-byte-exact-over`; expected an error and got 1,048,578-byte output.
23. `array_omits_punctuation_byte`: `size-array-brackets-overflow`; exact writer guard `System.InvalidOperationException: Cached encoded length is smaller than the bytes to write.`
24. `shared_node_counted_once`: `size-shared-subtree-pair-over`; the same exact smaller-cache writer guard.
25. `unchecked_int_aggregate_sum`: `size-aggregate-observed-exceeds-int32`; the same exact smaller-cache writer guard.
26. `array_early_bound_too_large`: `builtin-maximum-array-element-count`; error/fail with `codec.size_limit $ array`, limit 1,048,576, observed 1,048,577.
27. `arbitrary_array_element_quota`: `size-array-many-nulls-fit`; expected success and got the same size-limit diagnostic.
28. `quota_reports_chunk_end`: `size-u0001-escape-quota`; `fail observed 1048579!=1048577`, size-limit at `$`, text.
29. `cached_scalar_length_up`: `null-root`; exact `System.InvalidOperationException: Encoded byte count does not match bytes written.`
30. `cached_scalar_length_down`: `null-root`; exact smaller-cache writer guard from entry 23.
31. `omit_value_array_clone`: `builtin-source-array-mutation-after-construction`; exact `System.NullReferenceException: Object reference not set to an instance of an object`.
32. `omit_member_array_clone`: `builtin-member-array-mutation-after-construction`; the same exact null-reference exception. `builtin-null-placeholder-then-fixed` passes these mutants.
33. `expose_encoded_buffer`: `null-root`; `contract-violation ToArray returned the same array twice`.
34. `copyto_partial_write`: `builtin-copyto-invalid-arguments-no-partial-write`; `contract-violation partial write on invalid CopyTo`.
35. `wrong_null_exception_type`: `text-null-ref`; exact `System.ArgumentException: mutant`.
36. `codec_exception_subclass`: `text-null-ref`; exact `Blazon.Source.Codec.MutantCodecException: A non-null CLR reference is required.`
37. `codec_exception_param_name`: `text-null-ref`; `fail paramname-not-null` with the otherwise expected null-argument diagnostic.
38. `duplicate_before_null_member`: `null-member-before-duplicate`; `fail code codec.duplicate_key!=codec.null_argument`, at `$.members[2].key`.
39. `key_unicode_before_length`: `size-key-length-before-unicode`; `fail code codec.key_unicode!=codec.size_limit`, at `$.key`, UTF-16 offset 0.
40. `key_quota_before_unicode`: `size-key-unicode-before-quota`; `fail code codec.size_limit!=codec.key_unicode`, at `$.key`, observed 1,048,577.
41. `size_before_depth`: `depth-before-size`; `fail code codec.size_limit!=codec.depth_limit`, array at `$`, observed 1,048,578.
42. `encode_pooled_output_buffer`: `builtin-encoded-result-survives-next-equal-length-encode`; `contract-violation retained result changed after equal-length Encode`. The second equal-length encode changes the first result's backing bytes.

## Additional comparer checks

A separate experiment ran 116 non-size literals and the 23 built-ins that
existed at the time across invariant, fr-FR, de-DE and tr-TR cultures, for
556 results per run. The baseline exited 0. Replacing ordinal comparison
with `CurrentCulture` or `InvariantCulture` caused four failures each at
`object-keys-nfc-nfd-distinct`. `OrdinalIgnoreCase` caused eight, across
`object-keys-case-distinct` and `object-keys-turkish-i-distinct`.
Every failure raised the duplicate-key diagnostic at `$.members[1].key`,
and each mutant exited 1. The focused production mutation runner counts
its 42 edits separately.

`emit_vectors.property_cases` uses seed `20261103` to generate 420 cases.
