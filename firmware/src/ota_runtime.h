#pragma once
// Include only in a generated LAB sketch, after the controller's relay helpers.
#include "ota_agent.h"
#include "ota_activation.h"
#include "ota_protocol.h"
#include "ota_signature.h"
#include <memory>
#include <new>

#if !CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE
#error "OTA LAB requires rollback support"
#endif
// Arduino-ESP32 3.2.1 otherwise accepts pending applications before setup().
extern "C" bool verifyRollbackLater() { return true; }

namespace ayukost_ota {
enum class Phase : uint8_t { Idle, Downloading, Ready, Intent, Success, Failed, Cancelled, Rollback, Unknown };
constexpr const char* labels[] = {"idle", "downloading", "ready", "activating", "succeeded",
                                  "failed", "cancelled", "rolled_back", "unknown"};
struct Record {
    uint64_t sequence = 0;
    uint32_t revision = 0, address = 0, size = 0;
    char job[33]{}, release[29]{};
    uint8_t sha[32]{};
    Phase phase = Phase::Idle;
    uint8_t schema = 1;
    uint32_t crc = 0;

    uint32_t checksum() const {
        return esp_rom_crc32_le(0, reinterpret_cast<const uint8_t*>(this), offsetof(Record, crc));
    }
};
enum class Action { Download, Activate, Cancel };
struct Command {
    Record record{};
    Action action{};
    char session[17]{}, raw[513]{}, auth[56]{};
    uint8_t signature[72]{};
    size_t sigSize = 0;
    int64_t expires = 0;
    uint32_t received = 0, generation = 0;
};

static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
static Record last{};
static QueueHandle_t queue = nullptr;
static SemaphoreHandle_t relayLock = nullptr;
static std::atomic<bool> cancel{false}, healthy{false}, enabled{false}, pending{false};
static std::atomic<unsigned> progress{0}, generation{0};
static esp_timer_handle_t deadline = nullptr;

static Record snapshot() {
    portENTER_CRITICAL(&mux);
    Record copy = last;
    portEXIT_CRITICAL(&mux);
    return copy;
}

static bool persist(Record& r, Phase phase) {
    r.phase = phase;
    r.crc = r.checksum();
    Preferences store;
    Record check{};
    const bool ok = store.begin("ayu_ota", false) &&
        store.putBytes("job", &r, sizeof(r)) == sizeof(r) &&
        store.getBytes("job", &check, sizeof(check)) == sizeof(check) &&
        !memcmp(&r, &check, sizeof(r));
    store.end();
    if (!ok) { enabled.store(false); return false; }
    portENTER_CRITICAL(&mux);
    last = r;
    portEXIT_CRITICAL(&mux);
    return true;
}

static bool restore() {
    nvs_handle_t h;
    esp_err_t err = nvs_open("ayu_ota", NVS_READONLY, &h);
    if (err == ESP_ERR_NVS_NOT_FOUND) return true;
    if (err != ESP_OK) return false;
    size_t size = sizeof(last);
    err = nvs_get_blob(h, "job", &last, &size);
    nvs_close(h);
    if (err == ESP_ERR_NVS_NOT_FOUND) return true;
    return err == ESP_OK && size == sizeof(last) && last.schema == 1 &&
           last.crc == last.checksum() && last.phase <= Phase::Unknown &&
           !last.job[32] && lowerHex(last.job, 32) && !last.release[28] &&
           !strncmp(last.release, "ayukost-", 8) && last.sequence && last.revision;
}

static bool matchesPartition(const esp_partition_t* part, const Record& r) {
    if (!part || part->address != r.address || !r.size || r.size > part->size) return false;
    uint8_t block[1024], actual[32];
    mbedtls_sha256_context hash;
    mbedtls_sha256_init(&hash);
    bool ok = mbedtls_sha256_starts(&hash, 0) == 0;
    for (size_t pos = 0; ok && pos < r.size; pos += sizeof(block)) {
        size_t n = r.size - pos;
        if (n > sizeof(block)) n = sizeof(block);
        ok = esp_partition_read(part, pos, block, n) == ESP_OK &&
             !mbedtls_sha256_update(&hash, block, n);
        vTaskDelay(1);
    }
    ok = ok && !mbedtls_sha256_finish(&hash, actual) && !memcmp(actual, r.sha, sizeof(actual));
    mbedtls_sha256_free(&hash);
    return ok;
}

static bool allowed(const Command& c) {
    return enabled.load() && !pending.load() && mqttConnected.load() &&
           c.generation == generation.load() && timeValid() && clockMs() < c.expires &&
           millis() - c.received < 12000;
}

// A single-use second check with the trusted HTTPS server, independent of MQTT.
static bool permit(const Command& c) {
    char url[300], expected[160], reply[160];
    const Record& r = c.record;
    snprintf(url, sizeof(url), "%s/api/ota/permit/%s", OTA_ORIGIN, r.job);
    const int len = snprintf(expected, sizeof(expected), "%s|%s|%s|%s|%llu|%u",
        r.job, r.release, boardId, c.session, (unsigned long long)r.sequence, unsigned(r.revision));
    if (len <= 0 || len >= int(sizeof(expected))) return false;
    esp_http_client_config_t cfg{};
    cfg.url = url;
    cfg.crt_bundle_attach = esp_crt_bundle_attach;
    cfg.timeout_ms = 4000;
    cfg.disable_auto_redirect = true;
    auto http = esp_http_client_init(&cfg);
    if (!http) return false;
    const bool ok = esp_http_client_set_header(http, "Authorization", c.auth) == ESP_OK &&
        esp_http_client_open(http, 0) == ESP_OK && esp_http_client_fetch_headers(http) == len &&
        esp_http_client_get_status_code(http) == 200 &&
        esp_http_client_read_response(http, reply, len) == len &&
        esp_http_client_is_complete_data_received(http) && !memcmp(expected, reply, len);
    esp_http_client_close(http);
    esp_http_client_cleanup(http);
    return ok;
}

static void download(Command& c) {
    Record& r = c.record;
    if (!verifyManifestSignature(reinterpret_cast<const uint8_t*>(c.raw), strlen(c.raw),
            c.signature, c.sigSize, reinterpret_cast<const uint8_t*>(OTA_PUBLIC_KEY), sizeof(OTA_PUBLIC_KEY)) ||
        !parseManifest(c.raw, r.release, VERSION, CONTACT_PIN, r.size, r.sha) ||
        !imageFits(inspect(), r.size) || !allowed(c)) return;
    const auto* next = esp_ota_get_next_update_partition(nullptr);
    if (!next || bootCheck() != BootCheck::Normal) return;
    r.address = next->address;
    progress.store(0);
    cancel.store(false);
    if (!persist(r, Phase::Downloading)) return;
    char url[300];
    snprintf(url, sizeof(url), "%s/api/ota/image/%s", OTA_ORIGIN, r.job);
    const esp_partition_t* staged = nullptr;
    const auto result = stageImage(url, c.auth, r.size, r.sha, cancel, progress, staged);
    if (result == StageResult::Ready && staged && staged->address == r.address) {
        progress.store(100);
        persist(r, Phase::Ready);
    } else if (!cancel.load()) {
        persist(r, Phase::Failed);
    }
    // A queued cancellation must be committed with its own sequence number.
}

static void process(Command& c) {
    Record prior = snapshot();
    Record& r = c.record;
    if (r.sequence <= prior.sequence) return;
    if (c.action == Action::Download) {
        if (!allowed(c) || prior.phase == Phase::Downloading || prior.phase == Phase::Ready ||
            prior.phase == Phase::Intent || prior.phase == Phase::Unknown ||
            !strcmp(prior.job, r.job)) return;
        download(c);
        return;
    }
    if (strcmp(prior.job, r.job) || strcmp(prior.release, r.release) || r.revision <= prior.revision)
        return;
    prior.sequence = r.sequence;
    prior.revision = r.revision;
    if (c.action == Action::Cancel) {
        if (prior.phase == Phase::Ready || prior.phase == Phase::Downloading)
            persist(prior, Phase::Cancelled);
        return;
    }
    if (!OTA_ACTIVATION || prior.phase != Phase::Ready || !allowed(c)) return;
    const auto* next = esp_ota_get_next_update_partition(nullptr);
    if (!matchesPartition(next, prior) || !allowed(c) || !permit(c) || !allowed(c)) return;
    if (xSemaphoreTake(relayLock, pdMS_TO_TICKS(100)) != pdTRUE) return;
    if (!readRelay() && (CONTACT_PIN < 0 || (contactReady() && !contactOn())) &&
        allowed(c) && persist(prior, Phase::Intent)) {
        if (allowed(c) && selectStagedImage(next)) esp_restart();
        persist(prior, Phase::Unknown);
    }
    xSemaphoreGive(relayLock);
}

static void worker(void*) {
    for (;;) {
        Command* cmd = nullptr;
        if (xQueueReceive(queue, &cmd, portMAX_DELAY) == pdTRUE) {
            std::unique_ptr<Command> owned(cmd);
            process(*cmd);
        }
    }
}

// Called after ordinary room/device/time/id/retain validation, on the serialized
// MQTT event task. No flash, signature, DNS, or HTTPS work in this callback.
static void receive(JsonDocument& p, int64_t expires) {
    if (!enabled.load() || pending.load() || !sessionId[0] || nvsFault || profileFault.load() ||
        strcmp(p["board"] | "", boardId) || strcmp(p["session"] | "", sessionId) ||
        !p["seq"].is<uint64_t>() || !p["rev"].is<uint32_t>()) return;
    std::unique_ptr<Command> cmd(new (std::nothrow) Command{});
    if (!cmd) return;
    auto& c = *cmd;
    auto& r = c.record;
    r.sequence = p["seq"].as<uint64_t>();
    r.revision = p["rev"].as<uint32_t>();
    Record current = snapshot();
    if (!r.revision || r.sequence <= current.sequence || !copyField(r.job, p["job"] | "") ||
        !lowerHex(r.job, 32) || !copyField(r.release, p["release"] | "") ||
        !copyField(c.session, sessionId)) return;
    c.expires = expires;
    c.received = millis();
    c.generation = generation.load();
    const char* action = p["action"] | "";
    if (!strcmp(action, "cancel")) {
        if (strcmp(current.job, r.job) || strcmp(current.release, r.release) ||
            r.revision <= current.revision) return;
        c.action = Action::Cancel;
    } else {
        const char* ticket = p["ticket"] | "";
        if (!lowerHex(ticket, 48)) return;
        snprintf(c.auth, sizeof(c.auth), "Bearer %s", ticket);
        if (!strcmp(action, "download")) {
            c.action = Action::Download;
            const char* sig = p["sig"] | "";
            c.sigSize = strlen(sig) / 2;
            if (!copyField(c.raw, p["manifest"] | "") || !c.sigSize ||
                c.sigSize > sizeof(c.signature) || !unhex(sig, c.signature, c.sigSize)) return;
        } else if (!strcmp(action, "activate")) {
            c.action = Action::Activate;
        } else return;
    }
    const bool stop = c.action == Action::Cancel;
    Command* ptr = cmd.get();
    if (xQueueSend(queue, &ptr, 0) == pdTRUE) {
        cmd.release();
        if (stop) cancel.store(true);
    }
}

static void status(JsonDocument& packet) {
    auto obj = packet["ota"].to<JsonObject>();
    const Record r = snapshot();
    const auto p = inspect();
    obj["protocol"] = 1;
    obj["activation"] = OTA_ACTIVATION;
    obj["ready"] = enabled.load() && p.dual_slots && p.rollback_configured;
    obj["slot"] = p.largest_image;
    obj["pin"] = CONTACT_PIN;
    obj["state"] = pending.load() ? "verifying" : labels[static_cast<unsigned>(r.phase)];
    obj["progress"] = progress.load();
    obj["job"] = r.job;
    obj["release"] = r.release;
    obj["seq"] = r.sequence;
    obj["rev"] = r.revision;
    if (pending.load()) healthy.store(!nvsFault && !profileFault.load() && !readRelay() &&
        (CONTACT_PIN < 0 || (contactReady() && !contactOn())));
}

static void failBoot() {
    if (bootCheck() == BootCheck::Pending) {
        rejectRunningImage();
        esp_restart();
    }
}

static void armBootGuard() {
    if (bootCheck() != BootCheck::Pending) return;
    pending.store(true);
    esp_timer_create_args_t timer{};
    timer.callback = [](void*) { esp_restart(); };
    timer.name = "ota-deadline";
    if (esp_timer_create(&timer, &deadline) != ESP_OK ||
        esp_timer_start_once(deadline, 115000000) != ESP_OK) failBoot();
}

static bool begin() {
    const auto* running = esp_ota_get_running_partition();
    const auto p = inspect();
    if (!running || !p.dual_slots || !p.rollback_configured || bootCheck() == BootCheck::Unknown ||
        !restore()) return false;
    Record r = snapshot();
    if (pending.load()) {
        if (r.phase != Phase::Intent || strcmp(r.release + 8, VERSION) ||
            !esp_ota_check_rollback_is_possible() || !matchesPartition(running, r)) return false;
    } else if (r.phase == Phase::Intent) {
        const auto* next = esp_ota_get_next_update_partition(nullptr);
        esp_ota_img_states_t state{};
        if (!next || r.address != next->address ||
            esp_ota_get_state_partition(next, &state) != ESP_OK ||
            (state != ESP_OTA_IMG_INVALID && state != ESP_OTA_IMG_ABORTED)) {
            if (!persist(r, Phase::Unknown)) return false;
        } else if (!persist(r, Phase::Rollback)) return false;
    } else if (r.phase == Phase::Downloading) {
        if (!persist(r, Phase::Failed)) return false;
    } else if (r.phase == Phase::Ready) {
        progress.store(100);
    }
    relayLock = xSemaphoreCreateMutex();
    queue = xQueueCreate(2, sizeof(Command*));
    if (!queue || !relayLock || xTaskCreate(worker, "ayu-ota", 14336, nullptr, 1, nullptr) != pdPASS)
        return false;
    enabled.store(true);
    return true;
}

static void checkBoot() {
    if (!pending.load()) return;
    if (millis() >= 110000U) { failBoot(); return; }
    if (!healthy.load() || !mqttConnected.load()) return;
    Record r = snapshot();
    if (!confirmRunningImage()) { failBoot(); return; }
    esp_timer_stop(deadline);
    esp_timer_delete(deadline);
    if (persist(r, Phase::Success)) progress.store(100);
    pending.store(false);
}

struct SetGuard {
    bool held = !pending.load() && relayLock && xSemaphoreTake(relayLock, 0) == pdTRUE;
    ~SetGuard() { if (held) xSemaphoreGive(relayLock); }
};
} // namespace ayukost_ota
