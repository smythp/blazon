"""Game-free ingress, Reader and observation compatibility; all I/O is fake."""
import ast
from collections import deque
from copy import deepcopy
from dataclasses import replace
import os
import json
import math
from pathlib import Path
import queue
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from blazon.map_loader import load_map
from blazon.protocol import Command
import blazon.protocol as protocol
import blazon_source_validator.protocol as validator_protocol
from blazon.reader import Reader
from blazon.runtime import Commander, RuntimeCoordinator, RuntimeProtocolError, SourceSocketServer
from blazon.structure import EvidenceError, StructureBuilder
import blazon.structure as structure
from .validator_support import piece, replacement, state, transaction

ROOT=Path(__file__).resolve().parents[1]
ENTRYPOINTS=('blazon.demo','blazon.reader','blazon.runtime','blazon.protocol')


ADOPTION_MARKERS=('ENTRYPOINT_ORIGIN','ADOPTION_VALIDATOR_ACTIVE','ADOPTION_VALIDATOR_ORIGIN','SCHEMA_AUTHORITY')


def assert_adoption_import(case,name,shadow=None):
    """Adopted state: a production entrypoint activates the checkout's own validator.

    No PYTHONPATH, no installation: the sibling package beside blazon/ is the
    one that must load, and blazon.protocol.SCHEMA must be its definition.
    ``shadow`` names a directory holding another copy of the package; placed
    first on sys.path by the probe, it must be caught as the wrong origin.
    """
    env=dict(os.environ);env.pop('PYTHONPATH',None);env.pop('PYTHONHOME',None)
    code='''import importlib, pathlib, sys
root=pathlib.Path(sys.argv[1]); name=sys.argv[2]
if sys.argv[3]: sys.path.insert(0, sys.argv[3])
module=importlib.import_module(name)
assert pathlib.Path(module.__file__).resolve()==root.joinpath(*name.split('.')).with_suffix('.py'), 'ENTRYPOINT_ORIGIN'
assert 'blazon_source_validator' in sys.modules, 'ADOPTION_VALIDATOR_ACTIVE'
validator=sys.modules['blazon_source_validator']
assert pathlib.Path(validator.__file__).resolve()==root/'blazon_source_validator/__init__.py', 'ADOPTION_VALIDATOR_ORIGIN'
protocol=importlib.import_module('blazon.protocol')
assert protocol.SCHEMA is validator.SCHEMA, 'SCHEMA_AUTHORITY'
'''
    p=subprocess.run([sys.executable,'-B','-c',code,str(ROOT),name,shadow or ''],
                     cwd=ROOT,env=env,capture_output=True,text=True,timeout=15)
    if p.returncode and (not p.stderr.splitlines() or p.stderr.splitlines()[-1] not in
            ['AssertionError: '+marker for marker in ADOPTION_MARKERS]):
        raise RuntimeError('ENTRYPOINT_PROCESS_CRASH:'+p.stderr)
    case.assertEqual(p.returncode,0,'ENTRYPOINT_IMPORT:'+name+':'+p.stderr)


def reader_and_fixture():
    mapping=load_map(ROOT/'blazon/maps/world-of-xeen/character-info.json')
    fixture=json.loads((ROOT/'blazon/fixtures/xeen-character-info.phase1.json').read_text())
    return Reader(mapping),fixture


def coordinator(reader):
    # Exercise actual handle/_handle_open/report_input_error without constructing
    # workers, contacting a speaker, or making any sockets.
    value=RuntimeCoordinator.__new__(RuntimeCoordinator)
    value.reader=reader;value.commander=Commander();value._chronology=threading.RLock()
    value._lifecycle=threading.RLock();value._lifecycle_condition=threading.Condition(value._lifecycle)
    value._closed=False;value._active_handles=0;value._commands=queue.Queue()
    value._raw_sink=None;value._raw_filter=None;value._observation=None
    value.events=[];value._emit=value.events.append
    return value


def ingress(payloads, consumer):
    """Call the real recv/decode/dispatch loop with a finite socket double."""
    server=SourceSocketServer.__new__(SourceSocketServer)
    server._closed=False;server.coordinator=consumer
    remaining=iter(payloads)
    class Socket:
        def recv(self,limit):
            if limit!=1_048_577:raise AssertionError('INGRESS_READ_BOUND')
            try:return next(remaining)
            except StopIteration:
                server._closed=True;raise OSError('fake end of finite stream')
    server.socket=Socket();closed=[];server.close=lambda:closed.append(True)
    server.serve_forever()
    assert closed==[True],'INGRESS_FINALLY_CLOSE'


