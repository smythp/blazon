# Source validator tests

`blazon/structure.py` uses the receiver-shape validator's five public stages.
`blazon/protocol.py` re-exports the validator's `SCHEMA` definition.

Run the validator tests from the repository root.

    python3 -B -m unittest discover -s blazon_source_validator/tests -t .
    python3 -B -m blazon_source_validator.tests.selfcheck
    python3 -B -m blazon_source_validator.tests.run_mutations --negative-controls
    python3 -B -m blazon_source_validator.tests.run_mutations
    python3 -B -m blazon_source_validator.tests.scaling --target shadow

For the standalone distribution, extract the sdist and install its wheel into a
virtual environment. From the extracted directory, use that environment's
Python with the default import path.

    python -B -m unittest discover -s tests -t .
    python -B -m tests.selfcheck
    python -B -m tests.run_mutations --negative-controls
    python -B -m tests.run_mutations

The unittest command checks the production validator. `selfcheck` checks the
independent implementation and the vectors. Negative controls intentionally
corrupt the independent implementation or harness and require exact assertion
markers. The default mutation runner requires a passing production baseline
before it applies each exact edit in the mutation manifest. A mutation counts
as detected when it triggers the named semantic assertion. Syntax, import and
tool failures and skipped tests are failures of the run.

`vectors.json` contains literal inputs and independently specified expected
fields. `shadow.py` implements the checks independently, with imports limited to
the standard library. The mutation manifest records the exact edits and
assertion names. Both test layouts use relative imports for sibling modules
and resolve test data paths relative to `__file__`.

## Integration and packaging

The repository's `tests/` directory contains game-free compatibility and
integration tests. `test_validator_compatibility.py` and
`test_validator_runtime_compatibility.py` check compatibility.
`validator_adoption.py` observes the production calls and requires them to
reach the public validator API. The root suite discovers that check through
`test_validator_adoption.py`. It uses the existing integration directly.
`validator_integration_mutations.py` and its manifest cover changes to that
integration.

The packaging and rollback check runs separately.

```sh
python3 -B -m tests.validator_packaging --output /tmp/validator-packaging.json
```

The rollback check requires a repository with the pinned pre-adoption commit.
It verifies the historical package tree, metadata and source hashes before
testing the rollback. A public checkout with only the initial release commit
cannot complete that check.

## Maintaining the tests

- Importing the validator must leave its tests unloaded. The self-check
  reads the syntax tree of the independent implementation and permits only
  its current standard-library imports.
- After intentionally changing literal corpus bytes, independently review the
  literal expectations, then refresh the SHA-256 and ordered IDs in
  `vector_inventory.json`. Update `coverage.json` and `mutation_manifest.json`
  together. Run `selfcheck` and `run_mutations --negative-controls` in both
  layouts. Missing, empty or unresolved test inputs fail setup.
- `definition_support.py` exposes internal companion records to the tests.
  Changes to the bindings or record layout can leave the literal
  `definitions.json`, ordered stable IDs, predicates and deep immutability
  intact. The runner injects a rule-specific early return in `_check` or
  bypasses the duplicate check in a disposable copy of `validation.py`.
  Separate exact edits and literal assertions check companion definitions and
  their use. Missing protocol definitions fail import. Empty definition data
  fails a semantic check.
- Mutation classification reads the exception message. Only explicit stub
  sentinels count as `PRIMARY_ABSENT`. Unexpected `NotImplementedError`,
  import errors, syntax errors and skipped tests fail the run.
- Root entry-point import assertions require each production entry point to
  use the checkout's sibling validator package and `blazon.protocol.SCHEMA`
  to be its definition. The suite reports eight ordering assertion-helper
  self-checks separately from integration mutations and fresh-process tests of
  imports from the wrong location.

## Focused checks

- Prefix checks combine the Python iterator spy (set and frozenset subclasses)
  with a bounded CPython tracemalloc comparison. Prefixes of 64 and 32768 IDs
  are built before measurement; one-eighth of their measured table-size growth
  distinguishes a transient C-level copy from fixed call/result allocation.
  Both successful and duplicate membership paths are checked for exact sets,
  frozen sets and their subclasses. The threshold applies only to the
  allocation test. Start with tracing disabled. The test stops tracing in a
  `finally` block. The constructor and copy controls must fail. An exact
  `frozenset.copy` call that returns the same object is a positive control.
  The scaling runner checks allocations before reporting descriptive timings.
- Exception propagation checks cover all five stages and their nested
  collection, lifetime and relationship getters with valid context. They
  require `RuntimeError` and `MemoryError` to propagate. The validator
  leaves opaque value and provenance contents uninspected. Separate checks
  cover invalid-argument precedence. The ledger records edits by stage.
- To check formatting, the tests use inputs with ordinary equality and
  access behavior that raise when formatted. They cover root and field
  diagnostics for missing and required values, wrong kinds, nonempty and
  minimum constraints, unsupported discriminators, literals, relationships
  and duplicates. The field-level `repr` and `str` controls must trigger named
  assertions in all five stages.
- Root packaging checks only the two current launcher forms: active top-level
  assignment plus the exact runtime command and, for Qud, the detached helper.
  The check inspects the scripts and probes imports from the working directory
  the resolver selects. Comment-only, replacement, conditional or repeated
  assignments and changed runtime or helper forms fail the check. Run the
  launcher controls alone with
  `python3 -B -m tests.validator_packaging --launcher-controls`.
- Key-order tests include bounded pairs of invalid fields with all fields
  present. They assert the first structured diagnostic for original, reversed
  and seeded nested key orders and for accepted `Mapping` forms. Separate
  properties cover missing fields. The key-order mutations change error
  precedence while still accepting otherwise valid insertion orders.
