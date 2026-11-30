# Garage temperature print speed control

A Python service on the printer host reads the garage BME280 every 10 seconds during a print. At 78 °F or cooler the print runs at its initial speed override. The service reduces that override linearly to 75% of baseline at 82 °F and 50% at 86 °F or warmer. An 80% dial setting at job start therefore becomes 60% at 82 °F. Cooling follows the same curve. The service issues Klipper feed-rate overrides through Moonraker. [Klipper M220](https://www.klipper3d.org/G-Codes.html#g-code-commands)

## Configure the dashboard

Generate an independent random read token (for example with `openssl rand -hex 32`). Store it as the runtime secret `GARAGE_READ_TOKEN` on the CS147 dashboard application and in the printer service configuration below. Deploy the updated backend. The endpoint uses the existing events table.

`GET /api/v1/garage/temperature` accepts `Authorization: Bearer <read token>`. It returns the latest dated temperature for device `500a6be9bfb4`, ordered by measurement time. A reading has this shape.

```json
{"sample_id":"500a6be9bfb4/5/17","ts":1796016011,"temp":81.25}
```

An empty result returns 204. Missing or invalid credentials return 401. A server with no read token configured returns 503. The endpoint can return an old sample so the consumer can evaluate its age.

## Install on the printer host

The target is `zhaoliang@192.168.4.152` with Moonraker at `http://127.0.0.1:7125`. The service uses Python 3.8+ and the standard library. Moonraker's history component supplies a unique job ID for each print, including repeat prints of the same file. The printer host and telemetry API need synchronized clocks. [Moonraker job history](https://moonraker.readthedocs.io/en/latest/external_api/history/)

From this directory on the workstation, copy the service files and connect to the printer host.

```sh
scp -i ~/.ssh/id_ed25519_abacus garage_speed.py garage-speed.service garage-speed.env.example zhaoliang@192.168.4.152:
ssh -i ~/.ssh/id_ed25519_abacus zhaoliang@192.168.4.152
```

Install the files on the host and start the service in dry-run mode.

```sh
sudo install -D -m 0755 garage_speed.py /opt/garage-speed/garage_speed.py
sudo install -m 0644 garage-speed.service /etc/systemd/system/garage-speed.service
sudo install -m 0600 garage-speed.env.example /etc/garage-speed.env
sudoedit /etc/garage-speed.env
sudo systemctl daemon-reload
sudo systemctl enable --now garage-speed.service
journalctl -u garage-speed.service -f
```

Set the read token before starting the service. If Moonraker requires authentication from localhost, set its API key in the separate `MOONRAKER_API_KEY` field. The default `GARAGE_MODE=dry-run` logs proposed commands. To enable printer writes, set `GARAGE_MODE=live` and restart the service while the printer is idle.

## Operation

The controller checks printer state every two seconds, captures the speed dial at the observed start of a job, and rounds each absolute target to two decimal places. Start the service while idle to include the next print. When it first encounters a print already underway without a matching saved record, it leaves that job with the operator.

Pausing suspends adjustments. A missing, undated, future-dated, or more than 30-second-old temperature holds the dial where it is. A fresh reading resumes control. If the observed dial differs from the expected value, the controller yields through the end of that job. On completion or cancellation it restores the baseline only while it still owns the setting. Job identity and expected speed survive service restarts in systemd's state directory. The preview runs in memory.

To disable the service, run `sudo systemctl disable --now garage-speed.service`. Stopping it mid-print leaves the current dial in place for the operator.
