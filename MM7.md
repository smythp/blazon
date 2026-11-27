# Might and Magic VII with Blazon

Blazon reads parts of Might and Magic VII aloud through a fork of
OpenEnroth. To play on Linux, you need your own copy of MM7, an instrumented
OpenEnroth binary, and the Blazon checkout. If you already have the
instrumented binary, skip to [Set up the launcher](#set-up-the-launcher).

## Build the OpenEnroth fork

The speech bridge is on the `blazon-pointer` branch of the
[Blazon OpenEnroth fork](https://github.com/smythp/blazon-openenroth/tree/blazon-pointer).
The upstream base commit for the exported patch series is in
[patches/openenroth/BASE](patches/openenroth/BASE).

Install Git, CMake 3.27 or later, Ninja, and a supported C++ compiler such as
GCC 15 or later. OpenEnroth resolves its prebuilt dependencies during CMake
configuration. Use the standard OpenEnroth build with the Ninja generator.
Run these commands from a directory outside the Blazon checkout.
[OpenEnroth build guide at the upstream base](https://github.com/OpenEnroth/OpenEnroth/blob/8673e3e7be932129ff113a3907dbd5667c6a05e9/HACKING.md)

```sh
git clone --branch blazon-pointer --recurse-submodules https://github.com/smythp/blazon-openenroth.git
cd blazon-openenroth
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo \
  -DOE_BUILD_TESTS=OFF -DOE_BUILD_TOOLS=OFF \
  -DOE_CHECK_STYLE=OFF -DOE_CHECK_LUA_STYLE=OFF
ninja -C build OpenEnroth
```

The binary is `build/src/Bin/OpenEnroth/OpenEnroth`. Use its absolute path
for `OPENENROTH_BIN`. When you run it through the launcher, its shared
library requirements must be compatible with the Docker image, which
uses glibc 2.43.

## Set up the launcher

The launcher uses Python 3.11 or later and Docker. Run it from an X11
desktop with `xhost`, access to `/dev/dri` for OpenGL, and a
PulseAudio-compatible socket and authentication cookie for game audio.
The `mm7` wrapper also uses Git and `ss` from iproute2. It starts Blazon
speech with the `espeak` backend, which uses espeak-ng or espeak.

Extract or install your copy of MM7. Set `MM7_DATA` to the directory
containing `ANIMS`, `DATA`, `MUSIC` and `SOUNDS`. The launcher checks
for the `DATA` directory, which holds the game's LOD files.
[OpenEnroth game data instructions](https://github.com/OpenEnroth/OpenEnroth#getting-the-game-data)

From the Blazon checkout, build the two images if you do not already
have the desktop image. The second image uses the first and adds the
desktop libraries for audio and X11.

```sh
docker build -t blazon-openenroth:5bbced0 tools/openenroth
docker build -t blazon-openenroth:5bbced0-desktop \
  -f tools/openenroth/Dockerfile.desktop tools/openenroth
```

Put the four paths in `blazon/mm7.env` under `$XDG_CONFIG_HOME`, or
under `$HOME/.config` when `XDG_CONFIG_HOME` is unset or empty. Replace
the example paths with absolute paths on your system.

```ini
MM7_DATA="/path/to/installed/MM7"
OPENENROTH_BIN="/path/to/blazon-openenroth/build/src/Bin/OpenEnroth/OpenEnroth"
OPENENROTH_USER_DIR="/path/to/mm7-saves-and-settings"
CURSOR_THEME_DIR="/path/to/mm7-cursor-themes"
```

Use one `NAME=value` assignment per line. Quote paths containing spaces.
The file allows comments starting with `#` outside quotes. Write out the
full paths because the file does not expand `~` or `$HOME`. An exported
environment variable takes precedence over the file, even when its value
is empty.

`OPENENROTH_USER_DIR` holds saves and `openenroth.ini`. The launcher
creates the directory and writes a starter configuration if the file
is missing. `CURSOR_THEME_DIR` is the parent directory of the cursor
theme. To generate the default `Blazon-Big` theme from the installed
Adwaita arrow, run this from the Blazon checkout:

```sh
tools/openenroth/make-cursor-theme.py
```

If `OPENENROTH_BIN` names an existing executable file, the launcher uses
that path as written, including bracket characters. It also accepts a glob such as
`/path/to/builds/OpenEnroth-blazon-pointer-*`. Quote the pattern if
you set it in the shell so the launcher receives it intact. The launcher
selects the executable regular file with the latest modification time,
using the last matching path in lexicographic order to break ties. It
reports a configuration error if no executable file matches.

## Start and stop the game

Run `tools/openenroth/mm7` from the Blazon checkout. It requires all four
paths and starts Speaker and the runtime if needed, then starts the game.
Use the same command with a subcommand to manage the session.

- `tools/openenroth/mm7 stop` stops the game.
- `tools/openenroth/mm7 stop all` also stops the runtime and Speaker.
- `tools/openenroth/mm7 status` shows which processes are running.
- `tools/openenroth/mm7 logs` follows the engine log.

Speaker and runtime logs go under `$XDG_STATE_HOME/blazon`, defaulting
to `$HOME/.local/state/blazon`.

For a manual start, run each command in its own terminal from the Blazon
checkout, in this order. The example uses espeak. See
[Speaker setup](PHASE1.md#run-it) for Speech Dispatcher and backend options.

```sh
python3 -m blazon.speaker /tmp/blazon-speaker.sock --backend espeak
```

```sh
mkdir -p /tmp/blazon
python3 -m blazon.runtime /tmp/blazon/mm7.sock /tmp/blazon-speaker.sock \
  --target openenroth-mm7 --game mm7 --build-id blazon/0.0.1+mm7-local
```

```sh
tools/openenroth/run.sh
```

The build ID labels the runtime's records. To run only the game with the
image's bundled upstream engine, leave `OPENENROTH_BIN` unset in both
places and use `run.sh` directly. You still need the game data, user and
cursor directories. The bundled engine has no Blazon bridge.

The script mounts `/tmp/blazon` into the container so the engine can
reach the runtime. It uses host IPC for X11 shared memory, sets the
container's home to `/root` for the PulseAudio cookie and grants the
local root user X11 access through `xhost`. If your audio socket or cookie
is in a different location from the launcher's defaults, set
`PULSE_SOCKET` or `PULSE_COOKIE_FILE` in the environment.
The engine can reconnect if you start or restart the runtime while the
game is already running.
[Desktop launcher](tools/openenroth/run.sh)

## What Blazon reads

- Text under the pointer, right-click popups and status messages such
  as “Game Saved.”
- NPC dialogue and the focused option, including the Close option on
  dialogue messages. Blazon also reads the one-line message window.
- Business screens such as taverns, temples, banks, shops, guilds and
  training halls, including the focused option. On shop and guild ware
  screens, hover to hear the item under the pointer or press F4 to hear
  the list. The read includes prices when they apply.
- Party creation reads the active slot on entry, elements as you hover
  or move keyboard focus, and changes as you make them. F4 reads the
  full active character.
- Party portraits read the name, current and maximum hit points and
  spell points, and any condition other than normal. You hear this on
  hover or selection, and you can repeat it with F4 while hovering.
- The character record announces the character and tab, reads focused
  entries and equipment under the pointer, including items in the
  ring overlay. F4 reads the current Stats, Skills, Inventory or Awards tab.
- Open the quest log with Q by default. Blazon announces the title,
  quest count and page, then reads the quests on that page. It reads
  the new page when you turn to it and repeats the current page on F4.

## Keys and display settings

- F1 captures the current state, recent raw draws and a screenshot when
  available, then flags the bundle for map or Source authoring.
- F3 stops speech.
- F4 reads the current target, usually the text under the pointer.
- F6 marks the moment in the journal and raw observation stream.
- F8 switches between the inset 3D view and a view that fills the game
  window. The expanded view hides the side panel, portraits, minimap,
  food and gold counters and status bar art during gameplay. Picking
  uses the expanded view and hover and event speech continue. Hidden
  portrait and hireling spell targets are disabled while the view is
  expanded. The engine saves the `fullscreen_view` setting across restarts.
  The key binding is `toggle_fullscreen_view`.
- F10 toggles mouse look. With mouse look on, the engine picks at the
  crosshair, so you can use F4 to read what you are looking at.

Edit `openenroth.ini` in `OPENENROTH_USER_DIR` while the game is
stopped. OpenEnroth writes the file on exit, including changes made with
F10 or the F11 window mode key. You can remap game actions under
`[keybindings]`. Turn keys strafe when mouse look is on. The keyboard can
also trigger keys assigned to an action under `[gamepad]`, which lets
you assign a second key to the same action.

With mouse look on, left click acts at the crosshair. Shift plus left
click casts the quick spell there. Hold right click to read a popup.
OpenEnroth has no mouse-button remapping. The ImGui debug overlay takes
keyboard input while it is open, so unbind its console key if you open it
by accident. [OpenEnroth mouse-button mapping issue](https://github.com/OpenEnroth/OpenEnroth/issues/2411)

For faster strafing while running, set `run_strafe = true` under
`[gameplay]`. Normally strafe speed is three quarters of walking speed
outdoors and half indoors, even when running. The option doubles
those speeds while running, to 1.5 times walking speed outdoors and
walking speed indoors. It also applies when strafing with mouse look.

On the main menu and party creation screens, the X server draws the
pointer. The launcher requests `CURSOR_SIZE=120` with `CURSOR_THEME=Blazon-Big`
by default. Set either variable in the environment to change it. If
the pointer stays at the small core cursor size, check that your image
has `libxcursor1` and rebuild the desktop image if needed. During
gameplay, the engine draws its own pointer. Set `cursor_scale` from 1
to 8 under `[graphics]` in `openenroth.ini`.

## Known limits

Hovering or moving focus can interrupt a long house or dialogue read
on the same screen. A click in a business screen can produce a status
event and reset menu focus at the same time. The focus announcement can
interrupt the event. F4 can answer “Nothing to read here yet” if the
hover target clears just before you press it.

The engine sends a heartbeat with the current screen every five seconds
by default. The heartbeat runs in SDL's render loop, which can pause
when the window is hidden. A missing heartbeat can therefore mean the
game window is hidden or the game has stopped.

## How the bridge works

The engine's Source lives in `src/GUI/UI/UIBlazon.*` with hooks in
individual windows and input handlers. It sends facts from game state,
normalized key events and raw drawn text over a Unix datagram socket.
The bridge can replay live UI state so a restarted runtime can answer
for a screen that is already open. When the runtime connects to an
existing Speaker, it uses Speaker's cancellation cutoff so deliberate
reads still work after a runtime restart.

Blazon uses the same runtime, Reader, Speaker and observation code as
[World of Xeen](PHASE1.md). The 22 maps under
[`blazon/maps/mm7/`](blazon/maps/mm7/) tell the runtime how to use the
engine's observations for speech. The earliest scopes receive strings
composed by the engine. Party creation introduced typed identities from
game state and localization tables. The quest book identifies quests by
quest bit, and its emitter lives in the shared book code so history and
autonotes can use the same approach when they gain coverage.
[Blazon architecture](ARCHITECTURE.md)

## Contributing to the fork

The [patch series](patches/openenroth/README.md) records the engine
changes in the Blazon repository. Regenerate it when the downstream
branch changes.

Engine forks use the repository name `blazon-<engine>`. Keep the speech
bridge on a long-lived downstream branch. Send bug fixes and other
changes intended for upstream as separate commits from a branch cut
from upstream master. When upstream takes the fix, rebasing the Blazon
branch on upstream can drop the duplicated commit.
