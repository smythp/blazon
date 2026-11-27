"""Offline BCL-only build; no implicit dependency download or user-cache writes."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LIB = ROOT / 'libraries/unix-datagram'
SOURCES = ['ApiChecks.cs', 'SpecSupport.cs', 'PrimaryPort.cs', 'Shadow.cs', 'ContractTests.cs', 'Program.cs','RetentionCheck.cs','GuardControls.cs','PublicApiChecks.cs']

class SetupFailure(RuntimeError):
    pass

def run(command, env=None, timeout=90):
    p = subprocess.run(list(map(str, command)), cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise SetupFailure(f'command={command!r} exit={p.returncode}\n{p.stdout}\n{p.stderr}')
    return p.stdout.strip()

def build(runtime, root, origin_control=False):
    root = Path(root) / runtime
    root.mkdir(parents=True)
    library_sources=[LIB/'Contract.cs']+([HERE/'controls/OriginControl.cs'] if origin_control else [])
    for tool in ('mono', 'mcs') if runtime == 'mono' else ('dotnet',):
        if not shutil.which(tool):
            raise SetupFailure(f'required local tool missing: {tool}')
    if runtime == 'mono':
        if not Path('/usr/lib/mono/4.8-api/mscorlib.dll').is_file():
            raise SetupFailure('required Mono net48 references missing')
        dll = root / 'Blazon.UnixDatagrams.dll'
        commands = [
            ['mcs', '-sdk:4.8', '-langversion:7.2', '-target:library', '-out:' + str(dll)] + [str(p) for p in library_sources],
            ['mcs', '-sdk:4.8', '-langversion:7.2', '-r:' + str(dll), '-out:' + str(root / 'SenderContractTests.exe')] + [str(HERE / s) for s in SOURCES],
        ]
        version = run(['mono', '--version'])
        command = ['mono', str(root / 'SenderContractTests.exe')]
        env = dict(os.environ)
    else:
        env = dict(os.environ, DOTNET_CLI_HOME=str(root / 'home'), NUGET_PACKAGES=str(root / 'packages'),
                   DOTNET_SKIP_FIRST_TIME_EXPERIENCE='1', DOTNET_CLI_TELEMETRY_OPTOUT='1',
                   DOTNET_NOLOGO='1', DOTNET_MULTILEVEL_LOOKUP='0', DOTNET_ROLL_FORWARD='Disable')
        version = run(['dotnet', '--list-runtimes'], env)
        if not any(line.startswith('Microsoft.NETCore.App 8.0.') for line in version.splitlines()):
            raise SetupFailure('required .NET 8 runtime absent; no newer-runtime fallback')
        sdk = run(['dotnet', '--list-sdks'], env)
        if not any(line.startswith('8.') for line in sdk.splitlines()):
            raise SetupFailure('required .NET 8 SDK absent')
        # Build generated projects in the owned temp directory, with explicit sources.
        # Pin SDK selection there, disable package feeds and all fallback folders.
        chosen = [x.split()[0] for x in sdk.splitlines() if x.startswith('8.')][-1]
        (root / 'global.json').write_text(json.dumps({'sdk': {'version': chosen, 'rollForward': 'disable'}}))
        config = HERE / 'NuGet.Config'
        runtime_version = [x.split()[1] for x in version.splitlines() if x.startswith('Microsoft.NETCore.App 8.0.')][-1]
        common = f'<RuntimeFrameworkVersion>{runtime_version}</RuntimeFrameworkVersion>' + '<TargetFramework>net8.0</TargetFramework><LangVersion>7.2</LangVersion><EnableDefaultCompileItems>false</EnableDefaultCompileItems><GenerateAssemblyInfo>false</GenerateAssemblyInfo><NuGetAudit>false</NuGetAudit><RestoreFallbackFolders></RestoreFallbackFolders>'
        library_includes=''.join(f'<Compile Include="{p}" />' for p in library_sources)
        (root / 'library.csproj').write_text(f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>{common}<AssemblyName>Blazon.UnixDatagrams</AssemblyName></PropertyGroup><ItemGroup>{library_includes}</ItemGroup></Project>')
        includes = ''.join(f'<Compile Include="{HERE / s}" />' for s in SOURCES)
        (root / 'tests.csproj').write_text(f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>{common}<OutputType>Exe</OutputType><AssemblyName>SenderContractTests</AssemblyName></PropertyGroup><ItemGroup>{includes}<Reference Include="Blazon.UnixDatagrams"><HintPath>{root / "lib/Blazon.UnixDatagrams.dll"}</HintPath></Reference></ItemGroup></Project>')
        commands=[]
        for project, dest in [('library.csproj','lib'),('tests.csproj','bin')]:
            command_ = ['dotnet','build',str(root/project),'-c','Release','--configfile',str(config),'-o',str(root/dest),
                        '-p:BaseIntermediateOutputPath='+str(root/(dest+'-obj'))+'/', '-p:RestoreIgnoreFailedSources=false']
            commands.append(command_)
        command = ['dotnet', str(root / 'bin/SenderContractTests.dll')]
    for c in commands:
        # cwd pins global.json without changing the caller's checkout or SDK files.
        p = subprocess.run(c, cwd=root, env=env, capture_output=True, text=True, timeout=90)
        if p.returncode:
            raise SetupFailure(f'build exit={p.returncode} command={c!r}\n{p.stdout}\n{p.stderr}')
    hashes = {}
    for p in library_sources + [HERE / s for s in SOURCES] + list(LIB.glob('*.csproj')) + list(HERE.glob('*.csproj')) + [LIB/'NuGet.Config',HERE/'NuGet.Config']:
        hashes[str(p.relative_to(ROOT))] = hashlib.sha256(p.read_bytes()).hexdigest()
    for p in root.rglob('*.dll'):
        if p.parent.name in ('lib','bin') or runtime=='mono':
            hashes[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    runtime_files=[Path(shutil.which('mono')).resolve(),Path('/usr/lib/mono/4.5/mscorlib.dll'),Path('/usr/lib/mono/4.8-api/mscorlib.dll')] if runtime=='mono' else [Path(shutil.which('dotnet')).resolve()]
    if runtime=='net8':
        line=[x for x in version.splitlines() if x.startswith('Microsoft.NETCore.App 8.0.')][-1]
        runtime_dir=Path(line.split('[')[1].rstrip(']'))/line.split()[1]
        runtime_files += [runtime_dir/'System.Private.CoreLib.dll',runtime_dir/'System.Net.Sockets.dll',runtime_dir/'libSystem.Native.so']
    runtime_hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in runtime_files}
    return command, env, {'runtime':runtime,'versions':version,'build_commands':commands,'hashes':hashes,'runtime_hashes':runtime_hashes,'test_only_origin_control_in_library':origin_control}
