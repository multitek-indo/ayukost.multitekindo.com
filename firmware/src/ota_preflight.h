#pragma once
// Read-only OTA capability probe. Commissioned LAB targets only.
#include <Arduino.h>
#include <esp_ota_ops.h>
#include <sdkconfig.h>

namespace ayukost_ota {
struct Preflight {
    uint32_t flash_bytes = 0;
    uint32_t free_heap = 0;
    uint32_t largest_image = 0;
    bool dual_slots = false;
    bool rollback_configured = false;
};

inline Preflight inspect() {
    Preflight p;
    p.flash_bytes = ESP.getFlashChipSize();
    p.free_heap = ESP.getFreeHeap();
    const auto* running = esp_ota_get_running_partition();
    const auto* next = esp_ota_get_next_update_partition(nullptr);
    const auto* a = esp_partition_find_first(ESP_PARTITION_TYPE_APP,
        ESP_PARTITION_SUBTYPE_APP_OTA_0, nullptr);
    const auto* b = esp_partition_find_first(ESP_PARTITION_TYPE_APP,
        ESP_PARTITION_SUBTYPE_APP_OTA_1, nullptr);
    const auto* data = esp_partition_find_first(ESP_PARTITION_TYPE_DATA,
        ESP_PARTITION_SUBTYPE_DATA_OTA, nullptr);
    p.dual_slots = a && b && data && data->size >= 0x2000 && running && next &&
        esp_ota_get_app_partition_count() == 2 &&
        running->address != next->address &&
        (running->address == a->address || running->address == b->address) &&
        (next->address == a->address || next->address == b->address);
    if (p.dual_slots) p.largest_image = a->size < b->size ? a->size : b->size;
#if defined(CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE) && CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE
    p.rollback_configured = true;
#endif
    return p;
}

// Build configuration is not proof of actual bootloader rollback support.
// Commissioning must separately demonstrate rollback on physical hardware.
inline bool imageFits(const Preflight& p, uint32_t bytes) {
    return p.dual_slots && p.rollback_configured &&
        bytes > 0 && bytes <= p.largest_image;
}
} // namespace ayukost_ota
