#pragma once
// Development only. Call from a serialized OTA coordinator after authenticated
// activation approval, durable job recording, and physical commissioning.
#include "ota_preflight.h"
#include <esp_system.h>

namespace ayukost_ota {
enum class BootCheck { Normal, Pending, Unknown };
inline BootCheck bootCheck() {
    const auto* running = esp_ota_get_running_partition();
    if (!running) return BootCheck::Unknown;
    esp_ota_img_states_t state;
    if (esp_ota_get_state_partition(running, &state) != ESP_OK)
        return BootCheck::Unknown;
    if (state == ESP_OTA_IMG_PENDING_VERIFY) return BootCheck::Pending;
    if (state == ESP_OTA_IMG_VALID || state == ESP_OTA_IMG_UNDEFINED)
        return BootCheck::Normal;
    return BootCheck::Unknown;
}

// No implicit restart. Coordinator must verify signed image identity again,
// persist activation intent, exclude concurrent staging, and check relay policy.
inline bool selectStagedImage(const esp_partition_t* staged) {
    const auto p = inspect();
    const auto* next = esp_ota_get_next_update_partition(nullptr);
    if (!p.dual_slots || !p.rollback_configured || !staged || !next ||
        staged->address != next->address || bootCheck() != BootCheck::Normal)
        return false;
    return esp_ota_set_boot_partition(next) == ESP_OK;
}

// Invoke only after bounded local self-tests have passed.
inline bool confirmRunningImage() {
    return bootCheck() == BootCheck::Pending &&
        esp_ota_mark_app_valid_cancel_rollback() == ESP_OK;
}

// On success this API reboots. On failure the caller must enter a fault state,
// report the error if possible and avoid falsely declaring rollback successful.
inline esp_err_t rejectRunningImage() {
    if (bootCheck() != BootCheck::Pending ||
        !esp_ota_check_rollback_is_possible()) return ESP_ERR_INVALID_STATE;
    return esp_ota_mark_app_invalid_rollback_and_reboot();
}
} // namespace ayukost_ota
