"""Separate compatibility ledger and runnable stage-harness controls.

The executed controls reorder or remove the adopted store's library calls in
memory and require the named compatibility assertion to fire. Exact adapter
source edits for the manifest's semantic entries remain unfilled; this command
executes ONLY named harness controls.
"""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from .validator_adoption import require_trace
from .test_validator_compatibility import LegacyCompatibility
from .test_validator_runtime_compatibility import RuntimeCompatibility, ENTRYPOINTS, assert_adoption_import
import blazon.structure as structure

ASSETS=Path(__file__).resolve().parent
ROOT=ASSETS.parent


def main():
    manifest=json.loads((ASSETS/'validator_integration_mutations.json').read_text())
    assert manifest,'SETUP: missing adapter mutation manifest'
    case=unittest.TestCase()
    expected=['header','pieces','base:first','snapshot:first','relationship:first','duplicate:first',
              'base:second','snapshot:second','relationship:second','duplicate:second',
              'omitted_cleanup','collection_snapshot','later_header','commit']
    variants={}
    v=expected.copy();v.remove('relationship:first');v.insert(2,'relationship:first');variants['relationship_into_base']=v
    v=expected.copy();v.remove('duplicate:first');v.insert(2,'duplicate:first');variants['duplicate_into_base']=v
    v=expected.copy();v.remove('base:second');v.insert(3,'base:second');variants['later_base_before_snapshot']=v
    v=expected.copy();v.remove('collection_snapshot');v.insert(2,'collection_snapshot');variants['early_collection_snapshot']=v
    v=expected.copy();v.remove('collection_snapshot');v.insert(-1,'collection_snapshot');variants['late_collection_snapshot']=v
    v=expected.copy();v.remove('omitted_cleanup');v.insert(-1,'omitted_cleanup');variants['late_omitted_cleanup']=v
    helpers=[]
    for name,observed in variants.items():
        try:require_trace(case,observed,expected,name)
        except AssertionError as exc:
            assert 'ADAPTER_ORDER:'+name in str(exc),'WRONG_CONTROL_ASSERTION'
            helpers.append({'control':name,'expected_assertion':'ADAPTER_ORDER:'+name,'killed':True})
        else:raise AssertionError('SURVIVING_HARNESS_CONTROL:'+name)
    # Prefix bookkeeping and admission have distinct assertions, not traces
    # pretending a pure validator owns store state.
    for name,observed,expected_value in [
        ('future_ids_in_prefix',[{'first','second'}], [set()]),
        ('operation_before_admission',['envelope','operation','duplicate'],['envelope','duplicate'])]:
        try:case.assertEqual(observed,expected_value,'ADAPTER_CONTROL:'+name)
        except AssertionError as exc:
            assert 'ADAPTER_CONTROL:'+name in str(exc)
            helpers.append({'control':name,'expected_assertion':'ADAPTER_CONTROL:'+name,'killed':True})
        else:raise AssertionError('SURVIVING_HARNESS_CONTROL:'+name)
    # Execute the compatibility tests against the adopted store with its
    # library calls deliberately reordered or removed, through the names the
    # store binds. These are in-memory harness controls, not claimed adapter
    # source mutation kills.
    real_base=structure.validate_piece_base;real_pieces=structure.validate_operation_pieces
    real_apply=structure.EvidenceStore._apply
    def relationship_first(piece,**context):
        if piece.get('relationships',{}).get('collection')!='c':
            raise structure.EvidenceError('relationship checked before snapshot')
        return real_base(piece,**context)
    seen=set()
    def duplicate_first(piece,**context):
        if context['member_index']==0:seen.clear()
        if piece.get('id') in seen:raise structure.EvidenceError('duplicate checked before snapshot')
        seen.add(piece.get('id'))
        return real_base(piece,**context)
    def later_base_first(operation,**context):
        problem=real_pieces(operation,**context)
        if problem is None:
            for member_index,member in enumerate(operation['pieces']):
                if real_base(member,index=context['index'],member_index=member_index) is not None:
                    raise structure.EvidenceError('later member checked before earlier snapshot')
        return problem
    def body_before_admission(store,message):
        ops=message.get('operations')
        if isinstance(ops,list) and ops and isinstance(ops[0],dict) and ops[0].get('op')=='unknown':
            raise structure.EvidenceError('operation checked before admission')
        return real_apply(store,message)
    controls=[
        ('executed_relationship_before_snapshot',structure,'validate_piece_base',relationship_first,
         'test_same_member_snapshot_wins_over_relationship_and_duplicate','SAME_MEMBER_SNAPSHOT_FIRST'),
        ('executed_duplicate_before_snapshot',structure,'validate_piece_base',duplicate_first,
         'test_same_member_snapshot_wins_over_relationship_and_duplicate','SAME_MEMBER_SNAPSHOT_FIRST'),
        ('executed_later_base_before_snapshot',structure,'validate_operation_pieces',later_base_first,
         'test_snapshot_first_member_wins_over_later_base_error','SNAPSHOT_BEFORE_LATER_BASE'),
        ('executed_element_preflight_removed',structure,'validate_operation_pieces',lambda operation,**context:None,
         'test_base_and_all_dict_preflight_precede_every_snapshot','snapshot too early'),
        ('executed_body_before_admission',structure.EvidenceStore,'_apply',body_before_admission,
         'test_admission_short_circuits_body_but_not_envelope','DUPLICATE_BEFORE_BODY'),
    ]
    outputs=[]
    for name,owner,attribute,mutant,method,marker in controls:
        with patch.object(owner,attribute,mutant):
            try:getattr(LegacyCompatibility(),method)()
            except AssertionError as exc:
                assert marker in str(exc),'WRONG_CONTROL_ASSERTION:'+name+':'+str(exc)
                outputs.append({'control':name,'expected_assertion':marker,
                                'observed':str(exc),'killed':True})
            else:raise AssertionError('SURVIVING_HARNESS_CONTROL:'+name)
    # A second copy of the package placed ahead of the checkout must be caught
    # as the wrong origin by every production entrypoint's import probe.
    origin=[]
    with tempfile.TemporaryDirectory(prefix='validator-shadow-',dir='/tmp') as directory:
        shadow=Path(directory)/'elsewhere'
        shutil.copytree(ROOT/'blazon_source_validator',shadow/'blazon_source_validator',
                        ignore=shutil.ignore_patterns('__pycache__','tests'))
        for name in ENTRYPOINTS:
            try:assert_adoption_import(case,name,shadow=str(shadow))
            except AssertionError as exc:
                assert 'ADOPTION_VALIDATOR_ORIGIN' in str(exc),'WRONG_ORIGIN_ASSERTION'
                origin.append({'entrypoint':name,'assertion':'ADOPTION_VALIDATOR_ORIGIN','detected':True})
            else:raise AssertionError('SURVIVING_ORIGIN_CONTROL:'+name)
    # Exercise two independent decoder changes, not assertion-helper examples.
    real_loads=json.loads
    def no_nan(text,*args,**kw):
        def reject(value):raise ValueError('nonfinite forbidden by mutant')
        return real_loads(text,*args,parse_constant=reject,**kw)
    def first_key(text,*args,**kw):
        def pairs(items):
            result={}
            for key,value in items:result.setdefault(key,value)
            return result
        return real_loads(text,*args,object_pairs_hook=pairs,**kw)
    for name,mutant,marker in [('reject_nan',no_nan,'NONFINITE_PRESERVED'),('first_duplicate_key',first_key,'DUPLICATE_KEY_LAST_WINS')]:
        with patch.object(json,'loads',mutant):
            try:RuntimeCompatibility().test_ingress_duplicate_key_nonfinite_decode_and_byte_boundaries()
            except AssertionError as exc:
                assert marker in str(exc),'WRONG_INGRESS_ASSERTION:'+str(exc)
                outputs.append({'control':name,'expected_assertion':marker,'observed':str(exc),'killed':True})
            else:raise AssertionError('SURVIVING_INGRESS_CONTROL:'+name)
    print(json.dumps({'kind':'integration-harness-controls-only','assertion_helper_selfchecks':helpers,
                      'integration_mutations':outputs,'adoption_origin_controls':origin,
                      'source_mutations_executed':False,'manifest_entries':len(manifest)},indent=2))


if __name__=='__main__':main()
