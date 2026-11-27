#!/bin/sh
# Shadow, vector, harness and verifier self-checks. Expected GREEN now.
# Touches no primary behavior. Fails closed on any missing evidence.
#   sh libraries/codec/tests/run-selfchecks.sh [WORKDIR]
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
WORK=${1:-$(mktemp -d /tmp/blazon-codec-selfcheck.XXXXXX)}; mkdir -p "$WORK"
WORK=$(cd "$WORK" && pwd)
export PYTHONDONTWRITEBYTECODE=1
step() { echo; echo "== $1"; }
die() { echo "SELFCHECK FAILED: $1"; exit 1; }
cd "$REPO" || die "repo root"
step "toolchain"; mcs --version && mono --version | head -1 && python3 --version || die "toolchain missing"
step "shadow unit tests + negative controls"
timeout -k 5s 1500 python3 -B -m unittest -v libraries/codec/tests/shadow/test_shadow.py > "$WORK/shadow-unittest.log" 2>&1 || { rc=$?; tail -30 "$WORK/shadow-unittest.log"; die "shadow suite (exit $rc; 124 = timed out after 1500s)"; }
tail -3 "$WORK/shadow-unittest.log"
step "emit vectors"
python3 -B libraries/codec/tests/vectors/emit_vectors.py literal "$WORK/literal.vec" || die "literal vectors"
python3 -B libraries/codec/tests/vectors/emit_vectors.py property "$WORK/property.vec" || die "property vectors"
python3 -B libraries/codec/tests/vectors/emit_vectors.py surrogate "$WORK/surrogate.vec" || die "exhaustive surrogate vectors"
set -- --vectors "$WORK/literal.vec" --vectors "$WORK/property.vec" --vectors "$WORK/surrogate.vec"
python3 -B libraries/codec/tests/vectors/emit_vectors.py corpus "$WORK/corpus.vec"
case $? in
  0) set -- "$@" --vectors "$WORK/corpus.vec"; with_corpus=yes ;;
  77) with_corpus=no ;;
  *) die "corpus vectors" ;;
esac
step "shadow results over all vector files"
timeout -k 5s 1200 python3 -B libraries/codec/tests/shadow/shadow_results.py "$@" --results "$WORK/shadow.tsv" --dump "$WORK/shadow.hex" || die "shadow results (exit $?; 124 = timed out after 1200s)"
step "source-inclusion manifest check (positive)"
python3 -B libraries/codec/tests/verify-source-inclusion.py || die "source inclusion"
step "source-inclusion manifest check (negative controls)"
python3 -B libraries/codec/tests/selfcheck/verify_negative_controls.py "$WORK" || die "verifier negative controls"
step "scaffold library build, sole mscorlib"
mcs -target:library -langversion:7 -nostdlib -r:"$REF/mscorlib.dll" -warnaserror -out:"$WORK/Blazon.Source.Codec.dll" $(sed "s|^|$CODEC/|" "$CODEC/sources.txt") || die "library compile"
monodis --assemblyref "$WORK/Blazon.Source.Codec.dll" | tee "$WORK/assemblyref.txt"
step "offline dependency check"
python3 -B libraries/codec/tests/verify-dependencies.py --dll "$WORK/Blazon.Source.Codec.dll" --work "$WORK" --reference-dir "$REF" > "$WORK/dependencies.json" || { cat "$WORK/dependencies.json"; die "dependency check"; }
tail -1 "$WORK/dependencies.json"
step "compile-shape checks"
sh libraries/codec/tests/compile-negative/run.sh "$WORK/Blazon.Source.Codec.dll" "$WORK" || die "compile-shape"
step "harness build (DLL mode) and comparator self-test"
mcs -nostdlib -r:"$REF/mscorlib.dll" -r:"$REF/System.dll" -r:"$REF/System.Core.dll" -langversion:7 -warnaserror -r:"$WORK/Blazon.Source.Codec.dll" -out:"$WORK/Conformance.exe" libraries/codec/tests/harness/Conformance.cs || die "harness compile"
mono "$WORK/Conformance.exe" --selftest || die "harness selftest"
step "harness fails closed on missing/empty vectors"
mono "$WORK/Conformance.exe" --vectors "$WORK/does-not-exist.vec" --results "$WORK/x.tsv"; [ $? -eq 2 ] || die "missing vector file must be a setup failure"
: > "$WORK/empty.vec"; mono "$WORK/Conformance.exe" --vectors "$WORK/empty.vec" --results "$WORK/x.tsv"; [ $? -eq 2 ] || die "empty vector file must be a setup failure"
step "comparator negative controls"
python3 -B libraries/codec/tests/selfcheck/compare_negative_controls.py "$WORK" || die "comparator negative controls"
step "round-one repair controls"; python3 -B libraries/codec/tests/selfcheck/repair_controls.py "$WORK" || die "repair controls"
step "legacy baseline (present legacy observations)"
LEGACY=tools/qud/mod/blazon/BlazonJson.cs
echo "27a0c36132ee7181f3ae8a59896a60f2fc2d5d2440754520fadb38f4885b6736  $LEGACY" | sha256sum -c - || die "production BlazonJson.cs hash drift; re-measure before trusting legacy expectations"
mcs -nostdlib -r:"$REF/mscorlib.dll" -r:"$REF/System.dll" -r:"$REF/System.Core.dll" -langversion:7 -warnaserror -out:"$WORK/LegacyBaseline.exe" libraries/codec/tests/integration/LegacyBaseline.cs "$LEGACY" || die "legacy compile"
python3 -B libraries/codec/tests/vectors/emit_vectors.py legacy "$WORK/legacy-input.vec" || die "legacy selection/inventory"
timeout -k 5s 600 mono "$WORK/LegacyBaseline.exe" --vectors "$WORK/legacy-input.vec" --results "$WORK/legacy.tsv" || die "legacy run (exit $?)"
set -- --literals-only
if [ "$with_corpus" = yes ]; then set -- --corpus "$WORK/corpus.vec"; fi
python3 -B libraries/codec/tests/integration/compare_legacy.py --results "$WORK/legacy.tsv" "$@" || die "legacy compare"
python3 -B libraries/codec/tests/selfcheck/legacy_controls.py "$WORK" || die "legacy selection controls"
step "standalone runner fail-closed negative controls (nested run with a fake harness runtime)"
sh libraries/codec/tests/selfcheck/runner_negative_controls.sh "$WORK/runner-nc" || die "runner negative controls"
echo; echo "SELFCHECKS OK work=$WORK"
