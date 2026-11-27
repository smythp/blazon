#!/usr/bin/env python3
"""Primary stays red. Exit 3 means explicit absent behavior, 2 setup, 1 assertion."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from build import build, SetupFailure
from outcomes import aggregate
TEST_TIMEOUT = 45

class ResultFailure(AssertionError):
    """A broken check/result, not an unavailable toolchain or fixture."""
    pass

def parse_result(stdout, expected, exit_code):
    lines=stdout.splitlines()
    cases=[line.split('\t') for line in lines if line.startswith(('PASS\t','FAIL\t','MISSING_PRIMARY\t'))]
    names=[c[1] for c in cases]
    if len(set(names)) != len(names): raise ResultFailure('duplicate-case-evidence')
    if set(names)!=set(expected) or not names: raise ResultFailure('missing-or-extra-case-evidence')
    summaries=[line for line in lines if line.startswith('SUMMARY\t')]
    if len(summaries)!=1: raise ResultFailure('missing-or-duplicate-summary-evidence')
    counts={state:sum(c[0]==state for c in cases) for state in ['PASS','FAIL','MISSING_PRIMARY','KILLED']}
    wanted=f"SUMMARY\tpass={counts['PASS']}\tfail={counts['FAIL']}\tmissing={counts['MISSING_PRIMARY']}"
    if summaries[0]!=wanted: raise ResultFailure('summary-count-mismatch')
    expected_exit=1 if counts['FAIL'] else 3 if counts['MISSING_PRIMARY'] else 0
    if exit_code!=expected_exit: raise ResultFailure('exit-code-outcome-mismatch')
    return cases,counts,summaries[0]

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--runtime', choices=['all','mono','net8'], default='all')
    ap.add_argument('--mode', choices=['primary','shadow','negative'], default='primary')
    ap.add_argument('--evidence', type=Path)
    args=ap.parse_args()
    results=[]
    with tempfile.TemporaryDirectory(prefix='rsp-sender-build-') as tmp:
        for runtime in ['mono','net8'] if args.runtime=='all' else [args.runtime]:
            meta={};p=None;testing=False
            try:
                command, env, meta=build(runtime,tmp, origin_control=args.mode=='negative')
                listed=subprocess.run(command+['list'],env=env,capture_output=True,text=True,timeout=10)
                expected=[line.split('\t')[1] for line in listed.stdout.splitlines() if line.startswith('CASE\t')]
                if listed.returncode or not expected or len(expected)!=len(set(expected)):
                    p=listed
                    raise ResultFailure('case-inventory-invalid')
                required=json.loads((Path(__file__).resolve().parent/'required-contract-cases.json').read_text())
                if set(expected)!=set(required): raise ResultFailure('permanent-contract-inventory-mismatch')
                cmd=command+[args.mode]
                testing=True
                p=subprocess.run(cmd,env=env,capture_output=True,text=True,timeout=TEST_TIMEOUT)
                lines=p.stdout.splitlines()
                if args.mode=='negative':
                    cases=[line.split('\t') for line in lines if line.startswith('KILLED\t')]
                    required_controls={'accept-short','empty-noop','allow-nul','allow-long','leave-blocking','retry-wouldblock','close-twice','retain-copy','retain-wrapped-copy','false-missing-origin','routed-false-missing-origin','rethrow-origin-preserved','guard-fileinfo','guard-directoryinfo','guard-filestream','guard-streamreader','guard-native','guard-close-timeout','guard-spinwait','guard-spinlock','platform-query-order'}
                    required_controls.update('recognized-close-'+kind+'-'+str(exception) for kind in ('code','stage') for exception in (0,1))
                    required_controls.update(('terminal-on-pnse','null-message-evidence','clean-closed-evidence'))
                    if p.returncode or len(cases)!=len(required_controls) or {c[1] for c in cases}!=required_controls or lines[-1]!=f'SUMMARY\tnegative={len(required_controls)}\tkilled={len(required_controls)}':
                        raise ResultFailure('negative-control-failed-or-incomplete')
                    counts={'KILLED':len(required_controls)}
                else:
                    cases,counts,_=parse_result(p.stdout,expected,p.returncode)
                result=dict(meta,command=cmd,exit_code=p.returncode,counts=counts,cases=cases,stderr=p.stderr,summary=lines[-1])
                print(runtime,args.mode,'exit',p.returncode,counts)
                for case in cases:
                    if case[0] in ('FAIL','KILLED'): print('\t'.join(case))
                if p.stderr: print(p.stderr)
            except (ResultFailure,SetupFailure,subprocess.TimeoutExpired,OSError) as e:
                code=1 if isinstance(e,ResultFailure) or (testing and isinstance(e,subprocess.TimeoutExpired)) else 2
                result=dict(meta,runtime=runtime,exit_code=code)
                result['failure' if code==1 else 'setup_failure']=str(e)
                if p is not None:
                    result['child_evidence']={'exit_code':p.returncode,'stdout':p.stdout,'stderr':p.stderr}
                if isinstance(e,subprocess.TimeoutExpired):
                    result['command']=e.cmd
                    result['partial_stdout']=e.stdout.decode('utf-8','replace') if isinstance(e.stdout,bytes) else e.stdout or ''
                    result['partial_stderr']=e.stderr.decode('utf-8','replace') if isinstance(e.stderr,bytes) else e.stderr or ''
                print('FAIL' if code==1 else 'SETUP_FAILURE',runtime,str(e))
                if p is not None: print(p.stdout+p.stderr)
            results.append(result)
    if args.evidence:
        args.evidence.parent.mkdir(parents=True,exist_ok=True)
        args.evidence.write_text(json.dumps({'mode':args.mode,'results':results,'temporary_build_cleanup':True,'invocation':__import__('sys').argv},indent=2)+'\n')
    return aggregate(r['exit_code'] for r in results)
if __name__=='__main__': raise SystemExit(main())
