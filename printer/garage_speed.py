"""Garage temperature speed control and the Klipper/Moonraker adapter."""
import json
import logging
import math
import os
import time
from dataclasses import asdict, dataclass, replace
from http.client import HTTPException
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


DEVICE = "500a6be9bfb4"
MOONRAKER = "http://127.0.0.1:7125"
DEFAULT_TELEMETRY = "https://cs147.gdodge.dev/api/v1/garage/temperature"
USER_AGENT = "CS147-Garage-Speed/1.0"
SAMPLE_PERIOD = 10
STATUS_PERIOD = 2
MAX_AGE = 30
SLOWDOWN_START_F = 82.0


def target_percent(baseline, temp_f, precision=2):
    degrees = min(8.0, max(0.0, temp_f - SLOWDOWN_START_F))
    return round(baseline * (1.0 - degrees / 16.0), precision)


def same_speed(a, b):
    return math.isclose(a, b, rel_tol=0, abs_tol=0.000001)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class PrinterUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Snapshot:
    job: str
    phase: str
    speed: float  # Feed-rate override in percent


class Connections:
    def __init__(self, telemetry_url, read_token, moonraker_key):
        if urlparse(telemetry_url).scheme != "https":
            raise ValueError("TELEMETRY_URL requires HTTPS")
        self.telemetry_url = telemetry_url
        self.read_token = read_token
        self.moonraker_key = moonraker_key
        self.http = build_opener(NoRedirect())

    def moonraker(self, path, body=None):
        headers = {"Content-Type": "application/json"}
        if self.moonraker_key:
            headers["X-Api-Key"] = self.moonraker_key
        data = json.dumps(body).encode() if body is not None else None
        req = Request(MOONRAKER + path, data=data, headers=headers)
        with self.http.open(req, timeout=3) as response:
            return json.load(response)["result"]

    def snapshot(self):
        status = self.moonraker(
            "/printer/objects/query?print_stats=state,filename&gcode_move=speed_factor&webhooks=state"
        )["status"]
        if status["webhooks"]["state"] != "ready":
            raise PrinterUnavailable("Klipper is unavailable")
        stats = status["print_stats"]
        phase = stats["state"]
        speed = status["gcode_move"]["speed_factor"] * 100
        if not math.isfinite(speed) or speed <= 0:
            raise PrinterUnavailable("Invalid Klipper speed factor")

        jobs = self.moonraker("/server/history/list?limit=1&order=desc")["jobs"]
        job = jobs[0] if jobs else {}
        active = phase in ("printing", "paused")
        # The two APIs may briefly disagree while Moonraker updates history.
        if active != (job.get("status") == "in_progress") or (active and job["filename"] != stats["filename"]):
            raise PrinterUnavailable("Waiting for matching Klipper and history state")
        if not active:
            if phase not in ("standby", "complete", "cancelled", "error"):
                raise PrinterUnavailable("Unrecognized print state")
            phase = "finished" if job.get("status") in ("completed", "cancelled") else "idle"
        identity = f"{job['job_id']}@{job['start_time']}" if job else ""
        return Snapshot(identity, phase, speed)

    def temperature(self):
        req = Request(self.telemetry_url, headers={"Authorization": "Bearer " + self.read_token,
                                                   "User-Agent": USER_AGENT})
        with self.http.open(req, timeout=3) as response:
            if response.status == 204:
                return None
            sample = json.load(response)
        temp, measured = sample["temp"], sample["ts"]
        if (isinstance(sample["sample_id"], str) and sample["sample_id"].startswith(DEVICE + "/")
                and type(temp) in (int, float) and math.isfinite(temp)
                and type(measured) in (int, float) and 0 <= time.time() - measured <= MAX_AGE):
            return temp, measured
        return None

    def set_speed(self, target):
        result = self.moonraker("/printer/gcode/script", {"script": f"M220 S{target:.2f}"})
        if result != "ok":
            raise PrinterUnavailable("Moonraker did not confirm M220")


@dataclass(frozen=True)
class Control:
    job: str
    baseline: float
    expected: float
    yielded: bool = False


