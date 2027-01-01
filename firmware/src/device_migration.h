#pragma once
#include "device_config.h"

namespace ayukost_ota {
template<size_t N>
inline bool copyField(char (&dest)[N], const char* source) {
    if (!source) return false;
    const size_t len = strnlen(source, N);
    if (len == 0 || len >= N) return false;
    memset(dest, 0, N);
    memcpy(dest, source, len);
    return true;
}

// Call only from a locally commissioned USB build, never a universal OTA image.
// A corrupt existing record must be repaired explicitly, not replaced silently.
inline bool migrateLocalConfig(uint32_t room, const char* uri,
    const char* user, const char* password, const char* apPassword) {
    DeviceConfig expected{};
    expected.room = room;
    if (!copyField(expected.uri, uri) ||
        !copyField(expected.username, user) ||
        !copyField(expected.password, password) ||
        !copyField(expected.ap_password, apPassword) ||
        !expected.fieldsValid()) return false;
    DeviceConfig current{};
    const auto result = readDeviceConfig(current);
    if (result == ConfigResult::Ok) {
        return current.room == expected.room &&
            strcmp(current.uri, expected.uri) == 0 &&
            strcmp(current.username, expected.username) == 0 &&
            strcmp(current.password, expected.password) == 0 &&
            strcmp(current.ap_password, expected.ap_password) == 0;
    }
    if (result == ConfigResult::Invalid) return false;
    // A missing namespace can be reported as StorageError by Preferences.
    // provisionDeviceConfig refuses to overwrite any existing record.
    return provisionDeviceConfig(expected);
}
} // namespace ayukost_ota
