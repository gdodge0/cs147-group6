#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Adafruit_BMP280.h>
#include "iot_common.h"   // contains Arduino.h, Wire.h, SPI.h, iot_pins.h

const char* WIFI_SSID = "YOUR_WIFI_NAME";
const char* WIFI_PASS = "YOUR_WIFI_PASSWORD";

const char* API_URL = "https://cs147.gdodge.dev/api/v1/sensor";
const char* API_KEY = "$oixf3NGklwcd!bibeALL5j$4CE@ub!@#mjHVBHl7%m85QGIi06OGYO9GTLbVAgK";

Adafruit_BMP280 bmp(&Wire);
uint32_t lastSendMs = 0;

void sendReading(float tempF) {
  WiFiClientSecure client;
  client.setInsecure();

  // open http connection
  HTTPClient http;
  http.begin(client, API_URL);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("x-api-key", API_KEY);
  http.setUserAgent("ESP32HTTPClient");

  // ***UPDATE WHEN HUMIDITY SENSOR IS ADDED***
  String body = "{\"temp\":" + String(tempF, 2) + ",\"humidity\":null}";
  int code = http.POST(body);

  // debug to serial monitor
  Serial.printf("POST %s -> %d\n", body.c_str(), code);
  if (code > 0) Serial.println(http.getString());
  else Serial.println(http.errorToString(code));

  http.end();
}

void setup() {
  iotStartSerial("Sensor dashboard slice");
  iotInitI2C();

  // ensure bmp280 is connected
  if (!bmp.begin(0x76) && !bmp.begin(0x77)) {
    Serial.println("BMP280 not found. Running I2C scan:");
    iotI2CScan();
    while (true) delay(1000);
  }

  // wifi setup
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("Connecting to WiFi");
  while (WiFi.status() != WL_CONNECTED) delay(500);
  Serial.println("\nConnected, IP: " + WiFi.localIP().toString());
}

void loop() {
  if (iotEvery(10000, lastSendMs)) {
    float tempC = bmp.readTemperature();
    if (isnan(tempC)) {
      Serial.println("Bad sensor read");
    } else {
      float tempF = tempC * 9.0 / 5.0 + 32.0;
      sendReading(tempF);
    }
  }
}