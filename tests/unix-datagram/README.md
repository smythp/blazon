# Unix datagram sender tests

The sender implementation is in
[`Contract.cs`](../../libraries/unix-datagram/Contract.cs).
The standalone tests exercise the public API and use internal interfaces to
script host behavior. Qud uses the transport through `BlazonSender` and
`SourceSession`. See the [Source library guide](../../libraries/source/README.md)
for integration instructions.

## Run the standalone tests

Run the commands from the repository root with Python, Mono 6.12 with .NET
Framework 4.8 references, and the .NET 8 SDK and runtime. These tests run
without a game. To check the transport used in Qud itself, also use the
adapter checks below and test with Qud's bundled runtime.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/run_contract.py --mode primary --runtime all
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/run_contract.py --mode shadow --runtime all
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/run_contract.py --mode negative --runtime all
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/run_private.py --mode primary --runtime all
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/run_private.py --mode shadow --runtime all
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/run_private.py --mode negative
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/test_harness.py
```

`verify_candidate.py` runs the focused suites above, qualifies the canonical
project and package, and runs the Qud adapter checks.
Pass `--evidence-dir` to select where it writes commands, exit codes and output.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/verify_candidate.py --evidence-dir /tmp/sender-results
```

The component runners also accept `--evidence PATH`. The unittest harness
reports to standard output. Exit 0 means all
checks passed. Exit 1 covers failed assertions, surviving fault controls,
invalid inventories, failed native fixtures and unexpected child exits.
A timed-out conformance child also fails with exit 1, retaining partial
output. Exit 2 indicates setup failure, including unavailable tools or
required fixtures and timeouts during builds or case listing. Exit 3 reports
explicit absence of the primary implementation or integration. The aggregate
retains individual results and gives setup failure precedence, then test
failure, then absence. Missing requirements produce a named failure or
absence result.

## Build and package checks

`build.py` uses `mcs -sdk:4.8` and the installed Mono reference assemblies.
For .NET 8 it selects a locally installed 8.x SDK and an exact installed 8.0
runtime. It generates projects with only framework dependencies, clears NuGet
feeds and fallback folders, and isolates the CLI home and package cache. It
builds in a temporary directory and removes it afterward. Install the
targeting packs and tools before running the checks, which build offline.

`qualify_projects.py --evidence PATH` copies both canonical projects, their
sources and their empty-feed configurations into a temporary directory. It
builds both targets, checks the evaluated net48 settings and the actual
compiler reference, packs the library and compares the source and DLL
payloads byte for byte. The tests hash the project and configuration inputs
and require separately corrupted library and test projects to fail. Both
build paths keep generated files outside the checkout.

## Deterministic contract checks

`ContractTests.cs` supplies literal expected path bytes and error outcomes.
`Rig` scripts host returns, exceptions and synchronization. `PrimaryPort`
translates public results and supplies the internal host boundaries. A null
boundary selects the public `Open` and its real factory. `Shadow.cs` implements
the contract independently with its own types, helpers and mappings. Both
implementations run the same cases against the literal expectations, with
separate counts for the production implementation.

To report missing primary, the test requires the exact scaffold marker and
the assembly of the first observed throwing frame. The helper captures
that frame before rethrowing with `ExceptionDispatchInfo`, since Mono's
frame API exposes the helper after the rethrow. A weak-key cache records
the origin without changing the exception. Both targets run direct and routed
test-owned lookalikes and a genuine helper rethrow. Managed children must
complete with exit 0, or with exit 3 after constructor absence. Forced kills,
timeouts and unexpected exits fail the fixture and retain earlier errors.

The 28 compiled controls per target include separate wrong-code and
wrong-stage controls for `PlatformNotSupportedException` and
`ObjectDisposedException` at Close. They also check terminal behavior on
`PlatformNotSupportedException`, invented `NullMessage` and clean-history
`Closed` evidence, retained raw and wrapped payload copies, and exclusions for
filesystem calls, native imports, `Close(int)` and spin operations.

The payload retention check walks bounded transport and result instance
state, with the external rig outside its scope. Separate assertions check
same-reference host ownership. The IL guard checks the small test assembly
for the excluded operations.

A `PlatformNotSupportedException` during Send must permit a later explicit
successful Send on the same transport without disposal or replacement.
`NullMessage` carries no platform evidence. The local `Closed` assertion
expects no evidence when there were no previous host failures. Cached
diagnostics from prior host failures are outside that assertion.

