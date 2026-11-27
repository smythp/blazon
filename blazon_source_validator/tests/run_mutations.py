"""Fail-closed mutation runner. Semantic primary edits are Phase 3 evidence.

--negative-controls qualifies the harness now. The default path requires a
fully green real primary, then a concrete edit for EVERY manifest entry.
"""
import argparse
import ast
import copy
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import shadow
from .support import ASSETS, NAMES, vectors, run_vector
from .selfcheck import ShadowContract
from .specification import Contract


def validate_manifest(ledger, coverage=None):
    if not ledger or len({e['id'] for e in ledger})!=len(ledger):
        raise RuntimeError('SETUP: missing/duplicate mutation ledger')
    literal_ids={v['id'] for v in vectors()}
    if not literal_ids.issubset({e['id'] for e in ledger}):
        raise RuntimeError('SETUP: literal vector omitted from mutation ledger')
    tests={e['test'] for e in ledger}
    required={'PrimaryContract.'+name for name in dir(Contract) if name.startswith('test_')}
    required.update({'PrimaryDefinitions.test_packaged_definitions_are_present_and_immutable',
                     'PrimaryDefinitions.test_ordered_definition_ids_and_deep_immutability',
                     'PrimaryDefinitions.test_import_is_independent_of_games_and_external_runtime_dependencies'})
    if not required.issubset(tests):
        raise RuntimeError('SETUP: property/definition assertion omitted from mutation ledger')
    for entry in ledger:
        if not entry.get('semantic_change') or not entry.get('assertion'):
            raise RuntimeError('SETUP: mutation lacks semantic change or expected assertion')
        owner,name=entry['test'].split('.')
        from . import test_primary
        if not hasattr(getattr(test_primary,owner),name):
            raise RuntimeError('SETUP: unresolved mutation test')
    if coverage is None:coverage=json.loads((ASSETS/'coverage.json').read_text())
    definitions=json.loads((ASSETS/'definitions.json').read_text())
    if not coverage or not definitions:
        raise RuntimeError('SETUP: missing coverage/definitions')
    ids={e['id'] for e in ledger}
    for row in coverage:
        if (not row['negative_vectors'] or not row['mutation_ids'] or
            row['positive_vector'] not in literal_ids or
            not set(row['negative_vectors']).issubset(literal_ids) or
            not set(row['mutation_ids']).issubset(ids)):
            raise RuntimeError('SETUP: unresolved coverage reference')
    if not {r[0] for r in definitions}.issubset({r['rule_id'] for r in coverage}):
        raise RuntimeError('SETUP: definition missing coverage')
    assert_shadow_independence((ASSETS/'shadow.py').read_text())


def assert_shadow_independence(source):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node,ast.Import):
            assert all(a.name in {'dataclasses','collections.abc'} for a in node.names), 'SHADOW_IMPORT_INDEPENDENCE'
        if isinstance(node,ast.ImportFrom):
            assert node.level==0 and node.module in {'dataclasses','collections.abc'}, 'SHADOW_IMPORT_INDEPENDENCE'
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Name):
            assert node.func.id not in {'__import__','exec','eval'}, 'SHADOW_IMPORT_INDEPENDENCE'


def require_semantic_failure(status,result,assertion,identity):
    if result['errors'] or result['skips'] or not result['tests']:
        raise RuntimeError('HARNESS_CRASH_OR_MISSING_TESTS:'+identity)
    # Only the actual exception message counts, never source lines or a cause.
    matching=[f for f in result['failures'] if assertion in f['message']]
    if status!=1 or len(matching)!=len(result['failures']) or not matching:
        raise RuntimeError('SURVIVOR_OR_WRONG_ASSERTION:'+identity)


def worker(names):
    module=importlib.import_module('.test_primary',__package__)
    suite=(unittest.defaultTestLoader.loadTestsFromNames(names,module)
           if names else unittest.defaultTestLoader.loadTestsFromModule(module))
    class Result(unittest.TextTestResult):
        def __init__(self,*args):
            super().__init__(*args);self.messages={}
        def addFailure(self,test,err):
            self.messages[test.id()]=str(err[1]);super().addFailure(test,err)
    result=unittest.TextTestRunner(stream=io.StringIO(),resultclass=Result).run(suite)
    record={'tests':result.testsRun,'failures':[{'test':t.id(),'trace':trace,'message':result.messages[t.id()]} for t,trace in result.failures],
            'errors':[{'test':t.id(),'trace':trace} for t,trace in result.errors],
            'skips':len(result.skipped)}
    print(json.dumps(record))
    return 0 if result.wasSuccessful() and result.testsRun and not result.skipped else 1


