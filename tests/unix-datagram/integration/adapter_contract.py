#!/usr/bin/env python3
"""Ordinary adapter acceptance, game-free, bound to the real Qud adapter.

The original sender cases, owner-shutdown cases, and codec byte/refusal cases
all drive
the real tools/qud/mod/blazon/BlazonSender.cs over the real library through
adapter_driver.py, on Mono/net48 and .NET 8, with only the host socket
boundary scripted (adapter_driver.py explains the mechanism). The production
recovery policy is next-publication;
the restart-only run reports INTEGRATION_ABSENT because no adapter with that
policy exists. This suite is adapter containment evidence; it is not library
conformance and not Qud build/harness execution, which stay separate.
"""
import argparse
import importlib.util
import json
from pathlib import Path

PRODUCTION_POLICY = 'next-publication'
SELECTED_RUNTIME = 'mono'

class IntegrationAbsent(NotImplementedError): pass
class PolicyNotSelected(IntegrationAbsent):
    """The production adapter exists; this policy is not the one it implements."""
class InjectedFault(Exception): pass

class TransportScript:
    def __init__(self, outcomes=('Accepted',), close=None, dispose=None):
        self.outcomes=list(outcomes)
        self.close_fault=close
        self.dispose_fault=dispose
        self.sent=[]
        self.close_calls=0
        self.dispose_calls=0
    def send(self,data):
        self.sent.append(bytes(data))
        if not self.outcomes: raise AssertionError('unexpected-extra-send-or-retry')
        outcome=self.outcomes.pop(0)
        if isinstance(outcome,Exception): raise outcome
        return outcome
    def close(self):
        self.close_calls+=1
        if isinstance(self.close_fault,Exception): raise self.close_fault
        return self.close_fault  # None or literal handled failure
    def dispose(self):
        self.dispose_calls+=1
        if self.dispose_fault: raise self.dispose_fault

class OpenScript:
    def __init__(self, outcomes): self.outcomes=list(outcomes);self.calls=[]
    def open(self,path):
        self.calls.append(path)
        if not self.outcomes: raise AssertionError('unexpected-extra-open')
        value=self.outcomes.pop(0)
        if isinstance(value,Exception): raise value
        return value  # TransportScript or literal refusal