class Controller:
    def __init__(self, connections, state_file, dry_run, precision=2):
        self.precision = precision
        self.io = connections
        self.path = state_file
        self.dry_run = dry_run
        self.state = None
        if not dry_run and state_file.exists():
            try:
                saved = Control(**json.loads(state_file.read_text()))
                if (not isinstance(saved.job, str) or type(saved.yielded) is not bool
                        or not all(math.isfinite(v) and v > 0 for v in (saved.baseline, saved.expected))):
                    raise ValueError("invalid job state")
                self.state = saved
            except (TypeError, ValueError):
                logging.warning("Invalid saved state; waiting for the next observed job start")
        self.last_idle = -math.inf
        self.preview = None
        self.next_sample = 0

    def save(self, state):
        if state == self.state:
            return
        if not self.dry_run:
            if state is None:
                self.path.unlink(missing_ok=True)
            else:
                tmp = self.path.with_suffix(".tmp")
                with tmp.open("w") as f:
                    json.dump(asdict(state), f)
                    f.flush()
                    os.fsync(f.fileno())
                tmp.replace(self.path)
        self.state = state

    def adjust(self, observed, target, measured=None):
        previous = self.preview if self.dry_run and self.preview is not None else observed.speed
        if same_speed(previous, target):
            return True
        # Telemetry lookup may block. Recheck job, pause state and manual dial
        # immediately before dispatching the command.
        confirmed = self.io.snapshot()
        if confirmed != observed:
            if confirmed.job == observed.job and not same_speed(confirmed.speed, observed.speed):
                self.yield_control()
            return False
        if measured is not None and not 0 <= time.time() - measured <= MAX_AGE:
            return False
        if self.dry_run:
            self.preview = target
            logging.info("Dry run job %s would send M220 S%.2f", observed.job, target)
        else:
            # Write ahead: after a lost response/restart the actual dial either
            # confirms this target or causes the controller to yield.
            self.save(replace(self.state, expected=target))
            self.io.set_speed(target)
            logging.info("Job %s set M220 S%.2f", observed.job, target)
        return True

    def yield_control(self):
        self.save(replace(self.state, yielded=True))
        logging.info("Job %s speed changed externally; yielding", self.state.job)

    def poll(self):
        observed = self.io.snapshot()
        now = time.monotonic()
        if observed.phase in ("finished", "idle"):
            s = self.state
            if (observed.phase == "finished" and s and observed.job == s.job
                    and not s.yielded and same_speed(s.expected, observed.speed)
                    and (self.preview is not None or not same_speed(s.baseline, s.expected))):
                if not self.adjust(observed, round(s.baseline, self.precision)):
                    return
            self.save(None)
            self.preview = None
            self.last_idle = now
            return

        if not self.state or observed.job != self.state.job:
            # Attach only when a recent idle observation establishes job start.
            # A first observation halfway through a print cannot establish ownership.
            yielded = now - self.last_idle > 2 * STATUS_PERIOD + 1
            self.save(Control(observed.job, observed.speed, observed.speed, yielded))
            logging.info("Job %s baseline %.2f%%, %s", observed.job, observed.speed,
                         "leaving dial with operator" if yielded else "tracking")
            self.preview = None
            self.next_sample = 0
        self.last_idle = -math.inf
        if self.state.yielded:
            return
        if not same_speed(observed.speed, self.state.expected):
            self.yield_control()
            return
        if observed.phase == "paused":
            self.next_sample = 0
            return
        if now >= self.next_sample:
            self.next_sample = now + SAMPLE_PERIOD
            sample = self.io.temperature()
            if sample is None:
                logging.info("Job %s holding speed pending a fresh garage sample", observed.job)
                return
            temp, measured = sample
            target = target_percent(self.state.baseline, temp, self.precision)
            if target > 0:
                self.adjust(observed, target, measured)


def telemetry_connection():
    token = os.environ.get("GARAGE_READ_TOKEN")
    if not token:
        raise SystemExit("Set GARAGE_READ_TOKEN in the service environment")
    return Connections(os.getenv("TELEMETRY_URL", DEFAULT_TELEMETRY), token,
                       os.getenv("MOONRAKER_API_KEY"))


def run_controller(connections, precision=2):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    mode = os.environ.get("GARAGE_MODE", "dry-run")
    if mode not in ("dry-run", "live"):
        raise SystemExit("GARAGE_MODE must be dry-run or live")
    state_file = Path(os.getenv("STATE_DIRECTORY", "/var/lib/garage-speed")) / "job.json"
    controller = Controller(connections, state_file, mode == "dry-run", precision)
    logging.info("Garage speed controller started in %s mode", mode)
    while True:
        started = time.monotonic()
        try:
            controller.poll()
        except (URLError, TimeoutError, ConnectionError, HTTPException, PrinterUnavailable,
                ValueError, KeyError, TypeError) as exc:
            logging.warning("Holding printer speed: %s", exc)
        time.sleep(max(0, STATUS_PERIOD - (time.monotonic() - started)))


if __name__ == "__main__":
    run_controller(telemetry_connection())
