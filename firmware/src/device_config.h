#pragma once
// Foundation only: not integrated with the existing controller.
// Provisioning must occur locally with trusted per-device credentials.
#include <Arduino.h>
#include <Preferences.h>
#include <esp_rom_crc.h>
#include <stddef.h>
#include <string.h>

namespace ayukost_ota {
struct DeviceConfig {
    uint32_t schema = 1;
    uint32_t room = 0;
    char uri[256]{};
    char username[128]{};
    char password[256]{};
    char ap_password[64]{};
    uint32_t crc = 0;

    uint32_t checksum() const {
        return esp_rom_crc32_le(0, reinterpret_cast<const uint8_t*>(this),
                                offsetof(DeviceConfig, crc));
    }
    bool fieldsValid() const {
        return schema == 1 && room >= 1 && room <= 60 &&
            uri[0] && !uri[sizeof(uri)-1] &&
            strncmp(uri, "wss://", 6) == 0 && strlen(uri) > 6 &&
            username[0] && !username[sizeof(username)-1] &&
            password[0] && !password[sizeof(password)-1] &&
            !ap_password[sizeof(ap_password)-1] &&
            strlen(ap_password) >= 8 &&
            strcmp(ap_password, "GANTI_PASSWORD_AP") != 0;
    }
    bool valid() const { return fieldsValid() && crc == checksum(); }
};

enum class ConfigResult { Ok, Missing, Invalid, StorageError };

inline ConfigResult readDeviceConfig(DeviceConfig& out) {
    out = {};
    Preferences nvs;
    if (!nvs.begin("ayu_device", true)) return ConfigResult::StorageError;
    if (!nvs.isKey("config")) { nvs.end(); return ConfigResult::Missing; }
    DeviceConfig candidate{};
    const bool ok = nvs.getBytesLength("config") == sizeof(candidate) &&
        nvs.getBytes("config", &candidate, sizeof(candidate)) == sizeof(candidate);
    nvs.end();
    if (!ok || !candidate.valid()) return ConfigResult::Invalid;
    out = candidate;
    return ConfigResult::Ok;
}

// Initial provisioning only. Never overwrite an existing or corrupt record.
// CRC detects accidental corruption; it is not authentication or encryption.
inline bool provisionDeviceConfig(DeviceConfig config) {
    if (!config.fieldsValid()) return false;
    config.crc = config.checksum();
    Preferences nvs;
    if (!nvs.begin("ayu_device", false)) return false;
    if (nvs.isKey("config")) { nvs.end(); return false; }
    const bool ok = nvs.putBytes("config", &config, sizeof(config)) == sizeof(config);
    nvs.end();
    DeviceConfig verified{};
    return ok && readDeviceConfig(verified) == ConfigResult::Ok &&
        memcmp(&verified, &config, sizeof(config)) == 0;
}
} // namespace ayukost_ota
