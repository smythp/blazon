"""The Caves of Qud maps, driven by the mod's mirrored wire traffic.

The C# mod under tools/qud/mod is the Source; tools/qud/listen.py holds
BridgeMirror, a method-for-method port of its emission logic, and the fixtures
under blazon/fixtures/qud-*.phase1.json are that mirror's output (regenerate
with `python3 tools/qud/listen.py --write-fixtures`). These tests replay the
fixtures through the real runtime and Speaker. Talk collections carry the
conversation page. A modal opened over it emits its own popup collections.
After opening, focus emits only when it changes.
"""

from __future__ import annotations

import importlib.util
import json
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path

from blazon.map_loader import discover_maps, load_map
from blazon.observation import ObservationSession, SessionMetadata
from blazon.protocol import SCHEMA, Command, TerminalStatus
from blazon.reader import Reader
from blazon.runtime import RuntimeCoordinator
from blazon.speaker import LogBackend, SpeakerServer

from tests.test_mm7_runtime import BlockingBackend


ROOT = Path(__file__).resolve().parents[1]
MAPS_ROOT = ROOT / "blazon" / "maps"
QUD_MAPS = MAPS_ROOT / "qud"
FIXTURES = ROOT / "blazon" / "fixtures"

_spec = importlib.util.spec_from_file_location(
    "qud_listen", ROOT / "tools" / "qud" / "listen.py"
)
qud_listen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(qud_listen)

RUN = qud_listen.FIXTURE_RUN
FALLBACK = "Nothing to read here yet."

POPUP_BODY = "On the 5th of Nivvun Ut, you arrived at Joppa."
LOOK_ONE = "snapjaw scavenger. Injured. Hostile. Easy. Froth clings to the matted fur of a dogged hominid."
LOOK_TWO = "bronze door. A door wrought of bronze."
TALK_ONE = "Mehmet, warden of Joppa. Live and drink, stranger."
TALK_TWO = "Mehmet, warden of Joppa. This is Joppa, jewel of the watervine."


def qud_maps() -> tuple:
    return tuple(load_map(path) for path in sorted(QUD_MAPS.glob("*.json")))


def fixture(name: str) -> list[dict]:
    with (FIXTURES / f"{name}.phase1.json").open(encoding="utf-8") as handle:
        return json.load(handle)


def transaction_id(sequence: int) -> str:
    return f"{RUN}:transaction:{sequence}"


def command_id(number: int) -> str:
    return f"command:{RUN}:input:{number}"


