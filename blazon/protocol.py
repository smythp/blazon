"""Small Phase 1 protocol vocabulary shared by Reader and Speaker."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Mapping

# The draft-1 schema literal has one authority: the packaged receiver-shape
# definitions the store validates every transaction against. Re-exported
# here for Reader, Speaker and the tools; no second spelling in production.
from blazon_source_validator.protocol import SCHEMA as SCHEMA

# A transaction of this schema may carry an optional boolean "resync". Its state
# operations apply exactly like any other transaction's; what it does not do is
# make anything speak. A Source sends one before every input datagram,
# re-emitting the instances it still holds under their existing ids and content,
# so a runtime that started under a running game reconverges with what is
# already on screen instead of waiting for the screen to change. A run this
# store has not seen takes a resync as its baseline, as it would any complete
# replace. A resync reports no transition, so it evaluates no occurrences and
# raises no automatic trigger; only the literal true suppresses evaluation,
# because a mistyped flag should leave Blazon speaking rather than silence it.

# Delivery actions the speaker's queue understands. "interrupt" stops the
# current utterance and drops everything queued; "queue" waits behind
# everything; "drop" is skipped while the speaker is busy; the "_no_repeat"
# variants are refused while identical speech is current or last queued.
# "supplant" cancels earlier queued or speaking utterances in its category,
# then waits behind other categories. A new turn's log batch replaces the
# previous one, and a new step's underfoot name replaces the previous step's.
# Coach marks and popups keep their place.
DELIVERY_ACTIONS = frozenset(
    {"interrupt", "interrupt_no_repeat", "queue", "queue_no_repeat", "drop",
     "supplant"}
)


class ProtocolError(ValueError):
    pass


class TerminalStatus(StrEnum):
    SPOKEN = "spoken"
    CANCELLED = "cancelled"
    SILENCED = "silenced"
    REJECTED = "rejected"


@dataclass(frozen=True)
class Command:
    id: str
    verb: str
    generation: int
    target: str = "reader"
    source_run: str | None = None
    category: str | None = None

    def __post_init__(self) -> None:
        _nonempty(self.id, "command.id")
        _nonempty(self.verb, "command.verb")
        if self.source_run is not None:
            _nonempty(self.source_run, "command.source_run")
        if self.category is not None:
            _nonempty(self.category, "command.category")
        if self.generation < 0:
            raise ProtocolError("command.generation must be non-negative")


@dataclass(frozen=True)
class Lineage:
    source_run: str | None
    source_sequences: tuple[int, ...]
    source_transactions: tuple[str, ...]
    contributing_pieces: tuple[str, ...]
    structure: tuple[str, ...]
    voice_map: str
    voice_rule: str
    command_id: str | None
    trigger_id: str | None
    batch_id: str
    utterance_id: str
    cancellation_generation: int | None
    checkpoint_id: str | None = None
    terminal_status: TerminalStatus | None = None
    terminal_reason: str | None = None

    def terminal(self, status: TerminalStatus, reason: str | None = None) -> Lineage:
        return replace(self, terminal_status=status, terminal_reason=reason)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_run": self.source_run,
            "source_sequences": list(self.source_sequences),
            "source_transactions": list(self.source_transactions),
            "contributing_pieces": list(self.contributing_pieces),
            "structure": list(self.structure),
            "voice_map": self.voice_map,
            "voice_rule": self.voice_rule,
            "command_id": self.command_id,
            "trigger_id": self.trigger_id,
            "batch_id": self.batch_id,
            "utterance_id": self.utterance_id,
            "cancellation_generation": self.cancellation_generation,
            "checkpoint_id": self.checkpoint_id,
            "terminal_status": (
                self.terminal_status.value if self.terminal_status is not None else None
            ),
            "terminal_reason": self.terminal_reason,
        }


@dataclass(frozen=True)
class UtteranceIntent:
    text: str
    delivery: str
    category: str
    semantic_key: str
    explicit: bool
    lineage: Lineage

    def __post_init__(self) -> None:
        _nonempty(self.text, "utterance.text")
        _nonempty(self.category, "utterance.category")
        _nonempty(self.semantic_key, "utterance.semantic_key")
        if self.delivery not in DELIVERY_ACTIONS:
            raise ProtocolError(f"unsupported delivery action {self.delivery!r}")
        if self.explicit and self.lineage.command_id is None:
            raise ProtocolError("explicit utterance requires command_id")
        if not self.explicit and self.lineage.trigger_id is None:
            raise ProtocolError("automatic utterance requires trigger_id")

    def as_message(self) -> dict[str, Any]:
        return {
            "type": "utterance",
            "text": self.text,
            "delivery": self.delivery,
            "category": self.category,
            "semantic_key": self.semantic_key,
            "explicit": self.explicit,
            "command_id": self.lineage.command_id,
            "trigger_id": self.lineage.trigger_id,
            "batch_id": self.lineage.batch_id,
            "utterance_id": self.lineage.utterance_id,
            "cancellation_generation": self.lineage.cancellation_generation,
            "trace": self.lineage.as_dict(),
        }


@dataclass(frozen=True)
class TerminalOutcome:
    status: TerminalStatus
    utterance_id: str
    batch_id: str
    command_id: str | None
    trigger_id: str | None
    cancellation_generation: int | None = None
    reason: str | None = None

    def as_message(self) -> dict[str, Any]:
        return {
            "type": "terminal",
            "status": self.status.value,
            "utterance_id": self.utterance_id,
            "batch_id": self.batch_id,
            "command_id": self.command_id,
            "trigger_id": self.trigger_id,
            "cancellation_generation": self.cancellation_generation,
            "reason": self.reason,
        }

    @classmethod
    def from_message(cls, message: Mapping[str, Any]) -> TerminalOutcome:
        if message.get("type") != "terminal":
            raise ProtocolError("expected terminal outcome")
        try:
            status = TerminalStatus(message.get("status"))
        except ValueError as error:
            raise ProtocolError(
                f"unknown terminal status {message.get('status')!r}"
            ) from error
        generation = message.get("cancellation_generation")
        if generation is not None and (
            not isinstance(generation, int) or isinstance(generation, bool) or generation < 0
        ):
            raise ProtocolError("cancellation_generation must be non-negative")
        return cls(
            status=status,
            utterance_id=_nonempty(message.get("utterance_id"), "utterance_id"),
            batch_id=_nonempty(message.get("batch_id"), "batch_id"),
            command_id=_optional_string(message.get("command_id"), "command_id"),
            trigger_id=_optional_string(message.get("trigger_id"), "trigger_id"),
            cancellation_generation=generation,
            reason=_optional_string(message.get("reason"), "reason"),
        )


def _nonempty(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ProtocolError(f"{name} must be a nonempty string")
    return value


def _optional_string(value: Any, name: str) -> str | None:
    if value is None:
        return None
    return _nonempty(value, name)