def negative_controls():
    records=[]
    ledger=json.loads((ASSETS/'mutation_manifest.json').read_text())
    validate_manifest(ledger)
    def must_fail(name, action, marker):
        try:
            action()
        except AssertionError as exc:
            if marker not in str(exc):
                raise AssertionError('WRONG_ASSERTION:'+name+':'+str(exc)) from exc
            records.append({'control':name,'assertion':marker,'observed':str(exc),'killed':True})
        else:
            raise AssertionError('SURVIVING_CONTROL:'+name)
    case=unittest.TestCase()
    try:
        validate_manifest(ledger[1:])
    except RuntimeError as exc:
        if 'literal vector omitted' not in str(exc):raise
        records.append({'control':'missing_mutation_evidence','assertion':str(exc),'killed':True})
    else:raise AssertionError('SURVIVING_CONTROL:missing_mutation_evidence')
    good={'tests':1,'failures':[{'trace':'AssertionError: DESIGNATED','message':'DESIGNATED'}],'errors':[],'skips':0}
    require_semantic_failure(1,good,'DESIGNATED','control_good')
    for name,status,record in [
        ('green_mutant',0,dict(good,failures=[])),
        ('wrong_assertion',1,dict(good,failures=[{'trace':'DESIGNATED cause; AssertionError: OTHER','message':'OTHER'}])),
        ('import_crash',1,dict(good,errors=[{'trace':'ImportError'}])),
        ('syntax_crash',1,dict(good,errors=[{'trace':'SyntaxError'}])),
        ('zero_tests',1,dict(good,tests=0)),
        ('skipped_tests',1,dict(good,skips=1))]:
        try:require_semantic_failure(status,record,'DESIGNATED',name)
        except RuntimeError as exc:
            records.append({'control':'mutation_runner_rejects_'+name,'assertion':str(exc),'killed':True})
        else:raise AssertionError('SURVIVING_CONTROL:'+name)
    fake=SimpleNamespace(**{n:getattr(shadow,n) for n in NAMES.values()})
    for n in NAMES.values():setattr(fake,n,lambda *a,**kw:None)
    detected=0
    for vector in vectors():
        if vector['expected'] is None:continue
        try:run_vector(case,fake,vector)
        except AssertionError as exc:
            marker='CONTRACT:'+vector['id']
            if marker not in str(exc):raise AssertionError('WRONG_ASSERTION:always_success_candidate:'+str(exc)) from exc
            detected+=1
        except Exception as exc:
            raise AssertionError('HARNESS_CRASH:always_success_candidate:'+vector['id']+':'+type(exc).__name__) from exc
        else:raise AssertionError('SURVIVING_CONTROL:always_success_candidate:'+vector['id'])
    records.append({'control':'always_success_candidate','assertion':'CONTRACT:<every negative literal>',
                    'observed':detected,'killed':detected>0})
    vector=next(v for v in vectors() if v['id']=='envelope__sequence__bool')
    altered=copy.deepcopy(vector);altered['expected']['code']='minimum'
    must_fail('wrong_literal_expectation',lambda:run_vector(case,shadow,altered),'CONTRACT:'+vector['id'])
    original=shadow.check
    def omitted(value,path,rule):
        return None if rule=='positive_integer' else original(value,path,rule)
    with patch.object(shadow,'check',omitted):
        must_fail('shadow_omitted_sequence_rule',lambda:run_vector(case,shadow,vector),'CONTRACT:'+vector['id'])
    vector2=next(v for v in vectors() if v['id']=='header_replace__collection_complete__integer')
    def loose_true(value,path,rule):
        if rule=='literal_true' and value==True:return None
        return original(value,path,rule)
    with patch.object(shadow,'check',loose_true):
        must_fail('shadow_complete_equals_true',lambda:run_vector(case,shadow,vector2),'CONTRACT:'+vector2['id'])
    sc=ShadowContract()
    with patch.object(shadow,'decimal',str):
        must_fail('shadow_unbounded_decimal_format',sc.test_huge_indices_all_stages_and_safe_result_representations,'HUGE_RENDER:')
    def unsafe_repr(value):return repr(value.path)
    with patch.object(shadow.Violation,'__repr__',unsafe_repr):
        must_fail('shadow_default_record_repr',sc.test_huge_indices_all_stages_and_safe_result_representations,'HUGE_RENDER:')
    original_base=shadow.validate_piece_base
    def mutates(piece,**kwargs):
        result=original_base(piece,**kwargs)
        if isinstance(piece,dict):piece['touched']=True
        return result
    base=next(v for v in vectors() if v['id']=='base__minimal_success')
    with patch.object(shadow,'validate_piece_base',mutates):
        must_fail('shadow_input_mutation',lambda:run_vector(case,shadow,base),'INPUT_UNCHANGED:')
    original_member=shadow.validate_replacement_member
    def insert_prefix(member,**kwargs):
        result=original_member(member,**kwargs)
        if result is None and isinstance(kwargs['previous_member_ids'],set):
            kwargs['previous_member_ids'].add(member['id'])
        return result
    with patch.object(shadow,'validate_replacement_member',insert_prefix):
        must_fail('shadow_prefix_mutation',sc.test_prefix_is_read_only_local_and_relationship_precedes_duplicate,'PREFIX_UNCHANGED')
    # Each control must trigger its named assertion.
    for attribute,value,marker in [('SCHEMA','wrong','SCHEMA_LITERAL'),('PROFILE','wrong','PROFILE_LITERAL'),
                                  ('validate_message',lambda x:None,'NO_FULL_PREFLIGHT:validate_message')]:
        with patch.object(shadow,attribute,value,create=True):
            must_fail('split_'+attribute,sc.test_constants_and_no_monolithic_api,marker)
    def exact_origin(value,**kw):
        if isinstance(value,dict) and isinstance(value.get('origin'),str) and type(value['origin']) is not str:
            return shadow.failure(('operations',0,'pieces',0,'origin'),'type','nonempty_string',value['origin'])
        return original_base(value,**kw)
    with patch.object(shadow,'validate_piece_base',exact_origin):
        must_fail('exact_str_origin',sc.test_subclasses_at_each_predicate_position,'STRING_SUBCLASS:base:origin')
    real_index=shadow.index_argument
    def exact_integer(value):
        if type(value) is not int:raise TypeError('exact int mutant')
        return real_index(value)
    with patch.object(shadow,'index_argument',exact_integer):
        must_fail('exact_integer_index',sc.test_subclasses_at_each_predicate_position,'INTEGER_SUBCLASS:header:index')
    def tuple_array(value,path,rule):
        if rule=='nonempty_list' and isinstance(value,tuple):return None
        return original(value,path,rule)
    with patch.object(shadow,'check',tuple_array):
        must_fail('tuple_array',sc.test_conventional_subclasses_and_tuple_rejection,'TUPLE_ARRAY')
    def narrow_mapping(value,path,rule):
        if rule=='object' and not isinstance(value,dict):return shadow.failure(path,'type',rule,value)
        return original(value,path,rule)
    with patch.object(shadow,'check',narrow_mapping):
        must_fail('narrow_mapping',sc.test_mapping_vs_dict_domains,'MAPPING_ENVELOPE')
    def widen_dict(value,path,rule):
        from collections.abc import Mapping
        if rule=='dict' and isinstance(value,Mapping):return None
        return original(value,path,rule)
    with patch.object(shadow,'check',widen_dict):
        must_fail('widen_dict',sc.test_mapping_vs_dict_domains,'STRICT_DICT:header')
    # Restrict each container mutation to one stage and one predicate position.
    # Stage isolation matters: header/pieces roots and base/member roots share paths.
    for name,stage,path,rule,marker in [
        ('pieces_root','pieces',('operations',0),'dict','STRICT_DICT:pieces'),
        ('base_root','base',('operations',0,'pieces',0),'dict','STRICT_DICT:base'),
        ('element','pieces',('operations',0,'pieces',0),'dict','STRICT_DICT:pieces.0'),
        ('collection','header',('operations',0,'collection'),'dict','STRICT_COLLECTION_DICT'),
        ('lifetime','header',('operations',0,'lifetime'),'object','MAPPING_LIFETIME'),
        ('collection_lifetime','header',('operations',0,'collection','lifetime'),'object','MAPPING_COLLECTION_LIFETIME'),
        ('base_lifetime','base',('operations',0,'pieces',0,'lifetime'),'object','MAPPING_NESTED'),
        ('base_provenance','base',('operations',0,'pieces',0,'provenance'),'object','MAPPING_NESTED'),
        ('base_value','base',('operations',0,'pieces',0,'value'),'object','MAPPING_NESTED'),
        ('member_root','replacement',('operations',0,'pieces',0),'object','MAPPING_MEMBER'),
        ('member_relationships','replacement',('operations',0,'pieces',0,'relationships'),'object','MAPPING_MEMBER'),
    ]:
        original_stage=getattr(shadow,NAMES[stage])
        def changed_check(value,actual_path,actual_rule):
            if actual_path==path and actual_rule==rule:
                return (widen_dict if rule=='dict' else narrow_mapping)(value,actual_path,actual_rule)
            return original(value,actual_path,actual_rule)
        def changed_stage(*args,**kwargs):
            with patch.object(shadow,'check',changed_check):
                return original_stage(*args,**kwargs)
        with patch.object(shadow,NAMES[stage],changed_stage):
            must_fail('container_'+name,sc.test_mapping_vs_dict_domains,marker)
    with patch.object(shadow.Violation,'pointer',property(lambda self:'/wrong')):
        must_fail('huge_wrong_pointer_identity',sc.test_huge_indices_all_stages_and_safe_result_representations,'HUGE_POINTER')
    import blazon_source_validator as primary
    def absent_header(*args,**kwargs):
        raise NotImplementedError('Phase 3 absent: validate_operation_header')
    with patch.object(sc,'api',primary), patch.object(primary,'validate_operation_header',absent_header):
        must_fail('huge_absent_identity',sc.test_huge_indices_all_stages_and_safe_result_representations,'PRIMARY_ABSENT:validate_operation_header')
    def change_digit_limit(n):
        sys.set_int_max_str_digits(0)
        return str(n)
    with patch.object(shadow,'decimal',change_digit_limit):
        must_fail('global_digit_write_identity',sc.test_huge_indices_all_stages_and_safe_result_representations,'GLOBAL_DIGIT_LIMIT_WRITE')
    from dataclasses import make_dataclass
    from .definition_support import definitions
    literal=tuple((a,b,tuple(c),d) for a,b,c,d in json.loads((ASSETS/'definitions.json').read_text()))
    operation_names=frozenset({'upsert','replace','end_lifetime'})
    Record=make_dataclass('Record',['rule_id','stage','path','expected'],frozen=True)
    def project(rules,operations=operation_names):
        return definitions(SimpleNamespace(_ALLOWED_OPERATIONS=operations,_SHAPE_RULES=rules))
    case.assertEqual(project(literal),project(tuple(Record(*r) for r in literal)),'NEUTRAL_DEFINITION_RECORDS')
    records.append({'control':'neutral_definition_record_equivalence','assertion':'NEUTRAL_DEFINITION_RECORDS','passed':True})
    for name,rules,operations,marker in [
        ('absent_rules',NotImplemented,operation_names,'PRIMARY_ABSENT:protocol.rules'),
        ('empty_rules',(),operation_names,'NONEMPTY_DEFINITIONS'),
        ('mutable_rules',list(literal),operation_names,'DEEP_IMMUTABLE_DEFINITIONS'),
        ('mutable_operations',literal,set(operation_names),'IMMUTABLE_ALLOWED_OPERATIONS'),
        ('missing_operations',literal,None,'IMMUTABLE_ALLOWED_OPERATIONS'),
        ('wrong_operations',literal,frozenset({'upsert'}),'ALLOWED_OPERATION_VALUES'),
        ('mutable_nested_path',((literal[0][0],literal[0][1],list(literal[0][2]),literal[0][3]),)+literal[1:],operation_names,'DEEP_IMMUTABLE_DEFINITIONS')]:
        must_fail(name,lambda:project(rules,operations),marker)
    must_fail('reordered_definitions',lambda:case.assertEqual(project(literal[::-1]),literal,'PACKAGED_RULE_ORDER_AND_IDS'),'PACKAGED_RULE_ORDER_AND_IDS')
    must_fail('shadow_import_control',lambda:assert_shadow_independence('from blazon_source_validator import protocol'),'SHADOW_IMPORT_INDEPENDENCE')
    from .test_primary import IMPORT_CHECK_CODE
    env=dict(os.environ);env.pop('PYTHONPATH',None)
    for module,marker in [('pydantic','IMPORT_INDEPENDENCE'),('blazon_source_validator.tests','IMPORT_TEST_INDEPENDENCE')]:
        p=subprocess.run([sys.executable,'-B','-c',IMPORT_CHECK_CODE,module],env=env,
                         capture_output=True,text=True,timeout=15)
        if p.returncode!=1 or not p.stderr.splitlines() or p.stderr.splitlines()[-1]!='AssertionError: '+marker:
            raise RuntimeError('IMPORT_CONTROL_CRASH_OR_SURVIVOR:'+module+':'+p.stderr)
        records.append({'control':'primary_forbidden_import_'+module,'assertion':marker,'killed':True})
    for name,bad in [('empty_coverage',[]),('dangling_coverage',[{'positive_vector':'unknown','negative_vectors':['unknown'],'mutation_ids':['unknown']}])]:
        try:validate_manifest(ledger,bad)
        except RuntimeError as exc:records.append({'control':name,'assertion':str(exc),'killed':True})
        else:raise AssertionError('SURVIVING_CONTROL:'+name)
    # Reject copies made through C fast paths as well as Python iteration.
    member_function=shadow.validate_replacement_member
    transforms=[
        ('set_constructor',set,'set'),
        ('set_copy',lambda p:p.copy() if isinstance(p,set) else p,'set'),
        ('frozenset_from_set',lambda p:frozenset(p) if isinstance(p,set) else p,'set'),
        ('set_from_frozenset',lambda p:set(p) if isinstance(p,frozenset) else p,'frozenset'),
        ('frozenset_subclass_constructor',lambda p:frozenset(p) if isinstance(p,frozenset) and type(p) is not frozenset else p,'FrozenSubclass'),
        ('frozenset_subclass_copy',lambda p:p.copy() if isinstance(p,frozenset) and type(p) is not frozenset else p,'FrozenSubclass'),
    ]
    for name,transform,domain in transforms:
        def copied(member,**kw):
            kw['previous_member_ids']=transform(kw['previous_member_ids'])
            return member_function(member,**kw)
        with patch.object(shadow,'validate_replacement_member',copied):
            must_fail('prefix_'+name,sc.test_prefix_copy_allocation_does_not_grow_with_prefix,
                      'PREFIX_COPY_ALLOCATION:'+domain+':new')
    for domain in (set,frozenset):
        def iterated(member,**kw):
            prefix=kw['previous_member_ids']
            if isinstance(prefix,domain):kw['previous_member_ids']={identity for identity in prefix}
            return member_function(member,**kw)
        with patch.object(shadow,'validate_replacement_member',iterated):
            must_fail('prefix_iterate_'+domain.__name__,sc.test_prefix_membership_does_not_rescan_all_prior_ids,
                      'PREFIX_NOT_RESCANNED:'+domain.__name__)
    def frozen_identity(member,**kw):
        prefix=kw['previous_member_ids']
        if type(prefix) is frozenset:
            copied=prefix.copy()
            case.assertIs(copied,prefix,'FROZEN_COPY_IDENTITY')
            kw['previous_member_ids']=copied
        return member_function(member,**kw)
    with patch.object(shadow,'validate_replacement_member',frozen_identity):
        sc.test_prefix_copy_allocation_does_not_grow_with_prefix()
    records.append({'control':'exact_frozenset_copy_identity','assertion':'FROZEN_COPY_IDENTITY','passed':True})
    for stage,function in NAMES.items():
        real=getattr(shadow,function)
        for exception in (RuntimeError,MemoryError):
            for outcome in ('success','violation'):
                def swallowed(value,**kw):
                    try:return real(value,**kw)
                    except exception:
                        return None if outcome=='success' else shadow.failure((),'type','object',None)
                with patch.object(shadow,function,swallowed):
                    must_fail('swallow_'+stage+'_'+exception.__name__+'_'+outcome,
                              sc.test_hostile_getter_and_memory_errors_propagate,
                              'NO_BROAD_CATCH:'+stage+':'+exception.__name__)
    real_lifetime=shadow.lifetime
    for exception in (RuntimeError,MemoryError):
        def swallow_nested(value,path):
            try:return real_lifetime(value,path)
            except exception:return None
        with patch.object(shadow,'lifetime',swallow_nested):
            must_fail('swallow_nested_lifetime_'+exception.__name__,sc.test_hostile_getter_and_memory_errors_propagate,
                      'NO_BROAD_CATCH:header:'+exception.__name__+':collection.lifetime')
    # Field-local controls intentionally leave root diagnostics unchanged.
    fields=[('envelope','envelope',('sequence',),'type'),
            ('header','header_replace',('collection','complete'),'literal'),
            ('pieces','pieces',('pieces',0),'type'),
            ('base','base',('currency',),'literal'),
            ('replacement','replacement',('relationships','collection'),'relationship')]
    for stage,seed_name,field,code in fields:
        real=getattr(shadow,NAMES[stage])
        prefix=() if stage=='envelope' else ('operations',0)
        if stage in ('base','replacement'):prefix+=('pieces',0)
        for render in (repr,str):
            def rendered(value,**kw):
                result=real(value,**kw)
                if result is not None and result.path==prefix+field and result.code==code:
                    selected=value
                    for segment in field:selected=selected[segment]
                    render(selected)
                return result
            marker=('NO_INPUT_REPR:' if render is repr else 'NO_INPUT_STR:')+seed_name+':'+'.'.join(map(str,field))+':'+code
            with patch.object(shadow,NAMES[stage],rendered):
                must_fail('field_'+render.__name__+'_'+stage,
                          sc.test_field_diagnostics_never_repr_or_coerce_input,marker)
    print(json.dumps({'kind':'executed-shadow-and-harness-negative-controls','controls':records},indent=2))
    return 0


