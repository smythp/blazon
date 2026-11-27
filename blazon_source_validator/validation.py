"""Pure staged validation of the draft-1 receiver transaction shape."""
from collections.abc import Mapping
from types import MappingProxyType

from .errors import Violation, _pointer
from .protocol import SCHEMA, _ALLOWED_OPERATIONS, _SHAPE_RULES


_MISSING = object()
_RULES = MappingProxyType({rule.rule_id: rule for rule in _SHAPE_RULES})


def _actual_kind(value: object) -> str:
    if value is _MISSING:
        return "missing"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, Mapping):
        return "object"
    return "other"


def _violation(path: tuple[str | int, ...], code: str, expected: str,
               value: object) -> Violation:
    actual_kind = _actual_kind(value)
    location = _pointer(path) or "<root>"
    message = f"{location}: {code}; expected {expected}, got {actual_kind}"
    return Violation(path, code, expected, actual_kind, message)


def _check(value: object, path: tuple[str | int, ...], rule_id: str,
           *, relationship: str | None = None) -> Violation | None:
    expected = _RULES[rule_id].expected
    if value is _MISSING:
        return _violation(path, "required", expected, value)
    if expected == "object":
        return None if isinstance(value, Mapping) else _violation(path, "type", expected, value)
    if expected == "dict":
        return None if isinstance(value, dict) else _violation(path, "type", expected, value)
    if expected == "nonempty_list":
        if not isinstance(value, list):
            return _violation(path, "type", expected, value)
        return None if value else _violation(path, "nonempty", expected, value)
    if expected == "nonempty_string":
        if not isinstance(value, str):
            return _violation(path, "type", expected, value)
        return None if value else _violation(path, "nonempty", expected, value)
    if expected == "positive_integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return _violation(path, "type", expected, value)
        return None if value >= 1 else _violation(path, "minimum", expected, value)
    if expected == "transaction":
        if not isinstance(value, str):
            return _violation(path, "type", expected, value)
        return None if value == "transaction" else _violation(path, "unsupported_type", expected, value)
    if expected == "draft1_schema":
        if not isinstance(value, str):
            return _violation(path, "type", expected, value)
        return None if value == SCHEMA else _violation(path, "unsupported_schema", expected, value)
    if expected == "operation":
        if not isinstance(value, str):
            return _violation(path, "type", expected, value)
        return None if value in _ALLOWED_OPERATIONS else _violation(path, "unsupported_operation", expected, value)
    if expected == "literal_true":
        return None if value is True else _violation(path, "literal", expected, value)
    if expected == "literal_current":
        return None if value == "current" else _violation(path, "literal", expected, value)
    if expected == "replacement_collection":
        return None if value == relationship else _violation(path, "relationship", expected, value)
    raise RuntimeError("unknown receiver-shape predicate: " + expected)


def _field(mapping: Mapping, key: str, path: tuple[str | int, ...],
           rule_id: str, *, relationship: str | None = None) -> Violation | None:
    return _check(mapping.get(key, _MISSING), path + (key,), rule_id,
                  relationship=relationship)


