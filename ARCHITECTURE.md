# Blazon architecture

Blazon makes game interfaces speak. A game-specific Source reports
observations from game state. The shared Python runtime determines what can
be read and what to say, and a separate Speaker process plays the result.
AI can help write Sources and maps. Reading during play is deterministic and
runs without a model.

[DESIGN.md](DESIGN.md) explains the project's requirements and design choices.

## Follow a Qud conversation

1. Qud's hook reads the conversation title and body after the game applies its
   display transformations. The Source publishes typed evidence for the current
   page, with identifiers and a lifetime that ends when the page closes.
2. The runtime receives the JSON transaction over a Unix datagram socket.
   `EvidenceStore` validates it and retains the current pieces.
3. The map's Structure binding selects the pieces and builds a view with named
   fields. A field stays unresolved if the evidence does not support its
   declared type.
4. The Voice binding reads its declared fields and renders the speaker followed
   by the body. Reader handles triggers and repetition. The runtime sends the
   utterance and its delivery policy to Speaker.
5. Speaker queues or interrupts playback according to the policy and reports
   the result. Observation records the transaction, reading decision and
   speech outcome. When the Source ends the conversation's lifetime, Reader
   loses access to its evidence.

The Qud conversation map contains both the Structure field definitions and the
Voice template. [talk.json](blazon/maps/qud/talk.json)

## From game state to speech

### Source

Each game integration owns its hooks, threading, text cleanup, focus,
identities and lifetimes. A Source must determine when its evidence is
complete. A draw call may show only one part of an interface.

