#!/usr/bin/env python3
"""Permanent offline qualification of the actual projects in an owned copy."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile
from build import HERE, ROOT, LIB, SOURCES, SetupFailure

def qualify(report):
    with tempfile.TemporaryDirectory(prefix='rsp-canonical-') as tmp:
        root=Path(tmp)
        env=dict(os.environ,DOTNET_CLI_HOME=str(root/'home'),NUGET_PACKAGES=str(root/'cache'),
                 DOTNET_CLI_TELEMETRY_OPTOUT='1',DOTNET_SKIP_FIRST_TIME_EXPERIENCE='1',DOTNET_NOLOGO='1')
        def command(argv,expected_success=True):
            p=subprocess.run(list(map(str,argv)),cwd=root,env=env,capture_output=True,text=True,timeout=90)
            report.setdefault('commands',[]).append({'command':list(map(str,argv)),'exit_code':p.returncode,'stdout':p.stdout,'stderr':p.stderr})
            if (p.returncode==0)!=expected_success:
                raise SetupFailure('canonical-command-outcome: '+str(argv))
            return p.stdout
        sdks=command(['dotnet','--list-sdks'])
        versions=[line.split()[0] for line in sdks.splitlines() if line.startswith('8.')]
        if not versions: raise SetupFailure('installed SDK 8 required')
        (root/'global.json').write_text(json.dumps({'sdk':{'version':versions[-1],'rollForward':'disable'}}))
        inputs=[*LIB.glob('*.cs'),*LIB.glob('*.csproj'),LIB/'NuGet.Config',
                *[HERE/source for source in SOURCES],HERE/'SenderContractTests.csproj',HERE/'NuGet.Config']
        report['inputs']={}
        for path in inputs:
            relative=path.relative_to(ROOT)
            destination=root/relative
            destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,destination)
            report['inputs'][str(relative)]=hashlib.sha256(path.read_bytes()).hexdigest()
        library=root/'libraries/unix-datagram/Blazon.UnixDatagrams.csproj'
        tests=root/'tests/unix-datagram/SenderContractTests.csproj'
        config=root/'tests/unix-datagram/NuGet.Config'
        for project in (library,tests):
            # Read the actual evaluated net48 settings; do not override them.
            evaluation=command(['dotnet','msbuild',project,'-p:TargetFramework=net48',
                '-getProperty:FrameworkPathOverride,AutomaticallyUseReferenceAssemblyPackages'])
            # Installed SDKs can prepend workload warnings. Preserve the complete
            # output above; still require one complete, valid property object.
            start=evaluation.find('{')
            if start<0: raise SetupFailure('canonical-msbuild-properties-missing')
            evaluated=json.loads(evaluation[start:])['Properties']
            if evaluated['FrameworkPathOverride']!='/usr/lib/mono/4.8-api' or evaluated['AutomaticallyUseReferenceAssemblyPackages']!='false':
                raise SetupFailure('canonical-net48-reference-configuration:'+str(evaluated))
            report.setdefault('net48_configuration',[]).append({'project':str(project.relative_to(root)),**evaluated})
            output=command(['dotnet','build',project,'-c','Release','--configfile',config,'-v:normal'])
            if '/usr/lib/mono/4.8-api/mscorlib.dll' not in output and project==library:
                raise SetupFailure('canonical-net48-compiler-reference-not-observed')
        for relative in ('libraries/unix-datagram/bin/Release/net48/Blazon.UnixDatagrams.dll',
                         'libraries/unix-datagram/bin/Release/net8.0/Blazon.UnixDatagrams.dll',
                         'tests/unix-datagram/bin/Release/net48/SenderContractTests.exe',
                         'tests/unix-datagram/bin/Release/net8.0/SenderContractTests.dll'):
            artifact=root/relative
            if not artifact.is_file(): raise SetupFailure('canonical-artifact-missing:'+relative)
            report.setdefault('artifacts',{})[relative]=hashlib.sha256(artifact.read_bytes()).hexdigest()
        command(['dotnet','pack',library,'-c','Release','--no-build','--no-restore','-o',root/'packages'])
        packages=list((root/'packages').glob('*.nupkg'))
        if len(packages)!=1: raise SetupFailure('canonical-package-count')
        with zipfile.ZipFile(packages[0]) as archive:
            payload={name for name in archive.namelist() if name.startswith(('lib/','contentFiles/'))}
            expected={'lib/net48/Blazon.UnixDatagrams.dll','lib/net8.0/Blazon.UnixDatagrams.dll','contentFiles/cs/any/Contract.cs'}
            if payload!=expected: raise SetupFailure('canonical-package-payload:'+str(payload))
            if archive.read('contentFiles/cs/any/Contract.cs')!=(LIB/'Contract.cs').read_bytes():
                raise SetupFailure('canonical-packaged-source-mismatch')
            for target in ('net48','net8.0'):
                if archive.read('lib/'+target+'/Blazon.UnixDatagrams.dll')!=(library.parent/'bin/Release'/target/'Blazon.UnixDatagrams.dll').read_bytes():
                    raise SetupFailure('canonical-packaged-dll-mismatch:'+target)
            report['package_contents']=sorted(archive.namelist())
        report['package_sha256']=hashlib.sha256(packages[0].read_bytes()).hexdigest()
        report['negative_controls']=[]
        for project in (library,tests):
            original=project.read_text()
            project.write_text(original.replace('<Project ','<BrokenProject ',1))
            try:
                output=command(['dotnet','build',project,'--no-restore'],expected_success=False)
                if 'MSB4025' not in output: raise SetupFailure('corrupt-project-wrong-failure')
                report['negative_controls'].append({'project':str(project.relative_to(root)),'killed_by':'MSB4025'})
            finally: project.write_text(original)
        report['temporary_copy_cleanup']='context manager removes only its owned copy'

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--evidence',type=Path,required=True)
    args=parser.parse_args();report={'invocation':__import__('sys').argv}
    try: qualify(report);code=0
    except Exception as error: report['setup_failure']=repr(error);code=2
    report['exit_code']=code
    args.evidence.parent.mkdir(parents=True,exist_ok=True)
    args.evidence.write_text(json.dumps(report,indent=2)+'\n')
    print('CANONICAL',code,'artifacts',len(report.get('artifacts',{})),
          'controls',len(report.get('negative_controls',[])),report.get('setup_failure',''))
    return code
if __name__=='__main__': raise SystemExit(main())
