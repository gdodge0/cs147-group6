#include <WiFi.h>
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
uint32_t lastSendMs = 0;
uint32_t reportIntervalMs = REPORT_INTERVAL_MS;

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

int sendReading(float tempF, float humidity) {
  WiFiClientSecure client;
  client.setCACert(SENSOR_ROOT_CA);
  client.setHandshakeTimeout(5);

  HTTPClient http;
  if (!http.begin(client, API_URL)) return HTTPC_ERROR_NOT_CONNECTED;
  http.setConnectTimeout(4000);
  http.setTimeout(4000);
  http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("x-api-key", credentials.apiKey);
  http.setUserAgent("ESP32HTTPClient");

  String body = "{\"temp\":" + String(tempF, 2);
  if (isfinite(humidity)) {
    body += ",\"humidity\":" + String(humidity, 2);
  }
  body += "}";
  const int code = http.POST(body);
  http.end();
  return code;
}

void printStatus() {
  float tempF, humidity;
  readSensor(tempF, humidity);
  Serial.printf("Provisioned: %s, Wi-Fi: %s, BME280: %s, API key rejected: %s\n",
                configured ? "yes" : "no",
                WiFi.status() == WL_CONNECTED ? "connected" : "disconnected",
                sensorReady ? "ready" : "unavailable",
                needsApiKey ? "yes" : "no");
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

void reportReading() {
  float tempF, humidity;
  if (!readSensor(tempF, humidity)) return;
  const int code = sendReading(tempF, humidity);
  Serial.printf("Sensor POST result: %d\n", code);
  if (code == HTTP_CODE_UNAUTHORIZED) {
    needsApiKey = true;
    Serial.println("API key rejected. Use PROVISION to update credentials.");
  }
  if (code < 0 || code == 429 || (code >= 500 && code < 600)) {
    reportIntervalMs = std::min(reportIntervalMs * 2, MAX_REPORT_INTERVAL_MS);
    lastSendMs = millis();
  } else {
    reportIntervalMs = REPORT_INTERVAL_MS;
  }
}
}  // namespace

void setup() {
  Serial.setRxBufferSize(512);
  iotStartSerial("Sensor dashboard");
  iotInitI2C();
  sensorReady = beginSensor();
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);

  configured = loadCredentials(credentials);
  if (!configured) Serial.println("No saved credentials. Enter PROVISION over USB.");
  Serial.println("Commands: PROVISION, STATUS");
}

void loop() {
  const auto event = pollProvisioning(credentials);
  if (event == ProvisioningEvent::Status) printStatus();
  if (event == ProvisioningEvent::Saved) {
    WiFi.disconnect();
    configured = true;
    needsApiKey = false;
    wifiAttempted = false;
    reportIntervalMs = REPORT_INTERVAL_MS;
    lastSendMs = millis();
  }
  if (configured && !provisioningInProgress()) {
    maintainWiFi();
    if (!needsApiKey && WiFi.status() == WL_CONNECTED &&
        iotEvery(reportIntervalMs, lastSendMs)) {
      reportReading();
    }
  }
  delay(5);
}
