#!/usr/bin/env python3
"""Harness controls; bounded owned children and private fixture sockets only."""
import json
import unittest
import os
import sys
import subprocess
from unittest.mock import patch, Mock
from build import SetupFailure
from run_contract import parse_result, ResultFailure
import run_private
import tempfile
from pathlib import Path
from contextlib import redirect_stdout
from io import StringIO
from run_private import refused, validate_host_inventory, Managed, MissingPrimary, FixtureFailure, measure_boundary
from outcomes import aggregate, host_outcome
from integration import adapter_contract as adapters

class HarnessControls(unittest.TestCase):
    good='PASS\ta\nPASS\tb\nSUMMARY\tpass=2\tfail=0\tmissing=0\n'
    def test_positive_complete(self):
        cases,counts,_=parse_result(self.good,['a','b'],0)
        self.assertEqual(counts['PASS'],2)
    def test_missing_case(self):
        with self.assertRaisesRegex(ResultFailure,'missing-or-extra-case-evidence'):
            parse_result(self.good.replace('PASS\tb\n',''),['a','b'],0)
    def test_duplicate_case(self):
        with self.assertRaisesRegex(ResultFailure,'duplicate-case-evidence'):
            parse_result(self.good.replace('PASS\tb','PASS\ta'),['a','b'],0)
    def test_missing_summary(self):
        with self.assertRaisesRegex(ResultFailure,'missing-or-duplicate-summary-evidence'):
            parse_result('PASS\ta\nPASS\tb\n',['a','b'],0)
    def test_false_green_exit(self):
        with self.assertRaisesRegex(ResultFailure,'exit-code-outcome-mismatch'):
            parse_result('MISSING_PRIMARY\ta\nSUMMARY\tpass=0\tfail=0\tmissing=1\n',['a'],0)
    def test_failure_dominates_missing_exit(self):
        mixed='FAIL\ta\tbroken\nMISSING_PRIMARY\tb\nSUMMARY\tpass=0\tfail=1\tmissing=1\n'
        parse_result(mixed,['a','b'],1)
        with self.assertRaisesRegex(ResultFailure,'exit-code-outcome-mismatch'):
            parse_result(mixed,['a','b'],3)
    def test_bad_counts(self):
        with self.assertRaisesRegex(ResultFailure,'summary-count-mismatch'):
            parse_result(self.good.replace('pass=2','pass=1'),['a','b'],0)
    def test_empty_evidence(self):
        with self.assertRaisesRegex(ResultFailure,'missing-or-extra-case-evidence'):
            parse_result('',[],0)
    def test_size_resource_refusal_not_boundary(self):
        with self.assertRaisesRegex(AssertionError,'stable-refusal'):
            refused({'status':'IoError','attempted':True,'returned':None,'errno':105,'requested':42},'TooLarge',90,42,('MessageSize',))
    def test_missing_host_family(self):
        with self.assertRaisesRegex(AssertionError,'permanent-host-inventory-mismatch'):
            validate_host_inventory(['pressure'],['pressure','restart'])
    def test_duplicate_host_family(self):
        with self.assertRaisesRegex(AssertionError,'permanent-host-inventory-mismatch'):
            validate_host_inventory(['pressure','pressure'],['pressure'])
    def test_explicit_red_is_red(self):
        _,counts,_=parse_result('MISSING_PRIMARY\ta\nSUMMARY\tpass=0\tfail=0\tmissing=1\n',['a'],3)
        self.assertEqual(counts['MISSING_PRIMARY'],1)

    def test_semantic_aggregation_all_combinations(self):
        # Includes direct runtime and command-aggregator siblings, in both orders.
        for codes,want in [([1,3],1),([3,1],1),([2,3],2),([3,0],3),([0,0],0),([-9,3],1),([7,0],1),([],2),([1,2,3],2)]:
            with self.subTest(codes=codes): self.assertEqual(aggregate(codes),want)
        self.assertEqual(host_outcome(['FAIL','MISSING_PRIMARY']),1)
        self.assertEqual(host_outcome(['SETUP_FAILURE','MISSING_PRIMARY']),2)
        self.assertEqual(host_outcome(['UNRECOGNIZED','PASS']),1)

    def test_managed_refusal_evidence_and_length_fire(self):
        good={'status':'TooLarge','attempted':True,'returned':None,'requested':42,
              'stage':'Send','socket_error':'MessageSize','reported_native':'observational'}
        refused(good,'TooLarge',90,42,('MessageSize',))
        for changes,assertion in [({'socket_error':'WouldBlock'},'refusal-managed-enum'),({'requested':41},'refusal-requested-bytes')]:
            with self.subTest(changes=changes),self.assertRaisesRegex(AssertionError,assertion):
                refused(dict(good,**changes),'TooLarge',90,42,('MessageSize',))

    def test_boundary_resource_failure_retains_attempt_without_retry(self):
        probes=[]
        with patch('run_private.Native.size',return_value={'status':'IoError','requested':2097152,'attempted':True,'returned':None,'errno':105}) as size:
            with self.assertRaisesRegex(SetupFailure,'size probe invalidated'): measure_boundary(probes)
        self.assertEqual(size.call_count,1)
        self.assertEqual(probes[0]['result']['errno'],105)

    def child(self,behavior):
        code=('import sys,time\nmode=sys.argv[1]\n'
              'print("MISSING_PRIMARY\\tPHASE3_PRIMARY_ABSENT: UnixDatagramTransport" if mode.startswith("absent") else "OPEN\\tOK",flush=True)\n'
              'if mode.startswith("absent"): sys.exit(3 if mode=="absent3" else 7)\n'
              'sys.stdin.readline()\n'
              'if mode=="hang": time.sleep(30)\n'
              'sys.exit(7 if mode=="bad" else 0)\n')
        return [sys.executable,'-B','-c',code,behavior]

    def test_child_normal_completion(self):
        child=Managed('/unused',self.child('normal'),dict(os.environ),'shadow',stop_timeout=.2)
        child.stop();self.assertEqual(child.p.returncode,0);child.stop()

    def test_child_nonzero_and_forced_kill_fail(self):
        for behavior,assertion in [('bad','exit=7'),('hang','forced=True')]:
            with self.subTest(behavior=behavior):
                child=Managed('/unused',self.child(behavior),dict(os.environ),'shadow',stop_timeout=.2)
                with self.assertRaisesRegex(FixtureFailure,assertion): child.stop()
                self.assertIsNotNone(child.p.poll());self.assertTrue(child.closed)

    def test_child_constructor_absence_exit_is_checked(self):
        for behavior,error in [('absent3',MissingPrimary),('absent7',FixtureFailure)]:
            with self.subTest(behavior=behavior):
                child=Managed.__new__(Managed)
                with self.assertRaises(error): child.__init__('/unused',self.child(behavior),dict(os.environ),'primary',stop_timeout=.2)
                self.assertIsNotNone(child.p.poll());self.assertTrue(child.closed)

    def test_child_cleanup_preserves_primary_failure_evidence(self):
        child=Managed('/unused',self.child('bad'),dict(os.environ),'shadow',stop_timeout=.2)
        with self.assertRaisesRegex(FixtureFailure,'original-assertion.*managed-completion') as caught:
            child.finish(AssertionError('original-assertion'))
        self.assertIsInstance(caught.exception.__cause__,AssertionError)

    def test_adapter_binding_selects_the_production_policy_only(self):
        # The on-disk binding drives the real Qud adapter for the production
        # policy; any other policy is explicitly absent, never emulated.
        self.assertEqual(adapters.PRODUCTION_POLICY,'next-publication')
        with self.assertRaisesRegex(adapters.IntegrationAbsent,'PRODUCTION_POLICY_IS_NEXT_PUBLICATION'):
            adapters.bind_adapter('/private/unused',adapters.OpenScript([]),lambda message:None,'restart-only')

    def test_terminal_adapter_cleanup_control_matrix(self):
        # Test-only stand-in exercises the definitions under both policies
        # without the driver; the real binding is adapter_contract.py's own run.
        class StandIn:
            def __init__(self,path,factory,warn,policy,cleanup):
                self.path,self.factory,self.warn,self.policy,self.cleanup=path,factory,warn,policy,cleanup
                self.transport=None;self.terminal=False;self.committed=0;self.warned=False
            def publish(self,text):
                if self.terminal and self.policy=='restart-only': return False
                if self.transport is None:self.transport=self.factory.open(self.path)
                try: outcome=self.transport.send(text.encode())
                except adapters.InjectedFault: outcome='Closed'
                if outcome=='Closed':
                    if not self.warned:self.warn('failed');self.warned=True
                    for entry in self.cleanup:
                        try:getattr(self.transport,entry)()
                        except adapters.InjectedFault:pass
                    self.transport=None;self.terminal=True;return False
                if outcome=='Accepted':self.committed+=1;self.warned=False;return True
                return False
        for policy in ('next-publication','restart-only'):
            for entries in (('close',),('dispose',),(),('close','dispose'),('close','close'),('dispose','dispose')):
                with patch.object(adapters,'bind_adapter',side_effect=lambda p,f,w,policy:StandIn(p,f,w,policy,entries)):
                    terminal=[(n,b) for n,b in adapters.cases(policy) if n.startswith('terminal.')]
                    self.assertEqual(len(terminal),6)
                    for name,body in terminal:
                        with self.subTest(policy=policy,entries=entries,case=name):
                            if len(entries)==1:body()
                            else:
                                with self.assertRaisesRegex(AssertionError,'terminal-exactly-one-public-cleanup-entry'):body()

    def test_host_negative_failure_categories(self):
        for error,expected in [(AssertionError('negative-survived:probe'),1),(FixtureFailure('child-exit=7'),1),
                               (subprocess.CalledProcessError(7,['owned-child']),1),(SetupFailure('fixture-unavailable'),2)]:
            with self.subTest(error=error), tempfile.TemporaryDirectory(prefix='rsp-classify-') as temporary:
                evidence=Path(temporary)/'result.json'
                with patch.object(run_private,'negative_controls',side_effect=error),patch.object(sys,'argv',['run_private.py','--mode','negative','--evidence',str(evidence)]),redirect_stdout(StringIO()):
                    self.assertEqual(run_private.main(),expected)
                result=json.loads(evidence.read_text())
                self.assertEqual(result['exit_code'],expected)
                self.assertIn(str(error),json.dumps(result))
                self.assertEqual(aggregate([expected,3]),expected)

    def test_dependent_native_classification_actual_runner(self):
        required=json.loads((Path(run_private.__file__).parent/'required-host-checks.json').read_text())
        for error,status,expected in [(AssertionError('receiver-exact-datagram-bytes'),'FIXTURE_FAILURE',1),
                                      (SetupFailure('fixture-unavailable'),'SETUP_FAILURE',2)]:
            with self.subTest(status=status),tempfile.TemporaryDirectory(prefix='rsp-dependent-') as temporary:
                body=Mock(side_effect=error)
                evidence=Path(temporary)/'result.json'
                with patch.object(run_private,'measure_boundary',return_value={}),patch.object(run_private,'cases',return_value=[(name,body) for name in required]),patch.object(run_private,'build',return_value=([],{},{})),patch.object(sys,'argv',['run_private.py','--mode','shadow','--runtime','all','--evidence',str(evidence)]),redirect_stdout(StringIO()):
                    self.assertEqual(run_private.main(),expected)
                result=json.loads(evidence.read_text())
                self.assertEqual(result['counts'],{status:3*len(required)})
                self.assertEqual(result['setup_failures'],[])
                self.assertEqual(body.call_count,len(required))
                for row in result['results']:
                    self.assertIn(str(error),row['error'])
                    if row['runtime']!='native':self.assertIn('dependent-native-control-failed',row['error'])
                self.assertEqual(aggregate([result['exit_code'],3]),expected)

    def test_fixture_external_removal_preserves_body_and_removes_root(self):
        primary=AssertionError('sender-preserves-receiver-inode')
        with self.assertRaisesRegex(FixtureFailure,'primary=.*sender-preserves-receiver-inode.*cleanup=.*cleanup-refused') as caught:
            with run_private.fixture() as owned:
                path=owned.path();owned.bind(path)
                os.unlink(path)  # external removal: leave the ownership registry intact
                raise primary
        self.assertIs(caught.exception.__cause__,primary)
        self.assertFalse(owned.root.exists())
        self.assertTrue(owned.cleaned)
        self.assertIn(path,str(caught.exception))

    def test_python_108_refusal_is_specific(self):
        observed=run_private.path_case(run_private.Native,108,'a')
        self.assertTrue(observed['python_client_refuses_108'])
        self.assertIsNone(observed['errno']);self.assertIn('too long',observed['message'])
        def wrong_refusal(path):
            child=run_private.Native(path)
            child.s=Mock(wraps=child.s)
            child.s.sendto.side_effect=OSError(2,'No such file or directory')
            return child
        with self.assertRaisesRegex(AssertionError,'python-client-108-expected-refusal'):
            run_private.path_case(wrong_refusal,108,'a')

    def test_adapter_repeated_open_controls(self):
        self.adapter_controls(lambda n:n.startswith('open.'),('none','suppress-open','changed-path'),
                              'repeated-open-exact-same-path',expected_cases=5)

    def test_fault_control_qualification_preserves_setup_status(self):
        import run_fault_controls
        with tempfile.TemporaryDirectory(prefix='rsp-control-setup-') as temporary:
            with patch.object(run_fault_controls,'execute_commands',return_value=2),patch.object(sys,'argv',['run_fault_controls.py','--evidence-dir',temporary]),redirect_stdout(StringIO()):
                self.assertEqual(run_fault_controls.main(),2)
            result=json.loads((Path(temporary)/'fault-controls.json').read_text())
            self.assertEqual(result['exit_code'],2)
            self.assertIn('control-toolchain-or-fixture-unavailable',result['error'])

    def test_adapter_old_transport_controls(self):
        self.adapter_controls(lambda n:n.startswith('terminal.') or n=='warning.successful-open-does-not-reset',
                              ('none','reuse-old'),'restart-only-no-old-transport-send',expected_cases=7,policies=('restart-only',))
        self.adapter_controls(lambda n:n=='warning.successful-open-does-not-reset',('none','late-old'),
                              'warning-no-late-old-transport-reuse',expected_cases=1,policies=('next-publication',))

    def test_adapter_combined_cleanup_controls(self):
        self.adapter_controls(lambda n:n=='operation-and-cleanup-combined',('none','repeat-close','alternate-dispose'),
                              'terminal-exactly-one-public-cleanup-entry',expected_cases=1)

    def test_adapter_owner_shutdown_controls(self):
        # Stand-ins for the owner-shutdown definitions. Each
        # fault is one way an adapter could leak past its owner's cleanup and
        # must trip the named assertion. Production policy only; the definitions
        # are policy-neutral and the real binding is adapter_contract.py's run.
        class StandIn:
            def __init__(self,path,factory,warn,fault):
                self.path,self.factory,self.warn,self.fault=path,factory,warn,fault
                self.transport=None;self.old=None;self.committed=0;self.warned=False;self.closed=False;self.cleanups=0
            def publish(self,text):
                if self.closed and self.fault!='reopen':
                    if self.fault=='resend':self.old.send(text.encode())
                    if self.fault=='undo-commit':self.committed=0
                    if not self.warned or self.fault=='warn-twice':self.warn('sender shut down');self.warned=True
                    return False
                if self.transport is None:self.transport=self.factory.open(self.path)
                if self.transport.send(text.encode())=='Accepted':self.committed+=1;self.warned=False;return True
                return False
            def cleanup(self,entry):
                self.closed=True;self.cleanups+=1
                if self.transport is not None:self.old,self.transport=self.transport,None
                if self.old is not None and (self.cleanups==1 or self.fault=='double-cleanup'):getattr(self.old,entry)()
                return True
            def close(self):return self.cleanup('close')
            def dispose(self):return self.cleanup('dispose')
        for fault,assertion,only in [('none',None,None),('reopen','unexpected-extra-open',None),
                                     ('warn-twice','publication-after-owner-cleanup-warns-once',None),
                                     ('resend','unexpected-extra-send-or-retry|no-send-after-owner-cleanup','accepted-first'),
                                     ('undo-commit','owner-cleanup-keeps-commit-and-latch','accepted-first'),
                                     ('double-cleanup','repeated-owner-cleanup-no-second-public-call','accepted-first')]:
            with patch.object(adapters,'bind_adapter',side_effect=lambda p,f,w,policy:StandIn(p,f,w,fault)):
                selected=[(n,b) for n,b in adapters.cases('next-publication') if n.startswith('shutdown.') and (only is None or n.endswith(only))]
                self.assertEqual(len(selected),4 if only is None else 2)
                for name,body in selected:
                    with self.subTest(fault=fault,case=name):
                        if assertion is None:body()
                        else:
                            with self.assertRaisesRegex(AssertionError,assertion):body()

    def adapter_controls(self,select,faults,assertion,expected_cases,policies=('next-publication','restart-only')):
        # Stand-ins are scoped to this harness; the real binding is not used here.
        class StandIn:
            def __init__(self,path,factory,warn,policy,fault,entry):
                self.path,self.factory,self.warn,self.policy,self.fault,self.entry=path,factory,warn,policy,fault,entry
                self.transport=None;self.old=None;self.terminal=False;self.committed=0;self.warned=False
            def warning(self):
                if not self.warned:self.warn('failed');self.warned=True
            def publish(self,text):
                if self.terminal and self.policy=='restart-only':
                    if self.fault=='reuse-old':self.old.send(text.encode())
                    return False
                if self.fault=='late-old' and self.old is not None and text=='later':self.old.send(text.encode())
                if self.transport is None:
                    if self.fault=='suppress-open' and self.factory.calls:return False
                    path=self.path+('/changed' if self.fault=='changed-path' and self.factory.calls else '')
                    try: candidate=self.factory.open(path)
                    except adapters.InjectedFault:self.warning();return False
                    if not isinstance(candidate,adapters.TransportScript):self.warning();return False
                    self.transport=candidate
                try:outcome=self.transport.send(text.encode())
                except adapters.InjectedFault:outcome='Closed'
                if outcome=='Closed':
                    self.warning();self.old=self.transport
                    try:getattr(self.old,self.entry)()
                    except adapters.InjectedFault:pass
                    self.transport=None;self.terminal=True;return False
                if outcome=='Accepted':self.committed+=1;self.warned=False;return True
                self.warning();return False
            def close(self):
                if self.fault=='repeat-close':
                    try:self.old.close()
                    except adapters.InjectedFault:pass
                return False
            def dispose(self):
                if self.fault=='alternate-dispose':
                    try:self.old.dispose()
                    except adapters.InjectedFault:pass
                return False
        for policy in policies:
            for entry in ('close','dispose'):
                for fault in faults:
                    with patch.object(adapters,'bind_adapter',side_effect=lambda p,f,w,policy:StandIn(p,f,w,policy,fault,entry)):
                        selected=[(n,b) for n,b in adapters.cases(policy) if select(n)]
                        self.assertEqual(len(selected),expected_cases)
                        for name,body in selected:
                            with self.subTest(policy=policy,entry=entry,fault=fault,case=name):
                                if fault=='none':body()
                                else:
                                    with self.assertRaisesRegex(AssertionError,assertion):body()

if __name__=='__main__': unittest.main(verbosity=2)
