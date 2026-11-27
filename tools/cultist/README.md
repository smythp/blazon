# Cultist Simulator on Linux

Blazon reads cards and supported controls when you move the mouse pointer onto
them. Press F4 to hear the current target again. You still use the game's
controls to move the pointer, interact with cards and play. The Source adds
speech and leaves game input, gameplay and saves to Cultist Simulator.

## Install and start

Use the native Linux x64 game. This checkout builds Source 0.14.0. The build
and checks use Cultist Simulator 2026.1.g.2, Unity 2022.3.62f3 Mono and
BepInEx 5.4.23.5. You need Git, Python 3.11 or newer, and Mono with `mcs` and
`mono` for the build and tests. The shared Source tests and optional direct
project build also need the .NET 8 SDK. Install `espeak-ng` or `espeak` for
the launcher's speech backend. For F8 screenshots, use an X11 session with
`wmctrl`, `xwininfo` and ImageMagick's `import` command.

Open a terminal in the Blazon checkout. Find the game folder that contains
`CS.x86_64` and `CS_Data`. The first command below uses the default Steam
location. If your game is elsewhere, substitute its absolute path. The last
command links to the game's Managed directory. Run it only if
`repos/cultist/managed` is absent.

```sh
export CULTIST_DIR="$HOME/.steam/steam/steamapps/common/Cultist Simulator"
mkdir -p repos/cultist repos/bepinex
ln -s "$CULTIST_DIR/CS_Data/Managed" repos/cultist/managed
```

