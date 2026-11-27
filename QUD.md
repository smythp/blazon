# Caves of Qud speech and contrast

Blazon is a Linux accessibility mod for Caves of Qud. It reads menus, dialogue,
descriptions and game information aloud. The separate Blazon Contrast mod sets
a high-contrast palette and can be enabled on its own. Follow the [installation
guide](tools/qud/README.md) to set up either mod.

The speech mod primarily covers Qud's Modern UI. Classic conversation pages,
choices and focus have their own support. Classic popups bypass the Modern UI
popup hook, so the popup coverage below applies to Modern UI. The game hooks
were checked against Steam build 24626113 with Unity 6000.0.77f1.

## Keyboard controls

These are the defaults. Change them in the Blazon category of Qud's Control
Mapping screen. They are available across Qud's UI contexts, including menus,
popups, character creation, Look, targeting, conversation and trade. Tutorial
restrictions on ordinary commands leave the Blazon keys available. Qud still
handles command suppression inside text fields.

- **F3** stops speech.
- **F4** repeats the current text. In a menu this is usually the focus or its
  description. On the map it can be the Look tooltip.
- **F6** marks a moment in the session journal.
- **F7** scans a ring around the player. **Shift+F7** scans one ring closer.
- **F8** captures state and recent speech for diagnosing a reading problem.
- **F10** reads vitals and the available point balance on supported sheet tabs.
- **F11** reads the current controls or the map's ability hotbar.
- **F12** reviews recent message-log turns. Press **F12** or **Escape** to exit
  review.

F1 remains Qud's Help or target lock command. F2 is Store Items, F5 is Save
and F9 is Load. If you launch through Steam, F12 may also take a Steam screenshot.

## Menus and lists

A supported list announces its heading and selected row on entry, with the
row name before its position, as in “Main menu. New Game, 1 of 5.” A move
speaks the newly focused row. Where the row has a description, it follows
the label and F4 repeats it. A further move can cut the description short.
Sorting or collapsing a category starts a fresh list announcement. Blazon
reads one active list at a time and keeps quiet on an unchanged redraw or
resync. If any row lacks a usable label, the list is silent until its data
is ready. This can happen when the game temporarily removes the objects from
the item picker or inventory while rebuilding rows.

The main menu has two separate lists. Its hotkey bar is excluded from the
lists. Saved games announce the character name, level and mode description,
location and last-save time. F11 reads the save screen's navigation, select
and delete commands.

### Options and bindings

Options reads its categories and each option's current value. Checkboxes speak
as on or off, sliders give the number, and category rows say when they are
collapsed. A button row speaks its title. When you open a combo box, the new
list takes the option's title as its heading and announces the current choice.
A value change rebuilds the list and announces the new value.

Control Mapping reads its categories and the bindings on the current input
device. A command with no binding says “unbound.” Punctuation-only keys and
binding symbols speak as key names, such as “backquote” and “Keypad minus.”
The two screens' Back buttons and search fields have no speech. Their hotkey
bars are available through F11.

### Embark

Blazon reads character type, genotype, subtype, game mode, starting location,
pregenerated builds, the build library and customization. A customization
row includes its label and value, as in “Name: Guy.” The name and world-seed
editors open as input popups. Embark headings omit their decorative colons.

The mutation list groups entries by category. The heading gives the mutation
points remaining. Blazon reads the focused mutation with its cost and
selection state. The cybernetics list uses the same grouping and reads which
implants are selected. The attributes list
gives the points remaining in its heading and each attribute's value and
cost to raise. Changing an attribute rebuilds the list and announces the
current row. All three lists read the focused entry's description when
available.

On the True Kin caste screen, the heading names the selected arcology and
the row gives the caste and its position within that arcology. Its description
follows. Speech starts when the selected arcology's caste list is ready.
The arcology rows themselves and children still being rebuilt are silent.
Mutant callings use a flat list.

Arrow keys at the edge of a module list can reach the overlay controls.
Up from the top reaches the Steps list, which contains the modules visited
so far. Down from the bottom reaches Actions, where a row gives its action
and key. The Back and Next buttons speak as a Navigation buttons list when
focused. Press **Space** to activate the focused button. **End** or **numpad 9**
advances through Qud's Page Right command. **Home** or **Escape** goes back
through Cancel. The screen provides no on-screen hints for those bindings.

The final build summary speaks in full after the overlay's navigation focus
settles. F4 repeats it while the summary is visible. It reads the enabled
modules in display order, including attributes, the overall build, mutations
and cybernetics where applicable. The summary remains readable while you
focus Back or Next.

### World creation and tutorial

