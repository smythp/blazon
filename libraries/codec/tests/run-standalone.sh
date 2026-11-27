#!/bin/sh
# Primary conformance entry point. EXPECTED RED until Phase 3 implements the
# library: every vector case reports unexpected NotImplementedException.
# Runs the manifest and dependency checks, builds the library with mcs
# (C# 7.0, sole mscorlib), runs the harness on Mono in DLL mode and in
# source-inclusion mode, builds and runs the net8 source-inclusion harness,
# then compares all three runs with each other and with the shadow.
# Exit 0 only when every leg passes with a nonzero inventory; 2 on setup.
# Each harness leg runs under `timeout` (CODEC_LEG_TIMEOUT seconds, default
# 900) and its own exit code is recorded as `leg NAME exit=N`; a timed-out
# leg (124) is red. The first candidate version piped each leg through
# `tee`, which under POSIX sh replaced the leg's exit code with tee's and
# printed GREEN over 4,024 unexpected verdicts; selfcheck/
# runner_negative_controls.sh keeps that from coming back.
#   sh libraries/codec/tests/run-standalone.sh [WORKDIR]
set -u
HERE=$(cd "$(dirname "$0")" && pwd); CODEC=$(cd "$HERE/.." && pwd); REPO=$(cd "$CODEC/../.." && pwd)
REF=${CODEC_REFERENCE_DIR:-/usr/lib/mono/4.8-api}
[ -d "$REF" ] || { echo "setup failure: invalid reference directory $REF"; exit 2; }
REF=$(cd "$REF" && pwd)
export CODEC_REFERENCE_DIR="$REF"
mcs() { printf '%s\n' "mcs $*" >> "$WORK/compiler-inputs.txt"; timeout -k 5s 90s /usr/bin/mcs "$@"; }
mono() { timeout -k 5s 900s mono "$@"; }
dotnet() { timeout -k 5s 180s dotnet "$@"; }
python3() { timeout -k 5s 1500s python3 "$@"; }
CULTURES=${CODEC_CULTURES:-invariant,fr-FR,de-DE,tr-TR}
LEG_TIMEOUT=${CODEC_LEG_TIMEOUT:-900}
SHADOW_TIMEOUT=${CODEC_SHADOW_TIMEOUT:-1200}
WORK=${1:-$(mktemp -d /tmp/blazon-codec-standalone.XXXXXX)}; mkdir -p "$WORK"
WORK=$(cd "$WORK" && pwd)
export PYTHONDONTWRITEBYTECODE=1 DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1
export NUGET_PACKAGES="$WORK/nuget-packages" DOTNET_CLI_HOME="$WORK/dotnet-home" MSBUILDDISABLENODEREUSE=1
step() { echo; echo "== $1"; }
setup_fail() { echo "SETUP FAILURE: $1"; exit 2; }
red=0
# leg NAME SUMMARY CMD...: run one harness leg under the whole-run bound,
# keep its stdout+stderr as the summary, record its own exit code.
leg() {
  name=$1; summary=$2; shift 2
  timeout -k 5s "$LEG_TIMEOUT" "$@" > "$summary" 2>&1; rc=$?
  echo "$rc:$summary" > "$WORK/$name.status"
  cat "$summary"
  if [ $rc -eq 124 ]; then echo "leg $name exit=124 (timed out after ${LEG_TIMEOUT}s)"; red=1
  elif [ $rc -ne 0 ]; then echo "leg $name exit=$rc"; red=1
  else echo "leg $name exit=0"; fi
}
cd "$REPO" || setup_fail "repo root"
[ -f "$REF/mscorlib.dll" ] || setup_fail "reference mscorlib missing at $REF (no package fallback)"
step "versions"; { mcs --version; mono --version | head -1; dotnet --version; python3 --version; } | tee "$WORK/versions.txt"
step "source-inclusion manifest"; python3 -B libraries/codec/tests/verify-source-inclusion.py || setup_fail "source inclusion"
step "library build: mcs -langversion:7 -nostdlib sole mscorlib"
mcs -target:library -langversion:7 -nostdlib -r:"$REF/mscorlib.dll" -warnaserror -out:"$WORK/Blazon.Source.Codec.dll" $(sed "s|^|$CODEC/|" "$CODEC/sources.txt") || setup_fail "library compile"
step "dependency check"; python3 -B libraries/codec/tests/verify-dependencies.py --dll "$WORK/Blazon.Source.Codec.dll" --work "$WORK" --reference-dir "$REF" > "$WORK/dependencies.json" || { cat "$WORK/dependencies.json"; setup_fail "dependency check"; }
step "compile-shape checks"; sh libraries/codec/tests/compile-negative/run.sh "$WORK/Blazon.Source.Codec.dll" "$WORK" || setup_fail "compile-shape"
step "vectors"
python3 -B libraries/codec/tests/vectors/emit_vectors.py literal "$WORK/literal.vec" || setup_fail "literal vectors"
python3 -B libraries/codec/tests/vectors/emit_vectors.py property "$WORK/property.vec" || setup_fail "property vectors"
python3 -B libraries/codec/tests/vectors/emit_vectors.py surrogate "$WORK/surrogate.vec" || setup_fail "exhaustive surrogate vectors"
set -- --vectors "$WORK/literal.vec" --vectors "$WORK/property.vec" --vectors "$WORK/surrogate.vec"
python3 -B libraries/codec/tests/vectors/emit_vectors.py corpus "$WORK/corpus.vec"
case $? in
  0) set -- "$@" --vectors "$WORK/corpus.vec"; min_cases=5114 ;;
  77) min_cases=4702 ;;
  *) setup_fail "corpus vectors" ;;