`PublicApiChecks.cs` pins the exported types, exact transport signatures, no
public transport fields or properties, internal injection interfaces, enum
member names and the exact immutable carrier property types and getters.
The API check requires the carriers to expose only the expected methods. Run
the declaration and fault controls with a fresh output directory.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/run_fault_controls.py --runtime all --evidence-dir /tmp/sender-control-results
```

Eight API corruptions compile in temporary copies and must fail the API case
on both targets. Disabling mutation effects must cause the compiled and
native controls to survive. Their runners and the shared command aggregator
must report exit 1 alongside adapter absence exit 3. A separate control
checks unexpected child exit. Two compiled timeout controls shorten their
temporary runner's conformance deadline and verify that the runner and
aggregator retain complete or partial output and fail. Build and case-listing
deadlines are separate.

All thirteen controls hash the files they execute and verify that the
original files are unchanged. They exercise the checks around the transport.
Size measurement and queue pressure are covered by the full suite.

## Local socket fixtures

The Python receiver and control use the standard library and the offline build
helper. They encode pathname bytes independently, bind receivers, compare
complete datagrams and record native errno separately from managed codes.
The suite runs 22 required host checks on native Python and on each managed
target. Each managed result depends on its native control. A missing fixture
produces a named setup failure, and a failing native control propagates its
`FIXTURE_FAILURE` or `SETUP_FAILURE` to the dependent managed results.
The suite checks loss of accepted data on receiver close. The optional
filter-drop demonstration is omitted.

The fixture measures size limits before inducing queue pressure, for both
native and managed runs. Native `ENOBUFS` has also occurred before pressure.
During size measurement, `ENOBUFS` or `EAGAIN` invalidates the boundary
measurement. The fixture keeps each probe and reports a non-size refusal as a
setup failure without retrying. Contiguous socket buffer allocation is a
possible cause based on source inspection. The fixture measures no syscall or
memory cause.

Deterministic byte assertions check alias-path spelling, including literal
scalar tails. The host alias-path check verifies delivery. At a 108-byte
path, the native fixture checks CPython's `OSError` with an unset errno and a
"too long" message. The managed fixture asserts `PathTooLong`.

The fixtures use short, private temporary directories with mode 0700 to
stay within the pathname length limit. Cleanup removes only entries whose
inodes the fixture still owns. It retains diagnostics from the test itself
and from cleanup, and attempts to remove the owned empty root after an
entry error. The fixtures bound subprocess responses, threads, socket reads,
fills and builds. For an external whole-command limit, use
`timeout 180 python3 -B ...`. The aggregate applies a 180-second limit to
each component command. The fixtures use their own sockets.

## Qud adapter checks

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/integration/adapter_contract.py --policy next-publication
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/integration/adapter_contract.py --policy restart-only
```

The production adapter uses the next-publication reopen policy. It runs
41 cases per target, including four owner shutdown cases that cover Close
and Dispose before opening and after an accepted send. The driver compiles
Qud's `UnixDatagrams.cs` symlink, `BlazonSender.cs` and the C# test driver
with `mcs -sdk:4.8` for Mono or a generated project with framework
dependencies only and a pinned SDK for .NET 8. Use `--runtime mono` or
`--runtime net8` to select one target. The default is `all`.

The driver scripts only the host interfaces `IPlatformQuery`, `ISocketFactory`
and `ISocketHandle` in the same assembly. The library's result mapping and the
adapter's policy both run. The driver counts public Close and Dispose calls
at the adapter's transport boundary, and updates the Python `OpenScript` and
`TransportScript` state after every command so the assertions can inspect it.

The restart-only policy is an absence control for `run_fault_controls.py`.
It reports `INTEGRATION_ABSENT` and exits 3 because there is no adapter for that
policy. Missing tools or a build failure produce `SETUP_FAILURE` and exit 2.

The terminal cases require exactly one public cleanup call, either Close or
Dispose. `test_harness.py` uses test-only stand-ins to exercise all six
terminal cases under both policies and all six cleanup patterns. It checks
repeated same-path Open calls, suppression of a second Open, changed paths,
reuse of a terminal transport and repeated or alternate cleanup. It also
injects incorrect behavior after shutdown, including a reopen, resend,
counter reversal, duplicate warning and duplicate cleanup.

`failure-injection-ledger.json` lists the injected conditions and semantic
mutations with their exact expected checks. The permanent fault controls
mutate the independent implementation or a temporary fixture.
