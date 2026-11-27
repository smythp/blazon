#!/usr/bin/env python3
"""Run focused author evidence, retaining actual exits.

This orchestrates tests, not agents. No package install, no production imports,
no game process, no persistent caches. Exit 3 for missing primary/integration;
exit 2 for setup failure; exit 1 for unexpected assertion; never returns a false 0.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import argparse
import hashlib
from outcomes import aggregate
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--evidence-dir',type=Path,required=True)
    evidence_dir=parser.parse_args().evidence_dir.resolve()
    evidence_dir.mkdir(parents=True,exist_ok=True)
    commands=[
        ('canonical',['qualify_projects.py','--evidence',str(evidence_dir/'canonical.json')]),
        ('shadow',['run_contract.py','--mode','shadow','--runtime','all','--evidence',str(evidence_dir/'shadow.json')]),
        ('negative-shadow',['run_contract.py','--mode','negative','--runtime','all','--evidence',str(evidence_dir/'negative-shadow.json')]),
        ('primary',['run_contract.py','--mode','primary','--runtime','all','--evidence',str(evidence_dir/'primary.json')]),
        ('negative-host',['run_private.py','--mode','negative','--evidence',str(evidence_dir/'negative-host.json')]),
        ('host-shadow',['run_private.py','--mode','shadow','--runtime','all','--evidence',str(evidence_dir/'host-shadow.json')]),
        ('host-primary',['run_private.py','--mode','primary','--runtime','all','--evidence',str(evidence_dir/'host-primary.json')]),
        ('harness',['test_harness.py']),
        ('integration',['integration/adapter_contract.py','--policy','next-publication','--evidence',str(evidence_dir/'integration.json')]),
    ]
    return execute_commands(commands,evidence_dir)

def execute_commands(commands,evidence_dir,source_root=ROOT):
    """Shared actual command runner; focused controls supply only owned commands."""
    evidence_dir.mkdir(parents=True,exist_ok=True)
    source_root=Path(source_root).resolve()
    source_tests=source_root/'tests/unix-datagram'
    results=[]
    for name,args in commands:
        command=[sys.executable,'-B',str(source_tests/args[0])]+args[1:]
        print('RUN',name,flush=True)
        try:
            p=subprocess.run(command,cwd=source_root,env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'),capture_output=True,text=True,timeout=180)
            row={'name':name,'command':command,'exit_code':p.returncode,'stdout':p.stdout,'stderr':p.stderr}
        except subprocess.TimeoutExpired as e:
            row={'name':name,'command':command,'exit_code':2,'setup_failure':'external author verification deadline exceeded', 'stdout':str(e.stdout or ''),'stderr':str(e.stderr or '')}
        except OSError as e:
            row={'name':name,'command':command,'exit_code':2,'setup_failure':repr(e)}
        results.append(row)
        (evidence_dir/(name+'.command.json')).write_text(json.dumps(row,indent=2)+'\n')
        print('EXIT',name,row['exit_code'],flush=True)
    codes=[r['exit_code'] for r in results]
    exit_code=aggregate(codes)
    sources={str(p.relative_to(source_root)):hashlib.sha256(p.read_bytes()).hexdigest()
             for base in (source_root/'libraries/unix-datagram',source_tests) for p in sorted(base.rglob('*'))
             if p.is_file() and not any(part in ('bin','obj','__pycache__') for part in p.parts)}
    (evidence_dir/'source-manifest.json').write_text(json.dumps({'source_root':str(source_root),'sources':sources},indent=2)+'\n')
    (evidence_dir/'commands.json').write_text(json.dumps({'results':[{k:v for k,v in r.items() if k not in ('stdout','stderr')} for r in results],'exit_code':exit_code},indent=2)+'\n')
    return exit_code
if __name__=='__main__': raise SystemExit(main())
