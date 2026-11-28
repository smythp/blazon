#!/usr/bin/env bash
# qud: launch Caves of Qud through Blazon (mirrors tools/openenroth/mm7).
#   tools/qud/run.sh           start the game (and the speaker and runtime if down)
#   tools/qud/run.sh stop      stop the game only
#   tools/qud/run.sh stop all  stop the game and the qud runtime; the shared
#                              speaker only when no other blazon.runtime uses it
#   tools/qud/run.sh status    show what is running
#   tools/qud/run.sh logs      follow the game's Player.log
#
# The game is launched directly from the Steam install directory with
# BLAZON_SOCKET exported. Alternative: launch from the Steam client instead
# by setting the game's Launch Options to
#     BLAZON_SOCKET=/tmp/blazon/qud.sock %command%
# and running only the speaker and runtime here (tools/qud/run.sh with the
# game already up is fine: the mod addresses the socket per datagram, so a
# runtime started before or after the game both work, and blazon's resync
# recovers state on input).
#
# Process identity: a blazon.runtime is matched by its module AND its socket
# argument, never by module alone - the MM7 launcher runs its own
# `python3 -m blazon.runtime` against a different socket, and matching by
# module alone made status report it as the qud runtime and `stop all` kill
# it. The speaker socket is shared across games on purpose; `stop all`
# leaves the speaker up while any other blazon.runtime is still running.
set -euo pipefail

# The runtime and its maps come from the checkout this launcher lives in
# (tools/qud/run.sh -> repo root), so a worktree's launcher runs that
# worktree's runtime beside the mod install-mod.sh symlinked from it.
# BLAZON_REPO overrides.
BLAZON=${BLAZON_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}
SPEAKER_SOCK=/tmp/blazon-speaker.sock
RUNTIME_SOCK=/tmp/blazon/qud.sock
GAME_DIR=${QUD_DIR:-$HOME/.steam/steam/steamapps/common/Caves of Qud}
GAME_BIN="$GAME_DIR/CoQ.x86_64"
LOGDIR=${XDG_STATE_HOME:-$HOME/.local/state}/blazon
PLAYER_LOG="$HOME/.config/unity3d/Freehold Games/CavesOfQud/Player.log"
LOCKFILE=${QUD_RUN_LOCKFILE:-/tmp/blazon/qud-run.lock}
mkdir -p "$LOGDIR" /tmp/blazon

# Match `ps -eo pid,args` lines on stdin: a python module invocation
# ("-m $1") whose later arguments include the socket $2 ("" accepts any).
# Field-exact on "-m" and the module so the matcher can never match its own
# awk process (whose args carry the module name only inside "m=..." fields).
match_procs() {
  awk -v m="$1" -v s="$2" '{
    for (i = 2; i < NF; i++)
      if ($i == "-m" && $(i + 1) == m) {
        if (s == "") { print $1; break }
        for (j = i + 2; j <= NF; j++)
          if ($j == s) { print $1; break }
        break
      }
  }'
}

# Every runtime except the one serving this Qud socket. This decides whether
# the shared speaker must remain up after all Qud runtimes are stopped; it
# does not depend on killed processes disappearing from ps immediately.
match_procs_without_socket() {
  awk -v m="$1" -v s="$2" '{
    for (i = 2; i < NF; i++)
      if ($i == "-m" && $(i + 1) == m) {
        uses_socket = 0
        for (j = i + 2; j <= NF; j++)
          if ($j == s) { uses_socket = 1; break }
        if (!uses_socket) print $1
        break
      }
  }'
}

# A socket path is live only when the file still exists AND a listener is
# bound to it. `ss -xl` keeps reporting a listener whose path was unlinked
# (a speaker orphaned by rm -f or another launcher's cleanup), and trusting it
# alone declared the speaker healthy while the runtime died on ENOENT.
listening() {
  [ -S "$1" ] || return 1
  ss -xl 2>/dev/null | awk -v p="$1" '
    { for (i = 1; i <= NF; i++) if ($i == p) found = 1 }
    END { exit !found }'
}
pids_of() { ps -eo pid,args | match_procs "$1" "${2:-}"; }
game_pids() { pgrep -x CoQ.x86_64 || true; }

