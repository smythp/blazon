#!/usr/bin/env python3
"""Production Cultist Source through the real Reader and a private Speaker."""
from __future__ import annotations

import json
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from blazon.captures import PNG_SIGNATURE, list_captures, screenshotter_for_target
from blazon.map_loader import discover_maps
from blazon.observation import ObservationSession, SessionMetadata
from blazon.protocol import SCHEMA, TerminalStatus
from blazon.rawdraws import RawDrawStore
from blazon.reader import Reader
from blazon.runtime import RuntimeCoordinator
from blazon.speaker import SpeakerServer


GREETING = "Blazon connected. Point at a card or menu control to hear it. F3 stops; F4 repeats."
CARD = "Health. Aspects. Lantern 1. Forge 2. My health is good."
OTHER = "Reason. Aspects. Lantern 1. Forge 2. A clear mind."
ENDING = "NO MORE. Despair devours thought."
PURGE_CONFIRMATION = "Purge Save. This will irrevocably destroy your saved progress. Are you quite sure?"


class Events:
    def __init__(self):
        self.items = []
        self.condition = threading.Condition()

    def __call__(self, event):
        with self.condition:
            self.items.append(dict(event))
            self.condition.notify_all()

    def wait(self, **fields):
        deadline = time.monotonic() + 5
        with self.condition:
            while True:
                for event in self.items:
                    if all(event.get(key) == value for key, value in fields.items()):
                        return event
                remaining = deadline - time.monotonic()
                assert remaining > 0, (fields, self.items[-30:])
                self.condition.wait(remaining)


class Operation:
    def __init__(self, blocked):
        self.event = threading.Event()
        self.status = None if blocked else TerminalStatus.SPOKEN
        if not blocked:
            self.event.set()

    def wait(self):
        assert self.event.wait(5), "speech operation did not finish"
        return self.status

    def stop(self):
        if self.event.is_set():
            return False
        self.status = TerminalStatus.CANCELLED
        self.event.set()
        return True

    def finish(self):
        if not self.event.is_set():
            self.status = TerminalStatus.SPOKEN
            self.event.set()


class CancellableBackend:
    """Immediate by default; deliberately blocking for cancellation proofs."""
    def __init__(self):
        self.blocked = False
        self.records = []
        self.condition = threading.Condition()

    def start(self, text, category):
        operation = Operation(self.blocked)
        with self.condition:
            self.records.append({"text": text, "category": category, "operation": operation})
            self.condition.notify_all()
        return operation

    def wait_count(self, count):
        deadline = time.monotonic() + 5
        with self.condition:
            while len(self.records) < count:
                remaining = deadline - time.monotonic()
                assert remaining > 0, (count, self.records)
                self.condition.wait(remaining)


