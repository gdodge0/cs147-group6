#include "sample_queue.h"
#include <rom/crc.h>
#include <algorithm>
#include <cstring>

namespace {
constexpr uint32_t ERASED = UINT32_MAX;
constexpr uint32_t SLOT_PENDING = 0xffffff00;
constexpr uint32_t ACK = 0xffff0000;
constexpr uint32_t REJECTED = 0xff000000;
struct Slot {
  Sample sample;
  uint32_t crc;
  uint32_t reserved;
  uint32_t state;
};
static_assert(sizeof(Slot) == 32, "Queue slot layout changed");
constexpr uint32_t PER_SECTOR = SPI_FLASH_SEC_SIZE / sizeof(Slot);
uint32_t checksum(const Sample& sample) {
  return crc32_le(0, reinterpret_cast<const uint8_t*>(&sample), sizeof(sample));
}
bool before(const Sample& a, const Sample& b) {
  return a.boot < b.boot || (a.boot == b.boot && a.number < b.number);
}
bool empty(const Slot& slot) {
  const auto* bytes = reinterpret_cast<const uint8_t*>(&slot);
  return std::all_of(bytes, bytes + sizeof(slot), [](uint8_t v) { return v == 0xff; });
}
}

uint32_t SampleQueue::capacity() const { return slots - PER_SECTOR; }

bool SampleQueue::begin(const esp_partition_t* storage, bool initialized, Preferences& metadata) {
  if (!storage || storage->size < 2 * SPI_FLASH_SEC_SIZE || storage->encrypted) return false;
  partition = storage;
  journal = &metadata;
  // A brownout during erase may otherwise make acknowledged bits look pending.
  uint32_t sector = metadata.getUInt("reclaim", 0);
  if (sector) {
    if (!initialized || sector > storage->size / SPI_FLASH_SEC_SIZE ||
        esp_partition_erase_range(storage, (sector - 1) * SPI_FLASH_SEC_SIZE, SPI_FLASH_SEC_SIZE) != ESP_OK ||
        !metadata.remove("reclaim")) return false;
  }
  slots = storage->size / sizeof(Slot);
  Slot block[16];
  Sample oldest{}, newest{};
  for (uint32_t base = 0; base < slots; base += 16) {
    if (esp_partition_read(partition, base * sizeof(Slot), block, sizeof(block)) != ESP_OK) return false;
    for (uint32_t j = 0; j < 16; ++j) {
      const Slot& slot = block[j];
      if (!initialized && !empty(slot)) return false;
      if ((slot.state & 0xff) != 0) continue;  // Empty or interrupted append
      if (checksum(slot.sample) != slot.crc) {
        // A power cut during reclamation can partially erase a retired sector.
        if (slot.state == SLOT_PENDING) return false;
        continue;
      }
      uint32_t pos = base + j;
      if (before(newest, slot.sample)) {
        newest = slot.sample;
        tail = (pos + 1) % slots;
      }
      if (slot.state == SLOT_PENDING) {
        if (!depth || before(slot.sample, oldest)) { oldest = slot.sample; head = pos; }
        ++depth;
      } else if (slot.state == ACK && before(lastAck, slot.sample)) {
        lastAck = slot.sample;
      }
    }
  }
  highWater = depth;
  return true;
}

QueueResult SampleQueue::append(const Sample& sample) {
  Slot slot;
  for (uint32_t checked = 0; checked < slots; ++checked) {
    const uint32_t offset = tail * sizeof(Slot);
    if (esp_partition_read(partition, offset, &slot, sizeof(slot)) != ESP_OK) return QueueResult::Fault;
    if (tail % PER_SECTOR == 0) {
      // Erase the entire sector before reuse, including a partially erased sector.
      // head is the oldest pending slot in circular allocation order.
      if (depth && head / PER_SECTOR == tail / PER_SECTOR) return QueueResult::Full;
      if (!journal->putUInt("reclaim", 1 + tail / PER_SECTOR) ||
          esp_partition_erase_range(partition, offset, SPI_FLASH_SEC_SIZE) != ESP_OK ||
          !journal->remove("reclaim")) return QueueResult::Fault;
    } else if (!empty(slot)) {
      if (slot.state == SLOT_PENDING) return QueueResult::Full;
      tail = (tail + 1) % slots;
      continue;
    }
    slot = {sample, checksum(sample), ERASED, ERASED};
    if (esp_partition_write(partition, offset, &slot, offsetof(Slot, state)) != ESP_OK ||
        esp_partition_write(partition, offset + offsetof(Slot, state), &SLOT_PENDING, 4) != ESP_OK)
      return QueueResult::Fault;
    if (!depth) head = tail;
    tail = (tail + 1) % slots;
    highWater = std::max(highWater, ++depth);
    return QueueResult::Ok;
  }
  return QueueResult::Full;
}

bool SampleQueue::peek(Sample& sample) {
  for (uint32_t checked = 0; depth && checked < slots; ++checked) {
    Slot slot;
    if (esp_partition_read(partition, head * sizeof(Slot), &slot, sizeof(slot)) != ESP_OK) return false;
    if (slot.state == SLOT_PENDING) {
      if (checksum(slot.sample) != slot.crc) return false;
      sample = slot.sample;
      return true;
    }
    head = (head + 1) % slots;
  }
  return false;
}

bool SampleQueue::finish(bool rejected) {
  Sample sample;
  if (!peek(sample)) return false;
  uint32_t state = rejected ? REJECTED : ACK;
  if (esp_partition_write(partition, head * sizeof(Slot) + offsetof(Slot, state), &state, 4) != ESP_OK) return false;
  if (!rejected) lastAck = sample;
  head = (head + 1) % slots;
  --depth;
  return true;
}