class Recorder:
    """Every runtime event, in publisher order."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.condition = threading.Condition()

    def __call__(self, event: dict) -> None:
        with self.condition:
            self.events.append(dict(event))
            self.condition.notify_all()

    def wait_for(self, timeout: float = 3.0, **fields) -> dict:
        deadline = time.monotonic() + timeout
        with self.condition:
            while True:
                for event in self.events:
                    if all(event.get(key) == value for key, value in fields.items()):
                        return event
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"missing {fields!r}; events={self.events!r}")
                self.condition.wait(remaining)

    def of(self, kind: str) -> list[dict]:
        with self.condition:
            return [event for event in self.events if event.get("type") == kind]


class QudMapLoadTests(unittest.TestCase):
    def test_every_qud_map_loads_with_the_mod_collection_kinds(self) -> None:
        # Match the kind strings in tools/qud/mod/blazon/BlazonBridge.cs exactly,
        # including the .state suffix.
        loaded = qud_maps()

        self.assertEqual(
            {blazon_map.id: blazon_map.structure.collection_kind for blazon_map in loaded},
            {
                "qud.en.book": "qud.book.state",
                "qud.en.ui-build-summary": "qud.build-summary.state",
                "qud.en.world-generation-progress": "qud.world-generation.progress.state",
                "qud.en.world-generation-read": "qud.world-generation.state",
                "qud.en.coating": "qud.coating.state",
                "qud.en.cooking": "qud.cooking.state",
                "qud.en.cooking-event": "qud.cooking.event.state",
                "qud.en.cooking-focus": "qud.cooking.focus.state",
                "qud.en.cooking-selection": "qud.cooking.selection.state",
                "qud.en.condition": "qud.condition.state",
                "qud.en.hints": "qud.hints.state",
                "qud.en.log": "qud.log.state",
                "qud.en.look": "qud.look.state",
                "qud.en.message": "qud.message.state",
                "qud.en.input-popup": "qud.popup.input.state",
                "qud.en.popup": "qud.popup.state",
                "qud.en.popup-look": "qud.popup.look.state",
                "qud.en.popup-focus": "qud.popup.focus.state",
                "qud.en.popup-input-change": "qud.popup.input.change.state",
                "qud.en.popup-input-controls": "qud.popup.input.controls.state",
                "qud.en.popup-option": "qud.popup.option.state",
                "qud.en.talk": "qud.talk.state",
                "qud.en.talk-focus": "qud.talk.focus.state",
                "qud.en.talk-option": "qud.talk.option.state",
                "qud.en.terminal": "qud.terminal.state",
                "qud.en.terminal-focus": "qud.terminal.focus.state",
                "qud.en.terminal-footer": "qud.terminal.footer.state",
                "qud.en.terminal-option": "qud.terminal.option.state",
                "qud.en.tab": "qud.tab.state",
                "qud.en.orientation": "qud.orientation.state",
                "qud.en.underfoot": "qud.here.state",
                "qud.en.vitals": "qud.vitals.state",
                "qud.en.looker": "qud.cursor.state",
                "qud.en.tutorial": "qud.tutorial.state",
                "qud.en.tip": "qud.ui-detail.state",
                "qud.en.tip-quest": "qud.quest.state",
                "qud.en.ui-balance-skills": "qud.skill-points.state",
                "qud.en.ui-balance-attributes": "qud.attribute-points.state",
                "qud.en.ui-focus": "qud.ui-focus.state",
                "qud.en.ui-list": "qud.ui-list.state",
            },
        )
        subjects = {
            blazon_map.id: blazon_map.structure.subject_kind for blazon_map in loaded
        }
        self.assertEqual(subjects.pop("qud.en.look"), "pointer")
        self.assertEqual(subjects.pop("qud.en.looker"), "pointer")
        self.assertEqual(set(subjects.values()), {"game"})
        for blazon_map in loaded:
            self.assertFalse(blazon_map.structure.focus_required, blazon_map.id)

    def test_ui_list_role_provenance_names_every_character_sheet_role(self) -> None:
        raw = json.loads(
            (ROOT / "blazon" / "maps" / "qud" / "ui-list.json").read_text(
                encoding="utf-8"
            )
        )
        role = next(
            field for field in raw["structure"]["fields"] if field["key"] == "role"
        )
        basis = role["provenance"]["basis"]
        for name in (
            "attributes-primary", "attributes-secondary",
            "attributes-resistances", "mutations", "effects", "skills",
            "tinkering", "quests", "reputation", "journal", "message-log",
            "abilities",
        ):
            self.assertIn(name, basis, name)

    def test_option_maps_carry_one_collection_of_count_and_option_fields(self) -> None:
        # Choices are option_0..option_N fields plus a count in one options
        # collection per page. The store keeps a single live collection per
        # kind, so per-choice instances would displace each other. Voice
        # can depend only on fields
        # every instance carries, because the template language has no
        # iteration (voice.bounded_iterations is parsed but consumed by
        # nothing) and an unresolved dependency silences the map. For popups
        # those fields include the authoritative selection triple. A talk page
        # has no authoritative initial selection at Prepare time, so its map
        # anchors on count and option_0.
        popup = next(m for m in qud_maps() if m.id == "qud.en.popup-option")
        self.assertEqual(
            [field.key for field in popup.structure.fields],
            ["count", "selected_index", "selected_position", "selected_label"]
            + [f"option_{i}" for i in range(10)],
        )
        self.assertEqual(
            popup.voice.dependencies,
            frozenset(
                {
                    "collection.lifetime",
                    "fields.count.value.display",
                    "fields.count.value.integer",
                    "fields.selected_index.value.integer",
                    "fields.selected_label.value.display",
                    "fields.selected_label.value.text",
                    "fields.selected_position.value.display",
                }
            ),
        )
        terminal = next(m for m in qud_maps() if m.id == "qud.en.terminal-option")
        self.assertEqual(
            [field.key for field in terminal.structure.fields],
            ["count", "selected_index", "selected_position", "selected_label"]
            + [f"option_{i}" for i in range(10)],
        )
        self.assertEqual(
            terminal.voice.dependencies,
            frozenset(
                {
                    "collection.lifetime",
                    "fields.count.value.display",
                    "fields.count.value.integer",
                    "fields.selected_index.value.integer",
                    "fields.selected_label.value.display",
                    "fields.selected_label.value.text",
                    "fields.selected_position.value.display",
                }
            ),
        )
        talk = next(m for m in qud_maps() if m.id == "qud.en.talk-option")
        self.assertEqual(
            [field.key for field in talk.structure.fields],
            ["count"] + [f"option_{i}" for i in range(10)]
            + ["first_is_ellipsis", "sole_is_ellipsis"],
        )
        self.assertEqual(
            talk.voice.dependencies,
            frozenset(
                {
                    "collection.lifetime",
                    "fields.count.value.display",
                    "fields.count.value.integer",
                    "fields.option_0.value.display",
                    "fields.option_0.value.text",
                    "fields.first_is_ellipsis.value.integer",
                    "fields.sole_is_ellipsis.value.integer",
                }
            ),
        )

    def test_popup_input_maps_separate_current_read_from_value_changes(self) -> None:
        maps = {item.id: item for item in qud_maps()}
        current = maps["qud.en.input-popup"]
        change = maps["qud.en.popup-input-change"]
        controls = maps["qud.en.popup-input-controls"]
        control_keys = ["submit_label", "submit_key", "cancel_label", "cancel_key"]
        self.assertEqual(
            [field.key for field in current.structure.fields],
            ["prompt", "value", "numeric", "empty", "controls",
             "controls_if_empty"] + control_keys,
        )
        # Edits stay value-only: the change sibling names no control.
        self.assertEqual(
            [field.key for field in change.structure.fields],
            ["value", "numeric", "empty"],
        )
        self.assertEqual(
            [field.key for field in controls.structure.fields],
            ["controls"] + control_keys,
        )
        self.assertEqual(
            (current.voice.trigger, current.voice.command, current.voice.delivery),
            ("command", "read_collection", "interrupt_no_repeat"),
        )
        self.assertEqual(
            (change.voice.trigger, change.voice.command, change.voice.delivery),
            ("automatic", "popup_input_change", "supplant"),
        )
        # The controls queue behind the opening value in its own category, so
        # the first edit's supplant cuts them too; they never answer F4.
        self.assertEqual(
            (controls.voice.trigger, controls.voice.command, controls.voice.delivery),
            ("automatic", "popup_input_controls", "queue"),
        )
        self.assertEqual(change.voice.category, "popup-input")
        self.assertEqual(controls.voice.category, "popup-input")
        self.assertEqual(
            [(variant.when_path, variant.when_equals)
             for variant in change.voice.variants],
            [("fields.empty.value.integer", 1)],
        )
        # Empty-value reads are selected first through their conjunction
        # (-1 for any nonempty value), then the nonempty reads by the mask.
        self.assertEqual(
            [(variant.id, variant.when_path, variant.when_equals)
             for variant in current.voice.variants],
            [
                ("empty-both", "fields.controls_if_empty.value.integer", 3),
                ("empty-submit", "fields.controls_if_empty.value.integer", 1),
                ("empty-cancel", "fields.controls_if_empty.value.integer", 2),
                ("empty", "fields.controls_if_empty.value.integer", 0),
                ("submit", "fields.controls.value.integer", 1),
                ("cancel", "fields.controls.value.integer", 2),
                ("no-controls", "fields.controls.value.integer", 0),
            ],
        )
        self.assertEqual(
            [(variant.when_path, variant.when_equals)
             for variant in controls.voice.variants],
            [("fields.controls.value.integer", 1),
             ("fields.controls.value.integer", 2)],
        )

    def test_popup_input_number_flag_does_not_claim_digit_filtering(self) -> None:
        # numeric means a number was asked for (askingNumber or a numeric TMP
        # content type). The trade prompt asks through AskNumberAsync with no
        # RestrictChars, so the field stays Standard and keeps letters.
        maps = {item.id: item for item in qud_maps()}
        for map_id in ("qud.en.input-popup", "qud.en.popup-input-change"):
            with self.subTest(map_id=map_id):
                numeric = next(
                    field for field in maps[map_id].structure.fields
                    if field.key == "numeric"
                )
                self.assertEqual(numeric.supplied_label, "Number requested")
                basis = numeric.provenance["basis"]
                self.assertIn("does not mean the field accepts only digits", basis)
                self.assertIn("TradeScreen.HandleTradeSome", basis)
                self.assertNotIn("Numeric field", json.dumps(numeric.provenance))

    def test_singleton_variants_speak_the_label_without_positional_noise(self) -> None:
        # A typed variant guarded on count == 1 speaks just the label for a
        # one-choice page. The map handles the wording.
        expectations = {
            "qud.en.popup-option": "{fields.selected_label.value.display}",
            "qud.en.terminal-option": "{fields.selected_label.value.display}",
            "qud.en.talk-option": "{fields.option_0.value.display}",
            "qud.en.ui-list": (
                "{fields.heading.value.display}. "
                "{fields.selected_label.value.display}"
            ),
        }
        for map_id, render in expectations.items():
            raw_name = map_id.split(".")[-1]
            raw = json.loads(
                (QUD_MAPS / f"{raw_name}.json").read_text(encoding="utf-8")
            )
            variants = [v for v in raw["voice"]["variants"]
                        if v["id"] == "singleton"]
            self.assertEqual(len(variants), 1, map_id)
            self.assertEqual(
                variants[0]["when"],
                {"path": "fields.count.value.integer", "equals": 1},
                map_id,
            )
            self.assertEqual(variants[0]["render"], render, map_id)

    def test_qud_maps_lodge_beside_the_other_games(self) -> None:
        lodged = {blazon_map.id for blazon_map in discover_maps(MAPS_ROOT)}

        self.assertLessEqual(
            {
                "qud.en.look",
                "qud.en.message",
                "qud.en.popup",
                "qud.en.popup-focus",
                "qud.en.popup-option",
                "qud.en.talk",
                "qud.en.talk-focus",
                "qud.en.talk-option",
                "qud.en.terminal",
                "qud.en.terminal-focus",
                "qud.en.terminal-footer",
                "qud.en.terminal-option",
            },
            lodged,
        )
        self.assertIn("mm7.en.message", lodged)

    def test_the_read_key_prefers_look_popup_talk_then_tutorial_and_lists(self) -> None:
        # An explicit read picks the first map that builds in identity order,
        # so the transient tooltip wins over the modal popup, the popup over
        # the conversation, and those over the tutorial coach mark and the
        # semantic lists. The entry's description (live only for an entry
        # that has one) answers before the coach mark. A long label can delay
        # a queued description until the next key press cuts it off. The
        # coach mark also speaks on its own, but a list opening in the same
        # frame can interrupt it. F4 can repeat the instruction.
        # focus (the current highlight, change-only), and the list (whose
        # selection triple is the opening state). The
        # never-ending message stream never answers the read key at all: its
        # last instance would shadow every screen. The book page sorts
        # first of all: the reader is modal, so while a page is open it is
        # the only thing the read key can mean. A Quests-tab row's origin
        # and objectives take the description's place and rank beside it.
        # The sheet's saved point balances rank below the row detail and
        # the coach mark but above the focus and the list, so F4 keeps the
        # focused row's description and reaches a balance only without one.
        reader = Reader(qud_maps())

        self.assertEqual(
            [
                blazon_map.id
                for blazon_map in reader.maps
                if blazon_map.voice.command == "read_collection"
            ],
            [
                "qud.en.book",
                "qud.en.cooking",
                "qud.en.input-popup",
                "qud.en.look",
                "qud.en.looker",
                "qud.en.popup-look",
                "qud.en.popup",
                "qud.en.talk",
                "qud.en.terminal",
                "qud.en.tip-quest",
                "qud.en.tip",
                "qud.en.tutorial",
                "qud.en.ui-balance-attributes",
                "qud.en.ui-balance-skills",
                "qud.en.ui-build-summary",
                "qud.en.ui-focus",
                "qud.en.ui-list",
                "qud.en.underfoot",
                "qud.en.world-generation-read",
            ],
        )

    def test_deliveries_follow_the_brief(self) -> None:
        deliveries = {
            blazon_map.id: blazon_map.voice.delivery for blazon_map in qud_maps()
        }

        self.assertEqual(deliveries["qud.en.message"], "supplant")
        # Browsing a pickup crosses list openings, list focus, the item's
        # action popup and its focus; every one of them cuts whatever is
        # speaking, identical text included. Each is a new lifetime or a
        # changed index:label. Reader suppresses unchanged restatements,
        # so Speaker can interrupt even when the new text is identical.
        self.assertEqual(deliveries["qud.en.popup"], "interrupt")
        self.assertEqual(deliveries["qud.en.popup-focus"], "interrupt")
        self.assertEqual(deliveries["qud.en.popup-option"], "queue_no_repeat")
        self.assertEqual(deliveries["qud.en.input-popup"], "interrupt_no_repeat")
        self.assertEqual(deliveries["qud.en.popup-input-change"], "supplant")
        self.assertEqual(deliveries["qud.en.popup-input-controls"], "queue")
        self.assertEqual(deliveries["qud.en.talk-option"], "queue_no_repeat")
        # The ingredient picker follows the popup's shape: its events and
        # focus cut what is speaking, its settled selection queues behind the
        # event that opened or re-presented the window.
        self.assertEqual(deliveries["qud.en.cooking-event"], "interrupt")
        self.assertEqual(deliveries["qud.en.cooking-focus"], "interrupt")
        self.assertEqual(deliveries["qud.en.cooking-selection"], "queue_no_repeat")
        self.assertEqual(deliveries["qud.en.cooking"], "interrupt_no_repeat")
        # A coach mark queues behind whatever is speaking; an explicit F7
        # scan always answers immediately - and always speaks, so plain
        # interrupt, not no_repeat.
        self.assertEqual(deliveries["qud.en.ui-list"], "interrupt")
        self.assertEqual(deliveries["qud.en.ui-build-summary"], "interrupt_no_repeat")
        self.assertEqual(deliveries["qud.en.world-generation-progress"], "supplant")
        self.assertEqual(
            deliveries["qud.en.world-generation-read"], "interrupt_no_repeat")
        self.assertEqual(deliveries["qud.en.ui-focus"], "interrupt")
        # Conversation and terminal focus keep their own policy; the pickup
        # change does not reach them.
        self.assertEqual(deliveries["qud.en.talk"], "interrupt_no_repeat")
        self.assertEqual(deliveries["qud.en.talk-focus"], "interrupt_no_repeat")
        self.assertEqual(deliveries["qud.en.terminal"], "interrupt_no_repeat")
        self.assertEqual(deliveries["qud.en.terminal-focus"], "interrupt_no_repeat")
        self.assertEqual(deliveries["qud.en.terminal-option"], "queue_no_repeat")
        self.assertEqual(deliveries["qud.en.terminal-footer"], "queue_no_repeat")
        # An entry's description queues behind the label that just spoke,
        # and so does a quest row's origin and objectives.
        self.assertEqual(deliveries["qud.en.tip"], "queue_no_repeat")
        self.assertEqual(deliveries["qud.en.tip-quest"], "queue_no_repeat")
        # A sheet balance is the whole balance: the newest supplants an
        # older one in its own category and waits behind everything else.
        self.assertEqual(deliveries["qud.en.ui-balance-skills"], "supplant")
        self.assertEqual(deliveries["qud.en.ui-balance-attributes"], "supplant")
        self.assertEqual(deliveries["qud.en.tutorial"], "queue_no_repeat")
        self.assertEqual(deliveries["qud.en.orientation"], "interrupt")
        self.assertEqual(deliveries["qud.en.condition"], "queue")
        self.assertTrue(
            next(m for m in qud_maps() if m.id == "qud.en.condition").voice.retain_occurrence
        )
        # The liquid coatings are one pool of their own: the newest state
        # replaces the earlier one queued or mid-speech, and occurrences are
        # deliberately not retained, because every coating body is the whole
        # coating state rather than a delta.
        self.assertEqual(deliveries["qud.en.coating"], "supplant")
        coating = next(m for m in qud_maps() if m.id == "qud.en.coating")
        self.assertFalse(coating.voice.retain_occurrence)
        self.assertEqual(coating.voice.category, "coating")
        categories = {m.id: m.voice.category for m in qud_maps()}
        # Nothing else supplants in the coating category, and the coating
        # does not supplant in anyone else's.
        self.assertEqual(
            {
                map_id
                for map_id, category in categories.items()
                if category == "coating"
            },
            {"qud.en.coating"},
        )
        self.assertNotEqual(categories["qud.en.condition"], "coating")
        self.assertNotEqual(categories["qud.en.message"], "coating")
        self.assertNotEqual(categories["qud.en.underfoot"], "coating")
        self.assertEqual(
            {
                map_id
                for map_id, category in categories.items()
                if category == "points"
            },
            {"qud.en.ui-balance-skills", "qud.en.ui-balance-attributes"},
        )
        self.assertEqual(deliveries["qud.en.log"], "interrupt")
        # Each step speaks what is underfoot behind the combat lines already
        # queued (an interrupt would flush them); two chests in a row are
        # two announcements, so plain queue, not no_repeat.
        self.assertEqual(deliveries["qud.en.underfoot"], "supplant")
        # The look cursor speaks each cell at once; the same name and
        # bearing twice in a row (the cursor did not move) stays quiet.
        self.assertEqual(deliveries["qud.en.looker"], "interrupt_no_repeat")

        retained = {
            blazon_map.id
            for blazon_map in qud_maps()
            if blazon_map.voice.retain_occurrence
        }
        # The two streams whose instances displace each other without an
        # explicit end: a turn's log batch and a condition change.
        self.assertEqual(retained, {"qud.en.message", "qud.en.condition"})

    def test_focus_maps_key_on_index_and_label(self) -> None:
        # Two choices can carry the same label (two of one item in a pick
        # list, one conversation line offered twice). The focus semantic key
        # pairs the index with the label - the same change key the mod
        # compares before emitting - so a move between identical labels is
        # not suppressed as a repeat.
        for map_id, name in (
            ("qud.en.popup-focus", "popup-focus"),
            ("qud.en.talk-focus", "talk-focus"),
            ("qud.en.ui-focus", "ui-focus"),
            ("qud.en.terminal-focus", "terminal-focus"),
        ):
            raw = json.loads((QUD_MAPS / f"{name}.json").read_text(encoding="utf-8"))
            self.assertEqual(
                raw["voice"]["semantic_key"],
                "{fields.index.value.integer}:{fields.label.value.text}",
                map_id,
            )
            blazon_map = next(m for m in qud_maps() if m.id == map_id)
            self.assertIn(
                "fields.index.value.integer", blazon_map.voice.dependencies, map_id
            )

    def test_fixtures_are_the_bridge_mirrors_output(self) -> None:
        # The fixtures are not hand-typed: they are BridgeMirror's datagrams,
        # written by `listen.py --write-fixtures`. A drift here means the
        # mirror (or the mod it mirrors) changed without regenerating.
        for name, datagrams in qud_listen.build_fixtures().items():
            self.assertEqual(fixture(name), datagrams, name)


class QudRuntimeCase(unittest.TestCase):
    """One live Speaker over a real socket, fixtures replayed datagram by datagram."""

    def runtime(self, *, backend=None) -> tuple[RuntimeCoordinator, Recorder, object]:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        backend = LogBackend() if backend is None else backend
        server = SpeakerServer(Path(directory.name) / "speaker.sock", backend)
        server.start()
        self.addCleanup(server.close)
        recorder = Recorder()
        coordinator = RuntimeCoordinator(
            Reader(qud_maps()),
            server.socket_path,
            source_timeout=0.2,
            observation=ObservationSession(
                SessionMetadata(
                    target="qud-mod",
                    game="qud",
                    build_id="test-build",
                    source_version=SCHEMA,
                ),
                diagnostics=recorder,
                session_id="session:qud-maps",
            ),
        )
        self.addCleanup(coordinator.close)
        return coordinator, recorder, backend

    def speak(self, coordinator, recorder, datagram: dict) -> None:
        """Replay one transaction that must speak, and wait out its speech."""
        coordinator.handle(datagram)
        recorder.wait_for(
            type="utterance_terminal", trigger_id=datagram["transaction_id"]
        )

    def apply(self, coordinator, recorder, datagram: dict) -> None:
        coordinator.handle(datagram)
        recorder.wait_for(
            type="source_transaction", transaction_id=datagram["transaction_id"]
        )

    def read(self, coordinator, recorder, datagram: dict) -> None:
        coordinator.handle(datagram)
        recorder.wait_for(
            type="command_terminal", command_id=f"command:{datagram['input_id']}"
        )

    def spoken(self, backend) -> list[str]:
        return [record["text"] for record in backend.records]

    def start_blocked_read_and_park_next_automatic(
        self, mirror, coordinator, recorder
    ) -> tuple[threading.Event, threading.Event]:
        """Keep speech playing while deterministically parking one trigger."""
        look = mirror.emit_look("brinestalk gate", "A gate of lashed brinestalk.")[0]
        resync, ask = mirror.send_input("read_collection")
        self.apply(coordinator, recorder, look)
        self.apply(coordinator, recorder, resync)
        coordinator.handle(ask)
        recorder.wait_for(
            type="speaker_accepted", command_id=f"command:{ask['input_id']}"
        )
        parked = threading.Event()
        release = threading.Event()
        run_automatic = coordinator._run_automatic

        def park_once(trigger) -> None:
            # Restore before running so declared automatic follow-ups and all
            # later triggers use the real method.
            coordinator._run_automatic = run_automatic
            parked.set()
            release.wait(5)
            run_automatic(trigger)

        coordinator._run_automatic = park_once
        self.addCleanup(release.set)
        return parked, release


class ReaderPlaybackTests(QudRuntimeCase):
    def test_interrupting_popup_supersedes_an_explicit_read_in_playback(self) -> None:
        mirror = qud_listen.BridgeMirror()
        look = mirror.emit_look(
            "snapjaw scavenger",
            "Froth clings to the matted fur of a dogged hominid.",
        )[0]
        resync, ask = mirror.send_input("read_collection")
        retired, popup, _options = mirror.begin_popup(
            "The snapjaw is hostile!", "Warning", ["OK"]
        )
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)
        read_id = f"command:{ask['input_id']}"

        self.apply(coordinator, recorder, look)
        self.apply(coordinator, recorder, resync)
        coordinator.handle(ask)
        recorder.wait_for(type="speaker_accepted", command_id=read_id)

        self.apply(coordinator, recorder, retired)
        self.apply(coordinator, recorder, popup)
        popup_accepted = recorder.wait_for(
            type="speaker_accepted", trigger_id=popup["transaction_id"]
        )
        explicit_terminal = recorder.wait_for(
            type="utterance_terminal", command_id=read_id
        )
        command_terminal = recorder.wait_for(
            type="command_terminal", command_id=read_id
        )

        self.assertTrue(popup_accepted["accepted"])
        self.assertEqual(
            (explicit_terminal["status"], explicit_terminal["reason"]),
            ("cancelled", "superseded"),
        )
        self.assertEqual(
            (command_terminal["status"], command_terminal["reason"]),
            ("cancelled", "superseded"),
        )
        self.assertEqual(
            len(
                [
                    event
                    for event in recorder.of("command_terminal")
                    if event.get("command_id") == read_id
                ]
            ),
            1,
        )

        backend.release()
        popup_terminal = recorder.wait_for(
            type="utterance_terminal", trigger_id=popup["transaction_id"]
        )
        coordinator.close()

        self.assertEqual(popup_terminal["status"], "spoken")
        self.assertEqual(
            self.spoken(backend),
            [
                "snapjaw scavenger. Froth clings to the matted fur of a dogged hominid.",
                "The snapjaw is hostile!",
            ],
        )

    def test_close_waits_for_every_accepted_waiter_before_session_end(self) -> None:
        mirror = qud_listen.BridgeMirror()
        look = mirror.emit_look(
            "snapjaw scavenger",
            "Froth clings to the matted fur of a dogged hominid.",
        )[0]
        resync, ask = mirror.send_input("read_collection")
        coach = mirror.emit_tutorial(
            "The snapjaw is hostile! Let's get ready for a fight.",
            "object",
            "snapjaw scavenger",
        )[0]
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        self.apply(coordinator, recorder, look)
        self.apply(coordinator, recorder, resync)
        coordinator.handle(ask)
        recorder.wait_for(
            type="speaker_accepted", command_id=f"command:{ask['input_id']}"
        )
        self.apply(coordinator, recorder, coach)
        recorder.wait_for(
            type="speaker_accepted", trigger_id=coach["transaction_id"]
        )

        errors: list[BaseException] = []

        def close() -> None:
            try:
                coordinator.close()
            except BaseException as error:
                errors.append(error)

        close_thread = threading.Thread(target=close)
        close_thread.start()
        time.sleep(0.05)
        self.assertTrue(close_thread.is_alive())
        self.assertEqual(recorder.of("session_end"), [])

        backend.release()
        close_thread.join(3)
        self.assertFalse(close_thread.is_alive())
        self.assertEqual(errors, [])

        ended = recorder.wait_for(type="session_end")
        accepted_ids = {
            event["utterance_id"]
            for event in recorder.of("speaker_accepted")
            if event.get("accepted") is True
        }
        terminal_events = {
            event["utterance_id"]: event
            for event in recorder.of("utterance_terminal")
        }
        self.assertEqual(set(terminal_events), accepted_ids)
        self.assertTrue(
            all(
                event["sequence"] < ended["sequence"]
                for event in terminal_events.values()
            )
        )


class MessageStreamTests(QudRuntimeCase):
    def test_action_batches_merge_frames_then_the_next_action_supplants(self) -> None:
        heartbeat, first, second, resync, ask = fixture("qud-message")
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())

        coordinator.handle(heartbeat)
        recorder.wait_for(type="source_heartbeat", screen="Stage")
        coordinator.handle(first)
        recorder.wait_for(
            type="speaker_accepted", trigger_id=first["transaction_id"]
        )
        coordinator.handle(second)
        first_terminal = recorder.wait_for(
            type="utterance_terminal", trigger_id=first["transaction_id"]
        )
        self.assertEqual(first_terminal["status"], "cancelled")
        self.assertEqual(first_terminal["reason"], "supplanted")
        backend.release()
        second_terminal = recorder.wait_for(
            type="utterance_terminal", trigger_id=second["transaction_id"]
        )
        self.assertEqual(second_terminal["status"], "spoken")
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        coordinator.close()

        self.assertEqual(
            backend.records,
            [
                {"text": qud_listen.COMBAT_ACTION_ONE, "category": "log"},
                {"text": qud_listen.COMBAT_ACTION_TWO, "category": "log"},
                {"text": FALLBACK, "category": "status"},
            ],
        )
        deliveries = [
            event["speaker_message"]["delivery"]
            for event in recorder.of("utterance_intended")
            if event["trigger_id"] is not None
        ]
        # supplant: the next action's batch replaces the previous action's in the
        # speaker, and only that (tests.test_speaker pins the queue rule).
        self.assertEqual(deliveries, ["supplant", "supplant"])
        self.assertEqual(
            [event["trigger_id"] for event in recorder.of("automatic_trigger")],
            [transaction_id(1), transaction_id(2)],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_a_turn_batch_speaks_whole_behind_an_explicit_read(self) -> None:
        # A combat turn adds several log lines before the next input boundary;
        # the mod flushes them as one instance (BlazonMessages), so the turn
        # is one utterance and nothing inside it is lost. The trigger reaches
        # Speaker while the explicit read still plays, and its collection may
        # be displaced before evaluation. The message map retains every
        # occurrence (Reader.retain_occurrence), so the delayed batch keeps
        # the lineage of the transaction that raised it. Delivery is supplant:
        # the journal records it, and the speaker's own tests pin what it
        # does to an earlier batch.
        mirror = qud_listen.BridgeMirror()
        look = mirror.emit_look("brinestalk gate", "A gate of lashed brinestalk.")[0]
        resync, ask = mirror.send_input("read_collection")
        turn = ["The snapjaw bites you!", "You bleed.", "The snapjaw dies."]
        bursts = [mirror.emit_message_batch(turn)[0]]
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())

        self.apply(coordinator, recorder, look)
        self.apply(coordinator, recorder, resync)
        # The explicit read keeps playing in the backend, but the turn reaches
        # Speaker immediately and waits there under its supplant delivery.
        coordinator.handle(ask)
        recorder.wait_for(
            type="speaker_accepted", command_id=f"command:{ask['input_id']}"
        )
        for datagram in bursts:
            coordinator.handle(datagram)
            recorder.wait_for(
                type="speaker_accepted", trigger_id=datagram["transaction_id"]
            )
        backend.release()
        for datagram in bursts:
            recorder.wait_for(
                type="utterance_terminal", trigger_id=datagram["transaction_id"]
            )
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "brinestalk gate. A gate of lashed brinestalk.",
                "The snapjaw bites you! You bleed. The snapjaw dies.",
            ],
        )
        intended = recorder.wait_for(
            type="utterance_intended", trigger_id=bursts[0]["transaction_id"]
        )
        self.assertEqual(intended["speaker_message"]["delivery"], "supplant")
        self.assertEqual(intended["speaker_message"]["category"], "log")
        self.assertEqual(recorder.of("automatic_outcome"), [])
        for datagram in bursts:
            body = datagram["operations"][1]["pieces"][0]["value"]["text"]
            intended = recorder.wait_for(
                type="utterance_intended", trigger_id=datagram["transaction_id"]
            )
            self.assertEqual(intended["speaker_message"]["text"], body)
            self.assertEqual(
                intended["speaker_message"]["trace"]["source_transactions"],
                [datagram["transaction_id"]],
            )
            checkpoint = recorder.wait_for(
                type="state_checkpoint",
                used_by_utterance_id=intended["utterance_id"],
            )
            self.assertEqual(
                checkpoint["source_transactions"], [datagram["transaction_id"]]
            )
            self.assertEqual(
                checkpoint["view"]["fields"]["body"]["value"]["text"], body
            )
        # The displaced messages' dedupe scopes do not outlive them: only the
        # last message's lifetime is still current, so only it may remain.
        displaced = {
            datagram["operations"][1]["collection"]["lifetime"]["id"]
            for datagram in bursts[:-1]
        }
        self.assertEqual(
            [
                scope
                for scope in coordinator.reader.dedupe._last
                if scope[1] in displaced
            ],
            [],
        )

    def test_queued_message_from_a_retired_game_run_does_not_speak(self) -> None:
        old = qud_listen.BridgeMirror(run="qud-mod:old-run")
        new = qud_listen.BridgeMirror(run="qud-mod:new-run")
        current = new.emit_message("Welcome back.")[0]
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())

        worker_parked, worker_release = (
            self.start_blocked_read_and_park_next_automatic(
                old, coordinator, recorder
            )
        )
        stale = old.emit_message("You are hit for 3 damage.")[0]
        # Both occurrences retain their trigger-time views while the worker is
        # parked. The new run's first complete snapshot retires the old run
        # before either automatic trigger can evaluate.
        self.apply(coordinator, recorder, stale)
        self.assertTrue(worker_parked.wait(1))
        self.apply(coordinator, recorder, current)
        worker_release.set()
        backend.release()
        stale_outcome = recorder.wait_for(
            type="automatic_outcome", trigger_id=stale["transaction_id"]
        )
        recorder.wait_for(
            type="utterance_terminal", trigger_id=current["transaction_id"]
        )
        coordinator.close()

        self.assertEqual(stale_outcome["status"], "unavailable")
        self.assertEqual(
            self.spoken(backend),
            ["brinestalk gate. A gate of lashed brinestalk.", "Welcome back."],
        )
        self.assertEqual(
            [
                event
                for event in recorder.of("utterance_intended")
                if event["trigger_id"] == stale["transaction_id"]
            ],
            [],
        )
        current_intended = recorder.wait_for(
            type="utterance_intended", trigger_id=current["transaction_id"]
        )
        checkpoint = recorder.wait_for(
            type="state_checkpoint",
            used_by_utterance_id=current_intended["utterance_id"],
        )
        self.assertEqual(checkpoint["source_run"], "qud-mod:new-run")


class PopupTests(QudRuntimeCase):
    def test_a_popup_speaks_body_options_and_focus_and_reads_again(self) -> None:
        popup, options, focus, resync, ask, end, untitled, end_two, ask_two = fixture(
            "qud-popup"
        )
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, popup)
        self.speak(coordinator, recorder, options)
        self.speak(coordinator, recorder, focus)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, end)
        self.speak(coordinator, recorder, untitled)
        self.apply(coordinator, recorder, end_two)
        self.read(coordinator, recorder, ask_two)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                POPUP_BODY,
                "Read on, 1 of 2",
                "Close",
                POPUP_BODY,
                "You are dazed.",
                FALLBACK,
            ],
        )
        # The title never reaches speech: the contract allows an empty title,
        # so the Voice renders the body alone, and the untitled popup above is
        # the case that a title-dependent render would have silenced.
        self.assertNotIn("Chronology", " ".join(self.spoken(backend)))
        self.assertEqual(
            [event["trigger_id"] for event in recorder.of("automatic_trigger")],
            [
                transaction_id(1),
                transaction_id(2),
                transaction_id(3),
                transaction_id(6),
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_focus_does_not_speak_at_open_only_on_change(self) -> None:
        # The initial highlight sets the baseline and leaves the body
        # speaking. The mirror's first focus
        # poll after open emits nothing (the mod records a silent baseline,
        # BlazonBridge.cs UpdatePopupFocus/UpdateTalkFocus), and the runtime
        # therefore speaks no focus label until the highlight actually moves.
        mirror = qud_listen.BridgeMirror()
        mirror.begin_popup("A body.", "", ["Yes", "No"])
        self.assertEqual(mirror.update_popup_focus("Yes", 0), [])
        self.assertEqual(mirror.update_popup_focus("Yes", 0), [])
        self.assertEqual(len(mirror.update_popup_focus("No", 1)), 1)
        talk_mirror = qud_listen.BridgeMirror()
        talk_mirror.begin_talk_page("Mehmet", "Live and drink.", ["Farewell.", "Trade."])
        self.assertEqual(talk_mirror.update_talk_focus("Farewell.", 0), [])
        self.assertEqual(len(talk_mirror.update_talk_focus("Trade.", 1)), 1)

        popup, options, focus = fixture("qud-popup")[:3]
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, popup)
        self.speak(coordinator, recorder, options)
        self.assertEqual(
            self.spoken(backend), [POPUP_BODY, "Read on, 1 of 2"],
            "a focus utterance arrived before the highlight changed",
        )
        self.speak(coordinator, recorder, focus)
        coordinator.close()

        # The one focus utterance is the changed highlight, never the initial
        # one: "Read on" was the default selection and stayed silent.
        self.assertEqual(
            self.spoken(backend), [POPUP_BODY, "Read on, 1 of 2", "Close"]
        )

    def test_a_title_only_popup_speaks_its_prompt(self) -> None:
        # Common PickOption calls put the prompt in the title and pass no
        # message. The mod emits the stripped title as the body
        # (BlazonBridge.BeginPopup), so the body-only Voice speaks the prompt
        # instead of opening silent; the title field still travels.
        mirror = qud_listen.BridgeMirror()
        popup, options = mirror.begin_popup(
            "", "Sell which item?", ["a dagger", "Cancel"]
        )
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, popup)
        self.speak(coordinator, recorder, options)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["Sell which item?", "a dagger, 1 of 2"],
        )
        self.assertEqual(
            popup["operations"][1]["pieces"][1]["value"]["text"],
            "Sell which item?",
            "the title field must still travel beside the fallback body",
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_closed_popup_options_do_not_speak_after_delayed_evaluation(self) -> None:
        mirror = qud_listen.BridgeMirror()
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        worker_parked, worker_release = (
            self.start_blocked_read_and_park_next_automatic(
                mirror, coordinator, recorder
            )
        )
        retired, popup, options = mirror.begin_popup(
            "Really eat it?", "Eat", ["Yes", "No"]
        )
        end = mirror.end_popup()[0]

        self.apply(coordinator, recorder, retired)
        self.apply(coordinator, recorder, popup)
        self.assertTrue(worker_parked.wait(1))
        for datagram in (options, end):
            self.apply(coordinator, recorder, datagram)
        worker_release.set()
        backend.release()
        for datagram in (popup, options):
            recorder.wait_for(
                type="automatic_outcome", trigger_id=datagram["transaction_id"]
            )
        coordinator.close()

        self.assertEqual(
            self.spoken(backend), ["brinestalk gate. A gate of lashed brinestalk."]
        )
        self.assertEqual(
            {
                event["voice_map"]: event["status"]
                for event in recorder.of("automatic_outcome")
            },
            {
                "qud.en.popup@0.1.0": "unavailable",
                "qud.en.popup-option@0.1.0": "unavailable",
            },
        )

    def test_popup_retires_stale_look_and_cursor_before_the_read_key(self) -> None:
        (look, cursor, look_end, cursor_end, popup, resync, ask,
         popup_end, ask_two) = fixture("qud-look-modal-retirement")
        coordinator, recorder, backend = self.runtime()

        self.apply(coordinator, recorder, look)
        self.speak(coordinator, recorder, cursor)
        self.apply(coordinator, recorder, look_end)
        self.apply(coordinator, recorder, cursor_end)
        self.speak(coordinator, recorder, popup)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, popup_end)
        self.read(coordinator, recorder, ask_two)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "brinestalk gate, 1 north",
                "Game summary for Yyukat",
                "Game summary for Yyukat",
                FALLBACK,
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_popup_focus_speaks_identical_labels_at_different_indices(self) -> None:
        # A pick list can offer the same label twice (two bronze daggers).
        # Moving between them is a real move: the mod emits because its
        # change key is index:label, and the map's semantic key matches, so
        # the second occurrence is not suppressed as a repeat of the first.
        mirror = qud_listen.BridgeMirror()
        popup, options = mirror.begin_popup(
            "Sell which one?", "", ["bronze dagger", "bronze dagger", "Cancel"]
        )
        self.assertEqual(mirror.update_popup_focus("bronze dagger", 0), [])
        second = mirror.update_popup_focus("bronze dagger", 1)[0]
        back = mirror.update_popup_focus("bronze dagger", 0)[0]
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, popup)
        self.speak(coordinator, recorder, options)
        self.speak(coordinator, recorder, second)
        self.speak(coordinator, recorder, back)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Sell which one?",
                "bronze dagger, 1 of 3",
                "bronze dagger",
                "bronze dagger",
            ],
        )
        self.assertEqual(recorder.of("automatic_outcome"), [])

    def test_the_resync_restates_the_popup_without_speaking(self) -> None:
        popup, options, focus, resync = fixture("qud-popup")[:4]
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, popup)
        self.speak(coordinator, recorder, options)
        self.speak(coordinator, recorder, focus)
        before = len(backend.records)
        self.apply(coordinator, recorder, resync)
        coordinator.close()

        self.assertEqual(self.spoken(backend)[before:], [])
        self.assertNotIn(
            transaction_id(4),
            [event["trigger_id"] for event in recorder.of("automatic_trigger")],
        )


def replaced(datagram: dict, kind: str) -> dict:
    """The one replace of a collection kind in a transaction."""
    (operation,) = [
        operation for operation in datagram.get("operations", [])
        if operation.get("op") == "replace"
        and operation["collection"]["kind"] == kind
    ]
    return operation


def field_values(datagram: dict, kind: str) -> dict:
    return {
        piece["key"]: piece["value"]
        for piece in replaced(datagram, kind)["pieces"]
    }


def replaced_kinds(datagrams: list[dict]) -> list[str]:
    return [
        operation["collection"]["kind"]
        for datagram in datagrams
        if datagram.get("type") == "transaction" and not datagram.get("resync")
        for operation in datagram["operations"]
        if operation.get("op") == "replace"
    ]


INPUT_STATE = "qud.popup.input.state"
INPUT_CHANGE = "qud.popup.input.change.state"
INPUT_CONTROLS = "qud.popup.input.controls.state"


class PopupInputTests(QudRuntimeCase):
    def test_number_input_speaks_prompt_value_controls_then_values_only(self) -> None:
        datagrams = fixture("qud-popup-input")
        (popup, state, opening, controls, changed_state, changed, empty_state,
         empty, resync, ask, end) = datagrams[:11]
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, popup)
        self.apply(coordinator, recorder, state)
        self.speak(coordinator, recorder, opening)
        self.speak(coordinator, recorder, controls)
        self.apply(coordinator, recorder, changed_state)
        self.speak(coordinator, recorder, changed)
        self.apply(coordinator, recorder, empty_state)
        self.speak(coordinator, recorder, empty)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, end)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Add how many copper nuggets to trade.",
                "2",
                "Submit: Return. Cancel: Escape.",
                "12",
                "empty",
                "Add how many copper nuggets to trade. empty. "
                "Submit: Return. Cancel: Escape.",
            ],
        )
        # The resync restates the controls and speaks nothing.
        self.assertIn(INPUT_CONTROLS, [
            operation["collection"]["kind"]
            for operation in resync["operations"] if operation["op"] == "replace"
        ])
        self.assertNotIn(
            resync["transaction_id"],
            [event["trigger_id"] for event in recorder.of("automatic_trigger")],
        )
        fields = field_values(state, INPUT_STATE)
        self.assertEqual(fields["numeric"]["integer"], 1)
        self.assertEqual(fields["controls"]["integer"], 3)
        self.assertEqual(fields["controls_if_empty"]["integer"], -1)
        self.assertEqual(
            [fields[key]["text"] for key in
             ("submit_label", "submit_key", "cancel_label", "cancel_key")],
            ["Submit", "Return", "Cancel", "Escape"],
        )
        # Collection-scoped field identities: the retained state, the value
        # change and the controls share keys but never piece ids.
        piece_ids = [
            {piece["id"] for piece in replaced(datagram, kind)["pieces"]}
            for datagram, kind in ((state, INPUT_STATE), (opening, INPUT_CHANGE),
                                   (controls, INPUT_CONTROLS))
        ]
        self.assertTrue(piece_ids[0].isdisjoint(piece_ids[1]))
        self.assertTrue(piece_ids[0].isdisjoint(piece_ids[2]))
        for datagram, kind in ((state, INPUT_STATE), (opening, INPUT_CHANGE),
                               (controls, INPUT_CONTROLS)):
            replacement = replaced(datagram, kind)
            collection_id = replacement["collection"]["id"]
            self.assertTrue(
                all(
                    piece["relationships"]["collection"] == collection_id
                    for piece in replacement["pieces"]
                )
            )
        # Edits carry the value alone; the controls are not emitted again.
        self.assertEqual(set(field_values(changed, INPUT_CHANGE)),
                         {"value", "numeric", "empty"})
        self.assertEqual(
            replaced_kinds(datagrams[:11]),
            [
                "qud.popup.state",
                INPUT_STATE, INPUT_CHANGE, INPUT_CONTROLS,
                INPUT_STATE, INPUT_CHANGE,
                INPUT_STATE, INPUT_CHANGE,
            ],
        )
        empty_fields = field_values(empty_state, INPUT_STATE)
        self.assertEqual(empty_fields["empty"]["integer"], 1)
        self.assertEqual(empty_fields["value"]["text"], " ")
        self.assertEqual(empty_fields["controls_if_empty"]["integer"], 3)
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_text_input_names_remapped_controls_and_popup_end_retires_it(self) -> None:
        datagrams = fixture("qud-popup-input")[11:]
        (popup, state, opening, controls, changed_state, changed, resync, ask,
         end) = datagrams
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, popup)
        self.apply(coordinator, recorder, state)
        self.speak(coordinator, recorder, opening)
        self.speak(coordinator, recorder, controls)
        self.apply(coordinator, recorder, changed_state)
        self.speak(coordinator, recorder, changed)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, end)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Enter name:",
                "Yyukat",
                "Submit: Ctrl+Enter. Cancel: Q.",
                "Sol",
                "Enter name: Sol. Submit: Ctrl+Enter. Cancel: Q.",
            ],
        )
        self.assertFalse(
            any("Return" in text or "Escape" in text for text in self.spoken(backend))
        )
        self.assertEqual(field_values(state, INPUT_STATE)["numeric"]["integer"], 0)
        self.assertEqual(
            coordinator.reader.store.collection(INPUT_STATE), None
        )
        self.assertEqual(
            coordinator.reader.store.collection(INPUT_CONTROLS), None
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def run_input_popup(self, buttons: list[dict], bindings: dict,
                        values: list[str]) -> tuple[list[str], list[dict]]:
        """Open a quantity popup, edit it through values, then press F4."""
        mirror = qud_listen.BridgeMirror()
        prompt = "Add how many copper nuggets to trade."
        coordinator, recorder, backend = self.runtime()
        sent = list(mirror.begin_popup(prompt, "", [], focus_baseline="input:0"))
        sent += mirror.begin_show_popup_input(
            prompt, values[0], asking_number=True, buttons=buttons,
            bindings=bindings,
        )
        for value in values[1:]:
            sent += mirror.update_popup_input(value)
        sent += mirror.send_input("read_collection")
        for datagram in sent:
            if datagram.get("type") == "input":
                self.read(coordinator, recorder, datagram)
                continue
            coordinator.handle(datagram)
            recorder.wait_for(
                type="source_transaction", transaction_id=datagram["transaction_id"]
            )
            if not datagram.get("resync") and any(
                operation.get("op") == "replace"
                and operation["collection"]["kind"] != INPUT_STATE
                for operation in datagram["operations"]
            ):
                recorder.wait_for(
                    type="utterance_terminal", trigger_id=datagram["transaction_id"]
                )
        coordinator.close()
        self.assertEqual(recorder.of("runtime_error"), [])
        return self.spoken(backend), sent

    def test_missing_controls_are_not_invented(self) -> None:
        # SingleButton's only button is command Accept with hotkey
        # "Accept,Cancel": OnInputSubmit selects neither, and no button's
        # command is Cancel. Nothing names a Return or an Escape.
        bindings = qud_listen.DEFAULT_POPUP_BINDINGS
        for values, read in (
            (["2"], "Add how many copper nuggets to trade. 2"),
            (["2", ""], "Add how many copper nuggets to trade. empty"),
        ):
            with self.subTest(values=values):
                spoken, sent = self.run_input_popup(
                    qud_listen.single_button(bindings), bindings, values
                )
                self.assertEqual(
                    spoken,
                    ["Add how many copper nuggets to trade.", "2"]
                    + (["empty"] if len(values) > 1 else [])
                    + [read],
                )
                self.assertNotIn(INPUT_CONTROLS, replaced_kinds(sent))
                self.assertEqual(
                    field_values(sent[1], INPUT_STATE)["controls"]["integer"], 0
                )

    def test_every_control_shape_reads_honestly(self) -> None:
        # Submit unbound draws "[] Submit" and describes as nothing, so only
        # the controls with a key are named, in the opening and in F4.
        default = qud_listen.DEFAULT_POPUP_BINDINGS
        prompt = "Add how many copper nuggets to trade."
        both = "Submit: Return. Cancel: Escape."
        cases = {
            "both": (dict(default), both),
            "submit": (dict(default, Cancel=None), "Submit: Return."),
            "cancel": (dict(default, Submit=None), "Cancel: Escape."),
            "neither": (dict(default, Submit=None, Cancel=None), None),
        }
        for name, (bindings, controls) in cases.items():
            for empty in (False, True):
                with self.subTest(shape=name, empty=empty):
                    values = ["5", ""] if empty else ["5"]
                    spoken, sent = self.run_input_popup(
                        qud_listen.submit_cancel_buttons(bindings), bindings, values
                    )
                    value = "empty" if empty else "5"
                    read = f"{prompt} {value}"
                    if controls is not None:
                        read = f"{read}. {controls}"
                    expected = [prompt, "5"]
                    if controls is not None:
                        expected.append(controls)
                    if empty:
                        expected.append("empty")
                    expected.append(read)
                    self.assertEqual(spoken, expected)
                    self.assertEqual(
                        replaced_kinds(sent).count(INPUT_CONTROLS),
                        0 if controls is None else 1,
                    )

    def test_the_first_edit_supplants_the_queued_controls(self) -> None:
        mirror = qud_listen.BridgeMirror()
        bindings = qud_listen.DEFAULT_POPUP_BINDINGS
        prompt = "Add how many copper nuggets to trade."
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)
        (popup,) = mirror.begin_popup(prompt, "", [], focus_baseline="input:0")
        state, opening, controls = mirror.begin_show_popup_input(
            prompt, "0", asking_number=True,
            buttons=qud_listen.submit_cancel_buttons(bindings), bindings=bindings,
        )
        edit_state, edit = mirror.update_popup_input("7")

        self.apply(coordinator, recorder, popup)
        backend.wait_for_starts(1)
        self.apply(coordinator, recorder, state)
        for datagram in (opening, controls):
            self.apply(coordinator, recorder, datagram)
            recorder.wait_for(
                type="speaker_accepted", trigger_id=datagram["transaction_id"]
            )
        self.apply(coordinator, recorder, edit_state)
        self.apply(coordinator, recorder, edit)
        cut = [
            recorder.wait_for(
                type="utterance_terminal", trigger_id=datagram["transaction_id"]
            )
            for datagram in (opening, controls)
        ]
        backend.release()
        recorder.wait_for(type="utterance_terminal", trigger_id=edit["transaction_id"])
        coordinator.close()

        self.assertEqual(
            [(event["status"], event["reason"]) for event in cut],
            [("cancelled", "supplanted"), ("cancelled", "supplanted")],
        )
        self.assertEqual(self.spoken(backend), [prompt, "7"])
        self.assertEqual(recorder.of("runtime_error"), [])


class LookTests(QudRuntimeCase):
    def test_the_tooltip_speaks_only_on_demand_and_follows_regeneration(self) -> None:
        generated, resync, ask, end, regenerated, resync_two, ask_two = fixture(
            "qud-look"
        )
        coordinator, recorder, backend = self.runtime()

        self.apply(coordinator, recorder, generated)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, end)
        self.apply(coordinator, recorder, regenerated)
        self.apply(coordinator, recorder, resync_two)
        self.read(coordinator, recorder, ask_two)
        coordinator.close()

        self.assertEqual(self.spoken(backend), [LOOK_ONE, LOOK_TWO])
        self.assertEqual(recorder.of("automatic_trigger"), [])
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_summary_omits_absent_fields_and_description_is_last(self) -> None:
        for mask in range(8):
            with self.subTest(mask=mask):
                mirror = qud_listen.BridgeMirror()
                reader = Reader(qud_maps())
                summary = [text if mask & bit else "" for bit, text in
                           [(1, "Wounded"), (2, "Hostile"), (4, "Very Tough")]]
                for tx in mirror.emit_look("snapjaw", "Long description.", *summary):
                    reader.apply_transaction(tx)
                result = reader.read(Command(f"look-{mask}", "read_collection", 0))
                self.assertEqual(result.intent.text, ". ".join(
                    ["snapjaw"] + [text for text in summary if text] + ["Long description."]))

    def test_health_and_difficulty_changes_reach_reread_and_resync(self) -> None:
        mirror = qud_listen.BridgeMirror()
        coordinator, recorder, backend = self.runtime()
        for health, difficulty in [("Perfect", "Tough"), ("Badly Wounded", "Easy")]:
            for tx in mirror.emit_look("snapjaw", "A snapjaw.", health, "Hostile", difficulty):
                self.apply(coordinator, recorder, tx)
            resync, ask = mirror.send_input("read_collection")
            self.apply(coordinator, recorder, resync)
            self.read(coordinator, recorder, ask)
        coordinator.close()
        self.assertEqual(self.spoken(backend), [
            "snapjaw. Perfect. Hostile. Tough. A snapjaw.",
            "snapjaw. Badly Wounded. Hostile. Easy. A snapjaw."])

    def test_action_look_opens_and_rereads_summary_then_retires_with_popup(self) -> None:
        mirror = qud_listen.BridgeMirror()
        coordinator, recorder, backend = self.runtime()
        for tx in mirror.emit_look("stale item", "Old description."):
            self.apply(coordinator, recorder, tx)
        txs = mirror.begin_popup("A snapjaw.\n\nInjured", "snapjaw\nHostile, Tough",
                                 ["press [Space]", "Recall Story"], look=dict(name="snapjaw",
                                 body="A snapjaw.", health="Injured", attitude="Hostile",
                                 difficulty="Tough"))
        for tx in txs:
            if any(op.get("collection", {}).get("kind") in
                   ("qud.popup.look.state", "qud.popup.option.state")
                   for op in tx["operations"]):
                self.speak(coordinator, recorder, tx)
            else:
                self.apply(coordinator, recorder, tx)
        self.speak(coordinator, recorder, mirror.update_popup_focus("Recall Story", 1)[0])
        resync, ask = mirror.send_input("read_collection")
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        for tx in mirror.end_popup():
            self.apply(coordinator, recorder, tx)
        for tx in mirror.begin_popup("Ordinary popup.", "", []):
            self.speak(coordinator, recorder, tx)
        coordinator.close()
        self.assertEqual(self.spoken(backend), [
            "snapjaw. Injured. Hostile. Tough. A snapjaw.", "press [Space], 1 of 2",
            "Recall Story", "snapjaw. Injured. Hostile. Tough. A snapjaw.",
            "Ordinary popup."])
        self.assertEqual(recorder.of("runtime_error"), [])


class TalkTests(QudRuntimeCase):
    def test_ellipsis_choices_have_words_and_preserve_the_source_label(self) -> None:
        for label in ("...", "…"):
            for classic in (False, True):
                for count in (1, 2):
                    with self.subTest(label=label, classic=classic, count=count):
                        mirror = qud_listen.BridgeMirror()
                        options = [label] if count == 1 else [label, "Let's trade."]
                        page, choices = mirror.begin_talk_page(
                            "Argyve", "Wait...", options, classic_render=classic)
                        fields = {p["key"]: p["value"]
                                  for p in choices["operations"][1]["pieces"]}
                        self.assertEqual(fields["option_0"]["text"], label)
                        self.assertEqual(fields["option_0"]["display"], label)
                        coordinator, recorder, backend = self.runtime()
                        self.speak(coordinator, recorder, page)
                        self.speak(coordinator, recorder, choices)
                        self.assertEqual(mirror.update_talk_focus(label, 0), [])
                        # The bottom button has index -1 even on a singleton page.
                        self.speak(coordinator, recorder,
                                   mirror.update_talk_focus("Trade", -1)[0])
                        focus = mirror.update_talk_focus(label, 0)[0]
                        self.speak(coordinator, recorder, focus)
                        fields = {p["key"]: p["value"]
                                  for p in focus["operations"][1]["pieces"]}
                        self.assertEqual(fields["label"]["text"], label)
                        self.assertEqual(fields["label"]["display"], label)
                        self.assertEqual(mirror.update_talk_focus(label, 0), [])
                        for datagram in mirror.send_input("read_collection"):
                            if datagram["type"] == "input":
                                self.read(coordinator, recorder, datagram)
                            else:
                                self.apply(coordinator, recorder, datagram)
                        coordinator.close()
                        self.assertEqual(self.spoken(backend), [
                            "Argyve. Wait...",
                            "Ellipsis" if count == 1 else "Ellipsis, 1 of 2",
                            "Trade", "Ellipsis", "Argyve. Wait...",
                        ])
                        self.assertEqual(recorder.of("runtime_error"), [])

    def test_ellipsis_in_choice_prose_is_not_replaced(self) -> None:
        mirror = qud_listen.BridgeMirror()
        page, choices = mirror.begin_talk_page("Argyve", "Listen.", ["Wait..."])
        coordinator, recorder, backend = self.runtime()
        self.speak(coordinator, recorder, page)
        self.speak(coordinator, recorder, choices)
        mirror.update_talk_focus("Wait...", 0)
        self.speak(coordinator, recorder, mirror.update_talk_focus("... perhaps", 1)[0])
        coordinator.close()
        self.assertEqual(self.spoken(backend), ["Argyve. Listen.", "Wait...", "... perhaps"])
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_talk_mirror_pins_modern_and_classic_render_authority(self) -> None:
        cases = (
            (
                False,
                "XRL.UI.Popup.ShowConversation(IRenderable)",
                "Popup.ShowConversation Title after RenderNodeEvent",
                "Popup.ShowConversation Intro after DisplayTextEvent",
                "Popup.ShowConversation Options",
            ),
            (
                True,
                "XRL.UI.ConversationUI.RenderClassic",
                "ConversationUI.GetTitle",
                "ConversationUI.CurrentNode.GetDisplayText(true)",
                "ConversationUI.CurrentChoices Choice.GetDisplayText(true)",
            ),
        )
        for classic, hook, speaker_origin, body_origin, options_origin in cases:
            with self.subTest(classic=classic):
                mirror = qud_listen.BridgeMirror()
                page, choices = mirror.begin_talk_page(
                    "Elder Irudad", "Live and drink.", ["Share water."],
                    classic_render=classic,
                )
                page_pieces = page["operations"][1]["pieces"]
                choice_pieces = choices["operations"][1]["pieces"]
                self.assertEqual(
                    [piece["origin"] for piece in page_pieces],
                    [speaker_origin, body_origin],
                )
                self.assertEqual(
                    {piece["origin"] for piece in choice_pieces},
                    {options_origin},
                )
                for datagram in (page, choices):
                    self.assertEqual(
                        {
                            piece["provenance"]["hook"]
                            for operation in datagram["operations"]
                            for piece in operation.get("pieces", ())
                        },
                        {hook},
                    )

    def test_a_conversation_speaks_pages_choices_focus_and_reads_again(self) -> None:
        page, choices, focus, page_end, next_page, next_choices, resync, ask, end, ask_two = fixture(
            "qud-talk"
        )
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, page)
        self.speak(coordinator, recorder, choices)
        self.speak(coordinator, recorder, focus)
        self.apply(coordinator, recorder, page_end)
        self.speak(coordinator, recorder, next_page)
        self.speak(coordinator, recorder, next_choices)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, end)
        self.read(coordinator, recorder, ask_two)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                TALK_ONE,
                "What is this place?, 1 of 2",
                # The singleton variant speaks the one choice without its position.
                "Live and drink.",
                TALK_TWO,
                "Live and drink.",
                TALK_TWO,
                FALLBACK,
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_opening_choice_queues_behind_blocked_body_before_focus_moves(self) -> None:
        # The recent speech ring pairs each terminal outcome with the
        # utterance's intent time. Keep the body playing as the second Source
        # transaction arrives to verify the opening choice waits behind it
        # until the focus moves.
        mirror = qud_listen.BridgeMirror()
        page, choices = mirror.begin_talk_page(
            "Elder Irudad",
            "Live and drink. Come sit beneath the cool shade.",
            ["Ask about Joppa.", "Farewell."],
        )
        self.assertEqual(mirror.update_talk_focus("Ask about Joppa.", 0), [])
        moved = mirror.update_talk_focus("Farewell.", 1)[0]
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        coordinator.handle(page)
        recorder.wait_for(
            type="speaker_accepted", trigger_id=page["transaction_id"]
        )
        backend.wait_for_starts(1)
        coordinator.handle(choices)
        recorder.wait_for(
            type="speaker_accepted", trigger_id=choices["transaction_id"]
        )

        self.assertEqual(
            self.spoken(backend),
            ["Elder Irudad. Live and drink. Come sit beneath the cool shade."],
            "the queued opening choice started before the blocked body finished",
        )
        self.assertEqual(recorder.of("utterance_terminal"), [])

        backend.release()
        body_terminal = recorder.wait_for(
            type="utterance_terminal", trigger_id=page["transaction_id"]
        )
        choice_terminal = recorder.wait_for(
            type="utterance_terminal", trigger_id=choices["transaction_id"]
        )
        self.assertEqual(
            (body_terminal["status"], choice_terminal["status"]),
            ("spoken", "spoken"),
        )
        # Terminal waiters publish concurrently; backend start order below is
        # the serialized speech order, while their journal order may race.

        # Once opening speech is complete, a real change retains the ordinary
        # interrupt/no-repeat focus policy. The mirror suppresses another poll
        # of that same focus, so navigation neither repeats nor changes the
        # opening pair's ordering.
        coordinator.handle(moved)
        moved_terminal = recorder.wait_for(
            type="utterance_terminal", trigger_id=moved["transaction_id"]
        )
        self.assertEqual(moved_terminal["status"], "spoken")
        self.assertEqual(mirror.update_talk_focus("Farewell.", 1), [])
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Elder Irudad. Live and drink. Come sit beneath the cool shade.",
                "Ask about Joppa., 1 of 2",
                "Farewell.",
            ],
        )
        intended = {
            event["trigger_id"]: event["speaker_message"]["delivery"]
            for event in recorder.of("utterance_intended")
        }
        self.assertEqual(intended[page["transaction_id"]], "interrupt_no_repeat")
        self.assertEqual(intended[choices["transaction_id"]], "queue_no_repeat")
        self.assertEqual(intended[moved["transaction_id"]], "interrupt_no_repeat")
        self.assertEqual(recorder.of("automatic_outcome"), [])
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_focus_move_interrupts_blocked_talk_body_and_queued_choice(self) -> None:
        # A focus move while the page is speaking cancels the body and its
        # queued opening choice, then speaks the newly focused label.
        mirror = qud_listen.BridgeMirror()
        page, choices = mirror.begin_talk_page(
            "Elder Irudad",
            "Live and drink. Come sit beneath the cool shade.",
            ["Ask about Joppa.", "Farewell."],
        )
        self.assertEqual(mirror.update_talk_focus("Ask about Joppa.", 0), [])
        moved = mirror.update_talk_focus("Farewell.", 1)[0]
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        coordinator.handle(page)
        recorder.wait_for(
            type="speaker_accepted", trigger_id=page["transaction_id"]
        )
        backend.wait_for_starts(1)
        coordinator.handle(choices)
        recorder.wait_for(
            type="speaker_accepted", trigger_id=choices["transaction_id"]
        )
        coordinator.handle(moved)
        recorder.wait_for(
            type="speaker_accepted", trigger_id=moved["transaction_id"]
        )

        for datagram in (page, choices):
            terminal = recorder.wait_for(
                type="utterance_terminal", trigger_id=datagram["transaction_id"]
            )
            self.assertEqual(
                (terminal["status"], terminal["reason"]),
                ("cancelled", "superseded"),
            )
        self.assertEqual(mirror.update_talk_focus("Farewell.", 1), [])

        backend.release()
        focus_terminal = recorder.wait_for(
            type="utterance_terminal", trigger_id=moved["transaction_id"]
        )
        coordinator.close()

        self.assertEqual(focus_terminal["status"], "spoken")
        self.assertEqual(
            self.spoken(backend),
            [
                "Elder Irudad. Live and drink. Come sit beneath the cool shade.",
                "Farewell.",
            ],
            "the queued opening choice must not survive the focus change",
        )
        self.assertEqual(recorder.of("automatic_outcome"), [])
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_a_classic_conversation_speaks_one_page_and_reads_again(self) -> None:
        page, choices, resync, ask, end = fixture("qud-talk-classic")
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, page)
        self.speak(coordinator, recorder, choices)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, end)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Elder Irudad. Will you share water with me?",
                "Yes., 1 of 2",
                "Elder Irudad. Will you share water with me?",
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_talk_focus_speaks_identical_labels_at_different_indices(self) -> None:
        # A conversation page can offer one line twice (say, two trades that
        # render alike). Same invariant as the popup focus: the semantic key
        # pairs index with label, so the move between them speaks.
        mirror = qud_listen.BridgeMirror()
        page, choices = mirror.begin_talk_page(
            "Mehmet", "Which one?", ["Live and drink.", "Live and drink."]
        )
        self.assertEqual(mirror.update_talk_focus("Live and drink.", 0), [])
        second = mirror.update_talk_focus("Live and drink.", 1)[0]
        back = mirror.update_talk_focus("Live and drink.", 0)[0]
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, page)
        self.speak(coordinator, recorder, choices)
        self.speak(coordinator, recorder, second)
        self.speak(coordinator, recorder, back)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Mehmet. Which one?",
                "Live and drink., 1 of 2",
                "Live and drink.",
                "Live and drink.",
            ],
        )
        self.assertEqual(recorder.of("automatic_outcome"), [])

    def test_a_rerender_uses_live_body_and_omits_the_dashed_rule(self) -> None:
        (first, first_choices, first_end, second, second_choices,
         resync, ask, end) = fixture("qud-talk-rendered")
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, first)
        self.speak(coordinator, recorder, first_choices)
        self.apply(coordinator, recorder, first_end)
        self.speak(coordinator, recorder, second)
        self.speak(coordinator, recorder, second_choices)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, end)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Mehmet, warden of Joppa. Share water with me.\n\n"
                "Your reputation with Joppa is 25.",
                "Share water., 1 of 2",
                "Mehmet, warden of Joppa. Share water with me.\n\n"
                "Your reputation with Joppa is 50.",
                "Ask about Joppa., 1 of 2",
                "Mehmet, warden of Joppa. Share water with me.\n\n"
                "Your reputation with Joppa is 50.",
            ],
        )
        self.assertNotIn("-----", " ".join(self.spoken(backend)))
        self.assertEqual(recorder.of("runtime_error"), [])
        self.assertEqual(
            qud_listen.normalize_talk_body("one\n---\ntwo"), "one\ntwo"
        )

    def test_the_trade_button_drops_its_complete_bracketed_hotkey(self) -> None:
        page, choices, focus, end = fixture("qud-talk-button")
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, page)
        self.speak(coordinator, recorder, choices)
        self.speak(coordinator, recorder, focus)
        self.apply(coordinator, recorder, end)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["Mehmet. Live and drink.", "Share water.", "Trade"],
        )
        self.assertEqual(
            qud_listen.strip_markup("{{[W|Tab]}} {{y|Trade}}"), "[Tab] Trade"
        )
        self.assertEqual(
            qud_listen.strip_label("{{[W|Tab]}} {{y|Trade}}"), "Trade"
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_ended_talk_options_do_not_speak_after_delayed_evaluation(self) -> None:
        mirror = qud_listen.BridgeMirror()
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        worker_parked, worker_release = (
            self.start_blocked_read_and_park_next_automatic(
                mirror, coordinator, recorder
            )
        )
        retired, page, choices = mirror.begin_talk_page(
            "Mehmet", "Live and drink.", ["What is this place?", "Farewell."]
        )
        end = mirror.end_talk()[0]

        self.apply(coordinator, recorder, retired)
        self.apply(coordinator, recorder, page)
        self.assertTrue(worker_parked.wait(1))
        for datagram in (choices, end):
            self.apply(coordinator, recorder, datagram)
        worker_release.set()
        backend.release()
        for datagram in (page, choices):
            recorder.wait_for(
                type="automatic_outcome", trigger_id=datagram["transaction_id"]
            )
        coordinator.close()

        self.assertEqual(
            self.spoken(backend), ["brinestalk gate. A gate of lashed brinestalk."]
        )
        self.assertEqual(
            {
                event["voice_map"]: event["status"]
                for event in recorder.of("automatic_outcome")
            },
            {
                "qud.en.talk@0.1.0": "unavailable",
                "qud.en.talk-option@0.1.0": "unavailable",
            },
        )

    def test_nested_popup_speaks_then_read_returns_to_live_talk(self) -> None:
        # Only the PopupID-prefixed window that renders the conversation page
        # is suppressed. A real nested modal coexists with the live talk
        # lifetime: popup precedes talk in resync identity order, then Hide
        # retires it and the next explicit read reaches the page underneath.
        mirror = qud_listen.BridgeMirror()
        mirror.begin_talk_page("Mehmet", "Live and drink.", ["Farewell."])
        self.assertEqual(
            mirror.begin_popup("Live and drink.", "", ["Farewell."],
                               popup_id="Conversation:Mehmet"),
            [],
        )
        self.assertNotEqual(
            mirror.begin_popup("Sharing your water begins the water ritual.",
                               "Water ritual", ["Accept", "Decline"]),
            [],
        )
        popup_read = mirror.send_input("read_collection")[-2]
        kinds = [op.get("collection", {}).get("kind")
                 for op in popup_read["operations"]]
        self.assertLess(kinds.index("qud.popup.state"),
                        kinds.index("qud.talk.state"))
        mirror.end_popup()
        talk_read = mirror.send_input("read_collection")[-2]
        self.assertNotIn("qud.popup.state", json.dumps(talk_read["operations"]))
        self.assertIn("qud.talk.state", json.dumps(talk_read["operations"]))

        datagrams = fixture("qud-talk-nested-popup")
        self.assertTrue(any("qud.popup.state" in json.dumps(d.get("operations", []))
                            for d in datagrams))
        coordinator, recorder, backend = self.runtime()
        for datagram in datagrams:
            if datagram.get("type") == "input":
                self.read(coordinator, recorder, datagram)
            else:
                self.apply(coordinator, recorder, datagram)
        coordinator.close()

        self.assertIn(
            "qud.en.popup@0.1.0",
            [event.get("voice_map") for event in recorder.of("automatic_trigger")],
        )


class PopupSelectionTests(QudRuntimeCase):
    def test_opening_names_the_actual_selection_and_early_moves_speak(self) -> None:
        # A popup can display "equip (auto)" as option_0 while "get" is the
        # actionable selection. The options collection carries the
        # authoritative selection triple, the opening announcement names it,
        # and because the focus baseline is recorded at emission - not on the
        # first later poll - the early move to "look" speaks instead of being
        # swallowed. The one-choice popup then speaks its label alone.
        (popup, options, early, resync, ask, end,
         single, single_options, resync_two, ask_two, end_two) = fixture(
            "qud-popup-selection"
        )
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, popup)
        self.speak(coordinator, recorder, options)
        self.speak(coordinator, recorder, early)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, end)
        self.speak(coordinator, recorder, single)
        self.speak(coordinator, recorder, single_options)
        self.apply(coordinator, recorder, resync_two)
        self.read(coordinator, recorder, ask_two)
        self.apply(coordinator, recorder, end_two)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "There's a bronze dagger here.",
                "get, 2 of 3",
                "look",
                "There's a bronze dagger here.",
                "You are exhausted.",
                "OK",
                "You are exhausted.",
            ],
        )
        self.assertNotIn("1 of 1", " ".join(self.spoken(backend)))
        self.assertNotIn("equip", self.spoken(backend)[1])
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_selection_triple_travels_and_baselines_on_the_mirror(self) -> None:
        mirror = qud_listen.BridgeMirror()
        sent = mirror.begin_popup("A dagger lies here.", "",
                                  ["look", "get", "equip (auto)"],
                                  selected_index=1)
        pieces = sent[-1]["operations"][1]["pieces"]
        self.assertEqual(
            [piece["key"] for piece in pieces[:4]],
            ["count", "selected_index", "selected_position", "selected_label"],
        )
        self.assertEqual(pieces[1]["value"]["integer"], 1)
        self.assertEqual(pieces[2]["value"]["integer"], 2)
        self.assertEqual(pieces[3]["value"]["text"], "get")
        self.assertEqual(mirror.update_popup_focus("get", 1), [])
        self.assertEqual(len(mirror.update_popup_focus("look", 0)), 1)
        # An input-focused popup emits no options collection at all - there
        # is no actionable selection to claim - and the first move off the
        # input speaks.
        mirror.end_popup()
        sent = mirror.begin_popup("Name your character.", "", [],
                                  focus_baseline="input:0")
        kinds = [
            operation["collection"]["kind"]
            for datagram in sent
            for operation in datagram.get("operations", [])
            if operation.get("op") == "replace"
        ]
        self.assertEqual(kinds, ["qud.popup.state"])
        self.assertEqual(len(mirror.update_popup_focus("OK", 1)), 1)


COOKING_SPEAKING_KINDS = {
    "qud.cooking.event.state",
    "qud.cooking.selection.state",
    "qud.cooking.focus.state",
    "qud.popup.state",
    "qud.popup.option.state",
}


def replaced_kinds_in_datagram(datagram: dict) -> list[str]:
    return [
        operation["collection"]["kind"]
        for operation in datagram.get("operations", [])
        if operation.get("op") == "replace"
    ]


class CookingPickerTests(QudRuntimeCase):
    """Campfire.CookFromIngredients keeps the selection in local variables
    and rebuilds its PickOption after each toggle. Cooking speech uses
    the typed selection because the label stripper consumes the checkboxes."""

    def replay(self, coordinator, recorder, datagrams) -> None:
        for datagram in datagrams:
            if datagram["type"] == "input":
                self.read(coordinator, recorder, datagram)
            elif datagram["type"] != "transaction":
                coordinator.handle(datagram)
            elif not datagram.get("resync") and COOKING_SPEAKING_KINDS & set(
                replaced_kinds_in_datagram(datagram)
            ):
                self.speak(coordinator, recorder, datagram)
            else:
                self.apply(coordinator, recorder, datagram)

    def test_the_rendered_checkbox_is_lost_to_the_label_stripper(self) -> None:
        # The defect's cause, pinned so a fix that merely stops stripping
        # brackets would show up here: the game's checked and unchecked rows
        # strip to the same label, and "[X]"/"[ ]" look like hotkeys.
        checked, unchecked = (
            qud_listen.cooking_menu([True], 2)[1],
            qud_listen.cooking_menu([False], 2)[1],
        )
        self.assertNotEqual(checked, unchecked)
        self.assertEqual(qud_listen.strip_label(checked), "bear jerky x14")
        self.assertEqual(qud_listen.strip_label(unchecked), "bear jerky x14")
        # Ordinary hotkey tokens keep being removed.
        self.assertEqual(qud_listen.strip_label("[1] {{G|...}}"), "...")

    def test_toggles_limits_refusals_and_reads_speak_the_games_selection(self) -> None:
        datagrams = fixture("qud-cooking")
        cooking_end = next(
            index for index, datagram in enumerate(datagrams)
            if any(
                operation.get("op") == "end_lifetime"
                and operation["lifetime"]["kind"] == "cooking_instance"
                for operation in datagram.get("operations", [])
            )
        )
        # The picker's own window never emits ordinary popup collections,
        # and nothing re-sends the prompt after it opens.
        self.assertFalse(
            {"qud.popup.state", "qud.popup.option.state", "qud.popup.focus.state"}
            & {kind for datagram in datagrams[:cooking_end]
               for kind in replaced_kinds_in_datagram(datagram)}
        )
        coordinator, recorder, backend = self.runtime()

        self.replay(coordinator, recorder, datagrams)
        coordinator.close()

        over = "Cook, 3 selected, over the limit of 2"
        refused = "Cannot cook: 3 selected, limit 2. Deselect 1 first."
        crab_again = "eyeless crab's head, selected, 1 available, 5 of 7"
        self.assertEqual(
            self.spoken(backend),
            [
                "Choose ingredients to cook with. Select up to 2.",
                "Cook with 0 of 2 selected, 1 of 7",
                "bear jerky, not selected, 14 available",
                "bear jerky selected, 1 of 2.",
                "beetle jerky, not selected, 15 available",
                "beetle jerky selected, 2 of 2.",
                "eyeless crab's head, not selected, 1 available",
                "eyeless crab's head selected, 3 selected, limit 2. "
                "Deselect 1 to cook.",
                over,
                "3 selected, limit 2: bear jerky, beetle jerky, "
                "eyeless crab's head. Deselect 1 to cook.",
                # The game answers Cook over the limit by showing the picker
                # again on the last toggled row; both facts are spoken, and
                # a second refusal repeats them rather than going silent.
                refused,
                crab_again,
                over,
                refused,
                crab_again,
                over,
                "eyeless crab's head deselected, 2 of 2.",
                "Cook with 2 of 2 selected",
                "2 of 2 selected: bear jerky, beetle jerky.",
                # Cook within the limit ended the picker: the meal's popup
                # speaks normally and owns the read key.
                "You eat the meal.",
                "Continue",
                "You eat the meal.",
                # A second picker is a new lifetime and opens again.
                "Choose ingredients to cook with. Select up to 2.",
                "Cook with 0 of 2 selected, 1 of 7",
                "Cancel",
                FALLBACK,
            ],
        )
        self.assertEqual(
            sum("Choose ingredients" in text for text in self.spoken(backend)), 2
        )
        self.assertEqual(
            [
                event for event in recorder.of("utterance_terminal")
                if event.get("status") != "spoken"
            ],
            [],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_a_move_cuts_the_opening_prompt_and_its_queued_selection(self) -> None:
        heartbeat, state, opened, selection, focus = fixture("qud-cooking")[:5]
        self.assertEqual(heartbeat["type"], "heartbeat")
        self.assertEqual(replaced_kinds_in_datagram(state), ["qud.cooking.state"])
        self.assertEqual(replaced_kinds_in_datagram(opened), ["qud.cooking.event.state"])
        self.assertEqual(replaced_kinds_in_datagram(selection), ["qud.cooking.selection.state"])
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        self.apply(coordinator, recorder, state)
        coordinator.handle(opened)
        backend.wait_for_starts(1)
        coordinator.handle(selection)
        recorder.wait_for(type="speaker_accepted",
                          trigger_id=selection["transaction_id"])
        self.assertEqual(len(backend.records), 1,
                         "the selection must wait behind the prompt")
        coordinator.handle(focus)
        backend.wait_for_starts(2)
        for superseded in (opened, selection):
            event = recorder.wait_for(type="utterance_terminal",
                                      trigger_id=superseded["transaction_id"])
            self.assertEqual((event["status"], event.get("reason")),
                             ("cancelled", "superseded"))
        backend.release()
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["Choose ingredients to cook with. Select up to 2.",
             "bear jerky, not selected, 14 available"],
        )

    def test_a_window_that_does_not_match_the_rows_falls_back_to_the_popup(self) -> None:
        # A future game build that changes the picker's rows must not go
        # silent: the ordinary popup surface speaks it as before.
        mirror = qud_listen.BridgeMirror()
        picker = qud_listen.CookingPicker()
        selection = [False, False]
        window = object()
        picker.stage(mirror, selection, selection, 2, ["bear jerky", "worm jerky"],
                     [14, 12])
        picker.present_picker(
            mirror, window, qud_listen.COOKING_TITLE,
            qud_listen.cooking_menu([False, False, False], 2),
            [qud_listen.COOKING_CANCEL], 0)
        self.assertTrue(picker.refused)
        self.assertEqual(picker.poll(mirror, window, 1), [])
        picker.hidden(window)
        self.assertEqual(picker.picked(mirror, 1), [])
        selection[0] = True
        self.assertEqual(
            picker.stage(mirror, selection, selection, 2, ["bear jerky", "worm jerky"],
                         [14, 12]), [],
            "a refused picker stays with the popup surface until it exits")
        coordinator, recorder, backend = self.runtime()
        self.replay(coordinator, recorder, mirror.datagrams)
        coordinator.close()

        # Nothing of the cooking surface spoke before the window was
        # refused, so the prompt is heard once, from the popup.
        self.assertEqual(
            self.spoken(backend),
            [
                "Choose ingredients to cook with.",
                "Cook with the 0 selected ingredients.\n[up to 2 remaining], 1 of 5",
            ],
        )

    def test_same_sized_mismatches_use_ordinary_popup_speech(self) -> None:
        for mismatch in ("title", "row", "order", "quantity", "cook", "missing snapshot"):
            with self.subTest(mismatch=mismatch):
                mirror = qud_listen.BridgeMirror()
                picker = qud_listen.CookingPicker()
                selected = [False, False]
                picker.stage(mirror, selected, selected, 2,
                             ["bear jerky", "beetle jerky"], [14, 15])
                native_menu = qud_listen.cooking_menu(selected, 2)
                if mismatch != "missing snapshot":
                    picker.expect_popup(qud_listen.COOKING_TITLE, native_menu)
                observed = list(native_menu)
                title = qud_listen.COOKING_TITLE
                if mismatch == "title": title = "Unrelated popup"
                if mismatch == "row": observed[1] = "alpha"
                if mismatch == "quantity": observed[1] = "bear jerky x99"
                if mismatch == "cook": observed[0] = "Continue"
                if mismatch == "order": observed[1], observed[2] = observed[2], observed[1]
                if mismatch != "missing snapshot":
                    picker.expect_popup(title, observed)  # cannot replace the native snapshot
                picker.observe_window(mirror, object(), title, observed,
                                      [qud_listen.COOKING_CANCEL], 0)
                self.assertTrue(picker.refused)
                self.assertIsNone(picker.window)
                kinds = [kind for datagram in mirror.datagrams
                         for kind in replaced_kinds_in_datagram(datagram)]
                self.assertIn("qud.popup.state", kinds)
                self.assertIn("qud.popup.option.state", kinds)
                self.assertNotIn("qud.cooking.event.state", kinds)
                self.assertNotIn("qud.cooking.selection.state", kinds)
                coordinator, recorder, backend = self.runtime()
                self.replay(coordinator, recorder, mirror.datagrams)
                coordinator.close()
                self.assertEqual(self.spoken(backend),
                                 [title, qud_listen.strip_label(observed[0]) + ", 1 of 4"])

    def test_a_new_picker_or_an_exit_retires_the_surface(self) -> None:
        mirror = qud_listen.BridgeMirror()
        picker = qud_listen.CookingPicker()
        first = [False]
        picker.stage(mirror, first, first, 2, ["bear jerky"], [14])
        self.assertEqual(mirror._cooking_number, 1)
        # A different selection list is a different CookFromIngredients call.
        second = [False]
        sent = picker.stage(mirror, second, second, 3, ["bear jerky"], [14])
        self.assertEqual(
            [operation["lifetime"]["id"]
             for operation in sent[0]["operations"]
             if operation["op"] == "end_lifetime"],
            ["qud/cooking/1"],
        )
        self.assertEqual(mirror._cooking_number, 2)
        # The method's finalizer ends whatever is left, exception or not.
        self.assertTrue(picker.close(mirror))
        self.assertEqual(mirror._cooking_number, 0)
        self.assertEqual(picker.close(mirror), [])


class BuildSummaryRuntimeTests(QudRuntimeCase):
    def test_complete_summary_speaks_on_entry_and_answers_read(self) -> None:
        (heartbeat, overlay, summary, resync, ask, summary_end,
         overlay_end, ask_two) = fixture("qud-build-summary")
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(heartbeat)
        recorder.wait_for(type="source_heartbeat", screen="EmbarkBuilder")
        self.speak(coordinator, recorder, overlay)
        self.speak(coordinator, recorder, summary)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, summary_end)
        self.apply(coordinator, recorder, overlay_end)
        self.read(coordinator, recorder, ask_two)
        coordinator.close()

        spoken_summary = "Build summary. " + qud_listen.BUILD_SUMMARY_BODY
        self.assertEqual(
            self.spoken(backend),
            [
                "Navigation buttons. Next, 2 of 2",
                spoken_summary,
                spoken_summary,
                FALLBACK,
            ],
        )
        pieces = summary["operations"][1]["pieces"]
        self.assertEqual([piece["key"] for piece in pieces], ["count", "body"])
        self.assertEqual(pieces[0]["value"]["integer"], 3)
        self.assertEqual(pieces[1]["value"]["text"], qud_listen.BUILD_SUMMARY_BODY)
        self.assertEqual(
            summary["operations"][1]["collection"]["lifetime"]["kind"],
            "build_summary_instance",
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_popup_and_tutorial_outrank_a_live_summary_for_f4(self) -> None:
        summary_text = "Build summary. " + qud_listen.BUILD_SUMMARY_BODY

        popup_mirror = qud_listen.BridgeMirror()
        popup_reader = Reader(qud_maps())
        for datagram in popup_mirror.emit_build_summary(
            qud_listen.BUILD_SUMMARY_BLOCKS
        ) + popup_mirror.begin_popup("Build code copied to clipboard.", "", []):
            self.assertEqual(popup_reader.apply_transaction(datagram).status, "applied")
        popup = popup_reader.read(Command("command:popup", "read_collection", 0))
        self.assertEqual(popup.intent.text, "Build code copied to clipboard.")
        self.assertNotEqual(popup.intent.text, summary_text)

        tutorial_mirror = qud_listen.BridgeMirror()
        tutorial_reader = Reader(qud_maps())
        for datagram in tutorial_mirror.emit_build_summary(
            qud_listen.BUILD_SUMMARY_BLOCKS
        ) + tutorial_mirror.emit_tutorial(
            "Press Escape to go back.", "control", "Back"
        ):
            self.assertEqual(
                tutorial_reader.apply_transaction(datagram).status, "applied"
            )
        tutorial = tutorial_reader.read(
            Command("command:tutorial", "read_collection", 0)
        )
        self.assertEqual(tutorial.intent.text, "Press Escape to go back.")
        self.assertNotEqual(tutorial.intent.text, summary_text)

    def test_summary_composition_keeps_typed_order_and_untitled_overall(self) -> None:
        count, body = qud_listen.compose_build_summary(
            [
                ("Attributes", "Strength: 10\nAgility: 20"),
                ("", "Scholar\nMutated Human\nHumanoid"),
                ("Cybernetics", "Night-vision implant"),
            ]
        )
        self.assertEqual(count, 3)
        self.assertEqual(
            body,
            "Attributes: Strength: 10. Agility: 20. "
            "Scholar. Mutated Human. Humanoid. "
            "Cybernetics: Night-vision implant",
        )


class WorldGenerationRuntimeTests(QudRuntimeCase):
    def test_quote_selection_matches_visible_ui_and_keeps_legacy_fallback(self) -> None:
        legacy = ["Legacy body.\n", "Legacy attribution.\n"]
        self.assertEqual(
            qud_listen.select_world_generation_quote(
                legacy, "Modern body.", "Modern attribution.", True
            ),
            "Modern body.\nModern attribution.",
        )
        self.assertEqual(
            qud_listen.select_world_generation_quote(
                legacy, "", "Modern attribution.", True
            ),
            "Legacy body.\nLegacy attribution.",
        )
        self.assertEqual(
            qud_listen.select_world_generation_quote(
                legacy, "Modern body.", "Modern attribution.", False
            ),
            "Legacy body.\nLegacy attribution.",
        )

    def test_progress_dedupes_repeated_labels_and_f4_reads_latest_typed_state(self) -> None:
        (heartbeat, initializing, hardening, planting, worlds, rivers,
         rivers_repeat, canyons, resync, ask, ended, ask_two) = fixture(
            "qud-world-generation"
        )
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(heartbeat)
        recorder.wait_for(type="source_heartbeat", screen="WorldCreationProgress")
        for datagram in (initializing, hardening, planting, worlds, rivers):
            self.speak(coordinator, recorder, datagram)
        self.apply(coordinator, recorder, rivers_repeat)
        duplicate = recorder.wait_for(
            type="automatic_outcome",
            trigger_id=rivers_repeat["transaction_id"],
        )
        self.assertEqual(duplicate["status"], "duplicate")
        self.speak(coordinator, recorder, canyons)
        automatic = list(self.spoken(backend))
        self.assertNotIn(qud_listen.WORLD_GENERATION_QUOTE, " ".join(automatic))

        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, ended)
        self.read(coordinator, recorder, ask_two)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Initializing systems",
                "Initializing systems. Hardening reality",
                "Initializing systems. Planting shrubs",
                "Generating worlds",
                "Generating worlds. Generating rivers",
                "Generating worlds. Generating canyons",
                "Creating world. Generating worlds. Generating canyons. "
                "Step 2 of 7; progress 3 of 40. Quote: "
                + qud_listen.WORLD_GENERATION_QUOTE,
                FALLBACK,
            ],
        )
        progress_pieces = canyons["operations"][1]["pieces"]
        self.assertEqual(
            [piece["key"] for piece in progress_pieces],
            ["announcement_step", "announcement_detail",
             "announcement_has_detail"],
        )
        self.assertEqual(canyons["operations"][1]["collection"]["lifetime"],
                         canyons["operations"][2]["collection"]["lifetime"])
        pieces = canyons["operations"][2]["pieces"]
        self.assertEqual(
            [piece["key"] for piece in pieces],
            ["step", "detail", "has_detail", "step_position", "step_count",
             "progress", "progress_total", "quote"],
        )
        self.assertEqual(pieces[5]["value"]["integer"], 3)
        self.assertEqual(
            canyons["operations"][1]["collection"]["lifetime"]["id"],
            worlds["operations"][1]["collection"]["lifetime"]["id"],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_rapid_replacements_leave_only_the_latest_progress_to_speak(self) -> None:
        mirror = qud_listen.BridgeMirror()
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)
        worker_parked, worker_release = (
            self.start_blocked_read_and_park_next_automatic(
                mirror, coordinator, recorder
            )
        )
        self.apply(coordinator, recorder, mirror.end_look()[0])
        mirror.begin_world_generation(
            qud_listen.WORLD_GENERATION_QUOTE_LINES,
            7,
            modern_quote=qud_listen.WORLD_GENERATION_MODERN_QUOTE,
            modern_attribution=qud_listen.WORLD_GENERATION_MODERN_ATTRIBUTION,
            modern_visible=True,
        )
        updates = [
            mirror.next_world_step("Initializing systems", 2)[0],
            mirror.world_step_progress("Hardening reality")[0],
            mirror.world_step_progress("Planting shrubs")[0],
            mirror.next_world_step("Generating worlds", 40)[0],
            mirror.world_step_progress("Generating rivers")[0],
            mirror.world_step_progress("Generating rivers")[0],
            mirror.world_step_progress("Generating canyons")[0],
        ]
        self.apply(coordinator, recorder, updates[0])
        self.assertTrue(worker_parked.wait(1))
        for datagram in updates[1:]:
            self.apply(coordinator, recorder, datagram)

        worker_release.set()
        backend.release()
        for datagram in updates[:-1]:
            outcome = recorder.wait_for(
                type="automatic_outcome", trigger_id=datagram["transaction_id"]
            )
            self.assertEqual(outcome["status"], "superseded")
        recorder.wait_for(
            type="utterance_terminal", trigger_id=updates[-1]["transaction_id"]
        )

        resync, ask = mirror.send_input("read_collection")
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        ended = mirror.end_world_generation()[0]
        self.apply(coordinator, recorder, ended)
        ask_two = mirror.send_input("read_collection")[-1]
        self.read(coordinator, recorder, ask_two)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "brinestalk gate. A gate of lashed brinestalk.",
                "Generating worlds. Generating canyons",
                "Creating world. Generating worlds. Generating canyons. "
                "Step 2 of 7; progress 3 of 40. Quote: "
                + qud_listen.WORLD_GENERATION_QUOTE,
                FALLBACK,
            ],
        )
        self.assertEqual(
            " ".join(self.spoken(backend)).count(qud_listen.WORLD_GENERATION_QUOTE),
            1,
        )
        self.assertEqual(recorder.of("runtime_error"), [])



class UiListTests(QudRuntimeCase):
    def test_lists_announce_focus_rebuild_and_retire(self) -> None:
        (heartbeat, first_list, first_focus, first_end, second_list,
         resync, ask, second_end, pick_list, pick_focus, pick_end,
         rebuilt_list, rebuilt_end, ask_two) = fixture(
            "qud-ui-list"
        )
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(heartbeat)
        recorder.wait_for(type="source_heartbeat", screen="MainMenu")
        self.speak(coordinator, recorder, first_list)
        self.speak(coordinator, recorder, first_focus)
        self.apply(coordinator, recorder, first_end)
        self.speak(coordinator, recorder, second_list)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, second_end)
        self.speak(coordinator, recorder, pick_list)
        self.speak(coordinator, recorder, pick_focus)
        self.apply(coordinator, recorder, pick_end)
        self.speak(coordinator, recorder, rebuilt_list)
        self.apply(coordinator, recorder, rebuilt_end)
        self.read(coordinator, recorder, ask_two)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Main menu. New Game, 1 of 5",
                "Continue",
                "Main menu extras. Redeem Code, 1 of 4",
                # The read key answers with the live list when no tooltip,
                # popup, talk page or coach mark is live: the opening
                # announcement again, since no focus change has happened on
                # this list (a focus collection, when live, answers first
                # with the current highlight).
                "Main menu extras. Redeem Code, 1 of 4",
                "nearby items. bronze dagger, 2 of 3",
                "bronze dagger",
                # A rebuild is a new lifetime with a fresh authoritative
                # selection; one entry speaks heading and label alone.
                "nearby items. Weapons, collapsed",
                # Every list retired: the fallback, never a stale list.
                FALLBACK,
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_descriptions_follow_the_label_and_never_go_stale(self) -> None:
        (genotype_list, genotype_detail, kin_focus, human_detail_end, kin_detail,
         resync, ask, kin_detail_end, genotype_end, customize_list,
         customize_end, buttons_list, resync_two, ask_two, buttons_gone,
         ask_three) = fixture("qud-ui-detail")
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, genotype_list)
        self.speak(coordinator, recorder, genotype_detail)
        self.speak(coordinator, recorder, kin_focus)
        self.apply(coordinator, recorder, human_detail_end)
        self.speak(coordinator, recorder, kin_detail)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        # The list's end ends its detail first, then the list itself.
        self.apply(coordinator, recorder, kin_detail_end)
        self.apply(coordinator, recorder, genotype_end)
        self.speak(coordinator, recorder, customize_list)
        self.apply(coordinator, recorder, customize_end)
        self.speak(coordinator, recorder, buttons_list)
        self.apply(coordinator, recorder, resync_two)
        self.read(coordinator, recorder, ask_two)
        self.apply(coordinator, recorder, buttons_gone)
        self.read(coordinator, recorder, ask_three)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "choose genotype. Mutated Human, 1 of 2",
                # The description panel text, queued behind the label.
                "Mutations. Moderate starting attributes. "
                "-600 reputation with the Putus Templar",
                "True Kin",
                "High starting attributes. Access to cybernetics. "
                "20 bonus skill points each level",
                # The read key answers with the description ahead of the
                # coach mark, the focus label and the list.
                "High starting attributes. Access to cybernetics. "
                "20 bonus skill points each level",
                # A list whose entries carry no description: the previous
                # detail ended with its list, so the read key falls through
                # to the list itself rather than a stale genotype.
                "customize character. Name: Guy, 1 of 2",
                # Focus moved off the module list onto the overlay's Next
                # button: a two-entry list of its own, Space activates it.
                "Navigation buttons. Next, 2 of 2",
                "Navigation buttons. Next, 2 of 2",
                FALLBACK,
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_embark_trees_and_attributes_speak_typed_rows(self) -> None:
        datagrams = fixture("qud-embark-choices")
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(datagrams[0])
        recorder.wait_for(
            type="source_heartbeat", screen="CharacterCreation:PickMutations"
        )
        speaking = {1, 2, 3, 5, 8, 9, 12, 13, 16}
        for index, datagram in enumerate(datagrams[1:], start=1):
            if index in speaking:
                self.speak(coordinator, recorder, datagram)
            else:
                self.apply(coordinator, recorder, datagram)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "choose mutations, 8 points remaining. "
                "Carapace, 3 points, not selected, 2 of 3",
                "You bear a hard carapace. Your carapace grants armor.",
                "Horns, 4 points, selected",
                "You bear horns on your head. You may attack with your horns.",
                "choose cybernetic implant. none, selected, 3 of 3",
                "-2 License Tier. +1 Toughness",
                "choose attributes, 4 points remaining. "
                "Strength: 16, 1 point to raise, 1 of 2",
                "Strength affects melee attacks and carrying capacity.",
                # A value/points change is a rebuild with a fresh baseline.
                "choose attributes, 3 points remaining. "
                "Strength: 17, 1 point to raise, 1 of 2",
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_embark_label_composition_matches_the_csharp(self) -> None:
        self.assertEqual(
            qud_listen.category_label("Physical mutations", 1),
            "Physical mutations, expanded, 1 option",
        )
        self.assertEqual(
            qud_listen.mutation_label("Carapace", 3, 0),
            "Carapace, 3 points, not selected",
        )
        self.assertEqual(
            qud_listen.mutation_label("Adrenal Control", -1, 2),
            "Adrenal Control, -1 point, 2 selected",
        )
        self.assertEqual(
            qud_listen.cybernetics_label("none", True),
            "none, selected",
        )
        self.assertEqual(
            qud_listen.attribute_label("Agility", 18, 2),
            "Agility: 18, 2 points to raise",
        )
        self.assertEqual(
            qud_listen.embark_points_heading("choose attributes", 4),
            "choose attributes, 4 points remaining",
        )

    def test_list_focus_baseline_and_lifecycle_on_the_mirror(self) -> None:
        mirror = qud_listen.BridgeMirror()
        self.assertNotEqual(
            mirror.begin_ui_list("main-menu", "Main menu",
                                 ["New Game", "Continue"], 0),
            [],
        )
        self.assertEqual(mirror.update_ui_focus("New Game", 0), [])
        self.assertEqual(len(mirror.update_ui_focus("Continue", 1)), 1)
        # Identical labels at different positions are different moves.
        mirror2 = qud_listen.BridgeMirror()
        mirror2.begin_ui_list("pick-item", "nearby items",
                              ["bronze dagger", "bronze dagger"], 0)
        self.assertEqual(len(mirror2.update_ui_focus("bronze dagger", 1)), 1)
        self.assertEqual(len(mirror2.update_ui_focus("bronze dagger", 0)), 1)
        # An empty or headingless list never emits.
        self.assertEqual(mirror.begin_ui_list("main-menu", "Main menu", []), [])
        self.assertEqual(mirror.begin_ui_list("main-menu", "", ["x"]), [])

    def test_plain_list_surfaces_speak_typed_rows_and_real_headings(self) -> None:
        (heartbeat, saves, save_focus, saves_end, option_values,
         option_focus, option_end, picker, picker_end, system_popup,
         system_options, system_end) = fixture("qud-plain-lists")
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(heartbeat)
        recorder.wait_for(type="source_heartbeat", screen="SaveManagement")
        self.speak(coordinator, recorder, saves)
        self.speak(coordinator, recorder, save_focus)
        self.apply(coordinator, recorder, saves_end)
        self.speak(coordinator, recorder, option_values)
        self.speak(coordinator, recorder, option_focus)
        self.apply(coordinator, recorder, option_end)
        self.speak(coordinator, recorder, picker)
        self.apply(coordinator, recorder, picker_end)
        self.speak(coordinator, recorder, system_popup)
        self.speak(coordinator, recorder, system_options)
        self.apply(coordinator, recorder, system_end)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Saved games. Guy, Level 1 [Tutorial]. Location: salt "
                "marsh, surface, 00:45:21 turn 404. Last saved: 9/9/2026 "
                "10:14 AM, 1 of 2",
                "Yiruuraq, Level 3 [Roleplay]. Location: Joppa, surface, "
                "01:12:03 turn 811. Last saved: 9/9/2026 11:02 AM",
                "Mouse cursor appearance. Large, 2 of 2",
                "Default",
                "Select a container to fill from. waterskin, 1 of 2",
                "System menu",
                "Control Mapping, 1 of 6",
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_abilities_speak_typed_state_and_selected_detail(self) -> None:
        (heartbeat, abilities, detail, focus, old_detail_end, next_detail,
         resync, ask, detail_end, list_end) = fixture("qud-abilities")
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(heartbeat)
        recorder.wait_for(type="source_heartbeat", screen="AbilityManagerScreen")
        self.speak(coordinator, recorder, abilities)
        self.speak(coordinator, recorder, detail)
        self.speak(coordinator, recorder, focus)
        self.apply(coordinator, recorder, old_detail_end)
        self.speak(coordinator, recorder, next_detail)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, detail_end)
        self.apply(coordinator, recorder, list_end)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Abilities. Freezing Ray, cooldown 10 rounds, 2 of 3",
                "You emit a ray of frost that freezes what it touches.",
                "Blood Frenzy, on",
                "The sight of blood sends you into a frenzy.",
                "The sight of blood sends you into a frenzy.",
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])
        self.assertEqual(
            qud_listen.ability_label(category="Mental mutations", collapsed=True),
            "Mental mutations, collapsed",
        )
        self.assertEqual(
            qud_listen.ability_label(
                "Teleportation", enabled=False, disabled_reason="out of range"
            ),
            "Teleportation, out of range",
        )

    def test_journal_rebuild_heading_follows_the_filter_category(self) -> None:
        (heartbeat, locations, locations_end, gossip, gossip_end, villages,
         resync, ask, villages_end) = fixture("qud-journal-categories")
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(heartbeat)
        recorder.wait_for(type="source_heartbeat", screen="JournalStatusScreen")
        self.speak(coordinator, recorder, locations)
        self.apply(coordinator, recorder, locations_end)
        self.speak(coordinator, recorder, gossip)
        self.apply(coordinator, recorder, gossip_end)
        self.speak(coordinator, recorder, villages)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, villages_end)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Journal, Locations. No entries found.",
                "Journal, Gossip and Lore. No entries found.",
                "Journal, Village Histories. No entries found.",
                "Journal, Village Histories. No entries found.",
            ],
        )
        self.assertEqual(
            qud_listen.journal_heading("Chronology"), "Journal, Chronology"
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_closed_list_does_not_speak_after_delayed_evaluation(self) -> None:
        # Same retire discipline as popup options: a list whose lifetime
        # ended before its queued evaluation ran records unavailable and says
        # nothing.
        mirror = qud_listen.BridgeMirror()
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        worker_parked, worker_release = (
            self.start_blocked_read_and_park_next_automatic(
                mirror, coordinator, recorder
            )
        )
        opened = mirror.begin_ui_list("main-menu", "Main menu",
                                      ["New Game", "Continue"], 0)[0]
        ended = mirror.end_ui_list()[0]

        self.apply(coordinator, recorder, opened)
        self.assertTrue(worker_parked.wait(1))
        self.apply(coordinator, recorder, ended)
        worker_release.set()
        backend.release()
        recorder.wait_for(
            type="automatic_outcome", trigger_id=opened["transaction_id"]
        )
        coordinator.close()

        self.assertEqual(
            self.spoken(backend), ["brinestalk gate. A gate of lashed brinestalk."]
        )
        self.assertEqual(
            [event["status"] for event in recorder.of("automatic_outcome")],
            ["unavailable"],
        )


class LingeringSpeech:
    """A stopped utterance whose synthesizer has not exited yet."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.stop_requested = threading.Event()

    def wait(self) -> TerminalStatus:
        self.done.wait(5)
        if self.stop_requested.is_set():
            return TerminalStatus.CANCELLED
        return TerminalStatus.SPOKEN

    def stop(self) -> bool:
        if self.done.is_set():
            return False
        self.stop_requested.set()
        return True

    def reap(self) -> None:
        self.done.set()


