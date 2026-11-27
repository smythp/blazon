"""Game-free compatibility inputs; no library or production constructors."""
from copy import deepcopy
from blazon.structure import EvidenceError, EvidenceStore


def expect_exception(case, expected, operation, marker):
    """Turn a *semantic* wrong exception into a named assertion, not a crash."""
    try:
        operation()
    except (EvidenceError, RecursionError, ValueError) as error:
        case.assertIs(type(error),expected,marker)
        return error
    case.fail(marker+': expected exception was not raised')


def expect_result(case, operation, marker):
    try:
        return operation()
    except (EvidenceError, RecursionError, ValueError) as error:
        case.fail(marker+': unexpected '+type(error).__name__)


def piece(identity='p', collection='c', lifetime='l', **extras):
    value=dict(id=identity,kind='text',lifetime={'kind':'dialogue','id':lifetime},
               origin='probe',authority='probe',currency='current',provenance={},value={},
               relationships={'collection':collection})
    value.update(extras)
    return value


def replacement(identity='c', members=None, lifetime='l', kind='dialogue', **extras):
    collection=dict(id=identity,kind=kind,complete=True,lifetime={'kind':'dialogue','id':lifetime})
    collection.update(extras)
    return dict(op='replace',collection=collection,
                pieces=[piece(collection=identity,lifetime=lifetime)] if members is None else members)


def transaction(run='old', operations=None, sequence=1, transaction_id=None, **extras):
    value=dict(type='transaction',schema='blazon.semantic-pieces/draft-1',source_run=run,
               transaction_id=transaction_id or run+'-'+str(sequence),sequence=sequence,
               operations=[replacement()] if operations is None else operations)
    value.update(extras)
    return value


def seeded():
    store=EvidenceStore()
    assert store.apply(transaction()).status=='applied'
    return store


def state(store):
    return {'runs':{key:{'sequence':v.last_sequence,'transaction_id':v.last_transaction_id,'usable':v.usable}
                    for key,v in sorted(store._runs.items())},
            'pieces':sorted(store._pieces),'collections':sorted(store._collections),
            'visible_pieces':sorted(key for key in store._pieces if store.piece(key) is not None),
            'piece_sequences':{key:v.sequence for key,v in sorted(store._pieces.items())},
            'collection_sequences':{key:v.sequence for key,v in sorted(store._collections.items())}}