def driver():
    spec=importlib.util.spec_from_file_location('adapter_driver',Path(__file__).resolve().parent/'adapter_driver.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

_driver=None
def bind_adapter(path,opener,warn,policy):
    """The real adapter: string/byte publication, codec refusal, cleanup and state.

Publication returns bool and commits exactly once only on Accepted. Codec
refusal is false without Open or Send. close/dispose return the adapter's
contained booleans. warnings reach warn(str). opener is an OpenScript whose
outcomes become the driver's scripted host boundary. Only the production
policy binds; another policy is explicitly absent, not emulated.
"""
    global _driver
    if policy!=PRODUCTION_POLICY:
        raise PolicyNotSelected('PRODUCTION_POLICY_IS_'+PRODUCTION_POLICY.upper().replace('-','_')+': no adapter implements '+policy)
    if _driver is None: _driver=driver()
    return _driver.bind(path,opener,warn,SELECTED_RUNTIME)

def require(value,assertion):
    if not value: raise AssertionError(assertion)

def require_one_cleanup(transport):
    # Ordinary integration may choose either entry. It must call exactly one
    # once, even when cached cleanup throws; no choice is made here.
    require((transport.close_calls,transport.dispose_calls) in ((1,0),(0,1)),
            'terminal-exactly-one-public-cleanup-entry')

def cases(policy):
    result=[]
    def add(name,body): result.append((name,body))
    def create(outcomes,path='/private/owned-by-driver'):
        factory=OpenScript(outcomes);warnings=[]
        adapter=bind_adapter(path,factory,warnings.append,policy)
        return adapter,factory,warnings
    def serialization():
        t=TransportScript(['Accepted']);a,f,w=create([t])
        require(a.publish('{"text":"café 😀"}') is True,'legacy-helper-string-publication')
        expected=b'{"text":"caf\xc3\xa9 \xf0\x9f\x98\x80"}'
        require(t.sent==[expected],'adapter-exact-utf8-payload-bytes')
        require(a.committed==1 and not w,'serialization-acceptance-commit')
    add('serialization.literal-utf8-unchanged',serialization)
    def byte_publication():
        t=TransportScript(['Accepted']);a,f,w=create([t])
        payload=b'{"codec":"bytes"}\x00\xff'
        require(a.publish_bytes(payload) is True,'byte-publication-accepted')
        require(t.sent==[payload],'byte-publication-is-not-reencoded')
        require(a.committed==1 and not a.warned and not w,'byte-publication-commit')
    add('serialization.owned-byte-publication',byte_publication)
    def encoding_refusal_before_open():
        t=TransportScript(['Accepted']);a,f,w=create([t])
        require(a.refuse_encoding('codec.null_argument at $.action') is False,'codec-refusal-false')
        require(not f.calls and not t.sent and a.committed==0,'codec-refusal-no-open-send-commit')
        require(a.warned and len(w)==1 and 'codec.null_argument' in w[0],'codec-refusal-warning')
        require(a.refuse_encoding('codec.size_limit at $') is False,'repeated-codec-refusal-false')
        require(not f.calls and not t.sent and len(w)==1,'repeated-codec-refusal-latched')
        require(a.publish_bytes(b'valid') is True,'valid-byte-publication-after-codec-refusal')
        require(f.calls==['/private/owned-by-driver'] and t.sent==[b'valid'],'valid-after-refusal-opens-once')
        require(a.committed==1 and not a.warned and len(w)==1,'Accepted-clears-codec-refusal-latch')
        require(a.refuse_encoding('codec.cycle at $[0]') is False,'new-codec-refusal-after-Accepted')
        require(len(w)==2 and a.warned and t.sent==[b'valid'],'new-streak-warns-without-send')
    add('codec-refusal.no-transport-and-latch',encoding_refusal_before_open)
    def encoding_refusal_keeps_transport():
        t=TransportScript(['Accepted','Accepted']);a,f,w=create([t])
        require(a.publish_bytes(b'first') is True,'healthy-transport-established')
        require(a.refuse_encoding('codec.unsupported_type at $.x') is False,'in-band-codec-refusal')
        require(t.close_calls==0 and t.dispose_calls==0,'codec-refusal-does-not-retire')
        require(a.publish_bytes(b'second') is True,'healthy-transport-reused-after-refusal')
        require(f.calls==['/private/owned-by-driver'] and t.sent==[b'first',b'second'],'codec-refusal-no-reopen-or-send')
        require(a.committed==2 and not a.warned and len(w)==1,'second-Accepted-clears-refusal')
    add('codec-refusal.healthy-transport-retained',encoding_refusal_keeps_transport)
    def encoding_refusal_preserves_reopen():
        old=TransportScript([InjectedFault('terminal')])
        fresh=TransportScript(['Accepted'])
        a,f,w=create([old,fresh])
        require(a.publish_bytes(b'failed') is False,'terminal-before-codec-refusal')
        require_one_cleanup(old)
        require(a.refuse_encoding('codec.size_limit at $') is False,'codec-refusal-between-terminal-and-reopen')
        require(len(f.calls)==1 and not fresh.sent,'codec-refusal-does-not-consume-reopen')
        require(a.publish_bytes(b'next') is True,'next-valid-publication-reopens')
        require(len(f.calls)==2 and fresh.sent==[b'next'],'reopen-used-by-next-valid-publication')
        require(a.committed==1 and not a.warned and len(w)==1,'terminal-and-codec-refusal-share-latch-until-Accepted')
    add('codec-refusal.terminal-reopen-preserved',encoding_refusal_preserves_reopen)
    def encoding_refusal_after_shutdown():
        t=TransportScript(['Accepted']);a,f,w=create([t])
        require(a.publish_bytes(b'body') is True and a.close() is True,'accepted-then-shutdown')
        require(a.refuse_encoding('codec.null_argument at $') is False,'codec-refusal-after-shutdown-false')
        require(len(f.calls)==1 and t.sent==[b'body'],'codec-refusal-after-shutdown-no-open-send')
        require(t.close_calls==1 and t.dispose_calls==0,'codec-refusal-after-shutdown-no-retirement')
        require(a.committed==1 and a.warned and len(w)==1 and 'shut down' in w[0],'shutdown-warning-policy-retained')
    add('codec-refusal.owner-shutdown-retained',encoding_refusal_after_shutdown)
    def disabled():
        a,f,w=create([],None)
        require(a.publish('ignored') is False,'unset-configuration-disables')
        require(not f.calls and not w and a.committed==0,'disabled-no-open-no-warning-no-commit')
    add('configuration.unset-disables-before-open',disabled)
    for outcome in ['Unavailable','PermissionDenied','UnsupportedPlatform',InjectedFault('Open'),InjectedFault('RuntimeInformation.TypeInitializationException')]:
        def test(outcome=outcome):
            a,f,w=create([outcome,outcome])
            require(a.publish('failed') is False,'failed-open-false')
            require(a.committed==0 and len(w)==1,'open-fault-warn-once-no-commit')
            require(a.publish('next') is False,'failed-next-open-false')
            require(len(w)==1 and a.committed==0,'repeated-open-failure-warning-latch')
            require(f.calls==['/private/owned-by-driver']*2,'repeated-open-exact-same-path')
        add('open.'+str(outcome),test)
    for outcome in ['Unavailable','WouldBlock','TooLarge','PermissionDenied','InvalidEndpoint','IoError','ShortSend']:
        def test(outcome=outcome):
            t=TransportScript([outcome,outcome,'Accepted',outcome]);a,f,w=create([t])
            require(a.publish('first') is False,'normal-refusal-false')
            require(a.publish('second') is False,'repeat-refusal-false')
            require(a.committed==0 and len(w)==1,'normal-refusal-no-commit-warn-once')
            require(a.publish('third') is True,'accepted-boolean-true')
            require(a.committed==1 and not a.warned,'accepted-commit-and-clear-latch')
            require(a.publish('fourth') is False,'post-success-refusal')
            require(len(w)==2 and a.committed==1,'failure-after-success-warns-again')
            require(len(f.calls)==1 and t.sent==[b'first',b'second',b'third',b'fourth'],'normal-refusal-no-reopen-or-retry')
        add('send.refusal.'+outcome,test)
    for terminal in [InjectedFault('Send unexpected'),'Closed']:
        for cleanup in [None,'IoError',InjectedFault('cached Close/Dispose')]:
            def test(terminal=terminal,cleanup=cleanup):
                old=TransportScript([terminal,'Closed'],close=cleanup,dispose=cleanup if isinstance(cleanup,Exception) else None)
                fresh=TransportScript(['Accepted'])
                a,f,w=create([old,fresh])
                require(a.publish('failed') is False,'terminal-publication-false')
                require_one_cleanup(old)
                require(a.committed==0 and len(w)==1,'terminal-no-commit-warn-once')
                second=a.publish('next')
                if policy=='next-publication':
                    require(second is True and len(f.calls)==2,'later-publication-opens-exactly-once')
                    require(old.sent==[b'failed'] and fresh.sent==[b'next'],'no-resend-of-failed-publication')
                    require(a.committed==1 and not a.warned,'only-accepted-clears-latch-and-commits')
                else:
                    require(second is False and len(f.calls)==1,'restart-only-remains-terminal')
                    require(old.sent==[b'failed'],'restart-only-no-old-transport-send')
                    require(not fresh.sent and a.committed==0 and a.warned,'restart-only-explicit-warning-state')
                require(len(w)==1,'cleanup-and-reopen-do-not-clear-or-repeat-warning')
                require_one_cleanup(old)
                require(f.calls==['/private/owned-by-driver']*(2 if policy=='next-publication' else 1),'terminal-exact-open-paths')
            add('terminal.'+str(terminal)+'.cleanup.'+str(cleanup),test)
    for operation in ['close','dispose']:
        for accepted_first in [False,True]:
            for handled in [False,True]:
                def test(operation=operation,accepted_first=accepted_first,handled=handled):
                    fault='IoError' if handled else InjectedFault('cleanup')
                    t=TransportScript(['Accepted' if accepted_first else 'Unavailable'],close=fault,dispose=None if handled else fault)
                    a,f,w=create([t]);require(a.publish('body') is accepted_first,'publication-status-before-cleanup')
                    before=a.committed
                    result=getattr(a,operation)()
                    # IDisposable discards handled Close diagnostics. Adapter's explicit
                    # close has the diagnostic; dispose false only for unexpected throw.
                    require(result is (handled and operation=='dispose'),'cleanup-contained-result')
                    require(a.committed==before==int(accepted_first),'cleanup-cannot-unsend-or-undo-commit')
                    getattr(a,operation)()  # cached unexpected cleanup must also be contained
                    require(a.committed==before,'repeat-cleanup-keeps-commit')
                add(f'cleanup.{operation}.accepted{accepted_first}.handled{handled}',test)
    def reopened_refuses():
        old=TransportScript([InjectedFault('terminal'),'Closed'])
        fresh=TransportScript(['WouldBlock','Accepted'])
        a,f,w=create([old,fresh])
        require(a.publish('failed') is False,'first-terminal-false')
        require_one_cleanup(old)
        require(a.publish('next') is False,'next-publication-refused')
        require(a.warned and len(w)==1 and a.committed==0,'successful-open-does-not-clear-warning-latch')
        if policy=='next-publication':
            require(len(f.calls)==2 and old.sent==[b'failed'] and fresh.sent==[b'next'],'reopen-no-resend-and-exact-counts')
            require(a.publish('later') is True,'later-explicit-publication-accepted')
            require(a.committed==1 and not a.warned,'only-full-publication-success-resets')
            require(old.sent==[b'failed'] and fresh.sent==[b'next',b'later'],'warning-no-late-old-transport-reuse')
        else:
            require(len(f.calls)==1 and not fresh.sent,'restart-only-no-reopen')
            require(old.sent==[b'failed'],'restart-only-no-old-transport-send')
        require_one_cleanup(old)
        require(f.calls==['/private/owned-by-driver']*(2 if policy=='next-publication' else 1),'warning-exact-open-paths')
    add('warning.successful-open-does-not-reset',reopened_refuses)
    for operation in ['close','dispose']:
        def cleanup_success(operation=operation):
            t=TransportScript(['WouldBlock']);a,f,w=create([t])
            require(a.publish('failed') is False,'pre-cleanup-refusal')
            require(getattr(a,operation)() is True,'normal-cleanup-succeeds')
            require(a.warned and len(w)==1 and a.committed==0,'successful-cleanup-does-not-clear-warning-latch')
        add('warning.successful-'+operation+'-does-not-reset',cleanup_success)
    def combined():
        t=TransportScript([InjectedFault('primary')],close=InjectedFault('secondary'),dispose=InjectedFault('cached-secondary'))
        a,f,w=create([t])
        require(a.publish('failure') is False,'combined-operation-cleanup-contained')
        require_one_cleanup(t)
        require(a.close() is False,'cached-close-contained')
        require_one_cleanup(t)
        require(a.dispose() is False,'cached-dispose-contained')
        require_one_cleanup(t)
        require(t.sent==[b'failure'] and f.calls==['/private/owned-by-driver'],'combined-no-reopen-or-resend')
        require(a.committed==0 and len(w)==1,'combined-fault-no-commit-warn-once')
    add('operation-and-cleanup-combined',combined)
    # Owner shutdown (the 32 definitions
    # above are unchanged). After the owner's Close or Dispose every later
    # publication is false with no new Open and no Send, warns once, keeps the
    # committed count, and a repeated cleanup returns the cached result without
    # a second public call on the transport. Crossed with never-opened and one
    # accepted publication before the cleanup. Policy-neutral: create() binds
    # only the production policy and any other policy is absent, not emulated.
    for operation in ['close','dispose']:
        for accepted_first in [False,True]:
            def test(operation=operation,accepted_first=accepted_first):
                if accepted_first:
                    t=TransportScript(['Accepted']);a,f,w=create([t])
                    require(a.publish('body') is True and a.committed==1 and not w,'shutdown-accepted-before-owner-cleanup')
                else:
                    t=None;a,f,w=create([])
                before=a.committed;opens=1 if accepted_first else 0
                selected=(1,0) if operation=='close' else (0,1)
                require(getattr(a,operation)() is True,'owner-cleanup-succeeds')
                require(a.closed,'owner-cleanup-marks-closed')
                require(t is None or (t.close_calls,t.dispose_calls)==selected,'owner-cleanup-exactly-the-selected-entry')
                for attempt in ('after','again'):
                    require(a.publish(attempt) is False,'publication-after-owner-cleanup-false')
                    require(len(w)==1 and 'shut down' in w[0],'publication-after-owner-cleanup-warns-once')
                    require(a.warned and a.committed==before,'owner-cleanup-keeps-commit-and-latch')
                    require(len(f.calls)==opens,'no-reopen-after-owner-cleanup')
                    require(t is None or t.sent==[b'body'],'no-send-after-owner-cleanup')
                require(getattr(a,operation)() is True,'repeated-owner-cleanup-idempotent')
                require(t is None or (t.close_calls,t.dispose_calls)==selected,'repeated-owner-cleanup-no-second-public-call')
                require(a.publish('still') is False and len(w)==1 and a.committed==before and len(f.calls)==opens,'owner-cleanup-refusal-is-permanent')
            add('shutdown.'+operation+'.'+('accepted-first' if accepted_first else 'never-opened'),test)
    return result

def main():
    global SELECTED_RUNTIME
    p=argparse.ArgumentParser()
    p.add_argument('--policy',choices=['next-publication','restart-only'],required=True)
    p.add_argument('--runtime',choices=['all','mono','net8'],default='all')
    p.add_argument('--evidence',type=Path)
    args=p.parse_args();results=[];builds={}
    bound=args.policy==PRODUCTION_POLICY
    runtimes=(['mono','net8'] if args.runtime=='all' else [args.runtime]) if bound else [None]
    for runtime in runtimes:
        if runtime: SELECTED_RUNTIME=runtime
        for name,body in cases(args.policy):
            label=name if runtime is None else name+'@'+runtime
            try: body();row={'name':label,'status':'PASS'}
            except IntegrationAbsent as e: row={'name':label,'status':'INTEGRATION_ABSENT','reason':str(e)}
            except Exception as e:
                setup=_driver is not None and isinstance(e,_driver.SetupFailure)
                row={'name':label,'status':'SETUP_FAILURE' if setup else 'FAIL','error':repr(e)}
            finally:
                if _driver is not None: _driver.close_all()
            results.append(row)
        if runtime and _driver is not None:
            try: builds[runtime]=_driver.build_meta(runtime)
            except Exception as e: builds[runtime]={'setup_failure':repr(e)}
    counts={s:sum(r['status']==s for r in results) for s in ['PASS','FAIL','INTEGRATION_ABSENT','SETUP_FAILURE']}
    code=2 if counts['SETUP_FAILURE'] else 1 if counts['FAIL'] else 3 if counts['INTEGRATION_ABSENT'] else 0
    report={'policy_under_test':args.policy,'production_policy_selected':PRODUCTION_POLICY,'bound':bound,
            'runtimes':[r for r in runtimes if r],'driver_builds':builds,'exit_code':code,'counts':counts,'cases':results}
    print(json.dumps({'policy':args.policy,'runtimes':report['runtimes'],'exit_code':code,'counts':counts}))
    if args.evidence: args.evidence.write_text(json.dumps(report,indent=2)+'\n')
    return code
if __name__=='__main__': raise SystemExit(main())
