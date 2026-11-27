# JSON codec tests

The immutable JSON codec in [src](../src) encodes typed Source data. Qud uses
it directly for typed snapshots. For Source authoring and integration, see the
[Source library guide](../../source/README.md).

## Run the tests

Run the focused production mutation checks from the repository root. Each
command writes its generated sources, compiler logs and results to a fresh directory.

```sh
codec_work=$(mktemp -d)
python3 -B libraries/codec/tests/run-primary-mutations.py "$codec_work/mutations"
python3 -B libraries/codec/tests/selfcheck/primary_mutation_controls.py "$codec_work/controls"
python3 -B libraries/codec/tests/selfcheck/primary_reference_controls.py "$codec_work/references"
```

These commands use the checked-in literal vectors and Mono with local .NET
Framework 4.8 references. The mutation runner requires a passing baseline.
It compiles each mutation from a disposable copy of the codec sources against
`mscorlib` and runs the C# harness on the selected literals and built-in checks.
The accounting controls check both result parsers and the runner's use of
them. For the exact edits and expected failures, see the
[failure-injection ledger](failure-injection.md).

Set `CODEC_REFERENCE_DIR` to use a different reference directory. It applies
to the baseline, harness and every mutant compilation. The reference controls
run the full mutation check with a linked alternate directory and verify all
44 compiler argument sets. Missing framework files cause setup exit 2.

## Full conformance and infrastructure checks

The conformance and self-check runners use the checked-in vectors by default.
The public checkout has no historical Qud captures, so the corpus generator
reports a skip (exit 77) and both runners continue. To include capture checks,
set `BLAZON_CODEC_CAPTURE_DIR` to a directory containing `capture-manifest.json`
and the seven capture files. When capture inputs are supplied, missing or
invalid files fail the run.

```sh
sh libraries/codec/tests/run-standalone.sh [WORKDIR]
sh libraries/codec/tests/run-selfchecks.sh [WORKDIR]
```

The runners use Python 3, Mono with the .NET Framework 4.8 references and a
local .NET 8 SDK. They build offline. The self-check runner tests the independent
implementation, vectors, harness, verifiers and comparison tools. It also builds
`integration/LegacyBaseline.cs` with the retained Qud `BlazonJson.cs` after
verifying the serializer's recorded hash. The public run compares 81
literal cases. The optional corpus adds 412 captured datagrams. See the
[adapter compatibility cases](integration/nullability-cases.md) for examples.

The full conformance runner builds the library with C# 7 using
`mcs -nostdlib -r:/usr/lib/mono/4.8-api/mscorlib.dll` and checks its references
with `monodis --assemblyref`. The harness uses the DLL on Mono and compiles
the same sources directly on Mono and .NET 8. The .NET 8 harness links the
canonical sources with language version 7.0 and restores offline into an
isolated cache. Checks also inspect the evaluated compile items and build the
canonical net48 SDK project offline. A reference directory override applies
to every Mono compile, including the harness-only `System` and `System.Core`
references.

The default cultures are invariant, fr-FR, de-DE and tr-TR. Set
`CODEC_CULTURES` to select a smaller set. The public run requires at least
4,702 vectors and runs 24 built-in checks per culture. The comparator
requires complete, identical inventories, a passing verdict for every case and
agreement with the independent implementation.

Each harness leg prints `leg NAME exit=N` and has a timeout of 900 seconds
by default. Set `CODEC_LEG_TIMEOUT` to change it. The shadow and comparison
steps use `CODEC_SHADOW_TIMEOUT`, which defaults to 1,200 seconds. The runner
fails on a nonzero leg exit, including exit 124 on timeout. Exit 2 indicates
a setup failure. The comparison reports absence of the primary implementation
only when all failures have the exact scaffold marker and throwing origin and
the inventories, dumps and child status records are complete and valid. Its
controls reject a test-owned exception with the same marker.

The runner controls use a fake `mono` on `PATH` to fail one leg and hang
another. The runner must record both exits and report failure. The shadow
tests cache results at the 1 MiB limit and check restoration by object
identity after mutation.

## How the expected results are checked

- `vectors/vectors.py` has 186 hand-derived cases with literal bytes and
  diagnostic fields. Its `legacy` fields record the old serializer's
  observed behavior. Generated cases cover all lone UTF-16 surrogates in
  both key and value positions, for 4,096 invocations. See the
  [vector program format](vectors/FORMAT.md).
- `shadow/codec_shadow.py` independently implements UTF-8 encoding, escaping,
  limits and error precedence. `shadow/test_shadow.py` checks it against
  literals and any configured capture corpus, and runs the mutation controls.
- The comparator decodes successful payloads with strict UTF-8 and a JSON
  decoder that rejects duplicate keys and nonfinite numbers. It then compares
  the result with the independently scalarized model in `decoded_model.py`.
- With capture inputs, `vectors/build_corpus.py` checks hashes and counts, then builds
  412 vectors from the retained datagrams. The corpus includes a 601,284-byte
  payload the transport refused. `vectors/corpus-manifest.json` pins the
  digest of each record.

## Test files

- `vectors/emit_vectors.py` writes literal, property, corpus and surrogate
  programs for the harness.
- `harness/Conformance.cs` runs vectors and built-in checks. It supports
  `--selftest` and `--dump`. `harness/Conformance.Net8.csproj` builds the
  .NET 8 source-inclusion harness.
- `compile-negative/run.sh` checks allowed and forbidden API call shapes.
- `verify-source-inclusion.py` checks source membership and hashes.
  `verify-dependencies.py` checks compiler and package dependencies.
- `compare_runs.py` compares results across runtimes, cultures and the
  independent implementation. `selfcheck/` contains the controls for the
  verifiers, comparator and runner.