def execute(module,cwd,names=()):
    env=dict(os.environ);env.pop('PYTHONPATH',None);env['PYTHONDONTWRITEBYTECODE']='1'
    proc=subprocess.run([sys.executable,'-B','-m',module,'--worker',*names],cwd=cwd,
                        env=env,capture_output=True,text=True,timeout=120)
    try:record=json.loads(proc.stdout)
    except ValueError as exc:raise RuntimeError('SETUP: worker did not produce JSON: '+proc.stderr[-2000:]) from exc
    if record['errors'] or record['skips'] or not record['tests']:
        raise RuntimeError('HARNESS_CRASH_OR_MISSING_TESTS:'+json.dumps(record))
    return proc.returncode,record


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--negative-controls',action='store_true')
    parser.add_argument('--worker',nargs='*')
    args=parser.parse_args()
    if args.worker is not None:return worker(args.worker)
    if args.negative_controls:return negative_controls()
    ledger=json.loads((ASSETS/'mutation_manifest.json').read_text())
    validate_manifest(ledger)
    module=__package__+'.run_mutations'
    status,baseline=execute(module,Path.cwd())
    if status:
        markers=sorted({'PRIMARY_ABSENT' if r['message'].startswith('PRIMARY_ABSENT:') else 'OTHER_ASSERTION'
                        for r in baseline['failures']})
        print(json.dumps({'kind':'primary-mutations-not-run','reason':'GREEN_PRIMARY_BASELINE_REQUIRED',
                          'tests':baseline['tests'],'failures':len(baseline['failures']),'markers':markers}))
        return 2
    import blazon_source_validator as primary
    for entry in ledger:
        if not entry.get('edits'):
            raise RuntimeError('PHASE3_EDIT_REQUIRED:'+entry['id'])
        with tempfile.TemporaryDirectory(prefix='validator-mut-',dir='/tmp') as directory:
            root=Path(directory);package=root/primary.__name__
            shutil.copytree(Path(primary.__file__).resolve().parent,package,
                            ignore=shutil.ignore_patterns('__pycache__','*.egg-info','build','dist','tests'))
            shutil.copytree(ASSETS,package/'tests',ignore=shutil.ignore_patterns('__pycache__'))
            for edit in entry['edits']:
                relative=Path(edit['file'])
                if (relative.is_absolute() or '..' in relative.parts or
                        not relative.parts or relative.parts[0]=='tests' or relative.suffix!='.py'):
                    raise RuntimeError('UNSAFE_EDIT_PATH:'+entry['id'])
                path=package/relative
                old=path.read_text()
                if not edit['before'] or old.count(edit['before'])!=1:
                    raise RuntimeError('EXACT_EDIT_MATCH_REQUIRED:'+entry['id'])
                path.write_text(old.replace(edit['before'],edit['after'],1))
            status,result=execute(primary.__name__+'.'+ASSETS.name+'.run_mutations',root,[entry['test']])
            require_semantic_failure(status,result,entry['assertion'],entry['id'])
            print(json.dumps({'mutation':entry['id'],'killed':True,'assertion':entry['assertion']}))
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except (RuntimeError,subprocess.TimeoutExpired) as exc:
        print('SETUP_OR_MUTATION_FAILURE: '+str(exc),file=sys.stderr)
        raise SystemExit(3)
