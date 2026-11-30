#include <WiFi.h>
#include <Preferences.h>
#include <time.h>
#include <mbedtls/platform_util.h>
#include "sample_queue.h"
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Adafruit_BME280.h>
#include "iot_common.h"
#include "provisioning.h"
#include "sensor_ca.h"

namespace {
constexpr char API_URL[] = "https://cs147.gdodge.dev/api/v1/sensor";
constexpr uint32_t REPORT_INTERVAL_MS = 10000;
constexpr uint32_t WIFI_RETRY_MS = 20000;
constexpr uint32_t MAX_REPORT_INTERVAL_MS = 60000;

Credentials credentials{};
bool configured = false;
bool needsApiKey = false;
bool wifiAttempted = false;
bool sensorReady = false;
Adafruit_BME280 bme;
uint32_t lastWifiAttemptMs = 0;
uint32_t lastSampleMs, nextUploadMs, offlineSince;
bool offline = false, busy = false, storageReady = false;
uint32_t reportIntervalMs = 1000;
uint32_t boot, number, failures, dropped, rejected, generation;
int64_t anchor = 0;
char device[13];
Preferences meta;
SampleQueue backlog;

struct Request {
  Sample sample;
  int64_t timestamp;
  bool clockNeeded;
  uint32_t generation;
  char apiKey[sizeof(Credentials::apiKey)];
};
struct Result {
  int code;
  bool acknowledged;
  uint32_t generation;
  int64_t clock;
};
QueueHandle_t requests, results;
String sampleId(const Sample& s) {
  return String(device) + "/" + String(s.boot) + "/" + String(s.number);
}
String anchorKey(uint32_t bootId) { return "a" + String(bootId); }
uint32_t uptime() { return esp_timer_get_time() / 1000000ULL; }

bool beginSensor() {
  return bme.begin(IoTPins::BME280_ADDR) || bme.begin(0x77);
}

bool readSensor(float& tempF, float& humidity) {
  if (!sensorReady) sensorReady = beginSensor();
  if (!sensorReady) {
    Serial.println("BME280 unavailable");
    return false;
  }
  const float tempC = bme.readTemperature();
  if (!isfinite(tempC)) {
    Serial.println("Bad sensor read");
    return false;
  }
  tempF = tempC * 9.0f / 5.0f + 32.0f;
  humidity = bme.readHumidity();
  if (isfinite(humidity) && humidity >= 0 && humidity <= 100) {
    Serial.printf("BME280 reading: %.2f F, %.2f %% RH\n", tempF, humidity);
  } else {
    humidity = NAN;
    Serial.printf("BME280 reading: %.2f F, humidity unavailable\n", tempF);
  }
  return true;
}

Result sendReading(const Request& req) {
  Result result{HTTPC_ERROR_NOT_CONNECTED, false, req.generation, 0};
  WiFiClientSecure client;
  client.setCACert(SENSOR_ROOT_CA);
  client.setHandshakeTimeout(5);
  HTTPClient http;
  if (!http.begin(client, req.clockNeeded ? "https://cs147.gdodge.dev/api/health" : API_URL)) return result;
  http.setConnectTimeout(4000);
  http.setTimeout(4000);
  http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);
  const char* headers[] = {"Date", "X-Sample-Id"};
  http.collectHeaders(headers, 2);
  if (req.clockNeeded) {
    result.code = http.GET();
    struct tm utc{};
    if (result.code == 200 && strptime(http.header("Date").c_str(), "%a, %d %b %Y %H:%M:%S GMT", &utc))
      result.clock = mktime(&utc) - uptime();
  } else {
    const String id = sampleId(req.sample);
    String body = "{\"sample_id\":\"" + id + "\",\"uptime_s\":" + String(req.sample.uptime);
    if (req.timestamp) body += ",\"ts\":" + String(static_cast<unsigned long>(req.timestamp));
    body += ",\"temp\":" + String(req.sample.temp, 2);
    if (isfinite(req.sample.humidity)) body += ",\"humidity\":" + String(req.sample.humidity, 2);
    body += "}";
    http.addHeader("Content-Type", "application/json");
    http.addHeader("x-api-key", req.apiKey);
    result.code = http.POST(body);
    result.acknowledged = result.code == 200 && http.header("X-Sample-Id") == id;
  }
  http.end();
  return result;
}

void uploadTask(void*) {
  Request req;
  for (;;) {
    xQueueReceive(requests, &req, portMAX_DELAY);
    Result result = sendReading(req);
    mbedtls_platform_zeroize(&req, sizeof(req));
    xQueueSend(results, &result, portMAX_DELAY);
  }
}

void printStatus() {
  float tempF, humidity;
  readSensor(tempF, humidity);
  Serial.printf("Provisioned: %s, Wi-Fi: %s, BME280: %s, API key rejected: %s\n",
                configured ? "yes" : "no",
                WiFi.status() == WL_CONNECTED ? "connected" : "disconnected",
                sensorReady ? "ready" : "unavailable",
                needsApiKey ? "yes" : "no");
  Serial.printf("Queue: device=%s boot=%u sample=%u depth=%u peak=%u dropped=%u failures=%u rejected=%u last_ack=%s storage=%s\n",
                device, boot, number, backlog.depth, backlog.highWater, dropped, failures, rejected,
                backlog.lastAck.number ? sampleId(backlog.lastAck).c_str() : "none", storageReady ? "ready" : "fault");
}

void maintainWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  if (!wifiAttempted || millis() - lastWifiAttemptMs >= WIFI_RETRY_MS) {
    wifiAttempted = true;
    lastWifiAttemptMs = millis();
    Serial.println("Connecting to Wi-Fi");
    WiFi.begin(credentials.ssid, credentials.password);
  }
}

