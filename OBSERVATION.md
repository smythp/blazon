# Observation and retained evidence

Blazon keeps a local record of what caused speech, what Reader intended,
what Speaker accepted and how each utterance ended. Reading the record gives
an observer no control over speech, the game or the desktop.

The event and journal schemas are drafts shared across Sources. A session
records its target and game as metadata.

## Event order and identity

One publisher assigns each event a session sequence, stable event ID, UTC
capture time and SHA-256 link to the previous event. It holds the same short
lock when the Source input thread and Reader worker publish, so the sequence
orders their events. Each sink receives a copy through its own bounded queue.
Producers and other sinks can continue if a sink is absent, slow,
disconnected, full or fails.

The journal reserves capacity for its session boundary. If all 1024 ordinary
queue slots fill, the journal drops later ordinary events until the writer
catches up. The next retained event carries `journal_dropped_events`,
`journal_dropped_through_sequence` and `journal_dropped_event_hash`. It and
later retained events carry `journal_dropped_events_total` so the cumulative
total survives compaction. Replay checks the dropped count against the
sequence gap. The journal adds these fields while preserving the event's
publisher-assigned identity and hash.

The journal has events for each stage of a read and for the session itself.

- Session start and clean or incomplete end.
- Command receipt and stop receipt.
- Source transaction result and changes to which evidence is current.
- The historical semantic checkpoint used for an utterance.
- The exact utterance message sent to Speaker.
- Speaker acceptance.
- Terminal outcome and reason. Outcomes include spoken, cancelled, silenced
  and rejected.
- Explicit command outcomes, including unavailable, timeout, cancelled and
  runtime error.

Use the terminal outcome to determine whether an accepted utterance was
spoken. Use command, Source run, transaction, checkpoint, batch and utterance
IDs to correlate events across compaction. Journal offsets and file positions
can change.

### Replacement and recovery

When a complete replacement introduces a different collection ID for the same
collection kind, lifetime kind and Source run, the store ends the earlier
collection and its lifetime. For example, a new item under the pointer
supersedes the old item even if the runtime missed the earlier end datagram.
The journal marks the inferred lifetime end `implicit_end` and an explicit
one `expired`.

A transaction with `resync` set to true restates live instances so a runtime
that starts while a game is running can recover what is already on screen.
The runtime applies the state and records the transaction without evaluating
transitions or raising automatic triggers.

### Automatic reads and speech outcomes

An automatic trigger names the collection and Source sequence that raised it.
Triggers queue while the Reader worker selects evidence and hands an utterance
to Speaker. Once Speaker accepts it, a separate waiter tracks the outcome
and the worker can send later utterances according to their delivery policy.
For an explicit read, the waiter records `utterance_terminal` before
`command_terminal`.

By default, when a later transaction has replaced the collection that raised
a trigger, the older trigger records an `automatic_outcome` of `superseded`
and stays silent. A stream map can set `voice.retain_occurrence` to carry the
immutable closed view from each trigger's transaction. Reader can then
evaluate the occurrences in order after a later occurrence replaces the
collection. Speaker delivery, such as `queue`, `interrupt` or `drop`, governs
playback of the resulting utterances independently.

At shutdown, the runtime stops accepting inputs, drains the Reader worker
and waits for every accepted explicit, automatic and system utterance waiter.
It publishes `session_end` after all terminal events. If a waiter exceeds the
shutdown bound, the runtime leaves the session open. A successful retry closes
it as incomplete with reason `runtime_shutdown_timeout`.

## Historical checkpoints

Reader captures the immutable closed view that Voice uses. A checkpoint
records its Source schema, run, sequences, transactions, contributing pieces,
Structure entries and identity lifetime, along with the full closed view.
`currency_at_capture` records currency at that moment.
`retention_semantics` is always `historical_only`.

Use checkpoints to explain earlier speech and inspect facts Voice omitted.
EvidenceStore requires a fresh Source transaction to make those facts
current again.