def main(driver):
    with tempfile.TemporaryDirectory(prefix="cultist-wire-") as directory:
        work = Path(directory)
        source_path = work / "source.sock"
        backend = CancellableBackend()
        speaker = SpeakerServer(work / "speaker.sock", backend)
        speaker.start()
        receiver = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        receiver.bind(str(source_path))
        receiver.setblocking(False)
        events = Events()
        observation = ObservationSession(
            SessionMetadata(target="cultist-mod", game="cultist", build_id="offline-test", source_version=SCHEMA),
            root=work / "observation", session_id="cultist-hover", diagnostics=events)
        raw = RawDrawStore(work / "observation", "cultist-hover", clock=lambda: datetime.now(UTC))

        def screenshot(destination):
            def window(name, output, *, exact=False):
                assert name == "Cultist Simulator" and exact is True
                output.write_bytes(PNG_SIGNATURE + b"stub window")
                return type("Window", (), {"hex_id": "0x123", "title": name})(), output
            with patch("blazon.captures.capture_named_window", side_effect=window):
                return screenshotter_for_target("cultist-mod")(destination)

        coordinator = RuntimeCoordinator(
            Reader(discover_maps(ROOT / "blazon/maps")), speaker.socket_path,
            status_delivery="queue",
            observation=observation, raw_sink=raw.sink(), raw_session_dir=raw.session_dir,
            capture_root=work / "observation", screenshotter=screenshot)
        producer = subprocess.Popen(
            ["mono", str(driver), str(source_path)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        logs = []

        def line():
            assert select.select([producer.stdout], [], [], 5)[0], "driver response timeout"
            value = producer.stdout.readline().strip()
            assert value, "driver exited: " + str(producer.poll())
            return value

        def driver_send(value):
            producer.stdin.write(value + "\n")
            producer.stdin.flush()
            assert line() == "ok", value

        def diagnostics():
            producer.stdin.write("diagnostics\n")
            producer.stdin.flush()
            reply = line()
            assert reply.startswith("logs:")
            text = bytes.fromhex(reply[5:]).decode()
            logs.append(text)
            return text

        def drain():
            messages = []
            if receiver is None:
                return messages
            while True:
                try:
                    messages.append(json.loads(receiver.recv(1048576)))
                except BlockingIOError:
                    return messages

        def handle(messages, wait=True):
            for message in messages:
                coordinator.handle(message)
                if message["type"] == "transaction":
                    event = events.wait(type="source_transaction", transaction_id=message["transaction_id"])
                    assert event["status"] == "applied" or event.get("reason") == "awaiting_initial_snapshot", event
                elif message["type"] == "input" and wait:
                    if message["action"] == "stop":
                        events.wait(type="stop_completed", stop_id="stop:" + message["input_id"])
                    elif message["action"] in ("mark", "capture"):
                        events.wait(type="utterance_terminal", command_id=message["action"] + ":" + message["input_id"])
                    else:
                        events.wait(type="command_terminal", command_id="command:" + message["input_id"])
            if wait:
                for message in messages:
                    if message["type"] != "transaction" or message.get("resync") is True:
                        continue
                    kinds = [op.get("collection", {}).get("kind") for op in message["operations"]]
                    if any(kind in {"cultist.connected", "cultist.situation.completion",
                                    "cultist.situation.stage",
                                    "cultist.resource.recovery", "cultist.card.expired",
                                    "cultist.card.transformed", "cultist.ending",
                                    "cultist.event.history_empty"}
                           for kind in kinds):
                        events.wait(type="utterance_terminal", trigger_id=message["transaction_id"])

        def command(value, speech=None, *, wait=True):
            before = len(backend.records)
            driver_send(value)
            command_logs = diagnostics()
            if value.startswith("hover|") or value.startswith("menu|hover|"):
                hover_logs = [line for line in command_logs.splitlines()
                              if not line.startswith("Cultist event ")]
                assert not hover_logs or all("datagram to " in line for line in hover_logs), (value, command_logs)
            messages = drain()
            reads = [message for message in messages
                     if message.get("type") == "input"
                     and message.get("action") == "read_collection"]
            assert all(message.get("category") == "cultist.interaction"
                       for message in reads), (value, reads)
            handle(messages, wait=wait)
            if speech is not None:
                assert [item["text"] for item in backend.records[before:]] == speech, (
                    value, [item["text"] for item in backend.records[before:]], messages)
            return messages

        try:
            assert line() == "ready"

            command("tick|0|Menu", [GREETING])
            command("tick|1|Menu", [])

            # F12 uses a distinct typed automatic occurrence, works without a
            # pointer, and replay never inserts another history entry.
            command("hover|empty", [])
            command("key|f12", ["No messages yet."])
            command("event|completion|A Contract Completed",
                    ["Work finished: A Contract Completed."])
            command("event|stage|Sickness", ["Sickness."])
            command("event|selfremove|A Vanishing Result", ["Work finished: A Vanishing Result."])
            command("event|recovery|concentration,1", [])
            command("event|recovery|concentration,2", [])
            command("tick|2|Tabletop", ["3 Reason recovered."])
            command("key|f12", ["3 Reason recovered."])
            command("key|shift,f12", ["Work finished: A Vanishing Result."])
            command("key|shift,f12", ["Sickness."])
            command("key|shift,f12", ["Work finished: A Contract Completed."])
            command("key|f12", ["3 Reason recovered."])
            command("bind|f12", [])
            command("key|f12", [])
            command("bind|none", [])
            command("focus|0", [])
            command("event|completion|Unseen", [])
            command("focus|1", [])
            command("scene_same", [])
            command("key|f12", ["No messages yet."])
            command("event|recovery|fatigue,1", [])
            command("event|completion|Ordered",
                    ["Health recovered.", "Work finished: Ordered."])

            command("reset_game", [])
            command("key|f12", ["No messages yet."])

            # Natural destruction/transformation use typed count grammar and
            # enter the same bounded F12 history. Repeated equal labels remain
            # distinct occurrences rather than being semantically deduped.
            command("event|expired|Contentment,1", ["Contentment expired."])
            command("key|f12", ["Contentment expired."])
            command("event|transform|Restlessness,Dread,3",
                    ["3 Restlessness became Dread."])
            command("key|f12", ["3 Restlessness became Dread."])
            command("key|shift,f12", ["Contentment expired."])
            command("event|expired|Contentment,2", ["2 Contentment expired."])
            command("event|expired|Contentment,2", ["2 Contentment expired."])
            command("key|f12", ["2 Contentment expired."])
            command("key|shift,f12", ["2 Contentment expired."])

            # An earlier frame-batched recovery flushes before a later decay.
            command("event|recovery|fatigue,1", [])
            command("event|expired|Fleeting Reminiscence,1",
                    ["Health recovered.", "Fleeting Reminiscence expired."])

            command("reset_game", [])
            command("key|f12", ["No messages yet."])

            # InitEnding tracks one exact controller, but waits for the black
            # overlay to reach zero before reading its displayed bound fields.
            # The queued notice is pointer-independent; the same fields remain
            # available through the current hover/F4 content path. Buttons win
            # their existing generic routing, and the overlay cannot expose an
            # old target beneath the additive ending scene.
            command("ending|new|NO MORE^Despair devours thought.", [])
            command("ending|hover|body", [])
            command("ending|fade|0", [ENDING])
            command("ending|hover|body", [])
            command("key|f4", [ENDING])
            command("key|f12", [ENDING])
            command("ending|hover|button", ["Main menu."])
            # The native title is not raycastable; its Paper sibling receives
            # the hit. Buttons inside that same panel still keep priority.
            command("ending|hover|paper", [ENDING])
            command("ending|hover|paper", [])
            command("key|f4", [ENDING])
            command("ending|hover|overlay", [])

            # A distinct initialized controller is a distinct legitimate
            # occurrence. F12 replay does not add another history entry and
            # Shift+F12 clamps on the earlier ending.
            victory = "A GLORY. The Mansus opens before us."
            command("ending|new|A GLORY^The Mansus opens before us.", [])
            command("ending|fade|0", [victory])
            command("key|f12", [victory])
            command("key|shift,f12", [ENDING])
            command("key|shift,f12", [ENDING])

            # Stop, focus loss and the game's additive cleanup each consume a
            # still-fading announcement instead of letting it appear later.
            command("reset_game", [])
            command("ending|new|STOPPED^This must remain silent.", [])
            command("key|f3", [])
            command("ending|fade|0", [])
            command("reset_game", [])
            command("ending|new|UNFOCUSED^This must remain silent.", [])
            command("focus|0", [])
            command("focus|1", [])
            command("ending|fade|0", [])
            command("reset_game", [])
            command("ending|new|RESET^This must remain silent.", [])
            command("reset_game", [])
            command("ending|fade|0", [])
            command("key|f12", ["No messages yet."])
            command("reset_game", [])

            # F6/F8 return before raycast and retain no card.
            command("raythrow|1", [])
            command("key|f6", ["Marked."])
            capture_messages = command("key|f8", ["Captured."])
            command("raythrow|0", [])
            capture_input = next(message for message in capture_messages if message.get("action") == "capture")
            saved = next(item for item in list_captures(work / "observation")
                         if item.capture_id == "capture:" + capture_input["input_id"])
            state = json.loads((saved.path / "state.json").read_text())
            assert not state["collections"] and state["screenshot"]["status"] == "captured"

            # Production Source -> Reader -> Speaker: queued notices survive
            # pointer retirement, menu/settings replacement and F6 confirmations.
            backend.blocked = True
            queue_start = len(backend.records)
            command("hover|card", wait=False)
            backend.wait_count(queue_start + 1)
            hover = backend.records[-1]["operation"]
            command("event|completion|First", wait=False)
            command("event|recovery|concentration,1", wait=False)
            expiry_messages = command("event|expired|Contentment,1", wait=False)
            recovery_transaction = next(m for m in expiry_messages
                if m.get("type") == "transaction" and any(
                    op.get("collection", {}).get("kind") == "cultist.resource.recovery"
                    for op in m["operations"]))
            events.wait(type="speaker_accepted", trigger_id=recovery_transaction["transaction_id"])
            assert not hover.event.is_set(), "events must wait for the current read"
            command("hover|other", wait=False)
            backend.wait_count(queue_start + 2)
            first_event = backend.records[-1]
            assert first_event["text"] == "Work finished: First."
            assert hover.status == TerminalStatus.CANCELLED
            command("ui|setting", wait=False)
            command("hover|empty", wait=False)
            command("key|f6", wait=False)
            command("hover|card", wait=False)
            command("key|f12", wait=False)
            command("hover|other", wait=False)
            assert not first_event["operation"].event.is_set(), "hover/F6/history interrupted an event"
            # Event order, queued confirmation, requested replay, newest hover.
            expected = ["Work finished: First.", "Reason recovered.", "Contentment expired.",
                        "Marked.", "Contentment expired.", OTHER]
            for index, spoken in enumerate(expected):
                backend.wait_count(queue_start + 2 + index)
                record = backend.records[queue_start + 1 + index]
                assert record["text"] == spoken, (index, record["text"], expected)
                record["operation"].finish()
            backend.blocked = False
            command("hover|empty", [])

            # The ending occurrence uses the production Source -> Reader ->
            # queued Speaker path. Scene obstruction cancels the old hover;
            # the ending event then survives a newer button interaction.
            backend.blocked = True
            ending_start = len(backend.records)
            command("hover|card", wait=False)
            backend.wait_count(ending_start + 1)
            old_hover = backend.records[-1]["operation"]
            command("ending|new|NO MORE^Despair devours thought.", wait=False)
            assert old_hover.event.wait(2) and old_hover.status == TerminalStatus.CANCELLED
            command("ending|fade|0", wait=False)
            backend.wait_count(ending_start + 2)
            ending_event = backend.records[-1]
            assert ending_event["text"] == ENDING and ending_event["category"] == "cultist.event"
            command("ending|hover|button", wait=False)
            assert not ending_event["operation"].event.wait(0.1), "ending event interrupted by hover"
            ending_event["operation"].finish()
            backend.wait_count(ending_start + 3)
            ending_button = backend.records[-1]
            assert ending_button["text"] == "Main menu."
            ending_button["operation"].finish()
            backend.blocked = False
            command("reset_game", [])

            # F3 cancels current AND pending events; a game reset cancels
            # already-enqueued events and clears history despite an unchanged
            # active master scene (Cultist uses additive playfields).
            for cancel in ("key|f3", "reset_game"):
                backend.blocked = True
                before = len(backend.records)
                command("event|completion|Stop me", wait=False)
                backend.wait_count(before + 1)
                playing = backend.records[-1]["operation"]
                command("event|completion|Pending", wait=False)
                command(cancel, wait=False)
                assert playing.event.wait(2) and playing.status == TerminalStatus.CANCELLED
                backend.blocked = False
                command("hover|empty", [])
                assert len(backend.records) == before + 1, "cancelled event restarted"
            command("key|f12", ["No messages yet."])

            # Entry speaks once. Artwork/text children and passive frames are
            # the same target. F4 repeats; F3 stays stopped until change.
            command("hover|child", [CARD])
            command("event|completion|Off pointer", ["Work finished: Off pointer."])
            command("key|f4", [CARD])
            command("hover|card", [])
            command("hover|slot", [])
            command("key|f4", [CARD])
            command("key|f3", [])
            command("hover|child", [])
            command("tick|3|Tabletop", [])
            command("key|f4", [CARD])
            command("key|f3", [])
            command("hover|empty", [])
            command("hover|card", [CARD])

            # Stationary mutation refreshes evidence silently. Shroud is checked
            # before throwing text getters and F4 reads the current safe value.
            command("shroud|1", [])
            command("hover|card", [])
            hidden = command("key|f4", ["Face down."])
            assert ("Health" not in json.dumps(hidden) and "My health" not in json.dumps(hidden)
                    and "hidden.aspect" not in json.dumps(hidden))
            command("shroud|0", [])
            command("text|Health|My health is good.", [])
            command("hover|card", [])
            command("key|f4", [CARD])

            # All visible aspects retain game ordering and typed levels between
            # name and description. The existing safe incomplete-card maps and
            # the zero-aspect variant keep exact output without placeholders.
            command("text|Health|", [])
            command("hover|card", [])
            command("key|f4", ["Health. Aspects. Lantern 1. Forge 2."])
            command("text||My health is good.", [])
            command("hover|card", [])
            command("key|f4", ["Aspects. Lantern 1. Forge 2. My health is good."])
            command("text|Health|My health is good.", [])
            command("aspects|none", [])
            command("hover|card", [])
            command("key|f4", ["Health. My health is good."])
            command("aspects|many|9", [])
            command("hover|card", [])
            command("key|f4", ["Health. Aspects. " + " ".join(f"Aspect {i} 1." for i in range(9)) + " My health is good."])
            command("aspects|many|17", [])
            command("hover|card", [])
            command("key|f4", ["Health. Aspect details unavailable. My health is good."])
            command("aspects|default", [])
            command("hover|card", [])
            command("key|f4", [CARD])

            # Unsafe targets retire/cancel and never fall through. Restoration
            # plus re-entry announces once. These checks retain the old validity
            # and hidden-getter traps rather than weakening them for hover.
            for invalid, restored, reason in (
                ("dead|1", "dead|0", "token_defunct"),
                ("payload_dead|1", "payload_dead|0", "payload_defunct"),
                ("valid|0", "valid|1", "payload_invalid"),
                ("token_valid|0", "token_valid|1", "token_invalid"),
                ("enabled|0", "enabled|1", "token_inactive"),
                ("payload|noncard", "payload|card", "payload_not_element_stack"),
            ):
                command(invalid, [])
                command("hover|card", [])
                command("key|f4", [])
                command(restored, [])
                command("hover|child", [CARD])
                assert reason in "\n".join(logs)

            command("hover|overlay", [])
            command("key|f4", [])
            command("hover|card", [CARD])
            command("held|left", [])
            command("hover|other", [])
            command("held|none", [])
            command("hover|other", [OTHER])
            command("focus|0", [])
            command("focus|1", [])
            command("hover|other", [OTHER])
            command("scene_same", [])
            command("hover|other", [OTHER])

            # Effective binding checks and one-key-command priority.
            command("bind|f4", [])
            command("key|f4", [])
            command("bind|none", [])
            command("key|both", [])
            command("key|f4,f6", ["Marked."])
            command("key|f4,f8", ["Captured."])

            # The post-ending legacy screen is a separate known controller,
            # not the startup menu. Its initial checked Toggle is not selected
            # while the game-owned selected index is -1. Selection, panel and
            # preview changes use the same production Content publisher.
            command("legacy|new", [])
            command("legacy|black|1", [])
            command("legacy|choice|0", [])
            command("legacy|button", [])
            command("key|f4", [])
            command("legacy|choice|0", [])
            command("legacy|black|0", ["Physician. 1 of 3."])
            command("legacy|choice|0", [])
            command("key|f4", ["Physician. 1 of 3."])
            command("legacy|description", [])
            command("key|f4", [])
            command("legacy|select|1", [])
            command("legacy|choice|1", ["Detective. Selected. 2 of 3."])
            command("legacy|disable|1", [])
            command("legacy|choice|1", ["Detective. Selected. Unavailable. 2 of 3."])
            command("legacy|enable|1", [])
            command("legacy|description", [
                "Detective. I am an Inspector in the capital's police, charged with the investigation of the most vile and wretched things that one human does to another. Available because of your ending."
            ])
            command("legacy|description", [])
            command("key|f4", [
                "Detective. I am an Inspector in the capital's police, charged with the investigation of the most vile and wretched things that one human does to another. Available because of your ending."
            ])
            command("legacy|preview|0", ["Reason. Count 1."])
            command("legacy|preview|0", [])
            command("key|f4", ["Reason. Count 1."])
            command("legacy|preview|1", ["Inspector's Position. Count 1."])
            command("legacy|fade|2", [])
            command("key|f4", [])
            command("legacy|settle|2", [])
            command("legacy|preview|0", ["Passion. Count 2."])
            command("legacy|hide", [])
            command("key|f4", [])
            command("legacy|settle|2", [])
            command("legacy|foreign", [])
            command("legacy|button", ["Start New Game."])
            command("legacy|replace", [])
            command("legacy|choice|0", ["Physician. 1 of 3."])
            command("reset_game", [])
            command("legacy|choice|0", [])

            # Source dispatches the opening read once. Buttons hover-read; blank background
            # does not. F11 survives passive/same hover; a new button replaces it.
            command("menu|new|saved", [])
            command("menu|settle", ["Main menu. Continue. F11 for choices."])
            menu_labels = ["Continue", "WHO IS RESPONSIBLE?", "PURGE SAVE", "LEAVE",
                           "The Sixth History", "News", "Settings", "Language", "Collection"]
            for position, role in enumerate(range(1, 10), 1):
                command("menu|hover|" + str(role),
                        [menu_labels[position - 1] + ". " + str(position) + " of 9."])
            command("menu|hover|1", ["Continue. 1 of 9."])
            command("menu|hover|1", [])
            command("key|f4", ["Continue. 1 of 9."])
            full = "Main menu. Continue. WHO IS RESPONSIBLE?. PURGE SAVE. LEAVE. The Sixth History. News. Settings. Language. Collection."
            command("key|f11", [full])
            command("menu|settle", [])
            command("menu|hover|1", [])
            command("menu|background", [])
            command("menu|hover|7", ["Settings. 7 of 9."])
            command("menu|disable|7", [])
            command("menu|hover|7", [])
            command("key|f4", ["Settings. Unavailable. 7 of 9."])
            command("menu|hide|6", [])
            command("menu|settle", [])       # hidden label getter throws if touched
            command("menu|show|6", [])
            command("menu|hover|6", ["News. 6 of 9."])
            command("menu|background", [])
            command("key|f4", ["Main menu. Continue. F11 for choices."])
            command("menu|modal|1", [])
            command("menu|settle", [])
            command("key|f4", [])
            command("menu|modal|0", [])
            command("menu|settle", [])
            command("menu|hover|1", ["Continue. 1 of 9."])
            command("menu|generic", ["Visible promotion."])
            command("menu|settle", [])
            command("menu|modal|1", [])
            command("menu|settle", [])
            command("key|f4", [])
            command("menu|modal|0", [])
            command("menu|settle", ["Visible promotion."])
            command("menu|hover|1", ["Continue. 1 of 9."])
            # Captured Purge Save is a plain bound fader, with non-raycastable
            # labels. Real BG_Title/BG_Body hits share one text owner. Its
            # buttons call the same menu controller as the background menu.
            command("purge|show", [])
            command("purge|hover|title", [PURGE_CONFIRMATION])
            command("purge|hover|body", [])
            command("key|f4", [PURGE_CONFIRMATION])
            command("purge|hover|keep", ["KEEP."])
            command("purge|hover|purge", ["PURGE."])
            command("purge|disable", ["PURGE. Unavailable."])
            command("purge|enable", ["PURGE."])
            command("purge|hover|close", ["Close."])
            command("key|f4", ["Close."])
            command("menu|hover|1", [])
            command("menu|generic", [])
            command("key|f4", [])
            command("key|f11", [])
            command("purge|hover|body", [PURGE_CONFIRMATION])
            command("purge|fade", [])
            command("key|f4", [])
            command("purge|settle", [PURGE_CONFIRMATION])
            command("key|f3", [])
            command("purge|settle", [])
            command("key|f4", [PURGE_CONFIRMATION])
            command("purge|hide", [])
            command("menu|hover|1", ["Continue. 1 of 9."])
            command("bind|f11", [])
            command("key|f11", [])
            command("bind|none", [])

            # The alternate no-save primary action is the same bounded menu,
            # not a second inventory or map identity.
            command("menu|destroy", [])
            command("menu|new|empty", [])
            command("menu|settle", ["Main menu. BEGIN GAME. F11 for choices."])
            command("menu|hover|0", ["BEGIN GAME. 1 of 8."])
            command("menu|destroy", [])
            command("menu|new|saved", [])
            command("menu|settle", ["Main menu. Continue. F11 for choices."])
            command("menu|hover|1", ["Continue. 1 of 9."])

            # Receiver recovery cannot revive a target retired while absent.
            receiver.close()
            receiver = None
            source_path.unlink()
            command("hover|empty", [])
            receiver = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            receiver.bind(str(source_path))
            receiver.setblocking(False)
            command("key|f3", [])
            command("menu|hover|1", ["Continue. 1 of 9."])
            recovered_state = coordinator.reader.capture_state()["collections"]
            assert len(recovered_state) == 1 and recovered_state[0]["data"]["kind"] == "cultist.menu.target", recovered_state

            # Real runtime plus deliberately blocking/cancellable backend.
            command("menu|enable|7", [])
            backend.blocked = True
            menu_start = len(backend.records)
            command("key|f11", wait=False)
            backend.wait_count(menu_start + 1)
            overview = backend.records[-1]
            assert overview["text"].startswith("Main menu.")
            command("menu|settle", wait=False)
            command("menu|hover|1", wait=False)
            time.sleep(0.05)
            assert not overview["operation"].event.is_set(), "same-hover must preserve F11"
            command("menu|hover|7", wait=False)
            assert overview["operation"].event.wait(2) and overview["operation"].status == TerminalStatus.CANCELLED
            backend.wait_count(menu_start + 2)
            assert backend.records[-1]["text"] == "Settings. 7 of 9."
            generic_start = len(backend.records)
            command("menu|generic", wait=False)
            backend.wait_count(generic_start + 1)
            command("key|f11", wait=False)
            backend.wait_count(generic_start + 2)
            generic_overview = backend.records[-1]["operation"]
            command("menu|settle", wait=False)
            command("menu|settle", wait=False)
            time.sleep(0.05)
            assert not generic_overview.event.is_set(), "stationary generic control must preserve F11"
            assert len(backend.records) == generic_start + 2
            command("menu|generic", wait=False)  # new owner, even though its label is identical
            assert generic_overview.event.wait(2) and generic_overview.status == TerminalStatus.CANCELLED
            backend.wait_count(generic_start + 3)
            assert backend.records[-1]["text"] == "Visible promotion."
            # New confirmation routing must actually cancel a playing read,
            # not merely produce the expected text in an immediate backend.
            command("purge|show", wait=False)
            purge_start = len(backend.records)
            command("purge|hover|body", wait=False)
            backend.wait_count(purge_start + 1)
            warning = backend.records[-1]
            assert warning["text"] == PURGE_CONFIRMATION and not warning["operation"].event.is_set()
            command("purge|hover|keep", wait=False)
            assert warning["operation"].event.wait(2) and warning["operation"].status == TerminalStatus.CANCELLED
            backend.wait_count(purge_start + 2)
            keep = backend.records[-1]
            assert keep["text"] == "KEEP."
            command("purge|hide", wait=False)
            assert keep["operation"].event.wait(2) and keep["operation"].status == TerminalStatus.CANCELLED
            command("menu|destroy", [])
            command("hover|empty", [])
            start = len(backend.records)
            command("hover|card", wait=False)
            backend.wait_count(start + 1)
            a = backend.records[-1]
            assert a["text"] == CARD and not a["operation"].event.is_set()
            command("hover|other", wait=False)
            assert a["operation"].event.wait(2) and a["operation"].status == TerminalStatus.CANCELLED
            backend.wait_count(start + 2)
            b = backend.records[-1]
            assert b["text"] == OTHER
            command("hover|empty", wait=False)
            assert b["operation"].event.wait(2) and b["operation"].status == TerminalStatus.CANCELLED
            time.sleep(0.05)
            assert len(backend.records) == start + 2

            # Focus, stale-scene raycasts, overlays and drag all cut the live
            # operation and leave the receiver healthy for the next target.
            for cancel, restore in (
                ("focus|0", "focus|1"),
                ("scene_same", None),
                ("hover|overlay", None),
                ("held|left", "held|none"),
            ):
                count = len(backend.records)
                command("hover|card", wait=False)
                backend.wait_count(count + 1)
                live = backend.records[-1]
                if cancel == "held|left":
                    command(cancel, wait=False)
                    command("hover|other", wait=False)
                else:
                    command(cancel, wait=False)
                assert live["operation"].event.wait(2) and live["operation"].status == TerminalStatus.CANCELLED, cancel
                if restore is not None:
                    command(restore, wait=False)
                command("hover|empty", wait=False)

            stopped_start = len(backend.records)
            command("hover|card", wait=False)
            backend.wait_count(stopped_start + 1)
            stopped = backend.records[-1]
            command("key|f3", wait=False)
            assert stopped["operation"].event.wait(2)
            command("hover|child", wait=False)
            time.sleep(0.05)
            assert len(backend.records) == stopped_start + 1
            command("key|f4", wait=False)
            backend.wait_count(stopped_start + 2)
            backend.records[-1]["operation"].finish()

            # Park Reader while A-B-C traffic arrives. Old explicit commands are
            # generation-abandoned; only final C (the first card again) starts.
            command("hover|empty", wait=False)
            parked = []
            before_rapid = len(backend.records)
            with coordinator._chronology:
                for value in ("hover|card", "hover|other", "hover|card"):
                    driver_send(value)
                    diagnostics()
                    parked.extend(drain())
                for message in parked:
                    coordinator.handle(message)
            backend.wait_count(before_rapid + 1)
            assert backend.records[-1]["text"] == CARD
            backend.records[-1]["operation"].finish()
            time.sleep(0.1)
            assert len(backend.records) == before_rapid + 1
            backend.blocked = False

            command("hover|empty", [])
            command("ui|dialog", ["Tutorial. Choose a card. Drag it to Work."])
            command("ui|dialog-title", [])
            command("key|f4", ["Tutorial. Choose a card. Drag it to Work."])
            command("ui|dialog-hide", [])
            command("key|f4", [])
            command("ui|dialog-show", ["Tutorial. Choose a card. Drag it to Work."])
            command("retire_unrelated", [])
            command("ui|work", ["Work. Earn a living, or practice the invisible arts. [Choose a card.]"])
            command("retire_unrelated", [])
            command("ui|work-time|10.0s", [])
            timed_work = "Work. Time remaining: 10.0s. Earn a living, or practice the invisible arts. [Choose a card.]"
            command("key|f4", [timed_work])
            command("hover|empty", [])
            backend.blocked = True
            count = len(backend.records)
            command("ui|work", wait=False)
            backend.wait_count(count + 1)
            countdown_read = backend.records[-1]["operation"]
            assert backend.records[-1]["text"] == timed_work
            # Replacing the same retained lifetime with fresh time must not
            # interrupt an in-progress narrative or start another read.
            for remaining in ("9.9s", "9.8s", "9.7s"):
                messages = command("ui|work-time|" + remaining, [], wait=False)
                assert not any(m["type"] == "input" for m in messages)
            assert not countdown_read.event.wait(0.1)
            assert len(backend.records) == count + 1
            countdown_read.finish()
            backend.blocked = False
            command("key|f4", [timed_work.replace("10.0s", "9.7s")])
            command("key|f3", [])
            command("ui|work-time|9.6s", [])
            command("ui|work-time-hide", [])
            command("key|f4", ["Work. Earn a living, or practice the invisible arts. [Choose a card.]"])
            command("ui|work-body|A new note.", ["Work. A new note."])
            command("ui|slot", ["Passion. Empty slot in Work."])
            command("ui|work-time|9.5s", [])
            command("ui|work-time|9.4s", [])
            command("ui|close", ["Close."])
            command("ui|verb", ["Work."])
            command("ui|verb-shroud", [])
            command("ui|verb", [])
            command("ui|button", ["Start [S]. Unavailable."])
            command("ui|button-empty", [])  # no fallback to parent Work text
            command("ui|button-restore", ["Start [S]. Unavailable."])
            command("ui|footer", ["Unpause [Space]."])
            command("key|f4", ["Unpause [Space]."])
            command("ui|stack", ["Stack cards."])
            command("ui|counter", ["Health: 0."])
            command("ui|counter", [])  # stable hover remains silent, including main zero
            command("ui|counter-secondary|2", [])  # producer refreshes retained evidence without narration
            command("key|f4", ["Health: 1. Fatigue: 2."])
            command("ui|counter-rebind", ["Funds: 0."])  # reusing the owner for another resource is a new announcement
            command("ui|setting", ["UI Scaling. 100%."])  # nested +/- Button resolves to setting
            command("ui|setting", [])
            command("ui|setting-value|110%", ["UI Scaling. 110%."])
            command("ui|keybinding", ["Pause / Unpause. Space."])
            command("ui|tab", ["Sound. Selected."])
            command("hover|card", [CARD])
            command("retire_unrelated", [])
            command("hover|empty", [])
            backend.blocked = True
            count = len(backend.records)
            command("ui|dialog", wait=False)
            backend.wait_count(count + 1)
            dialog = backend.records[-1]["operation"]
            command("ui|button", wait=False)
            assert dialog.event.wait(2) and dialog.status == TerminalStatus.CANCELLED
            backend.wait_count(count + 2)
            button = backend.records[-1]["operation"]
            command("hover|empty", wait=False)
            assert button.event.wait(2) and button.status == TerminalStatus.CANCELLED
            backend.blocked = False

            all_logs = "\n".join(logs)
            for expected in ("binding=conflict", "payload_not_element_stack", "token_defunct",
                             "payload_defunct", "payload_invalid", "token_invalid"):
                assert expected in all_logs, (expected, all_logs)
            assert "My health is good" not in all_logs and "A clear mind" not in all_logs

            command("close", [])
            producer.stdin.write("exit\n")
            producer.stdin.flush()
            assert producer.wait(timeout=5) == 0, producer.stderr.read()
            coordinator.close()
            coordinator = None
            print("PASS: Cultist card/menu hover speaks once per target, children stay stable, F3/F4/F11 and command priority hold")
            print("PASS: production Source -> Reader/runtime -> blocking cancellable Speaker cuts A/B, blank, focus, scene, drag, overlay and invalid targets")
            print("PASS: shroud-before-text, capture/mark independence, binding safety, receiver recovery and rapid A-B-C chronology")
        finally:
            if producer.poll() is None:
                producer.kill()
                producer.wait(timeout=5)
            producer.stdin.close()
            producer.stdout.close()
            producer.stderr.close()
            speaker.controller.stop(0)
            if coordinator is not None:
                coordinator.close()
            if receiver is not None:
                receiver.close()
            speaker.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
