import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import urlsplit

from garage_speed import Connections, Controller, DEVICE, target_percent


class FakeResponse(io.BytesIO):
    def __init__(self, payload, status=200):
        super().__init__(json.dumps(payload).encode())
        self.status = status


class SimulatedPrinter:
    """Serve documented Moonraker and telemetry replies to the real HTTP adapter."""
    def __init__(self):
        self.job_id = None
        self.phase = "standby"
        self.percent = 80
        self.commands = []
        self.reads = 0
        self.sample = {"temp": 82, "ts": 1000, "sample_id": DEVICE + "/1/1"}
        self.lose_ack = False

    def open(self, req, timeout):
        path = urlsplit(req.full_url).path
        if path == "/api/v1/garage/temperature":
            assert req.get_header("User-agent") == "CS147-Garage-Speed/1.0"
            assert req.get_header("Authorization") == "Bearer reader"
            assert req.get_header("X-api-key") is None
            self.reads += 1
            if isinstance(self.sample, Exception):
                raise self.sample
            return FakeResponse(self.sample, 200 if self.sample else 204)

        assert req.get_header("X-api-key") == "local"
        assert req.get_header("Authorization") is None
        if path == "/printer/objects/query":
            result = {"status": {"print_stats": {"state": self.phase, "filename": "bench.gcode"},
                                 "webhooks": {"state": "ready"},
                                 "gcode_move": {"speed_factor": self.percent / 100}}}
        elif path == "/server/history/list":
            status = {"standby": "cancelled", "complete": "completed", "cancelled": "cancelled",
                      "printing": "in_progress", "paused": "in_progress"}
            jobs = [] if self.job_id is None else [{
                "job_id": self.job_id, "start_time": 900, "filename": "bench.gcode",
                "status": status[self.phase]
            }]
            result = {"jobs": jobs}
        elif path == "/printer/gcode/script":
            assert req.get_method() == "POST"
            script = json.loads(req.data)["script"]
            self.commands.append(script)
            self.percent = float(script.split(" S")[1])
            if self.lose_ack:
                self.lose_ack = False
                raise TimeoutError("lost acknowledgment")
            result = "ok"
        else:
            raise AssertionError(path)
        return FakeResponse({"result": result})


class GarageSpeedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "job.json"
        self.api = Connections("https://example.org/api/v1/garage/temperature", "reader", "local")
        self.server = SimulatedPrinter()
        self.api.http = self.server
        self.now = 1000
        for source in ("time", "monotonic"):
            clock = patch("garage_speed.time." + source, side_effect=lambda: self.now)
            clock.start()
            self.addCleanup(clock.stop)
        self.controller = Controller(self.api, self.path, False)

    def start(self):
        self.controller.poll()
        self.server.job_id = "000001"
        self.server.phase = "printing"
        self.controller.poll()

    def sample(self, temp):
        self.now += 10
        self.server.sample.update(ts=self.now, temp=temp)
        self.controller.poll()

    def test_curve(self):
        for temp, percent in [(60, 100), (78, 100), (79.5, 90.62), (80, 87.5),
                              (82, 75), (84, 62.5), (86, 50), (100, 50)]:
            with self.subTest(temp=temp):
                self.assertEqual(target_percent(100, temp), percent)

    def test_absolute_targets_cooling_and_completion(self):
        self.start()
        self.controller.poll()
        self.sample(82)
        self.sample(84)
        self.sample(86)
        self.sample(88)
        self.sample(80)
        self.sample(78)
        self.sample(84)
        self.server.phase = "complete"
        self.controller.poll()
        self.controller.poll()
        self.assertEqual(self.server.commands, ["M220 S60.00", "M220 S50.00", "M220 S40.00",
                                               "M220 S70.00", "M220 S80.00", "M220 S50.00", "M220 S80.00"])
        self.assertFalse(self.path.exists())

    def test_pause_resume_cancel_and_repeat_file(self):
        self.start()
        self.server.phase = "paused"
        self.sample(86)
        self.assertEqual(self.server.reads, 1)
        self.server.phase = "printing"
        self.controller.poll()
        self.server.phase = "cancelled"
        self.controller.poll()
        self.server.job_id = "000002"
        self.server.phase = "printing"
        self.server.percent = 120
        self.controller.poll()
        self.assertEqual(self.server.commands, ["M220 S60.00", "M220 S40.00", "M220 S80.00", "M220 S60.00"])

    def test_freshness_and_telemetry_outage(self):
        self.start()
        self.now += 40
        self.server.sample["temp"] = 86
        self.controller.poll()  # buffered sample over 30 seconds old
        for invalid in [None, dict(self.server.sample, ts=None), dict(self.server.sample, ts=1200),
                        dict(self.server.sample, temp=None), dict(self.server.sample, sample_id="another/1/1")]:
            self.server.sample = invalid
            self.now += 10
            self.controller.poll()
        self.server.sample = URLError("offline")
        self.now += 10
        with self.assertRaises(URLError):
            self.controller.poll()
        self.now += 10
        self.server.sample = {"temp": 86, "ts": self.now - 30, "sample_id": DEVICE + "/1/2"}
        self.controller.poll()
        self.assertEqual(self.server.commands, ["M220 S60.00", "M220 S40.00"])

    def test_yield_survives_pause_restart_and_cancellation(self):
        self.start()
        self.server.phase = "paused"
        self.server.percent = 90
        self.controller.poll()
        self.controller = Controller(self.api, self.path, False)
        self.server.percent = 60
        self.server.phase = "printing"
        self.sample(86)
        self.server.phase = "cancelled"
        self.controller.poll()
        self.assertEqual(self.server.commands, ["M220 S60.00"])

    def test_manual_change_during_telemetry_request(self):
        def read_while_operator_adjusts():
            self.server.percent = 55
            return 83, self.now
        with patch.object(self.api, "temperature", read_while_operator_adjusts):
            self.start()
        self.sample(86)
        self.assertEqual(self.server.commands, [])

    def test_resume_same_job_after_lost_ack(self):
        self.server.lose_ack = True
        with self.assertRaises(TimeoutError):
            self.start()
        self.controller = Controller(self.api, self.path, False)
        self.sample(86)
        self.assertEqual(self.server.commands, ["M220 S60.00", "M220 S40.00"])

    def test_ambiguous_reconnect_or_mid_job_install(self):
        self.start()
        self.server.job_id = "000002"  # same name, different print started while disconnected
        self.controller = Controller(self.api, self.path, False)
        self.sample(86)
        self.path.unlink()
        self.controller = Controller(self.api, self.path, False)
        self.sample(86)
        self.assertEqual(self.server.commands, ["M220 S60.00"])

    def test_dry_run(self):
        self.controller = Controller(self.api, self.path, True)
        with self.assertLogs(level="INFO") as logs:
            self.start()
            self.sample(82)
            self.sample(86)
            self.server.phase = "complete"
            self.controller.poll()
        cmds = [line.rsplit(" ", 1)[-1] for line in logs.output if "would send M220" in line]
        self.assertEqual(cmds, ["S60.00", "S40.00", "S80.00"])
        self.assertEqual(self.server.commands, [])
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
