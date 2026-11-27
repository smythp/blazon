"""Load the disposable Phase 1 Structure and Voice binding."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .protocol import DELIVERY_ACTIONS
from .template import Hole, Template, TemplateSyntaxError, parse_template


class MapLoadError(ValueError):
    pass


@dataclass(frozen=True)
class FieldDeclaration:
    key: str
    value_type: str
    source_label: bool
    supplied_label: str | None
    provenance: Mapping[str, Any]


@dataclass(frozen=True)
class StructureBinding:
    id: str
    collection_kind: str
    fields: tuple[FieldDeclaration, ...]
    provenance: Mapping[str, Any]
    focus_required: bool = True
    subject_kind: str = "character"

    @property
    def declared_paths(self) -> frozenset[str]:
        result = {
            "collection.id",
            "collection.lifetime",
            "subject.id",
            "subject.name",
        }
        if self.focus_required:
            result.update({"focus.key", "focus.kind"})
        for field in self.fields:
            prefix = f"fields.{field.key}"
            result.update(
                {
                    f"{prefix}.id",
                    f"{prefix}.label",
                    f"{prefix}.value.display",
                    f"{prefix}.value.type",
                }
            )
            if field.value_type == "integer":
                result.add(f"{prefix}.value.integer")
            elif field.value_type == "enum":
                result.add(f"{prefix}.value.code")
            elif field.value_type == "text":
                result.add(f"{prefix}.value.text")
        return frozenset(result)


@dataclass(frozen=True)
class AutomaticFollowup:
    map_id: str
    delivery: str


@dataclass(frozen=True)
class VoiceVariant:
    """One typed alternate render, guarded by an integer equality test.

    The guard compares a declared integer dependency against a literal, so a
    map can voice a singleton choice without positional noise ("OK" instead of
    "Option 1 of 1: OK") through data the Voice already declares - no English
    special-casing in the Source and no separate collection kind.
    """

    id: str
    when_path: str
    when_equals: int
    render: Template


@dataclass(frozen=True)
class VoiceRule:
    id: str
    command: str
    render: Template
    semantic_key: Template
    delivery: str
    category: str
    dependencies: frozenset[str]
    bounded_iterations: Mapping[str, int]
    provenance: Mapping[str, Any]
    trigger: str = "command"
    retain_occurrence: bool = False
    automatic_followup: AutomaticFollowup | None = None
    variants: tuple[VoiceVariant, ...] = ()


@dataclass(frozen=True)
class BlazonMap:
    schema: str
    id: str
    version: str
    structure: StructureBinding
    voice: VoiceRule

    @property
    def identity(self) -> str:
        return f"{self.id}@{self.version}"


def discover_maps(root: str | Path) -> tuple[BlazonMap, ...]:
    """Load every map under root/<game>/<screen>.json.

    The directory is the registry: dropping a map file into a game
    subdirectory lodges it. A JSON file directly at the root is an error
    because it is not nested under a game.
    """
    maps_root = Path(root)
    if not maps_root.is_dir():
        raise MapLoadError(f"maps root {maps_root} is not a directory")
    loose = sorted(path.name for path in maps_root.glob("*.json"))
    if loose:
        raise MapLoadError(
            f"{maps_root}: maps must be nested under a game directory, "
            f"found loose files {loose!r}"
        )
    loaded: list[BlazonMap] = []
    identities: dict[str, Path] = {}
    collection_kinds: dict[str, Path] = {}
    for path in sorted(maps_root.glob("*/*.json")):
        lodged = load_map(path)
        previous = identities.get(lodged.identity)
        if previous is not None:
            raise MapLoadError(
                f"{path}: map identity {lodged.identity!r} is already lodged "
                f"by {previous}"
            )
        identities[lodged.identity] = path
        kind = lodged.structure.collection_kind
        previous = collection_kinds.get(kind)
        if previous is not None:
            raise MapLoadError(
                f"{path}: collection kind {kind!r} is already claimed by "
                f"{previous}; dispatch would be ambiguous"
            )
        collection_kinds[kind] = path
        loaded.append(lodged)
    if not loaded:
        raise MapLoadError(f"no maps are lodged under {maps_root}")
    return tuple(sorted(loaded, key=lambda item: item.identity))


def load_map(path: str | Path) -> BlazonMap:
    map_path = Path(path)
    try:
        with map_path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as error:
        raise MapLoadError(
            f"{map_path}: invalid JSON at line {error.lineno}, column {error.colno}: "
            f"{error.msg}"
        ) from error
    except OSError as error:
        raise MapLoadError(f"cannot read map {map_path}: {error}") from error
    return load_map_data(data, str(map_path))


def load_map_data(data: Any, source: str = "<map>") -> BlazonMap:
    root = _mapping(data, source, "map")
    schema = _string(root.get("schema"), source, "schema")
    if schema != "blazon.phase1-map/draft-1":
        raise MapLoadError(f"{source}: unsupported map schema {schema!r}")
    structure = _load_structure(root.get("structure"), source)
    voice = _load_voice(root.get("voice"), structure, source)
    return BlazonMap(
        schema=schema,
        id=_string(root.get("id"), source, "id"),
        version=_string(root.get("version"), source, "version"),
        structure=structure,
        voice=voice,
    )


def _load_structure(value: Any, source: str) -> StructureBinding:
    raw = _mapping(value, source, "structure")
    fields: list[FieldDeclaration] = []
    seen: set[str] = set()
    for index, item in enumerate(_list(raw.get("fields"), source, "structure.fields")):
        location = f"structure.fields[{index}]"
        field = _mapping(item, source, location)
        key = _string(field.get("key"), source, f"{location}.key")
        if key in seen:
            raise MapLoadError(f"{source}: duplicate structure field {key!r}")
        seen.add(key)
        value_type = _string(
            field.get("value_type"), source, f"{location}.value_type"
        )
        if value_type not in {"integer", "enum", "text"}:
            raise MapLoadError(
                f"{source}: {location}.value_type must be 'integer', 'enum', "
                f"or 'text'"
            )
        source_label = field.get("source_label")
        if not isinstance(source_label, bool):
            raise MapLoadError(f"{source}: {location}.source_label must be boolean")
        supplied_label = field.get("supplied_label")
        if supplied_label is not None:
            supplied_label = _string(
                supplied_label, source, f"{location}.supplied_label"
            )
        if source_label == (supplied_label is not None):
            raise MapLoadError(
                f"{source}: {location} must choose exactly one label origin"
            )
        fields.append(
            FieldDeclaration(
                key=key,
                value_type=value_type,
                source_label=source_label,
                supplied_label=supplied_label,
                provenance=_provenance(field.get("provenance"), source, location),
            )
        )
    focus_required = raw.get("focus_required", True)
    if not isinstance(focus_required, bool):
        raise MapLoadError(f"{source}: structure.focus_required must be boolean")
    subject_kind = _string(
        raw.get("subject_kind", "character"), source, "structure.subject_kind"
    )
    return StructureBinding(
        id=_string(raw.get("id"), source, "structure.id"),
        collection_kind=_string(
            raw.get("collection_kind"), source, "structure.collection_kind"
        ),
        fields=tuple(fields),
        provenance=_provenance(raw.get("provenance"), source, "structure"),
        focus_required=focus_required,
        subject_kind=subject_kind,
    )


def _load_voice(
    value: Any, structure: StructureBinding, source: str
) -> VoiceRule:
    raw = _mapping(value, source, "voice")
    dependencies = frozenset(
        _string(item, source, "voice.dependencies[]")
        for item in _list(raw.get("dependencies"), source, "voice.dependencies")
    )
    undeclared = dependencies - structure.declared_paths
    if undeclared:
        raise MapLoadError(
            f"{source}: Voice manifest uses undeclared Structure paths "
            f"{sorted(undeclared)!r}"
        )
    render = _template(raw.get("render"), source, "voice.render")
    semantic_key = _template(
        raw.get("semantic_key"), source, "voice.semantic_key"
    )
    referenced = _template_paths(render) | _template_paths(semantic_key)
    variants: list[VoiceVariant] = []
    raw_variants = raw.get("variants", [])
    seen_variants: set[str] = set()
    for index, item in enumerate(_list(raw_variants, source, "voice.variants")):
        location = f"voice.variants[{index}]"
        variant = _mapping(item, source, location)
        variant_id = _string(variant.get("id"), source, f"{location}.id")
        if variant_id in seen_variants:
            raise MapLoadError(
                f"{source}: duplicate Voice variant id {variant_id!r}"
            )
        seen_variants.add(variant_id)
        when = _mapping(variant.get("when"), source, f"{location}.when")
        when_path = _string(when.get("path"), source, f"{location}.when.path")
        if when_path not in dependencies:
            raise MapLoadError(
                f"{source}: {location}.when.path {when_path!r} is outside the "
                f"dependency manifest"
            )
        if not when_path.endswith(".value.integer"):
            raise MapLoadError(
                f"{source}: {location}.when.path {when_path!r} must name a "
                f"typed integer value (ending in .value.integer)"
            )
        when_equals = when.get("equals")
        if not isinstance(when_equals, int) or isinstance(when_equals, bool):
            raise MapLoadError(
                f"{source}: {location}.when.equals must be an integer"
            )
        variant_render = _template(
            variant.get("render"), source, f"{location}.render"
        )
        referenced |= _template_paths(variant_render)
        variants.append(
            VoiceVariant(
                id=variant_id,
                when_path=when_path,
                when_equals=when_equals,
                render=variant_render,
            )
        )
    outside_manifest = referenced - dependencies
    if outside_manifest:
        raise MapLoadError(
            f"{source}: Voice templates access paths outside their dependency manifest "
            f"{sorted(outside_manifest)!r}"
        )
    iterations_raw = _mapping(
        raw.get("bounded_iterations"), source, "voice.bounded_iterations"
    )
    iterations: dict[str, int] = {}
    for path, bound in iterations_raw.items():
        if not isinstance(path, str) or not path:
            raise MapLoadError(f"{source}: iteration path must be a nonempty string")
        if not isinstance(bound, int) or isinstance(bound, bool) or bound < 1:
            raise MapLoadError(
                f"{source}: iteration bound for {path!r} must be a positive integer"
            )
        iterations[path] = bound
    delivery = _string(raw.get("delivery"), source, "voice.delivery")
    if delivery not in DELIVERY_ACTIONS:
        raise MapLoadError(f"{source}: unsupported delivery action {delivery!r}")
    trigger = _string(raw.get("trigger", "command"), source, "voice.trigger")
    if trigger not in {"command", "automatic"}:
        raise MapLoadError(
            f"{source}: voice.trigger must be 'command' or 'automatic'"
        )
    retain_occurrence = raw.get("retain_occurrence", False)
    if not isinstance(retain_occurrence, bool):
        raise MapLoadError(
            f"{source}: voice.retain_occurrence must be boolean"
        )
    if retain_occurrence and trigger != "automatic":
        raise MapLoadError(
            f"{source}: voice.retain_occurrence requires an automatic trigger"
        )
    automatic_followup = raw.get("automatic_followup")
    if automatic_followup is not None:
        raw_followup = _mapping(
            automatic_followup, source, "voice.automatic_followup"
        )
        followup_delivery = _string(
            raw_followup.get("delivery"),
            source,
            "voice.automatic_followup.delivery",
        )
        if (
            followup_delivery not in DELIVERY_ACTIONS
            or not followup_delivery.startswith("queue")
        ):
            raise MapLoadError(
                f"{source}: voice.automatic_followup.delivery must be queued"
            )
        automatic_followup = AutomaticFollowup(
            map_id=_string(
                raw_followup.get("map"),
                source,
                "voice.automatic_followup.map",
            ),
            delivery=followup_delivery,
        )
        if trigger != "automatic":
            raise MapLoadError(
                f"{source}: voice.automatic_followup requires an automatic trigger"
            )
    return VoiceRule(
        id=_string(raw.get("id"), source, "voice.id"),
        command=_string(raw.get("command"), source, "voice.command"),
        render=render,
        semantic_key=semantic_key,
        delivery=delivery,
        category=_string(raw.get("category"), source, "voice.category"),
        dependencies=dependencies,
        bounded_iterations=iterations,
        provenance=_provenance(raw.get("provenance"), source, "voice"),
        trigger=trigger,
        retain_occurrence=retain_occurrence,
        automatic_followup=automatic_followup,
        variants=tuple(variants),
    )


def _template(value: Any, source: str, location: str) -> Template:
    text = _string(value, source, location)
    try:
        return parse_template(text)
    except TemplateSyntaxError as error:
        raise MapLoadError(f"{source}: {location}: {error}") from error


def _template_paths(template: Template) -> frozenset[str]:
    return frozenset(node.path for node in template.nodes if isinstance(node, Hole))


def _provenance(value: Any, source: str, location: str) -> Mapping[str, Any]:
    result = _mapping(value, source, f"{location}.provenance")
    for key in ("author", "basis", "context", "confirmations"):
        if key not in result:
            raise MapLoadError(f"{source}: {location}.provenance is missing {key!r}")
    if not isinstance(result["confirmations"], list):
        raise MapLoadError(
            f"{source}: {location}.provenance.confirmations must be an array"
        )
    return result


def _mapping(value: Any, source: str, location: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise MapLoadError(f"{source}: {location} must be an object")
    return value


def _list(value: Any, source: str, location: str) -> list[Any]:
    if not isinstance(value, list):
        raise MapLoadError(f"{source}: {location} must be an array")
    return value


def _string(value: Any, source: str, location: str) -> str:
    if not isinstance(value, str) or not value:
        raise MapLoadError(f"{source}: {location} must be a nonempty string")
    return value
