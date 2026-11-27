"""Current legacy observations and future adapter acceptance. No activation.

These tests exercise the production store with private in-process inputs.
Passing before adoption establishes legacy observations, not adapter proof.
"""
from copy import deepcopy
import json
import sys
import unittest
from unittest.mock import patch

import blazon.structure as structure
from blazon.structure import EvidenceError, EvidenceStore
from .validator_support import piece, replacement, seeded, state, transaction, expect_exception, expect_result


class LegacyCompatibility(unittest.TestCase):
    def assert_preserved(self, store, before):
        self.assertEqual(state(store),before,'STATE_PRESERVED')

    def assert_snapshot_state(self, store):
        self.assertEqual(state(store),{
            'runs':{'new':{'sequence':None,'transaction_id':None,'usable':True},
                    'old':{'sequence':1,'transaction_id':'old-1','usable':True}},
            'pieces':['p'],'collections':['c'],'visible_pieces':['p'],
            'piece_sequences':{'p':1},'collection_sequences':{'c':1}},'SNAPSHOT_STATE')

    def assert_retired(self, store, error):
        self.assertFalse(store._runs['old'].usable,'RETIRE_OLD')
        self.assertFalse(store._runs['new'].usable,'RETIRE_NEW')
        self.assertIsNone(store._runs['new'].last_sequence)
        self.assertEqual(store._pieces,{})
        self.assertEqual(store._collections,{})
        self.assertIsNotNone(error.failure,'FAILURE_CURRENCY')
        self.assertEqual(error.failure.source_run,'new')
        self.assertEqual({(x.kind,x.identity,x.currency) for x in error.failure.currency_changes},
                         {('collection','c','superseded'),('piece','p','superseded')},'FAILURE_CURRENCY')

    def test_admission_short_circuits_body_but_not_envelope(self):
        store=seeded();before=state(store)
        result=expect_result(self,lambda:store.apply(transaction(operations=[{'op':'unknown'}])),
                             'DUPLICATE_BEFORE_BODY')
        self.assertEqual((result.status,result.reason),('duplicate',None),'DUPLICATE_BEFORE_BODY')
        self.assert_preserved(store,before)
        with self.assertRaisesRegex(EvidenceError,'operations must be a nonempty array'):
            store.apply(transaction(operations=[]))
        self.assert_preserved(store,before)
        result=expect_result(self,lambda:store.apply(transaction(operations=[{'op':'unknown'}],transaction_id='different')),
                             'REGRESSION_BEFORE_BODY')
        self.assertEqual((result.status,result.reason),('rejected','sequence_regression'),'REGRESSION_BEFORE_BODY')
        self.assert_preserved(store,before)
        result=expect_result(self,lambda:store.apply(transaction(operations=[{'op':'unknown'}],sequence=3)),
                             'GAP_BEFORE_BODY')
        self.assertEqual((result.status,result.reason),('rejected','sequence_gap'),'GAP_BEFORE_BODY')
        self.assertEqual({(x.kind,x.identity,x.currency) for x in result.currency_changes},
                         {('collection','c','invalidated'),('piece','p','invalidated')},'GAP_CURRENCY')
        self.assertFalse(store._runs['old'].usable)
        self.assertEqual(sorted(store._pieces),['p'])
        self.assertEqual(sorted(store._collections),['c'])
        self.assertIsNone(store.piece('p'));self.assertIsNone(store.collection('dialogue'))
        self.assertEqual(store._runs['old'].last_sequence,1)
        result=store.apply(transaction(sequence=2))
        self.assertEqual((result.status,result.reason),('rejected','source_run_unusable'))

    def test_unseen_and_waiting_malformed_runs_retire_old_evidence(self):
        for waiting in (False,True):
            with self.subTest(waiting=waiting):
                store=seeded()
                if waiting:
                    result=store.apply(transaction('new',[{'op':'end_lifetime','lifetime':{'kind':'k','id':'z'}}]))
                    self.assertEqual(result.reason,'awaiting_initial_snapshot')
                    self.assertTrue(store._runs['old'].usable)
                    self.assertIsNone(store._runs['new'].last_sequence)
                message=transaction('new');del message['transaction_id']
                with self.assertRaises(EvidenceError) as caught:store.apply(message)
                self.assertEqual(str(caught.exception),'transaction_id must be a nonempty string')
                self.assert_retired(store,caught.exception)
                self.assertEqual(caught.exception.failure.sequence,1)
                self.assertIsNone(caught.exception.failure.transaction_id)
                self.assertEqual(store.apply(transaction('new')).reason,'source_run_unusable')

    def test_unrecognized_and_old_run_failures_do_not_retire_newer(self):
        for changes in ({'type':'wrong'},{'schema':'wrong'},{'source_run':''},
                        {'source_run':None},{'source_run':True}):
            store=seeded();before=state(store)
            with self.assertRaises(EvidenceError):store.apply(transaction('new',**changes))
            key=next(iter(changes))
            marker='STATE_PRESERVED:'+key
            if key=='source_run':marker+=':'+type(changes[key]).__name__
            self.assertEqual(state(store),before,marker)
        store=seeded()
        message=transaction('old',sequence=2);del message['transaction_id']
        before=state(store)
        with self.assertRaises(EvidenceError):store.apply(message)
        self.assert_preserved(store,before)
        store.apply(transaction('new',[{'op':'end_lifetime','lifetime':{'kind':'k','id':'z'}}]))
        before=state(store)
        with self.assertRaises(EvidenceError):store.apply(message)
        self.assert_preserved(store,before)
        store.apply(transaction('new'));before=state(store)
        with self.assertRaises(EvidenceError):store.apply(message)
        self.assert_preserved(store,before)

    def test_atomic_failure_preserves_sequence_records_and_currency(self):
        store=seeded();before=state(store)
        operations=[{'op':'upsert','pieces':[piece('staged')]},{'op':'unknown'}]
        with self.assertRaises(EvidenceError) as caught:store.apply(transaction(operations=operations,sequence=2))
        self.assert_preserved(store,before)
        self.assertEqual(caught.exception.failure.currency_changes,())

    def test_initial_upsert_end_only_wait_then_late_baseline(self):
        for op in ({'op':'upsert','pieces':[piece('uncommitted')]},
                   {'op':'end_lifetime','lifetime':{'kind':'k','id':'l'}}):
            store=seeded()
            result=store.apply(transaction('new',[op],sequence=4))
            self.assertEqual((result.status,result.reason),('rejected','awaiting_initial_snapshot'))
            self.assert_snapshot_state(store)
            result=store.apply(transaction('new',sequence=9))
            self.assertEqual((result.status,result.reason),('applied','late_initial_sync'))
            self.assertFalse(store._runs['old'].usable)
            self.assertEqual(store._runs['new'].last_sequence,9)

    def test_upsert_overwrite_and_lifetime_removal_by_id(self):
        store=seeded()
        operations=[{'op':'upsert','pieces':[piece(value={'text':'first'}),piece(value={'text':'last'})]}]
        self.assertEqual(store.apply(transaction(operations=operations,sequence=2)).status,'applied')
        self.assertEqual(store.piece('p').data['value']['text'],'last','LAST_UPSERT_WINS')
        result=store.apply(transaction(operations=[{'op':'end_lifetime','lifetime':{'kind':'unrelated','id':'l'}}],sequence=3))
        self.assertEqual(result.status,'applied');self.assertEqual(store._pieces,{})
        self.assertEqual(store._collections,{})

    def test_omitted_member_cleanup_and_implicit_displacement(self):
        store=EvidenceStore()
        members=[piece('scoped',authority_scope='collection'),piece('unscoped'),piece('kept')]
        store.apply(transaction(operations=[replacement(members=members)]))
        store.apply(transaction(operations=[replacement(members=[piece('kept')])],sequence=2))
        self.assertEqual(sorted(store._pieces),['kept','unscoped'],'OMITTED_MEMBER_CLEANUP')
        result=store.apply(transaction(operations=[replacement('next',lifetime='next-life')],sequence=3))
        self.assertEqual(result.implicit_ends,('l',),'IMPLICIT_DISPLACEMENT')
        self.assertEqual(sorted(store._collections),['next'])
        self.assertEqual(sorted(store._pieces),['p'])

    def test_legacy_huge_schema_op_formatting_registration_traces(self):
        self.assertTrue(0<sys.get_int_max_str_digits()<=5000,'SETUP: integer digit limit')
        traces=[]
        for mode,error_type,registered,usable in [('schema',ValueError,False,True),
                ('op',ValueError,True,True),('small_op',EvidenceError,True,False)]:
            store=seeded();before=state(store);message=transaction('new')
            if mode=='schema':message['schema']=10**5000
            else:message['operations']=[{'op':10**5000 if mode=='op' else 1}]
            try:store.apply(message)
            except Exception as error:
                self.assertIs(type(error),error_type,'LEGACY_FORMAT_EXCEPTION:'+mode)
                if mode=='small_op':self.assert_retired(store,error)
            else:self.fail('LEGACY_FORMAT_EXCEPTION:'+mode)
            after=state(store)
            self.assertEqual('new' in store._runs,registered,'REGISTRATION_STAGE:'+mode)
            self.assertEqual(store._runs['old'].usable,usable,'FORMAT_DOES_NOT_RETIRE:'+mode)
            if usable:
                self.assertEqual(after['pieces'],before['pieces'])
                self.assertEqual(after['collections'],before['collections'])
                self.assertEqual(after['visible_pieces'],before['visible_pieces'])
                if registered:self.assert_snapshot_state(store)
            traces.append({'case':mode,'exception':error_type.__name__,'before':before,'after':after})
        print(json.dumps({'legacy_integer_traces':traces,'python':sys.version.split()[0],
                          'digit_limit':sys.get_int_max_str_digits()},sort_keys=True))

    def test_snapshot_first_member_wins_over_later_base_error(self):
        for name in ('upsert','replace'):
            store=seeded();first=piece('first',explode=True)
            op={'op':'upsert','pieces':[first,{}]} if name=='upsert' else replacement(members=[first,{}])
            calls=[];real=structure.deepcopy
            def snapshot(obj):
                calls.append(obj.get('id'))
                if obj.get('explode'):raise RecursionError('injected member snapshot')
                return real(obj)
            with patch.object(structure,'deepcopy',snapshot):
                error=expect_exception(self,RecursionError,lambda:store.apply(transaction('new',[op])),
                                       'SNAPSHOT_BEFORE_LATER_BASE')
                self.assertEqual(str(error),'injected member snapshot')
            self.assertEqual(calls,['first'],'SNAPSHOT_BEFORE_LATER_BASE')
            self.assert_snapshot_state(store)

    def test_same_member_snapshot_wins_over_relationship_and_duplicate(self):
        variants=[([piece('bad',relationships={'collection':'wrong'},explode=True)],['bad']),
                  ([piece('same'),piece('same',explode=True)],['same','same']),
                  ([piece('same'),piece('same',relationships={'collection':'wrong'},explode=True)],['same','same'])]
        for members,expected in variants:
            store=seeded();calls=[];real=structure.deepcopy
            def snapshot(obj):
                calls.append(obj.get('id'))
                if obj.get('explode'):raise RecursionError('second/member snapshot')
                return real(obj)
            with patch.object(structure,'deepcopy',snapshot):
                expect_exception(self,RecursionError,lambda:store.apply(transaction('new',[replacement(members=members)])),
                                 'SAME_MEMBER_SNAPSHOT_FIRST')
            self.assertEqual(calls,expected,'SAME_MEMBER_SNAPSHOT_FIRST')
            self.assert_snapshot_state(store)
        for wrong,expected in [(True,"piece 'same' is not bound to replacement collection 'c'"),
                               (False,"duplicate replacement member 'same'")]:
            store=seeded();second=piece('same',relationships={'collection':'wrong' if wrong else 'c'})
            with self.assertRaises(EvidenceError) as caught:
                store.apply(transaction('new',[replacement(members=[piece('same'),second])]))
            self.assertEqual(str(caught.exception),expected,'RELATIONSHIP_BEFORE_DUPLICATE')
            self.assert_retired(store,caught.exception)

    def test_base_and_all_dict_preflight_precede_every_snapshot(self):
        for members,expected in [([{}],'piece.id must be a nonempty string'),
                                 ([piece(),None],'every item in operations[0].pieces must be an object')]:
            for op in ({'op':'upsert','pieces':members},replacement(members=members)):
                store=seeded()
                with patch.object(structure,'deepcopy',side_effect=AssertionError('snapshot too early')) as snapshot:
                    with self.assertRaises(EvidenceError) as caught:store.apply(transaction('new',[op]))
                self.assertEqual(str(caught.exception),expected,'PREFLIGHT_AND_BASE_BEFORE_SNAPSHOT')
                self.assertEqual(snapshot.call_count,0)
                self.assert_retired(store,caught.exception)

    def test_collection_snapshot_after_members_before_later_operation(self):
        store=seeded();real=structure.deepcopy;trace=[]
        def snapshot(obj):
            trace.append(obj.get('id'))
            if obj.get('collection_explode'):raise RecursionError('collection snapshot')
            return real(obj)
        with patch.object(structure,'deepcopy',snapshot):
            error=expect_exception(self,RecursionError,
                lambda:store.apply(transaction('new',[replacement(collection_explode=True),{'op':'unknown'}])),
                'COLLECTION_AFTER_MEMBER_BEFORE_LATER_HEADER')
            self.assertEqual(str(error),'collection snapshot')
        self.assertEqual(trace,['p','c'],'COLLECTION_AFTER_MEMBER_BEFORE_LATER_HEADER')
        self.assert_snapshot_state(store)
        store=seeded();trace=[]
        with patch.object(structure,'deepcopy',snapshot):
            with self.assertRaises(EvidenceError) as caught:
                store.apply(transaction('new',[replacement(members=[{}],collection_explode=True)]))
        self.assertEqual(trace,[],'BASE_BEFORE_COLLECTION_SNAPSHOT')
        self.assert_retired(store,caught.exception)

    def test_omitted_cleanup_visible_at_collection_snapshot_before_commit(self):
        # Observe the _apply frame's staging dictionaries at the existing copy
        # boundary. No production instrumentation or substitute adapter.
        store=EvidenceStore()
        store.apply(transaction(operations=[replacement(members=[piece('omit',authority_scope='collection'),piece('keep')])]))
        real=structure.deepcopy;observed=[]
        def snapshot(obj):
            if obj.get('id')=='c':
                frame=sys._getframe(1)
                self.assertEqual(frame.f_code.co_name,'_apply','SETUP: snapshot call location changed')
                observed.append((sorted(frame.f_locals['pieces']),sorted(store._pieces)))
                raise RecursionError('observe cleanup')
            return real(obj)
        with patch.object(structure,'deepcopy',snapshot):
            with self.assertRaises(RecursionError):
                store.apply(transaction(operations=[replacement(members=[piece('keep')])],sequence=2))
        self.assertEqual(observed,[(['keep'],['keep','omit'])],'CLEANUP_BEFORE_COLLECTION_SNAPSHOT_BEFORE_COMMIT')
        self.assertEqual(store._runs['old'].last_sequence,1)

    def test_nonmapping_and_cyclic_direct_calls_keep_legacy_exceptions(self):
        for value in (None,[]):
            store=seeded();before=state(store)
            with self.assertRaises(AttributeError):store.apply(value)
            self.assert_preserved(store,before)
        store=seeded();cycle=[];cycle.append(cycle)
        with self.assertRaises(RecursionError):
            store.apply(transaction('new',[{'op':'upsert','pieces':[piece(value={'cycle':cycle})]}]))
        self.assert_snapshot_state(store)

    def test_natural_snapshot_depth_traces(self):
        rows=[]
        # Only the recorded 3.12.0 interpreter pins the observed thresholds.
        # Other supported interpreters assert state agrees with actual exception.
        for depth in (300,400,500,600):
            store=seeded();payload=json.loads('['*depth+'0'+']'*depth)
            msg=transaction('new',[{'op':'upsert','pieces':[piece(value={'deep':payload}),{}]}])
            try:store.apply(msg)
            except RecursionError:kind='RecursionError';self.assert_snapshot_state(store)
            except EvidenceError as exc:kind='EvidenceError';self.assert_retired(store,exc)
            else:self.fail('SNAPSHOT_DEPTH_MUST_FAIL')
            rows.append({'depth':depth,'exception':kind,'state':state(store),
                         'payload_bytes':len(json.dumps(msg).encode())})
        if sys.version_info[:3]==(3,12,0) and sys.getrecursionlimit()==1000:
            self.assertEqual([r['exception'] for r in rows],['EvidenceError','EvidenceError','RecursionError','RecursionError'],'RECORDED_312_SNAPSHOT_TRACE')
        print(json.dumps({'natural_snapshot_traces':rows,'python':sys.version.split()[0],
                          'recursion_limit':sys.getrecursionlimit()},sort_keys=True))