class LingeringBackend:
    """Stop only asks speech to end; it stays current until the test reaps
    it, as espeak-ng does between SIGTERM and exit."""

    def __init__(self) -> None:
        self.records: list[dict] = []
        self.operations: list[LingeringSpeech] = []
        self._started = threading.Condition()

    def start(self, text: str, category: str) -> LingeringSpeech:
        operation = LingeringSpeech()
        with self._started:
            self.records.append({"text": text, "category": category})
            self.operations.append(operation)
            self._started.notify_all()
        return operation

    def wait_for_starts(self, count: int, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        with self._started:
            while len(self.records) < count:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(
                        f"backend started {len(self.records)} utterances, wanted {count}"
                    )
                self._started.wait(remaining)

    def release(self) -> None:
        with self._started:
            operations = list(self.operations)
        for operation in operations:
            operation.reap()


class PickupInterruptionTests(QudRuntimeCase):
    """Each Up/Down destination in a pickup interrupts the previous speech,
    even for identical text. An unchanged state stays silent. A blocking
    backend lets the next transaction reach the runtime before the previous
    utterance finishes so the test can assert Speaker's stops and outcomes."""

    BOW = "short bow, penetration 4 [empty]"
    ITEM_ACTIONS = ["look", "equip (auto)", "get", "attack", "Cancel"]
    CORPSES = ["Corpses", "snapjaw corpse", "snapjaw corpse", "Melee Weapons"]

    def accept(self, coordinator, recorder, datagram: dict) -> None:
        coordinator.handle(datagram)
        accepted = recorder.wait_for(
            type="speaker_accepted", trigger_id=datagram["transaction_id"]
        )
        self.assertTrue(accepted["accepted"], datagram["transaction_id"])

    def terminal(self, recorder, datagram: dict) -> tuple[str, str | None]:
        event = recorder.wait_for(
            type="utterance_terminal", trigger_id=datagram["transaction_id"]
        )
        return event["status"], event.get("reason")

    def cut_in_turn(self, coordinator, recorder, backend, datagrams, *,
                    after: dict | None = None) -> None:
        """Hand each speaking transaction over while its predecessor still
        plays: it must start at once and end the one before as superseded."""
        previous = after
        base = len(backend.records)
        for count, datagram in enumerate(datagrams, start=1):
            self.accept(coordinator, recorder, datagram)
            backend.wait_for_starts(base + count)
            if previous is not None:
                self.assertEqual(
                    self.terminal(recorder, previous), ("cancelled", "superseded"),
                    previous["transaction_id"],
                )
            previous = datagram

    def assert_no_repeat_rejection(self, recorder) -> None:
        self.assertEqual(
            [
                event
                for event in recorder.of("utterance_terminal")
                if event.get("reason") == "speaker_no_repeat"
            ],
            [],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_the_hotkey_bar_is_a_list_and_the_read_key_answers_it(self) -> None:
        (heartbeat, bottom_row, row_end, bar, bar_right, bar_end, top_row,
         top_end, bar_again, resync, ask, bar_again_end, bottom_again,
         bottom_end) = fixture("qud-pick-actions")
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(heartbeat)
        recorder.wait_for(type="source_heartbeat", screen="PickGameObject")
        self.speak(coordinator, recorder, bottom_row)
        self.apply(coordinator, recorder, row_end)
        self.speak(coordinator, recorder, bar)
        self.speak(coordinator, recorder, bar_right)
        self.apply(coordinator, recorder, bar_end)
        self.speak(coordinator, recorder, top_row)
        self.apply(coordinator, recorder, top_end)
        self.speak(coordinator, recorder, bar_again)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, bar_again_end)
        self.speak(coordinator, recorder, bottom_again)
        self.apply(coordinator, recorder, bottom_end)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Select an item. bronze dagger, penetration 1, damage 1d2, 4 of 4",
                # Down past the last row. "navigate" is disabled in the game's
                # bar and never a stop, so four entries, not five.
                "Actions. Close Menu, Escape, 1 of 4",
                "sort: a-z/by class, Home",
                # Down again wraps into the list at its first row.
                "Select an item. Corpses, 1 of 4",
                # Up past the first row: the bar kept its selection.
                "Actions. sort: a-z/by class, Home, 2 of 4",
                "Actions. sort: a-z/by class, Home, 2 of 4",
                "Select an item. bronze dagger, penetration 1, damage 1d2, 4 of 4",
            ],
        )
        pieces = bar["operations"][1]["pieces"]
        self.assertEqual(
            (pieces[0]["key"], pieces[0]["value"]["text"]), ("role", "pick-actions")
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_every_vertical_stop_of_a_pickup_cuts_the_one_before(self) -> None:
        (heartbeat, bottom_row, row_end, bar, bar_right, bar_end, top_row,
         top_end, bar_again, resync, _ask, bar_again_end, bottom_again,
         bottom_end) = fixture("qud-pick-actions")
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        coordinator.handle(heartbeat)
        recorder.wait_for(type="source_heartbeat", screen="PickGameObject")
        self.cut_in_turn(coordinator, recorder, backend, [bottom_row])
        # Retiring a list never stops its speech: until the bar spoke, the
        # captured Down past the last row changed nothing audible.
        self.apply(coordinator, recorder, row_end)
        self.assertEqual(recorder.of("utterance_terminal"), [])
        self.cut_in_turn(
            coordinator, recorder, backend, [bar, bar_right], after=bottom_row
        )
        self.apply(coordinator, recorder, bar_end)
        self.cut_in_turn(coordinator, recorder, backend, [top_row], after=bar_right)
        self.apply(coordinator, recorder, top_end)
        self.cut_in_turn(coordinator, recorder, backend, [bar_again], after=top_row)
        # The resync before an input restates the live bar without a trigger,
        # and the bar's announcement keeps playing.
        started = len(backend.records)
        self.apply(coordinator, recorder, resync)
        self.assertNotIn(
            resync["transaction_id"],
            [event["trigger_id"] for event in recorder.of("automatic_trigger")],
        )
        self.assertEqual(len(backend.records), started)
        self.apply(coordinator, recorder, bar_again_end)
        self.cut_in_turn(
            coordinator, recorder, backend, [bottom_again], after=bar_again
        )
        self.apply(coordinator, recorder, bottom_end)
        backend.release()
        self.assertEqual(self.terminal(recorder, bottom_again), ("spoken", None))
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Select an item. bronze dagger, penetration 1, damage 1d2, 4 of 4",
                "Actions. Close Menu, Escape, 1 of 4",
                "sort: a-z/by class, Home",
                "Select an item. Corpses, 1 of 4",
                "Actions. sort: a-z/by class, Home, 2 of 4",
                "Select an item. bronze dagger, penetration 1, damage 1d2, 4 of 4",
            ],
        )
        self.assertEqual(recorder.of("automatic_outcome"), [])
        self.assert_no_repeat_rejection(recorder)

    def test_identical_rows_cut_and_restart_on_every_move(self) -> None:
        mirror = qud_listen.BridgeMirror()
        opening = mirror.begin_ui_list(
            "pick-item", "Select an item", self.CORPSES, 1
        )[0]
        down = mirror.update_ui_focus("snapjaw corpse", 2)[0]
        back = mirror.update_ui_focus("snapjaw corpse", 1)[0]
        again = mirror.update_ui_focus("snapjaw corpse", 2)[0]
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        self.cut_in_turn(coordinator, recorder, backend, [opening, down, back, again])
        backend.release()
        self.assertEqual(self.terminal(recorder, again), ("spoken", None))
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["Select an item. snapjaw corpse, 2 of 4"] + ["snapjaw corpse"] * 3,
        )
        self.assertEqual(recorder.of("automatic_outcome"), [])
        self.assert_no_repeat_rejection(recorder)

    def test_identical_popup_choices_cut_the_body_and_its_queued_choice(self) -> None:
        mirror = qud_listen.BridgeMirror()
        popup, options = mirror.begin_popup(
            "Sell which one?", "", ["bronze dagger", "bronze dagger", "Cancel"]
        )
        second = mirror.update_popup_focus("bronze dagger", 1)[0]
        back = mirror.update_popup_focus("bronze dagger", 0)[0]
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        self.cut_in_turn(coordinator, recorder, backend, [popup])
        self.accept(coordinator, recorder, options)
        self.assertEqual(self.spoken(backend), ["Sell which one?"])
        self.cut_in_turn(coordinator, recorder, backend, [second, back], after=popup)
        self.assertEqual(
            self.terminal(recorder, options), ("cancelled", "superseded")
        )
        backend.release()
        self.assertEqual(self.terminal(recorder, back), ("spoken", None))
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["Sell which one?", "bronze dagger", "bronze dagger"],
            "the queued opening choice must not survive the first move",
        )
        self.assertEqual(recorder.of("automatic_outcome"), [])
        self.assert_no_repeat_rejection(recorder)

    def item_actions_over_their_row(self):
        mirror = qud_listen.BridgeMirror()
        opening = mirror.begin_ui_list(
            "pick-item", "Select an item", ["Missile Weapons", self.BOW], 0
        )[0]
        row = mirror.update_ui_focus(self.BOW, 1)[0]
        row_end = mirror.end_ui_list()[0]
        # Space on the row: the action menu's body is the item's own name,
        # the empty-message title fallback.
        popup, options = mirror.begin_popup(
            "", self.BOW, self.ITEM_ACTIONS, selected_index=2
        )
        return mirror, opening, row, row_end, popup, options

    def test_item_actions_cut_their_still_speaking_row_and_navigation_cuts_both(
        self,
    ) -> None:
        mirror, opening, row, row_end, popup, options = (
            self.item_actions_over_their_row()
        )
        attack = mirror.update_popup_focus("attack", 3)[0]
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        self.cut_in_turn(coordinator, recorder, backend, [opening, row])
        self.apply(coordinator, recorder, row_end)
        self.cut_in_turn(coordinator, recorder, backend, [popup], after=row)
        self.accept(coordinator, recorder, options)
        self.assertEqual(self.spoken(backend)[-2:], [self.BOW, self.BOW])
        self.cut_in_turn(coordinator, recorder, backend, [attack], after=popup)
        self.assertEqual(
            self.terminal(recorder, options), ("cancelled", "superseded")
        )
        backend.release()
        self.assertEqual(self.terminal(recorder, attack), ("spoken", None))
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["Select an item. Missile Weapons, 1 of 2", self.BOW, self.BOW, "attack"],
        )
        self.assertEqual(recorder.of("automatic_outcome"), [])
        self.assert_no_repeat_rejection(recorder)

    def test_item_actions_speak_body_then_opening_choice_when_nothing_moves(
        self,
    ) -> None:
        _mirror, opening, row, row_end, popup, options = (
            self.item_actions_over_their_row()
        )
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        self.cut_in_turn(coordinator, recorder, backend, [opening, row])
        self.apply(coordinator, recorder, row_end)
        self.cut_in_turn(coordinator, recorder, backend, [popup], after=row)
        self.accept(coordinator, recorder, options)
        self.assertEqual(
            self.spoken(backend)[-1], self.BOW,
            "the opening choice started before the body finished",
        )
        backend.release()
        self.assertEqual(self.terminal(recorder, popup), ("spoken", None))
        self.assertEqual(self.terminal(recorder, options), ("spoken", None))
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Select an item. Missile Weapons, 1 of 2",
                self.BOW,
                self.BOW,
                "get, 3 of 5",
            ],
        )
        intended = {
            event["trigger_id"]: event["speaker_message"]["delivery"]
            for event in recorder.of("utterance_intended")
        }
        self.assertEqual(intended[popup["transaction_id"]], "interrupt")
        self.assertEqual(intended[options["transaction_id"]], "queue_no_repeat")
        self.assert_no_repeat_rejection(recorder)

    def test_an_identical_list_begun_again_restarts_but_a_restatement_is_silent(
        self,
    ) -> None:
        mirror = qud_listen.BridgeMirror()
        rows = qud_listen.PICK_ROWS
        first = mirror.begin_ui_list("pick-item", "Select an item", rows, 3)[0]
        first_end = mirror.end_ui_list()[0]
        again = mirror.begin_ui_list("pick-item", "Select an item", rows, 3)[0]
        moved = mirror.update_ui_focus(rows[2], 2)[0]
        # The mod never restates an unchanged focus (UpdateUiFocus is
        # change-only); send the same operations again as an ordinary
        # transaction to show the Reader's ledger, not the Speaker, keeps an
        # unchanged state silent.
        restated = mirror._send_transaction(moved["operations"])[-1]
        resync = mirror.send_input("read_collection")[0]
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        self.cut_in_turn(coordinator, recorder, backend, [first])
        self.apply(coordinator, recorder, first_end)
        self.cut_in_turn(coordinator, recorder, backend, [again, moved], after=first)
        started = len(backend.records)
        self.apply(coordinator, recorder, restated)
        outcome = recorder.wait_for(
            type="automatic_outcome", trigger_id=restated["transaction_id"]
        )
        self.assertEqual(outcome["status"], "duplicate")
        self.apply(coordinator, recorder, resync)
        self.assertEqual(len(backend.records), started)
        backend.release()
        self.assertEqual(self.terminal(recorder, moved), ("spoken", None))
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Select an item. bronze dagger, penetration 1, damage 1d2, 4 of 4",
                "Select an item. bronze dagger, penetration 1, damage 1d2, 4 of 4",
                "Melee Weapons",
            ],
        )
        self.assert_no_repeat_rejection(recorder)

    def test_moves_are_accepted_while_stopped_speech_is_still_exiting(self) -> None:
        mirror = qud_listen.BridgeMirror()
        opening = mirror.begin_ui_list(
            "pick-item", "Select an item", self.CORPSES, 0
        )[0]
        down = mirror.update_ui_focus("snapjaw corpse", 1)[0]
        further = mirror.update_ui_focus("snapjaw corpse", 2)[0]
        back = mirror.update_ui_focus("snapjaw corpse", 1)[0]
        coordinator, recorder, backend = self.runtime(backend=LingeringBackend())
        self.addCleanup(backend.release)

        self.accept(coordinator, recorder, opening)
        backend.wait_for_starts(1)
        self.accept(coordinator, recorder, down)
        self.assertTrue(backend.operations[0].stop_requested.wait(1))
        # The stopped announcement is still exiting: nothing else started and
        # it has no terminal yet.
        self.assertEqual(len(backend.records), 1)
        self.assertEqual(recorder.of("utterance_terminal"), [])
        backend.operations[0].reap()
        self.assertEqual(
            self.terminal(recorder, opening), ("cancelled", "superseded")
        )
        backend.wait_for_starts(2)
        # Moving to the identical label at index 2 stops the current
        # "snapjaw corpse", whose synthesizer lingers.
        self.accept(coordinator, recorder, further)
        self.assertTrue(backend.operations[1].stop_requested.wait(1))
        # A rapid return to index 1 matches both the queued move and the
        # stopped speech; it is accepted and replaces the queued move.
        self.accept(coordinator, recorder, back)
        self.assertEqual(
            self.terminal(recorder, further), ("cancelled", "superseded")
        )
        self.assertEqual(len(backend.records), 2)
        backend.operations[1].reap()
        self.assertEqual(self.terminal(recorder, down), ("cancelled", "superseded"))
        backend.wait_for_starts(3)
        backend.operations[2].reap()
        self.assertEqual(self.terminal(recorder, back), ("spoken", None))
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["Select an item. Corpses, 1 of 4", "snapjaw corpse", "snapjaw corpse"],
        )
        self.assertEqual(recorder.of("automatic_outcome"), [])
        self.assert_no_repeat_rejection(recorder)

    def test_a_nested_popup_cuts_the_talk_page_and_keeps_its_own_order(self) -> None:
        mirror = qud_listen.BridgeMirror()
        page, choices = mirror.begin_talk_page(
            "Mehmet", "Live and drink.", ["Share water.", "Farewell."]
        )
        popup, options = mirror.begin_popup(
            "Sharing your water begins the water ritual.", "Water ritual",
            ["Accept", "Decline"],
        )
        decline = mirror.update_popup_focus("Decline", 1)[0]
        popup_end = mirror.end_popup()[0]
        resync, ask = mirror.send_input("read_collection")
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        self.cut_in_turn(coordinator, recorder, backend, [page])
        self.accept(coordinator, recorder, choices)
        self.cut_in_turn(coordinator, recorder, backend, [popup], after=page)
        self.assertEqual(
            self.terminal(recorder, choices), ("cancelled", "superseded")
        )
        self.accept(coordinator, recorder, options)
        self.assertEqual(
            self.spoken(backend)[-1], "Sharing your water begins the water ritual."
        )
        self.cut_in_turn(coordinator, recorder, backend, [decline], after=popup)
        self.assertEqual(
            self.terminal(recorder, options), ("cancelled", "superseded")
        )
        backend.release()
        self.assertEqual(self.terminal(recorder, decline), ("spoken", None))
        self.apply(coordinator, recorder, popup_end)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Mehmet. Live and drink.",
                "Sharing your water begins the water ritual.",
                "Decline",
                # The talk page is live underneath; the read key returns to it.
                "Mehmet. Live and drink.",
            ],
        )
        intended = {
            event["trigger_id"]: event["speaker_message"]["delivery"]
            for event in recorder.of("utterance_intended")
        }
        self.assertEqual(intended[page["transaction_id"]], "interrupt_no_repeat")
        self.assertEqual(intended[choices["transaction_id"]], "queue_no_repeat")
        self.assertEqual(intended[popup["transaction_id"]], "interrupt")
        self.assertEqual(intended[options["transaction_id"]], "queue_no_repeat")
        self.assertEqual(intended[decline["transaction_id"]], "interrupt")
        self.assert_no_repeat_rejection(recorder)


