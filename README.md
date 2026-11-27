# Blazon

Blazon reads game interfaces aloud on Linux. It is for a partially sighted
player who can see a game well enough to move around and fight in it, but
needs its text read out. On request it reads dialogue, item and spell
descriptions, stat and inventory screens, the quest log and menu labels. Some
text, such as a new popup or the item under the pointer, can be read as soon
as it appears.

Blazon is not built for blind play. It has no spatial audio and no combat
narration, and it does not guide navigation. [DESIGN.md](DESIGN.md) records
the original requirements and why they were drawn that way.

## How it works

Each game gets its own integration. During development, a language model
rides along with real play and helps find the hooks that expose the right
facts, then helps write the maps that turn those facts into speech. What
comes out is ordinary code and data. At play time no model is involved: the
same game state produces the same words every time, with low latency.

The integration has these parts:

- A **Source** runs inside the game or its engine and reports what the game
  is showing as typed evidence, for example a dialogue page's title and body,
  or a list and which entry has focus. A Source reports the parts of an
  interface it can vouch for; it does not try to describe every screen.
- The **runtime** is shared Python. It receives evidence over a local Unix
  socket, keeps the current pieces, and builds a readable view from them.
  The **Reader** applies the game's maps to that view to decide what to say,
  when to say it, and what counts as a repeat. Maps are JSON files under
  `blazon/maps/<game>/`. Each has a structure half, which says what is known,
  and a voice half, which says how to read it and may use only the inputs it
  declares.
- The **Speaker** is a separate local process that owns playback: queueing,
  interrupting and reporting how each utterance ended. Speech Dispatcher is
  the default backend. The `espeak` backend runs its own espeak-ng process
  where Speech Dispatcher is unavailable. It starts that process under a name
  without "espeak" in it, so a `killall espeak` aimed at a desktop screen
  reader leaves Blazon speaking. A log backend serves the tests.
- The **Commander**, inside the runtime, turns each game's input into common
  commands such as read and stop. The key bindings themselves live in each
  game's integration.
- **Observation** writes a bounded journal of what arrived, what the Reader
  decided and how speech ended, along with the raw text the game drew. It is
  for explaining and authoring, and sits outside the speech path.

The Reader remembers what it has handed to the Speaker so it does not repeat
itself. A line that was stopped or rejected before it finished can be read
again.

## What works today

Four games speak through the same runtime and Speaker.

### World of Xeen

Blazon reads Might and Magic IV and V, played together as World of Xeen,
through a patch to ScummVM. Ctrl+R reads the character information page as an overview
chosen from its twenty facts, for example "Bors. Level 6. Hit Points 43.
Spell Points 9. Condition Good. Armor Class 17. Party Gold 2450. Gems 18.
Food 7 days." In a tavern, Ctrl+R reads which character the options are for,
the text on screen (the menu or a description of the fare) and the party's
gold. Ctrl+V stops speech.

The patch was the first test of this design and covers only these two
screens. ScummVM also has its own text-to-speech for World of Xeen,
described in DESIGN.md; turn it off while using Blazon so the two do not
overlap. [PHASE1.md](PHASE1.md) has the build and run steps.

### Might and Magic VII

Blazon reads Might and Magic VII through a fork of OpenEnroth, an
open-source reimplementation of the Might and Magic VI to VIII engine. It
speaks:

- the text under the pointer and right-click popups
- the status bar's own event messages, such as "Game Saved"
- NPC dialogue with the focused option, and the one-line message window
- business screens (tavern, temple, bank, shops, guilds, training) with the
  focused option, and shop and guild wares with their prices
- party creation: the active slot on entry, each element on hover or
  keyboard focus, each edit, and the whole character on F4
- party portraits: name, current and maximum hit points and spell points,
  and any condition other than normal
- the character record
- the quest log: its title, quest count and page on entry, the quests on the
  page, and the new page after a page turn

F1 captures the current state, recently drawn text and a screenshot for
later authoring. F3 stops speech, F4 reads what is under the pointer, and F6
marks the moment in the journal. With the engine's mouse look on (F10), the
pointer sits at the crosshair, so F4 reads what you are looking at. The
runtime can join a game already in progress.

The fork also carries some changes to play itself: larger cursors, F8 to
switch the 3D view between its inset and the whole window, and an option to
let strafing run.

Some limits remain. The earliest screens send sentences composed inside
the engine rather than typed fields; party creation and later screens send
typed fields. A long house or dialogue text is cut off by the next hover or focus
read on the same screen. When the game window is hidden, the engine's
heartbeat stops with its render loop, so the runtime cannot tell an idle
game from a stopped one. [MM7.md](MM7.md) has the coverage, build and run
instructions.

### Caves of Qud

Blazon reads Caves of Qud through a C# scripting mod that the game compiles
itself at startup. No game files change, and the mod does nothing unless the `BLAZON_SOCKET`
environment variable names a socket. It speaks:

- the message log, one player turn at a time; the next turn cuts off the
  previous one, and F12 reviews the log
- dialogue
- popups, including the choice actually selected and each newly focused
  choice, and text input fields
