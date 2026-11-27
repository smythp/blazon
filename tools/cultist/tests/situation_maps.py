#!/usr/bin/env python3
"""Focused loader and exact-render probe for Cultist Situation maps."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
MAPS = ROOT / "blazon/maps/cultist"
sys.path.insert(0, str(ROOT))

from blazon.map_loader import discover_maps, load_map
from blazon.template import render_template


def context(**fields: str) -> dict:
    return {
        "collection": {"lifetime": "hover-lifetime"},
        "fields": {
            key: {"value": {"display": value}}
            for key, value in fields.items()
        },
    }


def main() -> None:
    lodged = discover_maps(ROOT / "blazon/maps")
    kinds = [item.structure.collection_kind for item in lodged]
    assert len(kinds) == len(set(kinds)), "collection kinds collide"

    window = load_map(MAPS / "situation-window.json")
    slot = load_map(MAPS / "situation-empty-slot.json")
    assert [field.key for field in window.structure.fields] == ["title", "body", "countdown", "has_countdown"]
    assert [field.key for field in slot.structure.fields] == ["title", "label"]
    for item in (window, slot):
        assert item.voice.trigger == "command"
        assert item.voice.command == "read_collection"
        assert item.voice.delivery == "supplant"
        assert item.voice.category == "cultist.interaction"
        assert not item.structure.focus_required

    assert render_template(window.voice.render, context(
        title="Work", body="Earn a living, or practice the invisible arts."
    )) == "Work. Earn a living, or practice the invisible arts."
    assert render_template(window.voice.variants[0].render, context(
        title="Another Shift", body="Work continues.", countdown="10.0s"
    )) == "Another Shift. Time remaining: 10.0s. Work continues."
    assert render_template(slot.voice.render, context(
        title="Work", label="Passion"
    )) == "Passion. Empty slot in Work."
    print("PASS: Cultist Situation maps load without collisions and render exact title/body and owner/slot schemas")


if __name__ == "__main__":
    main()
