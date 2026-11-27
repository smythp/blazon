"""Bounded Cultist settings hover maps."""

from __future__ import annotations

import unittest
from pathlib import Path

from blazon.map_loader import discover_maps, load_map
from blazon.protocol import Command
from blazon.reader import Reader


ROOT = Path(__file__).resolve().parents[1]
MAP_DIR = ROOT / "blazon" / "maps" / "cultist"
PATHS = {
    "slider": MAP_DIR / "setting.json",
    "keybinding": MAP_DIR / "setting.json",
    "tab": MAP_DIR / "setting-tab.json",
}
RUN = "cultist-settings-test"


def transaction(kind: str, available: int = 1, selected: int = 0) -> dict:
    lifetime = {"kind": "settings_hover_instance", "id": RUN + "/hover"}
    collection_id = RUN + "/hover/setting"
    subject_id = RUN + "/hover/control"
    provenance = {"hook": "fresh top uGUI hit / SettingObservation"}

    def field(key: str, value: dict) -> dict:
        return {
            "id": f"{collection_id}/field/{key}",
            "kind": "field",
            "key": key,
            "lifetime": lifetime,
            "origin": "bound visible setting field",
            "authority": "game",
            "authority_scope": "collection",
            "currency": "current",
            "provenance": provenance,
            "relationships": {"collection": collection_id, "subject": subject_id},
            "value": value,
        }

    label = (
        "UI Scaling"
        if kind == "cultist.settings.slider.hover"
        else "Pause / Unpause"
        if kind == "cultist.settings.keybinding.hover"
        else "Sound"
    )
    value = "100%" if kind == "cultist.settings.slider.hover" else "Space"
    fields = [field("label", {"type": "text", "text": label, "display": label})]
    if kind == "cultist.settings.tab.hover":
        fields.append(field("selected", {"type": "integer", "integer": selected, "display": str(selected)}))
    else:
        fields.append(field("value", {"type": "text", "text": value, "display": value}))
    fields.append(
        field("available", {"type": "integer", "integer": available, "display": str(available)})
    )
    return {
        "type": "transaction",
        "schema": "blazon.semantic-pieces/draft-1",
        "source_run": RUN,
        "sequence": 1,
        "transaction_id": RUN + ":transaction:1",
        "operations": [
            {
                "op": "upsert",
                "pieces": [
                    {
                        "id": subject_id,
                        "kind": "pointer",
                        "lifetime": lifetime,
                        "origin": "fresh top uGUI hit",
                        "authority": "game",
                        "currency": "current",
                        "provenance": provenance,
                        "value": {"type": "text", "text": label},
                    }
                ],
            },
            {
                "op": "replace",
                "collection": {
                    "id": collection_id,
                    "kind": "cultist.setting.tab" if kind == "cultist.settings.tab.hover" else "cultist.setting",
                    "complete": True,
                    "subject": subject_id,
                    "lifetime": lifetime,
                },
                "pieces": fields,
            },
        ],
    }


def read_line(reader: Reader, message: dict) -> str:
    assert not reader.automatic_triggers(message), "Source owns hover dispatch"
    result = reader.read(Command("command:hover", "read_collection", 0))
    if result.intent is None:
        raise AssertionError(result.reason)
    return result.intent.text


class CultistSettingsMapTests(unittest.TestCase):
    def test_one_map_per_distinct_structure(self) -> None:
        maps = {name: load_map(path) for name, path in PATHS.items()}
        self.assertEqual(maps["slider"].identity, maps["keybinding"].identity)
        self.assertEqual({m.structure.collection_kind for m in maps.values()},
                         {"cultist.setting", "cultist.setting.tab"})
        for item in maps.values():
            self.assertEqual((item.voice.trigger, item.voice.command), ("command", "read_collection"))
            self.assertEqual(item.voice.delivery, "supplant")
        lodged = [m for m in discover_maps(ROOT / "blazon/maps") if m.id.startswith("cultist.en.setting")]
        self.assertEqual(len(lodged), 2)

    def test_hover_speaks_and_f4_repeats_the_same_map(self) -> None:
        cases = {
            "slider": ("cultist.settings.slider.hover", "UI Scaling. 100%."),
            "keybinding": ("cultist.settings.keybinding.hover", "Pause / Unpause. Space."),
            "tab": ("cultist.settings.tab.hover", "Sound."),
        }
        for name, (kind, expected) in cases.items():
            with self.subTest(name=name):
                blazon_map = load_map(PATHS[name])
                reader = Reader(blazon_map)
                message = transaction(kind)
                self.assertEqual(reader.apply_transaction(message).status, "applied")
                self.assertEqual(read_line(reader, message), expected)
                repeated = reader.read(Command("command:f4", "read_collection", 0))
                self.assertIsNotNone(repeated.intent)
                self.assertEqual(repeated.intent.text, expected)
                self.assertEqual(repeated.intent.lineage.voice_map, blazon_map.identity)

    def test_unavailable_state_is_spoken_when_grounded(self) -> None:
        blazon_map = load_map(PATHS["slider"])
        reader = Reader(blazon_map)
        message = transaction("cultist.settings.slider.hover", available=0)
        self.assertEqual(reader.apply_transaction(message).status, "applied")
        self.assertEqual(read_line(reader, message), "UI Scaling. 100%. Unavailable.")

    def test_selected_tab_state_is_spoken(self) -> None:
        blazon_map = load_map(PATHS["tab"])
        reader = Reader(blazon_map)
        message = transaction("cultist.settings.tab.hover", selected=1)
        self.assertEqual(reader.apply_transaction(message).status, "applied")
        self.assertEqual(read_line(reader, message), "Sound. Selected.")

    def test_lifetime_end_makes_f4_unavailable(self) -> None:
        blazon_map = load_map(PATHS["keybinding"])
        reader = Reader(blazon_map)
        message = transaction("cultist.settings.keybinding.hover")
        self.assertEqual(reader.apply_transaction(message).status, "applied")
        end = {
            "type": "transaction",
            "schema": "blazon.semantic-pieces/draft-1",
            "source_run": RUN,
            "sequence": 2,
            "transaction_id": RUN + ":transaction:2",
            "operations": [
                {
                    "op": "end_lifetime",
                    "lifetime": {"kind": "settings_hover_instance", "id": RUN + "/hover"},
                }
            ],
        }
        self.assertEqual(reader.apply_transaction(end).status, "applied")
        result = reader.read(Command("command:after-leave", "read_collection", 0))
        self.assertIsNone(result.intent)
        self.assertEqual(result.reason, "unavailable")


if __name__ == "__main__":
    unittest.main()