def _index(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(name + " must be a nonnegative integer")
    if value < 0:
        raise ValueError(name + " must be nonnegative")
    return value


def validate_transaction_envelope(message: object) -> Violation | None:
    problem = _check(message, (), "envelope.root")
    if problem is not None:
        return problem
    if not isinstance(message, Mapping):
        return None
    for key, rule_id in (
        ("type", "envelope.type"),
        ("schema", "envelope.schema"),
        ("source_run", "envelope.source_run"),
        ("transaction_id", "envelope.transaction_id"),
        ("sequence", "envelope.sequence"),
        ("operations", "envelope.operations"),
    ):
        problem = _field(message, key, (), rule_id)
        if problem is not None:
            return problem
    return None


def validate_operation_header(operation: object, *, index: int = 0) -> Violation | None:
    index = _index(index, "index")
    path = ("operations", index)
    problem = _check(operation, path, "header.root")
    if problem is not None:
        return problem
    if not isinstance(operation, dict):
        return None
    problem = _field(operation, "op", path, "header.op")
    if problem is not None:
        return problem
    op = operation.get("op", _MISSING)
    if op == "upsert":
        return None
    if op == "replace":
        problem = _field(operation, "collection", path, "header.collection")
        if problem is not None:
            return problem
        collection = operation.get("collection", _MISSING)
        if not isinstance(collection, dict):
            return None
        for key, rule_id in (
            ("id", "header.collection.id"),
            ("kind", "header.collection.kind"),
            ("complete", "header.collection.complete"),
        ):
            problem = _field(collection, key, path + ("collection",), rule_id)
            if problem is not None:
                return problem
        problem = _field(collection, "lifetime", path + ("collection",),
                         "header.collection.lifetime")
        if problem is not None:
            return problem
        lifetime = collection.get("lifetime", _MISSING)
        if not isinstance(lifetime, Mapping):
            return None
        for key, rule_id in (
            ("kind", "header.collection.lifetime.kind"),
            ("id", "header.collection.lifetime.id"),
        ):
            problem = _field(lifetime, key, path + ("collection", "lifetime"), rule_id)
            if problem is not None:
                return problem
        return None
    if op == "end_lifetime":
        problem = _field(operation, "lifetime", path, "header.lifetime")
        if problem is not None:
            return problem
        lifetime = operation.get("lifetime", _MISSING)
        if not isinstance(lifetime, Mapping):
            return None
        for key, rule_id in (
            ("kind", "header.lifetime.kind"),
            ("id", "header.lifetime.id"),
        ):
            problem = _field(lifetime, key, path + ("lifetime",), rule_id)
            if problem is not None:
                return problem
    return None


def validate_operation_pieces(operation: object, *, index: int = 0) -> Violation | None:
    index = _index(index, "index")
    path = ("operations", index)
    problem = _check(operation, path, "pieces.root")
    if problem is not None:
        return problem
    if not isinstance(operation, dict):
        return None
    problem = _field(operation, "pieces", path, "pieces.pieces")
    if problem is not None:
        return problem
    pieces = operation.get("pieces", _MISSING)
    if not isinstance(pieces, list) or not pieces:
        return None
    for member_index, piece in enumerate(pieces):
        problem = _check(piece, path + ("pieces", member_index), "pieces.pieces.*")
        if problem is not None:
            return problem
    return None


def validate_piece_base(piece: object, *, index: int = 0,
                        member_index: int = 0) -> Violation | None:
    index = _index(index, "index")
    member_index = _index(member_index, "member_index")
    path = ("operations", index, "pieces", member_index)
    problem = _check(piece, path, "base.root")
    if problem is not None:
        return problem
    if not isinstance(piece, dict):
        return None
    for key, rule_id in (("id", "base.id"), ("kind", "base.kind")):
        problem = _field(piece, key, path, rule_id)
        if problem is not None:
            return problem
    problem = _field(piece, "lifetime", path, "base.lifetime")
    if problem is not None:
        return problem
    lifetime = piece.get("lifetime", _MISSING)
    if not isinstance(lifetime, Mapping):
        return None
    for key, rule_id in (
        ("kind", "base.lifetime.kind"),
        ("id", "base.lifetime.id"),
    ):
        problem = _field(lifetime, key, path + ("lifetime",), rule_id)
        if problem is not None:
            return problem
    for key, rule_id in (
        ("origin", "base.origin"),
        ("authority", "base.authority"),
        ("currency", "base.currency"),
        ("provenance", "base.provenance"),
        ("value", "base.value"),
    ):
        problem = _field(piece, key, path, rule_id)
        if problem is not None:
            return problem
    return None


def validate_replacement_member(
    member: object,
    *,
    collection_id: str,
    previous_member_ids: set[str] | frozenset[str],
    index: int = 0,
    member_index: int = 0,
) -> Violation | None:
    index = _index(index, "index")
    member_index = _index(member_index, "member_index")
    if not isinstance(collection_id, str):
        raise TypeError("collection_id must be a nonempty string")
    if not collection_id:
        raise ValueError("collection_id must be nonempty")
    if not isinstance(previous_member_ids, (set, frozenset)):
        raise TypeError("previous_member_ids must be a set or frozenset")
    path = ("operations", index, "pieces", member_index)
    problem = _check(member, path, "replacement.root")
    if problem is not None:
        return problem
    if not isinstance(member, Mapping):
        return None
    problem = _field(member, "id", path, "replacement.id")
    if problem is not None:
        return problem
    identity = member.get("id", _MISSING)
    if not isinstance(identity, str) or not identity:
        return None
    problem = _field(member, "relationships", path, "replacement.relationships")
    if problem is not None:
        return problem
    relationships = member.get("relationships", _MISSING)
    if not isinstance(relationships, Mapping):
        return None
    problem = _field(
        relationships,
        "collection",
        path + ("relationships",),
        "replacement.relationships.collection",
        relationship=collection_id,
    )
    if problem is not None:
        return problem
    expected = _RULES["replacement.duplicate"].expected
    if identity in previous_member_ids:
        return _violation(path + ("id",), "duplicate", expected, identity)
    return None