## Default retention policy

`blazon-runtime` writes under `$XDG_STATE_HOME/blazon/observation` by default.
If `XDG_STATE_HOME` is unset, empty or relative, it uses
`~/.local/state/blazon/observation`.

- Each journal is bounded by 8 MiB. Events start to expire at 30 minutes.
  During an append, the writer removes expired events once there are 256 of
  them, their total reaches 256 KiB, or the oldest is five extra seconds past
  expiry. Size compaction and session close also remove all expired events.
- An event is limited to 1 MiB. The writer queue holds up to 1024 ordinary
  events.
- The journal retains session start and end. The oldest ordinary events
  leave first.
- Compaction writes a private temporary file in the same directory and
  atomically replaces the journal. A `journal_window` record names the last
  removed sequence and hash. Retained events keep their original IDs and
  sequences. Size compaction returns the journal to at most 90% of its byte
  bound when enough records can be dropped.
- Blazon syncs data at session boundaries, compaction, deletion and
  promotion. Set `--observation-sync always` to sync after each event.
  This improves crash durability at the cost of writer latency and queue
  pressure.
- `blazon pin` copies a selected interaction and correlated evidence into a
  pin. Pins do not expire automatically.
- `blazon delete` moves a session or pin from the active store to the private
  `trash` directory, so ordinary deletion is recoverable. A live session
  stays locked until its writer closes. The lock prevents later compaction
  from resurrecting a deleted journal. Events removed by automatic
  compaction are recoverable only if pinned first.
- The runtime stores the records locally and has no upload option.

The root and trash directories must be owned by the current user with mode
0700. Journal and pin files must be regular, owned by the current user, mode
0600 and have one link. Blazon rejects existing paths with symlinks, wrong
owners or modes, hard links or non-regular files. It leaves them as found.

## Raw draw evidence

Alongside the journal, the runtime retains drawn text for calibration and
offline authoring. Use it to find what was on screen when a read command
could not answer. EvidenceStore accepts Source transactions, so raw draws
are unavailable to Structure and Voice.

The same text can repaint every few tens of milliseconds, while a player may
revisit a screen tens of seconds or minutes later. At ingest the runtime
suppresses identical text seen within a refractory period of two seconds.
Set `--raw-refractory-seconds` to change the period or set it to zero to
disable the filter.

The period starts at the last retained draw, so continuously redrawn text
appears in the record once per period. The filter matches exact text
regardless of Source. Window, mode and bounds are descriptive fields.
Each retained draw records how many sightings of its text were suppressed
since the previous admission. In one World of Xeen session the filter
reduced 48,604 draws to 353 and preserved the meaningful screen transitions.

Raw events append to segments under `raw/<session>/` in the same state root
and follow the same ownership and mode rules. Segments rotate at a fixed
size of 64 MiB by default and are never rewritten or compacted. At startup
and segment rotation the runtime checks the total across retained sessions
and deletes the oldest inactive segments to bring it within the budget.
Active segments can keep the total over budget. The default is 30 GiB and
can be changed with `--raw-budget-bytes`. The runtime writes an `ask_marker` into the raw stream
when a command arrives, so the marker and surrounding draws can be queried
together.

Raw capture is best effort. A full disk or write error stops raw capture
independently of speech and the journal. An oversized event becomes a
`raw_dropped` marker. A session without a `raw_session_end` record is
incomplete, and replay returns the valid prefix of each segment.
`blazon delete session` moves the raw directory to the private trash with
its journal. Segments deleted to enforce the budget are unrecoverable.
`--no-raw-draws` disables the store.

## Authoring captures

Press F1 in MM7 or F8 in Qud or Cultist Simulator to capture authoring
evidence. The runtime submits a spoken confirmation, “Captured.”, and
tracks its outcome separately. Each bundle gets a private directory under
`captures/` in the observation root.

