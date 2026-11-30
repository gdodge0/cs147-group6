#pragma once

#include <esp_partition.h>
#include <Preferences.h>

struct Sample {
  uint32_t boot, number, uptime;
  float temp, humidity;
};

enum class QueueResult { Ok, Full, Fault };

// One NOR flash slot per sample. Commit and acknowledgment each clear bits in
// a separate word. Only sectors containing no pending samples may be erased.
class SampleQueue {
 public:
  bool begin(const esp_partition_t* storage, bool initialized, Preferences& metadata);
  QueueResult append(const Sample& sample);
  bool peek(Sample& sample);
  bool finish(bool rejected);
  uint32_t depth = 0;
  uint32_t highWater = 0;
  uint32_t capacity() const;
  Sample lastAck{};
 private:
  const esp_partition_t* partition = nullptr;
  Preferences* journal = nullptr;
  uint32_t slots = 0, head = 0, tail = 0;
};
