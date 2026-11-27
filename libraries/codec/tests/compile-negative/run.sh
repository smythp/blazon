#!/bin/sh
# Compile-shape checks against a built Blazon.Source.Codec.dll. Each
# `expect-error: CSxxxx` file must FAIL to compile with that exact error; each
# `expect-compile` file must compile. Exit 1 on any deviation, 2 on setup.
#   sh run.sh <Blazon.Source.Codec.dll> <workdir>
set -u
DLL="$1"; WORK="$2"; HERE=$(cd "$(dirname "$0")" && pwd)
[ -f "$DLL" ] || { echo "setup failure: DLL missing $DLL"; exit 2; }
[ -d "$WORK" ] || { echo "setup failure: workdir missing $WORK"; exit 2; }
REF=${CODEC_REFERENCE_DIR:-/usr/lib/mono/4.8-api}
[ -f "$REF/mscorlib.dll" ] || { echo "setup failure: reference mscorlib missing $REF"; exit 2; }
fail=0; count=0
for f in "$HERE"/*.cs; do
  name=$(basename "$f" .cs); count=$((count+1))
  first=$(head -1 "$f")
  out=$(timeout -k 5s 60s mcs -target:library -langversion:7 -nostdlib -r:"$REF/mscorlib.dll" -r:"$DLL" -out:"$WORK/cn-$name.dll" "$f" 2>&1); rc=$?
  case "$first" in
    *expect-compile*)
      if [ $rc -eq 0 ]; then echo "ok   $name compiles"; else echo "FAIL $name should compile: $out"; fail=1; fi ;;
    *expect-error:*)
      code=$(echo "$first" | sed 's/.*expect-error: *//')
      if [ $rc -ne 0 ] && echo "$out" | grep -Eq "error ($code)"; then echo "ok   $name rejected with $code"
      else echo "FAIL $name expected $code, rc=$rc: $out"; fail=1; fi ;;
    *) echo "FAIL $name has no expectation header"; fail=1 ;;
  esac
done
echo "compile-negative files=$count"
[ $count -gt 0 ] || exit 1
exit $fail
