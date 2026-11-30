"""OctoPrint/Marlin adapter for the garage speed controller on the Ender host."""
import os
import re
import threading
import time
import uuid

from garage_speed import PrinterUnavailable, Snapshot, run_controller, telemetry_connection


class Ender:
    def __init__(self, client, temperature, port, profile):
        self.client = client
        self.temperature = temperature
        self.port = port
        self.profile = profile
        self.socket = None
        self.changed = threading.Condition()
        self.job = ""
        self.finished_at = None
        self.stream_ready = False
        self.speed = None
        self.reports = 0

    def message(self, ws, kind, data):
        with self.changed:
            if kind == "connected":
                # An event may have been missed during disconnect. Only a new
                # PrintStarted event establishes ownership of a print.
                self.stream_ready = False
                self.job = ""
                self.finished_at = None
            elif kind == "event":
                event = data["type"]
                if event == "PrintStarted":
                    self.job = uuid.uuid4().hex
                    self.finished_at = None
                elif event in ("PrintDone", "PrintCancelled"):
                    self.finished_at = time.monotonic()
                elif event in ("Disconnected", "Error") or (
                    event == "PrintFailed" and data["payload"].get("reason") != "cancelled"
                ):
                    self.job = ""
                    self.finished_at = None
            elif kind == "current":
                self.stream_ready = True
                for line in data.get("logs", ()):
                    match = re.fullmatch(r"Recv:\s*(?:echo:\s*)?FR:\s*(\d+)\s*%\s*", line)
                    if match:
                        self.speed = int(match[1])
                        self.reports += 1
            self.changed.notify_all()

    def request(self, path, command=None):
        try:
            if command is None:
                response = self.client.get(path, timeout=3)
            else:
                response = self.client.post(path, {"command": command}, encoding="json", timeout=3)
            response.raise_for_status()
            return response.json() if command is None else None
        except OSError as exc:
            raise PrinterUnavailable("OctoPrint request failed") from exc

    def ensure_stream(self):
        if self.socket is None or not self.socket.is_connected:
            with self.changed:
                self.job = ""
                self.finished_at = None
                self.stream_ready = False
            self.socket = self.client.create_socket(on_message=self.message)
        with self.changed:
            ready = self.changed.wait_for(lambda: self.stream_ready, timeout=3)
        if not ready:
            self.socket.disconnect()
            raise PrinterUnavailable("Waiting for OctoPrint status stream")

    def connection(self):
        info = self.request("/api/connection")["current"]
        if info["port"] != self.port or info["printerProfile"] != self.profile:
            raise PrinterUnavailable("Waiting for the configured Ender port and profile")
        return info["state"]

    def read_speed(self):
        with self.changed:
            before = self.reports
        self.request("/api/printer/command", "M220")
        with self.changed:
            if not self.changed.wait_for(lambda: self.reports > before, timeout=3) or not self.speed:
                raise PrinterUnavailable("Marlin speed readback unavailable")
            return self.speed

    def snapshot(self):
        self.ensure_stream()
        phase = self.connection()
        with self.changed:
            job, finished = self.job, self.finished_at
        if phase == "Operational":
            if job and finished is None:
                raise PrinterUnavailable("Waiting for Ender job transition")
            if not job or time.monotonic() - finished > 30:
                return Snapshot("", "idle", 100)
            phase = "finished"
        elif phase in ("Printing", "Paused") and job and finished is None:
            phase = phase.lower()
        else:
            raise PrinterUnavailable("Waiting for an observed Ender print or idle state")
        speed = self.read_speed()
        with self.changed:
            if not self.socket.is_connected or (self.job, self.finished_at) != (job, finished):
                raise PrinterUnavailable("Ender job changed during speed query")
        return Snapshot(job, phase, speed)

    def set_speed(self, target):
        # The controller has just confirmed the job, profile, port and dial.
        self.request("/api/printer/command", f"M220 S{target:.0f}")


def local_ender():
    # Use OctoPrint's own local CLI configuration and authentication mechanism.
    from octoprint.cli.client import create_client, init_settings
    client = create_client(settings=init_settings(None, None), host="127.0.0.1")
    return Ender(client, telemetry_connection().temperature,
                 os.environ["ENDER_SERIAL_PORT"], os.environ["ENDER_PROFILE"])


if __name__ == "__main__":
    run_controller(local_ender(), precision=0)
