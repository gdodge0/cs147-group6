#include "provisioning.h"

#include <Preferences.h>
#include <cstring>
#include <mbedtls/platform_util.h>

namespace {
constexpr char NVS_NAMESPACE[] = "sensor";
constexpr char NVS_KEY[] = "credentials";
constexpr uint8_t STORAGE_VERSION = 1;
constexpr uint32_t INPUT_TIMEOUT_MS = 120000;

enum class Step { Idle, Ssid, Password, ApiKey, Confirm };
Step step = Step::Idle;
Credentials pending{};
uint32_t lastInputMs = 0;
char line[sizeof pending.apiKey + sizeof "KEY " - 1]{};
size_t lineLength = 0;
bool invalidLine = false;

bool validSsid(const char* value, size_t length) {
  if (length == 0 || length > 32) return false;
  for (size_t i = 0; i < length; ++i) {
    const auto byte = static_cast<uint8_t>(value[i]);
    if (byte < 32 || byte == 127) return false;
  }
  return true;
}

bool validPassword(const char* value, size_t length) {
  if (length < 8 || length > 64) return false;
  for (size_t i = 0; i < length; ++i) {
    const char c = value[i];
    if (c < ' ' || c > '~') return false;
    if (length == 64 && !isxdigit(static_cast<unsigned char>(c))) return false;
  }
  return true;
}

bool validApiKey(const char* value, size_t length) {
  if (length < 16 || length > 256) return false;
  for (size_t i = 0; i < length; ++i) {
    if (value[i] < '!' || value[i] > '~') return false;
  }
  return true;
}

void clearLine() {
  mbedtls_platform_zeroize(line, sizeof line);
  lineLength = 0;
  invalidLine = false;
}

void endProvisioning() {
  mbedtls_platform_zeroize(&pending, sizeof pending);
  step = Step::Idle;
}

void printPrompt() {
  switch (step) {
    case Step::Ssid: Serial.println("Enter SSID <value>"); break;
    case Step::Password: Serial.println("Enter PASS <value>"); break;
    case Step::ApiKey: Serial.println("Enter KEY <value> or KEEPKEY to reuse the saved key"); break;
    case Step::Confirm: Serial.println("Enter APPLY to save or CANCEL to discard"); break;
    case Step::Idle: Serial.println("Commands: PROVISION, STATUS"); break;
  }
}

bool saveCredentials(const Credentials& credentials) {
  Preferences preferences;
  if (!preferences.begin(NVS_NAMESPACE, false)) return false;
  return preferences.putBytes(NVS_KEY, &credentials, sizeof credentials) == sizeof credentials;
}

bool acceptField(const char* prefix, char* destination,
                 bool (*valid)(const char*, size_t), Step next) {
  const size_t prefixLength = strlen(prefix);
  if (strncmp(line, prefix, prefixLength) != 0) return false;
  const char* value = line + prefixLength;
  const size_t length = strlen(value);
  if (!valid(value, length)) return false;
  memcpy(destination, value, length + 1);
  step = next;
  return true;
}

ProvisioningEvent handleLine(Credentials& credentials) {
  if (invalidLine) {
    Serial.println("Input rejected");
    printPrompt();
    return ProvisioningEvent::None;
  }
  if (lineLength == 0) return ProvisioningEvent::None;
  if (strcmp(line, "STATUS") == 0) return ProvisioningEvent::Status;
  if (step == Step::Idle && strcmp(line, "OFFLINE30") == 0) return ProvisioningEvent::Offline;
  if (step != Step::Idle && strcmp(line, "CANCEL") == 0) {
    endProvisioning();
    Serial.println("Provisioning cancelled");
    return ProvisioningEvent::None;
  }

  bool accepted = false;
  switch (step) {
    case Step::Idle:
      if (strcmp(line, "PROVISION") == 0) {
        pending.version = STORAGE_VERSION;
        step = Step::Ssid;
        accepted = true;
        Serial.println("Provisioning started. Enter CANCEL to discard.");
      }
      break;
    case Step::Ssid:
      accepted = acceptField("SSID ", pending.ssid, validSsid, Step::Password);
      break;
    case Step::Password:
      accepted = acceptField("PASS ", pending.password, validPassword, Step::ApiKey);
      break;
    case Step::ApiKey:
      if (strcmp(line, "KEEPKEY") == 0 && credentials.version == STORAGE_VERSION &&
          validApiKey(credentials.apiKey, strnlen(credentials.apiKey, sizeof credentials.apiKey))) {
        memcpy(pending.apiKey, credentials.apiKey, sizeof pending.apiKey);
        step = Step::Confirm;
        accepted = true;
      } else {
        accepted = acceptField("KEY ", pending.apiKey, validApiKey, Step::Confirm);
      }
      break;
    case Step::Confirm:
      if (strcmp(line, "APPLY") == 0) {
        if (!saveCredentials(pending)) {
          endProvisioning();
          Serial.println("Storage write failed. Start PROVISION again.");
          return ProvisioningEvent::None;
        }
        credentials = pending;
        endProvisioning();
        Serial.println("Credentials saved");
        return ProvisioningEvent::Saved;
      }
      break;
  }
  if (!accepted) Serial.println("Input rejected");
  printPrompt();
  return ProvisioningEvent::None;
}
}  // namespace

bool loadCredentials(Credentials& credentials) {
  Preferences preferences;
  if (!preferences.begin(NVS_NAMESPACE, true)) return false;
  if (preferences.getBytesLength(NVS_KEY) != sizeof credentials) return false;
  if (preferences.getBytes(NVS_KEY, &credentials, sizeof credentials) == sizeof credentials &&
      credentials.version == STORAGE_VERSION &&
      validSsid(credentials.ssid, strnlen(credentials.ssid, sizeof credentials.ssid)) &&
      validPassword(credentials.password, strnlen(credentials.password, sizeof credentials.password)) &&
      validApiKey(credentials.apiKey, strnlen(credentials.apiKey, sizeof credentials.apiKey))) {
    return true;
  }
  mbedtls_platform_zeroize(&credentials, sizeof credentials);
  return false;
}

bool provisioningInProgress() {
  return step != Step::Idle;
}

ProvisioningEvent pollProvisioning(Credentials& credentials) {
  if (provisioningInProgress() && millis() - lastInputMs >= INPUT_TIMEOUT_MS) {
    endProvisioning();
    if (lineLength > 0 || invalidLine) {
      clearLine();
      invalidLine = true;  // Discard the rest of the interrupted line.
    }
    Serial.println("Provisioning timed out");
  }

  for (size_t budget = 0; budget < 64 && Serial.available(); ++budget) {
    const int byte = Serial.read();
    if (byte < 0) break;
    lastInputMs = millis();
    if (byte == '\r') continue;
    if (byte == '\n') {
      const auto event = handleLine(credentials);
      clearLine();
      if (event != ProvisioningEvent::None) return event;
    } else if (!invalidLine) {
      if (byte < 32 || byte == 127 || lineLength == sizeof line - 1) {
        invalidLine = true;
      } else {
        line[lineLength++] = static_cast<char>(byte);
      }
    }
  }
  return ProvisioningEvent::None;
}
