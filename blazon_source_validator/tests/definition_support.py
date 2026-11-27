"""Test-side projection of implementation-owned data, not a public API.

Phase 3 may change these private bindings and record projection. Literal ordered
semantics and immutable storage remain mandatory. This is not a schema evaluator
and is never imported by the shadow.
"""
from dataclasses import fields, is_dataclass
from types import MappingProxyType


def immutable(value):
    if isinstance(value, (str, int, bool, type(None))):
        return True
    if isinstance(value, (tuple, frozenset)):
        return all(immutable(item) for item in value)
    if isinstance(value, MappingProxyType):
        return all(immutable(k) and immutable(v) for k,v in value.items())
    if is_dataclass(value) and not isinstance(value,type):
        return value.__dataclass_params__.frozen and all(immutable(getattr(value,f.name)) for f in fields(value))
    return False


def definitions(protocol):
    operations=getattr(protocol,'_ALLOWED_OPERATIONS',None)
    rules=getattr(protocol,'_SHAPE_RULES',None)
    for name,value in [('operations',operations),('rules',rules)]:
        if value is NotImplemented:
            raise AssertionError('PRIMARY_ABSENT:protocol.'+name)
    assert operations and immutable(operations), 'IMMUTABLE_ALLOWED_OPERATIONS'
    assert set(operations)=={'upsert','replace','end_lifetime'}, 'ALLOWED_OPERATION_VALUES'
    assert rules, 'NONEMPTY_DEFINITIONS'
    assert immutable(rules), 'DEEP_IMMUTABLE_DEFINITIONS'
    assert isinstance(rules,tuple), 'ORDERED_DEFINITIONS'
    rows=[]
    for record in rules:
        if is_dataclass(record):
            row=(record.rule_id,record.stage,record.path,record.expected)
        elif isinstance(record,MappingProxyType):
            row=tuple(record[k] for k in ('rule_id','stage','path','expected'))
        else:
            assert isinstance(record,tuple) and len(record)==4, 'DEFINITION_PROJECTION'
            row=record
        rows.append((row[0],row[1],tuple(row[2]),row[3]))
    return tuple(rows)
