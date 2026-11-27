"""Feed the exact accepted C# startup bytes to the production Reader/Qud maps."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("source_example_runner", ROOT / "libraries/source/example/run.py")
example = importlib.util.module_from_spec(spec)
spec.loader.exec_module(example)
from blazon.map_loader import load_map
from blazon.observation import ObservationSession, SessionMetadata
from blazon.protocol import SCHEMA
from blazon.reader import Reader
from blazon.runtime import RuntimeCoordinator
from blazon.speaker import LogBackend, SpeakerServer


def verify(path):
    lines = Path(path).read_text().splitlines()
    lines = lines[lines.index("#startup") + 1:lines.index("#groups")]
    accepted = [json.loads(line.split("\t", 1)[1]) for line in lines if line.startswith("Accepted\t")]
    with tempfile.TemporaryDirectory(prefix="blazon-source-startup-reader-") as directory:
        backend = LogBackend()
        speaker = SpeakerServer(Path(directory) / "speaker.sock", backend)
        speaker.start()
        events = example.Events()
        coordinator = RuntimeCoordinator(Reader(tuple(load_map(p) for p in sorted((ROOT / "blazon/maps/qud").glob("*.json")))),
            speaker.socket_path, source_timeout=0.2,
            observation=ObservationSession(SessionMetadata(target="qud-mod", game="qud", build_id="test", source_version=SCHEMA),
                root=Path(directory) / "observation", diagnostics=events, session_id="source-startup-test"))
        try:
            for message in accepted:
                coordinator.handle(message)
                if message["type"] == "transaction":
                    receipt = events.wait(type="source_transaction", transaction_id=message["transaction_id"])
                    assert receipt["status"] == "applied", receipt
                    if not message.get("resync") and any(op["op"] == "replace" for op in message["operations"]):
                        events.wait(type="utterance_terminal", trigger_id=message["transaction_id"])
                else:
                    if message["action"] == "stop":
                        events.wait(type="stop_completed", stop_id="stop:" + message["input_id"])
                    else:
                        events.wait(type="command_terminal", command_id="command:" + message["input_id"])
            spoken = [record["text"] for record in backend.records]
            assert spoken == ["Main menu. New Game, 1 of 5", "Main menu extras. Redeem Code, 1 of 4",
                "Modding Toolkit", "Modding Toolkit", "Main menu extras. Modding Toolkit, 2 of 4",
                "Main menu extras. Modding Toolkit, 2 of 4", "Main menu extras. Modding Toolkit, 2 of 4",
                "Main menu. New Game, 1 of 5", "Main menu. New Game, 1 of 5"], spoken
            assert not [e for e in events.events if e["type"] in {"runtime_error", "input_error"}]
            print("PASS: production C# startup bytes yield all nine expected Qud Reader utterances, with no stale focus after end/reopen.")
        finally:
            coordinator.close()
            speaker.close()


if __name__ == "__main__":
    verify(sys.argv[1])
