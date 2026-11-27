# Install, build and test Blazon for Caves of Qud

Use a native Linux copy of Caves of Qud and a Git checkout of Blazon.
Keep the checkout in place after installation. The installer links the
mods into Qud's Mods directory, and the speech mod has links to shared C#
sources in this checkout. Qud compiles the mod itself at startup. You need
neither a separate .NET SDK to play nor a modified game executable.

See [Caves of Qud speech and contrast](../../QUD.md) for keyboard controls,
coverage and limits. Blazon primarily reads the Modern UI.

## Install the mods

For the launcher, have Python 3.11 or newer, Git, eSpeak NG and the Linux
commands `ss` and `flock` available on PATH. The launcher uses the runtime
and maps in the checkout you run it from.

1. Launch Qud once to create its configuration directory, then quit.
2. In the Blazon checkout, create the installer's path file. The example
   uses Qud's standard Linux configuration directory. Change both values
   to match your installation if needed. The file takes literal paths
   without quotes, so the shell expands `$HOME` while writing it.

   ```sh
   mkdir -p repos/qud
   qud_config="$HOME/.config/unity3d/Freehold Games/CavesOfQud"
   cat > repos/qud/PATHS <<EOF_PATHS
   config_dir=$qud_config
   mods_dir=$qud_config/Mods
   EOF_PATHS
   ```

   Set `BLAZON_QUD_PATHS` if you keep this file elsewhere.
3. Run the installer from the repository root.

   ```sh
   tools/qud/install-mod.sh
   ```

   The installer links both mods and enables Qud's global scripting-mod
   setting by writing `OptionAllowCSMods` as `Yes` in
   `Local/PlayerOptions.json`. It backs up an existing file before writing
   and refuses to change the setting while the game is running.
4. Start the game as described below. In Qud's mod manager, make sure
   **Blazon** is enabled for speech. **Blazon Contrast** is optional and
   can be toggled independently. It gives the game 18 bright, distinct
   palette values, a black camera background and no scanline or vignette
   shader. The `k` palette code stays near black because it is also used
   for backgrounds. Some Modern UI elements use fixed colors outside the
   palette and keep those colors.

To remove the links, quit the game and run `tools/qud/install-mod.sh uninstall`.
The global scripting-mod setting stays as configured.

## Start the game with speech

Run this from the checkout where you installed the mods.

```sh
tools/qud/run.sh
```

The command starts the speaker with its eSpeak NG backend, starts the
Blazon runtime and launches the game with `BLAZON_SOCKET=/tmp/blazon/qud.sock`.
The game is launched directly from
`~/.steam/steam/steamapps/common/Caves of Qud`. If Steam installed it in a
different library, set `QUD_DIR` to the directory containing
`CoQ.x86_64`.

```sh
QUD_DIR="/path/to/steamapps/common/Caves of Qud" tools/qud/run.sh
```

`tools/qud/run.sh status` shows the speaker, runtime and game.
`tools/qud/run.sh logs` follows Qud's `Player.log` in the default
configuration directory.
Launcher output goes to `$XDG_STATE_HOME/blazon`, defaulting to
`~/.local/state/blazon`. The launcher identifies the Qud runtime by its
module and socket together. Its speaker socket is shared across games.
A socket counts as live when the socket file exists and a listener is
bound. A listener whose file was removed can still appear in `ss -xl`.
The launcher exposes the process matcher, socket check and current checkout
as `run.sh match`, `run.sh listening PATH` and `run.sh repo` for the
[launcher tests](../../tests/test_qud_runner.py).

When updating, save and quit Qud, then stop the old runtime and launch
again from the matching checkout.

```sh
tools/qud/run.sh stop all
tools/qud/run.sh
```

`stop` ends the game process. `stop all` also ends Qud's runtime and stops
the shared speaker if no other Blazon runtime is using it. If you move
the checkout, reinstall the mod links from the new location. The launcher
uses its own checkout by default. Keep any `BLAZON_REPO` override pointing
to the checkout that supplied the active mod. A running game keeps the
old mod code, so replacing the runtime alone cannot supply newly required
fields. For example, a mod that predates the ellipsis flags cannot supply
the fields that the current choice maps require.

### Launch through the Steam client

Set the game's Steam Launch Options to the following.

```text
BLAZON_SOCKET=/tmp/blazon/qud.sock %command%
```