Save the Linux x64 ZIP as `repos/bepinex/BepInEx_linux_x64_5.4.23.5.zip`.
Leave it intact for the build and installer.
[Download BepInEx 5.4.23.5 for Linux x64](https://github.com/BepInEx/BepInEx/releases/download/v5.4.23.5/BepInEx_linux_x64_5.4.23.5.zip).

Exit Cultist Simulator normally if it is running. Then build, install and
start it from the checkout root.

```sh
python3 -B tools/cultist/build.py
tools/cultist/install-mod.sh
tools/cultist/run.sh
```

Use `run.sh` to start the game with Blazon. It starts or reuses the Speaker and
runtime, then passes the absolute path of `CS.x86_64` to the packaged BepInEx
script. The plugin needs the `BLAZON_SOCKET` that the launcher sets. When the
Source connects, its greeting mentions automatic hover and F4. You should then
hear a brief introduction to the startup menu as its controls settle, if
Blazon has yet to pick up another target.

Run `tools/cultist/run.sh status` to see the game, runtime and Speaker processes.
Run `tools/cultist/run.sh logs` to follow the game log. `tools/cultist/run.sh
stop` stops the configured game. Append `all` to stop the Cultist runtime too.
The shared Speaker stays up while any other Blazon runtime is running.

When updating from an older checkout, restart the shared Speaker and all
Blazon runtimes, starting the new Speaker first. They use the same host clock
for ordering speech and stops. A new runtime reports a restart instruction
if it finds an old Speaker. The new Speaker can accept legacy automatic
messages. Older runtimes still need replacement because their stops use
a counter. Replacing the Speaker discards its queue and cancels older
generation-tagged work, regardless of which runtime reconnects first. Work
created after the new Speaker starts can play.

## Reading and keys

Move onto a target to hear it once. Moving to another target or to blank space
cuts the previous hover read. Artwork and text on the same unchanged target
stay quiet as you move between them. Use F4 to repeat the target or to hear
an updated card or countdown. A changed control value, selection or displayed
note can speak while the pointer is still over it.

- F3 stops current and queued speech. Press F4 to read again after stopping.
- F4 reads the current supported target. Release all mouse buttons before
  reading. A dragged card can expose a different card underneath.
- F6 marks the moment. F8 marks it and saves a capture with a best-effort
  screenshot.
- F11 reads the visible startup menu choices. It works from elsewhere on the
  menu, including its background.
- F12 repeats the latest notice. Shift+F12 steps back through earlier notices.

Use the F keys directly. The game must have focus. If a key matches an
effective game binding, including an override or a binding in a disabled
action map, Blazon skips its own command. For simultaneous presses, Blazon
checks F3 first, then F8, F6, F12, F11 and F4, and runs the first available
command. F3 can stop speech while a mouse button is held. Stop, mark, capture
and notice review are independent of pointer inspection. A keyboard is
required for the commands, and hover and target reads use the mouse and
Unity EventSystem.

The game's own keys include Space to pause, S to start, C to collect, N and M
for speed, Tab to stack cards, Q and E and the number keys 1 to 3 for zoom,
the arrow keys for the camera, and Escape to go back. The shipped menu and
tabletop have no keyboard Navigate action or initial focus target. Blazon
adds no keyboard focus movement. F1, F2, F5, F7, F9 and F10 are unassigned by
the Source. The game's splash screens can still advance on a function key.

## What reads under the pointer

### Cards

A face-up card reads its name, the visible aspects and their levels, then
the description. A face-down card says only “Face down.” If the Source
cannot collect the full set of visible aspects, you hear “Aspect details
unavailable,” and the available name and description still read. The Source
uses `ElementStack.MetafictionalLabel` for the title and
`ElementStack.Description` for the description, as the game does for the
card details. Decorative quotation marks are omitted.

Aspect levels are per card. The Source divides the stack totals by quantity,
filters hidden and invalid entries, and uses the game's aspect ordering.
Changes to the content or shroud of the same card refresh the evidence
silently. F4 reads the current safe value. Card quantity and lifetime
remaining are outside the card readout.

### Startup menu and settings

When the startup menu opens and settles, you hear “Main menu. Continue.
F11 for choices,” or the actual first action. The F11 hint is omitted when
the key is unavailable. A repaint, a language refresh or a return from an
overlay or focus loss stays quiet. Reopening the controller or opening a
replacement can announce again. An explicit F4 or F11 on the opening frame
takes the place of the automatic read. The opening announcement stays current
until Blazon picks up a different target, including one you hover over.
Closing, obscuring or changing the menu, losing focus or requesting a menu
read also cancels a pending opening announcement. The Source attempts it once
per opening.

Hover or press F4 over a button to hear its displayed label and position.
A disabled button says “Unavailable.” F4 on the menu canvas or on empty
menu background can read the brief summary. F11 reads the whole visible
list, including disabled buttons, in this order.

1. Begin Game or Continue
2. Who Is Responsible?
3. Purge Save, when visible
4. Leave
5. The Sixth History
6. News
7. Settings
8. Language
9. Collection

The F11 list continues over blank menu background or while you stay on
the same button. Moving to a different readable control, changing the
menu or pressing F4 interrupts it. F11 is limited to the unobscured
startup menu. Opening a dialog or overlay hides the underlying choices
from the Source. Supported controls in the foreground can still read.

On the Purge Save confirmation, hover the title or warning background to
hear both displayed strings. Keep and Purge read their own labels, and the
X says “Close.” Moving between those controls interrupts the previous read.
The warning reads after its fade settles. Reading the buttons leaves their
actions to the game.

On Settings, slider and keybinding rows read their label, displayed value
and availability. Move over the row or its nested adjustment buttons to
hear the row. Tabs report whether they are selected. Other supported
buttons read their own displayed labels or a bound localized hint. An
icon without a supported action, label or hint can be silent.

### Tabletop

A closed verb icon reads its verb, such as “Work.” Move the pointer over the
open Work window to hear its displayed title, current countdown when shown,
then the selected narrative.
Enter the window again or press F4 to hear the latest time. Timer ticks
update the retained value quietly, including while a window description
or empty slot is being read. A changed title or narrative can trigger
another read. An empty slot in the supported window reads the window
title and slot label. Work's close icon says “Close.”

Supported tabletop buttons include Pause or Unpause, Normal, Fast Forward
and Options. The card-stack icon says “Stack cards” and adds “Unavailable”
when disabled. Populated status counters read the localized label and
displayed count. The shipped paired counters for Health, Passion and Reason can
also read the separate exhausted count. The primary count reads even at
zero, and a hidden zero for the exhausted count stays silent. Unsupported
counter layouts and stale count data are skipped.

The Source can read the title, body and extra text on supported
notifications and details windows once they settle. The separate
card-details body has a known pointer-routing gap and may stay silent.
Tutorial notifications and other details and aspects window variants
have incomplete in-game coverage. General inventory and statistics
readouts are outside tabletop coverage.

### Endings and legacy choices

An ending queues its displayed title and description once, after the
initial black fade clears. Hover the paper panel, title or description,
or press F4 there, to read the current text. Buttons such as Main menu
and Begin another descent keep their ordinary speech. The ending screen
blocks reads of the playfield beneath it. F3, loss of focus, a scene
change or scene cleanup discards an announcement still waiting for the
fade. A newly initialized ending can announce again.

On “Determine your Legacy,” point to a choice icon to hear its localized
name, position, selected state and availability. The Source says “Selected”
after the game commits a selection. The initially checked icon and blank
information panel can appear before that happens. Moving across the blank
panel is silent. Once you choose a legacy and the panel settles, you can
read its title and description, including any displayed reason text. Each
visible starting-card preview reads its localized name and quantity. The
initial black fade blocks all reads, including buttons. Hidden, fading,
unrelated or stale panel contents stay silent. Back to Menu and Start New
Game use ordinary button speech once they are visible.

## Automatic notices

Notices wait behind current speech and play in order. You can move the
pointer while a notice plays. Only the latest current hover target can
speak afterward, and moving off it cancels that hover read. Mark and
capture confirmations queue as well. F3 or loss of game focus stops
both speech and its queue. Events that happen while the game is
unfocused are skipped.

- Action completion says the verb name followed by “finished” and, when
  available and different, the recipe's result title. Work can announce with
  its window closed. A visible action that removes itself during execution can
  use the same readout. Ending recipes and unrelated removals are excluded
  from the self-removal notice.
- If an executed phase starts a different visible timed phase on the same
  action, you hear the new phase title, such as “Sickness.” The Source
  announces a committed, running phase. Predictions, zero-time links,
  same-recipe loops and hidden phases are silent.
- Natural recovery of Health, Passion and Reason reads the resource and
  includes a count for simultaneous recovery. An exact recovery transition
  produces a single recovery notice.
- Natural timers can announce a visible card expiring or transforming, for
  example “Contentment expired” or “Restlessness became Dread.” Stacks of
  more than one include their count. Hidden or shrouded inputs and hidden
  results stay silent. Recipe consumption, merges, direct edits and
  purging or burning a card are outside timer coverage. The Source has no
  periodic countdown announcement.

F12 reviews the latest notice, including an ending. Shift+F12 moves
toward the oldest and stops there. History holds up to 50 notices.
With empty history, you hear “No messages yet.” Replaying a notice leaves
history as it was, and repeated real events each get their own entry.
Loading a save, starting a new game or cleaning up the playfield clears
pending speech and history, including on additive scene changes. Already
completed actions in a loaded save stay quiet.

## Reporting a reading problem

Press F8 at the problem while the game has focus. It works on a menu,
unmapped control or blank game background and needs neither a mouse nor
a prior read. It says “Captured” when the confirmation plays and leaves
the current readout alone. Use F6 for a quick bookmark with “Marked”
confirmation if you do not need the capture bundle.

Captures go under `captures/` in `$XDG_STATE_HOME/blazon/observation` or
`~/.local/state/blazon/observation` by default. A bundle contains the
Reader's last accepted mapped state if available, a five-second raw text
tail, recent speech, `flag.json` and a best-effort screenshot. The state
may reflect a previous target or be empty. Screenshot lookup requires
the exact native window title `Cultist Simulator`. A screenshot failure is
recorded in `state.json` and the other evidence is retained. The capture's
numeric screen field is null. Scene names are recorded in raw draws and
heartbeats. Inspect the files and any `capture_step_failed` events to
confirm what was saved. [Observation and capture guide](../../OBSERVATION.md).

The BepInEx log can help when a key or target is silent. For reported
key presses, `Cultist command` lists the keys and focus. Binding lines
report availability, conflicts or scan limits. F4 can also report the
top hit, validation, text cleanup, evidence retirement and publication,
recovery and delivery. F3, F6 and F8 log recovery and delivery. If there is
no command line, the plugin observed no press. `Accepted` records a
sent datagram. Check the observation journal and Speaker log for the
receiver and speech results. These command diagnostics omit card text,
game IDs, object names and binding paths. Routine hover and heartbeats
keep these logs quiet.

## Build and test

The setup above uses local game and loader files. The build and test
helpers first look for `repos/` in the checkout. If it is absent, they
use `repos/` beside Git's common directory, so a worktree can share
its main checkout's inputs.

The pinned archive SHA-256 is
`e538560be65739f562519ab518a75f9c65b3f57f87457403ae7cde683c12dab7`.
The tested `SecretHistories.Main.dll` SHA-256 is
`7c377b95a0a604b9ff98df6fa476d1e883376d34d33b63a8f7208f4df9bb6ded`.

`Blazon.Cultist.csproj` lists the required game, Unity and loader
assemblies. Use the game's full Managed directory to make metadata
dependencies available to the registry probe. `build.py` reads the
project manifest and calls C# 7 `mcs` against those references.
Compilation uses no NuGet packages or network access. It records the
compiler command under `tools/cultist/build/compile-command.json`.

```sh
python3 -B tools/cultist/check.py
sh libraries/source/tests/run.sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -t .
```

The first command builds `tools/cultist/build/Blazon.Cultist.dll`
and checks the production hook and field lookups under Mono against
the actual game assemblies. It exercises the production plugin with
substitute Unity, BepInEx and Harmony objects, sends real Source
datagrams through the runtime and maps, and uses a blocking,
cancellable test Speaker. Checks cover hover replacement, stop and
repeat, visibility and shrouds, key priority and overrides, capture
retention, event and history behavior, receiver recovery and rejected
publication. Installer and launcher checks use temporary game trees.
The tests leave the installed game alone. The shared Source tests
cover transport faults. [C# Source library guide](../../libraries/source/README.md).

The DLL includes the four shared Source files, the five codec files
and the UnixDatagram contract. It still needs the host's game and Unity
assemblies and the installed loader. The project references use
`Private=false` to keep host assemblies out of the build output.
`tools/cultist/build/loader/` contains only the pinned loader runtime
files. Use `build.py --managed PATH --archive PATH --output PATH`
to choose other inputs and output. To compile the project directly
with the .NET SDK after preparing the inputs, set its `ManagedDir`
and `LoaderDir` properties to the Managed directory and the
prepared `BepInEx/core` directory.

### In-game coverage

In-game checks have exercised startup speech and F4 card reading,
automatic hover on cards, dialogs and open Work, plus tabletop F6
and F8 with a screenshot. Menu opening, button hover and F11 have
produced successful Speaker records. Those checks also reached
settings such as UI Scaling, the Keys tab and the Pause binding,
as well as Browse Files, a disabled Start button, the empty Work
slot, the closed Work icon, its Close button and the tabletop Resume
button. Time controls and Funds have been heard in play.

Offline tests cover paired counters, countdown ordering, notices,
endings, legacy choices and the Purge Save confirmation. In-game
listening and pointer routing for those cases remain unverified.
The offline tests also leave native raycast sorting, occupied-slot
and overlay hit ordering, Input System dispatch and native Harmony
detours to verification in the game. The metadata probe confirms
the hooks can be resolved. To check a build in play, launch normally,
hover a card, press F4, move to blank space during speech and press
F3 during a separate read. F8 gives you evidence for any failure.

### Installer and launcher details

The installer owns `.doorstop_version`, `libdoorstop.so`, the
unchanged `run_bepinex.sh`, the twelve loader DLLs in `BepInEx/core/`,
and `BepInEx/plugins/Blazon.Cultist/Blazon.Cultist.dll`. The loader DLLs
are BepInEx, BepInEx.Preloader, BepInEx.Harmony, 0Harmony, 0Harmony20,
HarmonyXInterop, Mono.Cecil, Mono.Cecil.Mdb, Mono.Cecil.Pdb,
Mono.Cecil.Rocks, MonoMod.RuntimeDetour and MonoMod.Utils. XML
documentation and the changelog can stay in the archive.

The installer sets `HideManagerGameObject = true` under
`[Chainloader]` in `BepInEx/config/BepInEx.cfg`. The setting keeps
the manager and plugin alive past game startup. The installer creates
the file or key when needed and preserves other settings, comments,
the byte order mark, line endings and permissions. Duplicate
sections or keys that make the setting ambiguous, non-boolean
values and non-UTF-8 configuration are refused before payload
changes. BepInEx can rewrite the config on launch, so it is outside
the installer hash list. Rerunning the installer reapplies the
required setting. [BepInEx troubleshooting guide](https://docs.bepinex.dev/articles/user_guide/troubleshooting.html#plugins-are-loaded-without-errors-but-do-not-work-afterwards).

Installation refuses while any `CS.x86_64` is running. The installer
verifies its inputs, the pinned archive, destination directories and
ownership before writing. A conflict with an existing unowned or
modified destination is reported with its path. This applies even to
files from another compatible BepInEx installation. Saves, other
plugins and unrelated files are preserved. The ownership journal
`.blazon-cultist-owned.json` records file hashes. If a copy or update
is interrupted, rerun the installer. It uses a write-ahead record
and atomic file replacement to finish the operation.

`tools/cultist/install-mod.sh --game-dir PATH --plugin PATH --archive PATH --lockfile PATH`
takes explicit inputs. The launcher and installer both accept
`CULTIST_DIR`. Keep the same lock path for both when overriding it.
The launcher accepts `CULTIST_SOCKET` (default `/tmp/blazon/cultist.sock`)
and `BLAZON_SPEAKER_SOCKET` (default `/tmp/blazon-speaker.sock`).
Use absolute socket paths. The default `CULTIST_LOCKFILE` is
`/tmp/blazon/cultist-run.lock`. Set `CULTIST_LOGDIR` to override logs
under `$XDG_STATE_HOME/blazon/cultist`, which defaults to
`~/.local/state/blazon/cultist`.

The launcher uses the runtime and maps from its own checkout.
`BLAZON_REPO` overrides that location. The runtime gets
`--target cultist-mod --game cultist --status-delivery queue`.
The game flag supplies observation metadata and the delivery flag
queues status confirmations. Other game launchers retain their own
delivery defaults.

Start, stop and install share a lock. Start holds it until the loader
executes the configured game binary. Detached processes close
inherited descriptors. Services are matched by Python module and
first socket argument, preserving spaces in the argument boundaries.
The launcher refuses duplicates, unhealthy services and unowned
listeners, and leaves bound sockets intact. A failed or interrupted
start terminates and reaps the new child. A new service is kept only
if its process and listener pass the health check. Cleanup of a new
process can use SIGKILL if it ignores termination. Ordinary stop uses
SIGTERM and leaves sockets intact if the selected process fails to
exit. Qud and MM7 launchers operate outside Cultist's lock. Run
cross-game starts and stops one at a time when sharing the Speaker.

## How the Source observes the game

The plugin runs its Unity reads, hooks and input handling on the
thread that initialized it. Off-thread or late callbacks are ignored.
An unset or empty `BLAZON_SOCKET` leaves the Source inactive. Each
active plugin run creates a unique `cultist-mod:<guid>` SourceSession
and registers its exact Harmony hooks before attempting the greeting.
The greeting has no retry after transport refusal or receiver recovery.
The plugin ID `org.blazon.cultist.silent` is retained for loader
continuity. The display name and version identify the speaking plugin.

Unity provides the ordered pointer hits. The Source accepts only the
first hit, which must come from a GraphicRaycaster. It inspects at
most 256 results and 32 ancestors and checks for a unique, active
Token and a valid ElementStack before reading a card. Movement,
focus changes and scene handles invalidate old targets. Pointer enter
and exit hooks retire matching evidence. F4 uses a fresh raycast,
so a late exit for an old card cannot override the current target.
The plugin reads the existing private Token payload to avoid creating
a placeholder. For shrouded cards it emits just the shroud flag and a
neutral pointer subject, before reading any name, description or
aspect. The aspect read is bounded at 16 visible aspects and 64
source entries. The text cleaner handles standard TextMeshPro tags,
line breaks and named sprites with localized Element labels. It
preserves bracketed player instructions and refuses whole fields
with unknown markup, unresolved or numeric sprites, recipe-refinement
syntax or more than 8192 UTF-16 code units.

Main menu labels and actions come from ten exact button paths anchored
by the controller's new-game and mods buttons. The Source checks the
declared persistent action and one enabled, visible label. It allows
Collection's additional ResetCategories listener. Visibility requires
active ancestors, enabled canvases and fully opaque canvas groups.
The menu and its overlay faders must be settled, with no blocking
options panel, notification or modal. Child lookups are bounded to
256 children per segment, with no more than 8 canvas groups per node
or 16 persistent listeners per button. Missing or ambiguous bindings
fail with a zero-based role number from `MenuObservation.cs`. Settings
take precedence over their nested buttons. A refused known control
cannot fall through to a parent window.

The tabletop stack icon is recognized by its exact
`StackButton.StackCards` action. The Purge Save overlay binds its title
and body through the controller's `purgeConfirm` fader. The background
images receive pointer hits for
the text. Its exact CloseButton and Work's own
`SituationWindow.CloseButtonClicked` each use the Close map. The
Source observes the bindings without invoking their callbacks.
Open Situations are tracked by `PayloadRequestsShow(Vector3)` and
`Retire`. The Source tracks the one shown window, reads the selected
note from the existing NotesSphere and checks the window's own
settled dominions for countdown and empty-slot data. It leaves
unrelated retirements alone. Counters use integers from
`StatusBarElementCount.SetCount` and check the owner, specification
and visible display before using them.

Endings bind the displayed `header` and `flavor` through
`GameOverScreenController.InitEnding(Ending)`. The exact black
overlay must reach zero alpha. The Paper image receives hits around
both labels. The Source validates the bindings in the same loaded
scene, and buttons on the panel take priority. The legacy observer
uses `NewGameScreenController.Start` and the controller's bound
choice icons and information panel. Hits and controls must share
the controller's loaded scene. Starter previews take priority over
the information panel that contains them. Ordinary labelled buttons
keep their priority after the initial fade.

The event hooks observe the game's committed transitions. A linked
phase is checked after `StartRecipe(Recipe)` returns with an Ongoing
state, a positive timer, a valid fallback and selected recipe, and the
same visible token and sphere. Its title uses the selected recipe's
start label when supplied. Self-removal is checked inside the matching
`ExecuteCurrentRecipe()` call. The natural timer observer runs on a
positive `ElementStack.ExecuteHeartbeat` crossing and checks the
committed retirement or replacement. Scene cleanup also has an
explicit hook. The registry lists the exact hook signatures.

Hover and F4 use the same maps in `blazon/maps/cultist/`. The Source
retires the previous lifetime, publishes typed facts, then requests a
read. A read queued for a retired target cannot read its replacement.
Refused publication or input retires evidence so a later receiver
recovery cannot revive it. F3 stops speech without re-publishing the
current target. Card maps cover full, name-only, description-only and
face-down reads using the available fields. The Source sends facts and
the maps supply the speech grammar.

Keys come from Unity's `Keyboard.current` press-this-frame state.
The binding check scans up to 16 registered players and 1024 effective
bindings. Exceeding either limit disables the command. The checked game
action asset has 34 bindings, 16 of them keyboard paths, with no F-key
bindings. A scan of shipped assets also found WASD and arrows and no
F-key paths. Saved and interactive rebinds still count. Steam Deck
F1–F4 are display aliases in the checked controller. Desktop and
Steam shortcuts are outside Unity's binding scan.

The `TMP_Text.text` setter hook retains raw text, including markup,
for authoring. Both TMP components inherit the setter, though
methods such as `SetText` can bypass it. Raw draws contain the run
and scene, text and draw sequence. They are separate from the
visibility checks and speech. The Source skips empty values and
values above 8192 UTF-16 code units. It suppresses identical accepted
text for the same component and scene, with at least 100 ms between
changed attempts for a component. It tracks up to 512 instance IDs,
removing the least recently observed entry when full or entries
unseen for 60 seconds. It retains no Unity objects in that cache.
Refused raw text can be attempted again by a later observation after
the rate limit.

Update attempts a heartbeat immediately and then every three seconds.
Each carries the run, scene, frame, uptime and accepted counters. A
delayed frame produces one current heartbeat. Unexpected observation
exceptions stop the plugin. Transport refusals use the shared Source
diagnostics and recovery policy. Diagnostic callbacks run outside
the adapter, session and sender locks. Quit or destroy unpatches
only this run's Harmony hooks and closes the session without
removing the receiver socket.