class RuntimeCompatibility(unittest.TestCase):
    def test_snapshot_exception_has_input_error_only_shape_error_has_both_events(self):
        for recursive in (True,False):
            reader,_=reader_and_fixture();reader.store.apply(transaction())
            runtime=coordinator(reader)
            op={'op':'upsert','pieces':[piece('first',explode=True),{}]} if recursive else {'op':'unknown'}
            message=transaction('new',[op])
            real=structure.deepcopy
            def snapshot(obj):
                if obj.get('explode'):raise RecursionError('injected snapshot')
                return real(obj)
            with patch.object(structure,'deepcopy',snapshot):
                ingress([json.dumps(message).encode()],runtime)
            kinds=[event['type'] for event in runtime.events]
            if recursive:
                self.assertEqual(kinds,['input_error'],'RECURSION_INPUT_ERROR_ONLY')
                self.assertEqual(runtime.events[0]['error'],'injected snapshot')
                self.assertTrue(reader.store._runs['old'].usable)
            else:
                self.assertEqual(kinds,['source_transaction','input_error'],'EVIDENCE_REJECTION_THEN_INPUT_ERROR')
                self.assertEqual(runtime.events[0]['status'],'rejected')
                self.assertEqual(runtime.events[0]['reason'],"unsupported Phase 1 operation 'unknown'")
                self.assertEqual(runtime.events[1]['error'],runtime.events[0]['reason'])
                self.assertEqual({c['currency'] for c in runtime.events[0]['currency_changes']},{'superseded'})
                self.assertFalse(reader.store._runs['old'].usable)

    def test_runtime_admission_observation_reason_order(self):
        reader,_=reader_and_fixture();runtime=coordinator(reader)
        runtime.handle(transaction())
        runtime.handle(transaction(operations=[{'op':'unknown'}]))
        runtime.handle(transaction(operations=[{'op':'unknown'}],transaction_id='different'))
        runtime.handle(transaction(operations=[{'op':'unknown'}],sequence=3))
        runtime.handle(transaction(sequence=2))
        self.assertEqual([(x['status'],x['reason']) for x in runtime.events],
            [('applied',None),('duplicate',None),('rejected','sequence_regression'),
             ('rejected','sequence_gap'),('rejected','source_run_unusable')],'OBSERVATION_REASON_ORDER')

    def test_ingress_duplicate_key_nonfinite_decode_and_byte_boundaries(self):
        accepted=[];errors=[]
        consumer=SimpleNamespace(handle=accepted.append,report_input_error=errors.append)
        # Independent messages give each semantic mutation its own assertion.
        for payload,key,marker in [(b'{"x":1,"x":2}','x','DUPLICATE_KEY_LAST_WINS'),
                                   (b'{"n":NaN}','n','NONFINITE_PRESERVED')]:
            accepted.clear();errors.clear();ingress([payload],consumer)
            self.assertEqual(len(accepted),1,marker)
            self.assertEqual(errors,[],marker)
            self.assertTrue(accepted[0]['x']==2 if key=='x' else math.isnan(accepted[0]['n']),marker)
        accepted.clear();errors.clear()
        exact=b'{}'+b' '*(1_048_576-2)
        ingress([exact,exact+b' ',b'[]',b'null',b'\xff',b'{'],consumer)
        self.assertEqual(len(accepted),1,'INGRESS_EXACT_BYTE_BOUNDARY')
        self.assertEqual([type(x) for x in errors],[RuntimeProtocolError]*5)
        self.assertEqual(str(errors[0]),'Source message exceeds 1 MiB')
        self.assertEqual(str(errors[1]),'Source message must be a JSON object')
        self.assertEqual(str(errors[2]),'Source message must be a JSON object')
        self.assertTrue(str(errors[3]).startswith('invalid Source JSON:'))
        self.assertTrue(str(errors[4]).startswith('invalid Source JSON:'))

    def test_heartbeat_raw_dispatch_and_input_screen_compatibility(self):
        reader,_=reader_and_fixture();runtime=coordinator(reader);raw=[]
        runtime._raw_sink=SimpleNamespace(offer=raw.append)
        runtime.handle({'type':'raw_draw','arbitrary':True})
        runtime.handle({'type':'heartbeat','screen':'opaque','frame':None})
        self.assertEqual(raw,[{'type':'raw_draw','arbitrary':True}])
        self.assertEqual(runtime.events[0]['type'],'source_heartbeat')
        self.assertEqual(runtime.events[0]['screen'],'opaque')
        self.assertEqual(reader.store._runs,{})
        for action in ('read_collection','stop','mark','capture'):
            commander=Commander();message=dict(type='input',action=action,input_id='i',source_run='r',screen='opaque')
            if action=='capture':
                with self.assertRaisesRegex(RuntimeProtocolError,'input.screen must be an integer'):
                    commander.normalize(message)
            else:self.assertIsNotNone(commander.normalize(message))
            del message['screen'];self.assertIsNotNone(Commander().normalize(message))
        runtime.handle(dict(type='input',action='read_collection',input_id='read',source_run='r'))
        self.assertIsInstance(runtime._commands.get_nowait(),Command)

    def test_reader_notifications_dedupe_and_waiting_run_quirk(self):
        reader,_=reader_and_fixture()
        with patch.object(reader._condition,'notify_all',wraps=reader._condition.notify_all) as notify, \
             patch.object(reader.dedupe,'reset',wraps=reader.dedupe.reset) as reset, \
             patch.object(reader.dedupe,'end_lifetime',wraps=reader.dedupe.end_lifetime) as end:
            reader.apply_transaction(transaction())
            self.assertEqual(reset.call_count,1);self.assertEqual(notify.call_count,1)
            reader.apply_transaction(transaction())
            self.assertEqual(reset.call_count,1);self.assertEqual(notify.call_count,2)
            wait=transaction('new',[{'op':'end_lifetime','lifetime':{'kind':'k','id':'z'}}])
            self.assertEqual(reader.apply_transaction(wait).reason,'awaiting_initial_snapshot')
            reader.apply_transaction(transaction('new'))
            self.assertEqual(reset.call_count,1,'WAITING_RUN_DEDUPE_QUIRK')
            self.assertEqual(notify.call_count,4)
            reader.apply_transaction(transaction('new',[{'op':'end_lifetime','lifetime':{'kind':'k','id':'l'}}],sequence=2))
            end.assert_called_once_with('l')
            before=notify.call_count
            bad=transaction('third');del bad['transaction_id']
            with self.assertRaises(EvidenceError):reader.apply_transaction(bad)
            self.assertEqual(notify.call_count,before,'NO_NOTIFICATION_ON_EXCEPTION')
            self.assertEqual(reset.call_count,1,'NO_DEDUPE_RESET_ON_EXCEPTION')

    def test_only_literal_true_resync_suppresses_triggers(self):
        reader,message=reader_and_fixture()
        mapping=reader.maps[0]
        reader=Reader(replace(mapping,voice=replace(mapping.voice,trigger='automatic')))
        for marker,count in [(True,0),(1,1),('yes',1),(False,1),(None,1)]:
            message['resync']=marker
            self.assertEqual(len(reader.automatic_triggers(message)),count,'LITERAL_TRUE_RESYNC:'+type(marker).__name__)

    def test_store_valid_unreadable_and_unresolved_are_not_shape_rejections(self):
        reader,message=reader_and_fixture()
        del message['operations'][1]['collection']['subject']
        self.assertEqual(reader.apply_transaction(message).status,'applied')
        with self.assertRaisesRegex(EvidenceError,'collection.subject must be a nonempty string'):
            StructureBuilder(reader.maps[0].structure).build(reader.store)
        reader,message=reader_and_fixture()
        message['operations'][1]['pieces'][0]['value']={'type':'integer','display':'unknown'}
        self.assertEqual(reader.apply_transaction(message).status,'applied')
        result=reader.read(Command('test','read_collection',0))
        self.assertIsNotNone(result.intent)
        self.assertIn('xeen.character-information.unresolved.might',result.intent.lineage.structure)
        reader,message=reader_and_fixture()
        message['operations'][1]['pieces'][10]['value']={'type':'integer','display':'unknown'}
        self.assertEqual(reader.apply_transaction(message).status,'applied')
        result=reader.read(Command('test','read_collection',0))
        self.assertIsNone(result.intent);self.assertEqual(result.reason,'unavailable')

    def test_entrypoint_imports_activate_the_checkout_validator(self):
        for name in ENTRYPOINTS:
            assert_adoption_import(self,name)

    def test_schema_literal_has_one_authority(self):
        # blazon.protocol re-exports the packaged definition. No production
        # module under blazon/ spells the literal; the C# bridge is a sender.
        tree=ast.parse((ROOT/'blazon/protocol.py').read_text())
        assigned=[node for node in tree.body if isinstance(node,ast.Assign)
                  and any(isinstance(target,ast.Name) and target.id=='SCHEMA' for target in node.targets)]
        self.assertEqual(assigned,[],'SCHEMA_SECOND_LITERAL')
        imported=[node for node in tree.body if isinstance(node,ast.ImportFrom)
                  and node.module=='blazon_source_validator.protocol'
                  and any(alias.name=='SCHEMA' for alias in node.names)]
        self.assertEqual(len(imported),1,'SCHEMA_REEXPORT')
        self.assertIs(protocol.SCHEMA,validator_protocol.SCHEMA,'SCHEMA_AUTHORITY')
        spelled=sorted(str(path.relative_to(ROOT)) for path in (ROOT/'blazon').glob('*.py')
                       if validator_protocol.SCHEMA in path.read_text())
        self.assertEqual(spelled,[],'SCHEMA_SPELLED_IN_PRODUCTION')
