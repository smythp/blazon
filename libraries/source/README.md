# Shared Source library

This is the authoring and integration guide for the C# 7 Source library.
`SourceSession` publishes typed game observations through the
immutable JSON codec and Unix datagram sender. Qud uses this implementation
for all 37 replay groups. Its hooks still decide what was observed, when a
lifetime opens or ends, and when focus changes.

Run the standalone example from the repository root.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B libraries/source/example/run.py
```

It builds [Program.cs](example/Program.cs) with Mono/net48, starts a private
receiver and a Speaker that logs speech requests. It loads [the example maps](example/maps)
and checks the results from the EvidenceStore and Reader. It demonstrates open, body
replacement with field omission, independent focus, read, stop, end/reopen,
collection-kind change, receiver restart and recovery. All sockets, journals
and build outputs are in a temporary directory. You can run it with the game
closed. Speech requests go to the log. The example requires Python 3.11 or
later, `mcs`, `mono` and local net48 references.

## Authoring

```csharp
var session = new SourceSession("my-run", "MyGame", "build-1",
    new BlazonSender(privateSocketPath, null), new[] { "popup.body", "popup.focus" });
var game = new Subject("my-game", "game", session.RunLifetime,
    Value.Text("My Game"), "game identity", new Provenance("Mod.Start"));
var allocation = session.BeginLifetime("popup_instance", "my-game/popup");
if (allocation.Status == AllocationStatus.Refused) { /* handle allocation.Reason */ }
else
{
    var popup = allocation.Lifetime;
    var body = popup.Snapshot("body", "my-game.popup", game,
        new Provenance("Popup.Show"), fields =>
        {
            fields.Text("title", title, "Popup.Title");
            fields.Text("body", message, "Popup.Message");
        });
    var sent = popup.Replace(body, "popup.body");
    // Inspect sent.Status and sent.Reason. Notify only after all host locks release.
    sent.Notify(logWarning);
    var ended = popup.End();
    // Queued means retirement committed but the end has not yet been delivered.
}
```

Snapshots are immutable complete member sets. Omitted fields disappear from
that collection on replacement. A snapshot covers one collection within a
screen. The library rejects empty sets, duplicate keys or IDs, and
conflicting subjects in an atomic batch. It copies builders and arrays,
and runs game callbacks outside the session lock. Text, signed integer and
enum values are supported. Construction can throw `ArgumentException`, including `CodecException`. Publication returns
structured results. When a field supplies provenance, its source and build
fall back to session defaults. With no field provenance, the field inherits
the snapshot's full metadata.
Field text includes `display`. Subject text carries only the type and text. Provenance is encoded in
source/build/hook order, matching Qud's established wire format.

`BindLifetime(kind, id)` binds an existing identity without consuming a number.
`AllocateNumber()` supports integrations with existing numeric allocation
points. `Snapshot(..., id: "exact/collection")` and each field's `id:` override
preserve supplied IDs. Defaults derive collection IDs under the lifetime and
field IDs under the collection, escaping `/` and `%` in local keys. See Qud's
`BeginUiList`/`UpdateUiFocus` for explicit IDs with this API.

One `Replace(snapshotArray, replayKey)` sends one subject upsert and the ordered
replacements atomically. Every snapshot must have the same lifetime and an
identical subject definition. Different groups can have different subjects.
Declare replay keys when you create the session. A replay slot can hold
different collection kinds over its lifetime.

## Ownership and failure policy

`SourceSession` alone owns allocation and accepted-send counters, retirement,
accepted replay, pending ends, envelope construction and publication ordering.
`BlazonSender` alone owns transport opening, retirement, reopening on the next
publication, warning latching and cleanup. Publish through the session, which owns the
sender. `Accepted` reports acceptance of
the whole message by the transport. The receiver and Speaker handle the
message separately.

Before publishing state, the session drains queued ends. Each accepted end
stays committed even if the following state send fails. Before retiring a
lifetime, it validates identity and encodability, checks whether the session
is closed and verifies that the counter can advance. After preflight, a refused
send leaves the handle retired and the end queued. All aliases of that identity
stay retired. Explicit repeated or unknown ends remain actual publications.
`RefuseState(CodecException)` lets an adapter whose eager construction failed
drain queued ends before returning the encoding refusal. The adapter performs
construction outside the session lock. Qud uses it at each independently published collection boundary.

Every input, including stop, first attempts to replay accepted state in
declared order. Failed recovery suppresses input. Empty replay skips
pending-end draining.

`SendInput(action, category)` accepts a category for `stop` and
`read_collection`. Omit the category for global stop or for a read whose
category is selected by the map. The wire format for uncategorized input
is unchanged. A categorized read and its unavailable fallback stay in that
Voice category. A scoped stop acts only on its category, such as
`cultist.interaction`.

A heartbeat reports the outcomes of draining pending ends and of sending
the heartbeat separately. It attempts its own send even if draining fails.
Raw filtering and heartbeat scheduling belong to the host. The session saves
only accepted state for replay. Counters advance on
acceptance, with publication refused before signed overflow. Allocation is
independent of delivery.

`Close()` is terminal and idempotent. It closes the owned sender and returns
the unsent ends in order, without flushing them or unlinking the receiver
socket.

Sender outcomes retain canonical transport and cleanup failures plus immutable
diagnostics in attempt order. Call `Notify` after releasing all host locks.
The library catches exceptions thrown by diagnostic sinks. Qud's nested
diagnostic scopes defer notification until both cooking and bridge locks are
released. The legacy bool wrappers serve the contract harness. Production
sessions use the structured methods without callbacks.

## Build and source inclusion

Run the build from the repository root.

```sh
dotnet build libraries/source/Blazon.Source.csproj
```

This project builds a single `Blazon.Source.dll` for each of net48 and .NET 8,
compiling the four Source files, the five canonical codec files and the Unix
datagram `Contract.cs` together. The net48 target uses local references at
`/usr/lib/mono/4.8-api`. The build requires the .NET 8 SDK. A compatible host
can reference the resulting assembly directly.

For source inclusion, compile each entry in [sources.txt](sources.txt), each
entry in the [codec manifest](../codec/sources.txt), and
[`Contract.cs`](../unix-datagram/Contract.cs) once. Resolve each manifest relative
to its own directory. Qud includes the same canonical files through relative
symlinks in its flat mod folder because the game compiles that folder itself. Compile one copy
of each type and use the combined Source assembly on its own when referencing
it from a host.

## Tests

Run the Source authoring and session suite.

```sh
sh libraries/source/tests/run.sh
```

The [Source tests](tests/README.md) compile the production files directly with
scripted transport outcomes. They cover ownership, metadata, atomicity, replay,
partial failure, retirement, limits, cleanup and concurrency on Mono/net48
and .NET 8. `RecordingScenario.cs` produces the scripted test trace. The socket
example uses [Program.cs](example/Program.cs).

Run the Qud codec compatibility check from the repository root.

```sh
python3 -B tools/qud/test/codec/run.py
```

The check uses the legacy CLR adapter and serializer as a compatibility
baseline. Production typed snapshots use the immutable codec directly.

The session parity runner, `python3 -B tools/qud/test/session/run.py`, compares
the current bridge's output on Mono and .NET 8 and checks startup speech
through the Reader and Qud maps. It also compares raw bytes with the
pre-extraction bridge when the pinned baseline commit is available. For
compilation and checks inside the game, see the
[Qud build and test guide](../../tools/qud/README.md).
