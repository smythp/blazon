#!/bin/sh
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
WORK=$(mktemp -d /tmp/blazon-source-tests-run.XXXXXX)
REF=/usr/lib/mono/4.8-api
DOTNET=${DOTNET:-dotnet}
PYTHON=${PYTHON:-python3}
export DOTNET_CLI_HOME="$WORK/dotnet-home" NUGET_PACKAGES="$WORK/packages"
export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1
export MSBUILDDISABLENODEREUSE=1
echo "Source test build artifacts and logs: $WORK"
timeout 60 mcs -langversion:7 -warnaserror -nostdlib \
    -r:"$REF/mscorlib.dll" -r:"$REF/System.dll" -r:"$REF/System.Core.dll" \
    -r:"$REF/Facades/System.Runtime.InteropServices.RuntimeInformation.dll" \
    -out:"$WORK/Blazon.Source.Tests.exe" \
    "$HERE"/*.cs "$HERE"/../Authoring.cs "$HERE"/../Lifetime.cs "$HERE"/../SourceSession.cs "$HERE"/../BlazonSender.cs "$HERE"/../../codec/src/*.cs "$HERE"/../../unix-datagram/Contract.cs
timeout 60 mono "$WORK/Blazon.Source.Tests.exe" --test
timeout 60 mono "$WORK/Blazon.Source.Tests.exe" > "$WORK/mono-scenario.txt"
timeout 60 mono "$WORK/Blazon.Source.Tests.exe" --messages > "$WORK/mono-messages.txt"
cat > "$WORK/NuGet.Config" <<'EOF'
<configuration><packageSources><clear /></packageSources></configuration>
EOF
timeout 60 "$DOTNET" build "$HERE/Source.Tests.Net8.csproj" -c Release -nologo -v:q \
    -p:RestoreConfigFile="$WORK/NuGet.Config" -p:RestoreFallbackFolders= \
    -p:MSBuildProjectExtensionsPath="$WORK/obj/" -p:BaseIntermediateOutputPath="$WORK/obj/" \
    -p:OutputPath="$WORK/bin/"
timeout 60 "$DOTNET" "$WORK/bin/Blazon.Source.Tests.dll" --test
timeout 60 "$DOTNET" "$WORK/bin/Blazon.Source.Tests.dll" > "$WORK/net8-scenario.txt"
timeout 60 "$DOTNET" "$WORK/bin/Blazon.Source.Tests.dll" --messages > "$WORK/net8-messages.txt"
cmp "$WORK/mono-scenario.txt" "$WORK/net8-scenario.txt"
cmp "$WORK/mono-messages.txt" "$WORK/net8-messages.txt"
PYTHONDONTWRITEBYTECODE=1 timeout 60 "$PYTHON" -B "$HERE/verify-recordings.py" "$WORK/net8-messages.txt"
cat "$WORK/net8-scenario.txt"
echo "PASS: Mono/net48 and .NET 8 tests and identical recording scenario output. No transport was opened."
