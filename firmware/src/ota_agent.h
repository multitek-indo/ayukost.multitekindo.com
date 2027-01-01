#pragma once
// Development primitive only. Caller must authenticate the signed manifest,
// authorize the device/job, serialize operations, and enforce activation policy.
// Never call from MQTT callback or the existing network control task.
#include "ota_preflight.h"
#include <esp_http_client.h>
#include <esp_crt_bundle.h>
#include <mbedtls/sha256.h>
#include <atomic>
#include <cstring>

namespace ayukost_ota {
enum class StageResult { Ready, Rejected, NetworkError, FlashError, HashError, Cancelled };
inline StageResult stageImage(const char* url, const char* authorization, uint32_t size,
    const uint8_t expectedHash[32], const std::atomic<bool>& cancel,
    std::atomic<unsigned>& progress, const esp_partition_t*& staged) {
    staged = nullptr;
    if (!url || strncmp(url, "https://", 8) || !expectedHash ||
        !imageFits(inspect(), size)) return StageResult::Rejected;
    const auto* target = esp_ota_get_next_update_partition(nullptr);
    if (!target || size > target->size) return StageResult::Rejected;
    esp_http_client_config_t cfg{};
    cfg.url = url;
    cfg.crt_bundle_attach = esp_crt_bundle_attach;
    cfg.timeout_ms = 10000;
    cfg.disable_auto_redirect = true;
    auto http = esp_http_client_init(&cfg);
    if (!http) return StageResult::NetworkError;
    if (esp_http_client_set_header(http, "Authorization", authorization) != ESP_OK) {
        esp_http_client_cleanup(http);
        return StageResult::NetworkError;
    }
    esp_ota_handle_t handle = 0;
    bool opened = false;
    mbedtls_sha256_context hash;
    mbedtls_sha256_init(&hash);
    StageResult result = StageResult::NetworkError;
    const uint32_t start = millis();
    do {
        if (cancel.load()) { result = StageResult::Cancelled; break; }
        if (esp_http_client_open(http, 0) != ESP_OK) break;
        if (esp_http_client_fetch_headers(http) != size ||
            esp_http_client_get_status_code(http) != 200) break;
        if (esp_ota_begin(target, size, &handle) != ESP_OK) {
            result = StageResult::FlashError; break;
        }
        opened = true;
        if (mbedtls_sha256_starts(&hash, 0) != 0) {
            result = StageResult::HashError; break;
        }
        uint8_t buffer[2048];
        uint32_t received = 0;
        while (received < size) {
            if (cancel.load()) { result = StageResult::Cancelled; break; }
            if (millis() - start >= 300000U) break;
            const uint32_t left = size - received;
            const int n = esp_http_client_read(http, reinterpret_cast<char*>(buffer),
                left < sizeof(buffer) ? left : sizeof(buffer));
            if (n <= 0) break;
            if (mbedtls_sha256_update(&hash, buffer, n) != 0) {
                result = StageResult::HashError; break;
            }
            if (esp_ota_write(handle, buffer, n) != ESP_OK) {
                result = StageResult::FlashError; break;
            }
            received += n;
            progress.store(received * 99U / size);
            vTaskDelay(1);
        }
        if (received != size || !esp_http_client_is_complete_data_received(http)) break;
        if (cancel.load()) { result = StageResult::Cancelled; break; }
        uint8_t actual[32];
        if (mbedtls_sha256_finish(&hash, actual) != 0 ||
            memcmp(actual, expectedHash, sizeof(actual)) != 0) {
            result = StageResult::HashError; break;
        }
        const auto err = esp_ota_end(handle);
        opened = false;
        if (err != ESP_OK) { result = StageResult::FlashError; break; }
        staged = target;
        result = StageResult::Ready;
    } while (false);
    if (opened) esp_ota_abort(handle);
    mbedtls_sha256_free(&hash);
    esp_http_client_close(http);
    esp_http_client_cleanup(http);
    return result;
}
// Deliberately no esp_ota_set_boot_partition or restart here.
} // namespace ayukost_ota
