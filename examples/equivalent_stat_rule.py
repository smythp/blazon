"""Direct Python equivalent of the Phase 0 map rule that spoke Might on focus.

This deliberately contains no generic map loader, parser, structure validator, or
template evaluator. It is the honest local-code alternative used in PHASE0.md.
"""

from __future__ import annotations

from typing import Any, Mapping


class DirectStatReader:
    def __init__(self) -> None:
        self.seen: set[str] = set()

    def read(
        self,
        observation: Mapping[str, Any],
        preset: str,
        *,
        explicit_repeat: bool = False,
    ) -> dict[str, Any] | None:
        if observation["screen"]["id"] != "xeen.character-info":
            return None
        if observation["event"] != {
            "kind": "focus.changed",
            "cause": "user.navigation",
        }:
            return None

        focus_id = observation["focus"]["node"]
        focus = next(
            (node for node in observation["nodes"] if node["id"] == focus_id),
            None,
        )
        if focus is None or focus.get("role") != "field":
            return None
        if focus.get("group") != "statistics":
            return None

        if preset in {"terse", "standard"}:
            text = f"{focus['label']} {focus['value']['display']}"
        elif preset == "detailed":
            base = focus["parts"]["base"]["display"]
            equipment = focus["parts"]["equipment_modifier"]["display"]
            text = (
                f"{focus['label']} {focus['value']['display']}; "
                f"base {base}; {equipment} from equipment"
            )
        else:
            raise ValueError(f"unknown preset {preset!r}")

        dedupe_key = (
            f"{observation['screen']['instance']}:focus:{focus['id']}:"
            f"{focus['value']['raw']}:{preset}"
        )
        if dedupe_key in self.seen and not explicit_repeat:
            return None
        self.seen.add(dedupe_key)

        return {
            "text": text,
            "delivery": "interrupt_no_repeat",
            "category": "navigation",
            "dedupe_key": dedupe_key,
            "trace": {
                "observation": observation["observation"]["id"],
                "structure": "xeen.character-info",
                "voice_rule": "direct-python.character-focus-stat",
                "map": None,
            },
        }