During world creation, each new stage or substep label speaks automatically.
Repeated labels such as “Generating rivers” update the counts without
repeating speech. New progress replaces stale progress in the speech queue.
F4 reads the latest stage, substep progress and totals, and the displayed
quote with its attribution. The quote is reserved for F4. Blazon skips
animation glyphs and blank padding. Speech for this screen ends when world
creation closes.

A tutorial coach mark speaks once per instruction and target. The game can
redraw the same coach mark every frame. Blazon waits two ticker frames so
the instruction can follow the list announcement. A focus move can still
cut it short. F4 can repeat the mark when no higher-priority text is live.
If a step stops highlighting without clearing its mark, the last instruction
remains readable until the next one. The mark retires when the tutorial
clears it or ends.

If a step points at a popup option without giving an instruction, speech
identifies the option, as in “The tutorial points at equip (auto).” The
pointer repeats when the tutorial refuses another command. Coach marks read
the game's current bindings, including Ctrl, Alt, Shift, arrow keys and
mouse-button glyphs. Other pictures are omitted. Punctuation keys are read
by name.

## Popups, conversation and trade

### Popups and text entry

A popup reads its message when it opens. If it has only a title, such as an
item's name or a picker prompt, Blazon reads the title. The map's Escape
popup uses the game's command name “System menu.” The popup's initial
announcement suppresses its duplicate in the message log.

After the prompt, Blazon queues the game's actual selected choice with its
position, such as “get, 2 of 3.” A single choice speaks its label alone.
Moving focus speaks the new choice and can cut the prompt and the opening
choice short. A move speaks even before the first focus poll or between
equally named choices. Qud's bottom-row buttons share the same choice order
after the menu items. F4
repeats the popup body. To hear other choices, move focus to them.

When the popup opens on a text field, the prompt is followed by the current
value and then the keyed Submit and Cancel controls, once. An empty value
speaks as “empty.” Controls use the popup's own assigned keys, including
remapped bindings. A control with no readable binding is omitted. If neither
control has one, you hear the prompt and value. Moving focus to a real
choice speaks it when you first leave the field.

Each focused edit speaks the new value. A quick edit replaces the previous
value and can cut off the controls. F4 reads the prompt, current value and
controls. This applies to the trade and tinkering quantity prompts, Embark
naming and seed entry, and the typed RETIRE confirmation. The game lets the
trade quantity field hold letters and spaces even though it asks for a
number. Blazon reads the field as typed and leaves validation to the game.

### Conversation

The speaker and page text read on entry and whenever the conversation
changes pages. The first choice queues behind the page, with its position
if there are multiple choices. A choice made up entirely of three periods
or a single ellipsis character speaks as “Ellipsis,” including on entry.
Ellipses within sentences are preserved. A line of dashes used as a visual
separator is omitted. A genuinely titleless conversation page would be
silent because the speech map requires a speaker name. Qud normally falls
back to the speaker's display name.

A focus move interrupts the page and any queued opening choice. Choices
and the focused Look, Trade and End buttons speak on movement. F4 repeats
the conversation page. The conversation's own popup does not duplicate its
speech. A nested popup, such as trade, a water ritual or a quest notice,
speaks normally. F4 reads the popup while it is open and returns to the
conversation when it closes. Modern speech uses the final rendered page
and choices, including live additions such as water-ritual reputation.
Classic conversations read the same typed text as their classic renderer.

### Picking up items and trading

Item pickers read the game's prompt, such as “Select a container to fill
from.” On the pickup screen, press Down at the last item or Up at the
first to reach Actions. Each action speaks with its key. The disabled
“navigate” hint is skipped. Left and Right move through Actions, and Space
activates the focused action. Pressing the same vertical direction again
returns you to the item list and announces it again.

A pickup list opening, a row move, an item action popup and a move within
that popup each interrupt current speech. An equally named row, or an
item's name repeated as its action-popup title, still speaks on that
transition. The popup body precedes its queued opening choice.

Trade reads the trader's goods and your items as separate lists. Each
heading says whose items they are and how many drams are available. Item
rows give the price in drams and include the selected count when it is
greater than zero. Category rows say when they are collapsed.

### Campfire ingredients

When you choose ingredients at a campfire, Blazon reads the prompt and the
game's limit, then the focused entry. Ingredient rows give their selected
state and available quantity. The Cook row gives the selected count and
limit. Toggling an ingredient speaks its new state and the count without
repeating the prompt. F4 reads the selected names, the count and the limit.

The limit is two ingredients, or three with Cooking and Gathering: Spicer.
You can select more as in the game. Speech tells you how many to deselect
and explains the refusal if you choose Cook. Blazon retains the same picker
state as the game reopens the ingredient prompt between selections. Popups
after the meal use ordinary popup speech. If the installed method or the
popup cannot be matched, the ingredient picker also uses ordinary popup
speech, which lacks the typed selection and quantity information.