- menus and lists with their focused entry
- the tutorial's coach marks
- the character sheet, quests and cooking
- look descriptions and game readouts

The keys are registered through Qud's own command mapping and can be rebound
in its options: F3 stops, F4 reads under the pointer, F6 marks, F7 runs an
orientation scan (Shift+F7 scans inward), F8 captures, F10 reads vitals, F11
reads hints and F12 reviews the log. The modern UI is the main target; some
classic-UI screens, such as popups, are not covered. A separate data-only mod
supplies a high-contrast palette. [QUD.md](QUD.md) describes coverage and
behavior, and [tools/qud/README.md](tools/qud/README.md) has the builds,
tests and installation.

### Cultist Simulator

Blazon reads Cultist Simulator through a BepInEx 5 plugin. Moving the
pointer onto a card or a mapped control reads it. Moving to another target or to blank space cuts the old
read, and holding the pointer still does not repeat it. Cards read their name,
visible aspects with levels, then description. Face-down cards say only
"Face down." The plugin also reads the startup menu, settings with their
values and tabs, labelled buttons, notification and details windows, open
action windows such as Work (with their countdown, selected text and empty
slots), closed action icons, the tabletop's time controls and resource
counters, the ending screen and the legacy choice screen.

Some events are announced without a key: an action completing, a running
action moving to a new phase, natural recovery of Health, Passion or Reason,
and a visible card expiring or transforming. These notices wait behind the
current read. F12 replays the latest notice and Shift+F12 steps back through
older ones; the history holds 50.

F3 stops speech, F4 repeats the current target, F6 marks a moment, F8
captures evidence with a screenshot and F11 summarizes the startup menu. No
Fn modifier is needed.

Startup speech, card reading, automatic hover on cards, dialogs and the open
Work window, menu and settings controls, the time controls and Funds, and F6
and F8 have been tested in play. The paired resource counters, countdown
order, automatic notices, the ending and legacy screens and the Purge Save
confirmation are covered by offline tests but not yet tested in live play.
Hovering the card details panel does not read it yet, and tutorial
notifications and other details windows need more mapping work.
[tools/cultist/README.md](tools/cultist/README.md) has coverage, limits,
build and check commands, installation and launch.

### Shared code

The runtime, Reader, Speaker, observation and map loader serve all four
games. C# Sources can use the shared
[SourceSession library](libraries/source/README.md), which Qud and Cultist
Simulator both use; its guide covers authoring, assembly builds and source
inclusion. A standalone example sends through the library into the real
Reader and a log Speaker over a private socket. From the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B libraries/source/example/run.py
sh libraries/source/tests/run.sh
```

The evidence schema and the map format are drafts. They are not yet a
stable interchange format, and a change for a new game needs checking
against the existing ones.

## What you need

- Linux. The MM7 launcher and `blazon-game` need an X11 session.
- Python 3.11 or later.
- A speech backend: Speech Dispatcher with its client library, libspeechd,
  or espeak-ng for the `espeak` backend (classic espeak also works).
- Your own copy of each game you want to use. Blazon contains no game data.

Each game adds its own requirements:

- World of Xeen: game data that ScummVM recognizes, and what ScummVM needs to
  build from source.
- Might and Magic VII: the game data, Docker for the launcher, and a build of
  the OpenEnroth fork.
- Caves of Qud: the Linux version installed through Steam. The game compiles
  the mod itself; the build checks need .NET 8 and Mono.
- Cultist Simulator: the Linux version and BepInEx 5 for Linux x64. Building
  the plugin needs Mono's `mcs` compiler.

## Run it

The launchers and commands below run from a checkout with `python3 -m`. To
get the `blazon`, `blazon-speaker`, `blazon-runtime` and `blazon-game`
commands, install the package, for example into a virtual environment:

```sh
python3 -m venv .venv
. .venv/bin/activate
.venv/bin/pip install .
```

`blazon-xeen` is an older name for `blazon-runtime` and still works.

A session is three processes, started in this order: the Speaker, a runtime
for the game, then the game with its Source pointed at the runtime's socket.
One Speaker can serve several runtimes at once.

```sh
python3 -m blazon.speaker /tmp/blazon-speaker.sock
python3 -m blazon.runtime <source socket> /tmp/blazon-speaker.sock --target <target> --game <game>
```

Add `--backend espeak` to the Speaker command where Speech Dispatcher is
unavailable. Three games have launchers that start whatever is missing:
`tools/qud/run.sh`, `tools/openenroth/mm7` and `tools/cultist/run.sh`. World
of Xeen is started by hand, as described in PHASE1.md. Each game document
gives its exact commands and checks.

Run the Python tests from the repository root with:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -t .
```

## Observe a session

By default the runtime keeps a private journal of the last 30 minutes, up to
8 MiB, plus a segment-rotated stream of the raw text the game drew, for
offline authoring. The journal lives under `~/.local/state/blazon/observation`,
or under `$XDG_STATE_HOME/blazon/observation` when that is set. Reading it does
not touch the game or the desktop:

```text
blazon observe
blazon observe --json
blazon sessions
```

