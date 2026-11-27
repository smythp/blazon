#!/usr/bin/env python3
"""Build and drive the real Qud sender adapter for adapter_contract.py.

The adapter under test is tools/qud/mod/blazon/BlazonSender.cs over the real
library, compiled here through the mod's UnixDatagrams.cs symlink exactly as
the game and the Qud harnesses compile it, with AdapterDriver.cs supplying the
scripted host boundary and the stdin/stdout line protocol. One driver process
per bound adapter; the Python script objects the cases already hold become
mirrors of the driver's state after every command.

Builds are private and offline: mcs -sdk:4.8 for Mono, a generated BCL-only
project with pinned SDK and no package feeds for .NET 8, in an owned temporary
directory removed at exit. Nothing here touches a real socket.
"""
import atexit
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent
ROOT = TESTS.parents[1]
MOD = ROOT / 'tools/qud/mod/blazon'
LIBRARY = ROOT / 'libraries/unix-datagram/Contract.cs'
SOURCES = [MOD / 'UnixDatagrams.cs', MOD / 'BlazonSender.cs', HERE / 'AdapterDriver.cs']
RUNTIMES = ('mono', 'net8')
SEND_OUTCOMES = {'Accepted', 'Unavailable', 'WouldBlock', 'TooLarge', 'PermissionDenied',
                 'InvalidEndpoint', 'IoError', 'ShortSend', 'Closed'}
OPEN_REFUSALS = {'Unavailable', 'PermissionDenied', 'UnsupportedPlatform'}
COMMAND_TIMEOUT = 20


class SetupFailure(RuntimeError):
    """Toolchain or build unavailable; not an adapter result."""


def encode(text):
    return base64.b64encode(text.encode('utf-8')).decode('ascii')


def decode(token):
    return base64.b64decode(token).decode('utf-8')


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_identity():
    """Hashes of what the driver compiles plus the bridge that calls the adapter."""
    identity = {str(p.relative_to(ROOT)): sha256(p) for p in SOURCES + [LIBRARY, MOD / 'BlazonBridge.cs']}
    link = MOD / 'UnixDatagrams.cs'
    identity['symlink'] = {'target': os.readlink(link) if link.is_symlink() else None,
                           'resolves_to': str(link.resolve().relative_to(ROOT)) if link.exists() else None,
                           'identical_to_library': link.exists() and link.read_bytes() == LIBRARY.read_bytes()}
    return identity