### Cybernetics terminal

A cybernetics terminal reads the page, then the selected action and its
position, then the footer if present. The footer can give credits, license
tier and points used. Moving focus speaks the action you reach. Pressing Up
to the terminal text reads that text again, and moving back down speaks the
first action again. A new page replaces the old one. F4 reads the current
terminal body.

## Character sheet and abilities

When the character sheet opens or you switch tabs, Blazon announces the tab
name and position, as in “Skills, 3 of 8.” A tab announcement can coexist
with its active list. The tabs cover the following information.

- **Equipment and inventory.** The inventory heading gives carried weight,
  capacity and drams. An item gives its name, visible stats and weight.
  A category gives its weight and says when it is collapsed. The category
  has no item count. In either the paperdoll or list view, equipment reads
  each body part, its primary marker if set, and the equipped item or
  default action. Vacant slots say “empty.” Cybernetics mode reads the
  implant.
- **Attributes and Powers.** Primary and secondary attributes, resistances
  and mutations speak with their values and available details.
- **Skills.** Rows read skills and powers, including learned state and
  skill-point cost.
- **Tinkering.** Recipes and modifications speak with their bit costs.
- **Quests.** Each row reads its title and whether it is collapsed, then
  the giver, where the quest was given and the objectives. F4 repeats
  these details.
- **Reputation.** Rows read reputation values and collapsed state.
- **Journal.** The heading follows the filter category as you change it
  with Left and Right. Map notes say whether they are tracked.
- **Message Log.** The sheet's message log is a list. The separate log
  history opened as a book also speaks.

Search and filter inputs, category button bars, maps, statues and the
display-only tinkering bit locker are outside the character-sheet list
coverage. The game prepares an effects list that it never makes active.
Use the Effects command to read active effects through the book reader.

The Abilities screen has a list headed “Abilities.” Its entries read
category expansion, toggle state, cooldown in rounds, disabled reason and
astral-tether state where applicable. F4 reads the selected ability's
description. The hotkey bar remains a controls legend outside the list.

### Available points

On Skills, speech includes the available skill points. On Attributes and
Powers, it includes attribute points and, when Qud enables the mutations
panel, mutation points using the game's own term. For a True Kin without
mutations, Blazon reads the attribute points alone. Whether the Mutation
Points label itself is inside the hidden panel is unconfirmed. F11 includes
the Buy Mutation binding when the tab offers it.

The balance follows the list announcement and precedes the row description.
It speaks after a change, such as buying a skill or power, raising an
attribute, increasing a mutation's rank or buying a mutation. Returning
from a confirmation popup presents the tab again, so cancelling or being
refused can repeat an unchanged balance. Moving the cursor, rebuilding
unchanged rows or switching lists within the same tab leaves it quiet.
F10 repeats the balance after the vitals. F4 reads a row description if one
is live and otherwise can read the balance.

### Quest origins and objectives

Quest origins identify the giver and the place the quest was received,
with a missing value read as “unknown.” The place is where the Quests
tab puts its map pin. For a known destination, use Journal location tracking.

Blazon groups open, completed and failed objectives in display order.
It keeps the game's optional markers and level-bonus lines. When the game
hides a completed step's text, Blazon still reads the step's name. If a step
failed, the objective groups each include a count, including zero counts.
A collapsed quest reads its origin alone. Blazon does this whether or not
the collapsed row visibly shows the giver line, which depends on the
game's prefab and is unconfirmed.

## Reading the map

### Look and targeting

Hover text and keyboard Look details read on demand. F4 speaks the name,
health condition, attitude, relative difficulty and long description, in
that order. Blazon omits fields the game leaves empty. Health is the
game's readout, usually a condition such as Perfect or Wounded. If the
player's scanning exposes HP, armor and dodge, those values can appear.
The modern inventory action **Look** reads the same summary automatically
on entry and on F4. It keeps Qud's dismiss button, which may use the current
Accept binding or say “Continue,” and the optional Recall Story control.

In keyboard Look and the PickTarget view used by abilities such as Freezing
Ray, thrown weapons and the target command, the moving cursor also speaks
the cell and its bearing from the player. For example, “snapjaw scavenger,
2 north, 3 east,” “clear, 1 north,” or “Yyukat, here.” Blazon waits for the initial
buffer position to settle for ten frames before speaking it. A changed
position speaks at once. Look uses the tooltip when the game produces one,
including when paging through objects in a cell. Unremarkable floor is
described as “clear.” The target picker does not produce a tooltip. F4
reads the full tooltip if available or repeats the cursor description.

