# Garage temperature print speed control

A Python service on the printer host reads the garage BME280 every 10 seconds during a print. At 82 °F or cooler the print runs at its initial speed override. The service reduces that override linearly to 75% of baseline at 86 °F and 50% at 90 °F or warmer. An 80% dial setting at job start therefore becomes 60% at 86 °F. Cooling follows the same curve. The Ender 3 V3 SE uses Marlin's integer feed-rate override through OctoPrint. The SV1 uses Klipper through Moonraker. [Ender firmware M220](https://github.com/CrealityOfficial/Ender-3V3-SE/blob/main/Marlin/src/gcode/config/M220.cpp) · [Klipper M220](https://www.klipper3d.org/G-Codes.html#g-code-commands)

## Configure the dashboard

Generate an independent random read token (for example with `openssl rand -hex 32`). Store it as the runtime secret `GARAGE_READ_TOKEN` on the CS147 dashboard application and in the printer service configuration below. Deploy the updated backend. The endpoint uses the existing events table.

`GET /api/v1/garage/temperature` accepts `Authorization: Bearer <read token>`. It returns the latest dated temperature for device `500a6be9bfb4`, ordered by measurement time. A reading has this shape.

```json
{"sample_id":"500a6be9bfb4/5/17","ts":1796016011,"temp":81.25}
```

An empty result returns 204. Missing or invalid credentials return 401. A server with no read token configured returns 503. The endpoint can return an old sample so the consumer can evaluate its age.

## Ender 3 V3 SE on OctoPrint

The reliability test targets the Ender connected to OctoPrint on `zhaoliang@192.168.4.152`. The adapter runs as the OctoPrint user with OctoPrint's installed Python environment and local authenticated client. It checks the Ender's serial port and printer profile before reading the dial. Use the stable USB path and profile ID from OctoPrint's connection settings.

Copy the printer directory to the host. From that directory, install the user service and create its private configuration on first setup.

```sh
install -Dm644 garage_speed.py ~/.local/lib/garage-speed/garage_speed.py
install -Dm644 ender_speed.py ~/.local/lib/garage-speed/ender_speed.py
install -Dm644 ender-garage-speed.service ~/.config/systemd/user/ender-garage-speed.service
install -d -m700 ~/.config/garage-speed
install -m600 ender.env.example ~/.config/garage-speed/ender.env
${EDITOR:-vi} ~/.config/garage-speed/ender.env
loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable --now ender-garage-speed.service
journalctl --user -u ender-garage-speed.service -f
```

Set `GARAGE_READ_TOKEN` and check `ENDER_SERIAL_PORT` and `ENDER_PROFILE` before starting the service. The example selects dry-run mode. While OctoPrint reports **Operational**, set `GARAGE_MODE=live` and run `systemctl --user restart ender-garage-speed.service` to arm the next OctoPrint print. To disarm, run `systemctl --user disable --now ender-garage-speed.service`.

The adapter identifies a job by its live OctoPrint start event, including repeat prints of the same file. It queries the actual firmware dial with `M220` and reads the `FR:` reply from the authenticated terminal stream. A lost event stream or a controller restart during a print leaves that print's dial with the operator. Control resumes on the next observed job start.

## SV1 on Klipper and Moonraker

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

The controller checks printer state every two seconds and captures the speed dial at the observed start of a job. The Ender takes whole percentages and Klipper takes two decimal places. Start the service while idle to include the next print. When it first encounters a print already underway without a matching saved record, it leaves that job with the operator.

Pausing suspends adjustments. A missing, undated, future-dated, or more than 30-second-old temperature holds the dial where it is. A fresh reading resumes control. If the observed dial differs from the expected value, the controller yields through the end of that job. On completion or cancellation it restores the baseline only while it still owns the setting. Klipper can resume a saved job after restart using Moonraker's history ID. The preview runs in memory.

To disable the service, run `sudo systemctl disable --now garage-speed.service`. Stopping it mid-print leaves the current dial in place for the operator.
