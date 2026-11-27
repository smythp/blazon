"""Typed character-record maps for Might and Magic VII."""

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
FIXTURE = ROOT / "blazon" / "fixtures" / "mm7-character-record.phase1.json"
MAP_PATHS = {
    "tab": MAPS / "character-record.json",
    "entry": MAPS / "character-record-entry.json",
    "focus": MAPS / "character-record-focus.json",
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


class CharacterRecordMapLoadingTests(unittest.TestCase):
    def test_three_collection_kinds_are_lodged(self) -> None:
        maps = {item.id: item for item in discover_maps(ROOT / "blazon" / "maps")}
        self.assertEqual(
            {
                maps["mm7.en.character-record"].structure.collection_kind,
                maps["mm7.en.character-record-entry"].structure.collection_kind,
                maps["mm7.en.character-record-focus"].structure.collection_kind,
            },
            {
                "mm7.character_record.tab.state",
                "mm7.character_record.entry.state",
                "mm7.character_record.focus.state",
            },
        )

    def test_only_current_tab_answers_f4(self) -> None:
        maps = {name: load_map(path) for name, path in MAP_PATHS.items()}
        self.assertEqual(maps["tab"].voice.command, "read_collection")
        self.assertEqual(maps["tab"].voice.trigger, "command")
        for name in ("entry", "focus"):
            self.assertEqual(maps[name].voice.trigger, "automatic")
            self.assertNotEqual(maps[name].voice.command, "read_collection")


class CharacterRecordReadingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.maps = {name: load_map(path) for name, path in MAP_PATHS.items()}
        self.fixture = load_json(FIXTURE)
        self.reader = Reader(tuple(self.maps.values()))
        self.assertEqual(self.reader.apply_transaction(self.fixture).status, "applied")

    def test_f4_reads_the_whole_current_tab(self) -> None:
        result = self.reader.read(Command("command:f4", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(
            result.intent.text,
            "Zoltan. Inventory. Bag: Spellbook, Spellbook, Spellbook. "
            "Equipped: Staff, Emerald Ring",
        )
        self.assertEqual(result.intent.lineage.voice_map, self.maps["tab"].identity)

    def test_entry_and_focus_are_separate_automatic_reads(self) -> None:
        self.assertEqual(
            automatic_lines(self.reader, self.fixture),
            {
                "mm7.en.character-record-entry": "Zoltan. Inventory tab.",
                "mm7.en.character-record-focus": "Staff, equipped",
            },
        )

    def test_replacing_the_tab_changes_the_f4_read(self) -> None:
        transaction = {
            "type": "transaction",
            "schema": self.fixture["schema"],
            "source_run": self.fixture["source_run"],
            "sequence": 2,
            "transaction_id": "openenroth-mm7:character-record-test:transaction:2",
            "operations": [deepcopy(self.fixture["operations"][1])],
        }
        for piece in transaction["operations"][0]["pieces"]:
            if piece["key"] == "tab":
                piece["value"] = {"type": "text", "text": "Stats", "display": "Stats"}
            elif piece["key"] == "contents":
                piece["value"] = {
                    "type": "text",
                    "text": "Might 30 of 25. Fire 10. Level 3. Experience 1200 of 6000",
                    "display": "Might 30 of 25. Fire 10. Level 3. Experience 1200 of 6000",
                }
        self.assertEqual(self.reader.apply_transaction(transaction).status, "applied")
        result = self.reader.read(Command("command:stats", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(
            result.intent.text,
            "Zoltan. Stats. Might 30 of 25. Fire 10. Level 3. Experience 1200 of 6000",
        )

    def test_focus_lifetime_end_clears_the_old_element(self) -> None:
        transaction = {
            "type": "transaction",
            "schema": self.fixture["schema"],
            "source_run": self.fixture["source_run"],
            "sequence": 2,
            "transaction_id": "openenroth-mm7:character-record-test:transaction:2",
            "operations": [
                {
                    "op": "end_lifetime",
                    "lifetime": {
                        "kind": "character_record_focus_instance",
                        "id": "mm7/character-record/focus/2",
                    },
                }
            ],
        }
        self.assertEqual(self.reader.apply_transaction(transaction).status, "applied")
        result = self.reader.read(
            Command("command:stale-focus", "character_record_focus", 0),
            candidates=(self.maps["focus"],),
        )
        self.assertIsNone(result.intent)
        self.assertEqual(result.reason, "unavailable")


if __name__ == "__main__":
    unittest.main()
