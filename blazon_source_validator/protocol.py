"""Immutable draft-1 receiver-shape definitions."""
from dataclasses import dataclass


SCHEMA = "blazon.semantic-pieces/draft-1"
PROFILE = "draft-1-receiver-shape/v1"


@dataclass(frozen=True, slots=True)
class _Rule:
    rule_id: str
    stage: str
    path: tuple[str, ...]
    expected: str


_ALLOWED_OPERATIONS = frozenset(("upsert", "replace", "end_lifetime"))

_SHAPE_RULES = (
    _Rule("envelope.root", "envelope", (), "object"),
    _Rule("envelope.type", "envelope", ("type",), "transaction"),
    _Rule("envelope.schema", "envelope", ("schema",), "draft1_schema"),
    _Rule("envelope.source_run", "envelope", ("source_run",), "nonempty_string"),
    _Rule("envelope.transaction_id", "envelope", ("transaction_id",), "nonempty_string"),
    _Rule("envelope.sequence", "envelope", ("sequence",), "positive_integer"),
    _Rule("envelope.operations", "envelope", ("operations",), "nonempty_list"),
    _Rule("header.root", "header", (), "dict"),
    _Rule("header.op", "header", ("op",), "operation"),
    _Rule("header.collection", "header", ("collection",), "dict"),
    _Rule("header.collection.id", "header", ("collection", "id"), "nonempty_string"),
    _Rule("header.collection.kind", "header", ("collection", "kind"), "nonempty_string"),
    _Rule("header.collection.complete", "header", ("collection", "complete"), "literal_true"),
    _Rule("header.collection.lifetime", "header", ("collection", "lifetime"), "object"),
    _Rule("header.collection.lifetime.kind", "header", ("collection", "lifetime", "kind"), "nonempty_string"),
    _Rule("header.collection.lifetime.id", "header", ("collection", "lifetime", "id"), "nonempty_string"),
    _Rule("header.lifetime", "header", ("lifetime",), "object"),
    _Rule("header.lifetime.kind", "header", ("lifetime", "kind"), "nonempty_string"),
    _Rule("header.lifetime.id", "header", ("lifetime", "id"), "nonempty_string"),
    _Rule("pieces.root", "pieces", (), "dict"),
    _Rule("pieces.pieces", "pieces", ("pieces",), "nonempty_list"),
    _Rule("pieces.pieces.*", "pieces", ("pieces", "*"), "dict"),
    _Rule("base.root", "base", (), "dict"),
    _Rule("base.id", "base", ("id",), "nonempty_string"),
    _Rule("base.kind", "base", ("kind",), "nonempty_string"),
    _Rule("base.lifetime", "base", ("lifetime",), "object"),
    _Rule("base.lifetime.kind", "base", ("lifetime", "kind"), "nonempty_string"),
    _Rule("base.lifetime.id", "base", ("lifetime", "id"), "nonempty_string"),
    _Rule("base.origin", "base", ("origin",), "nonempty_string"),
    _Rule("base.authority", "base", ("authority",), "nonempty_string"),
    _Rule("base.currency", "base", ("currency",), "literal_current"),
    _Rule("base.provenance", "base", ("provenance",), "object"),
    _Rule("base.value", "base", ("value",), "object"),
    _Rule("replacement.root", "replacement", (), "object"),
    _Rule("replacement.id", "replacement", ("id",), "nonempty_string"),
    _Rule("replacement.relationships", "replacement", ("relationships",), "object"),
    _Rule("replacement.relationships.collection", "replacement", ("relationships", "collection"), "replacement_collection"),
    _Rule("replacement.duplicate", "replacement", ("id",), "unique_replacement_id"),
)
