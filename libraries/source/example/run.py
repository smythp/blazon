#!/usr/bin/env python3
"""Compile a real C# Source and exercise it through private sockets and the real Reader.

No installed game, global map discovery, shared Speaker or audible playback.
The receiver is explicitly restarted while the same C# producer remains alive.
"""
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from blazon.map_loader import load_map
from blazon.reader import Reader
from blazon.runtime import RuntimeCoordinator
from blazon.observation import ObservationSession, SessionMetadata
from blazon.protocol import SCHEMA
from blazon.speaker import LogBackend, SpeakerServer


class Events:
    def __init__(self):
        self.events = []
        self.condition = threading.Condition()

    def __call__(self, event):
        with self.condition:
            self.events.append(dict(event))
            self.condition.notify_all()

    def wait(self, **fields):
        deadline = time.monotonic() + 5
        with self.condition:
            while True:
                for event in self.events:
                    if all(event.get(k) == v for k, v in fields.items()):
                        return event
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"Missing event {fields}: {self.events}")
                self.condition.wait(remaining)


def main():
    with tempfile.TemporaryDirectory(prefix="blazon-source-example-") as directory:
        work = Path(directory)
        executable = work / "SourceExample.exe"
        sources = [HERE / "Program.cs", *sorted((HERE.parent).glob("*.cs")),
                   *sorted((ROOT / "libraries/codec/src").glob("*.cs")), ROOT / "libraries/unix-datagram/Contract.cs"]
        subprocess.run(["mcs", "-sdk:4.8", "-langversion:7", "-out:" + str(executable), *map(str, sources)], check=True, timeout=60)
        backend = LogBackend()
        speaker = SpeakerServer(work / "speaker.sock", backend)
        speaker.start()
        maps = tuple(load_map(HERE / "maps" / (name + ".json")) for name in ("focus", "body", "alternate"))
        receiver = None
        coordinator = None
        producer = None
        generation = 0
        path = work / "source.sock"
        all_events = []
        try:
            def restart():
                nonlocal receiver, coordinator, events, reader, generation
                if coordinator is not None:
                    coordinator.close()
                    all_events.extend(events.events)
                if receiver is not None:
                    receiver.close()
                    path.unlink()
                receiver = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                receiver.bind(str(path))
                receiver.setblocking(False)
                generation += 1
                events = Events()
                reader = Reader(maps)
                coordinator = RuntimeCoordinator(reader, speaker.socket_path, source_timeout=0.2,
                    observation=ObservationSession(SessionMetadata(target="source-example", game="example", build_id="1", source_version=SCHEMA),
                        root=work / "observation", diagnostics=events, session_id=f"example:{generation}"))

            events = reader = None
            restart()
            producer = subprocess.Popen(["mono", str(executable), str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

            def line():
                assert select.select([producer.stdout], [], [], 5)[0], "producer did not respond"
                answer = producer.stdout.readline().strip()
                assert answer, f"producer exited: {producer.poll()}"
                return answer

            assert line() == "ready"
            def command(text, expected, speech=None):
                before = len(backend.records)
                producer.stdin.write(text + "\n")
                producer.stdin.flush()
                assert line() == expected, text
                datagrams = []
                while receiver is not None:
                    try:
                        datagrams.append(json.loads(receiver.recv(1048576)))
                    except BlockingIOError:
                        break
                for message in datagrams:
                    coordinator.handle(message)
                    if message["type"] == "transaction":
                        event = events.wait(type="source_transaction", transaction_id=message["transaction_id"])
                        assert event["status"] == "applied", event
                        if not message.get("resync") and any(op["op"] == "replace" for op in message["operations"]):
                            events.wait(type="utterance_terminal", trigger_id=message["transaction_id"])
                    elif message["type"] == "input":
                        if message["action"] == "stop":
                            events.wait(type="stop_completed", stop_id="stop:" + message["input_id"])
                        else:
                            events.wait(type="command_terminal", command_id="command:" + message["input_id"])
                spoken = [record["text"] for record in backend.records[before:]]
                assert spoken == ([] if speech is None else [speech]), (text, spoken)
                print(f"{text}: {speech or 'silent'}")
                return datagrams

            opened = command("open", "Accepted", "The northern road is open.")
            original_id = opened[0]["operations"][1]["collection"]["id"]
            updated = command("replace", "Accepted", "The northern road is closed.")
            assert updated[0]["operations"][1]["collection"]["id"] == original_id
            assert [p["key"] for p in updated[0]["operations"][1]["pieces"]] == ["body"]
            command("focus", "Accepted", "South")
            assert reader.store.collection("example.body") is not None and reader.store.collection("example.focus") is not None, "focus must retain body"
            command("read", "Accepted/Accepted", "South")
            command("stop", "Accepted/Accepted")
            command("end", "Accepted")
            assert reader.store.collection("example.body") is None and reader.store.collection("example.focus") is None, "end must retire body and focus"
            reopened = command("open", "Accepted", "The northern road is open.")
            assert reopened[0]["operations"][1]["collection"]["id"] != original_id
            # Refuse an attempted kind change with the receiver actually absent.
            # The accepted body must survive and recover into a fresh Reader.
            receiver.close()
            receiver = None
            path.unlink()
            command("kind", "Refused")
            restart()
            retained = command("read", "Accepted/Accepted", "The northern road is open.")
            assert [op["collection"]["kind"] for op in retained[0]["operations"] if op["op"] == "replace"] == ["example.body"]
            command("kind", "Accepted", "The southern road is open.")
            restart()
            recovery = command("read", "Accepted/Accepted", "The southern road is open.")
            assert recovery[0]["resync"] is True
            assert [op["collection"]["kind"] for op in recovery[0]["operations"] if op["op"] == "replace"] == ["example.alternate"]
            command("end", "Accepted")
            command("close", "closed:0")
            assert path.exists(), "Source must never unlink the receiver"
            assert producer.wait(timeout=5) == 0
            all_events.extend(events.events)
            assert not [e for e in all_events if e["type"] in {"runtime_error", "input_error"}]
            print("PASS: real C# sender, private receiver restart, EvidenceStore, Reader, explicit maps and log Speaker.")
        finally:
            if producer is not None and producer.poll() is None:
                producer.kill()
                producer.wait(timeout=5)
            if coordinator is not None:
                coordinator.close()
            if receiver is not None:
                receiver.close()
            speaker.close()


if __name__ == "__main__":
    main()
