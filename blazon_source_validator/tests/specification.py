"""Executable public contract. This file is not discovered as a primary test.

Both test_primary and selfcheck subclass it; selfcheck is explicitly reference
qualification, never evidence that the absent primary conforms.
"""
import concurrent.futures
import copy
from collections import UserDict, defaultdict
from dataclasses import FrozenInstanceError
import gc
import random
import sys
from types import MappingProxyType
import weakref
from unittest.mock import patch

from . import shadow
from .support import call, compose, run_vector, seed, stable, assert_result, vectors, prefix_allocation_probe


class ReprBomb:
    def __init__(self,label='root'):
        self.label=label
    def __repr__(self):
        raise AssertionError('NO_INPUT_REPR:'+self.label)
    def __str__(self):
        raise AssertionError('NO_INPUT_STR:'+self.label)


class DictSubclass(dict):
    pass


class ListSubclass(list):
    pass


class IntSubclass(int):
    pass


class StrSubclass(str):
    pass


class Contract:
    def result(self, stage, value, **kwargs):
        return call(self.api, stage, value, **kwargs)

    def test_constants_and_no_monolithic_api(self):
        self.assertEqual(self.api.SCHEMA, 'blazon.semantic-pieces/draft-1','SCHEMA_LITERAL')
        self.assertEqual(self.api.PROFILE, 'draft-1-receiver-shape/v1','PROFILE_LITERAL')
        for name in ('validate_message', 'validate_transaction_operation', 'validate_transaction'):
            self.assertFalse(hasattr(self.api, name), 'NO_FULL_PREFLIGHT:' + name)

    def test_generic_pointer_escape_and_record_ownership(self):
        for path, expected in [((), ''), (('a/b', '~x', 0), '/a~1b/~0x/0'),
                               (('~/', '', 'é', 10), '/~0~1//é/10')]:
            result = self.api.Violation(path, 'type', 'object', 'null', 'diagnosis')
            try:
                self.assertEqual(result.pointer, expected, 'POINTER_ESCAPE')
            except NotImplementedError as exc:
                if str(exc) != 'Phase 3 absent: Violation.pointer':
                    raise
                self.fail('PRIMARY_ABSENT:Violation.pointer')
            self.assertFalse(hasattr(result, '__dict__'), 'SLOTTED_RECORD')
            with self.assertRaises((FrozenInstanceError, AttributeError),msg='FROZEN_RECORD'):
                result.code = 'changed'
            with self.assertRaises((FrozenInstanceError, AttributeError, TypeError),msg='FROZEN_POINTER'):
                result.pointer = '/changed'

    def test_returned_violation_is_frozen_slotted_and_not_an_accumulator(self):
        result=self.result('envelope',None)
        self.assertIsInstance(result,self.api.Violation,'VIOLATION_RETURN_TYPE')
        self.assertFalse(hasattr(result,'__dict__'),'RETURNED_RECORD_SLOTS')
        for name,value in [('path',()),('code','changed'),('actual_kind','changed'),
                           ('expected','changed'),('message','changed')]:
            with self.assertRaises((FrozenInstanceError,AttributeError),msg='RETURNED_RECORD_FROZEN'):
                setattr(result,name,value)

    def test_all_actual_kinds_no_input_repr(self):
        for value, expected in [(None,'null'), (False,'boolean'), (42,'integer'),
                (1.5,'number'), (float('nan'),'number'), (float('inf'),'number'),
                ('x','string'), ([], 'array'), ((), 'other'), (b'x', 'other'),
                (ReprBomb(), 'other'), (UserDict(), 'object')]:
            result = self.result('header', value)
            if isinstance(value, dict):
                continue
            self.assertEqual(result.actual_kind, expected, 'ACTUAL_KIND')
            self.assertEqual(result.code, 'type')
            self.assertEqual(result.expected, 'dict')

    def test_mapping_vs_dict_domains(self):
        for wrap in (MappingProxyType, UserDict):
            self.assertIsNone(self.result('envelope', wrap(seed('envelope'))), 'MAPPING_ENVELOPE')
            member = wrap({'id':'p', 'relationships':wrap({'collection':'c'})})
            self.assertIsNone(self.result('replacement', member, collection_id='c', previous_member_ids=set()), 'MAPPING_MEMBER')
            for stage, value in [('header', seed('header_upsert')), ('pieces',seed('pieces')), ('base',seed('base'))]:
                result = self.result(stage, wrap(value))
                self.assertIsNotNone(result,'STRICT_DICT:'+stage)
                self.assertEqual((result.code,result.expected,result.actual_kind), ('type','dict','object'), 'STRICT_DICT:'+stage)
            op = seed('header_replace'); op['collection'] = wrap(op['collection'])
            result=self.result('header',op)
            self.assertIsNotNone(result,'STRICT_COLLECTION_DICT')
            self.assertEqual(result.path, ('operations',0,'collection'), 'STRICT_COLLECTION_DICT')
            op = seed('header_end');op['lifetime']=wrap(op['lifetime'])
            self.assertIsNone(self.result('header',op),'MAPPING_LIFETIME')
            op = seed('header_replace');op['collection']['lifetime']=wrap(op['collection']['lifetime'])
            self.assertIsNone(self.result('header',op),'MAPPING_COLLECTION_LIFETIME')
            p=seed('base')
            for key in ('lifetime','provenance','value'):
                p[key]=wrap(p[key])
            self.assertIsNone(self.result('base',p),'MAPPING_NESTED')
            result=self.result('pieces',{'pieces':[wrap({})]})
            self.assertIsNotNone(result,'STRICT_DICT:pieces.0')
            self.assertEqual((result.code,result.expected,result.actual_kind),
                             ('type','dict','object'),'STRICT_DICT:pieces.0')

    def test_field_diagnostics_never_repr_or_coerce_input(self):
        # Only representation methods are hostile; equality/access are ordinary.
        class TextBomb(str):
            __repr__=ReprBomb.__repr__;__str__=ReprBomb.__str__
        class IntegerBomb(int):
            __repr__=ReprBomb.__repr__;__str__=ReprBomb.__str__
        class ListBomb(list):
            __repr__=ReprBomb.__repr__;__str__=ReprBomb.__str__
        groups=[
            ('envelope','envelope',[('type','transaction'),('schema','draft1_schema'),
                ('source_run','nonempty_string'),('transaction_id','nonempty_string'),
                ('sequence','positive_integer'),('operations','nonempty_list')]),
            ('header','header_upsert',[('op','operation')]),
            ('header','header_replace',[('collection','dict'),('collection.id','nonempty_string'),
                ('collection.kind','nonempty_string'),('collection.complete','literal_true'),
                ('collection.lifetime','object'),('collection.lifetime.kind','nonempty_string'),
                ('collection.lifetime.id','nonempty_string')]),
            ('header','header_end',[('lifetime','object'),('lifetime.kind','nonempty_string'),
                ('lifetime.id','nonempty_string')]),
            ('pieces','pieces',[('pieces','nonempty_list'),('pieces.0','dict')]),
            ('base','base',[('id','nonempty_string'),('kind','nonempty_string'),('lifetime','object'),
                ('lifetime.kind','nonempty_string'),('lifetime.id','nonempty_string'),
                ('origin','nonempty_string'),('authority','nonempty_string'),('currency','literal_current'),
                ('provenance','object'),('value','object')]),
            ('replacement','replacement',[('id','nonempty_string'),('relationships','object'),
                ('relationships.collection','replacement_collection')]),
        ]
        rows=[]
        for stage,seed_name,fields in groups:
            for field,token in fields:
                code='literal' if token in ('literal_true','literal_current') else (
                     'relationship' if token=='replacement_collection' else 'type')
                rows.append((stage,seed_name,field,ReprBomb(),code,token,'other'))
                if token=='nonempty_string':
                    rows.append((stage,seed_name,field,TextBomb(''),'nonempty',token,'string'))
        for stage,seed_name,token in [('envelope','envelope','object'),('header','header_upsert','dict'),
                ('pieces','pieces','dict'),('base','base','dict'),('replacement','replacement','object')]:
            rows.append((stage,seed_name,'',ReprBomb(),'type',token,'other'))
        # Distinct error constructors beyond wrong-kind/literal/relationship.
        rows.extend([
            ('envelope','envelope','type',TextBomb('wrong'),'unsupported_type','transaction','string'),
            ('envelope','envelope','schema',TextBomb('wrong'),'unsupported_schema','draft1_schema','string'),
            ('header','header_upsert','op',TextBomb('wrong'),'unsupported_operation','operation','string'),
            ('envelope','envelope','sequence',IntegerBomb(0),'minimum','positive_integer','integer'),
            ('envelope','envelope','operations',ListBomb(),'nonempty','nonempty_list','array'),
            ('pieces','pieces','pieces',ListBomb(),'nonempty','nonempty_list','array'),
            ('replacement','replacement','id',TextBomb('p'),'duplicate','unique_replacement_id','string'),
        ])
        for stage,seed_name,field,token in [('envelope','envelope','type','transaction'),
                ('header','header_upsert','op','operation'),('pieces','pieces','pieces','nonempty_list'),
                ('base','base','id','nonempty_string'),('replacement','replacement','id','nonempty_string')]:
            rows.append((stage,seed_name,field,ReprBomb(),'required',token,'missing'))
        for stage,seed_name,field,bomb,code,token,kind in rows:
            label=seed_name+':'+(field or '<root>')+':'+code
            bomb.label=label;obj=seed(seed_name)
            parts=tuple(int(p) if p.isdecimal() else p for p in field.split('.')) if field else ()
            if parts:
                parent=obj
                for part in parts[:-1]:parent=parent[part]
                if kind=='missing':
                    del parent[parts[-1]]
                    obj['unknown_extension']=bomb  # Missing-field errors must not repr the whole input.
                else:parent[parts[-1]]=bomb
            else:obj=bomb
            prefix=() if stage=='envelope' else ('operations',0)
            if stage in ('base','replacement'):prefix+=('pieces',0)
            path=prefix+parts
            expected=dict(path=list(path),pointer=''.join('/'+str(p) for p in path),
                          code=code,expected=token,actual_kind=kind)
            kw={'collection_id':'c','previous_member_ids':{'p'} if code=='duplicate' else set()} if stage=='replacement' else {}
            assert_result(self,self.result(stage,obj,**kw),expected,'FIELD_DIAGNOSTIC:'+label)

    def test_conventional_subclasses_and_tuple_rejection(self):
        tx=DictSubclass(seed('envelope'));tx['sequence']=IntSubclass(1)
        tx['type']=StrSubclass('transaction');tx['operations']=ListSubclass([None])
        self.assertIsNone(self.result('envelope',tx),'SUBCLASSES')
        self.assertIsNone(self.result('base',DictSubclass(seed('base'))))
        self.assertIsNone(self.result('pieces',DictSubclass(pieces=ListSubclass([DictSubclass()]))))
        op=seed('header_replace');op['collection']=DictSubclass(op['collection'])
        self.assertIsNone(self.result('header',op),'COLLECTION_DICT_SUBCLASS')
        for stage,obj,key in [('envelope',seed('envelope'),'operations'),('pieces',seed('pieces'),'pieces')]:
            obj[key]=tuple(obj[key]);r=self.result(stage,obj)
            self.assertIsNotNone(r,'TUPLE_ARRAY')
            self.assertEqual((r.code,r.actual_kind),('type','other'),'TUPLE_ARRAY')
        op=seed('header_replace');op['collection']['complete']=IntSubclass(1)
        result=self.result('header',op)
        self.assertIsNotNone(result,'BOOL_IS_NOT_ONE')
        self.assertEqual(result.code,'literal','BOOL_IS_NOT_ONE')

    def test_subclasses_at_each_predicate_position(self):
        # Ordinary inherited behavior only; custom access/equality is not promised.
        groups=[('envelope','envelope',['type','schema','source_run','transaction_id']),
                ('header','header_upsert',['op']),
                ('header','header_replace',['op','collection.id','collection.kind',
                    'collection.lifetime.kind','collection.lifetime.id']),
                ('header','header_end',['op','lifetime.kind','lifetime.id']),
                ('base','base',['id','kind','lifetime.kind','lifetime.id','origin','authority','currency']),
                ('replacement','replacement',['id','relationships.collection'])]
        for stage,seed_name,paths in groups:
            for path in paths:
                obj=seed(seed_name);parent=obj;parts=path.split('.')
                for part in parts[:-1]:parent=parent[part]
                parent[parts[-1]]=StrSubclass(parent[parts[-1]])
                kw={'collection_id':'c','previous_member_ids':set()} if stage=='replacement' else {}
                self.assertIsNone(self.result(stage,obj,**kw),'STRING_SUBCLASS:'+seed_name+':'+path)
        for field in ('collection_id','previous_member_ids'):
            kw={'collection_id':'c','previous_member_ids':set()}
            kw[field]=StrSubclass('c') if field=='collection_id' else frozenset({StrSubclass('p')})
            try:r=self.result('replacement',seed('replacement'),**kw)
            except TypeError:self.fail('STRING_SUBCLASS_CONTEXT:'+field)
            self.assertEqual(None if r is None else r.code,
                             None if field=='collection_id' else 'duplicate','STRING_SUBCLASS_CONTEXT:'+field)
        member=seed('replacement');member['id']=StrSubclass(member['id'])
        r=self.result('replacement',member,collection_id='c',previous_member_ids={'p'})
        self.assertIsNotNone(r,'STRING_SUBCLASS_DUPLICATE_ID')
        self.assertEqual(r.code,'duplicate','STRING_SUBCLASS_DUPLICATE_ID')
        for stage in ('header','pieces','base','replacement'):
            for field in (('index','member_index') if stage in ('base','replacement') else ('index',)):
                kw={'collection_id':'c','previous_member_ids':set()} if stage=='replacement' else {}
                kw[field]=IntSubclass(2)
                try:r=self.result(stage,None,**kw)
                except TypeError:self.fail('INTEGER_SUBCLASS:'+stage+':'+field)
                expected=('operations',2 if field=='index' else 0)
                if stage in ('base','replacement'):expected+=('pieces',2 if field=='member_index' else 0)
                self.assertEqual(r.path,expected,'INTEGER_SUBCLASS:'+stage+':'+field)
        for stage,seed_name,paths in [
            ('envelope','envelope',['','operations']),('header','header_upsert',['']),
            ('header','header_replace',['','collection','collection.lifetime']),
            ('header','header_end',['','lifetime']),('pieces','pieces',['','pieces','pieces.0']),
            ('base','base',['','lifetime','provenance','value']),
            ('replacement','replacement',['','relationships'])]:
            for path in paths:
                obj=seed(seed_name)
                if path:
                    parent=obj;parts=path.split('.')
                    for part in parts[:-1]:parent=parent[int(part) if isinstance(parent,list) else part]
                    key=int(parts[-1]) if isinstance(parent,list) else parts[-1]
                    old=parent[key];parent[key]=ListSubclass(old) if isinstance(old,list) else DictSubclass(old)
                else:obj=DictSubclass(obj)
                kw={'collection_id':'c','previous_member_ids':set()} if stage=='replacement' else {}
                self.assertIsNone(self.result(stage,obj,**kw),'CONTAINER_SUBCLASS:'+seed_name+':'+path)
        for parent in (set,frozenset):
            subclass=type('PrefixSubclass',(parent,),{})
            try:r=self.result('replacement',seed('replacement'),collection_id='c',previous_member_ids=subclass())
            except TypeError:self.fail('PREFIX_SUBCLASS:'+parent.__name__)
            self.assertIsNone(r,'PREFIX_SUBCLASS:'+parent.__name__)

    def test_defaultdict_missing_is_noninserting_at_every_field(self):
        for vector in vectors():
            if not vector['id'].endswith('__missing'):
                continue
            calls=[]; nodes=[]
            def wrap(value):
                if isinstance(value,dict):
                    def factory():
                        calls.append('default');return {}
                    obj=defaultdict(factory,{k:wrap(v) for k,v in value.items()})
                    nodes.append((obj,tuple(obj),tuple(id(v) for v in obj.values())))
                    return obj
                if isinstance(value,list):
                    return [wrap(v) for v in value]
                return value
            obj=wrap(vector['input']);kw=copy.deepcopy(vector['kwargs'])
            if 'previous_member_ids' in kw:kw['previous_member_ids']=set(kw['previous_member_ids'])
            r=self.result(vector['stage'],obj,**kw)
            assert_result(self,r,vector['expected'],'DEFAULTDICT:'+vector['id'])
            self.assertEqual(calls,[],'DEFAULT_FACTORY_NOT_CALLED')
            for node,keys,identities in nodes:
                self.assertEqual(tuple(node),keys,'DEFAULTDICT_KEYS')
                self.assertEqual(tuple(id(v) for v in node.values()),identities,'DEFAULTDICT_IDENTITIES')
        # The actual defaultdict(dict) case, paired with present null.
        for value,code,kind in [(defaultdict(dict,id='p',kind='k'),'required','missing'),
                               (defaultdict(dict,id='p',kind='k',lifetime=None),'type','null')]:
            before=tuple(value)
            r=self.result('base',value)
            self.assertEqual((r.path,r.code,r.actual_kind),(('operations',0,'pieces',0,'lifetime'),code,kind))
            self.assertEqual(tuple(value),before)

    def test_keyword_validation_order_before_candidate_access(self):
        class AccessBomb(dict):
            def get(self,*args):raise AssertionError('CANDIDATE_ACCESSED')
        for stage in ('header','pieces','base','replacement'):
            kw={'collection_id':'c','previous_member_ids':set()} if stage=='replacement' else {}
            for invalid,error in [(True,TypeError),(1.0,TypeError),('0',TypeError),(None,TypeError),(-1,ValueError)]:
                with self.assertRaises(error,msg='INDEX_GUARD:'+stage):
                    self.result(stage,AccessBomb(),index=invalid,**kw)
            if stage in ('base','replacement'):
                for invalid,error in [(False,TypeError),(1.0,TypeError),(None,TypeError),(-1,ValueError)]:
                    with self.assertRaises(error,msg='MEMBER_INDEX_GUARD'):
                        self.result(stage,AccessBomb(),member_index=invalid,**kw)
                with self.assertRaises(TypeError,msg='INDEX_BEFORE_MEMBER'):
                    self.result(stage,AccessBomb(),index=True,member_index=-1,**kw)
        for kw,error in [({'collection_id':None,'previous_member_ids':[]},TypeError),
                         ({'collection_id':'','previous_member_ids':[]},ValueError),
                         ({'collection_id':'c','previous_member_ids':[]},TypeError)]:
            with self.assertRaises(error,msg='CONTEXT_GUARD'):
                self.result('replacement',AccessBomb(),**kw)
        with self.assertRaises(ValueError,msg='MEMBER_BEFORE_CONTEXT'):
            self.result('replacement',AccessBomb(),member_index=-1,collection_id=None,previous_member_ids=[])

    @patch.object(sys,'set_int_max_str_digits',side_effect=AssertionError('GLOBAL_DIGIT_LIMIT_WRITE'))
    def test_huge_indices_all_stages_and_safe_result_representations(self, _forbidden_global_write):
        self.assertTrue(0 < sys.get_int_max_str_digits() <= 5000,
                        'SETUP: normal finite integer digit limit required')
        limit=sys.get_int_max_str_digits()
        for n,digits in [(10**5000,'1'+'0'*5000),(10**5000+123,'1'+'0'*4997+'123')]:
            for stage in ('header','pieces','base','replacement'):
                kw={'collection_id':'c','previous_member_ids':set()} if stage=='replacement' else {}
                for field in ('index','member_index') if stage in ('base','replacement') else ('index',):
                    kw2=dict(kw);kw2[field]=n
                    try:
                        r=self.result(stage,None,**kw2)
                        path=('operations',kw2.get('index',0))
                        expected='/operations/'+(digits if field=='index' else '0')
                        if stage in ('base','replacement'):
                            path+=('pieces',kw2.get('member_index',0))
                            expected+='/pieces/'+(digits if field=='member_index' else '0')
                        self.assertTrue(r.path==path,'HUGE_PATH')
                        self.assertEqual(r.pointer,expected,'HUGE_POINTER')
                        self.assertIn(digits,repr(r),'HUGE_REPR')
                        self.assertIn(digits,str(r),'HUGE_STR')
                        self.assertIn(digits,format(r),'HUGE_FORMAT')
                        self.assertIsInstance(r.message,str,'HUGE_MESSAGE')
                    except AssertionError:
                        raise
                    except (ValueError, TypeError, OverflowError) as exc:
                        self.fail('HUGE_RENDER:'+stage+':'+field+':'+type(exc).__name__)
            with self.assertRaises(TypeError,msg='HUGE_INDEX_BEFORE_CONTEXT_VALIDATION'):
                self.result('replacement',None,index=n,collection_id=None,previous_member_ids=set())
        self.assertEqual(sys.get_int_max_str_digits(),limit,'GLOBAL_DIGIT_LIMIT_UNCHANGED')

    def test_opaque_deep_cycles_aliases_and_host_objects(self):
        cycle=[];cycle.append(cycle)
        deep=0
        for _ in range(3000):deep=[deep]
        opaque={1:ReprBomb(),'cycle':cycle,'deep':deep,'nan':float('nan'),'large':10**5000}
        p=seed('base');p['value']=opaque;p['provenance']=opaque;p['extra']=opaque;p[1]=opaque
        self.assertIsNone(self.result('base',p),'OPAQUE_CONTENTS')
        self.assertIs(p['value'],opaque);self.assertIs(p['provenance'],opaque)
        self.assertIs(cycle[0],cycle)
        tx=seed('envelope');tx['sequence']=10**5000;tx['extra']=opaque;tx['resync']=opaque
        self.assertIsNone(self.result('envelope',tx),'OPAQUE_ENVELOPE')
        op=seed('header_replace');op['collection']['extra']=opaque;op['pieces']=opaque
        self.assertIsNone(self.result('header',op),'OPAQUE_COLLECTION_AND_PIECES')
        for stage,obj in [('envelope',dict(tx,schema=10**5000)),('header',{'op':10**5000})]:
            r=self.result(stage,obj);self.assertEqual((r.code,r.actual_kind),('type','integer'),'NO_INPUT_REPR')

    def test_errors_and_successes_do_not_retain_payload_or_prefix(self):
        held=[]
        for invalid in (False,True):
            p=DictSubclass(seed('base'));payload=DictSubclass(secret=ReprBomb())
            p['value']=payload
            if invalid:p['origin']=payload
            pref=set(['p'])
            refs=[weakref.ref(p),weakref.ref(payload),weakref.ref(pref)]
            held.append(self.result('base',p))
            member=DictSubclass(id='p',relationships={'collection':'c'},value=payload)
            refs.append(weakref.ref(member))
            held.append(self.result('replacement',member,collection_id='c',previous_member_ids=pref))
            del p,payload,pref,member
            gc.collect()
            self.assertTrue(all(ref() is None for ref in refs),'NO_RETAINED_INPUT')
        self.assertEqual(len(held),4)

    def test_prefix_is_read_only_local_and_relationship_precedes_duplicate(self):
        member={'id':'p','relationships':MappingProxyType({'collection':'c'})}
        for prefix in (set(),frozenset(),{'q'},frozenset({'q'})):
            before=prefix.copy()
            self.assertIsNone(self.result('replacement',MappingProxyType(member),collection_id='c',previous_member_ids=prefix),'PREFIX_SUCCESS')
            self.assertEqual(prefix,before,'PREFIX_UNCHANGED')
        prefix={'p'}
        r=self.result('replacement',member,collection_id='c',previous_member_ids=prefix)
        self.assertEqual(r.code,'duplicate','PREFIX_DUPLICATE')
        member['relationships']={'collection':'wrong'}
        r=self.result('replacement',member,collection_id='c',previous_member_ids=prefix)
        self.assertEqual(r.code,'relationship','RELATIONSHIP_BEFORE_DUPLICATE')
        self.assertEqual(prefix,{'p'})
        for rel,kind in [([], 'array'),((), 'other')]:
            member['relationships']=rel
            r=self.result('replacement',MappingProxyType(member),collection_id='c',previous_member_ids=set())
            self.assertEqual((r.code,r.expected,r.actual_kind),('type','object',kind),'RAW_VS_FROZEN_KIND')

    def test_composition_compatibility_and_prefix_reset(self):
        p=seed('base');p['relationships']={'collection':'c'}
        op=seed('header_replace');op['pieces']=[p]
        tx=seed('envelope');tx['operations']=[op,copy.deepcopy(op),{'op':'upsert','pieces':[p,p]}]
        tx['resync']='yes'
        p['lifetime']={'kind':'different','id':'other'};p['subject']='different'
        self.assertIsNone(compose(self.api,tx),'NO_EXTRA_POLICY_OR_GLOBAL_DUPLICATES')
        op['pieces'].append(copy.deepcopy(p))
        r=compose(self.api,tx)
        self.assertEqual((r.path,r.code),(('operations',0,'pieces',1,'id'),'duplicate'),'REPLACE_DUPLICATES')
        op['pieces'][0]={};op['pieces'][1]=None
        r=compose(self.api,tx)
        self.assertEqual((r.path,r.code),(('operations',0,'pieces',1),'type'),'ALL_DICT_PREFLIGHT')

    def test_fable_alternate_composed_literals(self):
        """Check independently derived transaction cases against literal expectations."""
        life={'kind':'look_instance','id':'look/1'}
        piece={'id':'p','kind':'field','lifetime':life,'origin':'o','authority':'a',
               'currency':'current','provenance':{},'value':{}}
        envelope={'type':'transaction','schema':'blazon.semantic-pieces/draft-1',
                  'source_run':'run','transaction_id':'tx','sequence':1,'operations':[]}
        cases=[
            ('all_branches',dict(envelope,operations=[
                {'op':'upsert','pieces':[piece,copy.deepcopy(piece)]},
                {'op':'replace','collection':{'id':'c','kind':'k','complete':True,'lifetime':life},
                 'pieces':[dict(piece,id='m',relationships={'collection':'c'})]},
                {'op':'end_lifetime','lifetime':life,'pieces':None}]),None),
            ('header_before_pieces',dict(envelope,operations=[
                {'op':'replace','collection':{},'pieces':None}]),
             {'path':['operations',0,'collection','id'],
              'pointer':'/operations/0/collection/id','code':'required',
              'expected':'nonempty_string','actual_kind':'missing'}),
            ('earlier_operation',dict(envelope,operations=[{'op':'delete'},None]),
             {'path':['operations',0,'op'],'pointer':'/operations/0/op',
              'code':'unsupported_operation','expected':'operation','actual_kind':'string'}),
            ('wrong_schema_short_circuit',dict(envelope,schema='nope',operations=[None]),
             {'path':['schema'],'pointer':'/schema','code':'unsupported_schema',
              'expected':'draft1_schema','actual_kind':'string'}),
        ]
        for label,transaction,expected in cases:
            assert_result(self,compose(self.api,copy.deepcopy(transaction)),expected,
                          'FABLE_COMPOSED:'+label)

    def test_generated_decoded_objects_and_metamorphic_properties(self):
        rng=random.Random(11032026)
        rows=vectors()
        for i in range(400):
            v=copy.deepcopy(rng.choice(rows));obj=v['input'];kw=v['kwargs']
            if 'previous_member_ids' in kw:kw['previous_member_ids']=set(kw['previous_member_ids'])
            if isinstance(obj,dict):
                keys=list(obj);rng.shuffle(keys);obj={key:obj[key] for key in keys}
                obj['unknown_extension']=[{'deep':[None,True,2.5]}]
            expected=stable(call(shadow,v['stage'],obj,**kw))
            self.assertEqual(expected,v['expected'],'TRANSFORMED_LITERAL:'+str(i))
            result=self.result(v['stage'],obj,**kw)
            assert_result(self,result,expected,'GENERATED:'+str(i))
            assert_result(self,self.result(v['stage'],obj,**kw),expected,'REENTRANT:'+str(i))
            # Diagnostic indices affect only path/pointer, never validity/code/kind.
            if v['stage']!='envelope':
                kw['index']=7
                if 'member_index' in kw:kw['member_index']=11
                other=stable(self.result(v['stage'],obj,**kw))
                if expected is None:self.assertIsNone(other)
                else:
                    self.assertEqual([other[k] for k in ('code','expected','actual_kind')],
                                     [expected[k] for k in ('code','expected','actual_kind')],'INDEX_INDEPENDENCE')
                    self.assertEqual(other['path'][1],7)
                    if 'member_index' in kw:self.assertEqual(other['path'][3],11)
        for token in (' ', '\0', 'é', 'e\u0301', '/~', '\ud800'):
            tx=seed('envelope');op=seed('header_replace');p=seed('base')
            op['collection']['id']=token;p['id']=token;p['relationships']={'collection':token}
            p['origin']=token;p['authority']=token;p['kind']=token
            op['pieces']=[p];tx['operations']=[op];tx['source_run']=token;tx['transaction_id']=token
            self.assertIsNone(compose(self.api,tx),'CONSISTENT_RENAME')

    def test_all_present_key_order_preserves_first_failure(self):
        # These are literal bad values and diagnostic expectations, not results
        # obtained from either validator. Every pair remains present. Parent /
        # descendant pairs cannot both be replaced without deleting a field;
        # the existing missing-field property retains those guard cases.
        groups = [
            ('envelope', 'envelope', (), [()], [
                ('type', None, 'type', 'transaction', 'null'),
                ('schema', None, 'type', 'draft1_schema', 'null'),
                ('source_run', '', 'nonempty', 'nonempty_string', 'string'),
                ('transaction_id', '', 'nonempty', 'nonempty_string', 'string'),
                ('sequence', False, 'type', 'positive_integer', 'boolean'),
                ('operations', [], 'nonempty', 'nonempty_list', 'array')]),
            ('header', 'header_replace', ('operations', 0), [('collection', 'lifetime')], [
                ('op', None, 'type', 'operation', 'null'),
                ('collection', None, 'type', 'dict', 'null'),
                ('collection.id', '', 'nonempty', 'nonempty_string', 'string'),
                ('collection.kind', '', 'nonempty', 'nonempty_string', 'string'),
                ('collection.complete', False, 'literal', 'literal_true', 'boolean'),
                ('collection.lifetime', None, 'type', 'object', 'null'),
                ('collection.lifetime.kind', '', 'nonempty', 'nonempty_string', 'string'),
                ('collection.lifetime.id', '', 'nonempty', 'nonempty_string', 'string')]),
            ('header', 'header_end', ('operations', 0), [('lifetime',)], [
                ('op', None, 'type', 'operation', 'null'),
                ('lifetime', None, 'type', 'object', 'null'),
                ('lifetime.kind', '', 'nonempty', 'nonempty_string', 'string'),
                ('lifetime.id', '', 'nonempty', 'nonempty_string', 'string')]),
            ('base', 'base', ('operations', 0, 'pieces', 0), [('lifetime',)], [
                ('id', '', 'nonempty', 'nonempty_string', 'string'),
                ('kind', '', 'nonempty', 'nonempty_string', 'string'),
                ('lifetime', None, 'type', 'object', 'null'),
                ('lifetime.kind', '', 'nonempty', 'nonempty_string', 'string'),
                ('lifetime.id', '', 'nonempty', 'nonempty_string', 'string'),
                ('origin', '', 'nonempty', 'nonempty_string', 'string'),
                ('authority', '', 'nonempty', 'nonempty_string', 'string'),
                ('currency', 'future', 'literal', 'literal_current', 'string'),
                ('provenance', None, 'type', 'object', 'null'),
                ('value', None, 'type', 'object', 'null')]),
            ('replacement', 'replacement', ('operations', 0, 'pieces', 0), [(), ('relationships',)], [
                ('id', '', 'nonempty', 'nonempty_string', 'string'),
                ('relationships', None, 'type', 'object', 'null'),
                ('relationships.collection', 'wrong', 'relationship', 'replacement_collection', 'string')]),
        ]
        def reordered(value, mode, rng):
            if isinstance(value, list):
                return [reordered(item, mode, rng) for item in value]
            if not isinstance(value, dict):
                return value
            keys = list(value)
            if mode == 'reverse':
                keys.reverse()
            elif mode == 'shuffle':
                rng.shuffle(keys)
            return {key: reordered(value[key], mode, rng) for key in keys}

        def mapped(value, paths):
            for path in paths:
                if not path:
                    value = UserDict(value)
                    continue
                parent = value
                for key in path[:-1]:
                    parent = parent.get(key) if hasattr(parent, 'get') else None
                if hasattr(parent, 'get') and isinstance(parent.get(path[-1]), dict):
                    parent[path[-1]] = UserDict(parent[path[-1]])
            return value

        for stage, family, prefix, mapping_paths, fields in groups:
            original = seed(family)
            for i, (early, bad, code, token, kind) in enumerate(fields):
                for later, later_bad, *_ in fields[i + 1:]:
                    if later.startswith(early + '.'):
                        continue
                    value = copy.deepcopy(original)
                    for name, invalid in ((early, bad), (later, later_bad)):
                        keys = name.split('.'); parent = value
                        for key in keys[:-1]:
                            parent = parent[key]
                        parent[keys[-1]] = copy.deepcopy(invalid)
                    path = prefix + tuple(early.split('.'))
                    expected = {'path': list(path), 'pointer': '/' + '/'.join(map(str, path)),
                                'code': code, 'expected': token, 'actual_kind': kind}
                    kwargs = {'collection_id': 'c', 'previous_member_ids': set()} if stage == 'replacement' else {}
                    for mode in ('original', 'reverse', 'shuffle'):
                        for use_mapping in (False, True):
                            obj = reordered(value, mode, random.Random(20261104))
                            if use_mapping:
                                obj = mapped(obj, mapping_paths)
                            assert_result(self, self.result(stage, obj, **kwargs), expected,
                                          'KEY_ORDER:' + family + ':' + early + ':' + later)

        # Preflight has only one ordered mapping field: it orders list members,
        # not their fields. Keep valid dict content opaque before two bad members.
        for mode in ('original', 'reverse', 'shuffle'):
            operation = reordered({'op': 'ignored', 'pieces': [{'id': None, 'kind': False}, None, False]},
                                  mode, random.Random(20261104))
            assert_result(self, self.result('pieces', operation),
                          {'path': ['operations', 0, 'pieces', 1], 'pointer': '/operations/0/pieces/1',
                           'code': 'type', 'expected': 'dict', 'actual_kind': 'null'},
                          'KEY_ORDER:pieces:first_container')
            member = reordered({'id': 'p', 'relationships': {'extra': None, 'collection': 'wrong'}},
                               mode, random.Random(20261104))
            for use_mapping in (False, True):
                obj = mapped(copy.deepcopy(member), [(), ('relationships',)]) if use_mapping else member
                assert_result(self, self.result('replacement', obj, collection_id='c', previous_member_ids={'p'}),
                              {'path': ['operations', 0, 'pieces', 0, 'relationships', 'collection'],
                               'pointer': '/operations/0/pieces/0/relationships/collection',
                               'code': 'relationship', 'expected': 'replacement_collection', 'actual_kind': 'string'},
                              'KEY_ORDER:replacement:relationship_before_duplicate')

    def test_parallel_calls_have_no_shared_mutable_state(self):
        rows=vectors()[::5]
        def work(v):
            kw=copy.deepcopy(v['kwargs'])
            if 'previous_member_ids' in kw:kw['previous_member_ids']=set(kw['previous_member_ids'])
            return stable(self.result(v['stage'],copy.deepcopy(v['input']),**kw))
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            got=list(pool.map(work,rows*3))
        self.assertTrue(got==[v['expected'] for v in rows*3],'INDEPENDENT_CONCURRENT_CALLS')

    def test_hostile_getter_and_memory_errors_propagate(self):
        locations=[('envelope','envelope',''),('header','header_replace',''),
                   ('pieces','pieces',''),('base','base',''),('replacement','replacement',''),
                   ('header','header_replace','collection'),('header','header_replace','collection.lifetime'),
                   ('header','header_end','lifetime'),('base','base','lifetime'),
                   ('replacement','replacement','relationships')]
        for stage,seed_name,location in locations:
            for exception in (RuntimeError,MemoryError):
                sentinel=exception('getter sentinel')
                class Exploding(dict):
                    def get(self,*args):raise sentinel
                kw={'collection_id':'c','previous_member_ids':set()} if stage=='replacement' else {}
                obj=seed(seed_name)
                if location:
                    parts=location.split('.');parent=obj
                    for part in parts[:-1]:parent=parent[part]
                    parent[parts[-1]]=Exploding(parent[parts[-1]])
                else:obj=Exploding(obj)
                marker='NO_BROAD_CATCH:'+stage+':'+exception.__name__+':'+(location or '<root>')
                with self.assertRaises(exception,msg=marker) as caught:
                    self.result(stage,obj,**kw)
                self.assertIs(caught.exception,sentinel,marker+':identity')

    def test_context_domains_defaults_and_keyword_only_api(self):
        member={'id':'p','relationships':{'collection':'c'}}
        for prefix in (None, [], (), {}, 'p', True):
            with self.assertRaises(TypeError,msg='PREFIX_CONTAINER_GUARD'):
                self.result('replacement',member,collection_id='c',previous_member_ids=prefix)
        for identity in (None, 1, True, [], {}):
            with self.assertRaises(TypeError,msg='COLLECTION_ID_TYPE_GUARD'):
                self.result('replacement',member,collection_id=identity,previous_member_ids=set())
        with self.assertRaises(ValueError,msg='COLLECTION_ID_NONEMPTY_GUARD'):
            self.result('replacement',member,collection_id='',previous_member_ids=set())
        self.assertIsNone(self.result('replacement',member,collection_id=StrSubclass('c'),previous_member_ids=frozenset()))
        for stage in ('header','pieces','base','replacement'):
            from .support import NAMES
            with self.assertRaises(TypeError,msg='KEYWORD_ONLY_INDEX'):
                getattr(self.api,NAMES[stage])(None,2)
        for stage in ('base','replacement'):
            kwargs={'collection_id':'c','previous_member_ids':set()} if stage=='replacement' else {}
            result=self.result(stage,None,**kwargs)
            self.assertEqual(result.path,('operations',0,'pieces',0),'DEFAULT_INDICES_ZERO')

    def test_reentrant_calls_and_ignored_extension_identity(self):
        # Reentrancy is not concurrent input mutation. A conventional Mapping
        # read can perform a separate independent validation.
        seen=[];outer=self
        class Reentrant(dict):
            def get(self,key,default=None):
                if key=='type':
                    seen.append(stable(outer.result('header',None,index=9)))
                return super().get(key,default)
        value=Reentrant(seed('envelope'))
        self.assertIsNone(self.result('envelope',value),'REENTRANT_ENVELOPE')
        expected={'path':['operations',9],'pointer':'/operations/9','code':'type',
                  'expected':'dict','actual_kind':'null'}
        self.assertTrue(seen and all(value==expected for value in seen),'REENTRANT_RESULT')
        obj=seed('base');shared={'opaque':[1,2]};obj['value']=shared;obj['provenance']=shared
        keys=tuple(obj);ids=tuple(id(x) for x in obj.values())
        self.assertIsNone(self.result('base',obj),'ALIAS_ACCEPTED')
        self.assertEqual(tuple(obj),keys,'INPUT_KEY_ORDER')
        self.assertEqual(tuple(id(x) for x in obj.values()),ids,'INPUT_CHILD_IDENTITIES')
        self.assertIs(obj['value'],obj['provenance'],'INPUT_ALIAS_PRESERVED')

    def test_seeded_arbitrary_decoded_fields_against_independent_shadow(self):
        rng=random.Random(0x1103A57A)
        values=[None,False,True,0,1,-1,1.0,[],{},'', ' ', 'other', 'current', 'upsert',
                'replace','end_lifetime','transaction','blazon.semantic-pieces/draft-1',2**128,
                {'kind':'k','id':'l'},{'collection':'c'},[{},None],[{}]]
        families=[('envelope',seed('envelope'),['type','schema','source_run','transaction_id','sequence','operations']),
                  ('header',seed('header_replace'),['op','collection','pieces']),
                  ('header',seed('header_end'),['op','lifetime','pieces']),
                  ('pieces',seed('pieces'),['pieces','op','collection']),
                  ('base',seed('base'),['id','kind','lifetime','origin','authority','currency','provenance','value']),
                  ('replacement',seed('replacement'),['id','relationships','value','provenance'])]
        for number in range(800):
            stage,base,keys=rng.choice(families);obj=copy.deepcopy(base)
            for key in rng.sample(keys,rng.randint(1,len(keys))):
                if rng.randrange(4)==0:obj.pop(key,None)
                else:obj[key]=copy.deepcopy(rng.choice(values))
            kwargs={'index':rng.randrange(8)} if stage!='envelope' else {}
            if stage in ('base','replacement'):kwargs['member_index']=rng.randrange(8)
            if stage=='replacement':kwargs.update(collection_id='c',previous_member_ids=set(rng.choice([[],['p']])))
            expected=stable(call(shadow,stage,obj,**kwargs))
            assert_result(self,self.result(stage,obj,**kwargs),expected,'FUZZ_DECODED:'+str(number))

    def test_every_ordered_field_pair_masks_the_later_failure(self):
        groups=[
            ('envelope','envelope',(),[
                ('type','transaction'),('schema','draft1_schema'),('source_run','nonempty_string'),
                ('transaction_id','nonempty_string'),('sequence','positive_integer'),('operations','nonempty_list')]),
            ('header','header_replace',('operations',0),[
                ('op','operation'),('collection','dict'),('collection.id','nonempty_string'),
                ('collection.kind','nonempty_string'),('collection.complete','literal_true'),
                ('collection.lifetime','object'),('collection.lifetime.kind','nonempty_string'),
                ('collection.lifetime.id','nonempty_string')]),
            ('header','header_end',('operations',0),[
                ('op','operation'),('lifetime','object'),('lifetime.kind','nonempty_string'),('lifetime.id','nonempty_string')]),
            ('base','base',('operations',0,'pieces',0),[
                ('id','nonempty_string'),('kind','nonempty_string'),('lifetime','object'),
                ('lifetime.kind','nonempty_string'),('lifetime.id','nonempty_string'),
                ('origin','nonempty_string'),('authority','nonempty_string'),('currency','literal_current'),
                ('provenance','object'),('value','object')]),
            ('replacement','replacement',('operations',0,'pieces',0),[
                ('id','nonempty_string'),('relationships','object'),('relationships.collection','replacement_collection')]),
        ]
        for stage,seed_name,prefix,ordered in groups:
            for i,(early,token) in enumerate(ordered):
                for later,_ in ordered[i+1:]:
                    obj=seed(seed_name)
                    # Delete the descendant first when the earlier guard owns
                    # its container; its absence must then mask all descendants.
                    for path in (later,early):
                        parts=path.split('.');parent=obj
                        for key in parts[:-1]:parent=parent[key]
                        parent.pop(parts[-1],None)
                    kwargs={'collection_id':'c','previous_member_ids':{'p'}} if stage=='replacement' else {}
                    r=self.result(stage,obj,**kwargs)
                    expected_path=prefix+tuple(early.split('.'))
                    expected=dict(path=list(expected_path),pointer=''.join('/'+str(x) for x in expected_path),
                                  code='required',expected=token,actual_kind='missing')
                    assert_result(self,r,expected,'ORDER_PAIR:'+stage+':'+early+':'+later)

    def test_no_semantic_size_limits(self):
        tx=seed('envelope');tx['source_run']='x'*1_048_577
        self.assertIsNone(self.result('envelope',tx),'NO_STRING_BYTE_CAP')
        tx=seed('envelope')
        tx['operations']=[None]*100_001
        self.assertIsNone(self.result('envelope',tx),'NO_OPERATION_CAP')
        self.assertIsNone(self.result('pieces',{'pieces':[{}]*100_001}),'NO_MEMBER_CAP')
        p=seed('base');p['id']='p'*1_048_577
        self.assertIsNone(self.result('base',p),'NO_ID_CAP')

    def test_prefix_membership_does_not_rescan_all_prior_ids(self):
        for base in (set,frozenset):
            class Observed(base):
                scans=0
                def __iter__(self):
                    self.scans+=1
                    return super().__iter__()
            prefix=Observed('member-'+str(i) for i in range(2048))
            for identity,expected in [('new',None),('member-2047','duplicate')]:
                member={'id':identity,'relationships':{'collection':'c'}}
                result=self.result('replacement',member,collection_id='c',previous_member_ids=prefix)
                self.assertEqual(None if result is None else result.code,expected,'PREFIX_MEMBERSHIP_RESULT')
            self.assertEqual(prefix.scans,0,'PREFIX_NOT_RESCANNED:'+base.__name__)

    def test_prefix_copy_allocation_does_not_grow_with_prefix(self):
        prefix_allocation_probe(self.api)


def add_vectors(cls):
    for vector in vectors():
        def test(self, v=vector):
            run_vector(self,self.api,v)
        test.__doc__='Literal contract vector '+vector['id']
        setattr(cls,'test_vector__'+vector['id'],test)
    return cls