lock_mutation() {
  exec 9>"$LOCKFILE"
  flock 9
}

# The launcher itself owns descriptor 9.  Every long-lived child must close it
# before setsid forks; otherwise the detached process keeps the flock after
# this script exits and every later start/stop waits forever.
launch_detached() {
  local directory="$1" logfile="$2"
  shift 2
  (
    exec 9>&-
    cd "$directory"
    setsid -f nohup "$@" > "$logfile" 2>&1 < /dev/null
  )
}

join_pids() { echo "$1" | tr '\n' ' ' | sed 's/ $//'; }

kill_all() {
  local lines="$1" pid
  local -a pids=()
  while IFS= read -r pid; do
    [ -n "$pid" ] && pids+=("$pid")
  done <<< "$lines"
  [ "${#pids[@]}" -eq 0 ] || kill -s "$2" "${pids[@]}"
}

# Pids from the list $1 that the lister command "${@:2}" still reports. Only
# these are signalled again, so a pid reused by another program is left alone.
survivors() {
  local before="$1"; shift
  "$@" | grep -Fx -f <(echo "$before") || true
}

# Delivering SIGTERM is not exit: a hung game stayed up while stop reported
# it stopped. Wait up to 5 s for the pids $2 to leave the listing "${@:3}",
# SIGKILL any still listed, wait 2 s more, and report stopped only once none
# remain. Otherwise name the survivors and fail.
stop_procs() {
  local label="$1" first="$2" left="$2" phase tries forced=""
  shift 2
  for phase in TERM:50 KILL:20; do
    tries=${phase#*:}
    kill_all "$left" "${phase%:*}" || true
    while left=$(survivors "$first" "$@"); [ -n "$left" ] && [ "$tries" -gt 0 ]; do
      tries=$((tries - 1)); sleep 0.1
    done
    [ -n "$left" ] || { echo "stopped $label ($(join_pids "$first"))$forced"; return 0; }
    forced=" with SIGKILL after 5 s"
  done
  echo "$label still running after SIGKILL ($(join_pids "$left"))" >&2
  return 1
}

describe_pids() {
  local pid_lines="$1" count joined
  if [ -z "$pid_lines" ]; then
    echo down
    return
  fi
  count=$(echo "$pid_lines" | awk 'NF { n++ } END { print n + 0 }')
  joined=$(echo "$pid_lines" | tr '\n' ' ' | sed 's/ $//')
  if [ "$count" -gt 1 ]; then
    echo "duplicate ($joined)"
  else
    echo "$joined"
  fi
}

status() {
  local sp rt gp
  sp=$(pids_of blazon.speaker "$SPEAKER_SOCK" || true)
  rt=$(pids_of blazon.runtime "$RUNTIME_SOCK" || true)
  gp=$(game_pids)
  echo "speaker: $(describe_pids "$sp")"
  echo "runtime: $(describe_pids "$rt")"
  echo "game: $(describe_pids "$gp")"
}

ensure_speaker() {
  local pids
  pids=$(pids_of blazon.speaker "$SPEAKER_SOCK" || true)
  if [ -n "$pids" ]; then
    if listening "$SPEAKER_SOCK"; then return; fi
    echo "speaker process exists but $SPEAKER_SOCK is not listening; refusing to start a duplicate (pids $(join_pids "$pids"))" >&2
    return 1
  fi
  rm -f "$SPEAKER_SOCK"
  launch_detached "$BLAZON" "$LOGDIR/speaker.log" \
    python3 -m blazon.speaker "$SPEAKER_SOCK" --backend espeak
  echo "speaker started"
}

ensure_runtime() {
  local pids
  pids=$(pids_of blazon.runtime "$RUNTIME_SOCK" || true)
  if [ -n "$pids" ]; then
    if listening "$RUNTIME_SOCK"; then return; fi
    echo "Qud runtime process exists but $RUNTIME_SOCK is not listening; refusing to start a duplicate (pids $(join_pids "$pids"))" >&2
    return 1
  fi
  rm -f "$RUNTIME_SOCK"
  local sha; sha=$(git -C "$BLAZON" rev-parse --short HEAD)
  launch_detached "$BLAZON" "$LOGDIR/runtime.log" \
    python3 -m blazon.runtime "$RUNTIME_SOCK" "$SPEAKER_SOCK" \
      --target qud-mod --game qud --build-id "blazon/0.0.1+$sha"
  echo "runtime started on $sha"
}

case "${1:-start}" in
  start)
    lock_mutation
    [ -x "$GAME_BIN" ] || { echo "no game binary at $GAME_BIN (set QUD_DIR)" >&2; exit 1; }
    ensure_speaker; sleep 1; ensure_runtime; sleep 1
    gp=$(game_pids)
    if [ -n "$gp" ]; then
      echo "game already running (pids $(join_pids "$gp")); BLAZON_SOCKET cannot be injected after launch" >&2
      exit 1
    fi
    echo "starting Caves of Qud with BLAZON_SOCKET=$RUNTIME_SOCK"
    launch_detached "$GAME_DIR" "$LOGDIR/qud-game.log" \
      env BLAZON_SOCKET="$RUNTIME_SOCK" "$GAME_BIN"
    sleep 3
    status ;;
  stop)
    lock_mutation
    failed=0
    gp=$(game_pids)
    if [ -n "$gp" ]; then
      stop_procs game "$gp" game_pids || failed=1
    else
      echo "game not running"
    fi
    if [ "${2:-}" = all ]; then
      rt=$(pids_of blazon.runtime "$RUNTIME_SOCK" || true)
      if [ -n "$rt" ]; then
        stop_procs blazon.runtime "$rt" pids_of blazon.runtime "$RUNTIME_SOCK" || failed=1
      fi
      rm -f "$RUNTIME_SOCK"
      others=$(ps -eo pid,args | match_procs_without_socket blazon.runtime "$RUNTIME_SOCK" || true)
      if [ -n "$others" ]; then
        echo "leaving shared speaker up; other blazon.runtime still running: $(echo "$others" | tr '\n' ' ')"
      else
        sp=$(pids_of blazon.speaker "$SPEAKER_SOCK" || true)
        if [ -n "$sp" ]; then
          stop_procs blazon.speaker "$sp" pids_of blazon.speaker "$SPEAKER_SOCK" || failed=1
        fi
        rm -f "$SPEAKER_SOCK"
      fi
    fi
    exit "$failed" ;;
  status) status ;;
  logs) exec tail -f "$PLAYER_LOG" ;;
  match)
    # Test hook: read `ps -eo pid,args` lines from stdin and print the pids
    # this script would treat as the named process. Keeps the matcher
    # regression-testable without live processes.
    case "${2:-}" in
      runtime) match_procs blazon.runtime "$RUNTIME_SOCK" ;;
      speaker) match_procs blazon.speaker "$SPEAKER_SOCK" ;;
      any-runtime) match_procs blazon.runtime "" ;;
      other-runtime) match_procs_without_socket blazon.runtime "$RUNTIME_SOCK" ;;
      *) echo "usage: $0 match [runtime|speaker|any-runtime|other-runtime] < ps-lines" >&2; exit 2 ;;
    esac ;;
  listening)
    # Test hook: exit 0 when the socket path $2 is live by this script's own
    # definition (file present and a listener bound), else 1.
    [ -n "${2:-}" ] || { echo "usage: $0 listening PATH" >&2; exit 2; }
    listening "$2" ;;
  repo)
    # Test hook: the checkout the runtime and speaker are started from.
    echo "$BLAZON" ;;
  lock-probe)
    # Test hook: keep a detached child alive long enough for another process
    # to prove that it can acquire the launcher's lock after this invocation
    # returns. The child marker also proves the detached command really ran.
    [ -n "${QUD_LOCK_PROBE_READY:-}" ] || { echo "QUD_LOCK_PROBE_READY is required" >&2; exit 2; }
    lock_mutation
    # $1 belongs to the detached sh, not this launcher.
    # shellcheck disable=SC2016
    launch_detached /tmp /dev/null sh -c \
      'printf ready > "$1"; sleep 2' sh "$QUD_LOCK_PROBE_READY" ;;
  *) echo "usage: $0 [start|stop [all]|status|logs]" >&2; exit 2 ;;
esac
