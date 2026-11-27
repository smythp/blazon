"""Deterministic Phase 1 fixture demonstration through the Speaker socket."""

from __future__ import annotations

import argparse
import json
import tempfile
import time
from pathlib import Path

from .map_loader import load_map
from .protocol import Command
from .reader import Reader
from .speaker import (
    LogBackend,
    SpeakerClient,
    SpeakerServer,
    SpeechDispatcherBackend,
)


ROOT = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--speak", action="store_true", help="use speech-dispatcher instead of log"
    )
    args = parser.parse_args(argv)
    with (ROOT / "fixtures" / "xeen-character-info.phase1.json").open(
        encoding="utf-8"
    ) as handle:
        transaction = json.load(handle)
    reader = Reader(load_map(ROOT / "maps" / "world-of-xeen" / "character-info.json"))
    reader.apply_transaction(transaction)
    backend = SpeechDispatcherBackend() if args.speak else LogBackend()
    with tempfile.TemporaryDirectory() as directory:
        socket_path = Path(directory) / "speaker.sock"
        with SpeakerServer(socket_path, backend):
            intent = reader.read(
                Command("command:demo-read", "read_collection", time.monotonic_ns())
            ).intent
            assert intent is not None
            with SpeakerClient(
                socket_path, required_actions=frozenset({intent.delivery})
            ) as client:
                accepted, outcome = client.send(intent)
        trace = reader.terminal(intent, outcome)
    print(intent.text)
    print(json.dumps({"accepted": accepted["accepted"], "trace": trace.as_dict()}, sort_keys=True))


if __name__ == "__main__":
    main()
