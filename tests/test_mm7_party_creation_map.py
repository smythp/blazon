"""Typed party creation maps for Might and Magic VII."""

from __future__ import annotations

import json
import unittest
from copy import deepcopy
from pathlib import Path

from blazon.map_loader import discover_maps, load_map
from blazon.protocol import Command
from blazon.reader import Reader
from blazon.structure import StructureBuilder


ROOT = Path(__file__).resolve().parents[1]
MAPS = ROOT / "blazon" / "maps" / "mm7"
FIXTURE = ROOT / "blazon" / "fixtures" / "mm7-party-creation.phase1.json"
MAP_PATHS = {
    "character": MAPS / "party-creation.json",
    "entry": MAPS / "party-creation-entry.json",
    "focus": MAPS / "party-creation-focus.json",
    "change": MAPS / "party-creation-change.json",
}


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


class PartyCreationMapLoadingTests(unittest.TestCase):
    def test_four_collection_kinds_are_lodged(self) -> None:
        maps = {item.id: item for item in discover_maps(ROOT / "blazon" / "maps")}
        self.assertEqual(
            {
                maps["mm7.en.party-creation"].structure.collection_kind,
                maps["mm7.en.party-creation-entry"].structure.collection_kind,
                maps["mm7.en.party-creation-focus"].structure.collection_kind,
                maps["mm7.en.party-creation-change"].structure.collection_kind,
            },
            {
                "mm7.party_creation.character.state",
                "mm7.party_creation.entry.state",
                "mm7.party_creation.focus.state",
                "mm7.party_creation.change.state",
            },
        )

    def test_only_full_character_map_answers_read_collection(self) -> None:
        maps = {name: load_map(path) for name, path in MAP_PATHS.items()}
        self.assertEqual(maps["character"].voice.command, "read_collection")
        self.assertEqual(maps["character"].voice.trigger, "command")
        for name in ("entry", "focus", "change"):
            self.assertEqual(maps[name].voice.trigger, "automatic")
            self.assertNotEqual(maps[name].voice.command, "read_collection")

    def test_stat_labels_are_game_supplied(self) -> None:
        character = load_map(MAP_PATHS["character"])
        fields = {field.key: field for field in character.structure.fields}
        for key in (
            "might",
            "intellect",
            "personality",
            "endurance",
            "accuracy",
            "speed",
            "luck",
        ):
            self.assertTrue(fields[key].source_label)
            self.assertIsNone(fields[key].supplied_label)


class PartyCreationReadingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.maps = {name: load_map(path) for name, path in MAP_PATHS.items()}
        self.reader = Reader(tuple(self.maps.values()))
        self.fixture = load_json(FIXTURE)
        self.assertEqual(self.reader.apply_transaction(self.fixture).status, "applied")

    def test_f4_reads_the_whole_active_character(self) -> None:
        result = self.reader.read(Command("command:f4", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(
            result.intent.text,
            "Zoltan. Goblin Knight. Might 30, Intellect 5, Personality 5, "
            "Endurance 15, Accuracy 15, Speed 14, Luck 7. Skills: Sword, "
            "Leather, Bow, Armsmaster. Bonus points 0.",
        )
        self.assertEqual(
            result.intent.lineage.voice_map, self.maps["character"].identity
        )

    def test_entry_focus_and_change_are_separate_automatic_reads(self) -> None:
        expected = {
            "entry": (
                "mm7/party-creation/1/entry",
                "Create Party. Slot 1 of 4, Zoltan, Goblin Knight.",
            ),
            "focus": ("mm7/party-creation/focus/2/state", "Might 30"),
            "change": (
                "mm7/party-creation/1/change",
                "Might 31, bonus points 2",
            ),
        }
        triggers = {
            item.id: collection
            for item, collection in self.reader.automatic_triggers(self.fixture)
        }
        self.assertEqual(
            set(triggers),
            {
                "mm7.en.party-creation-entry",
                "mm7.en.party-creation-focus",
                "mm7.en.party-creation-change",
            },
        )
        for name, (collection_id, text) in expected.items():
            blazon_map = self.maps[name]
            result = self.reader.read(
                Command(f"automatic:{name}", blazon_map.voice.command, 0),
                explicit=False,
                trigger_id=self.fixture["transaction_id"],
                candidates=(blazon_map,),
                collection_id=collection_id,
                collection_sequence=1,
            )
            self.assertIsNotNone(result.intent)
            self.assertEqual(result.intent.text, text)

    def test_source_attribute_label_survives_structure(self) -> None:
        view = StructureBuilder(self.maps["character"].structure).build(
            self.reader.store
        )
        self.assertEqual(view.data["fields"]["might"]["label"], "Might")
        self.assertEqual(
            view.data["fields"]["might"]["label_origin"], "runtime_resource"
        )

    def test_focus_lifetime_end_clears_old_focus(self) -> None:
        transaction = deepcopy(self.fixture)
        transaction["sequence"] = 2
        transaction["transaction_id"] = (
            "openenroth-mm7:party-creation-test:transaction:2"
        )
        transaction["operations"] = [
            {
                "op": "end_lifetime",
                "lifetime": {
                    "kind": "party_creation_focus_instance",
                    "id": "mm7/party-creation/focus/2",
                },
            }
        ]
        self.assertEqual(self.reader.apply_transaction(transaction).status, "applied")
        result = self.reader.read(
            Command("command:stale-focus", "party_creation_focus", 0),
            candidates=(self.maps["focus"],),
        )
        self.assertIsNone(result.intent)
        self.assertEqual(result.reason, "unavailable")


if __name__ == "__main__":
    unittest.main()