- `state.json` records the session, Source run and sequence, screen, current
  collections and pieces, and whether each map could build a closed view.
- `raw-tail.jsonl` stores raw draws from the preceding five seconds.
- `flag.json` starts with `needs_update` set to true and an empty author note.
- `screenshot.png` contains the target game's window if the capture succeeds.

The state file and journal receipt both include `recent_speech`. The list
contains up to thirty utterances the runtime handed to Speaker, oldest
first. Each entry includes text, category, delivery, lineage and terminal
outcome. The `at` field records when the utterance was intended. A terminal
result updates status and reason while retaining that time. The corresponding
journal event has `utterance_terminal.recorded_at`, the time the runtime
recorded the result after backend, worker and socket handling. Playback may
have ended earlier.

Qud screenshots require the exact Unity window title `CavesOfQud`, avoiding
a match on a browser tab with the spaced title. The `cultist-mod` target
matches the exact title `Cultist Simulator`. OpenEnroth uses a substring
match for compatibility with existing launchers. A missing display or game
window is recorded in `state.json`. The other files, journal receipt and
spoken confirmation can still be produced. Screenshot commands have a
ten-second timeout because a fullscreen Qud capture can exceed the
three-second timeout used by control commands.

Cultist's F8 captures existing evidence and bypasses card inspection. It works
over an empty area and before any F4 read. Its capture screen is null because
Unity scene names are strings. Scene names appear in raw draws and heartbeats.

Capture directories use mode 0700 and their files mode 0600, with the same
ownership, hard link, symlink and regular-file checks as journals.
`blazon captures` lists bundles newest first, reporting damaged bundles
alongside readable ones. `blazon capture CAPTURE_ID` prints one captured state.

## Failure and compatibility policy

One writer owns journal appends. Queue overflow drops events and records a
gap. An oversized event, short write, full disk, quota error, I/O error,
sync error, failed compaction replace or unsafe path makes the journal
unhealthy while speech and other sinks continue. The runtime reports one
`journal_unhealthy` diagnostic on stderr with the reason.

After a failure during writing, the writer retains its last committed
prefix in memory. A later event can attempt atomic repair. It rewrites the
prefix, adds a journal-level `journal_unhealthy` record with status
`recovered` and the reason, and appends the next event with the failed
sequence counted as a drop. If recovery has not succeeded at close, the
writer attempts an atomic repair ending in a `journal_unhealthy` record with
status `unhealthy`. If the path remains unwritable, the failure is available
only on stderr.

`blazon sessions` reports the latest journal status, reason and total dropped
events. `blazon observe` prints the health record in both human and JSON
output. A session without a valid end or health marker remains `incomplete`.

Replay verifies schema, sequence, event identity and hashes. It stops at the
first corrupt or truncated record and returns only the valid prefix. A
missing terminal result stays missing. Follow mode reopens the journal after
atomic compaction and deduplicates by event ID.

Incompatible event, Source or build records remain as raw files until
retention removes them. The CLI reports unknown event schemas as incompatible,
leaving interpretation and inspection to tools that understand the schema.
Their hashes remain unverified. Historical records stay outside the current
evidence store. Migration is deferred until there is a retained corpus that
requires it.

## Commands

```text
blazon observe
blazon observe --json
blazon observe --no-follow
blazon sessions
blazon pins
blazon pin SESSION_ID EVENT_ID --label "useful cancellation"
blazon delete session SESSION_ID
blazon delete pin PIN_ID
blazon captures
blazon capture CAPTURE_ID
```

Human output shows receipts in chronological order. JSON output prints each
full event. A late attachment receives the window the journal still retains.

Use `blazon-runtime --no-observation` to disable retained journaling while
keeping stderr diagnostics and speech. The runtime accepts options for the
target, game, build, Source version, bounds, observation root and sync policy.
Use `blazon-runtime --help` to list the options. Session start records the
session metadata and active journal policy. `blazon-xeen` is the older command
name for the same runtime.
