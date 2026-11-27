"""Typed quest-book maps for Might and Magic VII."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import time
import unittest

from blazon.map_loader import discover_maps, load_map
from blazon.observation import ObservationSession, SessionMetadata
from blazon.protocol import SCHEMA, Command
from blazon.reader import Reader
from blazon.runtime import RuntimeCoordinator
from blazon.speaker import LogBackend, SpeakerServer


ROOT = Path(__file__).resolve().parents[1]
MAPS = ROOT / "blazon" / "maps" / "mm7"
FIXTURE = ROOT / "blazon" / "fixtures" / "mm7-quest-book.phase1.json"
MAP_PATHS = {
    "entry": MAPS / "quest-book-entry.json",
    "page": MAPS / "quest-book-page.json",
    "page_change": MAPS / "quest-book-page-change.json",
}
RUN = "openenroth-mm7:quest-book-test"
TITLE = "Current Quests, 2 quests, page 1 of 1."
PAGE_ONE = (
    "Page 1 of 1. Clean out Castle Harmondale and return to the Butler in "
    "the tavern, On the House, in Harmondale. Retrieve Davrik's Signet "
    "ring from the Bandit Caves in the northeast of Erathia and return it "
    "to Davrik Peladium in Harmondale."
)
PAGE_TWO = "Page 2 of 2. Choose the path of Light."
EMPTY_TITLE = "Current Quests, 0 quests, page 1 of 1."
EMPTY_PAGE = "Page 1 of 1. No current quests."
def observation(events: list[dict], name: str) -> ObservationSession:
    return ObservationSession(
        SessionMetadata(
            target="openenroth-mm7",
            game="mm7",
            build_id="test-build",
            source_version=SCHEMA,
        ),
        diagnostics=events.append,
        session_id=f"session:mm7-quest-book:{name}",
    )




def load_json(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def automatic_line(reader: Reader, transaction: dict) -> str | None:
    triggers = reader.automatic_triggers(transaction)
    if not triggers:
        return None
    blazon_map, collection_id = triggers[0]
    result = reader.read(
        Command(f"automatic:{transaction['sequence']}", blazon_map.voice.command, 0),
        explicit=False,
        trigger_id=transaction["transaction_id"],
        candidates=(blazon_map,),
        collection_id=collection_id,
        collection_sequence=transaction["sequence"],
    )
    return None if result.intent is None else result.intent.text


def second_page(transaction: dict) -> dict:
    result = deepcopy(transaction)
    result["sequence"] = 3
    result["transaction_id"] = f"{RUN}:transaction:3"
    result["operations"] = [result["operations"][1]]
    operation = result["operations"][0]
    new_collection = "mm7/book/quest/1/page_change"
    operation["collection"]["id"] = new_collection
    operation["collection"]["kind"] = "mm7.book.quest.page_change.state"
    pieces = operation["pieces"]
    for piece in pieces:
        piece["id"] = piece["id"].replace("/page/field/", "/page_change/field/")
        piece["relationships"]["collection"] = new_collection
        if piece["key"] == "page":
            piece["value"] = {"type": "integer", "integer": 2, "display": "2"}
        elif piece["key"] == "page_count":
            piece["value"] = {"type": "integer", "integer": 2, "display": "2"}
        elif piece["key"] == "contents":
            piece["value"] = {
                "type": "text",
                "text": "Choose the path of Light.",
                "display": "Choose the path of Light.",
            }
    quest = next(piece for piece in pieces if piece["key"] == "quest_bit/75")
    quest["id"] = "mm7/book/quest/1/page_change/field/quest_bit/99"
    quest["key"] = "quest_bit/99"
    quest["identity"] = {
        "kind": "quest_bit",
        "code": "99",
        "name": "QBIT_LIGHT_PATH",
    }
    quest["value"] = {
        "type": "text",
        "text": "Choose the path of Light.",
        "display": "Choose the path of Light.",
    }
    operation["pieces"] = [
        piece for piece in pieces if not piece["key"].startswith("quest_bit/")
    ] + [quest]
    return result


class QuestBookMapLoadingTests(unittest.TestCase):
    def test_three_book_collection_kinds_are_lodged(self) -> None:
        maps = {item.id: item for item in discover_maps(ROOT / "blazon" / "maps")}
        self.assertEqual(
            {
                maps["mm7.en.quest-book-entry"].structure.collection_kind,
                maps["mm7.en.quest-book-page"].structure.collection_kind,
                maps["mm7.en.quest-book-page-change"].structure.collection_kind,
            },
            {
                "mm7.book.quest.entry.state",
                "mm7.book.quest.page.state",
                "mm7.book.quest.page_change.state",
            },
        )

    def test_entry_queues_the_page_while_page_change_stays_automatic(self) -> None:
        maps = {name: load_map(path) for name, path in MAP_PATHS.items()}
        self.assertEqual(
            (maps["entry"].voice.trigger, maps["entry"].voice.command),
            ("automatic", "quest_book_entry"),
        )
        followup = maps["entry"].voice.automatic_followup
        self.assertIsNotNone(followup)
        self.assertEqual(
            (followup.map_id, followup.delivery),
            ("mm7.en.quest-book-page", "queue_no_repeat"),
        )
        self.assertEqual(
            (maps["page"].voice.trigger, maps["page"].voice.command),
            ("command", "read_collection"),
        )
        self.assertEqual(maps["page"].voice.delivery, "interrupt_no_repeat")
        self.assertIn(
            "queue_no_repeat",
            Reader(tuple(maps.values())).deliveries,
        )
        self.assertEqual(
            (maps["page_change"].voice.trigger, maps["page_change"].voice.command),
            ("automatic", "quest_book_page_change"),
        )


class QuestBookReadingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.maps = {name: load_map(path) for name, path in MAP_PATHS.items()}
        self.fixture = load_json(FIXTURE)
        self.reader = Reader(tuple(self.maps.values()))

    def apply_entry(self) -> None:
        for transaction in self.fixture:
            self.assertEqual(self.reader.apply_transaction(transaction).status, "applied")

    def test_entry_speaks_once_and_f4_reads_both_captured_quests(self) -> None:
        page, entry = self.fixture
        self.assertEqual(self.reader.apply_transaction(page).status, "applied")
        self.assertEqual(automatic_line(self.reader, page), None)
        self.assertEqual(self.reader.apply_transaction(entry).status, "applied")
        self.assertEqual(
            automatic_line(self.reader, entry),
            TITLE,
        )

        result = self.reader.read(Command("command:f4", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(result.intent.text, PAGE_ONE)

    def test_entry_inflects_zero_one_and_many_quests(self) -> None:
        entry = self.fixture[1]
        for count, display in ((0, "0 quests"), (1, "1 quest"), (2, "2 quests")):
            with self.subTest(count=count):
                transaction = deepcopy(entry)
                count_piece = next(
                    piece
                    for piece in transaction["operations"][1]["pieces"]
                    if piece["key"] == "count"
                )
                count_piece["value"] = {
                    "type": "integer",
                    "integer": count,
                    "display": display,
                }
                reader = Reader(tuple(self.maps.values()))
                self.assertEqual(reader.apply_transaction(transaction).status, "applied")
                self.assertEqual(
                    automatic_line(reader, transaction),
                    f"Current Quests, {display}, page 1 of 1.",
                )

    def test_quest_members_keep_table_order_and_quest_bit_identity(self) -> None:
        pieces = self.fixture[0]["operations"][1]["pieces"]
        quests = [piece for piece in pieces if piece["key"].startswith("quest_bit/")]
        self.assertEqual([piece["identity"] for piece in quests], [
            {"kind": "quest_bit", "code": "75"},
            {"kind": "quest_bit", "code": "157"},
        ])
        self.assertTrue(quests[0]["value"]["text"].startswith("Clean out Castle Harmondale"))
        self.assertTrue(quests[1]["value"]["text"].startswith("Retrieve Davrik's Signet ring"))

    def test_page_change_speaks_the_new_page_and_retains_named_identity(self) -> None:
        self.apply_entry()
        changed = second_page(self.fixture[0])
        self.assertEqual(self.reader.apply_transaction(changed).status, "applied")
        self.assertEqual(automatic_line(self.reader, changed), PAGE_TWO)
        quest = next(piece for piece in changed["operations"][0]["pieces"] if piece["key"] == "quest_bit/99")
        self.assertEqual(quest["identity"]["name"], "QBIT_LIGHT_PATH")

    def test_empty_log_says_so(self) -> None:
        page = deepcopy(self.fixture[0])
        page["operations"][1]["pieces"] = [
            piece
            for piece in page["operations"][1]["pieces"]
            if not piece["key"].startswith("quest_bit/")
        ]
        contents = next(piece for piece in page["operations"][1]["pieces"] if piece["key"] == "contents")
        contents["value"] = {"type": "text", "text": "No current quests.", "display": "No current quests."}
        self.assertEqual(self.reader.apply_transaction(page).status, "applied")
        result = self.reader.read(Command("command:empty", "read_collection", 0))
        self.assertEqual(result.intent.text, "Page 1 of 1. No current quests.")

    def test_leaving_the_book_expires_entry_page_and_page_change(self) -> None:
        self.apply_entry()
        changed = second_page(self.fixture[0])
        self.assertEqual(self.reader.apply_transaction(changed).status, "applied")
        end = {
            "type": "transaction",
            "schema": self.fixture[0]["schema"],
            "source_run": RUN,
            "sequence": 4,
            "transaction_id": f"{RUN}:transaction:4",
            "operations": [{
                "op": "end_lifetime",
                "lifetime": {"kind": "book_instance", "id": "mm7/book/quest/1"},
            }],
        }
        self.assertEqual(self.reader.apply_transaction(end).status, "applied")
        result = self.reader.read(Command("command:after-leave", "read_collection", 0))
        self.assertIsNone(result.intent)
        self.assertEqual(result.reason, "unavailable")

    def test_book_ends_portrait_hover_before_f4_chooses_the_page(self) -> None:
        reader = Reader(discover_maps(ROOT / "blazon" / "maps"))
        portrait = load_json(ROOT / "blazon" / "fixtures" / "mm7-portrait-vitals.phase1.json")
        portrait["source_run"] = RUN
        portrait["transaction_id"] = f"{RUN}:transaction:1"
        portrait["operations"] = portrait["operations"][:2]
        for piece in portrait["operations"][0]["pieces"]:
            piece["lifetime"]["id"] = RUN
        self.assertEqual(reader.apply_transaction(portrait).status, "applied")

        for sequence, original in enumerate(self.fixture, start=2):
            transaction = deepcopy(original)
            transaction["sequence"] = sequence
            transaction["transaction_id"] = f"{RUN}:transaction:{sequence}"
            for operation in transaction["operations"]:
                for piece in operation.get("pieces", []):
                    if piece["lifetime"]["kind"] == "game_session":
                        piece["lifetime"]["id"] = RUN
            self.assertEqual(reader.apply_transaction(transaction).status, "applied")

        obscured = reader.read(Command("command:before-book-hover-end", "read_collection", 0))
        self.assertEqual(obscured.intent.lineage.voice_map, "mm7.en.portrait-vitals@0.1.0")
        end_hover = {
            "type": "transaction",
            "schema": self.fixture[0]["schema"],
            "source_run": RUN,
            "sequence": 4,
            "transaction_id": f"{RUN}:transaction:4",
            "operations": [{
                "op": "end_lifetime",
                "lifetime": {
                    "kind": "portrait_hover_instance",
                    "id": "mm7/portrait-hover/1",
                },
            }],
        }
        self.assertEqual(reader.apply_transaction(end_hover).status, "applied")
        result = reader.read(Command("command:after-book-hover-end", "read_collection", 0))
        self.assertEqual(result.intent.lineage.voice_map, "mm7.en.quest-book-page@0.1.0")


class QuestBookRuntimeTests(unittest.TestCase):
    def test_entry_then_f4_then_page_turn_all_reach_the_speaker(self) -> None:
        fixture = load_json(FIXTURE)
        maps = tuple(load_map(path) for path in MAP_PATHS.values())
        events: list[dict] = []
        with tempfile.TemporaryDirectory() as directory:
            backend = LogBackend()
            server = SpeakerServer(Path(directory) / "speaker.sock", backend)
            server.start()
            coordinator = RuntimeCoordinator(
                Reader(maps),
                server.socket_path,
                observation=observation(events, "full"),
            )
            try:
                for transaction in fixture:
                    coordinator.handle(transaction)
                self.wait_for_records(backend, 2)
                self.wait_for_terminals(events, 2)
                self.assertEqual(
                    [record["text"] for record in backend.records],
                    [TITLE, PAGE_ONE],
                )
                triggers = [
                    event for event in events if event["type"] == "automatic_trigger"
                ]
                self.assertEqual(
                    [
                        (event["voice_map"], event["cause"], event["source_sequence"])
                        for event in triggers
                    ],
                    [
                        (maps[0].identity, "replace", 2),
                        (maps[1].identity, "automatic_followup", 2),
                    ],
                )
                self.assertEqual(triggers[1]["collection_sequence"], 1)

                coordinator.handle(
                    {
                        "type": "input",
                        "action": "read_collection",
                        "source_run": RUN,
                        "input_id": f"{RUN}:input:f4",
                    }
                )
                self.wait_for_records(backend, 3)
                self.wait_for_terminals(events, 3)
                self.assertEqual(backend.records[-1]["text"], PAGE_ONE)

                coordinator.handle(second_page(fixture[0]))
                self.wait_for_records(backend, 4)
                self.wait_for_terminals(events, 4)
                self.assertEqual(backend.records[-1]["text"], PAGE_TWO)
            finally:
                coordinator.close()
                server.close()

        terminals = [
            event for event in events if event["type"] == "utterance_terminal"
        ]
        self.assertEqual(
            [event["trace"]["terminal_status"] for event in terminals],
            ["spoken"] * 4,
        )
        self.assertEqual([event["accepted"] for event in terminals], [True] * 4)

    def test_empty_entry_says_no_current_quests_once(self) -> None:
        fixture = deepcopy(load_json(FIXTURE))
        page, entry = fixture
        page_pieces = page["operations"][1]["pieces"]
        page["operations"][1]["pieces"] = [
            piece
            for piece in page_pieces
            if not piece["key"].startswith("quest_bit/")
        ]
        contents = next(
            piece
            for piece in page["operations"][1]["pieces"]
            if piece["key"] == "contents"
        )
        contents["value"] = {
            "type": "text",
            "text": "No current quests.",
            "display": "No current quests.",
        }
        count = next(
            piece
            for piece in entry["operations"][1]["pieces"]
            if piece["key"] == "count"
        )
        count["value"] = {
            "type": "integer",
            "integer": 0,
            "display": "0 quests",
        }

        maps = tuple(load_map(path) for path in MAP_PATHS.values())
        events: list[dict] = []
        with tempfile.TemporaryDirectory() as directory:
            backend = LogBackend()
            server = SpeakerServer(Path(directory) / "speaker.sock", backend)
            server.start()
            coordinator = RuntimeCoordinator(
                Reader(maps),
                server.socket_path,
                observation=observation(events, "empty"),
            )
            try:
                for transaction in fixture:
                    coordinator.handle(transaction)
                self.wait_for_records(backend, 2)
                self.wait_for_terminals(events, 2)
            finally:
                coordinator.close()
                server.close()

        texts = [record["text"] for record in backend.records]
        self.assertEqual(texts, [EMPTY_TITLE, EMPTY_PAGE])
        self.assertEqual(" ".join(texts).count("No current quests."), 1)
        terminals = [
            event for event in events if event["type"] == "utterance_terminal"
        ]
        self.assertEqual(
            [event["trace"]["terminal_status"] for event in terminals],
            ["spoken"] * 2,
        )

    def wait_for_records(self, backend: LogBackend, count: int) -> None:
        deadline = time.monotonic() + 3
        while len(backend.records) < count and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(backend.records), count)

    def wait_for_terminals(self, events: list[dict], count: int) -> None:
        deadline = time.monotonic() + 3
        while (
            len([event for event in events if event["type"] == "utterance_terminal"])
            < count
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        self.assertEqual(
            len([event for event in events if event["type"] == "utterance_terminal"]),
            count,
        )


if __name__ == "__main__":
    unittest.main()