def run(command, env=None, cwd=None, timeout=120):
    p = subprocess.run([str(c) for c in command], cwd=cwd or ROOT, env=env, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise SetupFailure(f'command={command!r} exit={p.returncode}\n{p.stdout}\n{p.stderr}')
    return p.stdout.strip()


_workspace = None
_builds = {}
_live = []


def workspace():
    global _workspace
    if _workspace is None:
        _workspace = Path(tempfile.mkdtemp(prefix='rsp-s-adapter-'))
        atexit.register(_cleanup)
    return _workspace


def _cleanup():
    close_all()
    if _workspace is not None and _workspace.exists():
        shutil.rmtree(_workspace, ignore_errors=True)


def build(runtime):
    """Compile the driver once per runtime; returns (command, env, meta)."""
    if runtime in _builds:
        return _builds[runtime]
    if runtime not in RUNTIMES:
        raise SetupFailure(f'unknown runtime {runtime!r}')
    for source in SOURCES:
        if not source.exists():
            raise SetupFailure(f'adapter source missing: {source}')
    root = workspace() / runtime
    root.mkdir(parents=True)
    if runtime == 'mono':
        for tool in ('mono', 'mcs'):
            if not shutil.which(tool):
                raise SetupFailure(f'required local tool missing: {tool}')
        if not Path('/usr/lib/mono/4.8-api/mscorlib.dll').is_file():
            raise SetupFailure('required Mono net48 references missing')
        exe = root / 'AdapterDriver.exe'
        commands = [['mcs', '-sdk:4.8', '-langversion:7.2', '-out:' + str(exe)] + [str(p) for p in SOURCES]]
        version = run(['mono', '--version']).splitlines()[0]
        env = dict(os.environ)
        command = ['mono', str(exe)]
    else:
        if not shutil.which('dotnet'):
            raise SetupFailure('required local tool missing: dotnet')
        env = dict(os.environ, DOTNET_CLI_HOME=str(root / 'home'), NUGET_PACKAGES=str(root / 'packages'),
                   DOTNET_SKIP_FIRST_TIME_EXPERIENCE='1', DOTNET_CLI_TELEMETRY_OPTOUT='1', DOTNET_NOLOGO='1',
                   DOTNET_MULTILEVEL_LOOKUP='0', DOTNET_ROLL_FORWARD='Disable')
        runtimes = run(['dotnet', '--list-runtimes'], env)
        lines = [x for x in runtimes.splitlines() if x.startswith('Microsoft.NETCore.App 8.0.')]
        if not lines:
            raise SetupFailure('required .NET 8 runtime absent; no newer-runtime fallback')
        sdks = [x.split()[0] for x in run(['dotnet', '--list-sdks'], env).splitlines() if x.startswith('8.')]
        if not sdks:
            raise SetupFailure('required .NET 8 SDK absent')
        (root / 'global.json').write_text(json.dumps({'sdk': {'version': sdks[-1], 'rollForward': 'disable'}}))
        runtime_version = lines[-1].split()[1]
        includes = ''.join(f'<Compile Include="{p}" />' for p in SOURCES)
        (root / 'driver.csproj').write_text(
            '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
            f'<RuntimeFrameworkVersion>{runtime_version}</RuntimeFrameworkVersion>'
            '<TargetFramework>net8.0</TargetFramework><LangVersion>7.2</LangVersion>'
            '<OutputType>Exe</OutputType><AssemblyName>AdapterDriver</AssemblyName>'
            '<EnableDefaultCompileItems>false</EnableDefaultCompileItems><GenerateAssemblyInfo>false</GenerateAssemblyInfo>'
            '<NuGetAudit>false</NuGetAudit><RestoreFallbackFolders></RestoreFallbackFolders>'
            f'</PropertyGroup><ItemGroup>{includes}</ItemGroup></Project>')
        commands = [['dotnet', 'build', str(root / 'driver.csproj'), '-c', 'Release', '--configfile', str(TESTS / 'NuGet.Config'),
                     '-o', str(root / 'bin'), '-p:BaseIntermediateOutputPath=' + str(root / 'obj') + '/',
                     '-p:RestoreIgnoreFailedSources=false']]
        version = lines[-1]
        command = ['dotnet', str(root / 'bin/AdapterDriver.dll')]
    for c in commands:
        run(c, env=env, cwd=root, timeout=180)
    meta = {'runtime': runtime, 'version': version, 'build_commands': commands, 'sources': source_identity()}
    _builds[runtime] = (command, env, meta)
    return _builds[runtime]


def build_meta(runtime):
    return build(runtime)[2]


class Driver:
    def __init__(self, runtime):
        command, env, _ = build(runtime)
        self.p = subprocess.Popen(command, cwd=workspace(), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, encoding='utf-8', bufsize=1)
        _live.append(self)

    def send(self, line):
        self.p.stdin.write(line + '\n')
        self.p.stdin.flush()

    def response(self):
        rows = []
        while True:
            line = self.p.stdout.readline()
            if line == '':
                stderr = self.p.stderr.read() if self.p.stderr else ''
                raise AssertionError('driver-exited: exit=%r stderr=%r' % (self.p.poll(), stderr[-2000:]))
            line = line.rstrip('\n')
            if line == 'END':
                return rows
            rows.append(line.split(' '))

    def close(self):
        if self.p.poll() is None:
            try:
                self.send('QUIT')
                self.p.wait(timeout=5)
            except Exception:
                self.p.kill()
                self.p.wait(timeout=5)
        for stream in (self.p.stdin, self.p.stdout, self.p.stderr):
            try:
                stream.close()
            except Exception:
                pass


def close_all():
    while _live:
        _live.pop().close()


def _send_token(outcome):
    if isinstance(outcome, Exception):
        return 'exception:' + encode(str(outcome))
    if outcome in SEND_OUTCOMES:
        return outcome
    raise SetupFailure(f'send outcome not representable at the host boundary: {outcome!r}')


def _close_token(transport):
    # The real library disposes once and caches the outcome: a handled close
    # failure surfaces through Close only (Dispose discards it) and an
    # unexpected disposal exception rethrows from both. A script must agree
    # with that single disposal; its dispose fault may be a distinct object
    # standing for the cached rethrow.
    close, dispose = transport.close_fault, transport.dispose_fault
    if isinstance(dispose, Exception) != isinstance(close, Exception) or (dispose is not None and not isinstance(dispose, Exception)):
        raise SetupFailure('transport script dispose fault is not derivable from its close fault; the real library has one disposal')
    if close is None:
        return 'none'
    if isinstance(close, Exception):
        return 'exception:' + encode(str(close))
    if close == 'IoError':
        return 'IoError'
    raise SetupFailure(f'close outcome not representable at the host boundary: {close!r}')


class BoundAdapter:
    """Publication/refusal/cleanup on the real adapter; state mirrored from it."""

    def __init__(self, path, opener, warn, runtime):
        self.opener, self.warn = opener, warn
        self.committed, self.warned, self.closed = 0, False, False
        self.transports = {}
        self.driver = Driver(runtime)
        self.driver.send('PATH ' + ('-' if path is None else encode(path)))
        for outcome in list(opener.outcomes):
            if isinstance(outcome, Exception):
                self.driver.send('OPEN exception ' + encode(str(outcome)))
            elif isinstance(outcome, str):
                if outcome not in OPEN_REFUSALS:
                    raise SetupFailure(f'open refusal not representable at the host boundary: {outcome!r}')
                self.driver.send('OPEN refusal ' + outcome)
            else:
                identity = len(self.transports)
                self.transports[identity] = outcome
                self.driver.send(f'OPEN transport {identity}')
                for send in list(outcome.outcomes):
                    self.driver.send(f'SEND {identity} {_send_token(send)}')
                self.driver.send(f'CLOSE {identity} {_close_token(outcome)}')
        self.driver.send('BEGIN')

    def _command(self, line):
        self.driver.send(line)
        rows = self.driver.response()
        result = None
        error = None
        opens = []
        sent = {identity: [] for identity in self.transports}
        extra = []
        for row in rows:
            kind = row[0]
            if kind == 'RESULT':
                result = {'true': True, 'false': False}.get(row[1])
            elif kind == 'ERROR':
                error = decode(row[1])
            elif kind == 'COMMITTED':
                self.committed = int(row[1])
            elif kind == 'WARNED':
                self.warned = row[1] == 'true'
            elif kind == 'CLOSED':
                self.closed = row[1] == 'true'
            elif kind == 'WARNING':
                self.warn(decode(row[1]))
            elif kind == 'OPENED':
                opens.append(decode(row[1]))
            elif kind == 'TRANSPORT':
                transport = self.transports[int(row[1])]
                transport.close_calls, transport.dispose_calls = int(row[2]), int(row[3])
                transport.handle_disposals = int(row[4])
            elif kind == 'SENT':
                sent[int(row[1])].append(base64.b64decode(row[2]))
            elif kind == 'EXTRA':
                extra.append(row[1])
        self.opener.calls[:] = opens
        for identity, transport in self.transports.items():
            transport.sent[:] = sent[identity]
        if error is not None:
            raise AssertionError('adapter-escaped-exception: ' + error)
        if extra:
            raise AssertionError('unexpected-extra-send-or-retry' if 'send' in extra else 'unexpected-extra-open')
        return result

    def publish(self, text):
        return self._command('PUBLISH ' + encode(text))

    def publish_bytes(self, payload):
        return self._command('PUBLISH_BYTES ' + base64.b64encode(payload).decode('ascii'))

    def refuse_encoding(self, reason):
        return self._command('REFUSE_ENCODING ' + encode(reason))

    def close(self):
        return self._command('CLOSE')

    def dispose(self):
        return self._command('DISPOSE')


def bind(path, opener, warn, runtime):
    return BoundAdapter(path, opener, warn, runtime)