class TabRuntimeTests(QudRuntimeCase):
    def test_sheet_open_and_tab_change_announce_then_retire(self) -> None:
        (equipment, equipment_end, skills, resync, ask, skills_end) = fixture(
            "qud-tab"
        )
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, equipment)
        self.apply(coordinator, recorder, equipment_end)
        self.speak(coordinator, recorder, skills)
        self.apply(coordinator, recorder, resync)
        # The tab is automatic-only: F4 remains owned by the highlighted
        # detail or list, and falls back when neither is present.
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, skills_end)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["Equipment, 1 of 8", "Skills, 3 of 8", FALLBACK],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_mirror_uses_one_based_positions_and_end_then_begin(self) -> None:
        mirror = qud_listen.BridgeMirror()
        opened = mirror.emit_tab("Equipment", 1, 8)
        self.assertNotEqual(opened, [])
        pieces = opened[-1]["operations"][1]["pieces"]
        self.assertEqual([piece["key"] for piece in pieces],
                         ["label", "index", "count"])
        self.assertEqual(pieces[1]["value"]["integer"], 1)
        changed = mirror.emit_tab("Skills", 3, 8)
        self.assertTrue(any(
            operation.get("op") == "end_lifetime"
            for datagram in changed
            for operation in datagram.get("operations", [])
        ))
        self.assertEqual(mirror.emit_tab("Skills", 0, 8), [])
        self.assertNotEqual(mirror.end_tab(), [])
        self.assertEqual(mirror.end_tab(), [])