Comparison tooltips can replace the current Look text. When a hover tooltip
vanishes on an otherwise unchanged screen, its last text remains readable
until replaced. Leaving Look or targeting retires the cursor and its Look
text. Opening a popup or a conversation also clears earlier Look and cursor
text so F4 can reach the new window.

### Orientation and underfoot

F7 starts with the eight adjacent squares, clockwise from northwest. Each
further press scans the next ring outward, up to ring six. At the bound
another press announces the limit. **Shift+F7** moves one ring inward,
with ring one as the minimum. Moving to another square or zone clears the
scan and resets it. F7 works from the map and targeting. In keyboard Look,
use the cursor announcements.

The scan reports darkness, zone edges, visible blockers and notable visible
objects. It skips clear squares and groups consecutive matching terrain,
edge or visibility reports, including across the start of the ring. Two
objects or creatures with the same name still get separate entries. A
uniform ring can say “all clear” or “all not visible.” The scan follows
Qud's pass-by filter, which usually skips floors and walkways. Pools or
other clutter that the game leaves in the filter can still be named.

After a successful step, Blazon says the names of notable objects underfoot
and omits the duplicate “You pass by” message. The announcement queues
behind game messages and a newer underfoot description can replace it.
An empty square, or a change or loss of the player body, clears the old
underfoot description. The message log reports blocked moves.

### Turn messages and review

Blazon groups the game log by player action. Your result, effect ticks and
monster replies make one utterance even if they span several frames. The
end of the action is when control returns to the player. If the game stops
after a lethal reply, the last action still speaks and remains in review.
A new turn batch can replace the previous one in the queue or while it is
speaking, independently of coach marks, popups and underfoot speech.

On the map, **F12** enters review and reads the latest of the last 50
batches. Use **Up** for an older batch, **Down** for a newer batch, **Left**
for the latest and **Right** to repeat the current batch. An older batch
includes its position, the latest reads without a position and an empty
log says “No messages yet.” A loaded or new game starts a fresh review log.
Away from the map, F12 reads the latest batch once without entering review.

While reviewing, the mod intercepts keys, pushed commands and mouse input
before they reach the game queue. A popup or another screen ends review.
Rest or auto-explore that was already running can continue during review.
Exit review with **F12** or **Escape** before using the game's usual controls
to stop it.

### Conditions and coatings

Blazon polls the map's current conditions every ten frames. It announces
visible effects gained or lost, such as “Wet” or “no longer Bleeding,”
and changes in hunger and thirst. These updates queue in their own
category, so a turn batch or step announcement leaves them in place.
An interrupting popup or F3 can still cut them short.

Liquid coverings, stains and wading form a separate update. Each one gives
the whole current coating state. A change replaces earlier coating speech
without affecting other categories. When the last coating clears, speech
says “No liquid coatings; not wading.” If one poll finds both a condition
and a coating change, it emits the condition first.

### Vitals and controls

**F10** reads current and maximum HP, level and XP, hunger and thirst,
temperature, carried weight and capacity, drams, quickness, move speed,
armor, dodge, mental armor, location and stratum, time and date. The
values follow the game's status bar, including its display convention for
move speed and its combat calculations for dodge and mental armor. On
Skills or Attributes and Powers, the available points follow the vitals.

**F11** reads the active controls, including hints that cannot take focus.
It also reads visible hotkey bars on the main menu, Saved games,
the character sheet, Options, Control Mapping, books, item pickers and
trade. On the map, if there is no other legend, it reads the ability
hotbar. Bound slots on the current page are numbered, followed by
unnumbered abilities from the other pages. Toggles give their state
and cooldowns are given in rounds. A screen without hints says so.
F10 and F11 interrupt current speech and are separate from F4.

## Books and rereading

The book reader covers in-world books, cookbooks, village histories, active
effects and message-log history. It reads the title, page position and
text as each page opens. A single-page book omits the page position. Blazon
keeps paragraph breaks and uses a 60-column heuristic to rejoin the game's
77-column wraps. A new page interrupts the old one. F4 repeats the open
page, and closing the book clears it.

F4 reads the first available match. A book page takes priority, followed
by the cooking selection and a popup text field. A Look tooltip comes
before the cursor summary. The inventory Look popup and ordinary popups
come before the conversation underneath, followed by any terminal page.
In lists, quest details or an entry description come before a tutorial
coach mark, which comes before the sheet's balance, the build summary and
the focused list label. F4 can read the list's opening selection before
you move focus. Underfoot and world progress have their own fallback
readouts. The turn log has its own F12 command.

An F4 reading can continue while Blazon evaluates new game events. A
queued coach mark can wait behind it. A popup or list that interrupts
speech can cut it short when it opens. F3 stops the reading without
waiting for it to finish.

For examples of checks you can run in your own game, see the [testing and
diagnostics guide](tools/qud/README.md#check-your-installation).
