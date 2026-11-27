"""Transport-neutral assertions shared by the two invocation layouts."""
import copy
import json
import hashlib
import sys
import tracemalloc
from pathlib import Path

ASSETS = Path(__file__).resolve().parent
NAMES = {
    'envelope': 'validate_transaction_envelope',
    'header': 'validate_operation_header',
    'pieces': 'validate_operation_pieces',
    'base': 'validate_piece_base',
    'replacement': 'validate_replacement_member',
}


def vectors():
    raw=(ASSETS / 'vectors.json').read_bytes()
    inventory=json.loads((ASSETS/'vector_inventory.json').read_text())
    assert hashlib.sha256(raw).hexdigest()==inventory['sha256'], 'SETUP: vector corpus bytes changed; review inventory'
    rows = json.loads(raw)
    assert rows and len({r['id'] for r in rows}) == len(rows), 'SETUP: missing/duplicate vectors'
    assert [r['id'] for r in rows]==inventory['ids'], 'SETUP: missing/reordered vector evidence'
    return rows


def call(api, stage, value, **kwargs):
    try:
        return getattr(api, NAMES[stage])(value, **kwargs)
    except NotImplementedError as exc:
        if str(exc) != 'Phase 3 absent: '+NAMES[stage]:
            raise
        raise AssertionError('PRIMARY_ABSENT:' + NAMES[stage]) from exc


def stable(result):
    if result is None:
        return None
    try:
        return dict(path=list(result.path), pointer=result.pointer, code=result.code,
                    expected=result.expected, actual_kind=result.actual_kind)
    except NotImplementedError as exc:
        if str(exc) != 'Phase 3 absent: Violation.pointer':
            raise
        raise AssertionError('PRIMARY_ABSENT:Violation.pointer') from exc
    except AssertionError:
        raise
    except (ValueError, TypeError, OverflowError) as exc:
        raise AssertionError('DIAGNOSTIC_RENDER: ' + type(exc).__name__) from exc


def assert_result(case, result, expected, label):
    got = stable(result)
    # Boolean comparison prevents unittest from repr-ing an unbounded integer.
    case.assertTrue(got == expected, 'CONTRACT:' + label)
    if result is not None:
        case.assertIsInstance(result.path, tuple, 'PATH_IMMUTABLE:' + label)
        case.assertIsInstance(result.message, str, 'MESSAGE_TEXT:' + label)
        case.assertTrue(result.message, 'MESSAGE_NONEMPTY:' + label)


def run_vector(case, api, vector):
    value = copy.deepcopy(vector['input'])
    kwargs = copy.deepcopy(vector['kwargs'])
    if 'previous_member_ids' in kwargs:
        kwargs['previous_member_ids'] = set(kwargs['previous_member_ids'])
    result = call(api, vector['stage'], value, **kwargs)
    assert_result(case, result, vector['expected'], vector['id'])
    if result is not None:
        case.assertIsInstance(result,api.Violation,'VIOLATION_RETURN_TYPE:'+vector['id'])
    case.assertEqual(value, vector['input'], 'INPUT_UNCHANGED:' + vector['id'])


def compose(api, transaction):
    """Shape only. No admission/snapshot/receiver precedence is implied."""
    problem = call(api, 'envelope', transaction)
    if problem is not None:
        return problem
    for i, operation in enumerate(transaction['operations']):
        problem = call(api, 'header', operation, index=i)
        if problem is not None:
            return problem
        if operation['op'] == 'end_lifetime':
            continue
        problem = call(api, 'pieces', operation, index=i)
        if problem is not None:
            return problem
        prefix = set()
        for j, piece in enumerate(operation['pieces']):
            problem = call(api, 'base', piece, index=i, member_index=j)
            if problem is not None:
                return problem
            if operation['op'] == 'replace':
                problem = call(api, 'replacement', piece, index=i, member_index=j,
                               collection_id=operation['collection']['id'], previous_member_ids=prefix)
                if problem is not None:
                    return problem
                prefix.add(piece['id'])
    return None


def seed(name):
    return copy.deepcopy(next(r['input'] for r in vectors() if r['id'] == name + '__minimal_success'))


def prefix_allocation_probe(api):
    """Bounded CPython copy discriminator, not a throughput or public size cap.

    Prefixes and strings are built before tracing. Compare transient call peaks
    at 64 and 32768 IDs, relative to the input tables' own measured size growth.
    A copied table grows by hundreds of KiB; normal membership needs only fixed
    call/result bookkeeping. One eighth of table growth leaves generous room
    for that bookkeeping while detecting CPython's smaller copy-table layout.
    """
    assert sys.implementation.name=='cpython', 'SETUP: allocation probe requires CPython'
    assert not tracemalloc.is_tracing(), 'SETUP: allocation probe requires private tracing'
    class SetSubclass(set):pass
    class FrozenSubclass(frozenset):pass
    rows=[]
    for kind in (set,frozenset,SetSubclass,FrozenSubclass):
        small=kind('member-'+str(i) for i in range(64))
        large=kind('member-'+str(i) for i in range(32768))
        table_growth=sys.getsizeof(large)-sys.getsizeof(small)
        assert table_growth>0, 'SETUP: prefix table growth missing'
        for identity,outcome in [('new',None),('member-0','duplicate')]:
            member={'id':identity,'relationships':{'collection':'c'}}
            def invoke(prefix):
                result=call(api,'replacement',member,collection_id='c',previous_member_ids=prefix)
                assert (None if result is None else result.code)==outcome, 'PREFIX_MEMBERSHIP_RESULT'
            peaks=[]
            for prefix in (small,large):
                invoke(prefix)  # Warm lazy imports/code paths outside measurement.
                tracemalloc.start()
                try:
                    before=tracemalloc.get_traced_memory()[0]
                    tracemalloc.reset_peak()
                    invoke(prefix)
                    peaks.append(tracemalloc.get_traced_memory()[1]-before)
                finally:
                    tracemalloc.stop()
            growth=peaks[1]-peaks[0];limit=table_growth//8
            marker='PREFIX_COPY_ALLOCATION:'+kind.__name__+':'+identity
            assert growth<limit, marker+': growth='+str(growth)+' limit='+str(limit)
            rows.append({'prefix_type':kind.__name__,'member':identity,
                         'small_peak':peaks[0],'large_peak':peaks[1],
                         'table_growth':table_growth,'allocation_growth':growth,'discriminator_limit':limit})
    return rows