class SheetReplayCase(QudRuntimeCase):
    """Replays a whole fixture: every automatic transaction is waited out
    to its terminal, every input to its command terminal."""

    def replay(self, coordinator, recorder, datagrams: list[dict]) -> None:
        automatic = {
            blazon_map.structure.collection_kind
            for blazon_map in qud_maps()
            if blazon_map.voice.trigger == "automatic"
        }
        for datagram in datagrams:
            if datagram["type"] == "input":
                self.read(coordinator, recorder, datagram)
                continue
            speaks = not datagram.get("resync") and any(
                operation["op"] == "replace"
                and operation["collection"]["kind"] in automatic
                for operation in datagram["operations"]
            )
            if speaks:
                self.speak(coordinator, recorder, datagram)
            else:
                self.apply(coordinator, recorder, datagram)

    def read_now(self, datagrams: list[dict]) -> str | None:
        reader = Reader(qud_maps())
        for datagram in datagrams:
            if datagram["type"] == "transaction":
                self.assertEqual(reader.apply_transaction(datagram).status, "applied")
        result = reader.read(Command("command:f4", "read_collection", 0))
        return None if result.intent is None else result.intent.text


SKILLS_ENTRY = "Skills. Wayfaring, partially learned, collapsed, 100 SP, 1 of 10 powers, 5 of 5"
BERSERK_DETAIL = qud_listen.BERSERK_DETAIL


