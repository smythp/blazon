"""Independent, permanent reference predicate; no primary imports or tables.

Only this test module implements validation in Phase 2. Its acceptance is
checked against literal vectors before it serves as a generated-case oracle.
"""
from collections.abc import Mapping
from dataclasses import dataclass

SCHEMA = "blazon.semantic-pieces/draft-1"
PROFILE = "draft-1-receiver-shape/v1"
_ABSENT = object()


def decimal(n):
    # Deliberately different from the proposed base-10**9 production algorithm.
    if not n:
        return "0"
    digits = []
    while n:
        n, remainder = divmod(n, 10)
        digits.append("0123456789"[remainder])
    return "".join(reversed(digits))


@dataclass(frozen=True, slots=True, repr=False)
class Violation:
    path: tuple
    code: str
    expected: str
    actual_kind: str
    message: str

    @property
    def pointer(self):
        return "".join("/" + (decimal(p) if isinstance(p, int) else
                              p.replace("~", "~0").replace("/", "~1"))
                       for p in self.path)

    def __repr__(self):
        return "ShadowViolation(" + self.pointer + ", " + self.code + ")"

    __str__ = __repr__


def kind(value):
    if value is _ABSENT:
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


def failure(path, code, expected, value):
    return Violation(tuple(path), code, expected, kind(value),
                     "Expected " + expected + " (" + code + ")")


def check(value, path, rule):
    if value is _ABSENT:
        return failure(path, "required", rule, value)
    if rule in ("literal_true", "literal_current"):
        ok = value is True if rule == "literal_true" else value == "current"
        return None if ok else failure(path, "literal", rule, value)
    if rule in ("object", "dict"):
        expected_type = Mapping if rule == "object" else dict
        return None if isinstance(value, expected_type) else failure(path, "type", rule, value)
    if rule == "positive_integer":
        if not isinstance(value, int) or isinstance(value, bool):
            return failure(path, "type", rule, value)
        return None if value >= 1 else failure(path, "minimum", rule, value)
    if rule == "nonempty_list":
        if not isinstance(value, list):
            return failure(path, "type", rule, value)
        return None if value else failure(path, "nonempty", rule, value)
    if not isinstance(value, str):
        return failure(path, "type", rule, value)
    if rule == "nonempty_string":
        return None if value else failure(path, "nonempty", rule, value)
    accepted, code = {
        "transaction": (("transaction",), "unsupported_type"),
        "draft1_schema": ((SCHEMA,), "unsupported_schema"),
        "operation": (("upsert", "replace", "end_lifetime"), "unsupported_operation"),
    }[rule]
    return None if value in accepted else failure(path, code, rule, value)


def fields(obj, path, checks):
    for key, rule in checks:
        problem = check(obj.get(key, _ABSENT), path + (key,), rule)
        if problem is not None:
            return problem
    return None


def lifetime(obj, path):
    problem = check(obj, path, "object")
    return problem if problem is not None else fields(
        obj, path, (("kind", "nonempty_string"), ("id", "nonempty_string")))


def index_argument(value):
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("index must be an integer other than bool")
    if value < 0:
        raise ValueError("index must be nonnegative")


def validate_transaction_envelope(message):
    problem = check(message, (), "object")
    if problem is not None:
        return problem
    return fields(message, (), (("type", "transaction"), ("schema", "draft1_schema"),
                  ("source_run", "nonempty_string"), ("transaction_id", "nonempty_string"),
                  ("sequence", "positive_integer"), ("operations", "nonempty_list")))


def validate_operation_header(operation, *, index=0):
    index_argument(index)
    path = ("operations", index)
    problem = check(operation, path, "dict")
    if problem is not None:
        return problem
    problem = fields(operation, path, (("op", "operation"),))
    if problem is not None:
        return problem
    name = operation.get("op")
    if name == "upsert":
        return None
    if name == "end_lifetime":
        return lifetime(operation.get("lifetime", _ABSENT), path + ("lifetime",))
    collection = operation.get("collection", _ABSENT)
    path += ("collection",)
    problem = check(collection, path, "dict")
    if problem is not None:
        return problem
    problem = fields(collection, path, (("id", "nonempty_string"),
                     ("kind", "nonempty_string"), ("complete", "literal_true")))
    return problem if problem is not None else lifetime(
        collection.get("lifetime", _ABSENT), path + ("lifetime",))


def validate_operation_pieces(operation, *, index=0):
    index_argument(index)
    path = ("operations", index)
    problem = check(operation, path, "dict")
    if problem is not None:
        return problem
    pieces = operation.get("pieces", _ABSENT)
    path += ("pieces",)
    problem = check(pieces, path, "nonempty_list")
    if problem is not None:
        return problem
    for i, piece in enumerate(pieces):
        problem = check(piece, path + (i,), "dict")
        if problem is not None:
            return problem
    return None


def validate_piece_base(piece, *, index=0, member_index=0):
    index_argument(index)
    index_argument(member_index)
    path = ("operations", index, "pieces", member_index)
    problem = check(piece, path, "dict")
    if problem is not None:
        return problem
    problem = fields(piece, path, (("id", "nonempty_string"), ("kind", "nonempty_string")))
    if problem is not None:
        return problem
    problem = lifetime(piece.get("lifetime", _ABSENT), path + ("lifetime",))
    return problem if problem is not None else fields(piece, path, (
        ("origin", "nonempty_string"), ("authority", "nonempty_string"),
        ("currency", "literal_current"), ("provenance", "object"), ("value", "object")))


def validate_replacement_member(member, *, collection_id, previous_member_ids,
                                index=0, member_index=0):
    index_argument(index)
    index_argument(member_index)
    if not isinstance(collection_id, str):
        raise TypeError("collection_id must be str")
    if not collection_id:
        raise ValueError("collection_id must be nonempty")
    if not isinstance(previous_member_ids, (set, frozenset)):
        raise TypeError("previous_member_ids must be set/frozenset")
    path = ("operations", index, "pieces", member_index)
    problem = check(member, path, "object")
    if problem is not None:
        return problem
    problem = fields(member, path, (("id", "nonempty_string"),))
    if problem is not None:
        return problem
    relationship = member.get("relationships", _ABSENT)
    rpath = path + ("relationships",)
    problem = check(relationship, rpath, "object")
    if problem is not None:
        return problem
    link = relationship.get("collection", _ABSENT)
    if link is _ABSENT:
        return failure(rpath + ("collection",), "required", "replacement_collection", link)
    if link != collection_id:
        return failure(rpath + ("collection",), "relationship", "replacement_collection", link)
    identity = member.get("id")
    if identity in previous_member_ids:
        return failure(path + ("id",), "duplicate", "unique_replacement_id", identity)
    return None
