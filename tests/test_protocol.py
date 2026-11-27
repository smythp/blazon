from __future__ import annotations

import unittest

from blazon.protocol import TerminalOutcome, TerminalStatus


class TerminalOutcomeTests(unittest.TestCase):
    def test_all_terminal_states_round_trip_without_collapsing(self) -> None:
        for status in TerminalStatus:
            original = TerminalOutcome(
                status=status,
                utterance_id="utterance:1",
                batch_id="batch:1",
                command_id="command:1",
                trigger_id=None,
                cancellation_generation=4,
                reason=f"reason-{status.value}",
            )
            parsed = TerminalOutcome.from_message(original.as_message())
            self.assertEqual(parsed, original)


if __name__ == "__main__":
    unittest.main()