class SheetPointsRuntimeTests(SheetReplayCase):
    def test_balance_speaks_on_entry_after_spending_and_on_f10_only(self) -> None:
        # The Skills tab displays a header balance separately from row costs.
        # The balance follows the list announcement on entry, speaks again
        # after a purchase and follows vitals on F10. Cursor movement leaves
        # it silent. Paging to Attributes and Powers speaks that tab's
        # attribute and mutation points. Buy Mutation speaks the change
        # without a rebuild.
        coordinator, recorder, backend = self.runtime()
        self.replay(coordinator, recorder, fixture("qud-sheet-points"))
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Skills, 1 of 8",
                SKILLS_ENTRY,
                "Skill points: 304.",
                qud_listen.WAYFARING_DETAIL,
                # F4 keeps the highlighted row's description.
                qud_listen.WAYFARING_DETAIL,
                "Berserk!, unlearned, 300 SP",
                BERSERK_DETAIL,
                "Skills. Berserk!, learned, 4 of 5",
                "Skill points: 4.",
                BERSERK_DETAIL,
                qud_listen.VITALS_BODY,
                "Skill points: 4.",
                "Attributes & Powers, 2 of 8",
                "Attributes & Powers. STR: 31, 1 of 6",
                "Attribute points: 0. Mutation points: 5.",
                qud_listen.STRENGTH_DETAIL,
                "Attribute points: 0. Mutation points: 1.",
                "Equipment, 3 of 8",
                FALLBACK,
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_a_tab_without_mutations_speaks_attribute_points_and_answers_f4(self) -> None:
        coordinator, recorder, backend = self.runtime()
        self.replay(coordinator, recorder, fixture("qud-sheet-points-true-kin"))
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Attributes & Powers, 2 of 8",
                "Attributes & Powers. STR: 31, 1 of 6",
                "Attribute points: 2.",
                # No row detail is live, so F4 reaches the balance before the
                # focus and the list.
                "Attribute points: 2.",
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_the_balance_queues_behind_its_list_and_a_move_cuts_it(self) -> None:
        # The list announcement interrupts, and an interrupt flushes the
        # queue: the balance survives only because the mod sends it after
        # the list, and a cursor move cuts it with the rest.
        mirror = qud_listen.BridgeMirror()
        points = mirror.points
        tab = qud_listen.SKILLS_TAB
        points.present(tab, qud_listen.skill_points(304))
        (listed,) = mirror.begin_ui_list("skills", "Skills", qud_listen.SKILL_ROWS,
                                         selected_index=4)
        (balance,) = points.after_list_begin(tab, tab)
        (detail,) = mirror.update_ui_detail(4, qud_listen.WAYFARING_DETAIL)
        (moved,) = mirror.update_ui_focus(qud_listen.SKILL_ROWS[3], 3)
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        coordinator.handle(listed)
        recorder.wait_for(type="speaker_accepted", trigger_id=listed["transaction_id"])
        backend.wait_for_starts(1)
        for datagram in (balance, detail):
            coordinator.handle(datagram)
            recorder.wait_for(
                type="speaker_accepted", trigger_id=datagram["transaction_id"]
            )
        self.assertEqual(self.spoken(backend), [SKILLS_ENTRY])
        self.assertEqual(recorder.of("utterance_terminal"), [])

        coordinator.handle(moved)
        for datagram in (listed, balance, detail):
            terminal = recorder.wait_for(
                type="utterance_terminal", trigger_id=datagram["transaction_id"]
            )
            self.assertEqual(terminal["status"], "cancelled")
        backend.release()
        recorder.wait_for(type="utterance_terminal", trigger_id=moved["transaction_id"])
        coordinator.close()

        self.assertEqual(
            self.spoken(backend), [SKILLS_ENTRY, "Berserk!, unlearned, 300 SP"]
        )
        intended = {
            event["trigger_id"]: event["speaker_message"]
            for event in recorder.of("utterance_intended")
        }
        self.assertEqual(intended[balance["transaction_id"]]["delivery"], "supplant")
        self.assertEqual(intended[balance["transaction_id"]]["category"], "points")
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_the_balance_played_before_its_list_would_be_flushed(self) -> None:
        # Why the mod orders it: the same balance sent first is cancelled by
        # the list announcement that follows.
        mirror = qud_listen.BridgeMirror()
        (early,) = mirror.emit_sheet_points(qud_listen.skill_points(304), True)
        (listed,) = mirror.begin_ui_list("skills", "Skills", qud_listen.SKILL_ROWS,
                                         selected_index=4)
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        coordinator.handle(early)
        recorder.wait_for(type="speaker_accepted", trigger_id=early["transaction_id"])
        backend.wait_for_starts(1)
        coordinator.handle(listed)
        terminal = recorder.wait_for(
            type="utterance_terminal", trigger_id=early["transaction_id"]
        )
        self.assertEqual(terminal["status"], "cancelled")
        backend.release()
        recorder.wait_for(type="utterance_terminal", trigger_id=listed["transaction_id"])
        coordinator.close()

    def test_row_detail_popup_and_coach_mark_outrank_a_balance_for_f4(self) -> None:
        tab = qud_listen.SKILLS_TAB

        def skills(mirror):
            mirror.points.present(tab, qud_listen.skill_points(304))
            sent = mirror.begin_ui_list("skills", "Skills", qud_listen.SKILL_ROWS,
                                        selected_index=4)
            return sent + mirror.points.after_list_begin(tab, tab)

        mirror = qud_listen.BridgeMirror()
        sent = skills(mirror) + mirror.update_ui_detail(4, qud_listen.WAYFARING_DETAIL)
        self.assertEqual(self.read_now(sent), qud_listen.WAYFARING_DETAIL)
        sent += mirror.update_ui_focus(qud_listen.SKILL_ROWS[0], 0)
        sent += mirror.update_ui_detail(0, None)
        self.assertEqual(self.read_now(sent), "Skill points: 304.")

        mirror = qud_listen.BridgeMirror()
        sent = skills(mirror) + mirror.begin_popup(
            "Are you sure you want to buy Berserk! for 300 sp?", "", ["Yes", "No"])
        self.assertEqual(
            self.read_now(sent), "Are you sure you want to buy Berserk! for 300 sp?")

        mirror = qud_listen.BridgeMirror()
        sent = skills(mirror) + mirror.emit_tutorial(
            "Buy a skill.", "control", "SkillsAndPowersLine")
        self.assertEqual(self.read_now(sent), "Buy a skill.")

    def test_mirror_waits_falls_back_restates_and_retires(self) -> None:
        # The Python port of BlazonSheetPoints, pinned to the same cases the
        # C# harness (tools/qud/test/sheet) drives through the real class.
        mirror = qud_listen.BridgeMirror()
        points = mirror.points
        skills = qud_listen.SKILLS_TAB
        attributes = qud_listen.ATTRIBUTES_TAB
        mirror_cls = qud_listen.SheetPointsMirror

        def kinds(sent):
            return [
                operation.get("collection", {}).get("kind")
                or operation["lifetime"]["kind"]
                for datagram in sent
                for operation in datagram["operations"]
                if operation["op"] != "upsert"
            ]

        points.observe(skills, qud_listen.skill_points(304))
        self.assertEqual(points.sweep(attributes, 200), [],
                         "a drawn tab that was never shown stays quiet")
        points.present(skills, qud_listen.skill_points(304))
        # Counted from the first sweep that sees the tab shown.
        self.assertEqual(points.sweep(skills, mirror_cls.ENTRY_WAIT_FRAMES), [])
        entry = points.sweep(skills)
        self.assertEqual(kinds(entry), ["qud.skill-points.state"])
        self.assertEqual(points.after_list_begin(skills, skills), [])
        points.observe(skills, qud_listen.skill_points(4))
        self.assertEqual(points.sweep(skills, mirror_cls.CHANGE_WAIT_FRAMES - 1), [])
        change = points.sweep(skills)
        self.assertEqual(kinds(change), ["qud.skill-points.state"])
        self.assertEqual(
            change[0]["operations"][1]["collection"]["lifetime"],
            entry[0]["operations"][1]["collection"]["lifetime"],
        )
        restated = points.restate(skills)
        self.assertEqual(kinds(restated),
                         ["sheet_points_instance", "qud.skill-points.state"])
        points.present(attributes, qud_listen.attribute_points(0, 5, "Mutation", True))
        self.assertEqual(kinds(points.sweep(attributes)), ["sheet_points_instance"])
        self.assertEqual(kinds(points.after_list_begin(skills, attributes)), [])
        self.assertEqual(kinds(points.after_list_begin(attributes, attributes)),
                         ["qud.attribute-points.state"])
        # A popup's view retires it; the return waits for the list again.
        self.assertEqual(kinds(points.sweep(None)), ["sheet_points_instance"])
        points.observe(attributes, qud_listen.attribute_points(0, 1, "Mutation", True))
        self.assertEqual(points.sweep(attributes, mirror_cls.ENTRY_WAIT_FRAMES), [])
        self.assertEqual(kinds(points.sweep(attributes)),
                         ["qud.attribute-points.state"])
        self.assertEqual(kinds(points.sweep(None)), ["sheet_points_instance"])
        self.assertEqual(points.restate(None), [],
                         "no F10 balance once the sheet has closed")


