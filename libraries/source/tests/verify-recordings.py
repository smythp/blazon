"""Check the recording scenario's encoded messages with the existing staged validator.

No receiver, store, Reader, transport or speech is started here.
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from blazon_source_validator import (  # noqa: E402
    validate_transaction_envelope, validate_operation_header,
    validate_operation_pieces, validate_piece_base, validate_replacement_member,
)


def valid(problem):
    if problem is not None:
        raise AssertionError(problem)


attempts = [line.split("\t", 1) for line in Path(sys.argv[1]).read_text().splitlines()
            if line.startswith(("Accepted\t", "Refused\t"))]
assert [status for status, _ in attempts] == ["Accepted"] * 4 + ["Refused", "Accepted", "Accepted"]
messages = [json.loads(message) for _, message in attempts]
for message in messages:
    valid(validate_transaction_envelope(message))
    for index, operation in enumerate(message["operations"]):
        valid(validate_operation_header(operation, index=index))
        if operation["op"] == "end_lifetime":
            continue
        valid(validate_operation_pieces(operation, index=index))
        seen = set()
        for member_index, piece in enumerate(operation["pieces"]):
            valid(validate_piece_base(piece, index=index, member_index=member_index))
            if operation["op"] == "replace":
                valid(validate_replacement_member(
                    piece, collection_id=operation["collection"]["id"],
                    previous_member_ids=seen, index=index, member_index=member_index))
                seen.add(piece["id"])

assert [message["sequence"] for message in messages] == [1, 2, 3, 4, 5, 5, 6]
assert [op["op"] for op in messages[3]["operations"]] == ["upsert", "replace", "replace"]
body = messages[0]["operations"][1]
updated_body = messages[1]["operations"][1]
focus = messages[2]["operations"][1]
assert body["collection"]["id"] == updated_body["collection"]["id"]
assert [piece["key"] for piece in updated_body["pieces"]] == ["title", "body"]
assert focus["collection"]["id"] != body["collection"]["id"]
assert focus["collection"]["lifetime"] == body["collection"]["lifetime"]
progress, description = messages[3]["operations"][1:]
assert progress["collection"]["id"] != description["collection"]["id"]
assert progress["collection"]["lifetime"] == description["collection"]["lifetime"]
assert progress["collection"]["lifetime"] != body["collection"]["lifetime"]
assert messages[-2]["operations"] == [{"op": "end_lifetime", "lifetime": body["collection"]["lifetime"]}]
assert messages[-1]["operations"] == [{"op": "end_lifetime", "lifetime": progress["collection"]["lifetime"]}]
print("PASS: all seven recording attempts pass the canonical staged validator and scenario shape checks.")
