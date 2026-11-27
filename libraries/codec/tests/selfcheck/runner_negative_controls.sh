#!/bin/sh
# Negative controls for run-standalone.sh's fail-closed leg handling.
#
# Incident: the first candidate version of run-standalone.sh ran each harness
# leg as `mono ... | tee summary || red=1`. Under POSIX sh a pipeline's status
# is the last command's, so a leg that exited 1 with 4,024 unexpected
# NotImplementedException verdicts still ended in STANDALONE GREEN, exit 0.
#
# Control A reproduces the masking idiom and the fixed idiom on a stub leg.
# Control B runs the real runner with a fake `mono` first on PATH: in DLL
# mode it prints a plausible summary and exits 1; in source mode it hangs past
# CODEC_LEG_TIMEOUT. The runner must record both leg exits, end RED and exit 1.
# Everything the fake does not intercept goes to the real /usr/bin/mono; mcs
# invokes /usr/bin/mono by absolute path and is unaffected.
#   sh runner_negative_controls.sh WORKDIR
set -u
HERE=$(cd "$(dirname "$0")" && pwd); TESTS=$(cd "$HERE/.." && pwd)
WORK=${1:?workdir}; mkdir -p "$WORK"
checks=0; fired=0
check() { checks=$((checks+1)); if [ "$2" = "$3" ]; then fired=$((fired+1)); echo "ok   $1"; else echo "FAIL $1: got '$2' want '$3'"; fi; }

# ---- Control A: the shell idiom
STUB="$WORK/stub-leg.sh"
printf '#!/bin/sh\necho "summary cases=1 passed=0 failed=1 unexpected=0"\nexit 1\n' > "$STUB"
red=0; sh "$STUB" | tee "$WORK/old.summary" > /dev/null || red=1
check "old idiom (leg | tee || red=1) masks a failed leg under sh" "$red" "0"
red=0; sh "$STUB" > "$WORK/new.summary"; rc=$?; [ $rc -eq 0 ] || red=1
check "fixed idiom (redirect; rc=\$?) records the failed leg" "$red" "1"
# the versions step may legitimately tee; a harness leg or the comparison may not
if grep -Eq '(Conformance|compare_runs)[^|]*\| *tee' "$TESTS/run-standalone.sh"; then present=present; else present=absent; fi
check "run-standalone.sh pipes no harness leg or comparison through tee" "$present" "absent"

# ---- Control B: the real runner with a failing and a hanging leg
FAKE="$WORK/fakebin"; mkdir -p "$FAKE"
cat > "$FAKE/mono" <<'FAKEEOF'
#!/bin/sh
# fake mono for runner_negative_controls.sh; only harness runs are intercepted
case " $* " in
  *" --selftest "*) exit 0 ;;
  *" --mode dll "*)
    results=""; prev=""; for a in "$@"; do [ "$prev" = "--results" ] && results="$a"; prev="$a"; done
    printf '# mode=dll runtime=fake\nnull-root\tinvariant\tunexpected\tunexpected\tSystem.NotImplementedException: fake\n' > "$results"
    echo "summary cases=1 passed=0 failed=0 unexpected=1"
    exit 1 ;;
  *" --mode source "*) exec sleep 60 ;;
  *) exec /usr/bin/mono "$@" ;;
esac
FAKEEOF
chmod +x "$FAKE/mono"
out="$WORK/nested-runner.log"
PATH="$FAKE:$PATH" CODEC_CULTURES=invariant CODEC_LEG_TIMEOUT=5 timeout -k 5s 600s sh "$TESTS/run-standalone.sh" "$WORK/nested" > "$out" 2>&1; rc=$?
check "nested runner exit code is 1" "$rc" "1"
check "nested runner records the DLL-mode leg exit 1" "$(grep -c '^leg mono-dll exit=1$' "$out")" "1"
check "nested runner records the source-mode leg timeout (124)" "$(grep -c '^leg mono-source exit=124' "$out")" "1"
check "nested runner ends RED" "$(grep -c '^STANDALONE RED' "$out")" "1"
check "nested runner never prints GREEN" "$(grep -c '^STANDALONE GREEN' "$out")" "0"
echo "runner negative controls checks=$checks fired=$fired (nested log: $out)"
[ $checks -gt 0 ] && [ $checks -eq $fired ] || exit 1
exit 0