class QuestRuntimeTests(SheetReplayCase):
    def test_quest_rows_speak_title_then_labelled_origin_and_objectives(self) -> None:
        # Label the giver and place where the quest was given so an origin
        # such as "subterranean salt marsh" cannot sound like the destination.
        # Keep the giver label when the giver is unknown.
        coordinator, recorder, backend = self.runtime()
        self.replay(coordinator, recorder, fixture("qud-quests"))
        coordinator.close()

        desert = qud_listen.QUEST_DESERT
        marsh = qud_listen.QUEST_SALT_MARSH
        garrisons = (
            f"Quest giver: unknown. Given at: {desert}. Objectives: Visit the "
            "Garrisons of Dakesh. Travel to the historical site of the "
            "Garrisons of Dakesh."
        )
        recover_origin = f"Quest giver: unknown. Given at: {marsh}."
        self.assertEqual(
            self.spoken(backend),
            [
                "Quests, 6 of 8",
                "Quests. Visit the Garrisons of Dakesh, 1 of 4",
                garrisons,
                # F4 reads the row's origin and objectives.
                garrisons,
                "A Canticle for Barathrum",
                "Quest giver: Argyve. Given at: Joppa. Objectives: Locate the "
                "Barathrumite Enclave. Locate the Barathrumite enclave within "
                "Grit Gate. Speak with the Barathrumites. Ask the Barathrumites "
                "about Argyve's strange signal. Completed: Travel to Grit Gate.",
                "Recover Boy of Union, Crabsgift",
                recover_origin + " Objectives: Locate Kimrivah Tavern. Travel to "
                "the historical site of Kimrivah Tavern. Recover Boy of Union, "
                "Crabsgift. Recover Boy of Union, Crabsgift at Sur.",
                # Collapsed: title and state, then the origin alone.
                "Quests. Recover Boy of Union, Crabsgift, collapsed, 4 of 4",
                recover_origin,
                recover_origin,
                # The quest ended with its list.
                FALLBACK,
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_every_shape_speaks_its_groups(self) -> None:
        step = qud_listen.quest_step

        def spoken(summary: dict) -> str:
            mirror = qud_listen.BridgeMirror()
            sent = mirror.begin_ui_list("quests", "Quests", ["Quest"])
            sent += mirror.update_quest(0, summary)
            return self.read_now(sent)

        failed = qud_listen.compose_quest(
            "Love and Fear", "Neelahind", "Bey Lah", True,
            [
                step("Rescue an Imperiled Love",
                     "Intervene before the fate of the lovers is sealed.", 0,
                     failed=True, finished=True, collapse=True, optional=True),
                step("Speak to Warden Neelahind",
                     "Speak to Warden Neelahind, who was close friends with Eskhind.", 1),
            ])
        self.assertEqual(failed["form"], qud_listen.QUEST_FORM_EVERY_GROUP)
        self.assertEqual(
            spoken(failed),
            "Quest giver: Neelahind. Given at: Bey Lah. Open objectives, 1: "
            "Speak to Warden Neelahind. Speak to Warden Neelahind, who was "
            "close friends with Eskhind. Completed objectives, 0:   Failed "
            "objectives, 1: Optional: Rescue an Imperiled Love.",
        )

        done = qud_listen.compose_quest(
            "Fetch", "{{K|}}", None, True,
            [step("Find it", "Somewhere.", finished=True, collapse=True)])
        self.assertEqual((done["giver"], done["giver_known"]), ("unknown", 0))
        self.assertEqual((done["location"], done["location_known"]), ("unknown", 0))
        self.assertEqual(
            spoken(done),
            "Quest giver: unknown. Given at: unknown. Completed: Find it.",
        )

        bonus = qud_listen.compose_quest(
            "More Than a Willing Spirit", "Argyve", "Joppa", True,
            [
                step("Prepare Defenses", "Power laser emplacements.", 1, optional=True),
                step("Hidden", "Never drawn.", 2, hidden=True),
                step("Travel to the golem", "Find it.", 0, finished=True,
                     collapse=False),
            ],
            ["12", "18"])
        self.assertEqual(bonus["objective_count"], 1, "a bonus is not a step")
        self.assertEqual(
            spoken(bonus),
            "Quest giver: Argyve. Given at: Joppa. Objectives: Optional: "
            "Prepare Defenses. Power laser emplacements. Bonus reward for "
            "completing this quest by level 12. Bonus reward for completing "
            "this quest by level 18. Completed: Travel to the golem. Find it.",
        )

        nothing = qud_listen.compose_quest(
            "Secret", "Mehmet", "Joppa", True, [step("Hush", hidden=True)])
        self.assertEqual(nothing["form"], qud_listen.QUEST_FORM_ORIGIN_ONLY)
        self.assertEqual(spoken(nothing), "Quest giver: Mehmet. Given at: Joppa.")

    def test_quest_rows_rank_with_the_description_for_f4(self) -> None:
        origin = (
            f"Quest giver: unknown. Given at: {qud_listen.QUEST_DESERT}."
        )

        def quests(mirror):
            sent = mirror.begin_ui_list("quests", "Quests", qud_listen.QUEST_ROWS)
            return sent + mirror.update_quest(
                0, qud_listen.quest_garrisons(expanded=False))

        mirror = qud_listen.BridgeMirror()
        sent = quests(mirror)
        self.assertEqual(self.read_now(sent), origin)
        sent += mirror.update_quest(0, None)
        self.assertEqual(self.read_now(sent),
                         "Quests. Visit the Garrisons of Dakesh, 1 of 4")

        mirror = qud_listen.BridgeMirror()
        sent = quests(mirror) + mirror.emit_tutorial(
            "Read your quests.", "control", "Quests")
        self.assertEqual(self.read_now(sent), origin,
                         "the row outranks the coach mark, as a description does")

        mirror = qud_listen.BridgeMirror()
        sent = quests(mirror) + mirror.begin_popup(
            "You have no active quests.", "", ["OK"])
        self.assertEqual(self.read_now(sent), "You have no active quests.")

    def test_the_mirror_mirrors_the_csharp_composition(self) -> None:
        # The same cases and expected strings as tools/qud/test/sheet.
        recover = qud_listen.quest_recover()
        self.assertEqual(recover["title"], "Recover Boy of Union, Crabsgift")
        self.assertEqual((recover["giver"], recover["giver_known"]), ("unknown", 0))
        self.assertEqual(recover["location_known"], 1)
        self.assertEqual(recover["form"], qud_listen.QUEST_FORM_OBJECTIVES)
        self.assertEqual(recover["objective_count"], 2)
        self.assertEqual(recover["completed"], " ")
        collapsed = qud_listen.quest_canticle(expanded=False)
        self.assertEqual(
            {key: collapsed[key] for key in (
                "form", "expanded", "objectives", "objective_count",
                "completed", "completed_count", "failed", "failed_count")},
            {"form": 0, "expanded": 0, "objectives": " ", "objective_count": 0,
             "completed": " ", "completed_count": 0, "failed": " ",
             "failed_count": 0},
        )
        self.assertEqual(list(recover), list(qud_listen.QUEST_KEYS))
        mirror = qud_listen.BridgeMirror()
        mirror.begin_ui_list("quests", "Quests", qud_listen.QUEST_ROWS)
        (sent,) = mirror.update_quest(3, recover)
        self.assertEqual(
            [piece["key"] for piece in sent["operations"][1]["pieces"]],
            list(qud_listen.QUEST_KEYS),
        )
        self.assertEqual(mirror.update_quest(3, qud_listen.quest_recover()), [])
        ended = mirror.end_ui_list()
        self.assertEqual(
            [operation["lifetime"]["kind"]
             for datagram in ended for operation in datagram["operations"]],
            ["quest_instance", "ui_list_instance"],
        )


class TerminalRuntimeTests(QudRuntimeCase):
    def test_terminal_open_retires_look_and_cursor_before_explicit_read(self) -> None:
        mirror = qud_listen.BridgeMirror()
        reader = Reader(qud_maps())

        for datagram in mirror.emit_look("bronze dagger", "A short blade."):
            reader.apply_transaction(datagram)
        for datagram in mirror.emit_cursor("bronze dagger", "one north"):
            reader.apply_transaction(datagram)
        for datagram in mirror.begin_terminal("TERMINAL BODY", ["Action"]):
            reader.apply_transaction(datagram)

        self.assertIsNone(reader.store.collection("qud.look.state"))
        self.assertIsNone(reader.store.collection("qud.cursor.state"))
        result = reader.read(Command("terminal-read", "read_collection", 0))
        self.assertIsNone(result.reason)
        self.assertIsNotNone(result.intent)
        self.assertEqual(result.intent.text, "TERMINAL BODY")
        self.assertEqual(result.intent.lineage.voice_map, "qud.en.terminal@0.1.0")

    def test_terminal_footer_does_not_overwrite_body_for_explicit_read(self) -> None:
        body = "MAIN BODY"
        footer = "FOOTER STATUS"
        mirror = qud_listen.BridgeMirror()
        reader = Reader(qud_maps())

        for datagram in mirror.begin_terminal(body, ["Action"], footer=footer):
            reader.apply_transaction(datagram)

        state = reader.store.collection("qud.terminal.state")
        footer_state = reader.store.collection("qud.terminal.footer.state")
        self.assertIsNotNone(state)
        self.assertIsNotNone(footer_state)
        self.assertNotEqual(state.members, footer_state.members)

        result = reader.read(Command("terminal-read", "read_collection", 0))
        self.assertIsNone(result.reason)
        self.assertIsNotNone(result.intent)
        self.assertEqual(result.intent.text, body)
        self.assertEqual(result.intent.lineage.voice_map, "qud.en.terminal@0.1.0")

    def test_terminal_open_focus_transition_footer_read_and_retire(self) -> None:
        (
            heartbeat, main, main_options, main_footer, focus, main_end,
            goodbye, goodbye_options, goodbye_focus, resync, ask,
            goodbye_end, ask_after_close,
        ) = fixture("qud-terminal")
        coordinator, recorder, backend = self.runtime()

        coordinator.handle(heartbeat)
        recorder.wait_for(type="source_heartbeat", screen="CyberneticsTerminalScreen")
        self.speak(coordinator, recorder, main)
        self.speak(coordinator, recorder, main_options)
        self.speak(coordinator, recorder, main_footer)
        self.speak(coordinator, recorder, focus)
        self.apply(coordinator, recorder, main_end)
        self.speak(coordinator, recorder, goodbye)
        self.speak(coordinator, recorder, goodbye_options)
        self.speak(coordinator, recorder, goodbye_focus)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, goodbye_end)
        self.read(coordinator, recorder, ask_after_close)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Welcome, Aristocrat, to a becoming nook. You are one step closer to "
                "the Grand Unification. Please choose from the following options.",
                "Learn About Cybernetics, 1 of 4",
                "Credits: 2  License Tier: 4  Points Used: 1",
                "Install Cybernetics",
                "You are no aristocrat. Goodbye.",
                "..., 1 of 2",
                "attempt hack",
                "You are no aristocrat. Goodbye.",
                FALLBACK,
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_terminal_mirror_selection_baseline_and_transition(self) -> None:
        mirror = qud_listen.BridgeMirror()
        opened = mirror.begin_terminal(
            "Welcome, Aristocrat.",
            ["Learn About Cybernetics", "Install Cybernetics"],
            selected_index=1,
            footer="Credits: 1  License Tier: 2  Points Used: 0",
        )

        self.assertEqual(len(opened), 3)
        pieces = opened[1]["operations"][1]["pieces"]
        self.assertEqual(
            [piece["key"] for piece in pieces[:4]],
            ["count", "selected_index", "selected_position", "selected_label"],
        )
        self.assertEqual(pieces[1]["value"]["integer"], 1)
        self.assertEqual(pieces[2]["value"]["integer"], 2)
        self.assertEqual(pieces[3]["value"]["text"], "Install Cybernetics")
        self.assertEqual(mirror.update_terminal_focus("Install Cybernetics", 1), [])
        self.assertNotEqual(
            mirror.update_terminal_focus("Learn About Cybernetics", 0), []
        )
        changed = mirror.begin_terminal("You are no aristocrat. Goodbye.", ["..."])
        self.assertTrue(any(
            operation.get("op") == "end_lifetime"
            for datagram in changed
            for operation in datagram.get("operations", [])
        ))
        self.assertNotEqual(mirror.end_terminal(), [])

    def test_body_row_is_distinct_from_option_zero_and_reads_as_the_body(self) -> None:
        body = "Welcome, Aristocrat. Please choose from the following options."
        options = ["Learn About Cybernetics", "Install Cybernetics"]
        mirror = qud_listen.BridgeMirror()
        opened = mirror.begin_terminal(body, options, selected_index=0)

        # CyberneticsTerminalScreen.Show starts on visual row 1. Its first
        # later poll is the opening baseline, not a focus change.
        self.assertEqual(mirror.observe_terminal_row(body, options, 1), [])

        body_focus = mirror.observe_terminal_row(body, options, 0)
        self.assertEqual(len(body_focus), 1)
        pieces = body_focus[0]["operations"][1]["pieces"]
        self.assertEqual(pieces[0]["value"]["text"], body)
        self.assertEqual(pieces[1]["value"]["integer"], -1)
        self.assertEqual(
            mirror.observe_terminal_row(body, options, 0), [],
            "a repeated poll of body row 0 must deduplicate",
        )

        # While the body row is focused, explicit read remains the full
        # terminal body. Returning to visual row 1 is a real move back to
        # option 0 and must speak even though option 0 was the open baseline.
        resync, ask = mirror.send_input("read_collection")
        option_focus = mirror.observe_terminal_row(body, options, 1)
        self.assertEqual(len(option_focus), 1)
        option_pieces = option_focus[0]["operations"][1]["pieces"]
        self.assertEqual(option_pieces[0]["value"]["text"], options[0])
        self.assertEqual(option_pieces[1]["value"]["integer"], 0)
        self.assertEqual(
            mirror.observe_terminal_row(body, options, 1), [],
            "a repeated poll of option 0 must deduplicate",
        )

        coordinator, recorder, backend = self.runtime()
        for datagram in opened:
            self.speak(coordinator, recorder, datagram)
        self.speak(coordinator, recorder, body_focus[0])
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.speak(coordinator, recorder, option_focus[0])
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                body,
                "Learn About Cybernetics, 1 of 2",
                body,
                body,
                "Learn About Cybernetics",
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])


class TutorialRuntimeTests(QudRuntimeCase):
    def test_a_coach_mark_opening_during_an_explicit_read_is_dispatched_at_once(
        self,
    ) -> None:
        mirror = qud_listen.BridgeMirror()
        look = mirror.emit_look(
            "snapjaw scavenger",
            "Froth clings to the matted fur of a dogged hominid.",
        )[0]
        resync, ask = mirror.send_input("read_collection")
        coach = mirror.emit_tutorial(
            "The snapjaw is hostile! Let's get ready for a fight.",
            "object",
            "snapjaw scavenger",
        )[0]
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)

        self.apply(coordinator, recorder, look)
        self.apply(coordinator, recorder, resync)
        coordinator.handle(ask)
        explicit_accepted = recorder.wait_for(
            type="speaker_accepted", command_id=f"command:{ask['input_id']}"
        )

        # Playback of the explicit description is still blocked, but the
        # worker must evaluate and hand off the coach mark immediately. Its
        # queue delivery then waits in Speaker, where delivery policy belongs.
        self.apply(coordinator, recorder, coach)
        automatic_accepted = recorder.wait_for(
            type="speaker_accepted", trigger_id=coach["transaction_id"]
        )
        self.assertLess(explicit_accepted["sequence"], automatic_accepted["sequence"])

        backend.release()
        recorder.wait_for(
            type="utterance_terminal", trigger_id=coach["transaction_id"]
        )
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "snapjaw scavenger. Froth clings to the matted fur of a dogged hominid.",
                "The snapjaw is hostile! Let's get ready for a fight.",
            ],
        )
        intended = recorder.wait_for(
            type="utterance_intended", trigger_id=coach["transaction_id"]
        )
        self.assertEqual(intended["speaker_message"]["delivery"], "queue_no_repeat")
        self.assertEqual(recorder.of("automatic_outcome"), [])
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_instructions_speak_once_retarget_and_retire(self) -> None:
        (first, first_end, second, resync, ask, second_end, ask_two,
         pointer, pointer_end, pointer_again, pointer_gone) = fixture(
            "qud-tutorial"
        )
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, first)
        self.apply(coordinator, recorder, first_end)
        self.speak(coordinator, recorder, second)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, second_end)
        self.read(coordinator, recorder, ask_two)
        # A highlight with no message on a popup menu item: the tutorial
        # pointing at the one command it allows, and pointing again when
        # it refuses another (a new instance, so the lifetime-scoped key
        # never suppresses the repeat).
        self.speak(coordinator, recorder, pointer)
        self.apply(coordinator, recorder, pointer_end)
        self.speak(coordinator, recorder, pointer_again)
        self.apply(coordinator, recorder, pointer_gone)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Walk left by pressing A.",
                "Press Space to interact.",
                # F4 repeats the live coach mark. An interrupt such as a list
                # opening during Embark can cancel the queued instruction.
                "Press Space to interact.",
                # Retired, nothing else live: the fallback, not a stale
                # instruction.
                FALLBACK,
                "The tutorial points at equip (auto).",
                "The tutorial points at equip (auto).",
            ],
        )
        deliveries = [
            event["speaker_message"]["delivery"]
            for event in recorder.of("utterance_intended")
            if event["trigger_id"] is not None
        ]
        self.assertEqual(deliveries, ["queue_no_repeat"] * 4)
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_repaint_dedupe_and_target_identity_on_the_mirror(self) -> None:
        mirror = qud_listen.BridgeMirror()
        self.assertNotEqual(
            mirror.emit_tutorial("Walk left by pressing A.", "cell", "24,11"),
            [],
        )
        for _ in range(3):
            self.assertEqual(
                mirror.emit_tutorial("Walk left by pressing A.", "cell", "24,11"),
                [],
            )
        # The same instruction on a new target is a new instance, and the
        # instruction after a clear speaks again.
        self.assertNotEqual(
            mirror.emit_tutorial("Walk left by pressing A.", "object", "door"),
            [],
        )
        self.assertNotEqual(mirror.end_tutorial(), [])
        self.assertNotEqual(
            mirror.emit_tutorial("Walk left by pressing A.", "object", "door"),
            [],
        )


class LookCursorTests(QudRuntimeCase):
    def test_the_cursor_speaks_each_cell_and_the_read_key_reads_the_look(self) -> None:
        (look_you, cursor_you, you_end, look_snapjaw, cursor_end, cursor_snapjaw,
         snapjaw_end, look_floor, cursor_end_two, cursor_floor, resync, ask,
         cursor_gone, look_gone, ask_two) = fixture("qud-cursor")
        coordinator, recorder, backend = self.runtime()

        self.apply(coordinator, recorder, look_you)
        self.speak(coordinator, recorder, cursor_you)
        self.apply(coordinator, recorder, you_end)
        self.apply(coordinator, recorder, look_snapjaw)
        self.apply(coordinator, recorder, cursor_end)
        self.speak(coordinator, recorder, cursor_snapjaw)
        self.apply(coordinator, recorder, snapjaw_end)
        self.apply(coordinator, recorder, look_floor)
        self.apply(coordinator, recorder, cursor_end_two)
        self.speak(coordinator, recorder, cursor_floor)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        self.apply(coordinator, recorder, cursor_gone)
        self.apply(coordinator, recorder, look_gone)
        self.read(coordinator, recorder, ask_two)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Yyukat, here",
                "snapjaw scavenger, 2 north, 3 east",
                "clear, 1 north",
                # The read key answers with the full look, not the cursor.
                "brick walkway. Brick rectangles tesselate the path.",
                # Look mode closed: cursor and look both ended, so neither a
                # stale look nor a stale cursor answers the read key.
                FALLBACK,
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_bearings_on_the_mirror(self) -> None:
        cases = {
            (0, 0): "here",
            (0, -2): "2 north",
            (3, 0): "3 east",
            (3, -2): "2 north, 3 east",
            (-1, 4): "4 south, 1 west",
        }
        for (dx, dy), expected in cases.items():
            self.assertEqual(qud_listen.compose_bearing(dx, dy), expected, (dx, dy))


class UnderfootTests(QudRuntimeCase):
    def test_steps_speak_names_and_an_empty_square_goes_quiet(self) -> None:
        (chest, chest_end, pile, pile_end, chest_again, resync, ask) = fixture(
            "qud-here"
        )
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, chest)
        self.apply(coordinator, recorder, chest_end)
        self.speak(coordinator, recorder, pile)
        # An empty square ends the live instance silently.
        before = len(backend.records)
        self.apply(coordinator, recorder, pile_end)
        self.assertEqual(len(backend.records), before)
        self.speak(coordinator, recorder, chest_again)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["chest", "bronze dagger, torch", "chest", "chest"],
        )
        self.assertEqual(recorder.of("runtime_error"), [])


class BookTests(QudRuntimeCase):
    def test_pages_speak_on_layout_and_a_single_page_skips_the_count(self) -> None:
        (page_one, one_end, page_two, closed, log, resync, ask) = fixture("qud-book")
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, page_one)
        self.apply(coordinator, recorder, one_end)
        self.speak(coordinator, recorder, page_two)
        # Closing the reader ends the page silently.
        before = len(backend.records)
        self.apply(coordinator, recorder, closed)
        self.assertEqual(len(backend.records), before)
        self.speak(coordinator, recorder, log)
        self.apply(coordinator, recorder, resync)
        # The read key re-reads the open page.
        self.read(coordinator, recorder, ask)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "Active Effects - Yiruuraq, page 1 of 2. " + qud_listen.BOOK_PAGE_ONE,
                "Active Effects - Yiruuraq, page 2 of 2. " + qud_listen.BOOK_PAGE_TWO,
                "Message Log. " + qud_listen.BOOK_LOG,
                "Message Log. " + qud_listen.BOOK_LOG,
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])


class BookCompositionTests(unittest.TestCase):
    def test_short_lines_break_long_lines_wrap_blank_lines_paragraph(self) -> None:
        # BookPage stores a deliberate break and a 77-column wrap as the
        # same line boundary, each line with its own trailing newline, and
        # FullText appends another newline. The mirror ports JoinLines and
        # Normalize to check wraps and paragraphs against the mod's output.
        lines = ["Sated\n", "You are well fed.\n", "\n", "Wet\n", "Your skin is damp.\n"]
        self.assertEqual(
            qud_listen.book_body(lines),
            "Sated\nYou are well fed.\n\nWet\nYour skin is damp.",
        )
        long = "Birds can't eat rice that wasn't planted, and the salt marsh is\n"
        self.assertGreaterEqual(len(long.rstrip()), qud_listen.WRAP_JOIN_LENGTH)
        self.assertEqual(
            qud_listen.book_body([long, "wide.\n", "\n", "Aphorism two.\n"]),
            "Birds can't eat rice that wasn't planted, and the salt marsh is wide."
            "\n\nAphorism two.",
        )
        # A long last line before a blank line still ends its paragraph.
        self.assertEqual(
            qud_listen.book_body([long, "\n", "Next.\n"]),
            "Birds can't eat rice that wasn't planted, and the salt marsh is\n\nNext.",
        )
        # Padding within a line collapses; runs of blank lines are one break.
        self.assertEqual(
            qud_listen.normalize_book_body("  Two   words \n\n\n  next  "),
            "Two words\n\nnext",
        )
        self.assertEqual(qud_listen.normalize_book_body("\n\nlead"), "lead")

    def test_the_wrap_length_matches_the_mod(self) -> None:
        source = (ROOT / "tools" / "qud" / "mod" / "blazon" / "BlazonBook.cs").read_text(
            encoding="utf-8"
        )
        match = re.search(r"public const int WrapJoinLength = (\d+);", source)
        self.assertIsNotNone(match)
        self.assertEqual(int(match.group(1)), qud_listen.WRAP_JOIN_LENGTH)


class ReadoutTests(QudRuntimeCase):
    def test_vitals_and_hints_speak_whole_and_never_answer_the_read_key(self) -> None:
        (vitals, vitals_end, vitals_again, hints, hints_end, hints_again,
         resync, ask) = fixture("qud-readouts")
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, vitals)
        self.apply(coordinator, recorder, vitals_end)
        self.speak(coordinator, recorder, vitals_again)
        self.speak(coordinator, recorder, hints)
        self.apply(coordinator, recorder, hints_end)
        self.speak(coordinator, recorder, hints_again)
        self.apply(coordinator, recorder, resync)
        # Both readouts are live, and the read key answers with neither:
        # their voices are not read_collection commands.
        self.read(coordinator, recorder, ask)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                qud_listen.VITALS_BODY,
                qud_listen.VITALS_BODY.replace("HP 18 of 18", "HP 14 of 18"),
                qud_listen.HINTS_LEGEND,
                qud_listen.HINTS_ABILITIES,
                "Nothing to read here yet.",
            ],
        )
        self.assertEqual(recorder.of("runtime_error"), [])


class ConditionTests(QudRuntimeCase):
    def test_changes_speak_in_turn_and_never_answer_the_read_key(self) -> None:
        # A change displaces the last like a log batch, no explicit end:
        # an ended instance cannot be retained for a queued trigger.
        wet, dry, resync, ask = fixture("qud-condition")
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, wet)
        self.speak(coordinator, recorder, dry)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["Wet", "no longer Wet, Hungry", FALLBACK],
        )
        categories = [
            event["speaker_message"]["category"]
            for event in recorder.of("utterance_intended")
            if event["trigger_id"] is not None
        ]
        # Its own category: the log's and the step's supplants never reach it.
        self.assertEqual(categories, ["condition", "condition"])
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_two_changes_queued_behind_a_read_both_speak(self) -> None:
        # An explicit read keeps the Speaker busy while the worker is parked
        # for a separate reason. The second change displaces the first before
        # either evaluates. Retaining occurrences lets both reach Speaker
        # and queue behind the read in order.
        mirror = qud_listen.BridgeMirror()
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        worker_parked, worker_release = (
            self.start_blocked_read_and_park_next_automatic(
                mirror, coordinator, recorder
            )
        )
        wet = mirror.emit_condition("Wet")[0]
        dry = mirror.emit_condition("no longer Wet")[0]
        self.apply(coordinator, recorder, wet)
        self.assertTrue(worker_parked.wait(1))
        self.apply(coordinator, recorder, dry)
        worker_release.set()
        for datagram in (wet, dry):
            recorder.wait_for(
                type="speaker_accepted", trigger_id=datagram["transaction_id"]
            )
        backend.release()
        for datagram in (wet, dry):
            recorder.wait_for(
                type="utterance_terminal", trigger_id=datagram["transaction_id"]
            )
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["brinestalk gate. A gate of lashed brinestalk.", "Wet", "no longer Wet"],
        )
        self.assertEqual(recorder.of("automatic_outcome"), [])

    def test_composition_names_gains_losses_and_new_words(self) -> None:
        compose = qud_listen.compose_condition_changes
        self.assertEqual(
            compose(["Bleeding"], ["Bleeding", "Wet"], "Sated", "Sated", "Quenched", "Quenched"),
            "Wet",
        )
        self.assertEqual(
            compose(["Bleeding", "Wet"], ["Wet"], "Sated", "Hungry", "Quenched", "Thirsty"),
            "no longer Bleeding, Hungry, Thirsty",
        )
        self.assertEqual(compose([], [], "", "Sated", "", "Quenched"), "Sated, Quenched")
        self.assertEqual(compose(["Wet"], ["Wet"], "Sated", "Sated", "Wet", "Wet"), "")


