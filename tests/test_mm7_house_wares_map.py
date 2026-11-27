"""Shop and guild wares for Might and Magic VII."""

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
FIXTURE = ROOT / "blazon" / "fixtures" / "mm7-house-wares.phase1.json"
MAP_PATHS = {
    "shelf": MAPS / "house-wares.json",
    "focus": MAPS / "house-ware-focus.json",
}


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


class HouseWaresMapLoadingTests(unittest.TestCase):
    def test_both_collection_kinds_are_lodged(self) -> None:
        maps = {item.id: item for item in discover_maps(ROOT / "blazon" / "maps")}
        self.assertEqual(
            maps["mm7.en.house-wares"].structure.collection_kind,
            "mm7.house_wares.state",
        )
        self.assertEqual(
            maps["mm7.en.house-ware-focus"].structure.collection_kind,
            "mm7.house_ware_focus.state",
        )

    def test_shelf_answers_f4_and_focus_is_automatic(self) -> None:
        maps = {name: load_map(path) for name, path in MAP_PATHS.items()}
        self.assertEqual(maps["shelf"].voice.command, "read_collection")
        self.assertEqual(maps["shelf"].voice.trigger, "command")
        self.assertEqual(maps["focus"].voice.command, "house_ware_focus")
        self.assertEqual(maps["focus"].voice.trigger, "automatic")


class HouseWaresReadingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.maps = {name: load_map(path) for name, path in MAP_PATHS.items()}
        self.fixture = load_json(FIXTURE)
        self.reader = Reader(tuple(self.maps.values()))
        self.assertEqual(self.reader.apply_transaction(self.fixture).status, "applied")

    def test_hover_speaks_the_resolved_spellbook(self) -> None:
        triggers = self.reader.automatic_triggers(self.fixture)
        self.assertEqual(len(triggers), 1)
        blazon_map, collection_id = triggers[0]
        result = self.reader.read(
            Command("automatic:hover", blazon_map.voice.command, 0),
            explicit=False,
            trigger_id=self.fixture["transaction_id"],
            candidates=(blazon_map,),
            collection_id=collection_id,
            collection_sequence=1,
        )
        self.assertIsNotNone(result.intent)
        self.assertEqual(
            result.intent.text,
            "Spirit Lash Spellbook. Spirit Lash, Spirit Magic, 875 gold.",
        )

    def test_f4_reads_the_whole_shelf_in_order(self) -> None:
        result = self.reader.read(Command("command:f4", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(
            result.intent.text,
            "1. Spirit Lash Spellbook. Spirit Lash, Spirit Magic, 875 gold. "
            "2. Bless Spellbook. Bless, Spirit Magic, 640 gold. "
            "3. Heroism Spellbook. Heroism, Spirit Magic, 720 gold.",
        )

    def test_f4_prefers_wares_with_the_full_lodged_registry(self) -> None:
        reader = Reader(discover_maps(ROOT / "blazon" / "maps"))
        self.assertEqual(reader.apply_transaction(self.fixture).status, "applied")

        result = reader.read(Command("command:full-registry", "read_collection", 0))

        self.assertIsNotNone(result.intent)
        self.assertEqual(result.intent.lineage.voice_map, self.maps["shelf"].identity)
        self.assertTrue(result.intent.text.startswith("1. Spirit Lash Spellbook."))

    def test_leaving_the_submenu_expires_both_ware_collections(self) -> None:
        end = deepcopy(self.fixture)
        end["sequence"] = 2
        end["transaction_id"] = "openenroth-mm7:house-wares-test:transaction:2"
        end["operations"] = [
            {
                "op": "end_lifetime",
                "lifetime": {
                    "kind": "house_ware_focus_instance",
                    "id": "mm7/house-ware-focus/2",
                },
            },
            {
                "op": "end_lifetime",
                "lifetime": {
                    "kind": "house_wares_instance",
                    "id": "mm7/house-wares/1",
                },
            },
        ]
        self.assertEqual(self.reader.apply_transaction(end).status, "applied")
        result = self.reader.read(Command("command:after-leave", "read_collection", 0))
        self.assertIsNone(result.intent)
        self.assertEqual(result.reason, "unavailable")


if __name__ == "__main__":
    unittest.main()
