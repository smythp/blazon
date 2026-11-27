"""Typed portrait vitals maps for Might and Magic VII."""

from __future__ import annotations

import json
import unittest
from copy import deepcopy
from pathlib import Path

from blazon.map_loader import discover_maps, load_map
from blazon.protocol import Command
from blazon.reader import Reader


ROOT = Path(__file__).resolve().parents[1]
MAPS = ROOT / "blazon" / "maps" / "mm7"
FIXTURE = ROOT / "blazon" / "fixtures" / "mm7-portrait-vitals.phase1.json"
MAP_PATHS = {
    "hover": MAPS / "portrait-vitals.json",
    "selection": MAPS / "portrait-selection-vitals.json",
}


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def automatic_lines(reader: Reader, transaction: dict) -> dict[str, str]:
    lines: dict[str, str] = {}
    for blazon_map, collection_id in reader.automatic_triggers(transaction):
        result = reader.read(
            Command(f"automatic:{blazon_map.id}", blazon_map.voice.command, 0),
            explicit=False,
            trigger_id=transaction["transaction_id"],
            candidates=(blazon_map,),
            collection_id=collection_id,
            collection_sequence=transaction["sequence"],
        )
        if result.intent is not None:
            lines[blazon_map.id] = result.intent.text
    return lines


class PortraitVitalsMapLoadingTests(unittest.TestCase):
    def test_both_collection_kinds_are_lodged(self) -> None:
        maps = {item.id: item for item in discover_maps(ROOT / "blazon" / "maps")}
        self.assertEqual(
            maps["mm7.en.portrait-vitals"].structure.collection_kind,
            "mm7.portrait_vitals.state",
        )
        self.assertEqual(
            maps["mm7.en.portrait-selection-vitals"].structure.collection_kind,
            "mm7.portrait_selection_vitals.state",
        )

    def test_only_hover_answers_f4(self) -> None:
        maps = {name: load_map(path) for name, path in MAP_PATHS.items()}
        self.assertEqual(maps["hover"].voice.command, "read_collection")
        self.assertEqual(maps["hover"].voice.trigger, "automatic")
        self.assertEqual(
            maps["selection"].voice.command, "portrait_selection_vitals"
        )
        self.assertEqual(maps["selection"].voice.trigger, "automatic")


class PortraitVitalsReadingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.maps = {name: load_map(path) for name, path in MAP_PATHS.items()}
        self.fixture = load_json(FIXTURE)
        self.reader = Reader(tuple(self.maps.values()))
        self.assertEqual(self.reader.apply_transaction(self.fixture).status, "applied")

    def test_hover_and_selection_have_terse_automatic_lines(self) -> None:
        self.assertEqual(
            automatic_lines(self.reader, self.fixture),
            {
                "mm7.en.portrait-vitals": "Zoltan 45 60, 12 20",
                "mm7.en.portrait-selection-vitals": "Serena 8 41, 0 9, Poisoned",
            },
        )

    def test_f4_reads_the_hovered_portrait_not_the_last_selection(self) -> None:
        result = self.reader.read(Command("command:f4", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(result.intent.text, "Zoltan 45 60, 12 20")
        self.assertEqual(result.intent.lineage.voice_map, self.maps["hover"].identity)

    def test_incapacitating_condition_comes_first(self) -> None:
        transaction = deepcopy(self.fixture)
        for piece in transaction["operations"][0]["pieces"]:
            if piece["id"] == "mm7/party/character/slot/2":
                piece["value"]["text"] = "Crag"
        for piece in transaction["operations"][2]["pieces"]:
            key = piece["key"]
            if key == "line_start":
                piece["value"] = {"type": "text", "text": "Dead, Crag", "display": "Dead, Crag"}
            elif key == "line_end":
                piece["value"] = {"type": "text", "text": "9", "display": "9"}
            elif key == "health":
                piece["value"] = {"type": "integer", "integer": 0, "display": "0"}
            elif key == "condition":
                piece["value"] = {"type": "enum", "code": "14", "display": "Dead"}
        reader = Reader(tuple(self.maps.values()))
        self.assertEqual(reader.apply_transaction(transaction).status, "applied")
        self.assertEqual(
            automatic_lines(reader, transaction)["mm7.en.portrait-selection-vitals"],
            "Dead, Crag 0 41, 0 9",
        )

    def test_hover_lifetime_end_makes_f4_unavailable(self) -> None:
        end = {
            "type": "transaction",
            "schema": "blazon.semantic-pieces/draft-1",
            "source_run": self.fixture["source_run"],
            "sequence": 2,
            "transaction_id": "openenroth-mm7:portrait-vitals-test:transaction:2",
            "operations": [
                {
                    "op": "end_lifetime",
                    "lifetime": {
                        "kind": "portrait_hover_instance",
                        "id": "mm7/portrait-hover/1",
                    },
                }
            ],
        }
        self.assertEqual(self.reader.apply_transaction(end).status, "applied")
        result = self.reader.read(Command("command:after-leave", "read_collection", 0))
        self.assertIsNone(result.intent)
        self.assertEqual(result.reason, "unavailable")


if __name__ == "__main__":
    unittest.main()