From the Blazon checkout, start the speaker and runtime in separate
terminals, then launch Qud from Steam. Use one speaker and one listener
for the Qud socket.

```sh
python3 -m blazon.speaker /tmp/blazon-speaker.sock --backend espeak
```

```sh
mkdir -p /tmp/blazon
python3 -m blazon.runtime /tmp/blazon/qud.sock /tmp/blazon-speaker.sock \
  --target qud-mod --game qud
```

The speech mod activates only when `BLAZON_SOCKET` is set when Qud starts.
The socket is addressed for each datagram, so the runtime can also join
or restart after the game starts. Pressing Stop (F3), Read (F4), Mark (F6)
or Capture (F8) resends live state before the input command. The runtime
loads all game map directories and routes speech by collection kind. The `--game`, `--target` and
`--build-id` values label the session. The target also selects which
window to capture.

## Build with your installed game files

Put the .NET 8 SDK on PATH so that `dotnet` runs from a terminal. The
compile check targets .NET Framework 4.8 and uses the assemblies from
your own Qud installation. It does not start the game. The resulting DLL
is only a compile check. The game uses its bundled Roslyn to compile the
mod from `mod/blazon/*.cs`.

From the repository root, set `qud_game` to the directory containing the
game binary. The default Steam layout looks like this.

```sh
qud_game="${QUD_DIR:-$HOME/.steam/steam/steamapps/common/Caves of Qud}"
qud_managed="$qud_game/CoQ_Data/Managed"
dotnet build tools/qud/Blazon.Qud.csproj -p:ManagedDir="$qud_managed"
```

The compile check and Campfire test also accept a local link or copy of
the game's Managed directory at `repos/qud/managed`. With that layout,
omit `-p:ManagedDir`. The game assemblies are local inputs.

## Run the tests

Run the commands from the repository root. The C# tests use `dotnet` on
PATH. The Mono runs also need the Mono compiler and runtime, including
the 4.8 reference assemblies. The shared Source test script expects the
reference assemblies at `/usr/lib/mono/4.8-api`.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -t .
python3 -B tools/qud/listen.py --selftest
```

The Python suite checks the runtime and maps, including the Qud launcher.
The listener self-test puts the Python mirror's datagrams for every
collection kind through the runtime's evidence store and checks the
committed fixtures.

```sh
( cd tools/qud/test && dotnet run )
( cd tools/qud/test/conditions && dotnet run )
( cd tools/qud/test/dialogue && dotnet run )
( cd tools/qud/test/popup-input && dotnet run )
( cd tools/qud/test/look && dotnet run )
( cd tools/qud/test/sheet && dotnet run )
( cd tools/qud/test/cooking && dotnet run )
( cd tools/qud/test/caste && dotnet run )
```

- The stripper test runs the mod's markup stripper on representative game
  strings, without needing Qud installed.
- The conditions test runs the actual condition and coating routing
  against stand-in game types. The .NET Framework 4.8 compile check
  separately checks compatibility with the game API.
- Dialogue, popup input, Look, sheet and cooking run the production bridge
  over local test sockets. They check dialogue traffic, popup controls and
  edits, Look fields and their scope, quest composition and point timing,
  and the cooking picker. Cooking tests include same-sized windows with
  the wrong title, rows, quantities, order or Cook label.
- The caste test runs the production True Kin resolver against a small
  category and child-scroller tree. The compile check covers the real API.

Run the Campfire harness with the `qud_managed` path from the build step.

```sh
dotnet build tools/qud/test/campfire/CampfireTest.csproj \
  -p:ManagedDir="$qud_managed"
mono tools/qud/test/campfire/bin/Debug/net48/BlazonCampfireTest.exe \
  "$qud_managed"
