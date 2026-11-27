from __future__ import annotations

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from blazon.map_loader import MapLoadError, discover_maps, load_map, load_map_data
from blazon.protocol import Command, TerminalOutcome, TerminalStatus
from blazon.reader import CapabilityView, Reader, UndeclaredVoiceInput
from blazon.structure import StructureBuilder


ROOT = Path(__file__).resolve().parents[1]
MAP_PATH = ROOT / "blazon" / "maps" / "world-of-xeen" / "character-info.json"
FIXTURE_PATH = ROOT / "blazon" / "fixtures" / "xeen-character-info.phase1.json"


def load_fixture() -> dict:
    with FIXTURE_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def outcome(intent, status: TerminalStatus) -> TerminalOutcome:
    return TerminalOutcome(
        status=status,
        utterance_id=intent.lineage.utterance_id,
        batch_id=intent.lineage.batch_id,
        command_id=intent.lineage.command_id,
        trigger_id=intent.lineage.trigger_id,
        cancellation_generation=intent.lineage.cancellation_generation,
    )


class Phase1MapAndReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.blazon_map = load_map(MAP_PATH)
        self.reader = Reader(self.blazon_map)
        self.fixture = load_fixture()
        self.assertEqual(self.reader.apply_transaction(self.fixture).status, "applied")

    def test_structure_preserves_twenty_bound_labels_and_typed_values(self) -> None:
        view = StructureBuilder(self.blazon_map.structure).build(self.reader.store)
        fields = view.data["fields"]
        self.assertEqual(len(fields), 20)
        self.assertEqual(fields["might"]["label"], "Might")
        self.assertEqual(fields["might"]["value"]["integer"], 18)
        self.assertEqual(fields["might"]["label_origin"], "runtime_resource")
        self.assertEqual(fields["party_gems"]["label"], "Gems")
        self.assertEqual(fields["party_gems"]["value"]["integer"], 18)
        self.assertEqual(fields["party_gems"]["label_origin"], "transcription")
        self.assertEqual(fields["condition"]["value"]["code"], "good")
        self.assertEqual(view.data["focus"], {"key": "might", "kind": "field"})

    def test_voice_reads_selected_collection_facts_not_every_available_fact(self) -> None:
        result = self.reader.read(Command("command:read-1", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(
            result.intent.text,
            "Bors. Level 6. Hit Points 43. Spell Points 9. Condition Good. "
            "Armor Class 17. Party Gold 2450. Gems 18. Food 7 days.",
        )
        self.assertNotIn("Might", result.intent.text)
        self.assertNotIn("Experience", result.intent.text)
        trace = result.intent.lineage
        self.assertEqual(trace.source_run, "xeen-test-run-1")
        self.assertEqual(trace.source_sequences, (1,))
        self.assertEqual(trace.command_id, "command:read-1")
        self.assertEqual(trace.cancellation_generation, 0)
        self.assertEqual(len(trace.contributing_pieces), 22)
        self.assertIn("xeen.character-information.label.party_gems", trace.structure)

    def test_scoped_stop_fences_only_the_selected_voice_category(self) -> None:
        with MAP_PATH.open(encoding="utf-8") as handle:
            data = json.load(handle)
        data["voice"]["category"] = "cultist.event"
        data["voice"]["trigger"] = "automatic"
        reader = Reader(load_map_data(data))
        reader.apply_transaction(self.fixture)

        reader.abandon_before(1, "cultist.interaction")
        older = Command("automatic:event", "read_collection", 0)
        event = reader.read(
            older,
            explicit=False,
            trigger_id="transaction:event",
        )
        self.assertIsNotNone(event.intent)
        self.assertEqual(event.intent.category, "cultist.event")
        self.assertEqual(event.intent.lineage.cancellation_generation, 0)

        reader.abandon_before(1, "cultist.event")
        fenced = reader.read(
            older,
            explicit=False,
            trigger_id="transaction:fenced-event",
        )
        self.assertIsNone(fenced.intent)
        self.assertEqual(fenced.reason, "abandoned")

        explicit = reader.read(Command("command:new", "read_collection", 1))
        self.assertIsNotNone(explicit.intent)

    def test_unresolved_unspoken_field_does_not_reject_other_current_evidence(self) -> None:
        reader = Reader(self.blazon_map)
        transaction = deepcopy(self.fixture)
        might = transaction["operations"][1]["pieces"][0]
        might["value"] = {"type": "integer", "display": "unknown"}
        reader.apply_transaction(transaction)
        result = reader.read(Command("command:read-1", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertIn(
            "xeen.character-information.unresolved.might",
            result.intent.lineage.structure,
        )

    def test_unresolved_declared_voice_dependency_makes_rule_unavailable(self) -> None:
        reader = Reader(self.blazon_map)
        transaction = deepcopy(self.fixture)
        hit_points = transaction["operations"][1]["pieces"][10]
        hit_points["value"] = {"type": "integer", "display": "unknown"}
        reader.apply_transaction(transaction)
        result = reader.read(Command("command:read-1", "read_collection", 0))
        self.assertIsNone(result.intent)
        self.assertEqual(result.reason, "unavailable")

    def test_capability_view_refuses_undeclared_input(self) -> None:
        view = StructureBuilder(self.blazon_map.structure).build(self.reader.store)
        capability = CapabilityView(view.data, self.blazon_map.voice.dependencies)
        self.assertEqual(capability.get("fields.level.value.display"), "6")
        with self.assertRaisesRegex(UndeclaredVoiceInput, "undeclared"):
            capability.get("fields.might.value.display")

    def test_map_load_rejects_voice_dependency_not_declared_by_structure(self) -> None:
        with MAP_PATH.open(encoding="utf-8") as handle:
            data = json.load(handle)
        data["voice"]["dependencies"].append("raw.transaction")
        with self.assertRaisesRegex(MapLoadError, "undeclared Structure paths"):
            load_map_data(data)

    def test_occurrence_retention_is_an_explicit_automatic_voice_policy(self) -> None:
        with MAP_PATH.open(encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertFalse(load_map_data(data).voice.retain_occurrence)

        data["voice"]["retain_occurrence"] = "yes"
        with self.assertRaisesRegex(MapLoadError, "retain_occurrence must be boolean"):
            load_map_data(data)

        data["voice"]["retain_occurrence"] = True
        with self.assertRaisesRegex(
            MapLoadError, "retain_occurrence requires an automatic trigger"
        ):
            load_map_data(data)

        data["voice"]["trigger"] = "automatic"
        self.assertTrue(load_map_data(data).voice.retain_occurrence)

    def test_identical_redraw_does_not_repeat_but_a_b_a_speaks(self) -> None:
        command = Command("automatic-placeholder", "read_collection", 0)
        first = self.reader.read(
            command, explicit=False, trigger_id="transaction:1/transition:overview"
        ).intent
        self.reader.terminal(first, outcome(first, TerminalStatus.SPOKEN))

        duplicate_tx = deepcopy(self.fixture)
        self.assertEqual(self.reader.apply_transaction(duplicate_tx).status, "duplicate")
        duplicate = self.reader.read(
            command, explicit=False, trigger_id="transaction:1/retry:overview"
        )
        self.assertIsNone(duplicate.intent)
        self.assertEqual(duplicate.reason, "duplicate")

        b_tx = deepcopy(self.fixture)
        b_tx["sequence"] = 2
        b_tx["transaction_id"] = "xeen-test-run-1:transaction:2"
        b_tx["operations"][0]["pieces"][0]["value"]["text"] = "Ariel"
        self.reader.apply_transaction(b_tx)
        b = self.reader.read(
            command, explicit=False, trigger_id="transaction:2/transition:overview"
        ).intent
        self.assertTrue(b.text.startswith("Ariel."))
        self.reader.terminal(b, outcome(b, TerminalStatus.SPOKEN))

        a_tx = deepcopy(self.fixture)
        a_tx["sequence"] = 3
        a_tx["transaction_id"] = "xeen-test-run-1:transaction:3"
        self.reader.apply_transaction(a_tx)
        a_again = self.reader.read(
            command, explicit=False, trigger_id="transaction:3/transition:overview"
        ).intent
        self.assertTrue(a_again.text.startswith("Bors."))

    def test_a_new_source_run_speaks_what_the_old_run_already_said(self) -> None:
        # Every Caves of Qud process opens its main menu as "qud/ui-list/1".
        # The first applied transaction of a new Source run clears the repeat
        # ledger so the menu speaks when the game restarts on the same runtime.
        command = Command("automatic-placeholder", "read_collection", 0)
        first = self.reader.read(
            command, explicit=False, trigger_id="transaction:1/transition:overview"
        ).intent
        self.reader.terminal(first, outcome(first, TerminalStatus.SPOKEN))

        restarted = deepcopy(self.fixture)
        restarted["source_run"] = "xeen-test-run-2"
        restarted["transaction_id"] = "xeen-test-run-2:transaction:1"
        restarted["sequence"] = 1
        self.assertEqual(self.reader.apply_transaction(restarted).status, "applied")
        again = self.reader.read(
            command, explicit=False, trigger_id="xeen-test-run-2:transaction:1/overview"
        )
        self.assertIsNotNone(again.intent)
        self.assertEqual(again.intent.text, first.text)
        self.reader.terminal(again.intent, outcome(again.intent, TerminalStatus.SPOKEN))

        # Within the new run the ledger is live again: the same restated
        # key is a duplicate as before.
        restated = deepcopy(restarted)
        restated["sequence"] = 2
        restated["transaction_id"] = "xeen-test-run-2:transaction:2"
        self.reader.apply_transaction(restated)
        duplicate = self.reader.read(
            command, explicit=False, trigger_id="xeen-test-run-2:transaction:2/overview"
        )
        self.assertIsNone(duplicate.intent)
        self.assertEqual(duplicate.reason, "duplicate")

    def test_an_old_runs_late_terminal_does_not_touch_the_new_runs_entry(self) -> None:
        # The old run's pending menu utterance is cancelled after the new run
        # records the same scope and key. The new entry must survive so the
        # next restatement stays silent.
        command = Command("automatic-placeholder", "read_collection", 0)
        old = self.reader.read(
            command, explicit=False, trigger_id="transaction:1/transition:overview"
        ).intent

        restarted = deepcopy(self.fixture)
        restarted["source_run"] = "xeen-test-run-2"
        restarted["transaction_id"] = "xeen-test-run-2:transaction:1"
        restarted["sequence"] = 1
        self.reader.apply_transaction(restarted)
        new = self.reader.read(
            command, explicit=False, trigger_id="xeen-test-run-2:transaction:1/overview"
        ).intent
        self.assertIsNotNone(new)
        self.assertEqual(new.semantic_key, old.semantic_key)

        # The old utterance was cancelled by the new one's interrupt.
        self.reader.terminal(old, outcome(old, TerminalStatus.CANCELLED))
        restated = deepcopy(restarted)
        restated["sequence"] = 2
        restated["transaction_id"] = "xeen-test-run-2:transaction:2"
        self.reader.apply_transaction(restated)
        duplicate = self.reader.read(
            command, explicit=False, trigger_id="xeen-test-run-2:transaction:2/overview"
        )
        self.assertIsNone(duplicate.intent)
        self.assertEqual(duplicate.reason, "duplicate")
        self.reader.terminal(new, outcome(new, TerminalStatus.SPOKEN))

    def test_only_terminal_spoken_commits_dedupe(self) -> None:
        command = Command("automatic-placeholder", "read_collection", 0)
        first = self.reader.read(command, explicit=False, trigger_id="trigger:1").intent
        self.reader.terminal(first, outcome(first, TerminalStatus.CANCELLED))
        retry = self.reader.read(command, explicit=False, trigger_id="trigger:2")
        self.assertIsNotNone(retry.intent)

    def _replace_with(self, sequence: int, text: str) -> None:
        tx = deepcopy(self.fixture)
        tx["sequence"] = sequence
        tx["transaction_id"] = f"xeen-test-run-1:transaction:{sequence}"
        tx["operations"][0]["pieces"][0]["value"]["text"] = text
        self.reader.apply_transaction(tx)

    def test_a_move_back_while_the_previous_key_still_speaks_is_not_a_repeat(self) -> None:
        # "Wander" has finished and "Daily" is still playing when Up moves the
        # focus back to "Wander". The most recent key handed to speech is
        # "Daily", so "Wander" speaks. Comparing only with completed speech
        # would drop every other announcement during rapid focus movement.
        command = Command("automatic-placeholder", "read_collection", 0)
        first = self.reader.read(
            command, explicit=False, trigger_id="transaction:1/transition:overview"
        ).intent
        self.reader.terminal(first, outcome(first, TerminalStatus.SPOKEN))

        self._replace_with(2, "Ariel")
        pending = self.reader.read(
            command, explicit=False, trigger_id="transaction:2/transition:overview"
        ).intent
        self.assertTrue(pending.text.startswith("Ariel."))

        self._replace_with(3, "Bors")
        back = self.reader.read(
            command, explicit=False, trigger_id="transaction:3/transition:overview"
        )
        self.assertIsNotNone(back.intent, back.reason)
        self.assertTrue(back.intent.text.startswith("Bors."))
        # The interrupted utterance's late outcome belongs to a key that no
        # longer leads the scope and changes nothing.
        self.reader.terminal(pending, outcome(pending, TerminalStatus.CANCELLED))
        self.reader.terminal(back.intent, outcome(back.intent, TerminalStatus.SPOKEN))
        self._replace_with(4, "Bors")
        again = self.reader.read(
            command, explicit=False, trigger_id="transaction:4/transition:overview"
        )
        self.assertEqual(again.reason, "duplicate")

    def test_an_abandoned_intent_releases_its_pending_key(self) -> None:
        # The speaker handoff raised after the intent was recorded: no
        # terminal will ever arrive. Abandoning it marks the key lost, so the
        # next occurrence speaks instead of being a duplicate forever.
        command = Command("automatic-placeholder", "read_collection", 0)
        first = self.reader.read(
            command, explicit=False, trigger_id="transaction:1/transition:overview"
        )
        self.assertIsNotNone(first.intent)
        self.reader.abandon(first.intent)
        self.reader.abandon(first.intent)  # idempotent
        restated = deepcopy(self.fixture)
        self.reader.apply_transaction(restated)
        again = self.reader.read(
            command, explicit=False, trigger_id="transaction:1/retry:overview"
        )
        self.assertIsNotNone(again.intent, again.reason)

    def test_a_restated_key_is_a_duplicate_while_its_utterance_is_pending(self) -> None:
        # A resync restating the collection arrives before the speaker has
        # finished (or even started) the utterance it already holds.
        command = Command("automatic-placeholder", "read_collection", 0)
        first = self.reader.read(
            command, explicit=False, trigger_id="transaction:1/transition:overview"
        )
        self.assertIsNotNone(first.intent)
        restated = deepcopy(self.fixture)
        self.assertEqual(self.reader.apply_transaction(restated).status, "duplicate")
        again = self.reader.read(
            command, explicit=False, trigger_id="transaction:1/resync:overview"
        )
        self.assertEqual(again.reason, "duplicate")
        # Cancelled before it was heard: the same key may speak once more.
        self.reader.terminal(first.intent, outcome(first.intent, TerminalStatus.CANCELLED))
        retry = self.reader.read(
            command, explicit=False, trigger_id="transaction:1/retry:overview"
        )
        self.assertIsNotNone(retry.intent)

    def test_explicit_read_is_never_suppressed_by_reader_dedupe(self) -> None:
        first = self.reader.read(Command("command:read-1", "read_collection", 0)).intent
        self.reader.terminal(first, outcome(first, TerminalStatus.SPOKEN))
        second = self.reader.read(Command("command:read-2", "read_collection", 0))
        self.assertIsNotNone(second.intent)
        self.assertEqual(second.intent.text, first.text)

    def test_sequence_gap_fails_source_run_and_later_traffic(self) -> None:
        gap = deepcopy(self.fixture)
        gap["sequence"] = 3
        gap["transaction_id"] = "xeen-test-run-1:transaction:3"
        result = self.reader.apply_transaction(gap)
        self.assertEqual((result.status, result.reason), ("rejected", "sequence_gap"))
        self.assertTrue(result.currency_changes)
        self.assertEqual(
            {change.currency for change in result.currency_changes},
            {"invalidated"},
        )
        self.assertEqual(
            self.reader.read(Command("command:read-2", "read_collection", 0)).reason,
            "unavailable",
        )
        later = deepcopy(self.fixture)
        later["sequence"] = 4
        later["transaction_id"] = "xeen-test-run-1:transaction:4"
        self.assertEqual(self.reader.apply_transaction(later).reason, "source_run_unusable")

    def test_source_run_may_join_late_at_its_first_complete_snapshot(self) -> None:
        # A runtime restarted under a running game can meet that Source run in
        # the middle. It can start at the first complete snapshot it receives.
        reader = Reader(self.blazon_map)
        transaction = deepcopy(self.fixture)
        transaction["source_run"] = "joined-late-run"
        transaction["sequence"] = 99
        transaction["transaction_id"] = "joined-late-run:transaction:99"

        result = reader.apply_transaction(transaction)

        self.assertEqual((result.status, result.reason), ("applied", "late_initial_sync"))
        self.assertIsNotNone(reader.read(Command("command:late", "read_collection", 0)).intent)
        following = deepcopy(transaction)
        following["sequence"] = 100
        following["transaction_id"] = "joined-late-run:transaction:100"
        self.assertEqual(reader.apply_transaction(following).status, "applied")
        stale = deepcopy(transaction)
        stale["sequence"] = 1
        stale["transaction_id"] = "joined-late-run:transaction:1"
        self.assertEqual(reader.apply_transaction(stale).reason, "sequence_regression")

    def test_late_joining_run_waits_for_a_snapshot_without_failing(self) -> None:
        # The first datagram after a runtime restart is often an end_lifetime
        # (the pointer left something). That must not poison the run.
        reader = Reader(self.blazon_map)
        ending = {
            "type": "transaction",
            "schema": self.fixture["schema"],
            "source_run": "joined-late-run",
            "sequence": 41,
            "transaction_id": "joined-late-run:transaction:41",
            "operations": [
                {"op": "end_lifetime", "lifetime": {"kind": "dialog_instance", "id": "never-seen"}}
            ],
        }
        result = reader.apply_transaction(ending)
        self.assertEqual((result.status, result.reason), ("rejected", "awaiting_initial_snapshot"))
        snapshot = deepcopy(self.fixture)
        snapshot["source_run"] = "joined-late-run"
        snapshot["sequence"] = 42
        snapshot["transaction_id"] = "joined-late-run:transaction:42"
        self.assertEqual(
            (reader.apply_transaction(snapshot).status, reader.apply_transaction(snapshot).status),
            ("applied", "duplicate"),
        )

    def test_fresh_source_run_snapshot_retires_prior_run_evidence(self) -> None:
        fresh = deepcopy(self.fixture)
        fresh["source_run"] = "xeen-test-run-2"
        fresh["transaction_id"] = "xeen-test-run-2:transaction:1"
        for operation in fresh["operations"]:
            if operation["op"] == "upsert":
                for piece in operation["pieces"]:
                    if piece["kind"] == "character":
                        piece["value"]["text"] = "Archer"
                        piece["lifetime"]["id"] = "xeen-test-run-2"
                    elif piece["kind"] == "focus":
                        piece["id"] = "xeen/character-info/2/focus"
                        piece["lifetime"]["id"] = "xeen/character-info/2"
                        piece["relationships"]["collection"] = (
                            "xeen/character-info/2/fields"
                        )
            elif operation["op"] == "replace":
                operation["collection"]["id"] = "xeen/character-info/2/fields"
                operation["collection"]["lifetime"]["id"] = (
                    "xeen/character-info/2"
                )
                for piece in operation["pieces"]:
                    piece["id"] = piece["id"].replace(
                        "xeen/character-info/1/", "xeen/character-info/2/"
                    )
                    piece["lifetime"]["id"] = "xeen/character-info/2"
                    piece["relationships"]["collection"] = (
                        "xeen/character-info/2/fields"
                    )

        result = self.reader.apply_transaction(fresh)
        read = self.reader.read(Command("command:fresh", "read_collection", 0))

        self.assertEqual(result.status, "applied")
        self.assertTrue(
            any(
                change.currency == "superseded"
                and change.source_run == "xeen-test-run-1"
                for change in result.currency_changes
            )
        )
        self.assertTrue(
            any(
                change.currency == "current"
                and change.source_run == "xeen-test-run-2"
                for change in result.currency_changes
            )
        )
        self.assertIsNotNone(read.intent)
        self.assertTrue(read.intent.text.startswith("Archer."))
        self.assertIsNone(
            self.reader.store.piece("xeen/character-info/1/character/7/field/might")
        )

    def test_run_without_a_snapshot_waits_whether_it_opens_at_one_or_joins_late(
        self,
    ) -> None:
        # There is no earlier state for this run, so an end or standalone
        # subject can open it at sequence 1. A pointer leaving an object while
        # the runtime starts can make a lifetime end its first datagram.
        subject_only = {
            "type": "transaction",
            "schema": "blazon.semantic-pieces/draft-1",
            "source_run": "xeen-test-run-2",
            "transaction_id": "xeen-test-run-2:transaction:1",
            "sequence": 1,
            "operations": [deepcopy(self.fixture["operations"][0])],
        }
        joined_late = {
            **deepcopy(subject_only),
            "sequence": 41,
            "transaction_id": "xeen-test-run-2:transaction:41",
        }

        for name, opening in (("opens at one", subject_only), ("joins late", joined_late)):
            with self.subTest(name=name):
                reader = Reader(self.blazon_map)
                reader.apply_transaction(deepcopy(self.fixture))

                result = reader.apply_transaction(deepcopy(opening))

                self.assertEqual(
                    (result.status, result.reason),
                    ("rejected", "awaiting_initial_snapshot"),
                )
                self.assertFalse(result.currency_changes)
                # Nothing was committed, so the earlier run stays readable
                # until the new one produces the baseline that supersedes it.
                held = reader.read(
                    Command(
                        "command:before-snapshot",
                        "read_collection",
                        0,
                        source_run="xeen-test-run-1",
                    )
                )
                self.assertIsNotNone(held.intent)
                snapshot = deepcopy(self.fixture)
                snapshot["source_run"] = "xeen-test-run-2"
                snapshot["sequence"] = opening["sequence"] + 1
                snapshot["transaction_id"] = (
                    f"xeen-test-run-2:transaction:{snapshot['sequence']}"
                )
                self.assertEqual(reader.apply_transaction(snapshot).status, "applied")
                adopted = reader.read(
                    Command(
                        "command:after-snapshot",
                        "read_collection",
                        0,
                        source_run="xeen-test-run-2",
                    )
                )
                self.assertIsNotNone(adopted.intent)

    def test_malformed_initial_transaction_retires_prior_run_evidence(self) -> None:
        base = {
            "type": "transaction",
            "schema": "blazon.semantic-pieces/draft-1",
            "source_run": "xeen-test-run-2",
            "transaction_id": "xeen-test-run-2:transaction:1",
            "sequence": 1,
            "operations": [{"op": "upsert", "pieces": []}],
        }
        cases = {
            "malformed_operations": base,
            "missing_transaction_id": {
                key: value for key, value in base.items() if key != "transaction_id"
            },
            "invalid_sequence": {**base, "sequence": "one"},
        }

        for name, malformed in cases.items():
            with self.subTest(name=name):
                reader = Reader(self.blazon_map)
                reader.apply_transaction(deepcopy(self.fixture))
                with self.assertRaises(ValueError):
                    reader.apply_transaction(deepcopy(malformed))

                stale = reader.read(
                    Command(
                        "command:delayed-old-run",
                        "read_collection",
                        0,
                        source_run="xeen-test-run-1",
                    )
                )
                self.assertEqual(stale.reason, "unavailable")
                valid_retry = deepcopy(self.fixture)
                valid_retry["source_run"] = "xeen-test-run-2"
                valid_retry["transaction_id"] = "xeen-test-run-2:transaction:1"
                self.assertEqual(
                    reader.apply_transaction(valid_retry).reason,
                    "source_run_unusable",
                )

    def test_rejected_initial_operations_do_not_claim_prior_evidence_expired(self) -> None:
        replacement = next(
            deepcopy(operation)
            for operation in self.fixture["operations"]
            if operation["op"] == "replace"
        )
        operations = {
            "end_lifetime": {
                "op": "end_lifetime",
                "lifetime": {
                    "kind": "dialog_instance",
                    "id": "xeen/character-info/1",
                },
            },
            "replace": replacement,
        }

        for name, operation in operations.items():
            with self.subTest(name=name):
                reader = Reader(self.blazon_map)
                reader.apply_transaction(deepcopy(self.fixture))
                malformed = {
                    "type": "transaction",
                    "schema": "blazon.semantic-pieces/draft-1",
                    "source_run": "xeen-test-run-2",
                    "sequence": 1,
                    "operations": [operation],
                }

                with self.assertRaisesRegex(ValueError, "transaction_id") as caught:
                    reader.apply_transaction(malformed)

                self.assertIsNotNone(caught.exception.failure)
                changes = caught.exception.failure.currency_changes
                self.assertTrue(changes)
                self.assertEqual({change.currency for change in changes}, {"superseded"})

    def test_retired_malformed_run_replay_does_not_retire_current_run(self) -> None:
        reader = Reader(self.blazon_map)
        reader.apply_transaction(deepcopy(self.fixture))
        malformed = {
            "type": "transaction",
            "schema": "blazon.semantic-pieces/draft-1",
            "source_run": "xeen-test-run-2",
            "sequence": 1,
            "operations": [{"op": "upsert", "pieces": []}],
        }
        with self.assertRaises(ValueError):
            reader.apply_transaction(deepcopy(malformed))

        current = deepcopy(self.fixture)
        current["source_run"] = "xeen-test-run-3"
        current["transaction_id"] = "xeen-test-run-3:transaction:1"
        self.assertEqual(reader.apply_transaction(current).status, "applied")

        with self.assertRaises(ValueError):
            reader.apply_transaction(deepcopy(malformed))
        read = reader.read(
            Command(
                "command:current-run",
                "read_collection",
                0,
                source_run="xeen-test-run-3",
            )
        )
        self.assertIsNotNone(read.intent)
        self.assertEqual(read.intent.lineage.source_run, "xeen-test-run-3")

    def test_end_lifetime_removes_collection_and_clears_view(self) -> None:
        ending = {
            "type": "transaction",
            "schema": "blazon.semantic-pieces/draft-1",
            "source_run": "xeen-test-run-1",
            "transaction_id": "xeen-test-run-1:transaction:2",
            "sequence": 2,
            "operations": [
                {
                    "op": "end_lifetime",
                    "lifetime": {
                        "kind": "dialog_instance",
                        "id": "xeen/character-info/1",
                    },
                }
            ],
        }
        applied = self.reader.apply_transaction(ending)
        self.assertTrue(
            any(
                change.currency == "expired"
                and change.kind == "piece"
                and change.lifetime == "xeen/character-info/1"
                for change in applied.currency_changes
            )
        )
        result = self.reader.read(Command("command:read-2", "read_collection", 0))
        self.assertEqual(result.reason, "unavailable")


class MapLodgingTests(unittest.TestCase):
    """The maps directory is the registry: root/<game>/<screen>.json."""

    def setUp(self) -> None:
        with MAP_PATH.open(encoding="utf-8") as handle:
            self.map_data = json.load(handle)

    def _write(self, root: Path, game: str, name: str, data: dict) -> None:
        directory = root / game
        directory.mkdir(exist_ok=True)
        with (directory / name).open("w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def _variant(self, map_id: str, collection_kind: str) -> dict:
        data = deepcopy(self.map_data)
        data["id"] = map_id
        data["structure"]["id"] = f"{map_id}.structure"
        data["structure"]["collection_kind"] = collection_kind
        data["voice"]["id"] = f"{map_id}.read-collection"
        return data

    def test_discovers_lodged_maps_nested_by_game(self) -> None:
        lodged = discover_maps(MAP_PATH.parents[1])
        self.assertEqual(
            [item.identity for item in lodged],
            [
                "cultist.en.button-close@0.3.0",
                "cultist.en.button@0.2.0",
                "cultist.en.card-description@0.2.0",
                "cultist.en.card-expired@0.1.0",
                "cultist.en.card-face-down@0.2.0",
                "cultist.en.card-name@0.2.0",
                "cultist.en.card-transformed@0.1.0",
                "cultist.en.card@0.2.0",
                "cultist.en.connected@0.2.0",
                "cultist.en.ending@0.1.0",
                "cultist.en.event-history-empty@0.1.0",
                "cultist.en.hint@0.2.0",
                "cultist.en.legacy-choice@0.1.0",
                "cultist.en.legacy-description@0.1.0",
                "cultist.en.legacy-preview@0.1.0",
                "cultist.en.menu-list@0.2.0",
                "cultist.en.menu-open@0.3.0",
                "cultist.en.menu-summary@0.2.0",
                "cultist.en.menu-target@0.2.0",
                "cultist.en.resource-recovery@0.1.0",
                "cultist.en.setting-tab@0.2.0",
                "cultist.en.setting@0.2.0",
                "cultist.en.situation-completion@0.1.0",
                "cultist.en.situation-empty-slot@0.2.0",
                "cultist.en.situation-stage@0.1.0",
                "cultist.en.situation-window@0.4.0",
                "cultist.en.tabletop-counter@0.3.0",
                "cultist.en.tabletop-stack@0.2.0",
                "cultist.en.text-window@0.2.0",
                "cultist.en.verb@0.2.0",
                "mm7.en.character-record-entry@0.1.0",
                "mm7.en.character-record-focus@0.1.0",
                "mm7.en.character-record@0.1.0",
                "mm7.en.house-ware-focus@0.1.0",
                "mm7.en.house-wares@0.1.0",
                "mm7.en.message@0.1.0",
                "mm7.en.party-creation-change@0.1.0",
                "mm7.en.party-creation-entry@0.1.0",
                "mm7.en.party-creation-focus@0.1.0",
                "mm7.en.party-creation@0.1.0",
                "mm7.en.popup@0.1.0",
                "mm7.en.portrait-selection-vitals@0.1.0",
                "mm7.en.portrait-vitals@0.1.0",
                "mm7.en.quest-book-entry@0.1.0",
                "mm7.en.quest-book-page-change@0.1.0",
                "mm7.en.quest-book-page@0.1.0",
                "mm7.en.shop-option@0.1.0",
                "mm7.en.shop@0.1.0",
                "mm7.en.status-event@0.1.0",
                "mm7.en.talk-option@0.1.0",
                "mm7.en.talk@0.1.0",
                "mm7.en.under-pointer@0.1.0",
                "qud.en.book@0.1.0",
                "qud.en.coating@0.1.0",
                "qud.en.condition@0.1.0",
                "qud.en.cooking-event@0.1.0",
                "qud.en.cooking-focus@0.1.0",
                "qud.en.cooking-selection@0.1.0",
                "qud.en.cooking@0.1.0",
                "qud.en.hints@0.1.0",
                "qud.en.input-popup@0.1.0",
                "qud.en.log@0.1.0",
                "qud.en.look@0.1.0",
                "qud.en.looker@0.1.0",
                "qud.en.message@0.1.0",
                "qud.en.orientation@0.1.0",
                "qud.en.popup-focus@0.1.0",
                "qud.en.popup-input-change@0.1.0",
                "qud.en.popup-input-controls@0.1.0",
                "qud.en.popup-look@0.1.0",
                "qud.en.popup-option@0.1.0",
                "qud.en.popup@0.1.0",
                "qud.en.tab@0.1.0",
                "qud.en.talk-focus@0.1.0",
                "qud.en.talk-option@0.1.0",
                "qud.en.talk@0.1.0",
                "qud.en.terminal-focus@0.1.0",
                "qud.en.terminal-footer@0.1.0",
                "qud.en.terminal-option@0.1.0",
                "qud.en.terminal@0.1.0",
                "qud.en.tip-quest@0.1.0",
                "qud.en.tip@0.1.0",
                "qud.en.tutorial@0.1.0",
                "qud.en.ui-balance-attributes@0.1.0",
                "qud.en.ui-balance-skills@0.1.0",
                "qud.en.ui-build-summary@0.1.0",
                "qud.en.ui-focus@0.1.0",
                "qud.en.ui-list@0.1.0",
                "qud.en.underfoot@0.1.0",
                "qud.en.vitals@0.1.0",
                "qud.en.world-generation-progress@0.1.0",
                "qud.en.world-generation-read@0.1.0",
                "world-of-xeen.en.phase1@0.1.0",
                "world-of-xeen.en.tavern@0.1.0",
            ],
        )

    def test_rejects_loose_map_at_the_lodging_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (root / "character-info.json").open("w", encoding="utf-8") as handle:
                json.dump(self.map_data, handle)
            with self.assertRaisesRegex(MapLoadError, "nested under a game"):
                discover_maps(root)

    def test_rejects_empty_lodging_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(MapLoadError, "no maps are lodged"):
                discover_maps(Path(directory))

    def test_rejects_duplicate_map_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._write(root, "world-of-xeen", "character-info.json", self.map_data)
            self._write(root, "other-game", "character-info.json", self.map_data)
            with self.assertRaisesRegex(MapLoadError, "already lodged"):
                discover_maps(root)

    def test_rejects_ambiguous_collection_kind_dispatch(self) -> None:
        duplicate_kind = self._variant(
            "world-of-xeen.en.other",
            self.map_data["structure"]["collection_kind"],
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._write(root, "world-of-xeen", "character-info.json", self.map_data)
            self._write(root, "world-of-xeen", "other-screen.json", duplicate_kind)
            with self.assertRaisesRegex(MapLoadError, "dispatch would be ambiguous"):
                discover_maps(root)


class MultiMapDispatchTests(unittest.TestCase):
    """Retained evidence selects the map; no screen registry exists."""

    def setUp(self) -> None:
        with MAP_PATH.open(encoding="utf-8") as handle:
            self.map_data = json.load(handle)
        other = deepcopy(self.map_data)
        other["id"] = "world-of-xeen.en.other-screen"
        other["structure"]["id"] = "xeen.other-screen"
        other["structure"]["collection_kind"] = "xeen.other-screen.fields"
        other["voice"]["id"] = "other-screen.read-collection"
        self.character_map = load_map_data(self.map_data, "<character>")
        self.other_map = load_map_data(other, "<other>")
        self.reader = Reader((self.character_map, self.other_map))

    def _other_fixture(self) -> dict:
        fixture = load_fixture()
        for operation in fixture["operations"]:
            if operation["op"] == "replace":
                operation["collection"]["kind"] = "xeen.other-screen.fields"
        return fixture

    def test_reader_refuses_ambiguous_collection_kinds(self) -> None:
        same_kind = deepcopy(self.map_data)
        same_kind["id"] = "world-of-xeen.en.duplicate-kind"
        with self.assertRaisesRegex(Exception, "ambiguous"):
            Reader((self.character_map, load_map_data(same_kind, "<duplicate>")))

    def test_evidence_selects_the_character_map(self) -> None:
        self.assertEqual(self.reader.apply_transaction(load_fixture()).status, "applied")
        result = self.reader.read(Command("command:read-1", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(
            result.intent.lineage.voice_map, self.character_map.identity
        )
        self.assertEqual(
            result.intent.lineage.voice_rule, self.character_map.voice.id
        )

    def test_evidence_selects_the_other_map(self) -> None:
        self.assertEqual(
            self.reader.apply_transaction(self._other_fixture()).status, "applied"
        )
        result = self.reader.read(Command("command:read-1", "read_collection", 0))
        self.assertIsNotNone(result.intent)
        self.assertEqual(result.intent.lineage.voice_map, self.other_map.identity)
        self.assertEqual(
            result.intent.lineage.voice_rule, "other-screen.read-collection"
        )

    def test_no_matching_evidence_is_unavailable(self) -> None:
        result = self.reader.read(Command("command:read-1", "read_collection", 0))
        self.assertEqual(result.reason, "unavailable")


if __name__ == "__main__":
    unittest.main()
