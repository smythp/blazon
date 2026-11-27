# Blazon design

Blazon started in August 2026 with Might and Magic as its first target. The
goal is to read game interfaces aloud on Linux for players with low vision who
navigate and fight visually. It should read dialogue, item and spell
descriptions, stat and inventory screens, quest logs and menu labels on demand,
with shortcuts for common reads. Blind navigation, combat narration and spatial
audio are outside this design.

A model can observe play and help build an integration incrementally. Once
written, the integration reads the interface without a model. The same evidence
and rules should produce the same utterance with low latency.
[Current implementation](ARCHITECTURE.md)

## What ScummVM taught us

ScummVM's native text-to-speech for World of Xeen, which combines Might and Magic
IV and V, was merged in August 2025 and shipped in ScummVM 2026.1.0. That release
runs on Linux and lists World of Xeen with a Good compatibility rating. ScummVM
also has basic text-to-speech for Might and Magic I. Its engine does not support
Might and Magic II or III.
[ScummVM release notes](https://docs.scummvm.org/en/v2026.1.0/help/release.html),
[World of Xeen compatibility](https://www.scummvm.org/compatibility/2026.1.0/mm:worldofxeen/),
[ScummVM text-to-speech project](https://blogs.scummvm.org/ellen/2025/08/31/gsoc-final-work-product/)

Xeen's implementation cleans formatting codes, pairs attributes with their
values, queues related text and interrupts where appropriate. It also associates
labels with buttons so hover and keyboard selection can speak the action. A
single developer did the menu-by-menu work as part of a summer project. The
developer's diary explains why reading directly from the font renderer was
insufficient. The renderer can receive a block of labels followed by a block of
values, and it cannot tell which button the player has selected. Blazon separates
finding those relationships from deciding how to speak them.
[ScummVM developer diary](https://blogs.scummvm.org/ellen/)

The initial research found no comparable accessibility integration for Might and
Magic VI, VII or VIII. Blazon chose VII as the next game to try after Xeen.
The original proposal also considered II and III as possible targets for
future work.

## Architecture

### Source, Structure and Voice

Each game has a Source that publishes typed pieces of evidence from the game
state it can observe. Each piece has an identity, an authority scope and a
lifetime. A collection relates pieces and can declare that its membership is
complete. For example, a dialogue Source can publish the title and body for
one page. Replacing the collection supplies its new membership, and closing
the page ends its lifetime. The protocol leaves a Source free to report some
parts of an interface without claiming a complete screen snapshot.

The shared runtime admits transactions to `EvidenceStore`. Structure constructs
a deterministic, closed view from the retained pieces that match the map.
Structure rules can be tested and shared across readers with different speech
preferences. Voice uses only the inputs declared in the map, so unrelated
evidence cannot change the wording. The original design considered declarative
rules, code with declared dependencies and a defined escape hatch, leaving the
choice to three concrete Xeen cases. The current draft uses JSON maps with
templates and declared dependencies. Voice rules can specify when to read,
the order and wording, and what counts as a repeat. The early Voice design
also considered inputs for transitions, occurrences, command intent and
presets, and allowed users to maintain their own wording. Record provenance
when writing a rule, including who wrote it, the evidence it is based on,
the context and the confirmations.

Reader evaluates the view and produces utterances without a model. Its worker
serializes evidence selection, checkpoint publication and Speaker handoff.
Once Speaker accepts an utterance, a separate waiter tracks its outcome. The
worker can send later automatic triggers to Speaker while an explicit read is
playing, so their delivery policies can take effect. An explicit read remains
in progress until its speech outcome. The journal records `utterance_terminal`
before `command_terminal`. [Observation](OBSERVATION.md)

### Speaker

Speaker is a long-running service shared across games. It accepts an utterance
and delivery mode over a local socket. The delivery mode lets each utterance
choose whether to queue or interrupt. The backend interface keeps changes to
the output device local to Speaker. A log backend already serves tests. A Tolk
backend for Windows and NVDA, a braille sink or a queue feeding another consumer
could use the same interface.

The original requirements included repeating the last utterance, stop, pause,
resume and silent mode, along with the user's configured voice and rate.
Speech Dispatcher is the default backend and uses the service's voice and
rate settings. The `espeak` backend works without Speech Dispatcher. It owns
a synthesizer process per utterance and can stop it independently of other
speech. By default it
launches the process under a name that excludes `espeak` so name-based stops
intended for other speech leave Blazon running.
[Speech Dispatcher configuration](https://github.com/brailcom/speechd/blob/master/README.overview.md#voices-settings)

### Commander and cancellation

Commander normalizes platform- and game-specific input for Reader and Speaker.
The integration can use engine bindings, global shortcuts, a separate window
or another adapter as appropriate, for example in a fullscreen game or
under Wine. A stop independently stops Speaker and abandons pending Reader
work. Earlier utterances arriving late remain cancelled.

Each runtime and Speaker use the same host's monotonic clock for creation and
stop time. Speaker stamps the stop itself, so even a legacy requester with a
lower counter cancels timestamped work created before that stop. Starting or
replacing Speaker also establishes a global cancellation boundary. Its old
queue is lost, and it rejects generation-bearing work created before startup
even if the first reconnecting runtime did not issue the earlier stop. Fresh
work created after startup is eligible. Restart Speaker and every runtime
together when upgrading to this protocol, with Speaker first. Speaker still
accepts legacy automatic messages without a cancellation generation.
Counter-based runtimes cannot safely share the new cancellation chronology.

### Deferred components

The proposed Companion would answer questions the map cannot, such as comparing
six items without reading each description in turn. The design calls for
correlated requests, follow-up and cancellation over the command transport.
What context to supply, how to ask and how to present answers are open.
Companion would run outside the deterministic reading path.

An Actuator is also deferred. The design limits it to environments that can
undo its actions.

## Choosing a Source for Might and Magic VII

Blazon chose OpenEnroth on August 27, 2026. A small socket bridge in the fork
made eight screens speak in the first evening. The build and run instructions
are in the game guide. [Might and Magic VII guide](MM7.md)

### Extracting the text

The initial comparison called for extracting static text before picking a
live Source. A cross-platform command-line tool, `mmarch`, can open the LOD
archives on Linux. MM7 stores many strings in tab-delimited tables in
`events.lod`, including `npctext`, `npctopic`, `npcgreet`, `npcdata`,
`quests`, `autonote`, `scroll`, `items`, `stditems`, `spcitems`,
`global`, `skilldes`, `class`, `stats` and spell tables. MMExtension's
documentation and OpenEnroth's loader were used to check where the text came
from. [mmarch documentation](https://github.com/might-and-magic/mmarch),
[MMExtension reference](https://grayface.github.io/mm/ext/ref/),
[OpenEnroth source](https://github.com/OpenEnroth/OpenEnroth/tree/master/src)

The original estimate was one evening to extract the corpus and see how much
text was available directly. Map logic lives in binary `.evt` scripts, with
strings in `.str` resources. Fonts are custom `.fnt` bitmaps and some button
labels are artwork. Static extraction helps locate text but does not establish
which text is on screen.

### Optical character recognition

On-demand OCR of a screen region can help a player who already knows where to
look, and needs no game integration. The Linux prototype would need region
capture, an OCR engine, change suppression and the Speaker. LION provides OCR
for NVDA on Windows. With pixels alone, the OCR pipeline would have to infer
focus, selection and label-value relationships from the layout.
[LION add-on](https://addonstore.nvaccess.org/?addonId=LION&apiVersion=2026.3.2&channel=stable&language=en)

### MMExtension under Wine

MMExtension embeds Lua in the original executable. It exposes `NPCMessage`,
`StatusMessage`, `MouseOverStatusMessage`, `Dialogs`, `DialogLogic.List`
and parsed content tables. Hooks such as `DrawNPCGreeting`, `PopulateQuestLog`,
`BeforeDrawDialog` and `DrawDialog` expose points in the interface lifecycle.
Its key hooks can trigger on-demand reading. Each screen would still need its
own logic. The proposed Wine experiment would send text over localhost to a
Linux service. It would need an adapter to the current Unix-socket protocol.
[MMExtension reference](https://grayface.github.io/mm/ext/ref/)

Release maintenance was a consideration when comparing this option with
OpenEnroth. MMExtension has a public repository, although its project
documentation distinguishes the Git version from older tested bundles.
[MMExtension repository](https://github.com/GrayFace/MMExtension)

### OpenEnroth

OpenEnroth is a C++ reimplementation of the Might and Magic VI–VIII engine.
MM7 is playable and Linux nightly builds are available. Engine code can
inspect the same values as the UI from archive loading through rendering, and
can be tested in isolation. OpenEnroth's Lua support was oriented toward
debugging, so the bridge was written in C++. As in Xeen, reading multiple
screens required work in each dialog. A hook in the font renderer would
miss the relationships needed for speech. [OpenEnroth](https://github.com/OpenEnroth/OpenEnroth)

## Original implementation sequence

The founding proposal began by playing Xeen in ScummVM to hear how its
interface reads. It then called for extracting the MM7 text corpus with
`mmarch` and building a shared Speaker before committing to a Source. The
same Speaker would let a one-screen MMExtension prototype and a one-region
OCR test be compared directly.

The proposal paired the first map rules with observed play and kept Structure
and Voice separate from the first entry. Companion and any Actuator would
come later. The Xeen-to-MM7 implementation sequence subsequently started
with one working Xeen interface, expanded Xeen coverage and then tested the
shared design against MM7.

## Design questions

The project now shares one Speaker and runtime, with per-game maps under
`blazon/maps/<game>/` and game-specific Sources. The placement of some
game-specific helpers, such as `blazon/xeen_text.py`, remains open.
The project originally kept the map schema provisional while Xeen and MM7
tested whether the same representation could serve both games. The current
schema remains a draft. Changes for a new Source need checks against existing
integrations.

Engine bug fixes and quality-of-life changes can be proposed upstream. The
speech bridges live in the integration forks. The repository's fork convention
keeps those changes separate. [Repository guide](README.md)

Windows support and an NVDA backend are outside the current scope. The design
targets Linux and requires no Windows hardware.
