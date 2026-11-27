#!/usr/bin/env bash
# Install the Blazon mods for Caves of Qud: symlink both mod directories into
# the game's Mods directory and, only while the game is down, pre-approve
# scripting mods (OptionAllowCSMods=Yes, backed up first). The game reads that
# option from config_dir/Local/PlayerOptions.json - XRL.UI.Options builds its
# NameValueBag at DataManager.LocalPath("PlayerOptions.json"), and
# XRLCore.LocalPath is SavePath/Local (Options.cs:1499, XRLCore.cs:480) - so
# that is the file written here, not config_dir/PlayerOptions.json. Paths come
# from repos/qud/PATHS; approval in this build is a single global option, not
# per-mod (ModInfo.IsApproved always true, ModManager only checks
# Options.AllowCSMods).
#
#   tools/qud/install-mod.sh            # install (approve only if game is down)
#   tools/qud/install-mod.sh uninstall  # remove the symlinks, leave options alone
#
# BLAZON_QUD_PATHS overrides the PATHS file location so the regression test
# can drive the real script against a throwaway tree.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
PATHS_FILE="${BLAZON_QUD_PATHS:-$REPO/repos/qud/PATHS}"

[ -f "$PATHS_FILE" ] || { echo "no PATHS file at $PATHS_FILE" >&2; exit 1; }
MODS_DIR="$(sed -n 's/^mods_dir=//p' "$PATHS_FILE")"
CONFIG_DIR="$(sed -n 's/^config_dir=//p' "$PATHS_FILE")"
[ -n "$MODS_DIR" ] || { echo "PATHS has no mods_dir" >&2; exit 1; }
[ -n "$CONFIG_DIR" ] || { echo "PATHS has no config_dir" >&2; exit 1; }

game_running() {
    # The Unity player binary is CoQ; match the process name exactly.
    pgrep -x CoQ >/dev/null 2>&1 || pgrep -x "CoQ.x86_64" >/dev/null 2>&1
}

if [ "${1:-install}" = uninstall ]; then
    rm -fv "$MODS_DIR/blazon" "$MODS_DIR/blazon-contrast"
    exit 0
fi

mkdir -p "$MODS_DIR"
ln -sfn "$HERE/mod/blazon" "$MODS_DIR/blazon"
ln -sfn "$HERE/mod/blazon-contrast" "$MODS_DIR/blazon-contrast"
echo "linked: $MODS_DIR/blazon -> $HERE/mod/blazon"
echo "linked: $MODS_DIR/blazon-contrast -> $HERE/mod/blazon-contrast"

OPTIONS="$CONFIG_DIR/Local/PlayerOptions.json"
if game_running; then
    echo "Caves of Qud is running; not touching $OPTIONS." >&2
    echo "Quit the game and rerun, or approve scripting mods in the mod manager." >&2
    exit 1
fi

# PlayerOptions.json is a flat {name: value} object (XRL.UI.NameValueBag);
# the game reads OptionAllowCSMods before compiling scripting mods.
python3 - "$OPTIONS" <<'EOF'
import json, shutil, sys
from datetime import datetime, timezone
from pathlib import Path

path = Path(sys.argv[1])
options = {}
if path.exists():
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    backup = path.with_name(f"PlayerOptions.json.blazon-backup-{stamp}")
    shutil.copy2(path, backup)
    print(f"backed up: {backup}")
    options = json.loads(path.read_text())
if options.get("OptionAllowCSMods") == "Yes":
    print("OptionAllowCSMods already Yes")
else:
    options["OptionAllowCSMods"] = "Yes"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(options, indent=4))
    print("OptionAllowCSMods set to Yes")
EOF
