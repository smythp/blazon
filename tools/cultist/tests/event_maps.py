#!/usr/bin/env python3
"""Exact typed-map checks for Cultist event production and review."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
MAPS = ROOT / "blazon/maps/cultist"
sys.path.insert(0, str(ROOT))

from blazon.map_loader import discover_maps, load_map
from blazon.template import render_template


def value(display: str, **typed: object) -> dict:
    return {"value": {"display": display, **typed}}


def context(lifetime: str, **fields: dict) -> dict:
    return {"collection": {"lifetime": lifetime}, "fields": fields}


def main() -> None:
    lodged = discover_maps(ROOT / "blazon/maps")
    kinds = [item.structure.collection_kind for item in lodged]
    assert len(kinds) == len(set(kinds)), "collection kinds collide"

    completion = load_map(MAPS / "situation-completion.json")
    stage = load_map(MAPS / "situation-stage.json")
    recovery = load_map(MAPS / "resource-recovery.json")
    expired = load_map(MAPS / "card-expired.json")
    transformed = load_map(MAPS / "card-transformed.json")
    ending = load_map(MAPS / "ending.json")
    empty = load_map(MAPS / "event-history-empty.json")
    for item in (completion, stage, recovery, expired, transformed, ending, empty):
        assert item.voice.trigger == "automatic"
        assert item.voice.delivery == "queue"
        assert item.voice.category == "cultist.event"
        assert item.voice.retain_occurrence
        assert item.voice.command != "read_collection"
        assert not item.structure.focus_required

    complete_context = context(
        "event/1",
        action_label=value("Work", text="Work"),
        result_label=value("A Contract Completed", text="A Contract Completed"),
        has_result_label=value("1", integer=1),
        result_ready=value("1", integer=1),
    )
    assert render_template(completion.voice.render, complete_context) == "Work finished."
    assert render_template(completion.voice.variants[0].render, complete_context) == \
        "Work finished: A Contract Completed."

    stage_context = context("event/stage", stage_label=value("I Am Seeing Things", text="I Am Seeing Things"))
    assert render_template(stage.voice.render, stage_context) == "I Am Seeing Things."

    one = context(
        "event/2",
        cause=value("timer_decay", code="timer_decay"),
        resource_id=value("reason", code="reason"),
        resource_label=value("Reason", text="Reason"),
        from_id=value("concentration", code="concentration"),
        count=value("1", integer=1),
    )
    many = dict(one)
    many["fields"] = dict(one["fields"], count=value("3", integer=3))
    assert render_template(recovery.voice.variants[0].render, one) == "Reason recovered."
    assert render_template(recovery.voice.render, many) == "3 Reason recovered."

    expired_one = context(
        "event/3",
        cause=value("timer_decay", code="timer_decay"),
        previous_id=value("contentment", code="contentment"),
        previous_label=value("Contentment", text="Contentment"),
        count=value("1", integer=1),
    )
    expired_many = dict(expired_one)
    expired_many["fields"] = dict(expired_one["fields"], count=value("2", integer=2))
    assert render_template(expired.voice.variants[0].render, expired_one) == "Contentment expired."
    assert render_template(expired.voice.render, expired_many) == "2 Contentment expired."

    transformed_one = context(
        "event/4",
        cause=value("timer_decay", code="timer_decay"),
        previous_id=value("restlessness", code="restlessness"),
        previous_label=value("Restlessness", text="Restlessness"),
        result_id=value("dread", code="dread"),
        result_label=value("Dread", text="Dread"),
        count=value("1", integer=1),
    )
    transformed_many = dict(transformed_one)
    transformed_many["fields"] = dict(transformed_one["fields"], count=value("3", integer=3))
    assert render_template(transformed.voice.variants[0].render, transformed_one) == \
        "Restlessness became Dread."
    assert render_template(transformed.voice.render, transformed_many) == \
        "3 Restlessness became Dread."
    ending_context = context(
        "event/5",
        title=value("NO MORE", text="NO MORE"),
        body=value("Despair devours thought.", text="Despair devours thought."),
    )
    assert render_template(ending.voice.render, ending_context) == \
        "NO MORE. Despair devours thought."
    assert render_template(empty.voice.render, context("event/3", empty=value("1", integer=1))) == \
        "No messages yet."
    assert [field.value_type for field in completion.structure.fields] == ["text", "text", "integer", "integer"]
    assert [field.value_type for field in stage.structure.fields] == ["text"]
    assert [field.value_type for field in recovery.structure.fields] == ["enum", "enum", "text", "enum", "integer"]
    assert [field.value_type for field in expired.structure.fields] == ["enum", "enum", "text", "integer"]
    assert [field.value_type for field in transformed.structure.fields] == \
        ["enum", "enum", "text", "enum", "text", "integer"]
    assert [field.value_type for field in ending.structure.fields] == ["text", "text"]
    print("PASS: Cultist event maps are typed, queued, retained, distinct from read_collection, and render exact notices/counts/stages")


if __name__ == "__main__":
    main()
