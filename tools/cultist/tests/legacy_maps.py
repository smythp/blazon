#!/usr/bin/env python3
"""Exact typed-map checks for post-ending legacy selection."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
MAPS = ROOT / "blazon/maps/cultist"
sys.path.insert(0, str(ROOT))

from blazon.map_loader import discover_maps, load_map
from blazon.template import render_template


def value(display: str, **typed: object) -> dict:
    return {"value": {"display": display, **typed}}


def context(**fields: dict) -> dict:
    return {"collection": {"lifetime": "legacy/1"}, "fields": fields}


def main() -> None:
    lodged = discover_maps(ROOT / "blazon/maps")
    kinds = [item.structure.collection_kind for item in lodged]
    assert len(kinds) == len(set(kinds)), "collection kinds collide"
    choice = load_map(MAPS / "legacy-choice.json")
    description = load_map(MAPS / "legacy-description.json")
    preview = load_map(MAPS / "legacy-preview.json")
    for item in (choice, description, preview):
        assert item.voice.trigger == "command"
        assert item.voice.command == "read_collection"
        assert item.voice.delivery == "supplant"
        assert item.voice.category == "cultist.interaction"
        assert not item.structure.focus_required

    fields = context(
        label=value("Detective", text="Detective"),
        position=value("2", integer=2), count=value("3", integer=3),
        selected=value("1", integer=1), available=value("1", integer=1),
        state=value("1", integer=1),
    )
    assert render_template(choice.voice.render, fields) == "Detective. 2 of 3."
    assert render_template(choice.voice.variants[2].render, fields) == "Detective. Selected. 2 of 3."
    unavailable = dict(fields)
    unavailable["fields"] = dict(fields["fields"], state=value("2", integer=2))
    assert render_template(choice.voice.variants[1].render, unavailable) == "Detective. Unavailable. 2 of 3."
    detail = context(
        label=value("Detective", text="Detective"),
        description=value("I investigate the most vile things.", text="I investigate the most vile things."),
        reason=value("Available because of your ending.", text="Available because of your ending."),
        has_reason=value("1", integer=1),
    )
    assert render_template(description.voice.variants[0].render, detail) == \
        "Detective. I investigate the most vile things. Available because of your ending."
    card = context(label=value("Reason", text="Reason"), count=value("1", integer=1))
    assert render_template(preview.voice.render, card) == "Reason. Count 1."
    assert [field.value_type for field in choice.structure.fields] == \
        ["text", "integer", "integer", "integer", "integer", "integer"]
    assert [field.value_type for field in description.structure.fields] == ["text", "text", "text", "integer"]
    assert [field.value_type for field in preview.structure.fields] == ["text", "integer"]
    print("PASS: Cultist legacy maps are typed, command-only, collision-free and render exact choice/description/preview speech")


if __name__ == "__main__":
    main()
