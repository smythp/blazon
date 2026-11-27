#!/usr/bin/env bash
# Run OpenEnroth (MM7) from the pinned Docker image on X11, with PulseAudio
# and hardware OpenGL.
#
#   tools/openenroth/run.sh            # start (or restart) the game
#   tools/openenroth/run.sh stop       # stop it
#   tools/openenroth/run.sh logs       # follow the engine log
#
# Three things that are not obvious and each cost a crash or silence:
#   --ipc=host        llvmpipe and the X client use MIT-SHM; a private IPC
#                     namespace makes every ShmPutImage fail with BadShmSeg and
#                     the engine segfaults in teardown.
#   HOME=/root        libpulse reads the auth cookie from $HOME/.config/pulse,
#                     ignoring PULSE_COOKIE; the image's HOME is elsewhere.
#   xhost SI:localuser:root
#                     the container runs as root; grant that local user access
#                     to the X server, scoped to this host only.
set -euo pipefail

IMAGE="${OPENENROTH_IMAGE:-blazon-openenroth:5bbced0-desktop}"
NAME="${OPENENROTH_CONTAINER:-blazon-mm7}"
# Set OPENENROTH_BIN to run a binary built on another machine. Its shared
# library dependencies must be compatible with the image's glibc 2.43.
PULSE_SOCKET="${PULSE_SOCKET:-${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pulse/native}"
PULSE_COOKIE_FILE="${PULSE_COOKIE_FILE:-$HOME/.config/pulse/cookie}"
CONTAINER_PULSE_SOCKET=/blazon-pulse/native
# Blazon: the engine's bridge sends datagrams to $BLAZON_SOCKET inside the
# container; the runtime binds the same socket file on the host. The whole
# directory is mounted so a socket created after launch is still visible.
#   host:      python3 -m blazon.runtime /tmp/blazon/mm7.sock /tmp/blazon-speaker.sock ...
#   container: BLAZON_SOCKET=/blazon/mm7.sock
BLAZON_SOCKET_DIR="${BLAZON_SOCKET_DIR:-/tmp/blazon}"
BLAZON_SOCKET_NAME="${BLAZON_SOCKET_NAME:-mm7.sock}"
# The game's default arrow is the X server cursor, not an engine sprite, so
# its size comes from the container's cursor theme. Mount the host themes
# read-only and ask for a large one.
# Adwaita stops at 96 px, so a theme scaled from its arrow (Blazon-Big: 96,
# 120, 144, 192, 288 and 384 px) is mounted on its own
# XCURSOR_PATH. CURSOR_THEME=Adwaita CURSOR_SIZE=64 gets the stock arrow back.
# The desktop image must carry libxcursor1 or every setting here is ignored.
CURSOR_THEME="${CURSOR_THEME:-Blazon-Big}"
CURSOR_SIZE="${CURSOR_SIZE:-120}"

case "${1:-start}" in
  stop)
    docker rm -f "$NAME" >/dev/null 2>&1 && echo "stopped $NAME" || echo "$NAME not running"
    exit 0 ;;
  logs)
    exec docker logs -f "$NAME" ;;
  start)
    script_path=$(realpath -- "${BASH_SOURCE[0]}")
    settings=$(python3 "$(dirname -- "$script_path")/mm7_config.py")
    eval "$settings" ;;
  --configured) ;; # mm7 already exported the paths, including the selected binary.
  *) echo "usage: $0 [start|stop|logs]" >&2; exit 2 ;;
esac

USER_DIR="$OPENENROTH_USER_DIR"

[ -d "$MM7_DATA/DATA" ] || { echo "no MM7 data at $MM7_DATA (expected DATA/*.LOD)" >&2; exit 1; }
[ -S "$PULSE_SOCKET" ] || { echo "no PulseAudio socket at $PULSE_SOCKET" >&2; exit 1; }
[ -r "$PULSE_COOKIE_FILE" ] || { echo "no pulse cookie at $PULSE_COOKIE_FILE" >&2; exit 1; }
[ -n "${DISPLAY:-}" ] || { echo "DISPLAY is not set; this script targets the X11 desktop" >&2; exit 1; }

mkdir -p "$USER_DIR" "$BLAZON_SOCKET_DIR"
if [ ! -f "$USER_DIR/openenroth.ini" ]; then
  # Without a config a distribution build defaults to borderless fullscreen.
  cat > "$USER_DIR/openenroth.ini" <<'EOF'
[window]
mode = windowed
width = 1280
height = 960

[debug]
no_logo = true
no_intro = true
EOF
fi

xhost +SI:localuser:root >/dev/null

BIN_ARGS=()
CMD_ARGS=()
if [ -n "$OPENENROTH_BIN" ]; then
  [ -x "$OPENENROTH_BIN" ] || { echo "OPENENROTH_BIN is not an executable file: $OPENENROTH_BIN" >&2; exit 1; }
  BIN_ARGS=(-v "$(readlink -f "$OPENENROTH_BIN"):/opt/blazon/OpenEnroth:ro")
  CMD_ARGS=(/opt/blazon/OpenEnroth --data-path /mm7 --user-path /var/lib/openenroth/.openenroth --log-level info)
fi

docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" \
  --ipc=host \
  -e DISPLAY="$DISPLAY" \
  -e HOME=/root \
  -e BLAZON_SOCKET="/blazon/$BLAZON_SOCKET_NAME" \
  -v "$BLAZON_SOCKET_DIR:/blazon" \
  -e XCURSOR_THEME="$CURSOR_THEME" \
  -e XCURSOR_SIZE="$CURSOR_SIZE" \
  -e XCURSOR_PATH="/blazon-cursors:/usr/share/icons" \
  -v "$CURSOR_THEME_DIR:/blazon-cursors:ro" \
  -v /usr/share/icons:/usr/share/icons:ro \
  --device /dev/dri \
  -v /tmp/.X11-unix:/tmp/.X11-unix \
  -e PULSE_SERVER="unix:$CONTAINER_PULSE_SOCKET" \
  -v "$PULSE_SOCKET:$CONTAINER_PULSE_SOCKET" \
  -v "$PULSE_COOKIE_FILE:/root/.config/pulse/cookie:ro" \
  -v "$MM7_DATA:/mm7:ro" \
  -v "$USER_DIR:/var/lib/openenroth/.openenroth" \
  "${BIN_ARGS[@]}" \
  "$IMAGE" "${CMD_ARGS[@]}" >/dev/null

sleep 3
if [ "$(docker inspect -f '{{.State.Running}}' "$NAME")" != "true" ]; then
  echo "$NAME exited early; last log lines:" >&2
  docker logs "$NAME" 2>&1 | tail -20 >&2
  exit 1
fi
echo "$NAME running: image $IMAGE, data $MM7_DATA (ro), saves+config $USER_DIR"
docker logs "$NAME" 2>&1 | grep -E "OpenGL version string|OpenAL: device found" || true
