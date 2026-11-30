import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ender_speed import Ender
from garage_speed import Controller, PrinterUnavailable


class FakeOctoPrint:
    def __init__(self):
        self.connection = {"state": "Operational", "port": "/dev/ender", "printerProfile": "ender3v3se"}
        self.speed = 90
        self.commands = []

    def create_socket(self, on_message):
        self.callback = on_message
        self.stream = SimpleNamespace(is_connected=True)
        self.callback(None, "connected", {})
        self.callback(None, "current", {})
        return self.stream

    def get(self, path, timeout):
        assert path == "/api/connection"
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"current": self.connection})

    def post(self, path, payload, encoding, timeout):
        assert path == "/api/printer/command" and encoding == "json"
        command = payload["command"]
        self.commands.append(command)
        if command == "M220":
            self.callback(None, "current", {"logs": [f"Recv: FR:{self.speed}%"]})
        else:
            code, percent = command.split(" S")
            assert code == "M220" and percent.isdecimal()
            self.speed = int(percent)
        return SimpleNamespace(raise_for_status=lambda: None)

    def event(self, name, **payload):
        self.callback(None, "event", {"type": name, "payload": payload})


class EnderTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "job.json"
        self.server = FakeOctoPrint()
        self.temp = 86
        self.ender = Ender(self.server, lambda: (self.temp, time.time()), "/dev/ender", "ender3v3se")
        self.controller = Controller(self.ender, self.path, False, precision=0)
        self.controller.poll()

    def start(self):
        self.server.event("PrintStarted", path="bench.gcode")
        self.server.connection["state"] = "Printing"
        self.controller.poll()

    def test_integer_targets_pause_cancel_restore_and_repeat(self):
        self.start()
        job = self.controller.state.job
        self.assertEqual(self.server.speed, 68)
        self.server.connection["state"] = "Paused"
        self.temp = 90
        self.controller.poll()
        self.assertEqual(self.server.speed, 68)
        self.server.connection["state"] = "Printing"
        self.controller.poll()
        self.assertEqual(self.server.speed, 45)
        self.server.event("PrintCancelled")
        self.server.event("PrintFailed", reason="cancelled")
        self.server.connection["state"] = "Operational"
        self.controller.poll()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.server.speed, 90)
        self.start()
        self.assertNotEqual(self.controller.state.job, job)
        self.assertEqual(self.server.speed, 45)

    def test_manual_adjustment_is_preserved_through_completion(self):
        self.start()
        self.server.speed = 83
        self.controller.poll()
        self.server.event("PrintDone")
        self.server.connection["state"] = "Operational"
        self.controller.poll()
        self.assertEqual(self.server.speed, 83)

    def test_disconnect_and_reconnect_during_same_print(self):
        self.start()
        self.server.stream.is_connected = False
        with self.assertRaises(PrinterUnavailable):
            self.controller.poll()
        self.assertEqual(self.server.commands[-1], "M220 S68")
        self.server.connection["state"] = "Operational"
        self.controller.poll()
        self.start()
        self.assertFalse(self.controller.state.yielded)

    def test_failed_or_disconnected_print_has_no_restoration(self):
        self.start()
        self.server.event("PrintDone")
        self.server.event("Disconnected")
        self.server.connection["state"] = "Operational"
        self.controller.poll()
        self.assertEqual(self.server.speed, 68)
        self.assertFalse(self.path.exists())

    def test_port_profile_and_midprint_start(self):
        self.server.connection["state"] = "Printing"
        with self.assertRaises(PrinterUnavailable):
            self.controller.poll()
        for field in ("port", "printerProfile"):
            with self.subTest(field=field), patch.dict(self.server.connection, {field: "other-printer"}):
                self.server.event("PrintStarted", path="bench.gcode")
                with self.assertRaises(PrinterUnavailable):
                    self.controller.poll()
        self.assertEqual(self.server.commands, [])

    def test_cached_terminal_history_cannot_authorize_a_write(self):
        self.server.callback(None, "history", {"logs": ["Recv: FR:111%"]})
        self.assertEqual(self.ender.reports, 0)
        with patch.object(self.server, "post"), patch.object(
            self.ender.changed, "wait_for", side_effect=lambda predicate, timeout: predicate()
        ):
            with self.assertRaises(PrinterUnavailable):
                self.start()
        self.assertEqual(self.server.commands, [])

    def test_preview_reads_real_dial_without_changing_it(self):
        self.controller = Controller(self.ender, self.path, True, precision=0)
        self.controller.poll()
        self.start()
        self.assertEqual(self.controller.preview, 68)
        self.assertEqual(self.server.speed, 90)
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