```

The harness runs the installed `Campfire.CookFromIngredients` under Mono
with the game's Harmony patching library. It stands in for the UI and
surrounding game objects. It checks both inserted observations, the typed
locals, socket fields, Spicer's raised limit, refusal and cancellation,
the game's return paths and fallback to ordinary popup reading. It runs
without launching Qud.

```sh
python3 -B tools/qud/test/codec/run.py
sh libraries/source/tests/run.sh
python3 -B libraries/source/example/run.py
PYTHONDONTWRITEBYTECODE=1 python3 -B tests/unix-datagram/integration/adapter_contract.py --policy next-publication
```

The codec test exercises the bridge and its JSON adapter on Mono and
.NET 8 with a scripted sender. The shared Source tests cover the production
session and authoring API. The Source example runs recovery through the
real Reader and a local test socket. The adapter contract uses the real
Blazon sender and Unix datagram library with the host socket scripted.
It tests refusals, errors, cleanup, warning suppression and reopening on
the next publication. A codec refusal leaves the socket and a pending
reopen untouched. For the transport library's own test suite, see the
[Unix datagram tests](../../tests/unix-datagram/README.md).

## Check your installation

1. At the main menu, listen for the heading and the actual selected row.
   Move focus to check that each new row speaks. Open a popup with a
   non-first default choice to check the prompt and initial selection.
2. Start Embark and check a row description with F4. Try the Actions and
   Steps lists and the Back and Next buttons. With True Kin, move within
   and across arcologies, use Randomize Selection and return to the caste
   screen from genotype. The heading should name the arcology and the row
   should name the caste. Mutant callings should still read as a flat list.
3. In the tutorial, listen for a coach mark after its list announcement
   and check that a still screen leaves it quiet. For the chest step,
   listen for the popup choice the tutorial points to and the reminder
   if it refuses a different choice.
4. On the map, use Look and F4 on a creature, a wounded creature and an
   ordinary item. From inventory, open the item's Look action and try F4,
   the native dismiss button and Recall Story if present. Open a later
   popup to check that it reads its own text. Press F7 twice, take a step
   and confirm the next F7 is back to ring one. Try the Blazon keys in
   menus, popups, Embark, Look, conversation and trade.
5. On Skills, listen for the tab, list, point balance and row description.
   Check that moving or expanding a row leaves the balance quiet and
   F10 repeats it. In Attributes and Powers, check the balances before
   and after a purchase and try F11 for Buy Mutation. If you cancel a
   confirmation, listen for the unchanged balance on return. In Quests,
   expand and collapse a quest, then use F4 to hear the origin and
   available objectives.
6. At a campfire, toggle ingredients, check F4 and try Cook with one
   ingredient over the limit. The refusal should leave the picker open.
   If you want to cook, deselect one and confirm the following meal popup
   reads normally.

For wire diagnostics, use the listener in place of the runtime. It takes
over the socket path, so stop the runtime before binding the same path.
An alternative is to launch a separate game session with
`BLAZON_SOCKET` set to a different diagnostic socket.

```sh
python3 -B tools/qud/listen.py /tmp/blazon/qud.sock
```

The listener validates envelopes and prints the received data. Check that
transactions apply in sequence, labels are stripped and the current view
appears in heartbeats. Stop the listener and remove any socket it left at
`/tmp/blazon/qud.sock` before starting the normal runtime again. A heartbeat
appears in the runtime journal as
`source_heartbeat`.

With observation enabled, F8 records the live collections, the last 30
utterances and their outcomes, raw text changes from the preceding five
seconds, and a screenshot if available. The raw tail can be empty when
the screen has been still, since unchanged draws are omitted. The
`recent_speech.at` time is when the runtime intended the utterance. Use
the corresponding terminal event to see when the runtime recorded the
outcome. See [Observation](../../OBSERVATION.md) for the file locations
and how to inspect a capture.

## How the mod feeds the runtime

The scripting mod uses Harmony hooks to observe Qud's game state and
a persistent Unity ticker to track focus, movement and commands. Startup
creates the ticker from `GameManager.OnUpdate`. The game's `Awake`
initializes the mod loader before Blazon's hooks can observe it. Commands
are on Qud's UI layer and polled once per frame, with repeat off and
ResetInput's skip frames ignored. The old Adventure-layer command listener
type remains for old saves to deserialize. Each key press is handled by
the ticker alone.

`mod/blazon/BlazonBridge.cs` defines the emitted collections. The
[protocol validator](../../blazon/protocol.py) defines the shared
`blazon.semantic-pieces/draft-1` datagram shape also used by the
OpenEnroth bridge. The [Qud maps](../../blazon/maps/qud/) bind the typed
fields to speech. The game bridge also emits raw text changes from
`UITextSkin.SetText` for diagnostics and a heartbeat with the current view
every three seconds. Input envelopes omit the screen field, which accepts
an integer. Qud's screen names travel in the heartbeat.

`listen.py` contains `BridgeMirror`, the Python mirror of the C# emitter.
When emission changes, update the mirror and regenerate the fixture files
after checking that the new datagrams match the mod.

```sh
python3 -B tools/qud/listen.py --write-fixtures
python3 -B tools/qud/listen.py --selftest
```

The fixtures under `blazon/fixtures/qud-*.phase1.json` are generated.
The self-test and map tests check for drift.

### Observation and focus

- **Turn messages.** `MessageQueue.Add(string)` accumulates stripped
  lines. Player-turn callbacks or the Stage's `Keyboard.IdleWait` detach
  a completed action, including zero-energy commands. A locked queue
  carries it to the ticker. If `BlazonLog.WatchGame` sees that the game
  has stopped, it completes the pending batch once before a new game
  resets the ring.
- **Popups.** `PopupMessage.ShowPopup` observes the selection after
  `Reselect` and `Hide` ends the popup. A context title supplies an item's
  name when an action popup has an icon. The system popup keeps
  `CmdSystemMenu` as its popup ID across dispatch and uses the command's
  display name. Focus is polled from the ticker. It uses the selection
  recorded at emission as its baseline, so a move before the first
  poll still reads and a redraw stays quiet.
- **Popup input.** Blazon polls the exact typed `PopupMessage.inputBox`
  while it retains selection and Unity focus. The submit button is the
  first with a Submit, Accept or CmdOptions hotkey, as chosen by
  `OnInputSubmit`. Cancel uses the first button with the Cancel command.
  The reader takes keys from `ControlManager.getCommandInputDescription`
  and uses the F11 legend's normalizer. An unbound command, a comma-list
  or `char:` hotkey, or `NEEDUICONTEXT` supplies no readable key. A Hold
  button's unbracketed key is stripped for the input control readout.
  Focusing that button directly can still speak “Return Submit.”
- **Look.** `Look.GenerateTooltipInformation` supplies native name,
  condition, attitude, difficulty and body. The inventory Look hook
  scopes capture to the active `Description.HandleEvent(InventoryActionEvent)`
  and requires the exact stripped message and context title. A finalizer
  clears pending capture on exit, including after an exception. An
  unmatched popup reads normally. The ticker reads the cursor from the
  Look or PickTarget buffer. In Look, it lets the game's tooltip name a
  cell when it contains a visible object with a Description part. It
  drops a tooltip for a cell the cursor already left.
- **Conversation.** Modern pages come from the final `Popup.ShowConversation`
  arguments after `RenderNodeEvent` and `DisplayTextEvent`. The window
  supplies focus. Classic pages use `RenderClassic`, `GetTitle`, the
  node and choice `GetDisplayText(true)` values, and `SelectedChoice`.
  The conversation ends with `HaveConversation`.
- **Lists and sheet.** `FrameworkScroller.Update` observes admitted lists
  by their window or owning control. The ticker sweeps overlay buttons,
  paperdoll and active tab, and retires a list whose scroller disappears
  without a successor. Typed adapters supply row labels, never element
  IDs or raw draws. `BlazonCasteLists` requires agreement between the root
  row, navigation proxy, instantiated child and typed choices before it
  admits a True Kin list. The pickup action bar waits for the screen's
  current `yieldMenuOptions` before publishing, so stale row actions do
  not speak on entry. The tab uses `IStatusScreen.GetTabString` and counts
  the non-null tab entries. `BlazonQuestText` groups typed step statuses
  and reads the same origin data as the quest row.
- **Point balances.** `BlazonSheet` reads skill points in
  `SkillsAndPowersStatusScreen.UpdateData` and attribute and mutation
  points in `CharacterStatusScreen.UpdateViewFromData`. The latter uses
  the mutations panel's enabled state. Prewarm draws without a player
  are ignored. `BlazonSheetPoints` emits after the tab's list begins,
  before the row description. The ticker fallback waits 60 frames for
  an entry or 30 for a change, counted from the later of the tab's draw
  and its return. The two point maps replace older balance speech in
  their own category.
- **Cooking and terminal.** `BlazonCookingPatches` observes the typed
  locals of `Campfire.CookFromIngredients` around `Popup.PickOption`.
  It preserves the game's arguments, branches and return value. The
  settled popup's title, all menu labels and row count must match the
  staged snapshot before Blazon uses the typed cooking fields. A missing
  or mismatched snapshot falls back to ordinary popup speech. An
  unrecognized IL pattern leaves the original instructions in place.
  For the cybernetics terminal, `Show` supplies the page once the
  scroller is rebuilt, `Hide` ends it and the ticker reads focus
  while the page content stays stable.
- **Embark and progress.** The build summary observes
  `QudBuildSummaryModuleWindow.BeforeShow`, takes typed summary titles
  and descriptions from `GetSelections` in `SortOrder`, and waits a
  ticker frame for the overlay. `WindowBase.Visible` controls retirement.
  World creation observes `WorldCreationProgress.Begin`, `NextStep`
  and `StepProgress`. The progress owner and current `StepEntry` supply
  the counters. A hidden or empty Modern UI quote falls back to the
  legacy `WorldCreationProgress.Page`.
- **Tutorial.** The highlight hooks use Qud's `hotkeyReplace` and strip
  frame sentinels. A delegating highlight uses the outer call's target
  and the inner call's text. An unresolved control ID is skipped because
  the game immediately repaints it as a cell highlight.
- **Map readouts.** The Stage's render loop drains the game task queue,
  so `BlazonGameThread` uses it for underfoot, ring, vitals and ability
  reads on the Stage, as well as the conditions poll. Elsewhere, reads
  run inline. The cursor reads inline in both Look and PickTarget.
  The Look loop only drains the queue when its object changes, and the
  target picker never drains it. For the ring, `BlazonOrientation` uses
  zone bounds, cell visibility, passability, and
  `GetHighestRenderLayerInteractableObjectFor` with Qud's pass-by filter.
  For conditions, `BlazonConditions` uses the ability bar's filter and
  the stomach's hunger and thirst words. It recognizes liquid coatings
  by the effect types `LiquidCovered`, `LiquidStained` and `Wading`.
- **Books and log review.** `BookScreen.UpdateViewFromData` supplies
  `BookPage.Lines` on open and page turn. The ticker retires the page when
  the view closes. Log review uses Qud's movement commands for review
  controls, and hooks `Keyboard.PushKey` and both `PushMouseEvent`
  overloads to keep input out of the game queue.

### Collection lifetimes and speech

A collection kind includes its `.state` suffix. The source keeps one live
collection per kind. Related collections share a lifetime when they
describe a single popup, talk page or list. Ending that lifetime removes
the whole group. The main subject is `qud/game`. Look and cursor use
`qud/pointer`.

Most collections carry a body or typed details for one screen. Popups,
terminal actions and semantic lists put all their labels in indexed
`option_0` onward fields, accompanied by a count and the authoritative
`selected_index`, `selected_position` and `selected_label`. Conversation
choices have a count and indexed labels but announce the first choice.
Options collections require at least one choice. A popup that opens on an
input field has no options collection. Focus collections carry label and
index and publish on change. In a conversation, focus on a bottom button
uses index minus one. In a terminal, minus one is the text row, and option
zero is the first action. The terminal footer has its own collection.

Popup input uses three sibling collections under the popup lifetime.
`qud.popup.input.state` holds the prompt, value, number-requested flag,
empty flag and Submit and Cancel labels and keys for F4. The control mask
uses one for Submit and two for Cancel, and `controls_if_empty` uses the
same mask for an empty value and minus one otherwise. Automatic speech
takes values from `qud.popup.input.change.state` and the once-per-popup
key hints from `qud.popup.input.controls.state`. An empty wire text value
uses a space plus a typed flag or presence mask. The Look field groups
also use a space for missing text. The maps supply the spoken wording,
including “empty” and the single-choice variants.

The terminal, tab, quest, point balance, build summary and world progress
each have their own collections. The tab index is one-based. Quest fields
carry known flags for giver and location, expansion and the objective
groups with counts. Form zero is origin only, one is open only, two is
open and completed, three is completed only and four is any failed step.
World progress uses one stable lifetime and separate automatic and F4
collections so the quote stays available on demand. The cooking lifetime
contains the whole selection, the open, toggle or refusal event, and
separate initial and changed-focus collections. Orientation, vitals,
hints, book pages, condition changes, coatings, log review and underfoot
have dedicated collections and maps.

The bridge uses these collections for readouts that coexist with a screen's
focus or have their own read command.

- `qud.ui-detail.state` has the focused entry's description as its body.
  It ends on a row without detail or when its list ends. Choices, starting
  locations and Embark attributes use the typed entry description. Mutation
  and cybernetic options use their long description. Ordinary customization
  prefixes carry the value in the row label. Main-menu and pickup rows
  also lack separate detail.
- `qud.quest.state` replaces the description for a focused Quests-tab
  row. `qud.skill-points.state` carries `skill_points`, and
  `qud.attribute-points.state` carries `attribute_points`,
  `mutation_points`, `mutation_term` and `mutation_points_shown`.
  Balances use a fresh lifetime each time the tab is presented or F10
  repeats it, and keep that lifetime for changes until the tab closes.
- `qud.build-summary.state` has the count and composed body. A summary
  block with no title keeps its description. `qud.world-generation.state`
  has the step and detail, the current and total steps and substeps, and
  the quote. `qud.world-generation.progress.state` has the automatic
  announcement's step, detail and presence flag.
- `qud.tutorial.state` has the normalized instruction, the target
  kind, the pointer flag and the target if available. Object names,
  control IDs and coordinates in that target field are evidence. The
  pointer variant reads the pointed-to menu label carried as the
  instruction.
- `qud.orientation.state` has the ring number and a composed body.
  Every scan begins a new instance. `qud.here.state` has the object
  count and names joined in cell order. `qud.log.state` has the
  history's count, position and turn text, with position one as latest.
- `qud.book.state` has the title, one-based page, page count and body.
  `qud.vitals.state`, `qud.hints.state`, `qud.condition.state` and
  `qud.coating.state` each carry a composed body. The condition body
  lists gains, then losses, then new hunger and thirst words. Coatings
  are listed in game effect order.

Map variants choose a render using integer flags. A render has a fixed
set of required fields. It cannot iterate through an arbitrary list of
choices. Popup F4 renders the body. A title-only popup is handled by
copying the title into the body when the bridge emits the collection.
The conversation map requires a nonempty speaker. Ellipsis flags preserve
the original choice text while letting the maps render “Ellipsis.”

Message batches and condition changes retain displaced occurrences so a
burst can still be evaluated with the original data. The message map's
`supplant` delivery replaces prior log speech independently of other
categories. Coatings also use category-specific replacement, with the
whole current state on each update. A coating displaced before evaluation
stays silent. Popup and conversation options can expire if their window
closes before they are evaluated. Pickup list and popup focus maps use
`interrupt` so equally named entries can speak, while the Reader still
deduplicates identical restatements of the same state. Speech completion
for an accepted F4 utterance is tracked separately from the Reader's work.
Its journal records the utterance's terminal outcome before the command's.

### Transport and text normalization

Blazon's run ID includes UTC time, process ID and a random suffix.
Lifetime numbers restart with each process. The runtime resets its
repeat ledger when it applies the first transaction from a new source
run. The sender advances its sequence only on successful publication
and flushes queued lifetime ends before subsequent transactions. Before
an input it restates live instances in a fixed order. When nothing is
live it sends no resync.

The Source session, authoring types, codec and datagram sender are shared
through relative file symlinks in `mod/blazon/`. Qud's loader enumerates
C# files by extension and passes their paths to Roslyn. The shared
transport serializes the Unix socket address itself and uses no Mono.Posix.
`BlazonJsonCodec` converts an envelope to owned bytes for
`BlazonSender.PublishBytes`. The sender opens lazily on publication.
A codec refusal uses the same warning latch as a transport error and
leaves the transport untouched. Only whole-payload acceptance clears the
latch. After a terminal send failure, the sender closes that transport
and tries a fresh one on the next publication. It never resends the
failed payload or resets the sequence. Application quit closes the
transport once and drops later publications. The socket path must be
absolute and encode as strict UTF-8, at most 106 bytes. An invalid path
causes publication to fail with a warning.

`BlazonMarkup.Strip` handles the game's nested shader markup, color
codes and escaped ampersands and carets, then decodes TextMeshPro
entities. It speaks the CP437 stat symbols as penetration, damage,
armor and dodge when followed by a number or the adaptive-penetration
symbol. This lets a heart elsewhere remain the favorite-recipe mark
and leaves prose tabs alone. It drops CP437 shade, box and block
characters and paired omega or phi heading frames, keeping lone or
inline omega and phi. The description normalizer drops the decorative
bullet and joins lines as sentences. Binding normalization names
punctuation keys and the known private-use font glyphs.
