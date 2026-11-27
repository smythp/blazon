#!/usr/bin/env python3
"""Listener and wire mirror for the Caves of Qud Blazon mod, no runtime required.

Binds a Unix datagram socket, prints each datagram's type, collection kind and
text fields, and validates every transaction envelope through the runtime's own
EvidenceStore (blazon.structure, schema from blazon.protocol). Point the game
at it with BLAZON_SOCKET and watch the surfaces speak as JSON:

    python3 tools/qud/listen.py /tmp/blazon/qud.sock

BridgeMirror below is a method-for-method port of the mod's emission logic
(BlazonBridge.cs plus the gates in BlazonPatches.cs and BlazonTicker.cs). It is
the executable spec of what the mod sends: the selftest drives it through a
real socket into the validation path, and the checked-in fixtures under
blazon/fixtures/qud-*.phase1.json are its output, regenerated with

    python3 tools/qud/listen.py --write-fixtures

Self-test, no game needed:

    python3 tools/qud/listen.py --selftest
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from blazon.protocol import SCHEMA  # noqa: E402
from blazon.structure import EvidenceError, EvidenceStore  # noqa: E402

FIXTURES_DIR = REPO_ROOT / "blazon" / "fixtures"
FIXTURE_RUN = "qud-mod:fixture:pid0:random0000000000000000"


def drop_decorations(text: str) -> str:
    """Mirror BlazonMarkup.DropDecorations on already-unmarked text.

    Qud's internal CP437 bytes 0xb0-0xdf are shade, box-drawing, and block
    glyphs. Raw 0xea (omega) and 0xed (phi) frame game-summary headings but
    carry meaning elsewhere, so only a same-glyph, space-separated line frame
    is removed.
    """
    if not text:
        return ""
    plain = "".join(c for c in text if not "\u00b0" <= c <= "\u00df")
    cleaned: list[str] = []
    segments = plain.split("\n")
    for index, segment in enumerate(segments):
        carriage_return = segment.endswith("\r")
        line = segment[:-1] if carriage_return else segment
        first = len(line) - len(line.lstrip())
        last = len(line.rstrip()) - 1
        framed = (
            first < last
            and line[first] in "\u00ea\u00ed"
            and line[last] == line[first]
            and first + 1 < last
            and line[first + 1].isspace()
            and line[last - 1].isspace()
        )
        if framed:
            line = line[:first] + line[first + 1:last].strip() + line[last + 1:]
        if carriage_return:
            line += "\r"
        if index + 1 < len(segments):
            line += "\n"
        cleaned.append(line)
    return "".join(cleaned)


def strip_markup(text: str) -> str:
    """Mirror BlazonMarkup's brace/color scan for semantic label fixtures."""
    plain: list[str] = []
    in_control = False
    control_depth = 0
    pos = 0
    while pos < len(text):
        char = text[pos]
        if in_control:
            if char == "|":
                in_control = False
            pos += 1
            continue
        if pos + 1 < len(text):
            if char == "{" and text[pos + 1] == "{":
                if pos + 2 < len(text) and text[pos + 2] == "[":
                    plain.append("[")
                in_control = True
                control_depth += 1
                pos += 2
                continue
            if control_depth > 0 and char == "}" and text[pos + 1] == "}":
                control_depth -= 1
                pos += 2
                continue
        if pos + 1 < len(text) and char in "&^":
            following = text[pos + 1]
            if following != char:
                pos += 2
                continue
            plain.append(char)
            pos += 2
            continue
        plain.append(char)
        pos += 1
    decoded = "".join(plain)
    for entity, value in (
        ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'),
        ("&apos;", "'"), ("&#39;", "'"), ("&amp;", "&"),
    ):
        decoded = decoded.replace(entity, value)
    return drop_decorations(decoded)


def strip_label(text: str) -> str:
    """Mirror BlazonMarkup.StripLabel for rendered menu labels."""
    plain = strip_markup(text).strip()
    if "<" in plain and ">" in plain:
        plain = plain.replace("<", "").replace(">", "").strip()
    if len(plain) > 2 and plain.startswith("["):
        close = plain.find("]")
        if close > 0 and close + 1 < len(plain) and plain[close + 1] == " ":
            plain = plain[close + 2:].lstrip()
    return plain


def describe_transaction(store: EvidenceStore, message: dict[str, Any]) -> list[str]:
    """Validate through the EvidenceStore and describe what was carried."""
    lines: list[str] = []
    resync = " resync" if message.get("resync") is True else ""
    try:
        result = store.apply(message)
    except EvidenceError as error:
        lines.append(
            f"transaction{resync} seq={message.get('sequence')} INVALID: {error}"
        )
        return lines
    status = result.status
    if result.reason:
        status += f" ({result.reason})"
    lines.append(f"transaction{resync} seq={result.sequence} {status}")
    for operation in message.get("operations", []):
        op = operation.get("op")
        if op == "replace":
            collection = operation.get("collection", {})
            texts = []
            for piece in operation.get("pieces", []):
                value = piece.get("value", {})
                if value.get("type") == "text":
                    texts.append(f"{piece.get('key')}={value.get('text')!r}")
                elif value.get("type") == "integer":
                    texts.append(f"{piece.get('key')}={value.get('integer')}")
                elif value.get("type") == "enum":
                    texts.append(f"{piece.get('key')}={value.get('code')}")
            lines.append(f"  {collection.get('kind')}: {', '.join(texts)}")
        elif op == "end_lifetime":
            lifetime = operation.get("lifetime", {})
            lines.append(f"  end {lifetime.get('kind')} {lifetime.get('id')}")
    return lines


def describe(store: EvidenceStore, message: dict[str, Any]) -> list[str]:
    kind = message.get("type")
    if kind == "transaction":
        return describe_transaction(store, message)
    if kind == "heartbeat":
        return [
            "heartbeat screen={screen!r} frame={frame} uptime={uptime}s "
            "tx={tx} raw={raw} inputs={inputs}".format(
                screen=message.get("screen"),
                frame=message.get("frame"),
                uptime=message.get("uptime_seconds"),
                tx=message.get("transactions_sent"),
                raw=message.get("raw_draws_sent"),
                inputs=message.get("inputs_sent"),
            )
        ]
    if kind == "input":
        return [f"input action={message.get('action')!r} id={message.get('input_id')}"]
    if kind == "raw_draw":
        text = str(message.get("text", ""))
        if len(text) > 120:
            text = text[:117] + "..."
        return [f"raw_draw screen={message.get('screen')!r} text={text!r}"]
    return [f"unknown datagram type {kind!r}"]


