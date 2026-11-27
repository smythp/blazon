#!/usr/bin/env python3
"""Compiled API corruptions and survived-detector regressions in owned copies.

No primary behavior mutation: only declarations and test-only detectors change.
Uses the actual command aggregator with a bounded selection, never host size or
pressure. Every expected failure's raw child evidence remains available.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from build import ROOT, SetupFailure
from verify_candidate import execute_commands

def require(value,message):
    if not value: raise AssertionError(message)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--evidence-dir',type=Path,required=True)
    parser.add_argument('--runtime',choices=('all','mono','net8'),default='all')
    parser.add_argument('--accounting-only',action='store_true')
    args=parser.parse_args();evidence=args.evidence_dir.resolve();evidence.mkdir(parents=True,exist_ok=True)
    report={'invocation':sys.argv,'interpreter':sys.version,'controls':[],
            'scope':'private copied declaration/detector corruptions; not primary mutation kills; no size or pressure'}
    runtimes=['mono','net8'] if args.runtime=='all' else [args.runtime]
    authoritative={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
                   for base in (ROOT/'libraries/unix-datagram',ROOT/'tests/unix-datagram')
                   for p in base.rglob('*') if p.is_file() and not any(x in ('bin','obj','__pycache__') for x in p.parts)}
    try:
        with tempfile.TemporaryDirectory(prefix='rsp-fault-controls-') as temporary:
            root=Path(temporary)
            for relative in ('libraries/unix-datagram','tests/unix-datagram'):
                shutil.copytree(ROOT/relative,root/relative,ignore=shutil.ignore_patterns('bin','obj','__pycache__'))
            tests=root/'tests/unix-datagram';library=root/'libraries/unix-datagram/Contract.cs'
            original=library.read_text()
            def run(name,script,arguments):
                target=evidence/name
                result_path=target/'result.json'
                code=execute_commands([(name,[str(tests/script)]+arguments+['--evidence',str(result_path)]),
                    ('expected-absent',[str(tests/'integration/adapter_contract.py'),'--policy','restart-only'])],target,source_root=root)
                if code==2: raise SetupFailure('control-toolchain-or-fixture-unavailable:'+name)
                require(code==1,'actual-aggregate-must-retain-failure:'+name)
                results=json.loads(result_path.read_text())
                manifest=json.loads((target/'source-manifest.json').read_text())
                changed={path:hashlib.sha256((root/path).read_bytes()).hexdigest() for path,digest in authoritative.items()
                         if hashlib.sha256((root/path).read_bytes()).hexdigest()!=digest}
                require(bool(changed),'control-must-change-copied-source:'+name)
                require(manifest['source_root']==str(root) and all(manifest['sources'].get(path)==digest for path,digest in changed.items()),'copied-source-provenance:'+name)
                require(all(hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==digest for path,digest in authoritative.items()),'authoritative-source-unchanged:'+name)
                report['controls'].append({'name':name,'aggregate_exit':code,'result':str(result_path),
                                           'changed_sources':changed,'authoritative_sources_unchanged':True})
                return results
            def managed_rows(result):
                rows=result['results']
                require(len(rows)==len(runtimes) and {row['runtime'] for row in rows}==set(runtimes),'exact-control-runtime-inventory')
                return rows
            variants=[
                ('api-public-field','private UnixDatagramTransport()', 'public object BorrowedSocket; private UnixDatagramTransport()','api-no-public-fields'),
                ('api-public-property','private UnixDatagramTransport()', 'public object BorrowedEndpoint { get { return null; } } private UnixDatagramTransport()','api-no-transport-properties'),
                ('api-overload','private UnixDatagramTransport()', 'public SendResult Send(string message) { throw Missing(); } private UnixDatagramTransport()','api-transport-signatures'),
                ('api-result-method','public sealed class SendResult\n    {','public sealed class SendResult\n    { public object BorrowedHandle() { return null; }','api-carrier-methods'),
                ('api-result-property','public sealed class SendResult\n    {','public sealed class SendResult\n    { public object BorrowedHandle { get { return null; } }','api-carrier-properties'),
                ('api-exported-type','public enum SendStatus','public sealed class LeakedHandle { }\n    public enum SendStatus','api-exported-types'),
                ('api-public-injection','internal interface IPlatformQuery','public interface IPlatformQuery','api-exported-types'),
                ('api-enum-member','enum SendStatus { Accepted, Refused }','enum SendStatus { Accepted, Refused, Leaked }','api-enum-members'),
            ]
            if not args.accounting_only:
                for name,before,after,assertion in variants:
                    require(original.count(before)==1,'unique-api-control-anchor:'+name)
                    changed=original.replace(before,after,1);library.write_text(changed)
                    try:
                        result=run(name,'run_contract.py',['--mode','shadow','--runtime',args.runtime])
                        for row in managed_rows(result):
                            failures=[case for case in row.get('cases',[]) if case[0]=='FAIL']
                            require(row['runtime'] in runtimes and row['exit_code']==1 and row['counts']['PASS']==322 and
                                    len(failures)==1 and failures[0][1]=='api.immutable-private-surface' and assertion in failures[0][2],
                                    'api-control-wrong-result:'+name+':'+str(row))
                        report['controls'][-1].update(assertion=assertion,mutated_source_sha256=hashlib.sha256(changed.encode()).hexdigest(),cases_per_runtime={'PASS':322,'FAIL':1})
                    finally: library.write_text(original)
            shadow=tests/'Shadow.cs';source=shadow.read_text()
            require(source.count('mutation == "accept-short" &&')==1,'unique-survival-anchor')
            shadow.write_text(source.replace('mutation == "accept-short" &&','mutation == "disabled-accept-short" &&',1))
            try:
                result=run('compiled-survived','run_contract.py',['--mode','negative','--runtime',args.runtime])
                for row in managed_rows(result):
                    require(row['exit_code']==1 and row['child_evidence']['exit_code']==1 and
                            'negative-control-survived:accept-short' in row['child_evidence']['stderr'],'compiled-survival-lost')
            finally:shadow.write_text(source)
            # Split detector survives with the mutation removed: real, private
            # datagrams, first control only; no fill/pressure branch is reached.
            host=tests/'run_private.py';source=host.read_text()
            require(source.count("self.mutation=='split' and")==1,'unique-host-survival-anchor')
            host.write_text(source.replace("self.mutation=='split' and","self.mutation=='disabled-split' and",1))
            try:
                result=run('host-survived','run_private.py',['--mode','negative'])
                require(result['exit_code']==1 and result['counts']=={'FAIL':1} and not result['setup_failures'] and
                        'negative-survived:split-datagram' in result['results'][0]['error'],'host-survival-lost')
            finally:host.write_text(source)
            # An unexpected negative child exit is not toolchain unavailability.
            program=tests/'Program.cs';source=program.read_text()
            require(source.count('if(args[0]=="negative")return Negative();')==1,'unique-child-exit-anchor')
            program.write_text(source.replace('if(args[0]=="negative")return Negative();','if(args[0]=="negative"){Console.Error.WriteLine("OWNED_UNEXPECTED_EXIT_7");return 7;}',1))
            try:
                result=run('compiled-unexpected-exit','run_contract.py',['--mode','negative','--runtime',args.runtime])
                for row in managed_rows(result):
                    require(row['exit_code']==1 and row['child_evidence']['exit_code']==7 and
                            'OWNED_UNEXPECTED_EXIT_7' in row['child_evidence']['stderr'],'unexpected-exit-lost')
            finally:program.write_text(source)
            # Real compiled children hang after a full summary or partial
            # inventory. Only the private runner's bound is shortened; the
            # actual subprocess timeout and command aggregator are exercised.
            runner=tests/'run_contract.py';runner_source=runner.read_text()
            require(runner_source.count('TEST_TIMEOUT = 45')==1,'unique-test-timeout-anchor')
            runner.write_text(runner_source.replace('TEST_TIMEOUT = 45','TEST_TIMEOUT = 5',1))
            try:
                for name,anchor,replacement,complete in [
                    ('complete-summary-hang','return fail>0?1:missing>0?3:0;',
                     'Console.Out.Flush();Console.Error.WriteLine("OWNED_COMPLETE_HANG");Thread.Sleep(Timeout.Infinite);return fail>0?1:missing>0?3:0;',True),
                    ('partial-inventory-hang','int pass=0,fail=0,missing=0;',
                     'Console.WriteLine("PASS\\tpath.null");Console.Out.Flush();Console.Error.WriteLine("OWNED_PARTIAL_HANG");Thread.Sleep(Timeout.Infinite);int pass=0,fail=0,missing=0;',False)]:
                    require(source.count(anchor)==1,'unique-hang-anchor:'+name)
                    program.write_text(source.replace(anchor,replacement,1))
                    try:
                        result=run(name,'run_contract.py',['--mode','shadow','--runtime',args.runtime])
                        for row in managed_rows(result):
                            require(row['exit_code']==1 and 'failure' in row and 'setup_failure' not in row and
                                    'PASS\tpath.null' in row['partial_stdout'] and
                                    ('SUMMARY\tpass=323\tfail=0\tmissing=0' in row['partial_stdout'])==complete and
                                    ('OWNED_COMPLETE_HANG' if complete else 'OWNED_PARTIAL_HANG') in row['partial_stderr'],
                                    'actual-conformance-timeout-evidence:'+name)
                    finally:program.write_text(source)
            finally:runner.write_text(runner_source)
        report['exit_code']=0
    except Exception as error:
        report.update(exit_code=2 if isinstance(error,(SetupFailure,OSError)) else 1,error=repr(error),traceback=__import__('traceback').format_exc())
    (evidence/'fault-controls.json').write_text(json.dumps(report,indent=2)+'\n')
    print('FAULT_CONTROLS',report['exit_code'],'verified',len(report['controls']),report.get('error',''))
    return report['exit_code']
if __name__=='__main__':raise SystemExit(main())
