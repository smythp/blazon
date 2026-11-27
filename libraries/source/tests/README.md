# Source authoring and session tests

Run from the repository root.

```sh
sh libraries/source/tests/run.sh
```

The runner compiles the canonical production files from the parent directory,
codec and Unix datagram transport with C# 7/net48 under Mono and .NET 8. It
runs both suites, compares the scripted recording trace across runtimes, and
validates its seven attempts with the Python staged validator. The tests
require `mcs`, `mono`, local net48 references, .NET 8 and Python 3.11 or later.
The runner calls `dotnet` and `python3` from `PATH` by default. Set `DOTNET` or
`PYTHON` to use a different executable. Build outputs and logs are
retained in the temporary directory printed by the runner.

- `AuthoringTests.cs` covers construction, ownership, metadata and atomic batches.
- `SessionTests.cs` covers publication and recovery, partial failures, retirement,
  counters, concurrency and structured sender diagnostics.
- `RecordingSourceHost.cs` owns a production `Session` and a scripted sender
  that records attempts and injects refusals. Tests call `host.Session` for
  authoring and publication directly.
- `RecordingScenario.cs` is the test executable entry point and scripted trace.
  The runner compares the trace byte for byte across runtimes.

The runner labels scripted acceptance as simulated and runs without sockets,
a game, the Reader or speech. For an example that opens a socket and runs the Reader, see the [Source guide](../README.md).
