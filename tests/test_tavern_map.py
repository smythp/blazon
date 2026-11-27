"""Test the World of Xeen tavern location dialog.

The dialog exercises text fields and a Structure without authoritative focus.
"""

from __future__ import annotations

import json
import unittest
from copy import deepcopy
from pathlib import Path

from blazon.map_loader import MapLoadError, load_map, load_map_data
from blazon.protocol import Command
from blazon.reader import Reader
from blazon.structure import StructureBuilder


ROOT = Path(__file__).resolve().parents[1]
MAPS = ROOT / "blazon" / "maps" / "world-of-xeen"
TAVERN_MAP_PATH = MAPS / "tavern.json"
CHARACTER_MAP_PATH = MAPS / "character-info.json"
TAVERN_FIXTURE = ROOT / "blazon" / "fixtures" / "xeen-tavern.phase1.json"
CHARACTER_FIXTURE = ROOT / "blazon" / "fixtures" / "xeen-character-info.phase1.json"

FARE_TEXT = (
    "Peasant fare: Stale bread and dry cheese. A full pack will last 5 days "
    "before going bad (that is, worse than it already is). Fill your packs "
    "for 10 gold?"
)


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def message_state(fixture: dict, body: str) -> dict:
    """Second transaction: the tavern body swaps to a transient message."""
    transaction = deepcopy(fixture)
    transaction["sequence"] = 2
    transaction["transaction_id"] = "xeen-tavern-run-1:transaction:2"
    replace = transaction["operations"][1]
    for piece in replace["pieces"]:
        if piece["key"] == "body":
            piece["value"] = {"type": "text", "text": body, "display": body}
        elif piece["key"] == "body_kind":
            piece["value"] = {"type": "enum", "code": "message", "display": "message"}
    return transaction


class TavernMapLoadingTests(unittest.TestCase):
    def test_loader_accepts_text_fields_and_optional_focus(self) -> None:
        tavern = load_map(TAVERN_MAP_PATH)
        self.assertFalse(tavern.structure.focus_required)
        body = {field.key: field for field in tavern.structure.fields}["body"]
        self.assertEqual(body.value_type, "text")
        declared = tavern.structure.declared_paths
        self.assertIn("fields.body.value.text", declared)
        self.assertNotIn("focus.key", declared)
        self.assertNotIn("focus.kind", declared)

    def test_character_map_still_requires_focus_by_default(self) -> None:
        character = load_map(CHARACTER_MAP_PATH)
        self.assertTrue(character.structure.focus_required)
        self.assertIn("focus.key", character.structure.declared_paths)

    def test_loader_rejects_unknown_value_type(self) -> None:
        data = load_json(TAVERN_MAP_PATH)
        data["structure"]["fields"][1]["value_type"] = "float"
        with self.assertRaisesRegex(MapLoadError, "value_type"):
            load_map_data(data)

    def test_loader_rejects_non_boolean_focus_required(self) -> None:
        data = load_json(TAVERN_MAP_PATH)
        data["structure"]["focus_required"] = "no"
        with self.assertRaisesRegex(MapLoadError, "focus_required"):
            load_map_data(data)


class TavernReadingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tavern = load_map(TAVERN_MAP_PATH)
        self.character = load_map(CHARACTER_MAP_PATH)
        self.reader = Reader((self.tavern, self.character))
        self.fixture = load_json(TAVERN_FIXTURE)

    def test_menu_state_reads_options_and_gold(self) -> None:
        self.assertEqual(self.reader.apply_transaction(self.fixture).status, "applied")
        result = self.reader.read(Command("command:read-1", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(
            result.intent.text,
            "Tavern. Arturius. Drink, Food, Tip, Rumors, Sign in, Escape. Gold 800.",
        )
        self.assertEqual(result.intent.lineage.voice_map, self.tavern.identity)
        self.assertNotIn("focus", result.checkpoint.view)

    def test_message_state_reads_transient_body(self) -> None:
        self.reader.apply_transaction(self.fixture)
        self.reader.apply_transaction(message_state(self.fixture, FARE_TEXT))
        result = self.reader.read(Command("command:read-2", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(
            result.intent.text, f"Tavern. Arturius. {FARE_TEXT}. Gold 800."
        )

    def test_character_evidence_still_dispatches_to_character_map(self) -> None:
        fixture = load_json(CHARACTER_FIXTURE)
        self.assertEqual(self.reader.apply_transaction(fixture).status, "applied")
        result = self.reader.read(Command("command:read-3", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(result.intent.lineage.voice_map, self.character.identity)
        self.assertTrue(result.intent.text.startswith("Bors."))

    def test_text_field_without_text_makes_voice_unavailable(self) -> None:
        transaction = deepcopy(self.fixture)
        for piece in transaction["operations"][1]["pieces"]:
            if piece["key"] == "body":
                piece["value"] = {"type": "text", "display": "orphan display"}
        self.reader.apply_transaction(transaction)
        result = self.reader.read(Command("command:read-4", "read_collection", 0))
        self.assertIsNone(result.intent)
        self.assertEqual(result.reason, "unavailable")

    def test_dialog_end_lifetime_returns_to_unavailable(self) -> None:
        self.reader.apply_transaction(self.fixture)
        end = {
            "type": "transaction",
            "schema": "blazon.semantic-pieces/draft-1",
            "source_run": "xeen-tavern-run-1",
            "transaction_id": "xeen-tavern-run-1:transaction:2",
            "sequence": 2,
            "operations": [
                {
                    "op": "end_lifetime",
                    "lifetime": {
                        "kind": "dialog_instance",
                        "id": "xeen/location/tavern/1",
                    },
                }
            ],
        }
        self.assertEqual(self.reader.apply_transaction(end).status, "applied")
        result = self.reader.read(Command("command:read-5", "read_collection", 0))
        self.assertIsNone(result.intent)
        self.assertEqual(result.reason, "unavailable")

    def test_structure_view_carries_typed_text_value(self) -> None:
        self.reader.apply_transaction(self.fixture)
        view = StructureBuilder(self.tavern.structure).build(self.reader.store)
        body = view.data["fields"]["body"]
        self.assertEqual(body["value"]["type"], "text")
        self.assertEqual(
            body["value"]["text"], "Drink, Food, Tip, Rumors, Sign in, Escape"
        )
        self.assertNotIn("focus", view.data)


if __name__ == "__main__":
    unittest.main()
