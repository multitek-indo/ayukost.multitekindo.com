#pragma once
// Also compiled on the host with the actual ArduinoJson headers.
#include <ArduinoJson.h>
#include <cstdint>
#include <cstdio>
#include <cstring>

namespace ayukost_ota {
inline bool lowerHex(const char* s, size_t n) {
    if (!s || strlen(s) != n) return false;
    for (; *s; ++s)
        if (!(*s >= '0' && *s <= '9') && !(*s >= 'a' && *s <= 'f')) return false;
    return true;
}

inline bool unhex(const char* s, uint8_t* out, size_t n) {
    if (!lowerHex(s, 2 * n)) return false;
    auto digit = [](char c) { return c >= 'a' ? c - 'a' + 10 : c - '0'; };
    for (size_t i = 0; i < n; ++i) out[i] = (digit(s[i*2]) << 4) | digit(s[i*2+1]);
    return true;
}

// Compare strict decimal versions without floating point or integer overflow.
inline bool parseVersion(const char* v, uint32_t (&parts)[3]) {
    for (unsigned i = 0; i < 3; ++i) {
        unsigned len = 0;
        parts[i] = 0;
        while (*v >= '0' && *v <= '9') {
            if (++len > 6 || (len > 1 && parts[i] == 0)) return false;
            parts[i] = parts[i] * 10 + (*v++ - '0');
        }
        if (!len || (i == 2 ? *v != 0 : *v++ != '.')) return false;
    }
    return true;
}

inline int compare(const uint32_t (&a)[3], const uint32_t (&b)[3]) {
    for (unsigned i = 0; i < 3; ++i)
        if (a[i] != b[i]) return a[i] < b[i] ? -1 : 1;
    return 0;
}

// This parser is called only AFTER signature verification. Reconstruct the
// canonical bytes to reject duplicate fields, ambiguous numbers and escapes.
inline bool parseManifest(const char* raw, const char* release, const char* current,
                          int pin, uint32_t& size, uint8_t* sha) {
    JsonDocument doc;
    if (deserializeJson(doc, raw, DeserializationOption::NestingLimit(2))) return false;
    const char* minVersion = doc["minimum_version"] | "";
    const char* target = doc["version"] | "";
    const char* hex = doc["sha256"] | "";
    uint32_t lo[3], running[3], hi[3];
    if (!parseVersion(current, running) || !parseVersion(minVersion, lo) ||
        !parseVersion(target, hi) || compare(lo, running) > 0 || compare(running, hi) >= 0 ||
        strncmp(release, "ayukost-", 8) || strcmp(release + 8, target) ||
        !unhex(hex, sha, 32) || !doc["size"].is<uint32_t>()) return false;
    size = doc["size"].as<uint32_t>();
    if (size < 288 || size > 16U*1024*1024) return false;
    char exact[513];
    const int length = snprintf(exact, sizeof(exact),
        R"({"config_schema":1,"contact_pin":%d,"hardware":"esp32-classic","minimum_version":"%s","partition_schema":"ota-ab-v1","product":"AyuKost","release_id":"%s","schema":1,"sha256":"%s","size":%u,"version":"%s"})",
        pin, minVersion, release, hex, static_cast<unsigned>(size), target);
    return length > 0 && length < int(sizeof(exact)) && !strcmp(exact, raw);
}
} // namespace ayukost_ota
