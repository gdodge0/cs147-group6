# CS147 Dashboard

Vue, ECharts, and FastAPI temperature dashboard for the ESP32 project.

## Development

Use Python 3.12 and Node 24. Create a virtual environment, install `backend/requirements.txt`, and export the settings in `.env.example`. Run `alembic upgrade head` from `backend`, then `uvicorn main:app --reload`. In `frontend`, run `npm ci && npm run dev`. For Vite development set `APP_URL=http://localhost:5173` and register that origin's `/api/auth/callback` with Google.

The initial administrator is `gdodge@uci.edu`. Sign-in requires a verified Google UCI email and an allowlist entry. The administrator adds users; all authorized users manage keys. Removing a user also revokes their keys. Google callback: `https://cs147.gdodge.dev/api/auth/callback`.

## Sensor API

`POST /api/v1/sensor` with `Content-Type: application/json` and `x-api-key`.

```json
{"ts":1794400000,"temp":74.2,"humidity":43.5,"suggested_settings":{"print_speed_modifier":100,"bed_temp_modifier":100,"nozzle_temp_modifier":100}}
```

Every field is optional and nullable, including each modifier. `{}` is a heartbeat; a literal JSON `null` is invalid. Temperature is Fahrenheit, humidity is 0–100%, and timestamps are integer Unix seconds. Missing timestamps use receive time. Legacy events are append-only, including retransmissions. Heartbeats preserve the latest temperature.

Responses: 200 committed, 401 invalid key, 422 invalid payload, 5xx server failure. Firmware should retry transient failures, not repeatedly retry invalid payloads. Keys authorize ingestion only.

Buffered devices include `sample_id` (12 lowercase hex device digits, boot number, and sample number separated by slashes) and integer `uptime_s`. The API commits a new ID once and returns that ID in the JSON response and the `X-Sample-Id` header. An identical replay returns the same acknowledgment. Reusing an ID with changed data returns 409. For identified samples an absent timestamp means unknown measurement time. Such samples count as device contact and are excluded from time-based readings and charts.

## ESP32 provisioning

The ESP32 reads temperature (°F) and relative humidity (% RH) from a BME280 on SDA GPIO 21 and SCL GPIO 22. It checks I²C addresses `0x76` and `0x77` and normally reports both measurements every 10 seconds.

Build and upload the `esp32dev` target from `iot/` with PlatformIO. Open the serial monitor at 115200 baud with LF line endings and local echo disabled. Use these commands for first-time setup and for later credential changes.

1. Enter `PROVISION`.
2. At each prompt, enter `SSID <value>`, `PASS <value>`, then `KEY <value>`. Replace each placeholder with the actual value, without quotes. Use a secured Wi-Fi network. When updating Wi-Fi on a provisioned board, enter `KEEPKEY` at the key prompt to reuse its saved API key.
3. Enter `APPLY` to save and reconnect, or `CANCEL` to discard the changes. Two minutes of inactivity also discards an incomplete update.
4. Enter `STATUS` for a fresh BME280 reading and the provisioning and Wi-Fi status. This works over USB even while Wi-Fi is offline. `Sensor POST result: 200` confirms a reading reached the API.

The device samples every 10 seconds and writes each reading to flash before delivery. `STATUS` reports the boot and sample counters, pending depth, peak depth, failures, overflow and other dropped samples, rejected samples, and last acknowledged ID. Peak and error counters cover the current boot. `OFFLINE30` disconnects Wi-Fi for 30 seconds while sampling continues. Reconnection drains pending samples oldest first. A 401 pauses uploads until provisioning is updated. A 409 or 422 retires the rejected record and reports its ID over USB.

The queue claims the empty 1,408 KiB data partition labelled `spiffs` and uses 32-byte slots. First boot with a nonempty, unrecognized partition reports a storage fault and preserves its contents. Do not upload a filesystem image to this partition. The current boot uses its first synchronized UTC reference (SNTP or the HTTPS health response date) to timestamp queued records consistently. A boot that ended before acquiring a reference retains uptime and sample order.

The device keeps credentials in ESP32 NVS across restarts. This firmware does not encrypt NVS at rest. HTTPS verifies the dashboard hostname and certificate chain against GTS Root R4. The bundled Arduino core has certificate date checks disabled. If the dashboard changes certificate authorities, verify its TLS chain and update the firmware trust anchor before uploading a replacement build.

## Printer integration

The printer-host service adjusts print speed on the Ender 3 V3 SE through OctoPrint. A separate adapter supports Klipper through Moonraker. At 84 °F the service uses the job's original speed override, at 88 °F it uses 75%, and at 92 °F it uses 50%. [Printer setup and operation](printer/README.md)

## Checks

`cd backend && python -m pytest -q` uses a disposable SQLite file by default. Set `DATABASE_URL` only to a disposable test database: tests erase its tables. GitHub CI runs tests against PostgreSQL 17, checks migrations, builds Vue with TypeScript checks, and builds the production Docker image.

## Deployment and recovery

Use the root Dockerfile on Coolify with port 8000 and HTTPS domain `cs147.gdodge.dev`. Attach a private PostgreSQL 17 database with persistent storage. Supply secrets as runtime environment variables, never build arguments. Startup applies Alembic migrations. Readiness is `/api/health`.

Before deploying a revision, require successful GitHub checks. Retain the prior image for application rollback; migrations are not automatically reversed. Keep `API_KEY_SECRET` stable or existing sensor keys will stop authenticating.

Configure daily PostgreSQL logical backups to storage outside the deployment server. To restore, stop the application, restore the dump into a fresh private database, update `DATABASE_URL`, and restart the application. Verify sign-in, historical readings, and a new sensor upload before discarding the old database. Back up runtime secrets separately. Never restore a database into the test environment unless it is disposable and sanitized.

For this Coolify installation, leave its generated HTTP health check disabled: the image's Docker `HEALTHCHECK` uses Python and remains active. The generated check otherwise requires curl/wget, which the slim runtime does not include. Provisioning is available through `python scripts/deploy.py`; it creates resources and secrets but does not deploy. Trigger deployment in Coolify only after GitHub checks pass.