def listen(path: str) -> None:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    sock.bind(path)
    print(f"listening on {path} (schema {SCHEMA})", flush=True)
    store = EvidenceStore()
    while True:
        datagram = sock.recv(1 << 20)
        try:
            message = json.loads(datagram.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            print(f"undecodable datagram ({len(datagram)} bytes): {error}", flush=True)
            continue
        for line in describe(store, message):
            print(line, flush=True)


# ---------------------------------------------------------------------------
# BridgeMirror: the mod's emission logic, ported. Every envelope, id, origin,
# hook, sequencing, and behavioural gate below mirrors a named site in
# tools/qud/mod/blazon. When the C# changes, this class and the fixtures it
# writes must change with it - the selftest compares the two on disk.
# ---------------------------------------------------------------------------

GAME = "qud/game"
POINTER = "qud/pointer"
BUILD = "steam-24626113+blazon"
MESSAGE_LOG_CAPACITY = 50

# -- orientation composition (BlazonOrientation.cs, ported) -----------------
# The F7 scan body is precomposed by the mod; these pure functions are its
# executable spec. Order, labels, joining and the bound are pinned by
# tests/test_qud_maps.py; the C# must match them string for string.

MAX_RING = 6

RING_ONE_LABELS = ("northwest", "north", "northeast", "east",
                   "southeast", "south", "southwest", "west")


def ring_perimeter(ring: int) -> list[tuple[int, int]]:
    """Clockwise perimeter offsets at Chebyshev radius `ring`: top edge
    eastward, right edge southward, bottom edge westward, left edge
    northward. Ring 1 is exactly NW, N, NE, E, SE, S, SW, W."""
    cells: list[tuple[int, int]] = []
    for dx in range(-ring, ring + 1):
        cells.append((dx, -ring))
    for dy in range(-ring + 1, ring + 1):
        cells.append((ring, dy))
    for dx in range(ring - 1, -ring - 1, -1):
        cells.append((dx, ring))
    for dy in range(ring - 1, -ring, -1):
        cells.append((-ring, dy))
    return cells


def direction_label(dx: int, dy: int) -> str:
    """Deterministic spoken label for a perimeter offset: the eight compass
    names on cardinals and exact diagonals, and 'north, 2 east'-style labels
    for the off-diagonal outer cells."""
    ns = "north" if dy < 0 else "south"
    ew = "east" if dx > 0 else "west"
    if dx == 0:
        return ns
    if dy == 0:
        return ew
    if abs(dx) == abs(dy):
        return ns + ew
    if abs(dy) > abs(dx):
        return f"{ns}, {abs(dx)} {ew}"
    return f"{ew}, {abs(dy)} {ns}"


class CellDescription(str):
    """A position's description with whether a run of it may collapse: a
    wall, an edge, darkness or clear is one thing across cells; an object,
    or a creature in the way, is one thing per cell (BlazonOrientation
    DescribeCell's out parameter)."""

    collapsible: bool

    def __new__(cls, text: str, collapsible: bool) -> "CellDescription":
        obj = str.__new__(cls, text)
        obj.collapsible = collapsible
        return obj


def describe_cell(in_zone: bool, visible: bool, passable: bool,
                  blocker_name: str = "", object_name: str = "",
                  blocker_is_creature: bool = False) -> CellDescription:
    """One perimeter position's description, from the authoritative facts the
    mod reads (zone bounds, Cell.IsVisible, Cell.IsPassable(player), the
    visible blocking object and whether it is a combat object,
    GetHighestRenderLayerInteractableObjectFor)."""
    if not in_zone:
        return CellDescription("zone edge", True)
    if not visible:
        return CellDescription("not visible", True)
    if not passable:
        text = f"blocked by {blocker_name}" if blocker_name else "blocked"
        return CellDescription(text, not blocker_is_creature)
    if object_name:
        return CellDescription(object_name, False)
    return CellDescription("clear", True)


def compose_ring_body(ring: int, describe) -> str:
    """The precomposed scan body: 'Ring N: <label> <description>; ...'.
    `describe(dx, dy)` answers for one offset; the joining rules are
    join_ring_body's."""
    perimeter = ring_perimeter(ring)
    labels = [direction_label(dx, dy) for dx, dy in perimeter]
    described = [describe(dx, dy) for dx, dy in perimeter]
    return join_ring_body(ring, labels, [str(d) for d in described],
                          [bool(getattr(d, "collapsible", False)) for d in described])


def join_ring_body(ring: int, labels: list[str], descriptions: list[str],
                   collapsible: list[bool]) -> str:
    """Mirror BlazonOrientation.JoinRingBody and skip clear positions.
    Merge adjacent perimeter positions with equal descriptions if both
    are collapsible (walls, edges, darkness or clear floor). A run can
    speak as 'zone edge from northwest to northeast'. Objects, creatures
    and other single positions keep '<label> <desc>'.
    The perimeter is a loop, so a run at its end continues into the run
    at its start and the joined run speaks first. A ring with one
    description everywhere is 'all <desc>' - 'all clear', 'all not
    visible'. Runs are found over every position before clears are
    dropped, so two 'not visible' cells with a clear between never merge
    into a claim about the cell between them."""
    # A run carries its flag and only extends over collapsible positions,
    # so both sides must agree to extend or to merge across the wrap: an
    # item the game names "clear" beside bare floor must not join the
    # floor's run and vanish with it.
    runs: list[list] = []  # [start index, end index, description, collapsible]
    for index, description in enumerate(descriptions):
        if (runs and runs[-1][2] == description and runs[-1][3]
                and collapsible[index]):
            runs[-1][1] = index
        else:
            runs.append([index, index, description, collapsible[index]])
    if len(runs) == 1 and runs[0][3]:
        return f"Ring {ring}: all {runs[0][2]}."
    if len(runs) > 1 and runs[0][2] == runs[-1][2] and runs[0][3] and runs[-1][3]:
        tail = runs.pop()
        runs[0][0] = tail[0]
    entries = []
    for start, end, description, can_collapse in runs:
        if description == "clear" and can_collapse:
            continue
        if start == end:
            entries.append(f"{labels[start]} {description}")
        else:
            entries.append(
                f"{description} from {labels[start]} to {labels[end]}"
            )
    if not entries:
        return f"Ring {ring}: all clear."
    return f"Ring {ring}: " + "; ".join(entries) + "."


def join_message_batch(lines: list[str]) -> str:
    """BlazonMessages.JoinBatch: a turn's log lines in order, joined with a
    space; empty lines dropped."""
    return " ".join(line for line in lines if line)


def compose_condition_changes(before: list[str], after: list[str],
                              food_before: str, food_after: str,
                              water_before: str, water_after: str) -> str:
    """BlazonConditions.ComposeChanges: effects gained by name, effects lost
    as 'no longer <name>', then a changed hunger word, then a changed thirst
    word, comma-separated; empty when nothing changed."""
    parts = [name for name in after if name not in before]
    parts += [f"no longer {name}" for name in before if name not in after]
    if food_after != food_before and food_after:
        parts.append(food_after)
    if water_after != water_before and water_after:
        parts.append(water_after)
    return ", ".join(parts)


def same_names(before: list[str], after: list[str]) -> bool:
    """BlazonConditions.SameNames: the same names in any order. Names within
    one list are unique, so an equal count and containment is set equality."""
    return len(before) == len(after) and all(name in before for name in after)


def compose_coating(before: list[str], after: list[str]) -> str:
    """BlazonConditions.ComposeCoating: the whole coating state, not the
    change to it - every coating the player carries now, in effect-list
    order, or an explicit empty state covering liquid coatings and wading.
    Self-contained because a coating announcement replaces the
    pending and the speaking one of its own category."""
    if after:
        return ", ".join(after)
    return "No liquid coatings; not wading." if before else ""


# -- semantic-list labels (BlazonLists.cs, ported) -------------------------
# Category trees and attribute rows are composed from typed data in the mod.
# These pure helpers pin the emitted English string for string.
# Inputs are after BlazonMarkup.StripLabel (so "<none>" arrives as "none").


def category_label(title: str, count: int) -> str:
    return f"{title}, expanded, {count} " + ("option" if count == 1 else "options")


def point_count(count: int) -> str:
    return f"{count} " + ("point" if abs(count) == 1 else "points")


def selection_state(count: int) -> str:
    if count <= 0:
        return "not selected"
    return "selected" if count == 1 else f"{count} selected"


def mutation_label(title: str, cost: int, selected_count: int) -> str:
    return f"{title}, {point_count(cost)}, {selection_state(selected_count)}"


def cybernetics_label(title: str, selected: bool) -> str:
    return f"{title}, " + ("selected" if selected else "not selected")


def attribute_label(name: str, value: int, cost: int) -> str:
    return f"{name}: {value}, {point_count(cost)} to raise"


def embark_points_heading(title: str, remaining: int) -> str:
    return f"{title}, {remaining} points remaining"


def ability_label(
    name: str = "",
    *,
    category: str = "",
    collapsed: bool = False,
    toggleable: bool = False,
    toggle_state: bool = False,
    cooldown_rounds: int = 0,
    enabled: bool = True,
    disabled_reason: str = "",
    reality_based: bool = False,
    reality_usable: bool = True,
) -> str:
    """AbilityManagerLineData as BlazonLists.AbilityLabel speaks it."""
    if category:
        return f"{category}, " + ("collapsed" if collapsed else "expanded")
    parts = [name]
    if toggleable:
        parts.append("on" if toggle_state else "off")
    if cooldown_rounds > 0:
        suffix = "round" if cooldown_rounds == 1 else "rounds"
        parts.append(f"cooldown {cooldown_rounds} {suffix}")
    if not enabled:
        parts.append(disabled_reason or "disabled")
    elif reality_based and not reality_usable:
        parts.append("astrally tethered")
    return ", ".join(parts)


def menu_option_label(action: str, key: str = "") -> str:
    """A MenuOption as BlazonLists.LabelFor speaks it: the action, then its
    key when the game describes one ("Randomize Selection, R")."""
    return f"{action}, {key}" if key else action


def pick_action_labels(entries: list[tuple[str, bool]],
                       selected_position: int) -> tuple[list[str], int] | None:
    """BlazonLists.AdmitPickActions for the focused pickup hotkey bar.

    entries are the settled bar's (label, disabled) pairs in the game's order,
    each label composed by menu_option_label. A disabled child context
    ("navigate") is never a navigation stop, so it is left out and the game's
    selected position is translated past it. None when the selection rests on
    an unreachable entry: the mod claims nothing then.
    """
    labels: list[str] = []
    selected = -1
    for position, (label, disabled) in enumerate(entries):
        if disabled:
            continue
        if position == selected_position:
            selected = len(labels)
        labels.append(label)
    return (labels, selected) if selected >= 0 else None


def normalize_talk_body(body: str) -> str:
    """Post-Strip talk text, minus WaterRitual's dashed display rule."""
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    kept = []
    for line in lines:
        candidate = line.strip()
        if len(candidate) >= 3 and set(candidate) == {"-"}:
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def journal_heading(display_category: str) -> str:
    """JournalHeading after JournalScreen.GetTabDisplayName."""
    return "Journal" + (f", {display_category}" if display_category else "")


def orientation_bound_body(max_ring: int = MAX_RING) -> str:
    """Spoken when a further press would pass the bound; the ring stays."""
    return f"Scan bound at ring {max_ring}."


def normalize_summary_description(text: str) -> str:
    """BlazonLists.NormalizeDescription on already-unmarked summary text:
    blank lines disappear and visible lines become sentences."""
    joined = ""
    for raw in (text or "").split("\n"):
        line = raw.strip().lstrip("\u00f9\u00fa\u2022\u00b7").strip()
        if not line:
            continue
        if joined:
            joined += " " if joined[-1] in ".!?" else ". "
        joined += line
    return joined


def join_sentences(lines) -> str | None:
    """BlazonMarkup.JoinSentences: already-plain lines as sentences, None
    when nothing remains."""
    joined = ""
    for raw in lines:
        line = (raw or "").strip().lstrip("ùú•·").strip()
        if not line:
            continue
        if joined:
            joined += " " if joined[-1] in ".!?" else ". "
        joined += line
    return joined or None


# BlazonQuestText (BlazonSheetText.cs): the highlighted quest row's origin
# and its steps grouped by typed status.
QUEST_FORM_ORIGIN_ONLY = 0
QUEST_FORM_OBJECTIVES = 1
QUEST_FORM_OBJECTIVES_AND_COMPLETED = 2
QUEST_FORM_COMPLETED_ONLY = 3
QUEST_FORM_EVERY_GROUP = 4
QUEST_EMPTY_GROUP = " "
QUEST_UNKNOWN_PLACEHOLDER = "<unknown>"      # QuestsLine.cs:183
QUEST_OPTIONAL_PREFIX = "Optional: "         # QuestLog.cs:42
QUEST_BONUS_PREFIX = "Bonus reward for completing this quest by level "  # :70
QUEST_KEYS = (
    "title", "giver", "giver_known", "location", "location_known", "expanded",
    "form", "objectives", "objective_count", "completed", "completed_count",
    "failed", "failed_count",
)


def quest_step(name: str | None, text: str | None = None, ordinal: int = 0, *,
               finished: bool = False, failed: bool = False,
               optional: bool = False, collapse: bool = False,
               hidden: bool = False) -> dict[str, Any]:
    """One QuestStepText: a QuestStep's name, text, ordinal and flags."""
    return {
        "name": name, "text": text, "ordinal": ordinal, "finished": finished,
        "failed": failed, "optional": optional, "collapse": collapse,
        "hidden": hidden,
    }


def _quest_origin(value: str | None) -> tuple[str, int]:
    plain = strip_label(value or "")
    if value is not None and plain:
        return plain, 1
    return strip_label(QUEST_UNKNOWN_PLACEHOLDER), 0


def _quest_step_sentence(step: dict[str, Any]) -> str | None:
    name = strip_markup(step["name"] or "").strip()
    if not name:
        return None
    if step["optional"]:
        name = QUEST_OPTIONAL_PREFIX + name
    lines = [name]
    if not step["finished"] or not step["collapse"]:
        lines += strip_markup(step["text"] or "").split("\n")
    return join_sentences(lines)


def _quest_group(sentences: list[str]) -> str | None:
    joined = join_sentences(sentences)
    if joined is None:
        return None
    return joined if joined[-1] in ".!?" else joined + "."


def compose_quest(title: str | None, giver: str | None, location: str | None,
                  expanded: bool, steps: list[dict[str, Any]],
                  bonus_levels: list[str] | None = None) -> dict[str, Any]:
    """BlazonQuestText.Compose: the giver and place as QuestsLine draws them
    (the <unknown> placeholder included, with known flags), and, for an
    expanded row, the visible steps in display order grouped as open,
    completed and failed (a failed step is failed before it is finished),
    the level bonus after the open steps."""
    giver_text, giver_known = _quest_origin(giver)
    location_text, location_known = _quest_origin(location)
    summary: dict[str, Any] = {
        "title": strip_label(title or ""),
        "giver": giver_text,
        "giver_known": giver_known,
        "location": location_text,
        "location_known": location_known,
        "expanded": 1 if expanded else 0,
        "form": QUEST_FORM_ORIGIN_ONLY,
        "objectives": QUEST_EMPTY_GROUP,
        "objective_count": 0,
        "completed": QUEST_EMPTY_GROUP,
        "completed_count": 0,
        "failed": QUEST_EMPTY_GROUP,
        "failed_count": 0,
    }
    if not expanded:
        return summary
    visible = [step for step in steps if step is not None and not step["hidden"]]
    visible.sort(key=lambda step: step["ordinal"])  # stable, as OrderBy is
    open_steps: list[str] = []
    completed: list[str] = []
    failed: list[str] = []
    for step in visible:
        sentence = _quest_step_sentence(step)
        if sentence is None:
            continue
        if step["failed"]:
            failed.append(sentence)
        elif step["finished"]:
            completed.append(sentence)
        else:
            open_steps.append(sentence)
    summary["objective_count"] = len(open_steps)
    summary["completed_count"] = len(completed)
    summary["failed_count"] = len(failed)
    open_lines = list(open_steps)
    for level in bonus_levels or []:
        plain = strip_markup(level or "").strip()
        if plain:
            open_lines.append(QUEST_BONUS_PREFIX + plain + ".")
    open_text = _quest_group(open_lines)
    completed_text = _quest_group(completed)
    failed_text = _quest_group(failed)
    summary["objectives"] = open_text or QUEST_EMPTY_GROUP
    summary["completed"] = completed_text or QUEST_EMPTY_GROUP
    summary["failed"] = failed_text or QUEST_EMPTY_GROUP
    if failed_text is not None:
        summary["form"] = QUEST_FORM_EVERY_GROUP
    elif open_text is not None and completed_text is not None:
        summary["form"] = QUEST_FORM_OBJECTIVES_AND_COMPLETED
    elif open_text is not None:
        summary["form"] = QUEST_FORM_OBJECTIVES
    elif completed_text is not None:
        summary["form"] = QUEST_FORM_COMPLETED_ONLY
    return summary


def skill_points(value: int) -> dict[str, Any]:
    """SheetPoints.ForSkills."""
    return {"skills": True, "skill_points": value}


def attribute_points(attribute: int, mutation: int, term: str,
                     shown: bool) -> dict[str, Any]:
    """SheetPoints.ForAttributes."""
    return {"skills": False, "attribute_points": attribute,
            "mutation_points": mutation, "mutation_term": term,
            "mutation_points_shown": shown}


def sheet_points_key(points: dict[str, Any]) -> tuple:
    if points["skills"]:
        return ("skills", points["skill_points"])
    return ("attributes", points["attribute_points"], points["mutation_points"],
            points["mutation_term"] or "", bool(points["mutation_points_shown"]))


class SheetPointsMirror:
    """BlazonSheetPoints: when a tab's saved point balance is emitted.

    Once per presentation of the tab, after its list announcement (which
    interrupts and would flush a balance sent before it); once per change,
    after the list rebuild the change causes or, failing one, after
    CHANGE_WAIT_FRAMES ticker frames; an entry whose list never begins
    falls back after ENTRY_WAIT_FRAMES; F10 restates it as a new lifetime.
    A popup's own game view retires it, and the tab's return is a new
    entry; both bounds count from the later of the last draw and that
    return. Owners are compared by identity (the tab screens in the mod).
    """

    ENTRY_WAIT_FRAMES = 60
    CHANGE_WAIT_FRAMES = 30

    def __init__(self, bridge: "BridgeMirror") -> None:
        self.bridge = bridge
        self._stash_owner: object | None = None
        self._stash: dict[str, Any] | None = None
        self._stash_frame = 0
        self._presented_owner: object | None = None
        self._presentation = 0
        self._frame = 0
        self._swept_owner: object | None = None
        self._active_frame = 0
        self._live = False
        self._live_owner: object | None = None
        self._live_presentation = 0
        self._live_key: tuple | None = None

    def observe(self, owner: object, values: dict[str, Any]) -> list[dict[str, Any]]:
        if owner is not self._stash_owner:
            self._stash_owner = owner
            self._stash = values
            self._stash_frame = self._frame
        elif self._stash is None or sheet_points_key(self._stash) != sheet_points_key(values):
            self._stash = values
            self._stash_frame = self._frame
        return []

    def present(self, owner: object, values: dict[str, Any]) -> list[dict[str, Any]]:
        self._stash_owner = owner
        self._stash = values
        self._presented_owner = owner
        self._presentation += 1
        self._stash_frame = self._frame
        return []

    def after_list_begin(self, list_owner: object,
                         active_owner: object) -> list[dict[str, Any]]:
        if list_owner is None or list_owner is not active_owner:
            return []
        sent = self._retire_stale(active_owner)
        pending, entry = self._pending(active_owner)
        if pending:
            sent += self._emit(entry)
        return sent

    def sweep(self, active_owner: object, frames: int = 1) -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []
        for _ in range(frames):
            self._frame += 1
            if active_owner is not self._swept_owner:
                self._swept_owner = active_owner
                self._active_frame = self._frame
            sent += self._retire_stale(active_owner)
            pending, entry = self._pending(active_owner)
            wait = self.ENTRY_WAIT_FRAMES if entry else self.CHANGE_WAIT_FRAMES
            since = max(self._stash_frame, self._active_frame)
            if pending and self._frame - since >= wait:
                sent += self._emit(entry)
        return sent

    def restate(self, active_owner: object) -> list[dict[str, Any]]:
        sent = self._retire_stale(active_owner)
        if self._ready(active_owner):
            sent += self._emit(True)
        return sent

    def _ready(self, active_owner: object) -> bool:
        return (active_owner is not None and self._stash is not None
                and active_owner is self._stash_owner
                and active_owner is self._presented_owner)

    def _pending(self, active_owner: object) -> tuple[bool, bool]:
        if not self._ready(active_owner):
            return False, False
        entry = not self._live or self._live_presentation != self._presentation
        return entry or self._live_key != sheet_points_key(self._stash), entry

    def _retire_stale(self, active_owner: object) -> list[dict[str, Any]]:
        if self._live and (active_owner is not self._live_owner
                           or active_owner is not self._presented_owner):
            self._live = False
            self._live_owner = None
            self._live_key = None
            return self.bridge.end_sheet_points()
        return []

    def _emit(self, restart: bool) -> list[dict[str, Any]]:
        sent = self.bridge.emit_sheet_points(self._stash, restart)
        self._live = True
        self._live_owner = self._stash_owner
        self._live_presentation = self._presentation
        self._live_key = sheet_points_key(self._stash)
        return sent


def compose_build_summary(blocks: list[tuple[str, str]]) -> tuple[int, str]:
    """BlazonBuildSummary.Compose after markup stripping: typed
    (Title, Description) blocks in the GetSelections SortOrder."""
    parts: list[str] = []
    for raw_title, raw_description in blocks:
        title = (raw_title or "").strip()
        description = normalize_summary_description(raw_description)
        if not title and not description:
            continue
        part = title
        if title and description:
            part += ": "
        part += description
        if parts and parts[-1][-1] not in ".!?":
            parts[-1] += "."
        parts.append(part)
    return len(parts), " ".join(parts)


def select_world_generation_quote(
    legacy_quote_lines: list[str], modern_quote: str = "",
    modern_attribution: str = "", modern_visible: bool = False,
) -> str:
    """Mirror BlazonWorldGeneration.Begin's visible-quote choice.

    Modern UI selects and renders a different quote from the legacy
    WorldCreationProgress.Page. Its final stored line is a separately visible
    attribution, so retain that line in the readable quote body. A hidden or
    empty modern screen falls back to the legacy page.
    """
    if modern_visible:
        body = normalize_book_body(modern_quote)
        if body:
            attribution = normalize_book_body(modern_attribution)
            return body if not attribution else f"{body}\n{attribution}"
    return normalize_book_body(join_book_lines(legacy_quote_lines))


POPUP_NOT_ON_UI_CONTEXT = "NEEDUICONTEXT"


def desktop_button(command: str, hotkey: str, label: str,
                   bindings: dict[str, str | None]) -> dict[str, str]:
    """One desktop keyboard button as PopupMessage.SubmitCancelButton and its
    siblings build it (PopupMessage.cs:555-597): the current binding
    description in brackets, then the label. An unbound command describes as
    null, which C# concatenates as nothing ("[]")."""
    description = bindings.get(hotkey) or ""
    return {
        "text": "{{W|[" + description + "]}} {{y|" + label + "}}",
        "command": command,
        "hotkey": hotkey,
    }


def submit_cancel_buttons(bindings: dict[str, str | None]) -> list[dict[str, str]]:
    """PopupMessage.SubmitCancelButton on desktop keyboard: AskNumberAsync's
    buttons and AskStringAsync's default."""
    return [
        desktop_button("keep", "Submit", "Submit", bindings),
        desktop_button("Cancel", "Cancel", "Cancel", bindings),
    ]


def submit_cancel_color_buttons(bindings: dict[str, str | None]) -> list[dict[str, str]]:
    """PopupMessage.SubmitCancelColorButton on desktop keyboard. The Color
    text names CmdSystem1 while its hotkey is CmdHelp; neither role reads it."""
    color = desktop_button("Color", "CmdHelp", "Color", bindings)
    color["text"] = ("{{W|[" + (bindings.get("CmdSystem1") or "") + "]}} {{y|Color}}")
    return submit_cancel_buttons(bindings) + [color]


def hold_button(command: str, hotkey: str, label: str,
                bindings: dict[str, str | None]) -> dict[str, str]:
    """One button of the Hold sets (PopupMessage.cs:599-635): the binding
    description without brackets, then the label."""
    return {
        "text": "{{W|" + (bindings.get(hotkey) or "") + "}} {{y|" + label + "}}",
        "command": command,
        "hotkey": hotkey,
    }


def submit_cancel_hold_buttons(bindings: dict[str, str | None]) -> list[dict[str, str]]:
    """PopupMessage.SubmitCancelHoldButton: AskStringAsync's PC buttons for a
    typed confirmation such as RETIRE (CheckpointingSystem.cs:135)."""
    return [
        hold_button("keep", "Submit", "Submit", bindings),
        hold_button("Cancel", "Cancel", "Cancel", bindings),
        hold_button("CmdOptions", "CmdOptions", "Hold to Accept", bindings),
    ]


def cancel_hold_buttons(bindings: dict[str, str | None]) -> list[dict[str, str]]:
    """PopupMessage.CancelHoldButton: no Submit button; OnInputSubmit selects
    Hold to Accept by its CmdOptions hotkey."""
    return [
        hold_button("Cancel", "Cancel", "Cancel", bindings),
        hold_button("CmdOptions", "CmdOptions", "Hold to Accept", bindings),
    ]


def single_button(bindings: dict[str, str | None]) -> list[dict[str, str]]:
    """PopupMessage.SingleButton on desktop keyboard: one Accept,Cancel
    button whose command is Accept - neither a submit nor a cancel role."""
    return [{
        "text": "{{W|press [" + (bindings.get("Accept") or "") + "]}}",
        "command": "Accept",
        "hotkey": "Accept,Cancel",
    }]


def popup_control_description(hotkey: str | None,
                              bindings: dict[str, str | None]) -> str:
    """BlazonPopupControls.Describe: the current description of the button's
    own single hotkey command, "" when there is none. The mod names glyphs and
    punctuation in the spoken key through BlazonTutorial.Normalize and
    NameKeyTokens; fixtures pass descriptions that need no naming."""
    if not hotkey or "," in hotkey or hotkey.startswith("char:"):
        return ""
    description = bindings.get(hotkey)
    if not description or description == POPUP_NOT_ON_UI_CONTEXT:
        return ""
    return description


def popup_control_label(text: str, description: str) -> str:
    """BlazonPopupControls.LabelFor: StripLabel, then the unbracketed key the
    Hold sets draw before their label."""
    label = strip_label(text)
    shown = strip_markup(description).strip()
    if (shown and not strip_markup(text).lstrip().startswith("[")
            and label.startswith(shown + " ")):
        label = label[len(shown) + 1:].lstrip()
    return label


def read_popup_controls(buttons: list[dict[str, str]] | None,
                        bindings: dict[str, str | None]) -> tuple[str, str, str, str]:
    """BlazonPopupControls.Read: (submit_label, submit_key, cancel_label,
    cancel_key) from the popup's own buttons. Submit is the first button
    OnInputSubmit would select (hotkey Submit, Accept or CmdOptions,
    PopupMessage.cs:946-958); cancel the first whose command is Cancel
    (QudBaseMenuController.cs:465)."""
    submit_label = submit_key = cancel_label = cancel_key = ""
    have_submit = have_cancel = False
    for button in buttons or []:
        hotkey = button.get("hotkey")
        description = popup_control_description(hotkey, bindings)
        label = popup_control_label(button.get("text") or "", description)
        if not have_submit and hotkey in ("Submit", "Accept", "CmdOptions"):
            have_submit = True
            submit_label, submit_key = label, description.strip()
        if not have_cancel and button.get("command") == "Cancel":
            have_cancel = True
            cancel_label, cancel_key = label, description.strip()
    return submit_label, submit_key, cancel_label, cancel_key


def popup_controls_mask(submit_label: str, submit_key: str,
                        cancel_label: str, cancel_key: str) -> int:
    """BlazonBridge.ControlsMask: 1 for a submit control with a key, plus 2
    for a cancel control with a key."""
    mask = 0
    if submit_label.strip() and submit_key.strip():
        mask |= 1
    if cancel_label.strip() and cancel_key.strip():
        mask |= 2
    return mask


def is_ellipsis_label(label: str | None) -> bool:
    """BlazonMarkup.IsEllipsisLabel, applied to already stripped labels."""
    return (label or "").strip() in ("...", "…")


class BridgeMirror:
    """Python port of BlazonBridge.cs (plus the ShowPopup suppression gate in
    BlazonPatches.cs:79 and the ticker's focus polling in BlazonTicker.cs).

    Emitting methods return the datagrams they produced, in send order, and
    append them to self.datagrams. A conversation suppresses popup collection
    emission, though the popup begin can still return look/cursor retirement
    transactions. Focus emits only on change after open (first poll is a
    silent baseline).
    """

    def __init__(self, run: str = FIXTURE_RUN) -> None:
        self.run = run
        self.datagrams: list[dict[str, Any]] = []
        self._transaction_sequence = 0
        self._input_sequence = 0
        self._instance_sequence = 0
        self._pending_ends: list[list[dict[str, Any]]] = []
        # Last delivered replace operations per surface, restated with
        # resync=true before every input (BlazonBridge.SendResyncLocked).
        self._message_ops: list[dict[str, Any]] | None = None
        self._message_pending: list[str] = []
        self._message_completed: list[list[str]] = []
        self._message_log: list[str] = []
        self._message_game: object | None = None
        self._message_terminal_flushed = False
        self._popup_ops: list[dict[str, Any]] | None = None
        self._popup_option_ops: list[dict[str, Any]] | None = None
        self._popup_focus_ops: list[dict[str, Any]] | None = None
        self._popup_input_ops: list[dict[str, Any]] | None = None
        self._popup_input_change_ops: list[dict[str, Any]] | None = None
        self._popup_input_controls_ops: list[dict[str, Any]] | None = None
        self._cooking_number = 0
        self._cooking_ops: list[dict[str, Any]] | None = None
        self._cooking_event_ops: list[dict[str, Any]] | None = None
        self._cooking_selection_ops: list[dict[str, Any]] | None = None
        self._cooking_focus_ops: list[dict[str, Any]] | None = None
        self._look_ops: list[dict[str, Any]] | None = None
        self._talk_ops: list[dict[str, Any]] | None = None
        self._talk_option_ops: list[dict[str, Any]] | None = None
        self._talk_focus_ops: list[dict[str, Any]] | None = None
        self._ui_list_ops: list[dict[str, Any]] | None = None
        self._ui_focus_ops: list[dict[str, Any]] | None = None
        self._ui_detail_ops: list[dict[str, Any]] | None = None
        self._build_summary_ops: list[dict[str, Any]] | None = None
        self._build_summary_number = 0
        self._world_generation_ops: list[dict[str, Any]] | None = None
        self._world_generation_number = 0
        self._world_generation_quote = ""
        self._world_generation_step_count = 0
        self._world_generation_step_position = 0
        self._world_generation_step = ""
        self._world_generation_detail = ""
        self._world_generation_progress = 0
        self._world_generation_progress_total = 0
        self._ui_detail_number = 0
        self._ui_detail_key: str | None = None
        self._terminal_ops: list[dict[str, Any]] | None = None
        self._terminal_option_ops: list[dict[str, Any]] | None = None
        self._terminal_focus_ops: list[dict[str, Any]] | None = None
        self._terminal_footer_ops: list[dict[str, Any]] | None = None
        self._tutorial_ops: list[dict[str, Any]] | None = None
        self._tutorial_last: tuple | None = None
        self._here_ops: list[dict[str, Any]] | None = None
        self._here_number = 0
        self._cursor_ops: list[dict[str, Any]] | None = None
        self._cursor_number = 0
        self._book_ops: list[dict[str, Any]] | None = None
        self._book_number = 0
        self._vitals_ops: list[dict[str, Any]] | None = None
        self._vitals_number = 0
        self._hints_ops: list[dict[str, Any]] | None = None
        self._condition_ops: list[dict[str, Any]] | None = None
        self._condition_number = 0
        self._coating_ops: list[dict[str, Any]] | None = None
        self._coating_number = 0
        self._log_ops: list[dict[str, Any]] | None = None
        self._log_number = 0
        self._tab_ops: list[dict[str, Any]] | None = None
        self._tab_number = 0
        self._quest_ops: list[dict[str, Any]] | None = None
        self._quest_number = 0
        self._quest_key: str | None = None
        self._sheet_points_ops: list[dict[str, Any]] | None = None
        self._sheet_points_number = 0
        self._sheet_points_skills = False
        # BlazonSheetPoints, driving this bridge's sheet-point emissions.
        self.points = SheetPointsMirror(self)
        self._hints_number = 0
        self._orientation_ops: list[dict[str, Any]] | None = None
        self._popup_number = 0
        self._look_number = 0
        self._talk_number = 0
        self._ui_list_number = 0
        self._terminal_number = 0
        self._tutorial_number = 0
        self._orientation_number = 0
        self._popup_focus_key: str | None = None
        self._popup_input_key: str | None = None
        self._popup_input_prompt: str | None = None
        self._popup_input_numeric = False
        self._popup_input_controls_fields: tuple[str, str, str, str] = ("", "", "", "")
        self._popup_input_controls = 0
        self._talk_focus_key: str | None = None
        self._ui_focus_key: str | None = None
        self._terminal_focus_key: str | None = None
        self._tutorial_key: str | None = None

    # -- envelope builders (BlazonBridge.cs:611-768) ------------------------

    @staticmethod
    def _lifetime(kind: str, id_: str) -> dict[str, Any]:
        return {"kind": kind, "id": id_}

    def _piece_base(
        self, id_: str, kind: str, lifetime: dict[str, Any], origin: str, hook: str
    ) -> dict[str, Any]:
        return {
            "id": id_,
            "kind": kind,
            "lifetime": lifetime,
            "origin": origin,
            "authority": "game",
            "currency": "current",
            "provenance": {"source": "CavesOfQud", "build": BUILD, "hook": hook},
        }

    def _subject(
        self, subject_id: str, kind: str, name: str, origin: str, hook: str
    ) -> dict[str, Any]:
        subject = self._piece_base(
            subject_id, kind, self._lifetime("game_session", self.run), origin, hook
        )
        subject["value"] = {"type": "text", "text": name}
        return subject

    def _field(
        self,
        instance: str,
        collection: str,
        lifetime_kind: str,
        subject_id: str,
        key: str,
        origin: str,
        hook: str,
        value: dict[str, Any],
    ) -> dict[str, Any]:
        field = self._piece_base(
            f"{instance}/field/{key}",
            "field",
            self._lifetime(lifetime_kind, instance),
            origin,
            hook,
        )
        field["key"] = key
        field["authority_scope"] = "collection"
        field["relationships"] = {"collection": collection, "subject": subject_id}
        field["value"] = value
        return field

    def _text_field(self, instance, collection, lifetime_kind, subject_id, key,
                    origin, hook, text):
        return self._field(
            instance, collection, lifetime_kind, subject_id, key, origin, hook,
            {"type": "text", "text": text, "display": text},
        )

    def _integer_field(self, instance, collection, lifetime_kind, subject_id, key,
                       origin, hook, value):
        return self._field(
            instance, collection, lifetime_kind, subject_id, key, origin, hook,
            {"type": "integer", "integer": value, "display": str(value)},
        )

    def _collection_text_field(self, instance, collection, lifetime_kind,
                               subject_id, key, origin, hook, text):
        """Give overlapping field keys identity within their collection."""
        field = self._text_field(
            instance, collection, lifetime_kind, subject_id, key, origin, hook, text
        )
        field["id"] = f"{collection}/field/{key}"
        return field

    def _collection_integer_field(self, instance, collection, lifetime_kind,
                                  subject_id, key, origin, hook, value):
        field = self._integer_field(
            instance, collection, lifetime_kind, subject_id, key, origin, hook, value
        )
        field["id"] = f"{collection}/field/{key}"
        return field

    def _option_fields(self, instance, collection, lifetime_kind, origin, hook,
                       options, selected_index=None):
        # count first, then - when the surface carries an authoritative
        # initial selection (popups and semantic lists, not talk pages) -
        # selected_index, selected_position and selected_label, then
        # option_0..option_N (BlazonBridge.cs OptionFields).
        fields = [
            self._integer_field(instance, collection, lifetime_kind, GAME, "count",
                                origin, hook, len(options))
        ]
        if selected_index is not None:
            fields.append(
                self._integer_field(instance, collection, lifetime_kind, GAME,
                                    "selected_index", origin, hook, selected_index)
            )
            fields.append(
                self._integer_field(instance, collection, lifetime_kind, GAME,
                                    "selected_position", origin, hook,
                                    selected_index + 1)
            )
            fields.append(
                self._text_field(instance, collection, lifetime_kind, GAME,
                                 "selected_label", origin, hook,
                                 options[selected_index] or "")
            )
        for i, label in enumerate(options):
            fields.append(
                self._text_field(instance, collection, lifetime_kind, GAME,
                                 f"option_{i}", origin, hook, label or "")
            )
        return fields

    def _focus_fields(self, instance, collection, lifetime_kind, origin, hook,
                      label, index):
        return [
            self._text_field(instance, collection, lifetime_kind, GAME, "label",
                             origin, hook, label),
            self._integer_field(instance, collection, lifetime_kind, GAME, "index",
                                origin, hook, index),
        ]

    def _collection_ops(
        self,
        instance: str,
        collection_id: str,
        lifetime_kind: str,
        collection_kind: str,
        subject_id: str,
        subject_kind: str,
        subject_name: str,
        subject_origin: str,
        hook: str,
        fields: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        return [
            {
                "op": "upsert",
                "pieces": [
                    self._subject(subject_id, subject_kind, subject_name,
                                  subject_origin, hook)
                ],
            },
            {
                "op": "replace",
                "collection": {
                    "id": collection_id,
                    "kind": collection_kind,
                    "complete": True,
                    "subject": subject_id,
                    "lifetime": self._lifetime(lifetime_kind, instance),
                },
                "pieces": fields,
            },
        ]

    # -- transport (BlazonBridge.cs:774-858) --------------------------------

    def _end_lifetime(self, lifetime_kind: str, instance_id: str) -> list[dict[str, Any]]:
        self._pending_ends.append(
            [{"op": "end_lifetime",
              "lifetime": self._lifetime(lifetime_kind, instance_id)}]
        )
        return self._flush_pending_ends()

    def _flush_pending_ends(self) -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []
        while self._pending_ends:
            sent.append(self._send_transaction_datagram(self._pending_ends.pop(0), False))
        return sent

    def _send_transaction(self, operations: list[dict[str, Any]],
                          resync: bool = False) -> list[dict[str, Any]]:
        sent = self._flush_pending_ends()
        sent.append(self._send_transaction_datagram(operations, resync))
        return sent

    def _send_transaction_datagram(self, operations: list[dict[str, Any]],
                                   resync: bool) -> dict[str, Any]:
        self._transaction_sequence += 1
        message: dict[str, Any] = {
            "type": "transaction",
            "schema": SCHEMA,
            "source_run": self.run,
            "sequence": self._transaction_sequence,
            "transaction_id": f"{self.run}:transaction:{self._transaction_sequence}",
            "operations": operations,
        }
        if resync:
            message["resync"] = True
        self.datagrams.append(message)
        return message

    # -- surfaces -----------------------------------------------------------

    def add_message(self, body: str) -> None:
        """BlazonMessages.Add: accumulate one stripped line for the current
        player action. Ticker frames do not complete the batch."""
        if body:
            self._message_pending.append(body)

    def drop_pending_message(self, popup_body: str) -> None:
        """BlazonMessages.DropPending: remove a popup's own log line before
        the player-input boundary completes its action batch."""
        if popup_body:
            self._message_pending = [
                line for line in self._message_pending if line != popup_body
            ]

    def complete_message_action(self) -> None:
        """BlazonMessages.CompleteAction: control returned to the player, so
        detach these lines before a fast next action can add more."""
        if self._message_pending:
            self._message_completed.append(list(self._message_pending))
            self._message_pending.clear()

    def flush_messages(self) -> list[dict[str, Any]]:
        """BlazonMessages.Flush: a Unity ticker frame emits every completed
        player action and records each merged body as one F12 ring entry."""
        sent: list[dict[str, Any]] = []
        while self._message_completed:
            body = join_message_batch(self._message_completed.pop(0))
            if not body:
                continue
            self._message_log.append(body)
            if len(self._message_log) > MESSAGE_LOG_CAPACITY:
                self._message_log.pop(0)
            sent.extend(self.emit_message(body))
        return sent

    @property
    def message_log(self) -> tuple[str, ...]:
        """The merged action bodies BlazonLog would expose through F12."""
        return tuple(self._message_log)

    def clear_messages(self) -> None:
        """BlazonMessages.Clear plus the game-owned BlazonLog ring reset."""
        self._message_pending.clear()
        self._message_completed.clear()
        self._message_log.clear()

    def watch_message_game(
        self, game: object | None, *, running: bool
    ) -> list[dict[str, Any]]:
        """BlazonLog.WatchGame: reset on a new game identity, rearm after its
        pre-Embark stopped state becomes running, and finish a later stopped
        game's pending action once without waiting for another input boundary."""
        if game is not self._message_game:
            self._message_game = game
            self._message_terminal_flushed = False
            self.clear_messages()
        if game is None:
            return []
        if running:
            self._message_terminal_flushed = False
            return []
        if self._message_terminal_flushed:
            return []
        self._message_terminal_flushed = True
        self.complete_message_action()
        return self.flush_messages()

    def emit_message_batch(self, lines: list[str]) -> list[dict[str, Any]]:
        """Convenience for one complete player action; callers that model
        ticker frames use add_message and flush_messages around the boundary."""
        for line in lines:
            self.add_message(line)
        self.complete_message_action()
        return self.flush_messages()

    def emit_message(self, body: str) -> list[dict[str, Any]]:
        """BlazonBridge.EmitMessage: one log message instance (a turn's
        batch), displaced by the next."""
        if not body:
            return []
        self._instance_sequence += 1
        inst = f"qud/message/{self._instance_sequence}"
        coll = f"{inst}/state"
        hook = "XRL.Messages.MessageQueue.Add(string)"
        fields = [
            self._text_field(inst, coll, "message_instance", GAME, "body",
                             "MessageQueue.Messages", hook, body)
        ]
        ops = self._collection_ops(inst, coll, "message_instance",
                                   "qud.message.state", GAME, "game",
                                   "Caves of Qud", "XRLCore", hook, fields)
        sent = self._send_transaction(ops)
        self._message_ops = ops
        return sent

    def begin_popup(self, body: str, title: str, options: list[str],
                    selected_index: int = 0,
                    focus_baseline: str | None = None,
                    popup_id: str = "",
                    look: dict[str, str] | None = None) -> list[dict[str, Any]]:
        """BlazonBridge.BeginPopup behind the BlazonPatches.cs gate: only the
        conversation's own ``Conversation:`` window is suppressed. A nested
        popup is emitted while the talk lifetime remains live underneath.

        selected_index is the popup's actual initial selection in the shared
        option index space: the ShowPopup postfix reads
        controller.selectedOption after Reselect runs. Recording the focus
        baseline at emission lets an early highlight move speak before the
        first later poll. focus_baseline covers the optionless paths: a
        popup whose initial focus rests on an input field passes "input:N" so
        the first move to an actionable entry emits.
        """
        sent = self.end_look()
        sent += self.end_cursor()
        if popup_id.startswith("Conversation:"):
            return sent
        sent += self._end_popup_ops()
        self._instance_sequence += 1
        number = self._instance_sequence
        self._popup_number = number
        inst = f"qud/popup/{number}"
        hook = "Qud.UI.PopupMessage.ShowPopup"
        # PickOption-style popups carry the prompt in the title with no
        # message at all, so an empty stripped body falls back to the
        # stripped title rather than opening silent (BlazonBridge.BeginPopup).
        body = body or ""
        if not body and title:
            body = title
        fields = [
            self._text_field(inst, f"{inst}/state", "popup_instance", GAME, "body",
                             "PopupMessage.ShowPopup message", hook, body)
        ]
        if title:
            fields.append(
                self._text_field(inst, f"{inst}/state", "popup_instance", GAME,
                                 "title", "PopupMessage.ShowPopup title", hook, title)
            )
        if look is not None:
            fields = self._look_fields(inst, "popup_instance", GAME, **look)
        ops = self._collection_ops(inst, f"{inst}/state", "popup_instance",
                                   "qud.popup.state" if look is None else "qud.popup.look.state",
                                   GAME, "game", "Caves of Qud",
                                   "Qud.UI.PopupMessage", hook, fields)
        sent += self._send_transaction(ops)
        self._popup_ops = ops
        if options:
            selected_index = max(0, min(len(options) - 1, selected_index))
            option_fields = self._option_fields(
                inst, f"{inst}/options/state", "popup_instance",
                "QudTextMenuController.menuData + bottomContextOptions", hook,
                options, selected_index)
            option_ops = self._collection_ops(
                inst, f"{inst}/options/state", "popup_instance",
                "qud.popup.option.state", GAME, "game", "Caves of Qud",
                "Qud.UI.PopupMessage", hook, option_fields)
            sent += self._send_transaction(option_ops)
            self._popup_option_ops = option_ops
            self._popup_focus_key = f"{selected_index}:{options[selected_index] or ''}"
        else:
            self._popup_focus_key = focus_baseline
        return sent

    def update_popup_focus(self, label: str, index: int) -> list[dict[str, Any]]:
        """BlazonBridge.UpdatePopupFocus: only a change from the baseline
        emits. The baseline is the authoritative selection recorded when the
        popup opened (begin_popup), so an early move before the first poll is
        a change and speaks; the first-poll fallback below covers only a popup
        that opened with neither options nor an input baseline."""
        if not label or self._popup_number == 0:
            return []
        key = f"{index}:{label}"
        if self._popup_focus_key is None:
            self._popup_focus_key = key
            return []
        if key == self._popup_focus_key:
            return []
        inst = f"qud/popup/{self._popup_number}"
        hook = "BlazonTicker.Update selectedOption poll"
        fields = self._focus_fields(inst, f"{inst}/focus/state", "popup_instance",
                                    "QudBaseMenuController.selectedOption", hook,
                                    label, index)
        ops = self._collection_ops(inst, f"{inst}/focus/state", "popup_instance",
                                   "qud.popup.focus.state", GAME, "game",
                                   "Caves of Qud", "Qud.UI.PopupMessage", hook, fields)
        sent = self._send_transaction(ops)
        self._popup_focus_ops = ops
        self._popup_focus_key = key
        return sent

    def begin_popup_input(self, prompt: str, value: str, numeric: bool,
                          controls: tuple[str, str, str, str] = ("", "", "", ""),
                          ) -> list[dict[str, Any]]:
        """BlazonBridge.BeginPopupInput: retain prompt, current value and the
        (submit_label, submit_key, cancel_label, cancel_key) controls for the
        read key, then emit the value-only change collection that speaks on
        open and, once after it, the controls collection when a control has a
        key. All share the current popup lifetime."""
        if self._popup_number == 0 or not prompt:
            return []
        self._popup_input_prompt = prompt
        self._popup_input_numeric = numeric
        fields = tuple((text or "").strip() for text in controls)
        self._popup_input_controls_fields = fields
        self._popup_input_controls = popup_controls_mask(*fields)
        self._popup_input_key = None
        self._popup_input_controls_ops = None
        return self._emit_popup_input(value or "", "Qud.UI.PopupMessage.ShowPopup")

    @staticmethod
    def popup_input_content_type(restrict_chars: str) -> str:
        """PopupMessage.ShowPopup's contentType decision from decompile.

        Empty RestrictChars stays Standard even on AskNumberAsync's keyboard
        path; the separate askingNumber argument is what identifies trade-style
        quantity prompts.
        """
        if restrict_chars in ("0123456789", "0123456789-"):
            return "IntegerNumber"
        return "Standard"

    @staticmethod
    def popup_input_numeric(asking_number: bool, content_type: str) -> bool:
        return asking_number or content_type in ("IntegerNumber", "DecimalNumber")

    def begin_show_popup_input(self, prompt: str, value: str, *,
                               asking_number: bool = False,
                               restrict_chars: str = "",
                               content_type: str | None = None,
                               buttons: list[dict[str, str]] | None = None,
                               bindings: dict[str, str | None] | None = None,
                               ) -> list[dict[str, Any]]:
        """The BlazonPatches.cs ShowPopup postfix: the numeric classifier and
        the controls read from the popup's own buttons."""
        if content_type is None:
            content_type = self.popup_input_content_type(restrict_chars)
        numeric = self.popup_input_numeric(asking_number, content_type)
        controls = read_popup_controls(buttons, bindings or {})
        return self.begin_popup_input(prompt, value, numeric, controls)

    def update_popup_input(self, value: str, *, focused: bool = True) -> list[dict[str, Any]]:
        """BlazonBridge.UpdatePopupInput: the ticker calls this only while the
        exact PopupMessage.inputBox retains controller selection and focus."""
        if self._popup_number == 0 or self._popup_input_prompt is None or not focused:
            return []
        value = value or ""
        if value == self._popup_input_key:
            return []
        return self._emit_popup_input(
            value, "BlazonTicker.Update PopupMessage.inputBox poll"
        )

    def _popup_control_fields(self, inst: str, coll: str, hook: str,
                              controls_if_empty: int | None) -> list[dict[str, Any]]:
        """BlazonBridge.AddPopupControlFields."""
        label_origin = "PopupMessage.ShowPopup buttons QudMenuItem.text"
        key_origin = "ControlManager.getCommandInputDescription(QudMenuItem.hotkey)"
        submit_label, submit_key, cancel_label, cancel_key = (
            self._popup_input_controls_fields
        )
        fields = [
            self._collection_integer_field(
                inst, coll, "popup_instance", GAME, "controls",
                "PopupMessage.ShowPopup buttons", hook, self._popup_input_controls,
            ),
        ]
        if controls_if_empty is not None:
            fields.append(self._collection_integer_field(
                inst, coll, "popup_instance", GAME, "controls_if_empty",
                "PopupMessage.ShowPopup buttons + inputBox.text.Length", hook,
                controls_if_empty,
            ))
        for key, origin, text in (
            ("submit_label", label_origin, submit_label),
            ("submit_key", key_origin, submit_key),
            ("cancel_label", label_origin, cancel_label),
            ("cancel_key", key_origin, cancel_key),
        ):
            fields.append(self._collection_text_field(
                inst, coll, "popup_instance", GAME, key, origin, hook, text or " ",
            ))
        return fields

    def _emit_popup_input(self, value: str, hook: str) -> list[dict[str, Any]]:
        inst = f"qud/popup/{self._popup_number}"
        wire_value = value if value else " "
        empty = 0 if value else 1
        opening = self._popup_input_key is None
        state_coll = f"{inst}/input/state"
        state_fields = [
            self._collection_text_field(
                inst, state_coll, "popup_instance", GAME, "prompt",
                "PopupMessage.ShowPopup message", hook, self._popup_input_prompt,
            ),
            self._collection_text_field(
                inst, state_coll, "popup_instance", GAME, "value",
                "PopupMessage.inputBox.text", hook, wire_value,
            ),
            self._collection_integer_field(
                inst, state_coll, "popup_instance", GAME, "numeric",
                "PopupMessage.ShowPopup askingNumber/inputBox.contentType", hook,
                1 if self._popup_input_numeric else 0,
            ),
            self._collection_integer_field(
                inst, state_coll, "popup_instance", GAME, "empty",
                "PopupMessage.inputBox.text.Length", hook, empty,
            ),
        ]
        state_fields += self._popup_control_fields(
            inst, state_coll, hook,
            self._popup_input_controls if not value else -1,
        )
        state_ops = self._collection_ops(
            inst, state_coll, "popup_instance", "qud.popup.input.state",
            GAME, "game", "Caves of Qud", "Qud.UI.PopupMessage", hook,
            state_fields,
        )
        sent = self._send_transaction(state_ops)
        self._popup_input_ops = state_ops

        change_coll = f"{inst}/input/change/state"
        change_fields = [
            self._collection_text_field(
                inst, change_coll, "popup_instance", GAME, "value",
                "PopupMessage.inputBox.text", hook, wire_value,
            ),
            self._collection_integer_field(
                inst, change_coll, "popup_instance", GAME, "numeric",
                "PopupMessage.ShowPopup askingNumber/inputBox.contentType", hook,
                1 if self._popup_input_numeric else 0,
            ),
            self._collection_integer_field(
                inst, change_coll, "popup_instance", GAME, "empty",
                "PopupMessage.inputBox.text.Length", hook, empty,
            ),
        ]
        change_ops = self._collection_ops(
            inst, change_coll, "popup_instance", "qud.popup.input.change.state",
            GAME, "game", "Caves of Qud", "Qud.UI.PopupMessage", hook,
            change_fields,
        )
        sent += self._send_transaction(change_ops)
        self._popup_input_change_ops = change_ops
        self._popup_input_key = value
        if not opening or self._popup_input_controls == 0:
            return sent
        controls_coll = f"{inst}/input/controls/state"
        controls_ops = self._collection_ops(
            inst, controls_coll, "popup_instance", "qud.popup.input.controls.state",
            GAME, "game", "Caves of Qud", "Qud.UI.PopupMessage", hook,
            self._popup_control_fields(inst, controls_coll, hook, None),
        )
        sent += self._send_transaction(controls_ops)
        self._popup_input_controls_ops = controls_ops
        return sent

    def end_popup(self) -> list[dict[str, Any]]:
        return self._end_popup_ops()

    def _end_popup_ops(self) -> list[dict[str, Any]]:
        if self._popup_number == 0:
            return []
        sent = self._end_lifetime("popup_instance", f"qud/popup/{self._popup_number}")
        self._popup_number = 0
        self._popup_ops = None
        self._popup_option_ops = None
        self._popup_focus_ops = None
        self._popup_input_ops = None
        self._popup_input_change_ops = None
        self._popup_input_controls_ops = None
        self._popup_focus_key = None
        self._popup_input_key = None
        self._popup_input_prompt = None
        self._popup_input_numeric = False
        self._popup_input_controls_fields = ("", "", "", "")
        self._popup_input_controls = 0
        return sent

    # -- campfire ingredient picker (BlazonCooking.cs, bridge half) ---------

    COOKING_HOOK = "XRL.World.Parts.Campfire.CookFromIngredients"
    COOKING_ORIGIN = "Campfire.CookFromIngredients"

    def begin_cooking(self) -> int:
        """BlazonBridge.BeginCooking: a new cooking lifetime; nothing is sent
        until its state is."""
        self._end_cooking_ops()
        self._instance_sequence += 1
        self._cooking_number = self._instance_sequence
        return self._cooking_number

    def update_cooking_state(self, cooking: int, count: int, limit: int,
                             selected_names: str, names: list[str],
                             selected: list[bool]) -> list[dict[str, Any]]:
        """BlazonBridge.UpdateCookingState: the whole selection, restated
        before every PickOption of the loop."""
        if not cooking or cooking != self._cooking_number:
            return []
        inst = f"qud/cooking/{cooking}"
        coll = f"{inst}/state"
        hook = self.COOKING_HOOK
        selection = "Campfire.CookFromIngredients selected rows"
        cap = "Campfire.CookFromIngredients ingredient limit"
        field = self._collection_integer_field
        text = self._collection_text_field
        fields = [
            field(inst, coll, "cooking_instance", GAME, "selected_count",
                  selection, hook, count),
            field(inst, coll, "cooking_instance", GAME, "limit", cap, hook, limit),
            field(inst, coll, "cooking_instance", GAME, "over_limit", cap, hook,
                  1 if count > limit else 0),
            field(inst, coll, "cooking_instance", GAME, "excess", cap, hook,
                  count - limit if count > limit else 0),
            text(inst, coll, "cooking_instance", GAME, "selected_names",
                 selection, hook, selected_names or " "),
            field(inst, coll, "cooking_instance", GAME, "count",
                  "Campfire.CookFromIngredients rows", hook, len(names)),
        ]
        for i, name in enumerate(names):
            fields.append(text(inst, coll, "cooking_instance", GAME, f"option_{i}",
                               "Campfire.CookFromIngredients row name", hook, name))
            fields.append(field(inst, coll, "cooking_instance", GAME, f"checked_{i}",
                                selection, hook,
                                1 if i < len(selected) and selected[i] else 0))
        ops = self._collection_ops(inst, coll, "cooking_instance",
                                   "qud.cooking.state", GAME, "game",
                                   "Caves of Qud", self.COOKING_ORIGIN, hook, fields)
        sent = self._send_transaction(ops)
        self._cooking_ops = ops
        return sent

    def emit_cooking_event(self, cooking: int, serial: int, event: int,
                           subject: str, count: int,
                           limit: int) -> list[dict[str, Any]]:
        """BlazonBridge.EmitCookingEvent: opened, toggled, or Cook refused."""
        if not subject or not cooking or cooking != self._cooking_number:
            return []
        inst = f"qud/cooking/{cooking}"
        coll = f"{inst}/event/state"
        hook = self.COOKING_HOOK
        fields = [
            self._collection_integer_field(inst, coll, "cooking_instance", GAME,
                                           "event", "BlazonCooking staged change",
                                           hook, event),
            self._collection_integer_field(inst, coll, "cooking_instance", GAME,
                                           "serial", "BlazonCooking event sequence",
                                           hook, serial),
            self._collection_text_field(
                inst, coll, "cooking_instance", GAME, "name",
                "Campfire.CookFromIngredients row name or Popup.PickOption Title",
                hook, subject),
        ]
        fields += self._cooking_counts(inst, coll, count, limit)
        ops = self._collection_ops(inst, coll, "cooking_instance",
                                   "qud.cooking.event.state", GAME, "game",
                                   "Caves of Qud", "BlazonCooking", hook, fields)
        sent = self._send_transaction(ops)
        self._cooking_event_ops = ops
        return sent

    def emit_cooking_selection(self, cooking: int, presentation: int, role: int,
                               label: str, quantity: int, index: int, total: int,
                               count: int, limit: int) -> list[dict[str, Any]]:
        """BlazonBridge.EmitCookingSelection: a window's settled selection."""
        if not label or not cooking or cooking != self._cooking_number:
            return []
        inst = f"qud/cooking/{cooking}"
        coll = f"{inst}/selection/state"
        hook = "Qud.UI.PopupMessage.ShowPopup"
        fields = self._cooking_entry_fields(inst, coll, hook, role, label,
                                            quantity, index, count, limit)
        fields.append(self._collection_integer_field(
            inst, coll, "cooking_instance", GAME, "position",
            "QudBaseMenuController.selectedOption", hook, index + 1))
        fields.append(self._collection_integer_field(
            inst, coll, "cooking_instance", GAME, "count",
            "QudTextMenuController.menuData + bottomContextOptions", hook, total))
        fields.append(self._collection_integer_field(
            inst, coll, "cooking_instance", GAME, "presentation",
            "BlazonCooking claimed windows", hook, presentation))
        ops = self._collection_ops(inst, coll, "cooking_instance",
                                   "qud.cooking.selection.state", GAME, "game",
                                   "Caves of Qud", "Qud.UI.PopupMessage", hook, fields)
        sent = self._send_transaction(ops)
        self._cooking_selection_ops = ops
        return sent

    def emit_cooking_focus(self, cooking: int, presentation: int, role: int,
                           label: str, quantity: int, index: int, count: int,
                           limit: int) -> list[dict[str, Any]]:
        """BlazonBridge.EmitCookingFocus: the claimed window's highlight."""
        if not label or not cooking or cooking != self._cooking_number:
            return []
        inst = f"qud/cooking/{cooking}"
        coll = f"{inst}/focus/state"
        hook = "BlazonTicker.Update selectedOption poll"
        fields = self._cooking_entry_fields(inst, coll, hook, role, label,
                                            quantity, index, count, limit)
        fields.append(self._collection_integer_field(
            inst, coll, "cooking_instance", GAME, "presentation",
            "BlazonCooking claimed windows", hook, presentation))
        ops = self._collection_ops(inst, coll, "cooking_instance",
                                   "qud.cooking.focus.state", GAME, "game",
                                   "Caves of Qud", "Qud.UI.PopupMessage", hook, fields)
        sent = self._send_transaction(ops)
        self._cooking_focus_ops = ops
        return sent

    def end_cooking(self, cooking: int) -> list[dict[str, Any]]:
        if not cooking or cooking != self._cooking_number:
            return []
        return self._end_cooking_ops()

    def _end_cooking_ops(self) -> list[dict[str, Any]]:
        if not self._cooking_number:
            return []
        sent = self._end_lifetime("cooking_instance",
                                  f"qud/cooking/{self._cooking_number}")
        self._cooking_number = 0
        self._cooking_ops = None
        self._cooking_event_ops = None
        self._cooking_selection_ops = None
        self._cooking_focus_ops = None
        return sent

    def _cooking_entry_fields(self, inst, coll, hook, role, label, quantity,
                              index, count, limit):
        field = self._collection_integer_field
        fields = [
            field(inst, coll, "cooking_instance", GAME, "role",
                  "BlazonCooking entry role", hook, role),
            self._collection_text_field(
                inst, coll, "cooking_instance", GAME, "label",
                "Campfire.CookFromIngredients row name or QudMenuItem.text", hook, label),
            field(inst, coll, "cooking_instance", GAME, "quantity",
                  "Campfire.CookFromIngredients row count", hook, quantity),
            field(inst, coll, "cooking_instance", GAME, "index",
                  "QudBaseMenuController.selectedOption", hook, index),
        ]
        return fields + self._cooking_counts(inst, coll, count, limit)

    def _cooking_counts(self, inst, coll, count, limit):
        field = self._collection_integer_field
        hook = self.COOKING_HOOK
        return [
            field(inst, coll, "cooking_instance", GAME, "selected_count",
                  "Campfire.CookFromIngredients selected rows", hook, count),
            field(inst, coll, "cooking_instance", GAME, "limit",
                  "Campfire.CookFromIngredients ingredient limit", hook, limit),
            field(inst, coll, "cooking_instance", GAME, "excess",
                  "Campfire.CookFromIngredients ingredient limit", hook,
                  count - limit if count > limit else 0),
        ]

    def _look_fields(self, inst: str, lifetime: str, subject: str,
                     name: str, body: str, health: str = "",
                     attitude: str = "", difficulty: str = "") -> list[dict[str, Any]]:
        hook = "XRL.UI.Look.GenerateTooltipInformation(GameObject)"
        values = [("name", "DisplayName", name), ("health", "WoundLevel", health),
                  ("attitude", "FeelingText", attitude),
                  ("difficulty", "DifficultyText", difficulty),
                  ("body", "LongDescription", body)]
        normalized = {k: strip_markup(v or "").strip() for k, _, v in values}
        fields = [self._text_field(inst, f"{inst}/state", lifetime, subject, k,
                                  f"Look.TooltipInformation.{native}", hook, normalized[k] or " ")
                  for k, native, _ in values]
        mask = sum(bit for bit, k in [(1, "health"), (2, "attitude"), (4, "difficulty")]
                   if normalized[k])
        fields.append(self._integer_field(inst, f"{inst}/state", lifetime, subject,
                                      "summary_mask", "nonempty WoundLevel, FeelingText, DifficultyText",
                                      hook, mask))
        return fields

    def emit_look(self, name: str, body: str, health: str = "",
                  attitude: str = "", difficulty: str = "") -> list[dict[str, Any]]:
        """BlazonBridge.EmitLook: each generation ends the prior look instance.
        Look-mode exit and modal popup/talk begins also end the last one."""
        if not name and not body:
            return []
        sent: list[dict[str, Any]] = []
        if self._look_number != 0:
            sent += self._end_lifetime("look_instance", f"qud/look/{self._look_number}")
            self._look_number = 0
            self._look_ops = None
        self._instance_sequence += 1
        number = self._instance_sequence
        inst = f"qud/look/{number}"
        coll = f"{inst}/state"
        hook = "XRL.UI.Look.GenerateTooltipInformation(GameObject)"
        fields = self._look_fields(inst, "look_instance", POINTER,
                                   name, body, health, attitude, difficulty)
        ops = self._collection_ops(inst, coll, "look_instance", "qud.look.state",
                                   POINTER, "pointer", "pointer", "XRL.UI.Look",
                                   hook, fields)
        sent += self._send_transaction(ops)
        self._look_number = number
        self._look_ops = ops
        return sent

    def begin_talk_page(self, speaker: str, body: str, options: list[str],
                        classic_render: bool = False) -> list[dict[str, Any]]:
        """A talk render retires look/cursor, then ends the previous page.

        Modern inputs are Popup.ShowConversation's final arguments; classic
        inputs are the GetDisplayText(true) values RenderClassic draws.
        """
        sent = self.end_look()
        sent += self.end_cursor()
        sent += self._end_talk_ops()
        self._instance_sequence += 1
        number = self._instance_sequence
        self._talk_number = number
        inst = f"qud/talk/{number}"
        if classic_render:
            hook = "XRL.UI.ConversationUI.RenderClassic"
            speaker_origin = "ConversationUI.GetTitle"
            body_origin = "ConversationUI.CurrentNode.GetDisplayText(true)"
            options_origin = (
                "ConversationUI.CurrentChoices Choice.GetDisplayText(true)"
            )
        else:
            hook = "XRL.UI.Popup.ShowConversation(IRenderable)"
            speaker_origin = "Popup.ShowConversation Title after RenderNodeEvent"
            body_origin = "Popup.ShowConversation Intro after DisplayTextEvent"
            options_origin = "Popup.ShowConversation Options"
        fields = []
        if speaker:
            fields.append(
                self._text_field(inst, f"{inst}/state", "dialogue_instance", GAME,
                                 "speaker", speaker_origin,
                                 hook, speaker)
            )
        fields.append(
            self._text_field(inst, f"{inst}/state", "dialogue_instance", GAME,
                             "body", body_origin,
                             hook, body or "")
        )
        ops = self._collection_ops(inst, f"{inst}/state", "dialogue_instance",
                                   "qud.talk.state", GAME, "game", "Caves of Qud",
                                   "XRL.UI.ConversationUI", hook, fields)
        sent += self._send_transaction(ops)
        self._talk_ops = ops
        if options:
            option_fields = self._option_fields(
                inst, f"{inst}/options/state", "dialogue_instance",
                options_origin, hook, options)
            first_ellipsis = is_ellipsis_label(options[0])
            for key, value in (("first_is_ellipsis", first_ellipsis),
                               ("sole_is_ellipsis", first_ellipsis and len(options) == 1)):
                option_fields.append(self._integer_field(
                    inst, f"{inst}/options/state", "dialogue_instance", GAME,
                    key, options_origin, hook, int(value)))
            option_ops = self._collection_ops(
                inst, f"{inst}/options/state", "dialogue_instance",
                "qud.talk.option.state", GAME, "game", "Caves of Qud",
                "XRL.UI.ConversationUI", hook, option_fields)
            sent += self._send_transaction(option_ops)
            self._talk_option_ops = option_ops
        return sent

    def update_talk_focus(self, label: str, index: int,
                          origin: str = "QudBaseMenuController.selectedOption"
                          ) -> list[dict[str, Any]]:
        """BlazonBridge.UpdateTalkFocus, silent first-poll baseline included.
        A bottom-button highlight arrives here with index -1 (BlazonTicker.cs)."""
        if not label or self._talk_number == 0:
            return []
        key = f"{index}:{label}"
        if self._talk_focus_key is None:
            self._talk_focus_key = key
            return []
        if key == self._talk_focus_key:
            return []
        inst = f"qud/talk/{self._talk_number}"
        hook = "BlazonTicker.Update focus poll"
        fields = self._focus_fields(inst, f"{inst}/focus/state", "dialogue_instance",
                                    origin, hook, label, index)
        fields.append(self._integer_field(
            inst, f"{inst}/focus/state", "dialogue_instance", GAME,
            "label_is_ellipsis", origin, hook, int(is_ellipsis_label(label))))
        ops = self._collection_ops(inst, f"{inst}/focus/state", "dialogue_instance",
                                   "qud.talk.focus.state", GAME, "game",
                                   "Caves of Qud", "XRL.UI.ConversationUI", hook,
                                   fields)
        sent = self._send_transaction(ops)
        self._talk_focus_ops = ops
        self._talk_focus_key = key
        return sent

    def end_talk(self) -> list[dict[str, Any]]:
        return self._end_talk_ops()

    def _end_talk_ops(self) -> list[dict[str, Any]]:
        if self._talk_number == 0:
            return []
        sent = self._end_lifetime("dialogue_instance", f"qud/talk/{self._talk_number}")
        self._talk_number = 0
        self._talk_ops = None
        self._talk_option_ops = None
        self._talk_focus_ops = None
        self._talk_focus_key = None
        return sent

    # -- character-build summary (BlazonBridge.EmitBuildSummary/End) --------

    def emit_build_summary(self, blocks: list[tuple[str, str]]) -> list[dict[str, Any]]:
        """The final builder window's typed SummaryBlockData in its sorted
        order, as one bounded surface separate from its Back/Next list."""
        count, body = compose_build_summary(blocks)
        if count < 1 or not body:
            return []
        sent = self.end_build_summary()
        self._instance_sequence += 1
        number = self._instance_sequence
        self._build_summary_number = number
        inst = f"qud/build-summary/{number}"
        hook = "XRL.CharacterBuilds.Qud.UI.QudBuildSummaryModuleWindow.BeforeShow"
        fields = [
            self._integer_field(
                inst, f"{inst}/state", "build_summary_instance", GAME, "count",
                "QudBuildSummaryModuleWindow.GetSelections count", hook, count,
            ),
            self._text_field(
                inst, f"{inst}/state", "build_summary_instance", GAME, "body",
                "SummaryBlockData Title and Description in SortOrder", hook, body,
            ),
        ]
        ops = self._collection_ops(
            inst, f"{inst}/state", "build_summary_instance",
            "qud.build-summary.state", GAME, "game", "Caves of Qud",
            "XRL.CharacterBuilds.Qud.UI.QudBuildSummaryModuleWindow", hook, fields,
        )
        sent += self._send_transaction(ops)
        self._build_summary_ops = ops
        return sent

    def end_build_summary(self) -> list[dict[str, Any]]:
        """Leaving the build-summary module retires its separate lifetime."""
        if self._build_summary_number == 0:
            return []
        sent = self._end_lifetime(
            "build_summary_instance",
            f"qud/build-summary/{self._build_summary_number}",
        )
        self._build_summary_number = 0
        self._build_summary_ops = None
        return sent

    # -- world creation (BlazonWorldGeneration and BlazonBridge) -----------

    def begin_world_generation(
        self, quote_lines: list[str], step_count: int, *,
        modern_quote: str = "", modern_attribution: str = "",
        modern_visible: bool = False,
    ) -> list[dict[str, Any]]:
        """WorldCreationProgress.Begin: reset the stable progress lifetime
        and select the actually visible quote without emitting until the first
        StepEntry exists. Modern UI wins; Page is the legacy fallback."""
        sent = self.end_world_generation()
        self._world_generation_quote = select_world_generation_quote(
            quote_lines, modern_quote, modern_attribution, modern_visible
        )
        self._world_generation_step_count = step_count
        self._world_generation_step_position = 0
        self._world_generation_step = ""
        self._world_generation_detail = ""
        self._world_generation_progress = 0
        self._world_generation_progress_total = 0
        return sent

    def next_world_step(self, step: str, progress_total: int) -> list[dict[str, Any]]:
        """WorldCreationProgress.NextStep postfix: the newly appended typed
        StepEntry is current, with no detail and zero substep progress."""
        self._world_generation_step_position += 1
        self._world_generation_step = normalize_summary_description(step)
        self._world_generation_detail = ""
        self._world_generation_progress = 0
        self._world_generation_progress_total = progress_total
        return self._update_world_generation(
            "XRL.UI.WorldCreationProgress.NextStep"
        )

    def world_step_progress(self, detail: str) -> list[dict[str, Any]]:
        """WorldCreationProgress.StepProgress postfix. Every call advances
        the typed counter; blank padding is silent, while repeated meaningful
        labels still replace the read state for the automatic map to dedupe."""
        if self._world_generation_step_position < 1:
            return []
        self._world_generation_progress += 1
        self._world_generation_detail = normalize_summary_description(detail)
        if not self._world_generation_detail:
            return []
        return self._update_world_generation(
            "XRL.UI.WorldCreationProgress.StepProgress"
        )

    def _update_world_generation(self, hook: str) -> list[dict[str, Any]]:
        step = self._world_generation_step
        current_detail = self._world_generation_detail
        has_detail = 1 if current_detail else 0
        detail = current_detail or step
        if (
            not step
            or not detail
            or not self._world_generation_quote
            or self._world_generation_step_position < 1
            or self._world_generation_step_count < 1
            or self._world_generation_progress < 0
            or self._world_generation_progress_total < 1
        ):
            return []
        if self._world_generation_number == 0:
            self._instance_sequence += 1
            self._world_generation_number = self._instance_sequence
        inst = f"qud/world-generation/{self._world_generation_number}"
        progress_collection = f"{inst}/progress/state"
        progress_fields = [
            self._text_field(
                inst, progress_collection, "world_generation_instance", GAME,
                "announcement_step", "WorldCreationProgress StepEntry.Text",
                hook, step,
            ),
            self._text_field(
                inst, progress_collection, "world_generation_instance", GAME,
                "announcement_detail",
                "WorldCreationProgress StepEntry.StepText, or Text",
                hook, detail,
            ),
            self._integer_field(
                inst, progress_collection, "world_generation_instance", GAME,
                "announcement_has_detail",
                "whether StepEntry.StepText is meaningful", hook, has_detail,
            ),
        ]
        collection = f"{inst}/state"
        read_fields = [
            self._text_field(inst, collection, "world_generation_instance", GAME,
                             "step", "WorldCreationProgress StepEntry.Text",
                             hook, step),
            self._text_field(inst, collection, "world_generation_instance", GAME,
                             "detail", "WorldCreationProgress StepEntry.StepText, or Text",
                             hook, detail),
            self._integer_field(inst, collection, "world_generation_instance", GAME,
                                "has_detail", "whether StepEntry.StepText is meaningful",
                                hook, has_detail),
            self._integer_field(inst, collection, "world_generation_instance", GAME,
                                "step_position", "WorldCreationProgress.CurrentStep + 1",
                                hook, self._world_generation_step_position),
            self._integer_field(inst, collection, "world_generation_instance", GAME,
                                "step_count", "WorldCreationProgress.MaxSteps",
                                hook, self._world_generation_step_count),
            self._integer_field(inst, collection, "world_generation_instance", GAME,
                                "progress", "WorldCreationProgress StepEntry.CurrentStep",
                                hook, self._world_generation_progress),
            self._integer_field(inst, collection, "world_generation_instance", GAME,
                                "progress_total", "WorldCreationProgress StepEntry.MaxSteps",
                                hook, self._world_generation_progress_total),
            self._text_field(inst, collection, "world_generation_instance", GAME,
                             "quote", "visible WorldGenerationScreen quote and attribution, "
                             "or WorldCreationProgress.Page.Lines",
                             hook, self._world_generation_quote),
        ]
        ops = self._collection_ops(
            inst, progress_collection, "world_generation_instance",
            "qud.world-generation.progress.state", GAME, "game", "Caves of Qud",
            "XRL.UI.WorldCreationProgress", hook, progress_fields,
        )
        read_ops = self._collection_ops(
            inst, collection, "world_generation_instance",
            "qud.world-generation.state", GAME, "game", "Caves of Qud",
            "XRL.UI.WorldCreationProgress", hook, read_fields,
        )
        ops.append(read_ops[1])
        sent = self._send_transaction(ops)
        self._world_generation_ops = ops
        return sent

    def end_world_generation(self) -> list[dict[str, Any]]:
        """Leaving WorldCreationProgress retires its one stable lifetime."""
        if self._world_generation_number == 0:
            return []
        sent = self._end_lifetime(
            "world_generation_instance",
            f"qud/world-generation/{self._world_generation_number}",
        )
        self._world_generation_ops = None
        self._world_generation_number = 0
        self._world_generation_quote = ""
        return sent

    # -- semantic lists (BlazonBridge.BeginUiList/UpdateUiFocus/EndUiList) --

    def begin_ui_list(self, role: str, heading: str, options: list[str],
                      selected_index: int = 0) -> list[dict[str, Any]]:
        """One admitted FrameworkScroller surface became the live list.

        Exactly one list is live at a time (the store keeps a single live
        collection per kind), so beginning a list ends any previous one:
        activating the other main-menu scroller, a PickGameObject rebuild, a
        flattened category tree, or an Embark module/value change is
        end-then-begin. The focus baseline is the emitted authoritative
        selection, recorded here at emission.
        """
        if not options or not heading or not role:
            return []
        sent = self._end_ui_list_ops()
        self._instance_sequence += 1
        number = self._instance_sequence
        self._ui_list_number = number
        inst = f"qud/ui-list/{number}"
        hook = "XRL.UI.Framework.FrameworkScroller.UpdateSelection"
        selected_index = max(0, min(len(options) - 1, selected_index))
        fields = [
            self._text_field(inst, f"{inst}/state", "ui_list_instance", GAME,
                             "role", "BlazonLists surface role", hook, role),
            self._text_field(inst, f"{inst}/state", "ui_list_instance", GAME,
                             "heading", "BlazonLists surface heading", hook,
                             heading),
        ]
        fields += self._option_fields(
            inst, f"{inst}/state", "ui_list_instance",
            "FrameworkScroller.scrollContext.data via typed adapters", hook,
            options, selected_index)
        ops = self._collection_ops(inst, f"{inst}/state", "ui_list_instance",
                                   "qud.ui-list.state", GAME, "game",
                                   "Caves of Qud",
                                   "XRL.UI.Framework.FrameworkScroller", hook,
                                   fields)
        sent += self._send_transaction(ops)
        self._ui_list_ops = ops
        self._ui_focus_key = f"{selected_index}:{options[selected_index] or ''}"
        return sent

    def update_ui_focus(self, label: str, index: int) -> list[dict[str, Any]]:
        """BlazonBridge.UpdateUiFocus: change-only against the baseline the
        list emission recorded."""
        if not label or self._ui_list_number == 0:
            return []
        key = f"{index}:{label}"
        if key == self._ui_focus_key:
            return []
        inst = f"qud/ui-list/{self._ui_list_number}"
        hook = "XRL.UI.Framework.FrameworkScroller.UpdateSelection"
        fields = self._focus_fields(inst, f"{inst}/focus/state",
                                    "ui_list_instance",
                                    "FrameworkScroller.selectedPosition", hook,
                                    label, index)
        ops = self._collection_ops(inst, f"{inst}/focus/state",
                                   "ui_list_instance", "qud.ui-focus.state",
                                   GAME, "game", "Caves of Qud",
                                   "XRL.UI.Framework.FrameworkScroller", hook,
                                   fields)
        sent = self._send_transaction(ops)
        self._ui_focus_ops = ops
        self._ui_focus_key = key
        return sent

    def update_ui_detail(self, index: int, body: str | None) -> list[dict[str, Any]]:
        """BlazonBridge.UpdateUiDetail: the highlighted entry's description
        as the game's description panel shows it. One instance per
        highlighted entry that has one, keyed by list number, index and
        text; an entry without one ends the live instance; the list's end
        ends it too."""
        if self._ui_list_number == 0:
            return []
        if not body:
            return self._end_ui_detail_ops()
        key = f"{self._ui_list_number}:{index}:{body}"
        if key == self._ui_detail_key:
            return []
        sent = self._end_ui_detail_ops()
        self._instance_sequence += 1
        number = self._instance_sequence
        self._ui_detail_number = number
        inst = f"qud/ui-detail/{number}"
        hook = "XRL.UI.Framework.FrameworkScroller.Update"
        fields = [
            self._text_field(inst, f"{inst}/state", "ui_detail_instance", GAME,
                             "body",
                             "FrameworkDataElement.Description via typed adapters",
                             hook, body),
        ]
        ops = self._collection_ops(inst, f"{inst}/state", "ui_detail_instance",
                                   "qud.ui-detail.state", GAME, "game",
                                   "Caves of Qud",
                                   "XRL.UI.Framework.FrameworkScroller", hook,
                                   fields)
        sent += self._send_transaction(ops)
        self._ui_detail_ops = ops
        self._ui_detail_key = key
        return sent

    def end_ui_list(self) -> list[dict[str, Any]]:
        return self._end_ui_list_ops()

    def _end_ui_list_ops(self) -> list[dict[str, Any]]:
        if self._ui_list_number == 0:
            return []
        sent = self._end_ui_detail_ops()
        sent += self._end_quest_ops()
        sent += self._end_lifetime("ui_list_instance",
                                   f"qud/ui-list/{self._ui_list_number}")
        self._ui_list_number = 0
        self._ui_list_ops = None
        self._ui_focus_ops = None
        self._ui_focus_key = None
        return sent

    def _end_ui_detail_ops(self) -> list[dict[str, Any]]:
        if self._ui_detail_number == 0:
            return []
        sent = self._end_lifetime("ui_detail_instance",
                                  f"qud/ui-detail/{self._ui_detail_number}")
        self._ui_detail_number = 0
        self._ui_detail_ops = None
        self._ui_detail_key = None
        return sent

    def update_quest(self, index: int,
                     summary: dict[str, Any] | None) -> list[dict[str, Any]]:
        """BlazonBridge.UpdateQuest: the highlighted Quests-tab row in place
        of a description. One instance per quest row and content; a row
        that is not a quest ends it; the list's end ends it too."""
        if self._ui_list_number == 0:
            return []
        if summary is None:
            return self._end_quest_ops()
        content = "\u0001".join(str(summary[key]) for key in QUEST_KEYS)
        key = f"{self._ui_list_number}:{index}:{content}"
        if key == self._quest_key:
            return []
        sent = self._end_quest_ops()
        self._instance_sequence += 1
        self._quest_number = self._instance_sequence
        inst = f"qud/quest/{self._quest_number}"
        coll = f"{inst}/state"
        hook = "XRL.UI.Framework.FrameworkScroller.Update"
        life = "quest_instance"
        origins = {
            "title": "Quest.DisplayName",
            "giver": "Quest.QuestGiverName as QuestsLine renders it",
            "giver_known": "Quest.QuestGiverName is set",
            "location": "Quest.QuestGiverLocationName as QuestsLine renders it",
            "location_known": "Quest.QuestGiverLocationName is set",
            "expanded": "QuestsLineData.expanded",
            "form": "BlazonQuestText.Compose group shape",
            "objectives": "open QuestStep names and text",
            "objective_count": "open QuestStep count",
            "completed": "finished QuestStep names and text",
            "completed_count": "finished QuestStep count",
            "failed": "failed QuestStep names and text",
            "failed_count": "failed QuestStep count",
        }
        fields = []
        for name in QUEST_KEYS:
            value = summary[name]
            if isinstance(value, str):
                fields.append(self._text_field(inst, coll, life, GAME, name,
                                               origins[name], hook, value))
            else:
                fields.append(self._integer_field(inst, coll, life, GAME, name,
                                                  origins[name], hook, int(value)))
        ops = self._collection_ops(inst, coll, life, "qud.quest.state", GAME,
                                   "game", "Caves of Qud",
                                   "Qud.UI.QuestsStatusScreen", hook, fields)
        sent += self._send_transaction(ops)
        self._quest_ops = ops
        self._quest_key = key
        return sent

    def _end_quest_ops(self) -> list[dict[str, Any]]:
        if self._quest_number == 0:
            return []
        sent = self._end_lifetime("quest_instance",
                                  f"qud/quest/{self._quest_number}")
        self._quest_number = 0
        self._quest_ops = None
        self._quest_key = None
        return sent

    # -- character-sheet point balance (BlazonBridge.EmitSheetPoints) -------

    def emit_sheet_points(self, points: dict[str, Any],
                          restart: bool) -> list[dict[str, Any]]:
        """The shown tab's saved balance: a new lifetime on restart (a new
        presentation or F10), else a replacement of the live one."""
        sent: list[dict[str, Any]] = []
        if (restart or self._sheet_points_number == 0
                or self._sheet_points_skills != points["skills"]):
            sent += self.end_sheet_points()
            self._instance_sequence += 1
            self._sheet_points_number = self._instance_sequence
            self._sheet_points_skills = points["skills"]
        inst = f"qud/sheet-points/{self._sheet_points_number}"
        coll = f"{inst}/state"
        life = "sheet_points_instance"
        if points["skills"]:
            hook = "Qud.UI.SkillsAndPowersStatusScreen.UpdateData"
            fields = [
                self._integer_field(inst, coll, life, GAME, "skill_points",
                                    'GameObject.GetStat("SP").Value', hook,
                                    points["skill_points"]),
            ]
            ops = self._collection_ops(inst, coll, life, "qud.skill-points.state",
                                       GAME, "game", "Caves of Qud",
                                       "Qud.UI.SkillsAndPowersStatusScreen", hook,
                                       fields)
        else:
            hook = "Qud.UI.CharacterStatusScreen.UpdateViewFromData"
            fields = [
                self._integer_field(inst, coll, life, GAME, "attribute_points",
                                    'GameObject.Stat("AP")', hook,
                                    points["attribute_points"]),
                self._integer_field(inst, coll, life, GAME, "mutation_points",
                                    'GameObject.Stat("MP")', hook,
                                    points["mutation_points"]),
                self._text_field(inst, coll, life, GAME, "mutation_term",
                                 "CharacterStatusScreen.mutationTermCapital", hook,
                                 points["mutation_term"] or " "),
                self._integer_field(inst, coll, life, GAME, "mutation_points_shown",
                                    "CharacterStatusScreen.mutationsPanelCanvas.enabled",
                                    hook, 1 if points["mutation_points_shown"] else 0),
            ]
            ops = self._collection_ops(inst, coll, life,
                                       "qud.attribute-points.state", GAME, "game",
                                       "Caves of Qud", "Qud.UI.CharacterStatusScreen",
                                       hook, fields)
        sent += self._send_transaction(ops)
        self._sheet_points_ops = ops
        return sent

    def end_sheet_points(self) -> list[dict[str, Any]]:
        if self._sheet_points_number == 0:
            return []
        sent = self._end_lifetime("sheet_points_instance",
                                  f"qud/sheet-points/{self._sheet_points_number}")
        self._sheet_points_number = 0
        self._sheet_points_ops = None
        return sent

    # -- cybernetics/generic terminal (BlazonBridge.BeginTerminal/...) ------

    def begin_terminal(self, body: str, options: list[str],
                       selected_index: int = 0,
                       footer: str = "") -> list[dict[str, Any]]:
        """CyberneticsTerminalScreen showed a terminal page. The first visual
        row is RenderedTextForModernUI; options begin at visual row 1, so the
        bridge receives the already translated option index. A content change
        (TerminalScreen transition, option mutation, footer update) is a new
        lifetime; selection-only movement emits terminal focus."""
        if not body:
            return []
        sent = self.end_look()
        sent += self.end_cursor()
        sent += self._end_terminal_ops()
        self._instance_sequence += 1
        number = self._instance_sequence
        self._terminal_number = number
        inst = f"qud/terminal/{number}"
        hook = "Qud.UI.CyberneticsTerminalScreen.Show"
        fields = [
            self._text_field(inst, f"{inst}/state", "terminal_instance", GAME,
                             "body", "TerminalScreen.RenderedTextForModernUI",
                             hook, body),
        ]
        ops = self._collection_ops(inst, f"{inst}/state", "terminal_instance",
                                   "qud.terminal.state", GAME, "game",
                                   "Caves of Qud",
                                   "Qud.UI.CyberneticsTerminalScreen", hook,
                                   fields)
        sent += self._send_transaction(ops)
        self._terminal_ops = ops
        if options:
            selected_index = max(0, min(len(options) - 1, selected_index))
            option_fields = self._option_fields(
                inst, f"{inst}/options/state", "terminal_instance",
                "CyberneticsTerminalScreen.GetMenuItems options", hook,
                options, selected_index)
            option_ops = self._collection_ops(
                inst, f"{inst}/options/state", "terminal_instance",
                "qud.terminal.option.state", GAME, "game", "Caves of Qud",
                "Qud.UI.CyberneticsTerminalScreen", hook, option_fields)
            sent += self._send_transaction(option_ops)
            self._terminal_option_ops = option_ops
            self._terminal_focus_key = (
                f"{selected_index}:{options[selected_index] or ''}"
            )
        else:
            self._terminal_focus_key = None
        if footer:
            footer_fields = [
                self._collection_text_field(
                    inst, f"{inst}/footer/state", "terminal_instance", GAME,
                    "body", "CyberneticsTerminalScreen.FooterText", hook, footer
                )
            ]
            footer_ops = self._collection_ops(
                inst, f"{inst}/footer/state", "terminal_instance",
                "qud.terminal.footer.state", GAME, "game", "Caves of Qud",
                "Qud.UI.CyberneticsTerminalScreen", hook, footer_fields)
            sent += self._send_transaction(footer_ops)
            self._terminal_footer_ops = footer_ops
        return sent

    def update_terminal_focus(self, label: str, index: int) -> list[dict[str, Any]]:
        """BlazonBridge.UpdateTerminalFocus: change-only against the row
        selected when the terminal lifetime began. Index -1 is the rendered
        terminal body; nonnegative indices are actionable options."""
        if not label or self._terminal_number == 0:
            return []
        key = f"{index}:{label}"
        if self._terminal_focus_key is None:
            self._terminal_focus_key = key
            return []
        if key == self._terminal_focus_key:
            return []
        inst = f"qud/terminal/{self._terminal_number}"
        hook = "BlazonTicker.Update terminal selection poll"
        fields = self._focus_fields(
            inst, f"{inst}/focus/state", "terminal_instance",
            "CyberneticsTerminalScreen.displayScroller.selectedPosition",
            hook, label, index)
        ops = self._collection_ops(
            inst, f"{inst}/focus/state", "terminal_instance",
            "qud.terminal.focus.state", GAME, "game", "Caves of Qud",
            "Qud.UI.CyberneticsTerminalScreen", hook, fields)
        sent = self._send_transaction(ops)
        self._terminal_focus_ops = ops
        self._terminal_focus_key = key
        return sent

    def observe_terminal_row(self, body: str, options: list[str],
                             selected_row: int) -> list[dict[str, Any]]:
        """BlazonTerminals.Observe: translate the visual scroller row without
        folding its body row into option 0."""
        selected = selected_row - 1
        if selected == -1:
            return self.update_terminal_focus(body, -1)
        if 0 <= selected < len(options):
            return self.update_terminal_focus(options[selected], selected)
        return []

    def end_terminal(self) -> list[dict[str, Any]]:
        return self._end_terminal_ops()

    def _end_terminal_ops(self) -> list[dict[str, Any]]:
        if self._terminal_number == 0:
            return []
        sent = self._end_lifetime("terminal_instance",
                                  f"qud/terminal/{self._terminal_number}")
        self._terminal_number = 0
        self._terminal_ops = None
        self._terminal_option_ops = None
        self._terminal_focus_ops = None
        self._terminal_footer_ops = None
        self._terminal_focus_key = None
        return sent

    # -- character-sheet tab (BlazonBridge.EmitTab/EndTab) ----------------

    def emit_tab(self, label: str, index: int,
                 count: int) -> list[dict[str, Any]]:
        """The character sheet opened or changed tabs. The tab has its own
        collection so it remains live beside the active tab's semantic list;
        index is the 1-based position the Voice speaks."""
        if not label or count < 1 or index < 1 or index > count:
            return []
        sent = self.end_tab()
        self._instance_sequence += 1
        self._tab_number = self._instance_sequence
        inst = f"qud/tab/{self._tab_number}"
        coll = f"{inst}/state"
        hook = "BlazonTicker.Update BlazonTabs.Sweep"
        fields = [
            self._text_field(inst, coll, "tab_instance", GAME, "label",
                             "IStatusScreen.GetTabString", hook, label),
            self._integer_field(
                inst, coll, "tab_instance", GAME, "index",
                "StatusScreensScreen selected tab position", hook, index),
            self._integer_field(
                inst, coll, "tab_instance", GAME, "count",
                "StatusScreensScreen non-null tab count", hook, count),
        ]
        ops = self._collection_ops(
            inst, coll, "tab_instance", "qud.tab.state", GAME, "game",
            "Caves of Qud", "Qud.UI.StatusScreensScreen", hook, fields)
        sent += self._send_transaction(ops)
        self._tab_ops = ops
        return sent

    def end_tab(self) -> list[dict[str, Any]]:
        if not self._tab_number:
            return []
        sent = self._end_lifetime(
            "tab_instance", f"qud/tab/{self._tab_number}")
        self._tab_number = 0
        self._tab_ops = None
        return sent

    # -- tutorial (BlazonBridge.EmitTutorial/EndTutorial) -------------------

    def emit_tutorial(self, instruction: str, target_kind: str,
                      target: str = "", pointer: int = 0) -> list[dict[str, Any]]:
        """One coach-mark instruction. The repaint loop calls this every
        frame; an unchanged normalized instruction plus target identity is
        the same instance and emits nothing. A changed one retires the old
        instance and begins a new one. pointer=1 is a highlight with no
        message on a popup menu item: the instruction is that item's label
        (BlazonTutorial.ObserveLeaf)."""
        if not instruction or not target_kind:
            return []
        key = f"{instruction}|{target_kind}|{target or ''}|{pointer}"
        if key == self._tutorial_key:
            return []
        sent = self._end_tutorial_ops()
        return sent + self._emit_tutorial_ops(instruction, target_kind, target,
                                              pointer, key)

    def reassert_tutorial(self) -> list[dict[str, Any]]:
        """BlazonBridge.ReassertTutorial: the tutorial refused a popup
        command while pointing at the one it wants - the live coach mark
        speaks again as a new instance."""
        if self._tutorial_number == 0 or self._tutorial_last is None:
            return []
        instruction, target_kind, target, pointer, key = self._tutorial_last
        sent = self._end_tutorial_ops()
        return sent + self._emit_tutorial_ops(instruction, target_kind, target,
                                              pointer, key)

    def _emit_tutorial_ops(self, instruction, target_kind, target, pointer,
                           key) -> list[dict[str, Any]]:
        self._instance_sequence += 1
        number = self._instance_sequence
        self._tutorial_number = number
        inst = f"qud/tutorial/{number}"
        hook = "XRL.UI.TutorialManager highlight postfixes"
        fields = [
            self._text_field(inst, f"{inst}/state", "tutorial_instance", GAME,
                             "instruction",
                             "TutorialManager highlight text via hotkeyReplace",
                             hook, instruction),
            self._text_field(inst, f"{inst}/state", "tutorial_instance", GAME,
                             "target_kind", "BlazonTutorial target kind", hook,
                             target_kind),
            self._integer_field(inst, f"{inst}/state", "tutorial_instance", GAME,
                                "pointer",
                                "BlazonTutorial: a highlight with no message on a popup item",
                                hook, pointer),
        ]
        if target:
            fields.append(
                self._text_field(inst, f"{inst}/state", "tutorial_instance",
                                 GAME, "target", "BlazonTutorial target identity",
                                 hook, target)
            )
        ops = self._collection_ops(inst, f"{inst}/state", "tutorial_instance",
                                   "qud.tutorial.state", GAME, "game",
                                   "Caves of Qud", "TutorialManager", hook,
                                   fields)
        sent = self._send_transaction(ops)
        self._tutorial_ops = ops
        self._tutorial_key = key
        self._tutorial_last = (instruction, target_kind, target, pointer, key)
        return sent

    def end_tutorial(self) -> list[dict[str, Any]]:
        """ClearHighlight (Highlight(null, null, null)) or EndTutorial."""
        return self._end_tutorial_ops()

    def _end_tutorial_ops(self) -> list[dict[str, Any]]:
        if self._tutorial_number == 0:
            return []
        sent = self._end_lifetime("tutorial_instance",
                                  f"qud/tutorial/{self._tutorial_number}")
        self._tutorial_number = 0
        self._tutorial_ops = None
        self._tutorial_key = None
        return sent

    # -- orientation (BlazonBridge.EmitOrientation/ResetOrientation) --------

    def emit_orientation(self, ring: int, body: str) -> list[dict[str, Any]]:
        """One explicit F7 ring scan; each press is a new instance and ends
        the previous one, so every press speaks."""
        if not body or ring < 1:
            return []
        sent = self._end_orientation_ops()
        self._instance_sequence += 1
        number = self._instance_sequence
        self._orientation_number = number
        inst = f"qud/orient/{number}"
        hook = "BlazonTicker.Update Blazon_Orient poll"
        fields = [
            self._integer_field(inst, f"{inst}/state", "orientation_instance",
                                GAME, "ring", "BlazonOrientation ring", hook,
                                ring),
            self._text_field(inst, f"{inst}/state", "orientation_instance",
                             GAME, "body", "BlazonOrientation composed scan",
                             hook, body),
        ]
        ops = self._collection_ops(inst, f"{inst}/state", "orientation_instance",
                                   "qud.orientation.state", GAME, "game",
                                   "Caves of Qud", "BlazonOrientation", hook,
                                   fields)
        sent += self._send_transaction(ops)
        self._orientation_ops = ops
        return sent

    def reset_orientation(self) -> list[dict[str, Any]]:
        """Successful movement: retire the live scan silently. Nothing new is
        emitted and nothing speaks - the next F7 starts again at ring 1."""
        return self._end_orientation_ops()

    def _end_orientation_ops(self) -> list[dict[str, Any]]:
        if self._orientation_number == 0:
            return []
        sent = self._end_lifetime("orientation_instance",
                                  f"qud/orient/{self._orientation_number}")
        self._orientation_number = 0
        self._orientation_ops = None
        return sent

    # -- underfoot (BlazonBridge.EmitHere) ----------------------------------

    def emit_here(self, names: list[str]) -> list[dict[str, Any]]:
        """A successful step: the notable objects on the new square, by the
        game's pass-by rule. One instance per step; an empty square ends the
        live instance and emits nothing."""
        sent = self._end_here_ops()
        body = compose_here_body(names)
        if not body:
            return sent
        self._instance_sequence += 1
        number = self._instance_sequence
        self._here_number = number
        inst = f"qud/here/{number}"
        hook = "BlazonTicker.Update movement watch"
        fields = [
            self._integer_field(inst, f"{inst}/state", "here_instance", GAME,
                                "count",
                                "BlazonOrientation notable objects on the player's cell",
                                hook, len(names)),
            self._text_field(inst, f"{inst}/state", "here_instance", GAME,
                             "body", "BlazonOrientation composed names", hook,
                             body),
        ]
        ops = self._collection_ops(inst, f"{inst}/state", "here_instance",
                                   "qud.here.state", GAME, "game",
                                   "Caves of Qud", "BlazonOrientation", hook,
                                   fields)
        sent += self._send_transaction(ops)
        self._here_ops = ops
        return sent

    def _end_here_ops(self) -> list[dict[str, Any]]:
        if self._here_number == 0:
            return []
        sent = self._end_lifetime("here_instance", f"qud/here/{self._here_number}")
        self._here_number = 0
        self._here_ops = None
        return sent

    # -- on-demand readouts (BlazonBridge.EmitVitals/EmitHints) -------------

    def emit_vitals(self, body: str) -> list[dict[str, Any]]:
        """F10: the top bar's vitals as one composed body; each press is a
        new instance replacing the last."""
        return self._emit_readout("vitals", "qud.vitals.state",
                                  "BlazonStatus.ComposeVitals", body)

    def emit_hints(self, body: str) -> list[dict[str, Any]]:
        """F11: the screen's hint legend, or the ability hotbar on the map."""
        return self._emit_readout("hints", "qud.hints.state",
                                  "BlazonStatus.ComposeLegend", body)

    def emit_log(self, position: int, count: int, body: str) -> list[dict[str, Any]]:
        """BlazonBridge.EmitLog: the log review landed on a batch (1 is the
        latest); one instance per landing, replacing the last."""
        if not body or position < 1 or count < 0:
            return []
        sent = self.end_log()
        self._instance_sequence += 1
        inst = f"qud/log/{self._instance_sequence}"
        coll = f"{inst}/state"
        hook = "BlazonTicker.Update BlazonLog.Sweep"
        fields = [
            self._integer_field(inst, coll, "log_instance", GAME, "position",
                                "BlazonLog position, 1 = latest", hook, position),
            self._integer_field(inst, coll, "log_instance", GAME, "count",
                                "BlazonLog ring count", hook, count),
            self._text_field(inst, coll, "log_instance", GAME, "body",
                             "BlazonLog recorded batch", hook, body),
        ]
        ops = self._collection_ops(inst, coll, "log_instance", "qud.log.state",
                                   GAME, "game", "Caves of Qud", "BlazonLog",
                                   hook, fields)
        sent += self._send_transaction(ops)
        self._log_number = self._instance_sequence
        self._log_ops = ops
        return sent

    def end_log(self) -> list[dict[str, Any]]:
        """BlazonBridge.EndLog: leaving review ends the landing."""
        if not self._log_number:
            return []
        sent = self._end_lifetime("log_instance", f"qud/log/{self._log_number}")
        self._log_number = 0
        self._log_ops = None
        return sent

    def emit_condition(self, body: str) -> list[dict[str, Any]]:
        """BlazonBridge.EmitCondition: one change in the player's
        conditions, replacing the last."""
        return self._emit_readout("condition", "qud.condition.state",
                                  "BlazonConditions.ComposeChanges", body,
                                  hook="BlazonTicker.Update BlazonConditions.Check",
                                  origin="BlazonConditions", end_previous=False)

    def emit_coating(self, body: str) -> list[dict[str, Any]]:
        """BlazonBridge.EmitCoating: the player's liquid coatings, entire,
        replacing the last."""
        return self._emit_readout("coating", "qud.coating.state",
                                  "BlazonConditions.ComposeCoating", body,
                                  hook="BlazonTicker.Update BlazonConditions.Check",
                                  origin="BlazonConditions", end_previous=False)

    def _emit_readout(self, name: str, kind: str, basis: str,
                      body: str,
                      hook: str = "BlazonTicker.PollCommands",
                      origin: str = "BlazonStatus",
                      end_previous: bool = True) -> list[dict[str, Any]]:
        if not body:
            return []
        number_attr = f"_{name}_number"
        ops_attr = f"_{name}_ops"
        lifetime_kind = f"{name}_instance"
        sent: list[dict[str, Any]] = []
        previous = getattr(self, number_attr)
        if previous and end_previous:
            sent += self._end_lifetime(lifetime_kind, f"qud/{name}/{previous}")
            setattr(self, number_attr, 0)
            setattr(self, ops_attr, None)
        self._instance_sequence += 1
        number = self._instance_sequence
        setattr(self, number_attr, number)
        inst = f"qud/{name}/{number}"
        fields = [
            self._text_field(inst, f"{inst}/state", lifetime_kind, GAME, "body",
                             basis, hook, body),
        ]
        ops = self._collection_ops(inst, f"{inst}/state", lifetime_kind, kind,
                                   GAME, "game", "Caves of Qud", origin,
                                   hook, fields)
        sent += self._send_transaction(ops)
        setattr(self, ops_attr, ops)
        return sent

    # -- book pages (BlazonBridge.EmitBook/EndBook) --------------------------

    def emit_book(self, title: str, page: int, pages: int,
                  body: str) -> list[dict[str, Any]]:
        """The book reader laid out a page: title, 1-based page, page count
        and the page's normalized text. One instance per page shown; the
        next page or the view's end retires it."""
        if not title or not body or page < 1 or pages < 1:
            # Guard before ending, as BlazonBridge.EmitBook does.
            return []
        sent = self._end_book_ops()
        self._instance_sequence += 1
        number = self._instance_sequence
        self._book_number = number
        inst = f"qud/book/{number}"
        hook = "Qud.UI.BookScreen.UpdateViewFromData"
        fields = [
            self._text_field(inst, f"{inst}/state", "book_instance", GAME,
                             "title", "MarkovBook.Title / BookInfo.Title", hook,
                             title),
            self._integer_field(inst, f"{inst}/state", "book_instance", GAME,
                                "page", "BookScreen.CurrentPage + 1", hook, page),
            self._integer_field(inst, f"{inst}/state", "book_instance", GAME,
                                "pages", "Pages.Count", hook, pages),
            self._text_field(inst, f"{inst}/state", "book_instance", GAME,
                             "body", "BookPage.Lines, markup stripped", hook,
                             body),
        ]
        ops = self._collection_ops(inst, f"{inst}/state", "book_instance",
                                   "qud.book.state", GAME, "game",
                                   "Caves of Qud", "Qud.UI.BookScreen", hook,
                                   fields)
        sent += self._send_transaction(ops)
        self._book_ops = ops
        return sent

    def end_book(self) -> list[dict[str, Any]]:
        """The Book view closed."""
        return self._end_book_ops()

    def _end_book_ops(self) -> list[dict[str, Any]]:
        if self._book_number == 0:
            return []
        sent = self._end_lifetime("book_instance", f"qud/book/{self._book_number}")
        self._book_number = 0
        self._book_ops = None
        return sent

    # -- look cursor (BlazonBridge.EmitCursor/EndCursor/EndLook) ------------

    def emit_cursor(self, name: str, bearing: str) -> list[dict[str, Any]]:
        """The look cursor landed on a cell in look mode: one instance per
        cell, the previous one ended."""
        if not name or not bearing:
            return []
        sent = self._end_cursor_ops()
        self._instance_sequence += 1
        number = self._instance_sequence
        self._cursor_number = number
        inst = f"qud/cursor/{number}"
        hook = "XRL.UI.Look.GenerateTooltipInformation(GameObject) in the Looker view"
        fields = [
            self._text_field(inst, f"{inst}/state", "cursor_instance", POINTER,
                             "name", "Look.TooltipInformation.DisplayName, or clear",
                             hook, name),
            self._text_field(inst, f"{inst}/state", "cursor_instance", POINTER,
                             "bearing",
                             "BlazonOrientation.ComposeBearing from the player's cell",
                             hook, bearing),
        ]
        ops = self._collection_ops(inst, f"{inst}/state", "cursor_instance",
                                   "qud.cursor.state", POINTER, "pointer",
                                   "pointer", "XRL.UI.Look", hook, fields)
        sent += self._send_transaction(ops)
        self._cursor_ops = ops
        return sent

    def end_cursor(self) -> list[dict[str, Any]]:
        """End the cursor instance. BlazonCursor.Sweep calls EndLook
        separately. Mirroring those calls separately exposes a missing
        EndLook in the C# when comparing fixture traffic."""
        return self._end_cursor_ops()

    def end_look(self) -> list[dict[str, Any]]:
        if self._look_number == 0:
            return []
        sent = self._end_lifetime("look_instance", f"qud/look/{self._look_number}")
        self._look_number = 0
        self._look_ops = None
        return sent

    def _end_cursor_ops(self) -> list[dict[str, Any]]:
        if self._cursor_number == 0:
            return []
        sent = self._end_lifetime("cursor_instance", f"qud/cursor/{self._cursor_number}")
        self._cursor_number = 0
        self._cursor_ops = None
        return sent

    # -- heartbeat and input ------------------------------------------------

    def heartbeat(self, screen: str, uptime_seconds: int = 12,
                  frame: int = 720) -> list[dict[str, Any]]:
        message = {
            "type": "heartbeat",
            "source_run": self.run,
            "uptime_seconds": uptime_seconds,
            "frame": frame,
            "screen": screen or "",
            "transactions_sent": self._transaction_sequence,
            "raw_draws_sent": 0,
            "inputs_sent": self._input_sequence,
        }
        self.datagrams.append(message)
        return [message]

    def send_input(self, action: str) -> list[dict[str, Any]]:
        """BlazonBridge.SendInput: a resync restating every live surface, in
        the fixed look, popup, popup input, popup input change, popup input
        controls, options, focus, cooking state, cooking event, cooking
        selection, cooking focus, message, talk, ui list, ui focus, ui detail,
        quest, build summary, world generation, terminal state, terminal
        options, terminal focus, terminal footer, tutorial, orientation,
        here, cursor, book, vitals, hints, condition, coating, log, tab, sheet
        points order, precedes the input datagram; with nothing live no
        resync is sent at all."""
        sent: list[dict[str, Any]] = []
        operations: list[dict[str, Any]] = []
        for ops in (self._look_ops, self._popup_ops, self._popup_input_ops,
                    self._popup_input_change_ops,
                    self._popup_input_controls_ops, self._popup_option_ops,
                    self._popup_focus_ops, self._cooking_ops,
                    self._cooking_event_ops, self._cooking_selection_ops,
                    self._cooking_focus_ops, self._message_ops, self._talk_ops,
                    self._talk_option_ops, self._talk_focus_ops,
                    self._ui_list_ops, self._ui_focus_ops, self._ui_detail_ops,
                    self._quest_ops, self._build_summary_ops,
                    self._world_generation_ops,
                    self._terminal_ops, self._terminal_option_ops,
                    self._terminal_focus_ops, self._terminal_footer_ops,
                    self._tutorial_ops, self._orientation_ops, self._here_ops,
                    self._cursor_ops, self._book_ops, self._vitals_ops,
                    self._hints_ops, self._condition_ops, self._coating_ops,
                    self._log_ops, self._tab_ops, self._sheet_points_ops):
            if ops:
                operations.extend(ops)
        if operations:
            sent += self._send_transaction(operations, resync=True)
        else:
            sent += self._flush_pending_ends()
        self._input_sequence += 1
        message = {
            "type": "input",
            "action": action,
            "source_run": self.run,
            "input_id": f"{self.run}:input:{self._input_sequence}",
        }
        self.datagrams.append(message)
        sent.append(message)
        return sent


# ---------------------------------------------------------------------------
# The campfire ingredient picker (BlazonCooking.cs, state half). The game's
# Campfire.CookFromIngredients owns the selection; the transpiled hooks stage
# its locals before each PickOption and report the result after it.
# ---------------------------------------------------------------------------

COOKING_EVENT_OPENED = 0
COOKING_EVENT_SELECTED = 1
COOKING_EVENT_SELECTED_OVER_LIMIT = 2
COOKING_EVENT_DESELECTED = 3
COOKING_EVENT_DESELECTED_OVER_LIMIT = 4
COOKING_EVENT_COOK_REFUSED = 5

COOKING_ROLE_INGREDIENT = 0
COOKING_ROLE_SELECTED_INGREDIENT = 1
COOKING_ROLE_COOK = 2
COOKING_ROLE_COOK_OVER_LIMIT = 3
COOKING_ROLE_BUTTON = 4

_NO_CHOICE = None


def cooking_row_name(name: str) -> str:
    """BlazonCooking.RowName."""
    return strip_markup(name or "").strip()


def join_selected(names: list[str], selected: list[bool]) -> str:
    """BlazonCooking.JoinSelected."""
    return ", ".join(name for name, chosen in zip(names, selected) if chosen)


class CookingPicker:
    """BlazonCooking, method for method. One instance stands for the mod's
    static state; every method takes the BridgeMirror it emits through and
    returns what that call sent."""

    def __init__(self) -> None:
        self.picker: object | None = None
        self.refused = False
        self._reset()

    def _reset(self) -> None:
        self.surface = 0
        self.names: list[str] = []
        self.quantities: list[int] = []
        self.selected: list[bool] = []
        self.limit = 0
        self.selected_count = 0
        self.title = ""
        self.serial = 0
        self.opened = False
        self.presentations = 0
        self.staged = False
        self.expected_title: str | None = None
        self.expected_menu: list[str] | None = None
        self.activated = _NO_CHOICE
        self.expected = _NO_CHOICE
        self.window: object | None = None
        self.labels: list[str] = []
        self.focus_key: str | None = None

    def stage(self, mirror: BridgeMirror, identity: object, selected: list[bool],
              limit: int, names: list[str],
              quantities: list[int]) -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []
        if identity is not self.picker:
            sent += self._end(mirror)
            self.picker = identity
            self.refused = False
        if self.refused:
            return sent
        rows = len(selected)
        if len(names) != rows or len(quantities) != rows or not all(names):
            sent += self._refuse(mirror)
            return sent
        previous: list[bool] | None = self.selected
        if self.surface == 0:
            self.surface = mirror.begin_cooking()
            previous = None
        self.names = list(names)
        self.quantities = list(quantities)
        self.selected = list(selected)
        self.limit = limit
        self.selected_count = sum(1 for chosen in selected if chosen)
        sent += mirror.update_cooking_state(
            self.surface, self.selected_count, limit,
            join_selected(self.names, self.selected), self.names, self.selected)
        if previous is not None:
            change = self._change(previous)
            if change is not None:
                self.serial += 1
                sent += mirror.emit_cooking_event(
                    self.surface, self.serial, change[0], change[1],
                    self.selected_count, limit)
        self.expected = self.activated
        self.activated = _NO_CHOICE
        self.expected_title = None
        self.expected_menu = None
        self.staged = True
        return sent

    def expect_popup(self, title: str, options: list[str] | None) -> None:
        """The staged native PickOption's prefix; strings identify the popup."""
        if (not self.staged or self.refused or not self.surface
                or self.expected_menu is not None or options is None):
            return
        self.expected_title = strip_markup(title or "")
        self.expected_menu = [strip_label(option or "") for option in options]

    def _change(self, previous: list[bool]) -> tuple[int, str] | None:
        if self.activated is _NO_CHOICE or len(previous) != len(self.selected):
            return None
        differing = [i for i, (before, now) in enumerate(zip(previous, self.selected))
                     if before != now]
        over = self.selected_count > self.limit
        if self.activated > 0 and differing == [self.activated - 1]:
            row = differing[0]
            if self.selected[row]:
                event = (COOKING_EVENT_SELECTED_OVER_LIMIT if over
                         else COOKING_EVENT_SELECTED)
            else:
                event = (COOKING_EVENT_DESELECTED_OVER_LIMIT if over
                         else COOKING_EVENT_DESELECTED)
            return event, self.names[row]
        if self.activated == 0 and not differing and over and self.title:
            return COOKING_EVENT_COOK_REFUSED, self.title
        return None

    def claim(self, mirror: BridgeMirror, popup: object, title: str,
              menu_count: int, entries: list[str],
              selected_index: int) -> tuple[bool, list[dict[str, Any]]]:
        """The popup observer's gate: (claimed, sent). title is the window's
        stripped title."""
        if not self.staged:
            return (popup is self.window and self.surface != 0), []
        if self.refused or self.surface == 0:
            return False, []
        if (self.expected_menu is None or title != self.expected_title
                or menu_count != len(self.names) + 1
                or menu_count != len(self.expected_menu) or len(entries) < menu_count
                or entries[:menu_count] != self.expected_menu):
            return False, self._refuse(mirror)
        self.staged = False
        self.window = popup
        self.labels = list(entries)
        if title:
            self.title = title
        sent: list[dict[str, Any]] = []
        if not self.opened and self.title:
            self.opened = True
            self.serial += 1
            sent += mirror.emit_cooking_event(self.surface, self.serial,
                                              COOKING_EVENT_OPENED, self.title,
                                              self.selected_count, self.limit)
        entry = self._entry(selected_index)
        if entry is None:
            self.focus_key = None
            return True, sent
        role, label, quantity = entry
        self.focus_key = self._focus_key(selected_index, role, label, quantity)
        first = self.presentations == 0
        self.presentations += 1
        if not first and selected_index == self.expected:
            return True, sent
        return True, sent + mirror.emit_cooking_selection(
            self.surface, self.presentations, role, label, quantity,
            selected_index, len(self.labels), self.selected_count, self.limit)

    def poll(self, mirror: BridgeMirror, popup: object,
             index: int) -> list[dict[str, Any]]:
        if self.surface == 0 or popup is not self.window:
            return []
        entry = self._entry(index)
        if entry is None:
            return []
        role, label, quantity = entry
        key = self._focus_key(index, role, label, quantity)
        if key == self.focus_key:
            return []
        sent = mirror.emit_cooking_focus(self.surface, self.presentations, role,
                                         label, quantity, index,
                                         self.selected_count, self.limit)
        if sent:
            self.focus_key = key
        return sent

    def hidden(self, popup: object) -> None:
        if popup is not None and popup is self.window:
            self.window = None
            self.focus_key = None

    def picked(self, mirror: BridgeMirror, choice: int) -> list[dict[str, Any]]:
        if self.picker is None:
            return []
        self.staged = False
        if self.refused or self.surface == 0:
            return []
        self.activated = choice
        if choice < 0 or (choice == 0 and self.selected_count <= self.limit):
            sent = self._end(mirror)
            self.picker = None
            return sent
        return []

    def close(self, mirror: BridgeMirror) -> list[dict[str, Any]]:
        sent = self._end(mirror)
        self.picker = None
        self.refused = False
        return sent

    def _refuse(self, mirror: BridgeMirror) -> list[dict[str, Any]]:
        sent = self._end(mirror)
        self.refused = True
        return sent

    def _end(self, mirror: BridgeMirror) -> list[dict[str, Any]]:
        sent = mirror.end_cooking(self.surface) if self.surface else []
        self._reset()
        return sent

    def _entry(self, index: int) -> tuple[int, str, int] | None:
        if index < 0 or index >= len(self.labels):
            return None
        if index == 0:
            role = (COOKING_ROLE_COOK_OVER_LIMIT if self.selected_count > self.limit
                    else COOKING_ROLE_COOK)
            label, quantity = self.labels[0] or self.title, 0
        elif index <= len(self.names):
            row = index - 1
            role = (COOKING_ROLE_SELECTED_INGREDIENT if self.selected[row]
                    else COOKING_ROLE_INGREDIENT)
            label, quantity = self.names[row], self.quantities[row]
        else:
            role, label, quantity = COOKING_ROLE_BUTTON, self.labels[index], 0
        if not label:
            return None
        return role, label, quantity

    @staticmethod
    def _focus_key(index: int, role: int, label: str, quantity: int) -> str:
        return f"{index}:{role}:{quantity}:{label}"

    def present_picker(self, mirror: BridgeMirror, popup: object, title: str,
                       menu: list[str], buttons: list[str], selected_index: int,
                       message: str = "") -> list[dict[str, Any]]:
        """Simulate the native prefix followed by its matching popup observation.
        Mismatch probes call expect_popup and observe_window separately."""
        self.expect_popup(title, menu)
        return self.observe_window(mirror, popup, title, menu, buttons,
                                   selected_index, message)

    def observe_window(self, mirror: BridgeMirror, popup: object, title: str,
                       menu: list[str], buttons: list[str], selected_index: int,
                       message: str = "") -> list[dict[str, Any]]:
        """BlazonPatches Observe for a settled PopupMessage: the cooking gate
        first, the ordinary popup otherwise. menu and buttons are the raw
        QudMenuItem texts; labels pass through strip_label as the observer
        strips them."""
        labels = [strip_label(text) for text in menu + buttons]
        sent = mirror.end_look() + mirror.end_cursor()
        claimed, claim_sent = self.claim(mirror, popup, strip_markup(title),
                                         len(menu), labels, selected_index)
        sent += claim_sent
        if claimed:
            return sent
        return sent + mirror.begin_popup(strip_markup(message), strip_markup(title),
                                         labels, selected_index=selected_index)


# ---------------------------------------------------------------------------
# Fixture scenarios: the four replayable streams the map tests drive. Each is
# one fresh mirror; the datagrams are exactly what the mod would send for the
# narrated play, including the silences (baseline focus polls, the popup
# suppressed by a live conversation) that emit nothing.
# ---------------------------------------------------------------------------

POPUP_BODY = "On the 5th of Nivvun Ut, you arrived at Joppa."
COMBAT_ACTION_ONE = (
    "You hit the bloody plated knollworm for 2 damage. "
    "The bloody plated knollworm takes 1 damage from bleeding. "
    "The bloody plated knollworm hits you for 2 damage."
)
COMBAT_ACTION_TWO = "You hit the bloody plated knollworm for 3 damage."


def scenario_message(mirror: BridgeMirror) -> list[dict[str, Any]]:
    mirror.heartbeat("Stage")
    # One key press produces three separate game/ticker frames. None emits
    # until Qud returns to its player-input boundary, then all three are one
    # utterance and one F12 ring entry.
    for frame in (
        ["You hit the bloody plated knollworm for 2 damage."],
        ["The bloody plated knollworm takes 1 damage from bleeding."],
        ["The bloody plated knollworm hits you for 2 damage."],
    ):
        for line in frame:
            mirror.add_message(line)
        assert mirror.flush_messages() == [], \
            "a ticker frame must not flush an unfinished player action"
    mirror.complete_message_action()
    # A fast second action can finish before Unity's next Update. Both wait
    # in the completion queue and that one flush preserves action order.
    mirror.add_message(COMBAT_ACTION_TWO)
    mirror.complete_message_action()
    actions = mirror.flush_messages()
    assert len(actions) == 2, "two completed actions emit as two transactions"
    assert mirror.message_log == (COMBAT_ACTION_ONE, COMBAT_ACTION_TWO), \
        "one Unity flush records both player actions in order"
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_popup(mirror: BridgeMirror) -> list[dict[str, Any]]:
    mirror.begin_popup(POPUP_BODY, "Chronology", ["Read on", "Close"])
    baseline = mirror.update_popup_focus("Read on", 0)
    assert baseline == [], "first focus poll after open must stay silent"
    mirror.update_popup_focus("Close", 1)
    mirror.send_input("read_collection")
    mirror.end_popup()
    mirror.begin_popup("You are dazed.", "", [])
    mirror.end_popup()
    mirror.send_input("read_collection")
    return mirror.datagrams


DEFAULT_POPUP_BINDINGS = {
    # The trade popup displays "[Return] Submit" and "[Escape] Cancel".
    "Submit": "Return",
    "Cancel": "Escape",
    "CmdOptions": "Tab",
    "CmdSystem1": "F1",
    "Accept": "Space",
}
REMAPPED_POPUP_BINDINGS = dict(DEFAULT_POPUP_BINDINGS, Submit="Ctrl+Enter", Cancel="Q")


def scenario_popup_input(mirror: BridgeMirror) -> list[dict[str, Any]]:
    prompt = "Add how many copper nuggets to trade."
    mirror.begin_popup(prompt, "", [], focus_baseline="input:0")
    # TradeScreen.HandleTradeSome calls AskNumberAsync without RestrictChars.
    # AskNumberAsync passes askingNumber=true; ShowPopup keeps contentType
    # Standard because the restrict mask is empty. Its buttons are
    # SubmitCancelButton, drawn from the current bindings.
    opening = mirror.begin_show_popup_input(
        prompt, "2", asking_number=True, restrict_chars="",
        buttons=submit_cancel_buttons(DEFAULT_POPUP_BINDINGS),
        bindings=DEFAULT_POPUP_BINDINGS,
    )
    assert [op["collection"]["kind"] for datagram in opening
            for op in datagram["operations"] if op["op"] == "replace"] == [
        "qud.popup.input.state", "qud.popup.input.change.state",
        "qud.popup.input.controls.state",
    ], "the opening value precedes the once-only controls"
    unchanged = mirror.update_popup_input("2")
    assert unchanged == [], "the opening value is the edit baseline"
    edited = mirror.update_popup_input("12")
    assert len(edited) == 2, "an edit restates the input state and its value only"
    unfocused = mirror.update_popup_input("123", focused=False)
    assert unfocused == [], "an unfocused input must not emit edits"
    mirror.update_popup_input("")
    mirror.send_input("read_collection")
    mirror.end_popup()

    # AskStringAsync, including Embark's name field, follows the same typed
    # PopupMessage.inputBox path but reports a nonnumeric field. Its colour
    # buttons add Color, which is neither control; both keys are remapped.
    text_prompt = "Enter name:"
    mirror.begin_popup(text_prompt, "", [], focus_baseline="input:0")
    mirror.begin_show_popup_input(
        text_prompt, "Yyukat", asking_number=False, restrict_chars="",
        buttons=submit_cancel_color_buttons(REMAPPED_POPUP_BINDINGS),
        bindings=REMAPPED_POPUP_BINDINGS,
    )
    mirror.update_popup_input("Sol")
    mirror.send_input("read_collection")
    mirror.end_popup()
    return mirror.datagrams


def scenario_look(mirror: BridgeMirror) -> list[dict[str, Any]]:
    mirror.emit_look("snapjaw scavenger",
                     "Froth clings to the matted fur of a dogged hominid.",
                     "Injured", "Hostile", "Easy")
    mirror.send_input("read_collection")
    mirror.emit_look("bronze door", "A door wrought of bronze.")
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_look_popup(mirror: BridgeMirror) -> list[dict[str, Any]]:
    mirror.begin_popup("A snapjaw.\n\nInjured", "snapjaw\nHostile, Tough",
                       ["press [Space]", "Recall Story"], look=dict(name="snapjaw",
                       body="A snapjaw.", health="Injured", attitude="Hostile", difficulty="Tough"))
    mirror.send_input("read_collection")
    mirror.end_popup()
    mirror.begin_popup("An ordinary notice.", "Notice", [])
    return mirror.datagrams


def scenario_look_modal_retirement(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """A hover look and cursor must not outlive the modal popup that opens
    over them. F4 reads the popup while it is live and finds no stale pointer
    evidence after the popup closes."""
    mirror.emit_look("brinestalk gate", "A gate of lashed brinestalk.")
    mirror.emit_cursor("brinestalk gate", "1 north")
    body = drop_decorations("ê Game summary for Yyukat ê")
    retired_then_popup = mirror.begin_popup(body, "", [])
    assert len(retired_then_popup) == 3, "look, cursor, then popup must be sent"
    mirror.send_input("read_collection")
    mirror.end_popup()
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_talk(mirror: BridgeMirror) -> list[dict[str, Any]]:
    mirror.begin_talk_page("Mehmet, warden of Joppa", "Live and drink, stranger.",
                           ["What is this place?", "Live and drink."])
    baseline = mirror.update_talk_focus("What is this place?", 0)
    assert baseline == [], "first focus poll after open must stay silent"
    suppressed = mirror.begin_popup("Live and drink, stranger.", "",
                                    ["What is this place?", "Live and drink."],
                                    popup_id="Conversation:Mehmet")
    assert suppressed == [], "the conversation's own popup must stay suppressed"
    mirror.update_talk_focus("Live and drink.", 1)
    mirror.begin_talk_page("Mehmet, warden of Joppa",
                           "This is Joppa, jewel of the watervine.",
                           ["Live and drink."])
    mirror.send_input("read_collection")
    mirror.end_talk()
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_rendered_talk(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """The same ritual node rerenders live reputation into its Intro."""
    first = normalize_talk_body(
        "Share water with me.\n\n-----\nYour reputation with Joppa is 25."
    )
    second = normalize_talk_body(
        "Share water with me.\n\n-----\nYour reputation with Joppa is 50."
    )
    mirror.begin_talk_page("Mehmet, warden of Joppa", first,
                           ["Share water.", "Live and drink."])
    mirror.begin_talk_page("Mehmet, warden of Joppa", second,
                           ["Ask about Joppa.", "Live and drink."])
    mirror.send_input("read_collection")
    mirror.end_talk()
    return mirror.datagrams


def scenario_classic_talk(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """Classic RenderableLines and selections use these same values once."""
    mirror.begin_talk_page(
        "Elder Irudad", "Will you share water with me?",
        ["Yes.", "No."], classic_render=True,
    )
    baseline = mirror.update_talk_focus(
        "Yes.", 0, origin="ConversationUI.SelectedChoice"
    )
    assert baseline == [], "the classic opening focus is only a baseline"
    mirror.send_input("read_collection")
    mirror.end_talk()
    return mirror.datagrams


def scenario_talk_button(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """The bracket split across the [W action and payload still strips."""
    mirror.begin_talk_page("Mehmet", "Live and drink.", ["Share water."])
    assert mirror.update_talk_focus("Share water.", 0) == []
    trade = strip_label("{{[W|Tab]}} {{y|Trade}}")
    assert trade == "Trade"
    mirror.update_talk_focus(trade, -1)
    mirror.end_talk()
    return mirror.datagrams


def scenario_nested_popup(mirror: BridgeMirror) -> list[dict[str, Any]]:
    mirror.begin_talk_page("Mehmet", "Live and drink.", ["Farewell."])
    nested = mirror.begin_popup("Sharing your water begins the water ritual.",
                                "Water ritual", ["Accept", "Decline"])
    assert nested != [], "a nested popup must emit over the live talk page"
    mirror.send_input("read_collection")
    mirror.end_popup()
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_popup_selection(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """The live popup 44/45 regression: Qud's actionable selection was 'get'
    (index 1) while Blazon announced the first entry. The options collection
    now carries the authoritative selection, and the baseline set at emission
    means the early move to 'look' is a change and speaks instead of being
    swallowed by a first-poll baseline."""
    mirror.begin_popup("There's a bronze dagger here.", "",
                       ["look", "get", "equip (auto)"], selected_index=1)
    unchanged = mirror.update_popup_focus("get", 1)
    assert unchanged == [], "the authoritative selection is the baseline"
    early_move = mirror.update_popup_focus("look", 0)
    assert early_move != [], "an early move off the baseline must speak"
    mirror.send_input("read_collection")
    mirror.end_popup()
    mirror.begin_popup("You are exhausted.", "", ["OK"], selected_index=0)
    mirror.send_input("read_collection")
    mirror.end_popup()
    return mirror.datagrams


COOKING_TITLE = "Choose ingredients to cook with."
# Campfire.CookFromIngredients rows as the game sorts them: (count, name).
COOKING_ROWS = [
    (14, "bear jerky"),
    (15, "{{w|beetle jerky}}"),
    (9, "boar jerky"),
    (1, "eyeless crab's head"),
    (12, "worm jerky"),
]
COOKING_CANCEL = "{{y|Cancel}}"
COOKING_CONTINUE = "{{y|Continue}}"
COOKING_MEAL = "You eat the meal."


def cooking_menu(selected: list[bool], limit: int) -> list[str]:
    """The strings Campfire.CookFromIngredients hands PickOption
    (Campfire.cs:917-943), for the window's own labels."""
    count = sum(1 for chosen in selected if chosen)
    tail = ""
    if count < limit:
        tail = f"\n{{{{y|[up to {limit - count} remaining]}}}}"
    elif count == limit:
        tail = "\n{{y|[0 remaining]}}"
    color = "R" if count > limit else "C"
    menu = [f"{{{{W|Cook with the {{{{{color}|{count}}}}} selected ingredients.}}}}{tail}"]
    for (quantity, name), chosen in zip(COOKING_ROWS, selected):
        box = "{{y|[{{G|X}}]}}   " if chosen else "[ ]   "
        menu.append(f"{box}{name} {{{{K|x{quantity}}}}}")
    return menu


def scenario_cooking(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """Select three rows against a limit of two and try Cook twice.
    Deselect a row and cook the meal, then cancel a second picker.
    Follow the game's order through staging, the window observer,
    ticker polls, Hide and the result."""
    picker = CookingPicker()
    window = object()          # Popup reuses one PopupMessage window
    names = [cooking_row_name(name) for _, name in COOKING_ROWS]
    quantities = [quantity for quantity, _ in COOKING_ROWS]
    limit = 2

    def present(selection: list[bool], default: int) -> None:
        picker.stage(mirror, selection, selection, limit, names, quantities)
        picker.present_picker(mirror, window, COOKING_TITLE,
                              cooking_menu(selection, limit), [COOKING_CANCEL],
                              default)

    def answer(selection: list[bool], choice: int) -> None:
        picker.hidden(window)
        picker.picked(mirror, choice)
        if choice > 0:
            selection[choice - 1] = not selection[choice - 1]

    selection = [False] * len(COOKING_ROWS)
    mirror.heartbeat("Stage")
    present(selection, 0)
    assert picker.poll(mirror, window, 0) == [], "the settled selection is the baseline"
    for row in (1, 2, 4):
        assert picker.poll(mirror, window, row), "moving to a row speaks"
        answer(selection, row)
        present(selection, row)
        assert picker.poll(mirror, window, row) == [], \
            "a toggle reopens on its row; its change already named it"
    picker.poll(mirror, window, 0)
    mirror.send_input("read_collection")
    for _ in range(2):
        # Over the limit, Cook shows the picker again on the last toggled row.
        answer(selection, 0)
        present(selection, 4)
        picker.poll(mirror, window, 0)
    answer(selection, 4)
    present(selection, 4)
    picker.poll(mirror, window, 0)
    mirror.send_input("read_collection")
    # Cook within the limit leaves the loop before the meal's popups.
    answer(selection, 0)
    assert picker.window is None and picker.surface == 0
    meal = object()
    picker.present_picker(mirror, meal, "", [], [COOKING_CONTINUE], 0,
                          message=COOKING_MEAL)
    mirror.send_input("read_collection")
    picker.hidden(meal)
    mirror.end_popup()
    assert picker.close(mirror) == [], "the method's exit has nothing left to end"

    cancelled = [False] * len(COOKING_ROWS)
    present(cancelled, 0)
    picker.poll(mirror, window, len(COOKING_ROWS) + 1)
    answer(cancelled, -1)
    picker.close(mirror)
    mirror.send_input("read_collection")
    return mirror.datagrams


BUILD_SUMMARY_BLOCKS = [
    ("Attributes", "Strength: 10\nAgility: 20\nToughness: 18"),
    ("", "Scholar\nMutated Human\nHumanoid"),
    ("Mutations", "Heightened Quickness\nMultiple Legs\nNight Vision\nTwo-headed"),
]
BUILD_SUMMARY_BODY = compose_build_summary(BUILD_SUMMARY_BLOCKS)[1]


def scenario_build_summary(mirror: BridgeMirror) -> list[dict[str, Any]]:
    mirror.heartbeat("EmbarkBuilder")
    mirror.begin_ui_list("embark-buttons", "Navigation buttons",
                         ["Back", "Next"], selected_index=1)
    opened = mirror.emit_build_summary(BUILD_SUMMARY_BLOCKS)
    assert opened != [], "the complete typed build summary emits"
    mirror.send_input("read_collection")
    closed = mirror.end_build_summary()
    assert all(
        operation["op"] == "end_lifetime"
        for datagram in closed
        for operation in datagram["operations"]
    ), "leaving the module retires the summary"
    mirror.end_ui_list()
    assert mirror.end_build_summary() == [], "ending the summary twice is silent"
    mirror.send_input("read_collection")
    return mirror.datagrams


WORLD_GENERATION_QUOTE_LINES = [
    "The sky above the port was the color of television,\n",
    "tuned to a dead channel.\n",
]
WORLD_GENERATION_MODERN_QUOTE = "Live and drink, friend.\nThe water ritual binds us."
WORLD_GENERATION_MODERN_ATTRIBUTION = "A proverb of Qud"
WORLD_GENERATION_QUOTE = (
    WORLD_GENERATION_MODERN_QUOTE + "\n" + WORLD_GENERATION_MODERN_ATTRIBUTION
)


def scenario_world_generation(mirror: BridgeMirror) -> list[dict[str, Any]]:
    mirror.heartbeat("WorldCreationProgress")
    assert mirror.begin_world_generation(
        WORLD_GENERATION_QUOTE_LINES,
        7,
        modern_quote=WORLD_GENERATION_MODERN_QUOTE,
        modern_attribution=WORLD_GENERATION_MODERN_ATTRIBUTION,
        modern_visible=True,
    ) == []
    first = mirror.next_world_step("Initializing systems", 2)
    assert first != [], "the first typed StepEntry emits"
    mirror.world_step_progress("Hardening reality")
    mirror.world_step_progress("Planting shrubs")
    mirror.next_world_step("Generating worlds", 40)
    mirror.world_step_progress("Generating rivers")
    repeated = mirror.world_step_progress("Generating rivers")
    assert repeated != [], "repeated text still updates the typed count"
    mirror.world_step_progress("Generating canyons")
    before_padding = len(mirror.datagrams)
    assert mirror.world_step_progress(" ") == []
    assert mirror.world_step_progress("  ") == []
    assert len(mirror.datagrams) == before_padding, "blank padding must be silent"
    mirror.send_input("read_collection")
    ended = mirror.end_world_generation()
    assert ended != [], "leaving the progress view retires its lifetime"
    assert mirror.end_world_generation() == [], "ending twice is silent"
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_ui_list(mirror: BridgeMirror) -> list[dict[str, Any]]:
    mirror.heartbeat("MainMenu")
    mirror.begin_ui_list("main-menu", "Main menu",
                         ["New Game", "Continue", "Records", "Options", "Mods"],
                         selected_index=0)
    baseline = mirror.update_ui_focus("New Game", 0)
    assert baseline == [], "the emitted selection is the focus baseline"
    mirror.update_ui_focus("Continue", 1)
    # Crossing to the other main-menu scroller is a different logical list:
    # end-then-begin, never focus movement inside the first.
    mirror.begin_ui_list("main-menu", "Main menu extras",
                         ["Redeem Code", "Modding Toolkit", "Credits", "Help"],
                         selected_index=0)
    mirror.send_input("read_collection")
    # A rebuild (PickGameObject sort or category collapse) is a new lifetime
    # with a fresh authoritative selection. Category rows speak as
    # "<category>" / "<category>, collapsed" (BlazonLists.LabelFor).
    mirror.begin_ui_list("pick-item", "nearby items",
                         ["Weapons", "bronze dagger", "bronze dagger"],
                         selected_index=1)
    mirror.update_ui_focus("bronze dagger", 2)
    mirror.begin_ui_list("pick-item", "nearby items",
                         ["Weapons, collapsed"], selected_index=0)
    mirror.end_ui_list()
    mirror.send_input("read_collection")
    return mirror.datagrams


PICK_HEADING = "Select an item"
PICK_ROWS = ["Corpses", "snapjaw corpse", "Melee Weapons",
             "bronze dagger, penetration 1, damage 1d2"]
# PickGameObjectScreen.yieldMenuOptions for a get-item dialog with an actor
# and a container, once the bar holds focus: the default entries, take all,
# store an item. The rendered "[key] action" becomes action then key.
PICK_ACTIONS = [
    (menu_option_label("Close Menu", "Escape"), False),
    (menu_option_label("navigate"), True),
    (menu_option_label("sort: a-z/by class", "Home"), False),
    (menu_option_label("take all", "Tab"), False),
    (menu_option_label("store an item", "F2"), False),
]


def scenario_pick_actions(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """Exercise every vertical stop of the pickup screen.

    The item list does not wrap, and the screen's vertical navigator does:
    Down from the last row and Up from the first land on the hotkey bar, and
    the next press in the same direction wraps back into the list. The bar
    is its own list whose disabled "navigate" entry is never a stop; Left
    and Right inside it are focus moves within one lifetime.
    """
    mirror.heartbeat("PickGameObject")
    mirror.begin_ui_list("pick-item", PICK_HEADING, PICK_ROWS, selected_index=3)
    # Down past the last row: the bar, on the selection it kept.
    first = pick_action_labels(PICK_ACTIONS, 0)
    assert first is not None
    mirror.begin_ui_list("pick-actions", "Actions", first[0], first[1])
    # Right: NextEnabledContext skips "navigate", so game position 2 is the
    # second spoken entry.
    moved = pick_action_labels(PICK_ACTIONS, 2)
    assert moved is not None and moved[1] == 1
    mirror.update_ui_focus(moved[0][moved[1]], moved[1])
    redraw = mirror.update_ui_focus(moved[0][moved[1]], moved[1])
    assert redraw == [], "the screen's per-focus bar rebuild restates nothing"
    assert pick_action_labels(PICK_ACTIONS, 1) is None, \
        "a selection on an unreachable entry is never claimed"
    # Down again wraps to the first row: a new list lifetime.
    mirror.begin_ui_list("pick-item", PICK_HEADING, PICK_ROWS, selected_index=0)
    # Up past the first row: the bar again, still on the entry it last held.
    mirror.begin_ui_list("pick-actions", "Actions", moved[0], moved[1])
    mirror.send_input("read_collection")
    # Up once more: the last row.
    mirror.begin_ui_list("pick-item", PICK_HEADING, PICK_ROWS, selected_index=3)
    mirror.end_ui_list()
    return mirror.datagrams


def scenario_plain_lists(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """Exercise the save list, Options dropdown, picker and system menu.

    SaveManagement and the Options combo dropdown reuse the semantic-list
    wire shape, a picker keeps its caller-supplied heading, and the anonymous
    system PickOption is named from CmdSystemMenu's game-data DisplayText
    before it reaches BeginPopup.
    """
    first_save = (
        "Guy, Level 1 [Tutorial]. Location: salt marsh, surface, "
        "00:45:21 turn 404. Last saved: 9/9/2026 10:14 AM"
    )
    second_save = (
        "Yiruuraq, Level 3 [Roleplay]. Location: Joppa, surface, "
        "01:12:03 turn 811. Last saved: 9/9/2026 11:02 AM"
    )
    mirror.heartbeat("SaveManagement")
    mirror.begin_ui_list("saves", "Saved games", [first_save, second_save],
                         selected_index=0)
    mirror.update_ui_focus(second_save, 1)
    # Opening the selected option's own scroller replaces the Options list;
    # its current value is the authoritative selection.
    mirror.begin_ui_list("option-values", "Mouse cursor appearance",
                         ["Default", "Large"], selected_index=1)
    mirror.update_ui_focus("Default", 0)
    # PickGameObjectScreen.showScreen's Title argument is the heading; the
    # rendered titleText and the old generic fallback are not authority.
    mirror.begin_ui_list("pick-item", "Select a container to fill from",
                         ["waterskin", "canteen"], selected_index=0)
    mirror.end_ui_list()
    # The ShowPopup postfix resolves PopupID CmdSystemMenu through
    # CommandBindingManager.CommandsByID and supplies this title to the
    # ordinary popup mirror.
    mirror.begin_popup("", "System menu",
                       ["Control Mapping", "Options", "Game Info",
                        "Save and Quit", "Abandon Character", "Cancel"],
                       selected_index=0)
    mirror.end_popup()
    return mirror.datagrams


def scenario_ui_detail(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # An Embark choice list: the description panel text follows the label
    # (BlazonLists.DetailFor / NormalizeDescription, the bullet glyph and
    # newlines already resolved mod-side).
    mirror.begin_ui_list("embark-module", "choose genotype",
                         ["Mutated Human", "True Kin"], selected_index=0)
    opened = mirror.update_ui_detail(
        0, "Mutations. Moderate starting attributes. "
           "-600 reputation with the Putus Templar")
    assert opened != [], "the opening selection's description emits"
    repaint = mirror.update_ui_detail(
        0, "Mutations. Moderate starting attributes. "
           "-600 reputation with the Putus Templar")
    assert repaint == [], "the per-frame observation of one entry is silent"
    mirror.update_ui_focus("True Kin", 1)
    mirror.update_ui_detail(
        1, "High starting attributes. Access to cybernetics. "
           "20 bonus skill points each level")
    mirror.send_input("read_collection")
    # The customize screen: PrefixMenuOption entries carry no description,
    # so the detail ends with the list and nothing stale answers the read
    # key; the overlay's Back/Next pair is its own list.
    mirror.begin_ui_list("embark-module", "customize character",
                         ["Name: Guy", "Pet: <none>"], selected_index=0)
    none = mirror.update_ui_detail(0, None)
    assert none == [], "no detail live, nothing to end"
    mirror.begin_ui_list("embark-buttons", "Navigation buttons",
                         ["Back", "Next"], selected_index=1)
    mirror.send_input("read_collection")
    mirror.end_ui_list()
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_embark_choices(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """Mutation/cybernetic category trees and the attribute scroller.

    Category headings occupy the flat semantic index space but never become
    the selected row; the active nested option maps around them. Selection,
    points, and value changes rebuild the list with a fresh baseline.
    """
    mirror.heartbeat("CharacterCreation:PickMutations")
    mutation_options = [
        category_label("Physical mutations", 2),
        mutation_label("Carapace", 3, 0),
        mutation_label("Horns", 4, 1),
    ]
    mirror.begin_ui_list(
        "embark-mutations",
        embark_points_heading("choose mutations", 8),
        mutation_options,
        selected_index=1,
    )
    mirror.update_ui_detail(
        1, "You bear a hard carapace. Your carapace grants armor.")
    mirror.update_ui_focus(mutation_options[2], 2)
    mirror.update_ui_detail(
        2, "You bear horns on your head. You may attack with your horns.")
    mirror.end_ui_list()

    cybernetic_options = [
        category_label("Cybernetics", 2),
        cybernetics_label("Night-vision implant (Head)", False),
        cybernetics_label("none", True),
    ]
    mirror.begin_ui_list(
        "embark-cybernetics", "choose cybernetic implant",
        cybernetic_options, selected_index=2,
    )
    mirror.update_ui_detail(
        2, "-2 License Tier. +1 Toughness")
    mirror.end_ui_list()

    attributes = [
        attribute_label("Strength", 16, 1),
        attribute_label("Agility", 18, 2),
    ]
    mirror.begin_ui_list(
        "embark-attributes",
        embark_points_heading("choose attributes", 4),
        attributes,
        selected_index=0,
    )
    mirror.update_ui_detail(0, "Strength affects melee attacks and carrying capacity.")
    # Raising the value changes both the row and points remaining. The source
    # fingerprint therefore produces a new list lifetime and reannounces it.
    mirror.begin_ui_list(
        "embark-attributes",
        embark_points_heading("choose attributes", 3),
        [attribute_label("Strength", 17, 1), attributes[1]],
        selected_index=0,
    )
    mirror.end_ui_list()
    return mirror.datagrams


def scenario_abilities(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """AbilityManager's typed category and ActivatedAbilityEntry rows."""
    labels = [
        ability_label(category="Physical mutations"),
        ability_label("Freezing Ray", cooldown_rounds=10),
        ability_label("Blood Frenzy", toggleable=True, toggle_state=True),
    ]
    mirror.heartbeat("AbilityManagerScreen")
    mirror.begin_ui_list(
        "abilities", "Abilities", labels, selected_index=1,
    )
    mirror.update_ui_detail(
        1, "You emit a ray of frost that freezes what it touches."
    )
    mirror.update_ui_focus(labels[2], 2)
    mirror.update_ui_detail(2, "The sight of blood sends you into a frenzy.")
    mirror.send_input("read_collection")
    mirror.end_ui_list()
    return mirror.datagrams


def scenario_journal_categories(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """FilterBar Left/Right rebuilds carry the newly enabled category."""
    mirror.heartbeat("JournalStatusScreen")
    mirror.begin_ui_list(
        "journal", journal_heading("Locations"), ["No entries found."], 0
    )
    mirror.begin_ui_list(
        "journal", journal_heading("Gossip and Lore"), ["No entries found."], 0
    )
    mirror.begin_ui_list(
        "journal", journal_heading("Village Histories"), ["No entries found."], 0
    )
    mirror.send_input("read_collection")
    mirror.end_ui_list()
    return mirror.datagrams


def scenario_tutorial(mirror: BridgeMirror) -> list[dict[str, Any]]:
    first = mirror.emit_tutorial("Walk left by pressing A.", "cell", "24,11")
    assert first != [], "a new instruction must emit"
    repaint = mirror.emit_tutorial("Walk left by pressing A.", "cell", "24,11")
    assert repaint == [], "the per-frame repaint of one instruction is silent"
    mirror.emit_tutorial("Press Space to interact.", "object",
                         "wooden door")
    mirror.send_input("read_collection")
    mirror.end_tutorial()
    mirror.send_input("read_collection")
    # A highlight with no message on a popup menu item: the tutorial
    # pointing at the one command it allows (MoveToChest step 100). The
    # item's label is the instruction, and the refusal of another command
    # speaks it again as a new instance.
    pointer = mirror.emit_tutorial("equip (auto)", "control",
                                   "QudTextMenuItem:equip (auto)", pointer=1)
    assert pointer != [], "a pointer highlight emits"
    reasserted = mirror.reassert_tutorial()
    assert reasserted != [], "a refused command re-speaks the pointer"
    mirror.end_tutorial()
    return mirror.datagrams


def _orientation_fixture_grid(dx: int, dy: int) -> str:
    """A deterministic little neighbourhood for the fixture scan: a wall to
    the northwest, a snapjaw east, darkness southeast, everything else
    clear."""
    if (dx, dy) == (-1, -1):
        return describe_cell(True, True, False, blocker_name="shale wall")
    if (dx, dy) == (1, 0):
        return describe_cell(True, True, False, blocker_name="snapjaw scavenger",
                             blocker_is_creature=True)
    if (dx, dy) == (1, 1):
        return describe_cell(True, False, True)
    if dy == -2:
        return describe_cell(False, False, False)
    return describe_cell(True, True, True)


def compose_bearing(dx: int, dy: int) -> str:
    """BlazonOrientation.ComposeBearing: a cell's offset from the player as
    counts and directions - 'here', '2 north', '2 north, 3 east'."""
    if dx == 0 and dy == 0:
        return "here"
    ns = "north" if dy < 0 else "south"
    ew = "east" if dx > 0 else "west"
    parts = []
    if dy != 0:
        parts.append(f"{abs(dy)} {ns}")
    if dx != 0:
        parts.append(f"{abs(dx)} {ew}")
    return ", ".join(parts)


def scenario_cursor(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # Look mode: the look follows the cursor silently, the cursor speaks.
    mirror.emit_look("Yyukat", "It's you.")
    mirror.emit_cursor("Yyukat", compose_bearing(0, 0))
    mirror.emit_look("snapjaw scavenger", "A snapjaw.")
    mirror.emit_cursor("snapjaw scavenger", compose_bearing(3, -2))
    mirror.emit_look("brick walkway", "Brick rectangles tesselate the path.")
    mirror.emit_cursor("clear", compose_bearing(0, -1))
    mirror.send_input("read_collection")
    closed = mirror.end_cursor() + mirror.end_look()
    assert all(
        operation["op"] == "end_lifetime"
        for datagram in closed
        for operation in datagram["operations"]
    ), "closing look mode only ends the cursor and the look"
    mirror.send_input("read_collection")
    return mirror.datagrams


def compose_here_body(names: list[str]) -> str:
    """BlazonOrientation.ComposeHereBody: the names on a square, comma
    separated in cell order; empty for none."""
    return ", ".join(names) if names else ""


def scenario_here(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # Step onto a chest, then onto a square with two things, then onto an
    # empty square (ends the live instance, nothing speaks), then read.
    first = mirror.emit_here(["chest"])
    assert first != [], "a notable square emits"
    mirror.emit_here(["bronze dagger", "torch"])
    empty = mirror.emit_here([])
    assert all(
        operation["op"] == "end_lifetime"
        for datagram in empty
        for operation in datagram["operations"]
    ), "an empty square only ends the live instance"
    nothing = mirror.emit_here([])
    assert nothing == [], "a second empty square emits nothing"
    mirror.emit_here(["chest"])
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_orientation(mirror: BridgeMirror) -> list[dict[str, Any]]:
    mirror.emit_orientation(1, compose_ring_body(1, _orientation_fixture_grid))
    mirror.emit_orientation(2, compose_ring_body(2, _orientation_fixture_grid))
    # Successful movement retires the scan silently and resets to ring 1.
    reset = mirror.reset_orientation()
    assert all(
        operation["op"] == "end_lifetime"
        for datagram in reset
        for operation in datagram["operations"]
    ), "movement must only retire the scan, never emit a new one"
    mirror.emit_orientation(1, compose_ring_body(1, _orientation_fixture_grid))
    mirror.emit_orientation(MAX_RING, orientation_bound_body())
    mirror.send_input("read_collection")
    return mirror.datagrams


WRAP_JOIN_LENGTH = 60


def join_book_lines(lines: list[str]) -> str:
    """BlazonBook.JoinLines: BookPage stores a deliberate break and a
    77-column wrap as the same line boundary, each line with its own
    trailing newline (BookPage.cs:49-58). A line at least WRAP_JOIN_LENGTH
    long is a wrap and joins the next with a space; a shorter one keeps
    its line break; an empty line stands as a blank line."""
    out: list[str] = []
    previous = None
    for line in lines:
        trimmed = (line or "").rstrip("\r\n")
        if previous is not None:
            out.append(" " if len(previous) >= WRAP_JOIN_LENGTH and trimmed else "\n")
        out.append(trimmed)
        previous = trimmed
    return "".join(out)


def normalize_book_body(text: str) -> str:
    """BlazonBook.Normalize on already-plain text (the markup strip is the
    C# stripper's, tested in tools/qud/test): spaces collapse within a
    line, a line break is kept, a run of blank lines is one paragraph
    break."""
    out: list[str] = []
    newlines = 0
    pending_space = False
    for c in text or "":
        if c in "\r\n":
            if c == "\n":
                newlines += 1
            pending_space = False
            continue
        if c.isspace():
            pending_space = bool(out) and newlines == 0
            continue
        if newlines > 0 and out:
            out.append("\n\n" if newlines > 1 else "\n")
        elif pending_space:
            out.append(" ")
        newlines = 0
        pending_space = False
        out.append(c)
    return "".join(out)


def book_body(lines: list[str]) -> str:
    """The body the mod emits for a page stored as these lines."""
    return normalize_book_body(join_book_lines(lines))


BOOK_PAGE_ONE = book_body(["Sated\n", "You are well fed.\n", "\n", "Wet\n",
                           "Your skin is damp.\n"])
BOOK_PAGE_TWO = book_body(["Torch-lit\n", "You carry a light.\n"])
BOOK_LOG = book_body(["You take the torch.\n", "The snapjaw scavenger bites you!\n"])


def scenario_book(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # The effects list: two pages, turned forward, then closed; then the
    # message log, a one-page book; then read. Bodies are what the mod
    # emits for the pages' stored lines (join_book_lines, normalize_book_body).
    first = mirror.emit_book("Active Effects - Yiruuraq", 1, 2, BOOK_PAGE_ONE)
    assert first != [], "a page emits"
    mirror.emit_book("Active Effects - Yiruuraq", 2, 2, BOOK_PAGE_TWO)
    closed = mirror.end_book()
    assert all(
        operation["op"] == "end_lifetime"
        for datagram in closed
        for operation in datagram["operations"]
    ), "closing the reader only ends the live page"
    assert mirror.end_book() == [], "a second close emits nothing"
    mirror.emit_book("Message Log", 1, 1, BOOK_LOG)
    mirror.send_input("read_collection")
    return mirror.datagrams


VITALS_BODY = ("HP 18 of 18. Level 1, XP 10 of 220. Sated, Wet. Temperature 25. "
               "Weight 94 of 349 pounds, 96 drams. Quickness 100, move speed 120, "
               "armor 0, dodge 7, mental armor 4. Salt marsh, 1 stratum deep. "
               "09:00, 30th of Kisu Ux.")
HINTS_LEGEND = "Space: Accept; Insert: Set Primary Limb; Tab: Display Options"
HINTS_ABILITIES = "Abilities: 1: Sprint, off; 2: Freezing Ray; 3: Make Camp"


def scenario_readouts(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # F10 twice (the second replaces the first), F11 on the character sheet
    # then on the map, then read (the readouts never answer the read key).
    first = mirror.emit_vitals(VITALS_BODY)
    assert first != [], "a vitals press emits"
    mirror.emit_vitals(VITALS_BODY.replace("HP 18 of 18", "HP 14 of 18"))
    assert mirror.emit_vitals("") == [], "an empty body emits nothing"
    mirror.emit_hints(HINTS_LEGEND)
    mirror.emit_hints(HINTS_ABILITIES)
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_condition(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # A wade makes the player wet; the next change (drying off, hunger)
    # displaces it with no explicit end, like a log batch; the read key
    # never answers with a condition.
    first = mirror.emit_condition(
        compose_condition_changes([], ["Wet"], "Sated", "Sated", "Quenched", "Quenched")
    )
    assert first != [], "a change emits"
    assert compose_condition_changes(["Wet"], ["Wet"], "Sated", "Sated",
                                     "Quenched", "Quenched") == "", \
        "no change composes nothing"
    mirror.emit_condition(
        compose_condition_changes(["Wet"], [], "Sated", "Hungry", "Quenched", "Quenched")
    )
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_coating(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # A shoreline step: the player wades into a slime pool, the mixture
    # picks up blood, then the step out leaves nothing. Each body is the
    # whole coating state, so the one that survives the replacement says
    # everything the dropped one would have; the read key never answers
    # with a coating.
    wade = mirror.emit_coating(compose_coating([], ["slimy wet", "wading"]))
    assert wade != [], "a coating change emits"
    assert same_names(["slimy wet", "wading"], ["wading", "slimy wet"]), \
        "the same coatings in another order are not a change"
    assert mirror.emit_coating("") == [], "an empty body emits nothing"
    mirror.emit_coating(
        compose_coating(["slimy wet", "wading"], ["bloody slimy wet", "wading"])
    )
    mirror.emit_coating(
        compose_coating(["bloody slimy wet", "wading"], [])
    )
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_log(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # F12 lands on the latest of three batches, Up on the one before, F12
    # again leaves; the read key never answers with a landing.
    latest = mirror.emit_log(1, 3, "The snapjaw dies.")
    assert latest != [], "a landing emits"
    assert mirror.emit_log(1, 3, "") == [], "an empty body emits nothing"
    mirror.emit_log(2, 3, "You bleed.")
    mirror.end_log()
    assert mirror.end_log() == [], "ending twice sends nothing"
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_tab(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # Opening the sheet announces its actual tab; Page Right reaches Skills,
    # which is a new lifetime. The tab stays live beside any ui-list but does
    # not answer the read key.
    first = mirror.emit_tab("Equipment", 1, 8)
    assert first != [], "the opening character-sheet tab emits"
    changed = mirror.emit_tab("Skills", 3, 8)
    assert changed != [], "a tab change emits"
    mirror.send_input("read_collection")
    mirror.end_tab()
    assert mirror.end_tab() == [], "ending a tab twice sends nothing"
    return mirror.datagrams


SKILLS_TAB = "SkillsAndPowersStatusScreen"
ATTRIBUTES_TAB = "CharacterStatusScreen"
EQUIPMENT_TAB = "InventoryAndEquipmentStatusScreen"
# BlazonLists.SkillLabel rows with Wayfaring highlighted.
SKILL_ROWS = [
    "Acrobatics, partially learned, 75 SP, 1 of 4 powers",
    "Axe, learned, 4 of 7 powers",
    "Charging Strike, unlearned, 100 SP",
    "Berserk!, unlearned, 300 SP",
    "Wayfaring, partially learned, collapsed, 100 SP, 1 of 10 powers",
]
SKILL_ROWS_AFTER_BERSERK = [
    "Acrobatics, partially learned, 75 SP, 1 of 4 powers",
    "Axe, learned, 5 of 7 powers",
    "Charging Strike, unlearned, 100 SP",
    "Berserk!, learned",
    "Wayfaring, partially learned, collapsed, 100 SP, 1 of 10 powers",
]
WAYFARING_DETAIL = "You are skilled at wilderness survival."
BERSERK_DETAIL = (
    "Activated; cooldown 100. You enter a blood frenzy, and for 5 rounds your "
    "chance to dismember with axe attacks is 100%. To use Berserk, Dismember "
    "must be off cooldown, and using Berserk puts Dismember on cooldown."
)
ATTRIBUTE_ROWS = ["STR: 31", "AGI: 19", "TOU: 23", "INT: 19", "WIL: 16", "EGO: 12"]
STRENGTH_DETAIL = (
    "Your Strength determines how much melee damage you do (by improving your "
    "armor penetration), your ability to resist forced movement, and your "
    "carry capacity."
)


def scenario_sheet_points(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # The Skills tab opens at 304 SP. Its ShowScreen draws the header, then
    # the list announces, then the balance, then the row's description.
    points = mirror.points
    mirror.emit_tab("Skills", 1, 8)
    points.observe(SKILLS_TAB, skill_points(304))
    points.present(SKILLS_TAB, skill_points(304))
    assert points.sweep(SKILLS_TAB, 5) == [], "the entry waits for its list"
    mirror.begin_ui_list("skills", "Skills", SKILL_ROWS, selected_index=4)
    assert points.after_list_begin(SKILLS_TAB, SKILLS_TAB) != [], \
        "the balance follows the list announcement"
    mirror.update_ui_detail(4, WAYFARING_DETAIL)
    # F4 keeps the highlighted row's description.
    mirror.send_input("read_collection")
    # A cursor move says the row and its description, never the balance.
    mirror.update_ui_focus(SKILL_ROWS[3], 3)
    mirror.update_ui_detail(3, BERSERK_DETAIL)
    assert points.sweep(SKILLS_TAB, 100) == [], "an unchanged balance is quiet"
    # Buying Berserk!: UpdateData redraws the header, the list rebuilds.
    points.observe(SKILLS_TAB, skill_points(4))
    mirror.begin_ui_list("skills", "Skills", SKILL_ROWS_AFTER_BERSERK,
                         selected_index=3)
    assert points.after_list_begin(SKILLS_TAB, SKILLS_TAB) != [], \
        "the spent balance follows the rebuilt list"
    mirror.update_ui_detail(3, BERSERK_DETAIL)
    # F10: the vitals, then the balance again.
    mirror.emit_vitals(VITALS_BODY)
    assert points.restate(SKILLS_TAB) != [], "F10 restates the balance"
    # Page to Attributes and Powers: 0 attribute and 5 mutation points.
    mirror.emit_tab("Attributes & Powers", 2, 8)
    points.observe(ATTRIBUTES_TAB, attribute_points(0, 5, "Mutation", True))
    points.present(ATTRIBUTES_TAB, attribute_points(0, 5, "Mutation", True))
    assert points.sweep(ATTRIBUTES_TAB) != [], "the Skills balance retires"
    mirror.begin_ui_list("attributes-primary", "Attributes & Powers",
                         ATTRIBUTE_ROWS, selected_index=0)
    assert points.after_list_begin(ATTRIBUTES_TAB, ATTRIBUTES_TAB) != []
    mirror.update_ui_detail(0, STRENGTH_DETAIL)
    # Buy Mutation spends 4 and rebuilds no focused list: the ticker says it.
    points.observe(ATTRIBUTES_TAB, attribute_points(0, 1, "Mutation", True))
    assert points.sweep(ATTRIBUTES_TAB,
                        SheetPointsMirror.CHANGE_WAIT_FRAMES - 1) == []
    assert points.sweep(ATTRIBUTES_TAB) != [], "the change falls back"
    # Page to Equipment, then close the sheet.
    mirror.emit_tab("Equipment", 3, 8)
    assert points.sweep(EQUIPMENT_TAB) != [], "the attribute balance retires"
    assert points.restate(EQUIPMENT_TAB) == [], "F10 has no balance to add"
    mirror.end_ui_list()
    mirror.end_tab()
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_attribute_points_true_kin(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # A True Kin without mutations: the tab hides the mutations panel and
    # offers no Buy Mutation, so only the attribute points are said. With
    # every row detail gone, F4 falls to the balance before the list.
    points = mirror.points
    mirror.emit_tab("Attributes & Powers", 2, 8)
    points.present(ATTRIBUTES_TAB, attribute_points(2, 0, "Mutation", False))
    mirror.begin_ui_list("attributes-primary", "Attributes & Powers",
                         ATTRIBUTE_ROWS, selected_index=0)
    points.after_list_begin(ATTRIBUTES_TAB, ATTRIBUTES_TAB)
    mirror.update_ui_detail(0, None)
    mirror.send_input("read_collection")
    points.sweep(None)
    mirror.end_ui_list()
    mirror.end_tab()
    return mirror.datagrams


# Locations used in the quest origin and objective scenarios.
QUEST_DESERT = "subterranean desert canyon, 3 strata deep"
QUEST_SALT_MARSH = (
    "subterranean salt marsh, lair of Feethebeech, legendary glowpad, "
    "1 stratum deep"
)


def quest_garrisons(expanded: bool = True) -> dict[str, Any]:
    return compose_quest(
        "{{W|Visit the Garrisons of Dakesh}}", None, QUEST_DESERT, expanded,
        [quest_step("Visit the Garrisons of Dakesh",
                    "Travel to the historical site of the Garrisons of Dakesh")])


def quest_canticle(expanded: bool = True) -> dict[str, Any]:
    return compose_quest(
        "{{W|A Canticle for Barathrum}}", "Argyve", "Joppa", expanded,
        [
            quest_step("Travel to Grit Gate",
                       "Travel to the ruined, subterranean gate northeast of Joppa.",
                       0, finished=True, collapse=True),
            quest_step("Locate the Barathrumite Enclave",
                       "Locate the Barathrumite enclave within Grit Gate", 1),
            quest_step("Speak with the Barathrumites",
                       "Ask the Barathrumites about Argyve's strange signal.", 2),
        ])


def quest_recover(expanded: bool = True) -> dict[str, Any]:
    return compose_quest(
        "{{W|Recover Boy of Union, Crabsgift}}", None, QUEST_SALT_MARSH, expanded,
        [
            quest_step("Locate Kimrivah Tavern",
                       "Travel to the historical site of Kimrivah Tavern.", 0),
            quest_step("Recover Boy of Union, Crabsgift",
                       "Recover {{M|Boy of Union}}, {{G|Crabsgift}} at Sur.", 1),
        ])


QUEST_ROWS = [
    "Visit the Garrisons of Dakesh",
    "A Canticle for Barathrum",
    "Visit Kimrivah Tavern",
    "Recover Boy of Union, Crabsgift",
]


def scenario_quests(mirror: BridgeMirror) -> list[dict[str, Any]]:
    # Each quest row speaks its title; the origin and the objectives queue
    # behind it in their own collection, which also answers F4.
    mirror.emit_tab("Quests", 6, 8)
    mirror.begin_ui_list("quests", "Quests", QUEST_ROWS, selected_index=0)
    mirror.update_ui_detail(0, None)
    mirror.update_quest(0, quest_garrisons())
    mirror.send_input("read_collection")
    mirror.update_ui_focus(QUEST_ROWS[1], 1)
    mirror.update_ui_detail(1, None)
    mirror.update_quest(1, quest_canticle())
    assert mirror.update_quest(1, quest_canticle()) == [], \
        "the per-frame observation of one row is silent"
    mirror.update_ui_focus(QUEST_ROWS[3], 3)
    mirror.update_ui_detail(3, None)
    mirror.update_quest(3, quest_recover())
    # Collapsing the row rebuilds the list; the origin stays, the steps go.
    collapsed = list(QUEST_ROWS)
    collapsed[3] = QUEST_ROWS[3] + ", collapsed"
    mirror.begin_ui_list("quests", "Quests", collapsed, selected_index=3)
    mirror.update_ui_detail(3, None)
    mirror.update_quest(3, quest_recover(expanded=False))
    mirror.send_input("read_collection")
    # Paging away ends the quest with its list.
    mirror.end_ui_list()
    mirror.end_tab()
    mirror.send_input("read_collection")
    return mirror.datagrams


def scenario_terminal(mirror: BridgeMirror) -> list[dict[str, Any]]:
    """CyberneticsTerminalScreen: the rendered text row, actual selected
    option, footer/status, transition to the unauthorized goodbye screen, focus
    changes, read resync, and clean retirement."""
    body = (
        "Welcome, Aristocrat, to a becoming nook. You are one step closer to "
        "the Grand Unification. Please choose from the following options."
    )
    options = [
        "Learn About Cybernetics",
        "Install Cybernetics",
        "Uninstall Cybernetics",
        "Upgrade Your License",
    ]
    mirror.heartbeat("CyberneticsTerminalScreen")
    mirror.begin_terminal(
        body,
        options,
        selected_index=0,
        footer="Credits: 2  License Tier: 4  Points Used: 1",
    )
    assert mirror.observe_terminal_row(body, options, 1) == []
    assert mirror.observe_terminal_row(body, options, 2) != []
    transition = mirror.begin_terminal(
        "You are no aristocrat. Goodbye.",
        ["...", "attempt hack"],
        selected_index=0,
    )
    assert any(operation.get("op") == "end_lifetime"
               for datagram in transition
               for operation in datagram.get("operations", []))
    assert mirror.observe_terminal_row(
        "You are no aristocrat. Goodbye.", ["...", "attempt hack"], 2
    ) != []
    mirror.send_input("read_collection")
    mirror.end_terminal()
    assert mirror.end_terminal() == []
    mirror.send_input("read_collection")
    return mirror.datagrams


SCENARIOS = {
    "qud-message": scenario_message,
    "qud-popup": scenario_popup,
    "qud-popup-input": scenario_popup_input,
    "qud-popup-selection": scenario_popup_selection,
    "qud-cooking": scenario_cooking,
    "qud-build-summary": scenario_build_summary,
    "qud-world-generation": scenario_world_generation,
    "qud-look": scenario_look,
    "qud-look-popup": scenario_look_popup,
    "qud-look-modal-retirement": scenario_look_modal_retirement,
    "qud-talk": scenario_talk,
    "qud-talk-rendered": scenario_rendered_talk,
    "qud-talk-classic": scenario_classic_talk,
    "qud-talk-button": scenario_talk_button,
    "qud-talk-nested-popup": scenario_nested_popup,
    "qud-ui-list": scenario_ui_list,
    "qud-pick-actions": scenario_pick_actions,
    "qud-plain-lists": scenario_plain_lists,
    "qud-ui-detail": scenario_ui_detail,
    "qud-embark-choices": scenario_embark_choices,
    "qud-abilities": scenario_abilities,
    "qud-journal-categories": scenario_journal_categories,
    "qud-tutorial": scenario_tutorial,
    "qud-orientation": scenario_orientation,
    "qud-here": scenario_here,
    "qud-cursor": scenario_cursor,
    "qud-book": scenario_book,
    "qud-readouts": scenario_readouts,
    "qud-condition": scenario_condition,
    "qud-coating": scenario_coating,
    "qud-log": scenario_log,
    "qud-tab": scenario_tab,
    "qud-sheet-points": scenario_sheet_points,
    "qud-sheet-points-true-kin": scenario_attribute_points_true_kin,
    "qud-quests": scenario_quests,
    "qud-terminal": scenario_terminal,
}


def build_fixtures() -> dict[str, list[dict[str, Any]]]:
    return {name: scenario(BridgeMirror()) for name, scenario in SCENARIOS.items()}


def write_fixtures(directory: Path = FIXTURES_DIR) -> list[Path]:
    written = []
    for name, datagrams in build_fixtures().items():
        path = directory / f"{name}.phase1.json"
        with path.open("w", encoding="utf-8") as handle:
            json.dump(datagrams, handle, indent=1, ensure_ascii=False)
            handle.write("\n")
        written.append(path)
    return written


# ---------------------------------------------------------------------------
# Self-test: the mirror's datagrams travel through a real socket into the same
# validation path the listener uses, and the checked-in fixtures must match
# the mirror byte for byte.
# ---------------------------------------------------------------------------

def selftest() -> int:
    failures = 0

    def fail(message: str) -> None:
        nonlocal failures
        print(f"FAIL: {message}")
        failures += 1

    # One combined stream exercising every collection kind, sent through a
    # real socket.
    mirror = BridgeMirror("qud-mod:selftest:pid0:random0000000000000000")
    mirror.emit_message("You are struck by lightning!")
    mirror.begin_popup("Really eat the fungus?", "Eat", ["Yes", "No", "Cancel"])
    mirror.update_popup_focus("Yes", 0)   # the emitted baseline, silent
    mirror.update_popup_focus("No", 1)
    mirror.end_popup()
    mirror.begin_popup("How many do you want to drop?", "", [],
                       focus_baseline="input:0")
    mirror.begin_show_popup_input("How many do you want to drop?", "2",
                                  asking_number=True, restrict_chars="",
                                  buttons=submit_cancel_buttons(DEFAULT_POPUP_BINDINGS),
                                  bindings=DEFAULT_POPUP_BINDINGS)
    mirror.update_popup_input("")
    mirror.end_popup()
    cooking = CookingPicker()
    cooking_window = object()
    cooking_rows = [False, False]
    cooking.stage(mirror, cooking_rows, cooking_rows, 2,
                  ["bear jerky", "worm jerky"], [14, 12])
    cooking.expect_popup(COOKING_TITLE, ["Cook with the 0 selected ingredients.",
                                         "bear jerky x14", "worm jerky x12"])
    cooking.claim(mirror, cooking_window, COOKING_TITLE, 3,
                  ["Cook with the 0 selected ingredients.", "bear jerky x14",
                   "worm jerky x12", "Cancel"], 0)
    cooking.poll(mirror, cooking_window, 1)
    cooking.hidden(cooking_window)
    cooking.picked(mirror, -1)
    cooking.close(mirror)
    mirror.emit_look("snapjaw scavenger",
                     "A hunched hominid rummages through the refuse.")
    mirror.begin_popup("A snapjaw.\n\nInjured", "snapjaw\nHostile, Tough", [],
                       look=dict(name="snapjaw", body="A snapjaw.", health="Injured",
                                 attitude="Hostile", difficulty="Tough"))
    mirror.end_popup()
    mirror.begin_talk_page("Mehmet", "Live and drink, friend.",
                           ["What is this place?", "Live and drink."])
    mirror.update_talk_focus("What is this place?", 0)  # silent baseline
    mirror.update_talk_focus("Live and drink.", 1)
    mirror.end_talk()
    mirror.begin_ui_list("main-menu", "Main menu", ["New Game", "Continue"],
                         selected_index=0)
    mirror.update_ui_focus("Continue", 1)
    mirror.end_ui_list()
    mirror.begin_ui_list("embark-module", "choose genotype",
                         ["Mutated Human", "True Kin"], selected_index=0)
    mirror.update_ui_detail(0, "Mutations. Moderate starting attributes")
    mirror.end_ui_list()
    mirror.emit_build_summary(BUILD_SUMMARY_BLOCKS)
    mirror.end_build_summary()
    mirror.emit_tutorial("Press W to walk north.", "cell", "40,12")
    mirror.begin_world_generation(WORLD_GENERATION_QUOTE_LINES, 7)
    mirror.next_world_step("Generating worlds", 40)
    mirror.world_step_progress("Generating rivers")
    mirror.end_world_generation()
    mirror.end_tutorial()
    mirror.emit_orientation(1, compose_ring_body(1, lambda dx, dy: "clear"))
    mirror.emit_here(["chest"])
    mirror.emit_cursor("snapjaw scavenger", compose_bearing(3, -2))
    mirror.emit_book("Message Log", 1, 1, "You take the torch.")
    mirror.emit_vitals("HP 18 of 18.")
    mirror.emit_hints("Abilities: 1: Sprint, off")
    mirror.begin_ui_list("quests", "Quests", QUEST_ROWS, selected_index=1)
    mirror.update_quest(1, quest_canticle())
    mirror.end_ui_list()
    mirror.emit_sheet_points(attribute_points(0, 5, "Mutation", True), True)
    mirror.emit_tab("Skills", 3, 8)
    mirror.emit_sheet_points(skill_points(304), True)
    mirror.begin_terminal("You are no aristocrat. Goodbye.",
                          ["...", "attempt hack"], selected_index=0,
                          footer="Credits: 0  License Tier: 0  Points Used: 0")
    mirror.update_terminal_focus("attempt hack", 1)
    mirror.heartbeat("Stage")
    mirror.send_input("read_collection")

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "selftest.sock")
        server = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        server.bind(path)
        client = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        received: list[dict[str, Any]] = []
        for datagram in mirror.datagrams:
            client.sendto(json.dumps(datagram).encode("utf-8"), path)
            received.append(json.loads(server.recv(1 << 20).decode("utf-8")))
        client.close()
        server.close()

    store = EvidenceStore()
    applied = 0
    expected_kinds = [
        "qud.message.state", "qud.popup.state", "qud.popup.option.state",
        "qud.popup.focus.state", "qud.popup.input.state",
        "qud.popup.input.change.state", "qud.popup.input.controls.state",
        "qud.cooking.state", "qud.cooking.event.state",
        "qud.cooking.selection.state", "qud.cooking.focus.state",
        "qud.look.state", "qud.popup.look.state", "qud.talk.state",
        "qud.talk.option.state", "qud.talk.focus.state",
        "qud.ui-list.state", "qud.ui-focus.state", "qud.ui-detail.state",
        "qud.tutorial.state", "qud.orientation.state", "qud.here.state",
        "qud.build-summary.state",
        "qud.world-generation.progress.state",
        "qud.world-generation.state",
        "qud.cursor.state", "qud.book.state", "qud.vitals.state",
        "qud.hints.state", "qud.tab.state", "qud.terminal.state",
        "qud.terminal.option.state", "qud.terminal.focus.state",
        "qud.terminal.footer.state", "qud.quest.state",
        "qud.skill-points.state", "qud.attribute-points.state",
    ]
    seen_kinds: list[str] = []
    option_counts: list[tuple[str, list[str]]] = []
    for message in received:
        for line in describe(store, message):
            print(line)
            if "INVALID" in line or "rejected" in line:
                failures += 1
        if message.get("type") == "transaction":
            applied += 1
            for operation in message.get("operations", []):
                if operation.get("op") == "replace":
                    kind = operation["collection"]["kind"]
                    seen_kinds.append(kind)
                    if kind.endswith(".option.state"):
                        option_counts.append(
                            (kind, [piece["key"] for piece in operation["pieces"]])
                        )

    for kind in expected_kinds:
        if kind not in seen_kinds:
            fail(f"no datagram carried {kind}")

    # Popup and terminal options carry count, then the authoritative
    # selection triple, then option_0..option_N; talk options carry count then
    # options and ellipsis flags (a conversation page has no authoritative
    # initial selection at Prepare time, so the mod never claims one).
    for kind, keys in option_counts:
        if kind in ("qud.popup.option.state", "qud.terminal.option.state"):
            expected = ["count", "selected_index", "selected_position",
                        "selected_label"]
            expected += [f"option_{i}" for i in range(len(keys) - 4)]
        else:
            expected = ["count"] + [f"option_{i}" for i in range(len(keys) - 3)]
            expected += ["first_is_ellipsis", "sole_is_ellipsis"]
        if keys != expected:
            fail(f"{kind} fields are {keys}, expected {expected}")

    # After the ends, the popup, talk, ui-list, tutorial and world-progress
    # collections must be gone. Beginning the talk also retired the preceding look; the message and orientation collections stay current
    # (a scan lives until
    # movement or the next scan).
    for kind in ("qud.popup.state", "qud.popup.look.state", "qud.popup.option.state", "qud.popup.focus.state",
                 "qud.popup.input.state", "qud.popup.input.change.state",
                 "qud.popup.input.controls.state", "qud.cooking.state",
                 "qud.cooking.event.state", "qud.cooking.selection.state",
                 "qud.cooking.focus.state", "qud.talk.state",
                 "qud.talk.option.state", "qud.talk.focus.state",
                 "qud.ui-list.state", "qud.ui-focus.state", "qud.tutorial.state",
                 "qud.look.state", "qud.world-generation.progress.state",
                 "qud.world-generation.state", "qud.quest.state",
                 "qud.attribute-points.state"):
        if store.collection(kind) is not None:
            fail(f"{kind} survived its end_lifetime")
    for kind in ("qud.message.state", "qud.orientation.state",
                 "qud.tab.state", "qud.skill-points.state", "qud.terminal.state",
                 "qud.terminal.option.state", "qud.terminal.focus.state",
                 "qud.terminal.footer.state"):
        if store.collection(kind) is None:
            fail(f"{kind} is not current after the sample stream")

    # The popup gate is the conversation window's identity, not merely a live
    # talk lifetime. Nested modals emit over talk; the page's own PopupID does
    # not duplicate the talk collection.
    gated = BridgeMirror("qud-mod:selftest:pid0:random1111111111111111")
    gated.begin_talk_page("Mehmet", "Live and drink.", ["Farewell."])
    if gated.begin_popup("page", "", ["Farewell."],
                         popup_id="Conversation:Mehmet") != []:
        fail("the conversation's own popup emitted beside its talk page")
    if gated.begin_popup("nested", "title", ["OK"]) == []:
        fail("nested popup was suppressed while a conversation was live")
    if gated.update_popup_focus("OK", 0) != []:
        fail("focus spoke at open instead of recording a baseline")
    if gated.update_popup_focus("Cancel", 1) == []:
        fail("focus change after the baseline did not emit")

    # The ingredient picker's rendered rows lose their checkbox to the
    # hotkey stripper, which is why the cooking surface reads the game's
    # typed selection.
    checked, unchecked = cooking_menu([True], 2)[1], cooking_menu([False], 2)[1]
    if strip_label(checked) != strip_label(unchecked):
        fail("the rendered checkbox now survives strip_label; revisit BlazonCooking")
    picker = CookingPicker()
    kitchen = BridgeMirror("qud-mod:selftest:pid0:random5555555555555555")
    rows = [False, False, False]
    names = ["bear jerky", "beetle jerky", "worm jerky"]
    popup = object()
    picker.stage(kitchen, rows, rows, 2, names, [14, 15, 12])
    labels = [strip_label(text) for text in cooking_menu(rows, 2)] + ["Cancel"]
    picker.expect_popup(COOKING_TITLE, labels[:4])
    if not picker.claim(kitchen, popup, COOKING_TITLE, 4, labels, 0)[0]:
        fail("the staged picker window was not claimed")
    for row in (1, 2, 3):
        picker.hidden(popup)
        picker.picked(kitchen, row)
        rows[row - 1] = True
        sent = picker.stage(kitchen, rows, rows, 2, names, [14, 15, 12])
        picker.expect_popup(COOKING_TITLE, labels[:4])
        picker.claim(kitchen, popup, COOKING_TITLE, 4, labels, row)
    state = {piece["key"]: piece["value"] for piece in sent[0]["operations"][1]["pieces"]}
    event = {piece["key"]: piece["value"] for piece in sent[1]["operations"][1]["pieces"]}
    if [state.get(f"checked_{i}", {}).get("integer") for i in range(3)] != [1, 1, 1] \
            or state["selected_count"]["integer"] != 3 \
            or state["over_limit"]["integer"] != 1 \
            or state["excess"]["integer"] != 1 \
            or state["selected_names"]["text"] != "bear jerky, beetle jerky, worm jerky":
        fail(f"cooking state does not carry the typed selection: {state}")
    if event["event"]["integer"] != COOKING_EVENT_SELECTED_OVER_LIMIT \
            or event["name"]["text"] != "worm jerky":
        fail(f"the third selection was not reported over the limit: {event}")
    picker.hidden(popup)
    picker.picked(kitchen, 0)
    refused = picker.stage(kitchen, rows, rows, 2, names, [14, 15, 12])
    if len(refused) != 2 or refused[1]["operations"][1]["pieces"][0]["value"]["integer"] \
            != COOKING_EVENT_COOK_REFUSED:
        fail("a refused Cook over the limit did not say so")
    picker.expect_popup(COOKING_TITLE, labels[:4])
    if not picker.claim(kitchen, popup, COOKING_TITLE, 4, labels, 3)[1]:
        fail("the selection a refused Cook returns to was not announced")
    if picker.claim(kitchen, object(), COOKING_TITLE, 4, labels, 0)[0]:
        fail("a window nobody staged was claimed")
    picker.hidden(popup)
    picker.picked(kitchen, 3)
    rows[2] = False
    picker.stage(kitchen, rows, rows, 2, names, [14, 15, 12])
    picker.expect_popup(COOKING_TITLE, labels[:4])
    picker.claim(kitchen, popup, COOKING_TITLE, 4, labels, 3)
    picker.hidden(popup)
    if picker.picked(kitchen, 0) == [] or kitchen._cooking_number != 0:
        fail("Cook within the limit did not end the cooking lifetime")
    mismatched = CookingPicker()
    odd = BridgeMirror("qud-mod:selftest:pid0:random6666666666666666")
    odd_rows = [False]
    mismatched.stage(odd, odd_rows, odd_rows, 2, ["bear jerky"], [14])
    claimed, sent = mismatched.claim(odd, popup, COOKING_TITLE, 3,
                                     ["Cook", "a", "b", "Cancel"], 0)
    if claimed or odd._cooking_number != 0 or not mismatched.refused \
            or any(kind != "qud.cooking.state"
                   for datagram in odd.datagrams
                   for kind in (operation["collection"]["kind"]
                                for operation in datagram["operations"]
                                if operation["op"] == "replace")):

        fail("a window that does not match the staged rows must fall back to the popup")

    # Stable world-progress lifetime: repeats update numeric state, blank
    # padding stays silent, and leaving the view retires the collection.
    progress = BridgeMirror("qud-mod:selftest:pid0:random1212121212121212")
    progress.begin_world_generation(WORLD_GENERATION_QUOTE_LINES, 7)
    opened = progress.next_world_step("Generating worlds", 40)
    repeated = progress.world_step_progress("Generating rivers")
    repeated += progress.world_step_progress("Generating rivers")
    if not opened or len(repeated) != 2:
        fail("world progress did not emit typed step and repeated count updates")
    lifetime_ids = {
        operation["collection"]["lifetime"]["id"]
        for datagram in opened + repeated
        for operation in datagram["operations"]
        if operation.get("op") == "replace"
    }
    if len(lifetime_ids) != 1:
        fail("world progress replacements did not keep one stable lifetime")
    before_padding = len(progress.datagrams)
    if progress.world_step_progress(" ") != [] \
            or len(progress.datagrams) != before_padding:
        fail("blank world-progress padding emitted")
    if progress.end_world_generation() == []:
        fail("leaving world progress did not retire its lifetime")

    # The authoritative selection is the baseline at emission: polling the
    # selection back is silent, and an early move - before any poll - speaks
    # instead of being swallowed (the popup 44/45 regression).
    selected = BridgeMirror("qud-mod:selftest:pid0:random4444444444444444")
    sent = selected.begin_popup("A dagger lies here.", "",
                                ["look", "get", "equip (auto)"],
                                selected_index=1)
    pieces = sent[-1]["operations"][1]["pieces"]
    triple = {piece["key"]: piece["value"] for piece in pieces[:4]}
    if triple.get("selected_index", {}).get("integer") != 1 \
            or triple.get("selected_position", {}).get("integer") != 2 \
            or triple.get("selected_label", {}).get("text") != "get":
        fail("popup options do not carry the authoritative selection triple")
    if selected.update_popup_focus("get", 1) != []:
        fail("polling the emitted selection back must stay silent")
    if selected.update_popup_focus("look", 0) == []:
        fail("an early move off the authoritative baseline was swallowed")
    selected.end_popup()
    if selected.begin_popup("Name your character.", "", [],
                            focus_baseline="input:0") == []:
        fail("an input-field popup must still emit its body")
    if selected.update_popup_focus("OK", 1) == []:
        fail("the first move off an input field must speak")

    # Semantic list lifecycle: baseline at emission, change-only focus, and
    # end-then-begin on another list.
    lists = BridgeMirror("qud-mod:selftest:pid0:random5555555555555555")
    if lists.begin_ui_list("main-menu", "Main menu", ["New Game", "Continue"]) == []:
        fail("a semantic list did not emit")
    if lists.update_ui_focus("New Game", 0) != []:
        fail("the list's emitted selection must be its focus baseline")
    if lists.update_ui_focus("Continue", 1) == []:
        fail("a list focus change did not emit")
    rebuilt = lists.begin_ui_list("main-menu", "Main menu extras", ["Help"])
    if not any(operation.get("op") == "end_lifetime"
               for datagram in rebuilt
               for operation in datagram.get("operations", [])):
        fail("beginning another list must end the previous lifetime first")
    if lists.begin_ui_list("main-menu", "Main menu", []) != []:
        fail("an empty list must not emit")

    # Character-sheet tab lifecycle: 1-based positions, end-then-begin on a
    # change, invalid state suppressed, and explicit retirement.
    tabs = BridgeMirror("qud-mod:selftest:pid0:random9999999999999999")
    if tabs.emit_tab("Equipment", 1, 8) == []:
        fail("the opening character-sheet tab did not emit")
    changed = tabs.emit_tab("Skills", 3, 8)
    if not any(operation.get("op") == "end_lifetime"
               for datagram in changed
               for operation in datagram.get("operations", [])):
        fail("changing tabs must end the previous lifetime first")
    if tabs.emit_tab("Skills", 0, 8) != []:
        fail("an invalid tab position must not emit")
    if tabs.end_tab() == []:
        fail("leaving the character sheet must retire its tab")

    # CyberneticsTerminalScreen: the rendered text row is separate from the
    # actionable options, so the opening option selection is authoritative and
    # focus is change-only; a screen transition is end-then-begin and leaving
    # the game view retires the whole terminal lifetime.
    terminal = BridgeMirror("qud-mod:selftest:pid0:random1212121212121212")
    terminal_body = "Welcome, Aristocrat, to a becoming nook."
    terminal_options = ["Learn About Cybernetics", "Install Cybernetics"]
    opened = terminal.begin_terminal(
        terminal_body,
        terminal_options,
        selected_index=0,
        footer="Credits: 1  License Tier: 2  Points Used: 0",
    )
    if len(opened) != 3:
        fail("terminal open must emit state, option and footer collections")
    option_pieces = opened[1]["operations"][1]["pieces"]
    option_triple = {piece["key"]: piece["value"] for piece in option_pieces[:4]}
    if option_triple.get("selected_index", {}).get("integer") != 0 \
            or option_triple.get("selected_position", {}).get("integer") != 1 \
            or option_triple.get("selected_label", {}).get("text") != "Learn About Cybernetics":
        fail("terminal options do not carry the translated selected option")
    if terminal.observe_terminal_row(terminal_body, terminal_options, 1) != []:
        fail("terminal focus polled at its opening option must stay silent")
    body_focus = terminal.observe_terminal_row(terminal_body, terminal_options, 0)
    if body_focus == []:
        fail("terminal body-row focus did not emit")
    else:
        body_focus_values = {
            piece["key"]: piece["value"]
            for piece in body_focus[0]["operations"][1]["pieces"]
        }
        if body_focus_values.get("label", {}).get("text") != terminal_body \
                or body_focus_values.get("index", {}).get("integer") != -1:
            fail("terminal body row did not keep its distinct -1 identity")
    if terminal.observe_terminal_row(terminal_body, terminal_options, 0) != []:
        fail("terminal body-row focus did not deduplicate")
    if terminal.observe_terminal_row(terminal_body, terminal_options, 1) == []:
        fail("returning from the body row to option 0 did not emit")
    if terminal.observe_terminal_row(terminal_body, terminal_options, 1) != []:
        fail("terminal option-0 focus did not deduplicate after the return")
    changed = terminal.begin_terminal("You are no aristocrat. Goodbye.", ["..."])
    if not any(operation.get("op") == "end_lifetime"
               for datagram in changed
               for operation in datagram.get("operations", [])):
        fail("terminal screen transition must end the previous lifetime first")
    if terminal.end_terminal() == []:
        fail("leaving the terminal screen must retire the terminal lifetime")

    # Typed tree/attribute label composition, mirrored string for string.
    if (category_label("Physical mutations", 1)
            != "Physical mutations, expanded, 1 option"):
        fail("a category row did not carry expanded state and count")
    if (mutation_label("Carapace", 3, 0)
            != "Carapace, 3 points, not selected"):
        fail("a mutation row did not carry cost and selection")
    if (mutation_label("Adrenal Control", -1, 2)
            != "Adrenal Control, -1 point, 2 selected"):
        fail("mutation point grammar or multi-selection drifted")
    if cybernetics_label("none", True) != "none, selected":
        fail("a cybernetics row did not carry selection")
    if attribute_label("Agility", 18, 2) != "Agility: 18, 2 points to raise":
        fail("an attribute row did not carry value and raise cost")
    if (embark_points_heading("choose attributes", 4)
            != "choose attributes, 4 points remaining"):
        fail("Embark points remaining left the heading")

    # Tutorial dedupe and retire.
    coach = BridgeMirror("qud-mod:selftest:pid0:random6666666666666666")
    if coach.emit_tutorial("Walk left by pressing A.", "cell", "24,11") == []:
        fail("a new tutorial instruction did not emit")
    if coach.emit_tutorial("Walk left by pressing A.", "cell", "24,11") != []:
        fail("the tutorial repaint loop was not deduplicated")
    if coach.emit_tutorial("Walk left by pressing A.", "object", "door") == []:
        fail("the same instruction on a new target is a new instance")
    if coach.end_tutorial() == []:
        fail("clearing the highlight must retire the tutorial instance")

    # Orientation: the perimeter order and ring-1 labels are load-bearing.
    if [direction_label(dx, dy) for dx, dy in ring_perimeter(1)] \
            != list(RING_ONE_LABELS):
        fail("ring 1 is not NW, N, NE, E, SE, S, SW, W")
    for ring in (2, 3):
        perimeter = ring_perimeter(ring)
        if len(perimeter) != 8 * ring or len(set(perimeter)) != 8 * ring:
            fail(f"ring {ring} perimeter is not {8 * ring} distinct cells")
        if max(max(abs(dx), abs(dy)) for dx, dy in perimeter) != ring \
                or min(max(abs(dx), abs(dy)) for dx, dy in perimeter) != ring:
            fail(f"ring {ring} contains cells off its Chebyshev radius")
    scans = BridgeMirror("qud-mod:selftest:pid0:random7777777777777777")
    scans.emit_orientation(1, compose_ring_body(1, lambda dx, dy: "clear"))
    moved = scans.reset_orientation()
    if [operation["op"] for datagram in moved
            for operation in datagram["operations"]] != ["end_lifetime"]:
        fail("movement must retire the scan silently, nothing more")

    # Title-only popups (PickOption puts the prompt in the title with no
    # message): the emitted body falls back to the stripped title, and the
    # title field still travels; a nonempty body is never replaced.
    titled = BridgeMirror("qud-mod:selftest:pid0:random3333333333333333")
    sent = titled.begin_popup("", "Sell which item?", ["a dagger", "Cancel"])
    pieces = sent[0]["operations"][1]["pieces"]
    if pieces[0]["key"] != "body" or pieces[0]["value"]["text"] != "Sell which item?":
        fail("title-only popup body did not fall back to the title")
    if len(pieces) < 2 or pieces[1]["key"] != "title" \
            or pieces[1]["value"]["text"] != "Sell which item?":
        fail("title-only popup no longer carries its title field")
    titled.end_popup()
    sent = titled.begin_popup("A body.", "A title", [])
    if sent[-1]["operations"][1]["pieces"][0]["value"]["text"] != "A body.":
        fail("a nonempty popup body must not be replaced by the title")

    # A resync restating the live instances must apply cleanly and precede
    # the input datagram.
    resyncs = [m for m in received
               if m.get("type") == "transaction" and m.get("resync") is True]
    if len(resyncs) != 1:
        fail(f"expected exactly one resync before the input, saw {len(resyncs)}")

    # The checked-in fixtures are the mirror's own output.
    for name, datagrams in build_fixtures().items():
        path = FIXTURES_DIR / f"{name}.phase1.json"
        try:
            with path.open(encoding="utf-8") as handle:
                on_disk = json.load(handle)
        except FileNotFoundError:
            fail(f"{path} is missing; regenerate with --write-fixtures")
            continue
        if on_disk != datagrams:
            fail(f"{path} does not match the mirror; regenerate with --write-fixtures")

    # Negative case: a replace without complete=true must be rejected.
    bad_mirror = BridgeMirror("qud-mod:selftest:pid0:random2222222222222222")
    bad_message = bad_mirror.emit_message("bad")[0]
    del bad_message["operations"][1]["collection"]["complete"]
    bad_lines = describe(EvidenceStore(), bad_message)
    for line in bad_lines:
        print(line)
    if not any("INVALID" in line for line in bad_lines):
        fail("incomplete replace was not rejected")

    if failures == 0:
        print(f"selftest: all pass ({applied} transactions, "
              f"{len(expected_kinds)} collection kinds, behaviours, fixtures, "
              f"resync, negative case)")
        return 0
    print(f"selftest: {failures} failure(s)")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("socket", nargs="?", default="/tmp/blazon/qud.sock",
                        help="Unix datagram socket path to bind")
    parser.add_argument("--selftest", action="store_true",
                        help="validate the mirror's datagrams and exit")
    parser.add_argument("--write-fixtures", action="store_true",
                        help="regenerate blazon/fixtures/qud-*.phase1.json and exit")
    args = parser.parse_args()
    if args.write_fixtures:
        for path in write_fixtures():
            print(f"wrote {path}")
        return 0
    if args.selftest:
        return selftest()
    try:
        listen(args.socket)
    except KeyboardInterrupt:
        print("bye")
    return 0


if __name__ == "__main__":
    sys.exit(main())
