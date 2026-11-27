"""Adapter proof: the store reaches the public library at the original stages.

Explicit command: python3 -B -m unittest tests.validator_adoption
Also discovered by the standing root suite through test_validator_adoption.
Red before adoption by design; green means production calls the five public
stages in the measured order, hands the replacement stage the frozen record,
and keeps one prefix per replace. Legacy tests alone do not prove adoption.
This module never installs an adapter or substitutes the shadow.
"""
from contextlib import ExitStack, contextmanager
from types import MappingProxyType
import unittest
from unittest.mock import patch

import blazon_source_validator as primary
from blazon_source_validator import validation
import blazon.structure as structure
from .validator_support import piece, replacement, seeded, transaction

STAGES=('validate_transaction_envelope','validate_operation_header','validate_operation_pieces',
        'validate_piece_base','validate_replacement_member')


def require_trace(case, observed, expected, label):
    case.assertTrue(bool(observed),'ADAPTER_ABSENT:'+label)
    case.assertEqual(observed,expected,'ADAPTER_ORDER:'+label)


@contextmanager
def observe(member_results=None):
    trace=[];prefixes=[];snapshots=[]
    with ExitStack() as stack:
        for name in STAGES:
            original=getattr(primary,name)
            def spy(value, _name=name, _original=original, **kwargs):
                short=_name.removeprefix('validate_')
                trace.append(short)
                if _name=='validate_replacement_member':
                    if not isinstance(value,MappingProxyType):
                        raise AssertionError('ADAPTER_REPLACEMENT_USES_FROZEN_RECORD')
                    prefixes.append((kwargs['collection_id'],set(kwargs['previous_member_ids'])))
                result=_original(value,**kwargs)
                if member_results is not None and _name=='validate_replacement_member':
                    member_results.append((type(value.get('relationships')).__name__,
                                           None if result is None else
                                           (result.code,result.expected,result.actual_kind)))
                return result
            # Support public-module and direct-function import styles, without
            # creating any missing adapter names in the production module.
            for alias,value in list(vars(structure).items()):
                if value is original:stack.enter_context(patch.object(structure,alias,spy))
            stack.enter_context(patch.object(primary,name,spy))
            stack.enter_context(patch.object(validation,name,spy))
        real=structure.deepcopy
        def snapshot(value):
            trace.append('snapshot_collection' if 'complete' in value else 'snapshot_piece')
            snapshots.append(value.get('id'))
            return real(value)
        stack.enter_context(patch.object(structure,'deepcopy',snapshot))
        yield trace,prefixes,snapshots


class AdapterAdoption(unittest.TestCase):
    def test_raw_relationship_list_is_checked_after_freezing_to_tuple(self):
        store=seeded();results=[]
        with observe(results):
            with self.assertRaises(structure.EvidenceError) as caught:
                store.apply(transaction('new',[replacement(members=[piece(relationships=[])])]))
        self.assertTrue(results,'ADAPTER_ABSENT:frozen_relationship_kind')
        self.assertEqual(results,[('tuple',('type','object','other'))],'ADAPTER_FROZEN_RELATIONSHIP_KIND')
        self.assertEqual(str(caught.exception),"piece 'p' is not bound to replacement collection 'c'")
        self.assertFalse(store._runs['old'].usable)
        self.assertFalse(store._runs['new'].usable)

    def test_replace_order_and_frozen_record_prefixes(self):
        store=seeded()
        ops=[replacement(members=[piece('one'),piece('two')]),replacement(members=[piece('one')])]
        with observe() as (trace,prefixes,snapshots):
            store.apply(transaction(operations=ops,sequence=2))
        require_trace(self,[s for s in trace if not s.startswith('snapshot')],
                      ['transaction_envelope','operation_header','operation_pieces','piece_base',
                       'replacement_member','piece_base','replacement_member','operation_header',
                       'operation_pieces','piece_base','replacement_member'],'replace_calls')
        self.assertEqual(trace,['transaction_envelope','operation_header','operation_pieces',
            'piece_base','snapshot_piece','replacement_member','piece_base','snapshot_piece','replacement_member',
            'snapshot_collection','operation_header','operation_pieces','piece_base','snapshot_piece',
            'replacement_member','snapshot_collection'],'ADAPTER_ORDER:replace_snapshot_interleaving')
        self.assertEqual(prefixes,[('c',set()),('c',{'one'}),('c',set())],'ADAPTER_PREFIX_ONLY_PREVIOUS_SUCCESSFUL')
        self.assertEqual(snapshots,['one','two','c','one','c'])

    def test_upsert_and_end_stage_calls(self):
        store=seeded()
        with observe() as (trace,prefixes,_):
            store.apply(transaction(operations=[{'op':'upsert','pieces':[piece('q'),piece('q')]},
                      {'op':'end_lifetime','lifetime':{'kind':'whatever','id':'unused'}}],sequence=2))
        require_trace(self,[s for s in trace if not s.startswith('snapshot')],
                      ['transaction_envelope','operation_header','operation_pieces','piece_base','piece_base','operation_header'],
                      'upsert_end_calls')
        self.assertEqual(trace,['transaction_envelope','operation_header','operation_pieces','piece_base','snapshot_piece',
                               'piece_base','snapshot_piece','operation_header'],'ADAPTER_ORDER:upsert_snapshot')
        self.assertEqual(prefixes,[])

    def test_admission_runs_before_operation_checks(self):
        store=seeded()
        with observe() as (trace,_,__):
            result=store.apply(transaction(operations=[{'op':'unknown'}]))
        self.assertEqual(result.status,'duplicate')
        require_trace(self,trace,['transaction_envelope'],'duplicate_envelope_only')