Without the installed commands, use `python3 -m blazon.cli observe`.
[OBSERVATION.md](OBSERVATION.md) covers retention, captures, promotion,
deletion, corruption and how observation failures are kept away from speech.

## Driving a game window from a script

`blazon-game` lets an authoring agent or a test drive one game process on
X11. It finds the single visible top-level window owned by the given process
ID and refuses if there is more than one. It sends keys straight to that
window without activating it and captures only that window, so another
desktop window can keep focus. The `focus` command activates the game window
when you do want it in front. Wayland is not supported.

```text
blazon-game --pid 1551201 status
blazon-game --pid 1551201 key ctrl+r
blazon-game --pid 1551201 shot
blazon-game --pid 1551201 step f1 --delay-ms 250
```

If a process owns several top-level windows, pass the ID from the error
message with `--window-id 0x...`. Named keys include F1 to F12, the arrows,
Enter, Escape, Tab, Space, letters, digits, and chords with Ctrl, Alt and
Shift. Captures and a private JSON-lines action log go under
`$XDG_RUNTIME_DIR/blazon-game-control`, or `/tmp/blazon-game-control-$UID`
when that variable is unset.

## Engine forks and patches

Two of the games need engine changes.

- OpenEnroth: build MM7 from the `blazon-pointer` branch of
  [smythp/blazon-openenroth](https://github.com/smythp/blazon-openenroth),
  which includes the merge resolutions. The patches under `patches/openenroth/`
  are a review copy of the individual changes. Its `BASE` file names the
  upstream commit. The launcher and Docker files are in `tools/openenroth/`.
- ScummVM: one patch, `patches/scummvm-xeen-phase1.patch`, against an
  upstream ScummVM commit named in PHASE1.md.

Caves of Qud and Cultist Simulator need no engine fork. Their source is in
`tools/qud/mod/` and `tools/cultist/src/`.

The speech bridge stays on the downstream branch. Bug fixes and
quality-of-life changes that could go upstream are committed separately and
sent from branches cut from upstream master, never from the Blazon branch.

## Repository layout

- `blazon/` is the Python package: protocol, structure, reader, speaker,
  runtime, observation, raw draws, templates, map loader, command line and
  game control.
- `blazon/maps/` holds the maps, one directory per game (`qud`, `mm7`,
  `world-of-xeen`, `cultist`).
- `blazon/fixtures/` holds recorded Source messages that the tests replay.
- `blazon_source_validator/` holds the pure staged checks the evidence store
  uses.
- `libraries/` holds the reusable C# code: SourceSession, authoring types,
  the JSON codec and the datagram sender.
- `tests/` holds the shared runtime and integration tests.
- `patches/` holds the engine changes: the ScummVM patch and the OpenEnroth
  series.
- `tools/` holds the per-game integrations, launchers and build and test
  harnesses.
- `grammar/` holds the map template language, as EBNF.
- `examples/` holds the plain-Python rule that PHASE0.md compares with a map.
- `repos/` is not part of the repository. It is the local, gitignored place
  for engine checkouts, reference sources and game assemblies that the builds
  use. Each game document names what it needs there.

## Adding a game

[ARCHITECTURE.md](ARCHITECTURE.md) is the code guide. It follows one
conversation through the system, says what a new game can reuse, and walks
through bringing one interface from a new game through the stack.

Before trusting a hook, decide how you would know it is not working. These
traps have come up repeatedly:

- A hook on one screen's draw path covers only that screen.
- A monitor that runs on the game's main loop stops when the loop does, so
  an idle game and a dead one look the same.
- The order in which text is drawn does not reliably say which control it
  belongs to.

## Documents

- [ARCHITECTURE.md](ARCHITECTURE.md): the code, its responsibilities and the
  path for a new game.
- [DESIGN.md](DESIGN.md): the founding requirements and design rationale.
- [OBSERVATION.md](OBSERVATION.md): the journal, captures, raw drawn text and
  the command line.
- [PHASE1.md](PHASE1.md): World of Xeen.
- [MM7.md](MM7.md): Might and Magic VII.
- [QUD.md](QUD.md) and [tools/qud/README.md](tools/qud/README.md): Caves of
  Qud.
- [tools/cultist/README.md](tools/cultist/README.md): Cultist Simulator.
- [libraries/source/README.md](libraries/source/README.md): the C# Source
  library.
- [AGENTS.md](AGENTS.md): working rules for contributors and their coding
  agents.
- [PHASE0.md](PHASE0.md): a historical record of the first prototype.

## Licence

Copyright 2026 Patrick Smyth.

Blazon is licensed under the [Apache License, Version 2.0](LICENSE). That
covers everything in this repository except the engine patches, which are
changes to other projects and stay under those projects' licences:

- `patches/scummvm-xeen-phase1.patch` modifies ScummVM and is licensed under
  the GNU General Public License, version 3 or (at your option) any later
  version.
- The patches in `patches/openenroth/`, and the
  [OpenEnroth fork](https://github.com/smythp/blazon-openenroth) they come
  from, modify OpenEnroth and are licensed under the GNU Lesser General Public
  License, version 3.