class CoatingTests(QudRuntimeCase):
    """A liquid coating change replaces any queued or speaking coating
    announcement. Other categories keep their place."""

    def test_each_state_speaks_whole_and_never_answers_the_read_key(self) -> None:
        wade, mixed, gone, resync, ask = fixture("qud-coating")
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, wade)
        self.speak(coordinator, recorder, mixed)
        self.speak(coordinator, recorder, gone)
        # The resync restates the same coating: the dedupe ledger knows that
        # lifetime and that body, so it says nothing a second time.
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                # Each body is the whole state, so the step that survives a
                # replacement never leaves a coating unaccounted for: the
                # mixture picking up blood says all of it, not "bloody".
                "slimy wet, wading",
                "bloody slimy wet, wading",
                "No liquid coatings; not wading.",
                FALLBACK,
            ],
        )
        categories = [
            event["speaker_message"]["category"]
            for event in recorder.of("utterance_intended")
            if event["trigger_id"] is not None
        ]
        self.assertEqual(categories, ["coating", "coating", "coating"])
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_a_pending_coating_is_dropped_for_the_newer_one(self) -> None:
        # The opposite of the condition stream, which retains occurrences so
        # both speak: a coating replaced before it evaluates records
        # superseded and stays silent. That is only safe because the
        # survivor's body is the whole coating state.
        mirror = qud_listen.BridgeMirror()
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)
        worker_parked, worker_release = (
            self.start_blocked_read_and_park_next_automatic(
                mirror, coordinator, recorder
            )
        )
        wet = mirror.emit_coating("slimy wet")[0]
        bloody = mirror.emit_coating("bloody slimy wet, wading")[0]
        self.apply(coordinator, recorder, wet)
        self.assertTrue(worker_parked.wait(1))
        self.apply(coordinator, recorder, bloody)
        worker_release.set()
        recorder.wait_for(
            type="speaker_accepted", trigger_id=bloody["transaction_id"]
        )
        backend.release()
        recorder.wait_for(
            type="utterance_terminal", trigger_id=bloody["transaction_id"]
        )
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "brinestalk gate. A gate of lashed brinestalk.",
                "bloody slimy wet, wading",
            ],
        )
        self.assertEqual(
            [
                (event["voice_map"], event["status"])
                for event in recorder.of("automatic_outcome")
            ],
            [("qud.en.coating@0.1.0", "superseded")],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_a_speaking_coating_is_cut_and_the_rest_of_the_queue_is_not(self) -> None:
        # supplant is category-scoped: the newest coating stops the coating
        # in flight and leaves a bleeding change, a turn's log batch and a
        # step name where they are.
        mirror = qud_listen.BridgeMirror()
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)
        wet = mirror.emit_coating("slimy wet")[0]
        bleeding = mirror.emit_condition("bleeding")[0]
        batch = mirror.emit_message("You hit the snapjaw scavenger.")[0]
        step = mirror.emit_here(["chest"])[0]
        bloody = mirror.emit_coating("bloody slimy wet, wading")[0]

        self.apply(coordinator, recorder, wet)
        backend.wait_for_starts(1)
        for datagram in (bleeding, batch, step):
            self.apply(coordinator, recorder, datagram)
            recorder.wait_for(
                type="speaker_accepted", trigger_id=datagram["transaction_id"]
            )
        self.apply(coordinator, recorder, bloody)
        cut = recorder.wait_for(
            type="utterance_terminal", trigger_id=wet["transaction_id"]
        )
        backend.release()
        for datagram in (bleeding, batch, step, bloody):
            recorder.wait_for(
                type="utterance_terminal", trigger_id=datagram["transaction_id"]
            )
        coordinator.close()

        self.assertEqual((cut["status"], cut["reason"]), ("cancelled", "supplanted"))
        self.assertEqual(
            self.spoken(backend),
            [
                "slimy wet",
                "bleeding",
                "You hit the snapjaw scavenger.",
                "chest",
                "bloody slimy wet, wading",
            ],
        )
        self.assertEqual(
            [
                event["status"]
                for event in recorder.of("utterance_terminal")
                if event["trigger_id"] != wet["transaction_id"]
            ],
            ["spoken", "spoken", "spoken", "spoken"],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_no_other_supplant_reaches_a_speaking_coating(self) -> None:
        # The message stream supplants in 'log' and the step name in
        # 'position'; neither category is the coating's, so a coating that
        # is speaking finishes and the rest queue behind it.
        mirror = qud_listen.BridgeMirror()
        coordinator, recorder, backend = self.runtime(backend=BlockingBackend())
        self.addCleanup(backend.release)
        wet = mirror.emit_coating("slimy wet, wading")[0]
        batch = mirror.emit_message("You hit the snapjaw scavenger.")[0]
        step = mirror.emit_here(["chest"])[0]
        bleeding = mirror.emit_condition("bleeding")[0]

        self.apply(coordinator, recorder, wet)
        backend.wait_for_starts(1)
        for datagram in (batch, step, bleeding):
            self.apply(coordinator, recorder, datagram)
            recorder.wait_for(
                type="speaker_accepted", trigger_id=datagram["transaction_id"]
            )
        backend.release()
        for datagram in (wet, batch, step, bleeding):
            recorder.wait_for(
                type="utterance_terminal", trigger_id=datagram["transaction_id"]
            )
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                "slimy wet, wading",
                "You hit the snapjaw scavenger.",
                "chest",
                "bleeding",
            ],
        )
        self.assertEqual(
            {event["status"] for event in recorder.of("utterance_terminal")},
            {"spoken"},
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_one_poll_that_changes_both_pools_speaks_both(self) -> None:
        # BlazonConditions.CheckNow emits the ordinary condition first and
        # the coating behind it, as two collections: the serious change
        # keeps its place and the coating never displaces it.
        mirror = qud_listen.BridgeMirror()
        coordinator, recorder, backend = self.runtime()
        bleeding = mirror.emit_condition("bleeding")[0]
        bloody = mirror.emit_coating("bloody")[0]

        self.speak(coordinator, recorder, bleeding)
        self.speak(coordinator, recorder, bloody)
        coordinator.close()

        self.assertEqual(self.spoken(backend), ["bleeding", "bloody"])
        self.assertEqual(
            [
                (
                    event["speaker_message"]["category"],
                    event["speaker_message"]["delivery"],
                )
                for event in recorder.of("utterance_intended")
                if event["trigger_id"] is not None
            ],
            [("condition", "queue"), ("coating", "supplant")],
        )
        self.assertEqual(recorder.of("runtime_error"), [])

    def test_clear_state_survives_a_supplanted_partial_removal(self) -> None:
        # Either removal can be lost while speech catches up. The final
        # announcement must retire both coatings and wading on its own.
        for remaining in (["slimy wet"], ["wading"]):
            with self.subTest(remaining=remaining):
                mirror = qud_listen.BridgeMirror()
                coordinator, recorder, backend = self.runtime(backend=LingeringBackend())
                self.addCleanup(lambda b=backend: [op.reap() for op in b.operations])
                initial = ["slimy wet", "wading"]
                first = mirror.emit_coating(qud_listen.compose_coating([], initial))[0]
                middle = mirror.emit_coating(qud_listen.compose_coating(initial, remaining))[0]
                clear = mirror.emit_coating(qud_listen.compose_coating(remaining, []))[0]

                self.apply(coordinator, recorder, first)
                backend.wait_for_starts(1)
                backend.operations[0].reap()
                recorder.wait_for(type="utterance_terminal", trigger_id=first["transaction_id"])
                self.apply(coordinator, recorder, middle)
                backend.wait_for_starts(2)
                self.apply(coordinator, recorder, clear)
                self.assertTrue(backend.operations[1].stop_requested.wait(1))
                backend.operations[1].reap()
                backend.wait_for_starts(3)
                backend.operations[2].reap()
                recorder.wait_for(type="utterance_terminal", trigger_id=clear["transaction_id"])
                recorder.wait_for(type="utterance_terminal", trigger_id=middle["transaction_id"])
                coordinator.close()

                outcomes = recorder.of("utterance_terminal")
                # Terminal waiters may report the completed replacement
                # before the cancelled utterance; identity defines the result.
                self.assertCountEqual(
                    [(e["trigger_id"], e["status"]) for e in outcomes],
                    [(first["transaction_id"], "spoken"),
                     (middle["transaction_id"], "cancelled"),
                     (clear["transaction_id"], "spoken")],
                )
                cancelled = next(e for e in outcomes
                                 if e["trigger_id"] == middle["transaction_id"])
                self.assertEqual(cancelled["reason"], "supplanted")
                self.assertEqual(backend.records[-1]["text"],
                                 "No liquid coatings; not wading.")
                self.assertEqual(recorder.of("runtime_error"), [])

    def test_composition_states_the_whole_coating_and_its_end(self) -> None:
        compose = qud_listen.compose_coating
        same = qud_listen.same_names
        # Gained, and the mixture's own renaming: both are the whole state.
        self.assertEqual(compose([], ["slimy wet", "wading"]), "slimy wet, wading")
        self.assertEqual(
            compose(["slimy wet", "wading"], ["bloody slimy wet", "wading"]),
            "bloody slimy wet, wading",
        )
        # One of two leaving still says what remains, never "no longer" on
        # its own: the survivor of a replacement must state the state.
        self.assertEqual(compose(["slimy wet", "wading"], ["slimy wet"]), "slimy wet")
        # Nothing left explicitly clears the whole pool.
        self.assertEqual(
            compose(["slimy wet", "wading"], []),
            "No liquid coatings; not wading.",
        )
        self.assertEqual(compose([], []), "")
        # The same coatings in another order are not a change, so no
        # instance is emitted and nothing repeats.
        self.assertTrue(same(["slimy wet", "wading"], ["wading", "slimy wet"]))
        self.assertFalse(same(["slimy wet"], ["slimy wet", "wading"]))
        self.assertFalse(same(["slimy wet"], ["bloody slimy wet"]))


class LogReviewTests(QudRuntimeCase):
    def test_landings_speak_the_latest_bare_and_older_with_position(self) -> None:
        # Nothing is live once review has left, so the read arrives with
        # no resync before it.
        latest, latest_end, older, older_end, ask = fixture("qud-log")
        coordinator, recorder, backend = self.runtime()

        self.speak(coordinator, recorder, latest)
        self.apply(coordinator, recorder, latest_end)
        self.speak(coordinator, recorder, older)
        # Leaving review ends the landing silently.
        before = len(backend.records)
        self.apply(coordinator, recorder, older_end)
        self.assertEqual(self.spoken(backend)[before:], [])
        self.read(coordinator, recorder, ask)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            ["The snapjaw dies.", "You bleed. 2 of 3.", FALLBACK],
        )
        categories = [
            event["speaker_message"]["category"]
            for event in recorder.of("utterance_intended")
            if event["trigger_id"] is not None
        ]
        self.assertEqual(categories, ["review", "review"])
        self.assertEqual(recorder.of("runtime_error"), [])


class OrientationTests(QudRuntimeCase):
    def test_scans_speak_reset_silently_and_stop_at_the_bound(self) -> None:
        (ring_one, one_end, ring_two, two_end, ring_one_again,
         again_end, bound, resync, ask) = fixture("qud-orientation")
        coordinator, recorder, backend = self.runtime()

        ring_one_body = qud_listen.compose_ring_body(
            1, qud_listen._orientation_fixture_grid
        )
        ring_two_body = qud_listen.compose_ring_body(
            2, qud_listen._orientation_fixture_grid
        )

        self.speak(coordinator, recorder, ring_one)
        self.apply(coordinator, recorder, one_end)
        self.speak(coordinator, recorder, ring_two)
        # Successful movement retires the scan silently: an end_lifetime
        # raises no automatic trigger and nothing speaks.
        before = len(backend.records)
        self.apply(coordinator, recorder, two_end)
        self.assertEqual(self.spoken(backend)[before:], [])
        self.speak(coordinator, recorder, ring_one_again)
        self.apply(coordinator, recorder, again_end)
        self.speak(coordinator, recorder, bound)
        self.apply(coordinator, recorder, resync)
        self.read(coordinator, recorder, ask)
        coordinator.close()

        self.assertEqual(
            self.spoken(backend),
            [
                ring_one_body,
                ring_two_body,
                ring_one_body,
                "Scan bound at ring 6.",
                FALLBACK,
            ],
        )
        deliveries = [
            event["speaker_message"]["delivery"]
            for event in recorder.of("utterance_intended")
            if event["trigger_id"] is not None
        ]
        self.assertEqual(deliveries, ["interrupt"] * 4)
        self.assertEqual(recorder.of("runtime_error"), [])


class OrientationCompositionTests(unittest.TestCase):
    """The mirrored pure composition is the executable spec of
    BlazonOrientation.cs: order, labels, vocabulary, joining, bound."""

    def test_ring_one_is_the_eight_compass_points_clockwise_from_northwest(self) -> None:
        self.assertEqual(
            qud_listen.ring_perimeter(1),
            [(-1, -1), (0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0)],
        )
        self.assertEqual(
            [qud_listen.direction_label(dx, dy)
             for dx, dy in qud_listen.ring_perimeter(1)],
            list(qud_listen.RING_ONE_LABELS),
        )

    def test_outer_rings_continue_the_same_clockwise_perimeter(self) -> None:
        self.assertEqual(
            qud_listen.ring_perimeter(2),
            [(-2, -2), (-1, -2), (0, -2), (1, -2), (2, -2),
             (2, -1), (2, 0), (2, 1), (2, 2),
             (1, 2), (0, 2), (-1, 2), (-2, 2),
             (-2, 1), (-2, 0), (-2, -1)],
        )
        for ring in (2, 3, qud_listen.MAX_RING):
            perimeter = qud_listen.ring_perimeter(ring)
            self.assertEqual(len(perimeter), 8 * ring, ring)
            self.assertEqual(len(set(perimeter)), 8 * ring, ring)
            for dx, dy in perimeter:
                self.assertEqual(max(abs(dx), abs(dy)), ring, (dx, dy))
            # The corners stay the intercardinals at every radius.
            self.assertEqual(perimeter[0], (-ring, -ring), ring)
            self.assertIn((ring, -ring), perimeter)
            self.assertIn((ring, ring), perimeter)
            self.assertIn((-ring, ring), perimeter)

    def test_direction_labels_are_deterministic_and_readable(self) -> None:
        self.assertEqual(qud_listen.direction_label(0, -2), "north")
        self.assertEqual(qud_listen.direction_label(2, 0), "east")
        self.assertEqual(qud_listen.direction_label(-2, -2), "northwest")
        self.assertEqual(qud_listen.direction_label(2, 2), "southeast")
        self.assertEqual(qud_listen.direction_label(-1, -2), "north, 1 west")
        self.assertEqual(qud_listen.direction_label(1, -2), "north, 1 east")
        self.assertEqual(qud_listen.direction_label(2, -1), "east, 1 north")
        self.assertEqual(qud_listen.direction_label(-2, 1), "west, 1 south")
        self.assertEqual(qud_listen.direction_label(-1, 3), "south, 1 west")

    def test_cell_vocabulary_covers_edge_visibility_blockers_and_objects(self) -> None:
        describe = qud_listen.describe_cell
        self.assertEqual(describe(False, False, False), "zone edge")
        self.assertEqual(describe(True, False, True), "not visible")
        self.assertEqual(
            describe(True, True, False, blocker_name="shale wall"),
            "blocked by shale wall",
        )
        self.assertEqual(describe(True, True, False), "blocked")
        self.assertEqual(
            describe(True, True, True, object_name="bronze dagger"),
            "bronze dagger",
        )
        self.assertEqual(describe(True, True, True), "clear")

    def test_bodies_skip_clear_and_collapse_runs(self) -> None:
        # A player one step from the north zone edge: the top row of ring 1
        # is one run of "zone edge". Clear positions stay silent.
        def at_north_edge(dx: int, dy: int) -> str:
            return qud_listen.describe_cell(dy >= 0, True, True)

        self.assertEqual(
            qud_listen.compose_ring_body(1, at_north_edge),
            "Ring 1: zone edge from northwest to northeast.",
        )
        self.assertEqual(qud_listen.MAX_RING, 6)
        self.assertEqual(
            qud_listen.orientation_bound_body(), "Scan bound at ring 6."
        )

    def test_a_uniform_ring_is_all_of_its_one_description(self) -> None:
        join = qud_listen.join_ring_body
        labels = list(qud_listen.RING_ONE_LABELS)
        self.assertEqual(join(1, labels, ["clear"] * 8, [True] * 8), "Ring 1: all clear.")
        self.assertEqual(
            join(2, [qud_listen.direction_label(dx, dy)
                     for dx, dy in qud_listen.ring_perimeter(2)],
                 ["not visible"] * 16, [True] * 16),
            "Ring 2: all not visible.",
        )

    def test_single_positions_keep_their_label_and_runs_wrap_the_loop(self) -> None:
        join = qud_listen.join_ring_body
        labels = list(qud_listen.RING_ONE_LABELS)
        # Objects and blockers keep "<label> <description>" one per
        # position; a wall run collapses; the run at the loop's end
        # continues into the run at its start and speaks first.
        describe = qud_listen.describe_cell
        wall = describe(True, True, False, blocker_name="shale")
        clear = describe(True, True, True)
        cells = [wall, clear, describe(True, True, True, object_name="chest"), clear,
                 describe(True, True, True, object_name="snapjaw scavenger"), clear,
                 wall, wall]
        self.assertEqual(
            join(1, labels, [str(c) for c in cells], [c.collapsible for c in cells]),
            "Ring 1: blocked by shale from southwest to northwest; "
            "northeast chest; southeast snapjaw scavenger.",
        )
        # Two "not visible" cells with a clear between them are two
        # entries, never a run claiming the cell between.
        dark = describe(True, False, True)
        cells = [dark, clear, dark, clear, clear, clear, clear, clear]
        self.assertEqual(
            join(1, labels, [str(c) for c in cells], [c.collapsible for c in cells]),
            "Ring 1: northwest not visible; northeast not visible.",
        )
        # Adjacent walls can merge. Creatures and items each keep their own
        # position, even with matching names or a shared "blocked by" label.
        vine = describe(True, True, True, object_name="watervine")
        snapjaw = describe(True, True, False, blocker_name="snapjaw scavenger",
                           blocker_is_creature=True)
        cells = [clear, vine, vine, clear, snapjaw, snapjaw, clear, clear]
        self.assertEqual(
            join(1, labels, [str(c) for c in cells], [c.collapsible for c in cells]),
            "Ring 1: north watervine; northeast watervine; "
            "southeast blocked by snapjaw scavenger; south blocked by snapjaw scavenger.",
        )
        self.assertTrue(wall.collapsible)
        self.assertTrue(describe(True, True, False).collapsible)
        self.assertFalse(snapjaw.collapsible)
        self.assertFalse(vine.collapsible)
        # An item the game names "clear" (never collapsible) beside bare
        # floor must not join the floor's run and vanish: both sides agree
        # before a run extends or wraps.
        odd = describe(True, True, True, object_name="clear")
        cells = [odd, clear, clear, clear, clear, clear, clear, clear]
        self.assertEqual(
            join(1, labels, [str(c) for c in cells], [c.collapsible for c in cells]),
            "Ring 1: northwest clear.",
        )
        cells = [clear, clear, clear, clear, clear, clear, clear, odd]
        self.assertEqual(
            join(1, labels, [str(c) for c in cells], [c.collapsible for c in cells]),
            "Ring 1: west clear.",
        )
        # compose_ring_body carries the flags from describe itself.
        self.assertEqual(
            qud_listen.compose_ring_body(1, lambda dx, dy: snapjaw if dy < 0 else clear),
            "Ring 1: northwest blocked by snapjaw scavenger; north blocked by snapjaw "
            "scavenger; northeast blocked by snapjaw scavenger.",
        )


class VoiceVariantTests(unittest.TestCase):
    """The typed variant mechanism itself: loader validation and render
    selection (the qud singleton wordings ride on it)."""

    @staticmethod
    def popup_option_raw() -> dict:
        return json.loads(
            (QUD_MAPS / "popup-option.json").read_text(encoding="utf-8")
        )

    def test_variants_load_with_typed_integer_guards(self) -> None:
        from blazon.map_loader import load_map_data

        loaded = load_map_data(self.popup_option_raw(), "popup-option")
        self.assertEqual(len(loaded.voice.variants), 1)
        variant = loaded.voice.variants[0]
        self.assertEqual(variant.id, "singleton")
        self.assertEqual(variant.when_path, "fields.count.value.integer")
        self.assertEqual(variant.when_equals, 1)

    def test_loader_rejects_untyped_or_undeclared_guards(self) -> None:
        from blazon.map_loader import MapLoadError, load_map_data

        undeclared = self.popup_option_raw()
        undeclared["voice"]["variants"][0]["when"]["path"] = (
            "fields.option_9.value.integer"
        )
        with self.assertRaisesRegex(MapLoadError, "outside the dependency"):
            load_map_data(undeclared, "undeclared")

        untyped = self.popup_option_raw()
        untyped["voice"]["variants"][0]["when"]["path"] = (
            "fields.selected_label.value.text"
        )
        with self.assertRaisesRegex(MapLoadError, "value.integer"):
            load_map_data(untyped, "untyped")

        boolean = self.popup_option_raw()
        boolean["voice"]["variants"][0]["when"]["equals"] = True
        with self.assertRaisesRegex(MapLoadError, "must be an integer"):
            load_map_data(boolean, "boolean")

        duplicate = self.popup_option_raw()
        duplicate["voice"]["variants"].append(
            dict(duplicate["voice"]["variants"][0])
        )
        with self.assertRaisesRegex(MapLoadError, "duplicate Voice variant"):
            load_map_data(duplicate, "duplicate")

        outside_render = self.popup_option_raw()
        outside_render["voice"]["variants"][0]["render"] = (
            "{fields.option_9.value.display}"
        )
        with self.assertRaisesRegex(MapLoadError, "outside their dependency"):
            load_map_data(outside_render, "outside-render")

    def test_reader_picks_the_variant_only_when_the_guard_matches(self) -> None:
        blazon_map = load_map(QUD_MAPS / "popup-option.json")
        reader = Reader(blazon_map)
        mirror = qud_listen.BridgeMirror()
        multi = mirror.begin_popup("body", "", ["look", "get", "drop"],
                                   selected_index=1)[-1]
        reader.apply_transaction(multi)
        result = reader.read(Command("command:multi", "popup_option", 0))
        self.assertEqual(result.intent.text, "get, 2 of 3")

        mirror.end_popup()
        single_reader = Reader(load_map(QUD_MAPS / "popup-option.json"))
        single = mirror.begin_popup("body", "", ["OK"], selected_index=0)[-1]
        single_reader.apply_transaction(single)
        result = single_reader.read(Command("command:single", "popup_option", 0))
        self.assertEqual(result.intent.text, "OK")
        # The semantic key stays the base rule's either way.
        self.assertIn(":1:", result.intent.semantic_key)


class LateJoinTests(unittest.TestCase):
    def test_a_resync_is_the_baseline_for_a_runtime_that_joined_late(self) -> None:
        # The mod restates live instances before every input datagram, so a
        # runtime started under a running game takes the restatement as its
        # baseline instead of waiting for the screen to change.
        reader = Reader(qud_maps())
        resync = fixture("qud-popup")[3]

        result = reader.apply_transaction(resync)

        self.assertEqual(
            (result.status, result.reason), ("applied", "late_initial_sync")
        )
        self.assertEqual(reader.automatic_triggers(resync), ())
        read = reader.read(
            Command("command:rejoined", "read_collection", 0, source_run=RUN)
        )
        self.assertEqual(read.intent.text, POPUP_BODY)


if __name__ == "__main__":
    unittest.main()
