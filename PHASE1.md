# World of Xeen through ScummVM

World of Xeen is Might and Magic IV and V played as one game. Blazon reads two
of its screens through a patch to ScummVM: the character information page and
the tavern. Ctrl+R reads the current screen and Ctrl+V stops speech.

This was the first game Blazon spoke, and the integration is deliberately
small. It reads one real collection of facts per screen through the full
chain of Source, Structure, Voice, Reader and Speaker. It is not a general
screen schema or a final Voice language. The file keeps its original name,
`PHASE1.md`, from the stage of the project that produced it.

ScummVM has its own text-to-speech for World of Xeen. [DESIGN.md](DESIGN.md)
describes it and what Blazon learned from it.

## What it does

- On the character information page, the patch extracts all twenty facts from
  the game's `Character` and `Party` objects immediately before
  `loadCharacterDetails()` flattens them into text for drawing.
- In a tavern, it reports which character the options are for, the text on
  screen (the menu, or a description of the fare) and the party's gold.
- It sends these as evidence-bearing pieces to the runtime over a
  nonblocking Unix datagram socket, together with the game's own focus, a
  complete collection of the screen's fields, and transactions that open and
  close each dialog's lifetime.
- Ctrl+R sends a `read_collection` command. Ctrl+V advances the cancellation
  generation: Commander abandons any Reader work in progress and stops the
  Speaker.
- Structure checks that the collection is complete and keeps each label bound
  to its typed value. It supplies only the three English labels the hook
  cannot honestly observe (gems, food and condition).
- The Voice rule can read only the Structure paths it declares. For the
  character page it picks a useful overview from the twenty facts and emits
  one utterance with an explicit delivery action.
- The Speaker acknowledges each utterance when it is queued and reports how
  it ended: `spoken`, `cancelled`, `silenced` or `rejected`. It rejects a
  read created before a stop even when the read arrives after the stop. Its
  persistent Speech Dispatcher connection cancels only Blazon's own speech,
  not other applications'.
- The patch also sends each string the game draws as raw authoring evidence.
  The runtime records it in the raw-draw store for authoring.
  [Raw draw evidence](OBSERVATION.md#raw-draw-evidence)

The two keys exist only when the game's ScummVM configuration names a Blazon
socket and the game language is English.

## Build

The patch, `patches/scummvm-xeen-phase1.patch`, applies to upstream ScummVM
commit `e453f61d3b6d1130c0222ee5a9730866fd05e20e`. Building needs ScummVM's
usual build dependencies. From the root of the Blazon checkout:

```sh
git clone https://github.com/scummvm/scummvm.git repos/scummvm
git -C repos/scummvm checkout e453f61d3b6d1130c0222ee5a9730866fd05e20e
git -C repos/scummvm apply ../../patches/scummvm-xeen-phase1.patch
mkdir -p repos/scummvm/build-xeen
cd repos/scummvm/build-xeen
../configure --disable-all-engines --enable-engine=xeen --enable-tts --disable-detection-full
make -j"$(nproc)"
```

`repos/` is gitignored. With the patched checkout there,
`tests/test_xeen_patch.py` checks where the hooks sit in the engine source;
without it, that test skips.

Run the Python suite from the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -t .
```

A demonstration sends a recorded character page through the real socket,
Reader and a log Speaker, without the game:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m blazon.demo
```

It prints the overview, "Bors. Level 6. Hit Points 43. Spell Points 9.
Condition Good. Armor Class 17. Party Gold 2450. Gems 18. Food 7 days.",
followed by the trace of how the Reader produced it.

## Run it

Use two terminals in the Blazon repository. Start the Speaker first:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m blazon.speaker /tmp/blazon-speaker.sock
```

Speech Dispatcher is the default backend. Where it is unavailable or not
responding, choose the espeak backend instead. It runs one espeak-ng process
per utterance, falling back to classic espeak if espeak-ng is absent;
`--espeak-binary` chooses another synthesizer. The process runs under a
private name without "espeak" in it, so a `killall espeak` aimed at a desktop
screen reader leaves Blazon speaking. `--no-shield` turns that off.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m blazon.speaker \
  /tmp/blazon-speaker.sock --backend espeak
```

The runtime defaults to the Xeen target (`--target scummvm-xeen
--game worldofxeen`), so for Xeen the two sockets are the only arguments:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m blazon.runtime \
  /tmp/blazon-xeen.sock /tmp/blazon-speaker.sock
```

In ScummVM's configuration file (on Linux, usually
`~/.config/scummvm/scummvm.ini`), add these lines to the game's section,
usually `[worldofxeen]`:

```ini
blazon_socket=/tmp/blazon-xeen.sock
tts_enabled=false
```

The second line turns off ScummVM's own Xeen speech so it does not overlap
Blazon. Launch the patched `repos/scummvm/build-xeen/scummvm`, open Might and
Magic V / Darkside of Xeen, load or create a party, and open a character's
information page. Ctrl+R should speak the overview and Ctrl+V should stop it.
A read you stopped must not speak later. In a tavern, Ctrl+R reads the
tavern screen.

## Diagnostics

The runtime writes diagnostics to stderr as JSON lines. A successful read
names the Source run and sequence numbers, the contributing pieces, the labels
Structure supplied, the Voice map and rule, the command, batch and utterance,
the cancellation generation and how speech ended.

The runtime also writes the bounded private journal described in
[OBSERVATION.md](OBSERVATION.md). A third terminal can follow it read-only:

```sh
blazon observe
blazon observe --json
```

Pass `--build-id` to the runtime when your build differs from the packaged
Blazon version, so the journal records which build ran. `--no-observation`
turns off the journal without changing what the Reader or Speaker do.