esac
timeout -k 5s "$SHADOW_TIMEOUT" python3 -B libraries/codec/tests/shadow/shadow_results.py "$@" --results "$WORK/shadow.tsv" || setup_fail "shadow results (exit $?; 124 = timed out after ${SHADOW_TIMEOUT}s)"
step "mono, DLL-consumer mode"
mcs -nostdlib -r:"$REF/mscorlib.dll" -r:"$REF/System.dll" -r:"$REF/System.Core.dll" -langversion:7 -warnaserror -r:"$WORK/Blazon.Source.Codec.dll" -out:"$WORK/Conformance.dll-mode.exe" libraries/codec/tests/harness/Conformance.cs || setup_fail "harness compile (dll)"
mono "$WORK/Conformance.dll-mode.exe" --selftest > /dev/null || setup_fail "harness selftest"
leg mono-dll "$WORK/mono-dll.summary" mono "$WORK/Conformance.dll-mode.exe" "$@" --results "$WORK/mono-dll.tsv" --dump "$WORK/mono-dll.hex" --cultures "$CULTURES" --mode dll
step "mono, source-inclusion mode"
mcs -nostdlib -r:"$REF/mscorlib.dll" -r:"$REF/System.dll" -r:"$REF/System.Core.dll" -langversion:7 -warnaserror -out:"$WORK/Conformance.source-mode.exe" libraries/codec/tests/harness/Conformance.cs $(sed "s|^|$CODEC/|" "$CODEC/sources.txt") || setup_fail "harness compile (source)"
leg mono-source "$WORK/mono-source.summary" mono "$WORK/Conformance.source-mode.exe" "$@" --results "$WORK/mono-source.tsv" --cultures "$CULTURES" --mode source
step "net8, source-inclusion mode (offline restore, isolated caches)"
printf '<?xml version="1.0" encoding="utf-8"?><configuration><packageSources><clear /></packageSources></configuration>' > "$WORK/nuget.config"
dotnet build libraries/codec/tests/harness/Conformance.Net8.csproj -c Release -nologo -v:q -p:RestoreConfigFile="$WORK/nuget.config" -p:MSBuildProjectExtensionsPath="$WORK/net8-obj/" -p:BaseIntermediateOutputPath="$WORK/net8-obj/" -p:OutputPath="$WORK/net8-bin/" || setup_fail "net8 harness build"
leg net8-source "$WORK/net8-source.summary" dotnet "$WORK/net8-bin/Blazon.Source.Codec.Conformance.dll" "$@" --results "$WORK/net8-source.tsv" --cultures "$CULTURES" --mode source
step "cross-run and shadow comparison"
timeout -k 5s "$SHADOW_TIMEOUT" python3 -B libraries/codec/tests/compare_runs.py --shadow "$WORK/shadow.tsv" --run mono-dll="$WORK/mono-dll.tsv" --run mono-source="$WORK/mono-source.tsv" --run net8-source="$WORK/net8-source.tsv" --dump mono-dll="$WORK/mono-dll.hex" --cultures "$CULTURES" --min-cases "$min_cases" "$@" --required-runs mono-dll,mono-source,net8-source --leg mono-dll="$(cat "$WORK/mono-dll.status")" --leg mono-source="$(cat "$WORK/mono-source.status")" --leg net8-source="$(cat "$WORK/net8-source.status")" > "$WORK/compare.txt" 2>&1; rc=$?
head -12 "$WORK/compare.txt"; grep -h "^compare cause\|^compare totals" "$WORK/compare.txt"
echo "compare exit=$rc"; [ $rc -eq 0 ] || red=1
# each leg must also have produced a summary line with a nonzero inventory
for name in mono-dll mono-source net8-source; do grep -q "^summary cases=[1-9]" "$WORK/$name.summary" || { echo "no inventory from $name"; red=1; }; done
echo
if [ $red -ne 0 ]; then echo "STANDALONE RED (work=$WORK)"; grep -h "^compare cause" "$WORK/compare.txt"; exit 1; fi
echo "STANDALONE GREEN (work=$WORK)"
