#pragma once

#include <Arduino.h>

struct Credentials {
  uint8_t version;
  char ssid[33];
  char password[65];
  char apiKey[257];
};

enum class ProvisioningEvent { None, Status, Offline, Saved };

bool loadCredentials(Credentials& credentials);
bool provisioningInProgress();
ProvisioningEvent pollProvisioning(Credentials& credentials);
