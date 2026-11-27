from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
from pathlib import Path

from blazon.map_loader import load_map
from blazon.protocol import TerminalStatus
from blazon.reader import Reader
from blazon.runtime import RuntimeCoordinator
from blazon.speaker import CapabilityError, SpeakerClient, SpeakerServer
from tests.test_runtime import Diagnostics, MAP_PATH
from tests.test_speaker import BlockingBackend, request


class QueuedStatusTests(unittest.TestCase):
    def test_operator_confirmation_waits_for_current_notice(self):
        backend = BlockingBackend()
        diagnostics = Diagnostics()
        with tempfile.TemporaryDirectory() as directory:
            with SpeakerServer(
                Path(directory) / "speaker.sock",
                backend,
                generation_clock=lambda: 0,
            ) as server:
                runtime = RuntimeCoordinator(
                    Reader(load_map(MAP_PATH)), server.socket_path,
                    diagnostics=diagnostics, status_delivery="queue",
                )
                try:
                    notice = server.controller.deliver(replace(
                        request("Work complete.", utterance="event:1"),
                        category="cultist.event", delivery="queue",
                    ))
                    self.assertTrue(backend.started.wait(1))
                    runtime.handle({"type": "input", "action": "mark",
                                    "source_run": "cultist-test", "input_id": "mark:1"})
                    self.assertEqual(backend.stops, 0)
                    self.assertEqual(backend.records, ["Work complete."])
                    backend.release.set()
                    self.assertEqual(notice.wait(2).status, TerminalStatus.SPOKEN)
                    runtime.close()
                    self.assertEqual(backend.records, ["Work complete.", "Marked."])
                finally:
                    backend.release.set()
                    runtime.close()

    def test_invalid_status_delivery_fails_before_connecting(self):
        with self.assertRaisesRegex(ValueError, "status_delivery"):
            RuntimeCoordinator(Reader(load_map(MAP_PATH)), "/nonexistent/socket", status_delivery="replace")

    def test_runtime_requires_new_speaker_before_sending(self):
        with tempfile.TemporaryDirectory() as directory:
            with SpeakerServer(Path(directory) / "speaker.sock", BlockingBackend()) as server:
                read = SpeakerClient._read
                def legacy_ready(client):
                    reply = dict(read(client))
                    reply.pop("global_cutoff", None)
                    reply.pop("category_cutoffs", None)
                    return reply
                with patch.object(SpeakerClient, "_read", legacy_ready):
                    with self.assertRaisesRegex(CapabilityError, "restart the Speaker"):
                        RuntimeCoordinator(Reader(load_map(MAP_PATH)), server.socket_path)