The Source socket carries transactions, normalized inputs, heartbeats and raw
draw observations. Subject pieces identify what the evidence concerns. Fields
carry typed values, and collections group related pieces and declare
completeness for their membership. Provenance records where the evidence came
from. A transaction can replace a collection or end a lifetime. The receiver
checks that the JSON represents valid evidence for the protocol.
[Qud Source protocol](tools/qud/README.md#how-the-mod-feeds-the-runtime)

Qud uses a C# scripting mod and Cultist Simulator uses a BepInEx plugin.
Might and Magic VII and World of Xeen use bridges in engine forks.
[Qud guide](QUD.md), [Qud mod](tools/qud/mod/blazon/),
[Cultist Simulator guide](tools/cultist/README.md), [MM7 guide](MM7.md),
[World of Xeen guide](PHASE1.md)

### EvidenceStore and Structure

`EvidenceStore` retains evidence, checks Source runs and transaction sequences,
and retires lifetimes. Structure builds closed views from the retained evidence.
The standalone validator supplies staged shape checks and defines the shared
Source schema identifier. `blazon/protocol.py` re-exports the identifier and
defines commands and utterances.
[structure.py](blazon/structure.py), [Source validator](blazon_source_validator/),
[Source protocol](blazon_source_validator/protocol.py)

### Maps, Voice and Reader

The map loader discovers JSON maps under `blazon/maps/<game>/`. Each map declares
Structure fields and provenance, along with Voice dependencies, templates,
triggers, repetition keys and delivery policies. Reader evaluates these rules
and tracks repeats. Put English speech templates in the maps.
[map_loader.py](blazon/map_loader.py), [reader.py](blazon/reader.py)

### Runtime and Commander

The runtime receives Source messages, normalizes input through Commander, and
coordinates Reader and Speaker. It handles stops, captures and Source liveness.
Game key bindings live in each integration. The `--game` option supplies
observation metadata. Map discovery uses `--maps-root`, or you can pass
`--map` to load an explicit map file. [runtime.py](blazon/runtime.py)

### Speaker and observation

The runtime reaches Speaker over a Unix stream socket. Speaker queues and
interrupts utterances, runs the playback backend and reports terminal
outcomes. Backends include Speech Dispatcher, an owned espeak-ng process and
a log backend for tests. [speaker.py](blazon/speaker.py)

Use `blazon observe` to read the running session's journal. Observation also
stores historical checkpoints, captures and raw drawn text. Raw drawings are
evidence for authoring a Source. Only validated Source evidence can become a
Structure view for speech. [OBSERVATION.md](OBSERVATION.md)

## What a new game can reuse

World of Xeen, Might and Magic VII, Caves of Qud and Cultist Simulator use the
same runtime, Reader, Structure, Speaker, observation and map loader. A new
Source can use the same components if it implements the current protocol.
The schemas and map bindings are drafts.

### C# Source libraries

The C# libraries contain a JSON codec and a Unix datagram sender. Both have
their own tests and are used by Qud. Qud includes the canonical files through
relative symlinks because the game compiles the mod's flat source directory
itself. [Codec](libraries/codec/), [Unix datagram sender](libraries/unix-datagram/)

`SourceSession` builds envelopes and owns allocation and accepted-send
counters, lifetime retirement, pending ends and replay of accepted evidence.
The counters refuse allocation or publication before signed overflow.
Qud routes all 37 replay groups through the session. Its startup list and
focus code uses `Lifetime.Snapshot` and typed `Fields` directly. The other field
helpers build the same immutable snapshots with Qud's existing identifiers.

`BlazonSender` handles reconnects and cleanup and returns structured outcomes.
Qud defers diagnostics until its cooking and bridge locks release. The mod
decides what to observe, how to handle null and sentinel values, what counts as
a focus change, which raw draws to report and when to run its ticker. Before
sending input, the session replays accepted evidence. Failed recovery suppresses
input, and an empty replay skips pending ends. Production typed snapshots use
the immutable codec directly. The legacy CLR adapter remains covered by tests.
[Source library guide](libraries/source/README.md)

Compatible C# hosts can reuse these libraries directly. A Source written in
C++, Python or Lua needs host code to implement the protocol. If a host cannot
use the local sockets, define delivery and recovery for its transport.

### Cultist Simulator as a second C# integration

The BepInEx plugin includes the same library source files. It uses the shared
runtime without a Cultist-specific reading or speech path. Its heartbeat and
raw TextMesh Pro hooks provide authoring evidence. The installer enables
BepInEx's persistent manager setting so the plugin survives initial scene
loading.

The initial card reader used one `card` replay group, checked the current
topmost uGUI hit and validated the `ElementStack` before publishing a typed
name and description for F4. Its four Voice rules were command-only.
The face-down rule said “Face down.” and omitted the card's text. The name-only
and description-only rules handled absent fields without placeholders.
The Source used visible game state and left the numeric screen field unset
because Unity scene names are strings.

Pointer hooks and `Update` retire invalid evidence. An explicit read publishes
fresh facts before it sends the read input, and a refusal clears the accepted
replay for that target. F3, F6 and F8 use the same session to stop, mark and
capture. These diagnostic controls bypass card inspection. F8 saves the
existing mapped evidence, recent speech and raw tail, and attempts a
screenshot of the window titled exactly `Cultist Simulator` for the
`cultist-mod` target.

Compilation against the game's assemblies, host-boundary tests and integration
with the runtime, Reader and log Speaker cover cards and diagnostic controls
offline. Startup loading, recurring heartbeats and raw menu text were also
verified in the game. Version 0.3.0 verified startup speech and F4 card reads
without an Fn modifier. Version 0.4.0 verified F6 marks and F8 tabletop
captures with the correct screenshot and recent speech. The early card reader
excluded Verb and Situation windows and card statistics. See the game guide
for subsequent coverage and remaining checks for menus, panels, bindings and
card hit testing, occlusion and shrouding.
[Cultist Simulator guide](tools/cultist/README.md)

## Add one interface from a new game

1. Choose an interface such as a popup. Identify the displayed values, how to
   tell what has focus, and when the interface opens, changes and closes.
   Record what the hooks establish and where the evidence is incomplete.
2. Define the subject, typed fields such as title and body, collection
   membership, focus where relevant, and lifetime. Use identifiers that stay
   stable while they refer to the same thing. End the lifetime when the
   interface closes so reopening starts with fresh evidence and repeat state.
3. In a C# Source, publish typed snapshots through `SourceSession`. Bind
   explicit identities or allocate lifetimes, declare replay order, check
   publication results and end lifetimes explicitly. The standalone example
   and Qud startup list show how to do this.
   [Standalone Source example](libraries/source/example/Program.cs)
4. Add a map under `blazon/maps/<game>/`. Declare the fields Structure must
   establish and the inputs Voice can read. Choose whether to speak on command
   or automatically, and whether to queue or interrupt, based on how the
   interface is used.
5. Run the actual producer over a private socket into the receiver and Reader.
   Check the emitted values and utterances, changes, close and reopen,
   repetitions, stop, and recovery after restarting the runtime. Then check
   the integration in the game and use the journal to investigate discrepancies.

## Check a Source offline

From the repository root on Linux, run the Qud dialogue test with .NET 8.
It uses the production bridge and checks the emitted fields over a private
socket. No game or speech backend is needed.

```sh
dotnet run --project tools/qud/test/dialogue/DialogueTest.csproj
```

The Python suite includes receiver and map checks.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -t .
```

The standalone Source example runs a private receiver, explicitly loads the
example maps and verifies receiver restart and the exact Reader and log
Speaker results. It uses its own sockets and needs no installed game.

```sh
python3 -B libraries/source/example/run.py
```

The shared Source authoring and session tests compile the production files for
Mono/net48 and .NET 8 and script the transport outcomes in
`RecordingScenario.cs`. Check behavior with the game's bundled compiler and in
the game itself as well. The library guide describes assembly builds, source
inclusion, ownership and publication failures.
[RecordingScenario.cs](libraries/source/tests/RecordingScenario.cs),
[Source library guide](libraries/source/README.md)

```sh
sh libraries/source/tests/run.sh
```
