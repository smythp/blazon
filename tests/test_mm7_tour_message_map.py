"""Margaret the Docent's no-topic tour message."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from blazon.map_loader import load_map
from blazon.protocol import Command
from blazon.reader import Reader
from blazon.runtime import RuntimeCoordinator
from blazon.speaker import LogBackend, SpeakerServer


ROOT = Path(__file__).resolve().parents[1]
MAP_PATH = ROOT / "blazon" / "maps" / "mm7" / "talk.json"
FIXTURE = ROOT / "blazon" / "fixtures" / "mm7-tour-message.phase1.json"
BODY = (
    "Welcome to Emerald Island.  I will be your guide during your stay here.  "
    "From time to time I will appear to tell you about something you're about "
    "to see to help you understand your New World.  If you tire of my messages "
    "(I won't be offended if you do), just click on my portrait to talk to me "
    "then click on 'Tour Off' to silence me."
)
EXPECTED = f"Margaret the Docent. {BODY} Options: Close."


class TourMessageReadingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.blazon_map = load_map(MAP_PATH)
        self.reader = Reader(self.blazon_map)
        with FIXTURE.open(encoding="utf-8") as handle:
            self.fixture = json.load(handle)
        self.assertEqual(self.reader.apply_transaction(self.fixture).status, "applied")

    def test_entry_speaks_name_body_and_close_once(self) -> None:
        triggers = self.reader.automatic_triggers(self.fixture)
        self.assertEqual(len(triggers), 1)
        blazon_map, collection_id = triggers[0]
        result = self.reader.read(
            Command("automatic:tour", blazon_map.voice.command, 0),
            explicit=False,
            trigger_id=self.fixture["transaction_id"],
            candidates=(blazon_map,),
            collection_id=collection_id,
            collection_sequence=self.fixture["sequence"],
        )

        self.assertIsNotNone(result.intent)
        self.assertEqual(result.intent.text, EXPECTED)
        self.assertEqual(result.intent.text.count("Margaret the Docent"), 1)
        self.assertNotIn("Exit", result.intent.text)

    def test_f4_repeats_the_complete_message(self) -> None:
        result = self.reader.read(Command("command:f4", "read_collection", 0))

        self.assertIsNotNone(result.intent)
        self.assertEqual(result.intent.text, EXPECTED)

    def test_exact_fixture_reaches_speaker_automatically_and_on_f4(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            backend = LogBackend()
            with SpeakerServer(Path(directory) / "speaker.sock", backend) as speaker:
                coordinator = RuntimeCoordinator(
                    Reader(self.blazon_map), speaker.socket_path
                )
                try:
                    coordinator.handle(self.fixture)
                    self.wait_for_records(backend, 1)
                    coordinator.handle(
                        {
                            "type": "input",
                            "action": "read_collection",
                            "source_run": self.fixture["source_run"],
                            "input_id": f"{self.fixture['source_run']}:input:f4",
                        }
                    )
                    self.wait_for_records(backend, 2)
                finally:
                    coordinator.close()

        self.assertEqual(
            backend.records,
            [
                {"text": EXPECTED, "category": "dialogue"},
                {"text": EXPECTED, "category": "dialogue"},
            ],
        )

    def wait_for_records(self, backend: LogBackend, count: int) -> None:
        deadline = time.monotonic() + 2
        while len(backend.records) < count and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(backend.records), count)


if __name__ == "__main__":
    unittest.main()