bool openStorage() {
  if (!meta.begin("telemetry", false)) return false;
  auto partition = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_SPIFFS, "spiffs");
  if (!backlog.begin(partition, meta.getBool("owned"), meta) || backlog.capacity() < 25920) return false;
  if (!meta.getBool("owned") && !meta.putBool("owned", true)) return false;
  uint32_t previous = meta.getUInt("boot");
  boot = previous + 1;
  if (!boot || !meta.putUInt("boot", boot)) return false;
  if (!backlog.depth && previous) meta.remove(anchorKey(previous).c_str());
  return true;
}

void capture() {
  uint32_t intervals = (millis() - lastSampleMs) / REPORT_INTERVAL_MS;
  if (!intervals) return;
  lastSampleMs += intervals * REPORT_INTERVAL_MS;
  number += intervals;
  failures += intervals - 1;
  Sample sample{boot, number, uptime()};
  if (!readSensor(sample.temp, sample.humidity)) { ++failures; return; }
  if (!storageReady) { ++dropped; return; }
  auto result = backlog.append(sample);
  if (result != QueueResult::Ok) {
    ++dropped;
    if (result == QueueResult::Fault) storageReady = false;
  }
}

void saveClock(int64_t offset) {
  if (!anchor && offset > 1500000000) {
    if (meta.putLong64(anchorKey(boot).c_str(), offset)) anchor = offset;
    else storageReady = false;
  }
}

void deliver() {
  if (!storageReady) return;
  if (!anchor) saveClock(static_cast<int64_t>(time(nullptr)) - uptime());
  Result result;
  if (busy && xQueueReceive(results, &result, 0)) {
    busy = false;
    Sample sent;
    if (!backlog.peek(sent)) { storageReady = false; return; }
    if (result.clock) saveClock(result.clock);
    bool invalid = result.code == 409 || result.code == 422;
    if (result.acknowledged || invalid) {
      if (!backlog.finish(invalid)) { storageReady = false; return; }
      if (invalid) ++rejected;
      Serial.printf("Sensor POST result: %d id=%s\n", result.code, sampleId(sent).c_str());
      if (sent.boot != boot) {
        Sample next;
        if (!backlog.depth || (backlog.peek(next) && next.boot != sent.boot))
          meta.remove(anchorKey(sent.boot).c_str());
      }
    }
    if (result.code == 401 && result.generation == generation) needsApiKey = true;
    if (result.acknowledged || invalid || result.clock) reportIntervalMs = 250;
    else reportIntervalMs = std::min(std::max(reportIntervalMs, 1000U) * 2, MAX_REPORT_INTERVAL_MS);
    nextUploadMs = millis() + reportIntervalMs;
  }
  if (busy || !backlog.depth || needsApiKey || offline || !configured || provisioningInProgress() ||
      WiFi.status() != WL_CONNECTED || static_cast<int32_t>(millis() - nextUploadMs) < 0) return;
  Request req{};
  if (!backlog.peek(req.sample)) { storageReady = false; return; }
  auto offset = req.sample.boot == boot ? anchor : meta.getLong64(anchorKey(req.sample.boot).c_str());
  req.clockNeeded = req.sample.boot == boot && !offset;
  req.timestamp = offset ? offset + req.sample.uptime : 0;
  req.generation = generation;
  memcpy(req.apiKey, credentials.apiKey, sizeof(req.apiKey));
  busy = xQueueSend(requests, &req, 0) == pdTRUE;
  mbedtls_platform_zeroize(&req, sizeof(req));
}
}  // namespace

void setup() {
  Serial.setRxBufferSize(512);
  iotStartSerial("Sensor dashboard");
  iotInitI2C();
  sensorReady = beginSensor();
  WiFi.persistent(false);
  WiFi.onEvent([](WiFiEvent_t, WiFiEventInfo_t info) {
    Serial.printf("Wi-Fi disconnect reason: %u\n", info.wifi_sta_disconnected.reason);
  }, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);

  snprintf(device, sizeof(device), "%012llx", ESP.getEfuseMac());
  storageReady = openStorage();
  requests = xQueueCreate(1, sizeof(Request));
  results = xQueueCreate(1, sizeof(Result));
  if (!requests || !results || xTaskCreate(uploadTask, "upload", 8192, nullptr, 1, nullptr) != pdPASS) {
    Serial.println("Upload worker unavailable");
    storageReady = false;
  }
  configTime(0, 0, "pool.ntp.org", "time.google.com");
  lastSampleMs = millis();
  configured = loadCredentials(credentials);
  if (!configured) Serial.println("No saved credentials. Enter PROVISION over USB.");
  Serial.println("Commands: PROVISION, STATUS, OFFLINE30");
}

void loop() {
  const auto event = pollProvisioning(credentials);
  if (event == ProvisioningEvent::Status) printStatus();
  if (event == ProvisioningEvent::Offline) {
    offline = true;
    offlineSince = millis();
    WiFi.disconnect();
    Serial.println("Wi-Fi paused for 30 seconds");
  }
  if (offline && millis() - offlineSince >= 30000) { offline = false; wifiAttempted = false; }
  if (event == ProvisioningEvent::Saved) {
    WiFi.disconnect();
    configured = true;
    needsApiKey = false;
    wifiAttempted = false;
    ++generation;
    nextUploadMs = millis();
  }
  capture();
  if (configured && !offline && !provisioningInProgress()) maintainWiFi();
  deliver();
  delay(5);
}
