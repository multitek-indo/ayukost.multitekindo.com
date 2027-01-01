
/*
 * MULTITEK INDONESIA
 * AyuKost ESP32 Controller
 * Version: 1.0.3
 *
 * Target:
 * ESP32 Classic
 * Arduino-ESP32 3.x / ESP-IDF 5.x
 *
 * Libraries:
 * - WiFiManager by tzapu
 * - ArduinoJson 7.x
 *
 * MQTT Protocol: AyuKost v1
 */

#include <Arduino.h>
#include <WiFi.h>
#include <WiFiManager.h>
#include <ArduinoJson.h>
#include <Preferences.h>
#include <atomic>
#include <time.h>
#include <sys/time.h>

#include "driver/gpio.h"
#include "esp_crt_bundle.h"
#include "esp_timer.h"
#include "esp_random.h"
#include "esp_wifi.h"
#include "esp_sntp.h"
#include "esp_rom_crc.h"
#include "mqtt_client.h"

#if !CONFIG_IDF_TARGET_ESP32 || \
    !CONFIG_MQTT_TRANSPORT_WEBSOCKET_SECURE || \
    !CONFIG_MBEDTLS_CERTIFICATE_BUNDLE
#error "Gunakan ESP32 klasik dengan WSS dan certificate bundle aktif."
#endif

// ==================================================
// 1. DEVICE CONFIGURATION
// ==================================================

// Explicit opt-in: legacy builds remain unchanged.
// Universal builds never include per-room credentials.
#if defined(AYUKOST_OTA_UNIVERSAL) && defined(AYUKOST_OTA_COMMISSION)
#error "Select commissioning or universal build, not both"
#endif
#if !defined(AYUKOST_OTA_UNIVERSAL)
#if __has_include("ayukost_config.h")
#include "ayukost_config.h"
#else
#include "ayukost_config.example.h"
#endif
#endif
#if defined(AYUKOST_OTA_COMMISSION) || defined(AYUKOST_OTA_UNIVERSAL)
#define AYUKOST_OTA_LAB 1
#include "ota_build.h"
#include "device_migration.h"
static ayukost_ota::DeviceConfig runtimeConfig{};
static bool configReady = false;
static bool loadRuntimeConfig() {
#ifdef AYUKOST_OTA_COMMISSION
    if (!ayukost_ota::migrateLocalConfig(ROOM, URI, USER, PASSWORD, AP_PASSWORD))
        return false;
#endif
    return ayukost_ota::readDeviceConfig(runtimeConfig) == ayukost_ota::ConfigResult::Ok;
}
#endif
#ifdef AYUKOST_OTA_UNIVERSAL
#define ROOM (static_cast<int>(runtimeConfig.room))
#define URI (runtimeConfig.uri)
#define USER (runtimeConfig.username)
#define PASSWORD (runtimeConfig.password)
#define AP_PASSWORD (runtimeConfig.ap_password)
#endif

constexpr int RELAY = 25;

// Sesuaikan dengan rangkaian driver relay.
constexpr int RELAY_ON  = HIGH;
constexpr int RELAY_OFF = LOW;

// true  = pengujian logis tanpa mengaktifkan relay.
// false = mengaktifkan output GPIO.
#ifdef AYUKOST_OTA_LAB
constexpr bool BENCH_MODE = false;  // Isolated physical LAB, explicit build only.
#else
constexpr bool BENCH_MODE = true;
#endif

// HARDWARE starts OFF until a fresh, session-bound server decision.
// Optional isolated dry-contact feedback. Never connect mains to the ESP32.
#ifndef AYUKOST_CONTACT_PIN
#define AYUKOST_CONTACT_PIN -1
#endif
constexpr int CONTACT_PIN = AYUKOST_CONTACT_PIN;
static_assert(CONTACT_PIN == -1 || CONTACT_PIN == 32 || CONTACT_PIN == 33,
              "Verify an isolated input on GPIO 32 or 33, or leave disabled");

#ifdef AYUKOST_OTA_LAB
constexpr char VERSION[] = AYUKOST_FW_VERSION;
#else
constexpr char VERSION[] = "1.0.3";
#endif

#ifndef AYUKOST_OTA_UNIVERSAL
static_assert(
    ROOM >= 1 && ROOM <= 60,
    "Nomor kamar harus 1 sampai 60."
);
#endif

// ==================================================
// 2. TIMING CONFIGURATION
// ==================================================

constexpr uint32_t WIFI_RETRY_MS = 10000;
constexpr uint32_t MQTT_RETRY_MS = 5000;

constexpr int64_t MIN_VALID_TIME =
    1704067200000LL;

constexpr int64_t COMMAND_TIMEOUT_MS = 12000;
constexpr int64_t CLOCK_TOLERANCE_MS = 3000;

constexpr size_t MAX_PAYLOAD = 1024;

// ==================================================
// 3. GLOBAL VARIABLES
// ==================================================

static char deviceId[32];
static char commandTopic[64];
static char stateTopic[64];
static char apName[32];

static Preferences storage;

static bool storageReady = false;

static std::atomic<bool> mqttConnected{false};
// Accessed only by the serialized ESP-MQTT event callback.
static int subscriptionId = -1;
static char sessionId[17]{};
static char boardId[13]{};
static std::atomic<uint32_t> subscribeDeadline{0};
static uint8_t subscribeMisses = 0;
static std::atomic<bool> profileFault{false};
static uint32_t lastChange = 0;
static bool nvsFault = false, retryStorage = false;
static uint32_t lastOpen = 0;
static char recordKey[12]{};
static std::atomic<bool> relayState{false};

static int64_t newestSet = 0;

static esp_mqtt_client_handle_t mqttClient = nullptr;

// ==================================================
// 4. TIME MANAGEMENT
// ==================================================

static int64_t clockMs() {

    struct timeval tv{};

    gettimeofday(&tv, nullptr);

    return static_cast<int64_t>(tv.tv_sec) * 1000
           + tv.tv_usec / 1000;
}

static bool timeValid() {

    return clockMs() >= MIN_VALID_TIME;
}

// ==================================================
// 5. DEVICE ID AND TOPIC
// ==================================================

static void configureIdentity() {
    snprintf(boardId, sizeof(boardId), "%012llx",
             static_cast<unsigned long long>(ESP.getEfuseMac() & 0xffffffffffffULL));
    snprintf(recordKey, sizeof(recordKey), "r%02d", ROOM);

    snprintf(
        deviceId,
        sizeof(deviceId),
        "ayukost-esp-%02d",
        ROOM
    );

    snprintf(
        commandTopic,
        sizeof(commandTopic),
        "ayukost/v1/%02d/cmd",
        ROOM
    );

    snprintf(
        stateTopic,
        sizeof(stateTopic),
        "ayukost/v1/%02d/state",
        ROOM
    );

    snprintf(
        apName,
        sizeof(apName),
        "AyuKost-%02d",
        ROOM
    );
}

// ==================================================
// 6. RELAY MANAGEMENT
// ==================================================

static void writeRelay(bool on) {

    if (!BENCH_MODE) {

        lastChange = millis();
        digitalWrite(
            RELAY,
            on ? RELAY_ON : RELAY_OFF
        );
    }

    relayState.store(on);
}

static bool readRelay() {

    if (BENCH_MODE) {

        return relayState.load();
    }

    // Pembacaan level GPIO, bukan kontak fisik.
    return digitalRead(RELAY) == RELAY_ON;
}

static void configureRelay() {

    // Siapkan output latch sebelum mengaktifkan output.
    gpio_set_level(
        static_cast<gpio_num_t>(RELAY),
        RELAY_OFF
    );

    pinMode(RELAY, OUTPUT);
    if (CONTACT_PIN >= 0) pinMode(CONTACT_PIN, INPUT_PULLUP);
    lastChange = millis();

    digitalWrite(RELAY, RELAY_OFF);

    relayState.store(false);
}

// ==================================================
// 7. NON-VOLATILE STORAGE
// ==================================================

// Called only by setup before MQTT starts and then by the MQTT callback.
// A previous ON is never permission to energize a different lease or board.
static bool openStorage() {
    if (storageReady || BENCH_MODE) return true;
    const uint32_t now = millis();
    if (retryStorage && now - lastOpen < 10000U) return false;
    lastOpen = now;
    retryStorage = true;
    if (storage.begin("ayukost", false)) {
        // The old 1.0.2 "record" is intentionally never used to drive GPIO.
        const uint64_t record = storage.isKey(recordKey)
            ? storage.getULong64(recordKey, UINT64_MAX) : 0;
        if (record != UINT64_MAX) {
            if (static_cast<int64_t>(record >> 1) > newestSet)
                newestSet = static_cast<int64_t>(record >> 1);
            storageReady = true;
            nvsFault = false;
            return true;
        }
        storage.end();
    }
    nvsFault = true;
    Serial.println("[NVS] Unavailable. Retry on next PING");
    return false;
}

static bool saveState(bool on, int64_t timestamp) {
    if (!openStorage()) return false;
    const uint64_t record = (static_cast<uint64_t>(timestamp) << 1) | uint64_t(on);
    if (storage.putULong64(recordKey, record) == sizeof(record)
        && storage.getULong64(recordKey, UINT64_MAX) == record) return true;
    storage.end();
    storageReady = false;
    nvsFault = true;
    lastOpen = millis();
    return false;
}

static bool contactReady() {
    return !BENCH_MODE && CONTACT_PIN >= 0 && millis() - lastChange >= 1500U;
}

static bool contactOn() {
    return digitalRead(CONTACT_PIN) == LOW;
}

// ==================================================
// 8. MQTT RESPONSE
// ==================================================

#ifdef AYUKOST_OTA_LAB
#include "ota_runtime.h"
#endif

static bool sendResponse(
    esp_mqtt_client_handle_t client,
    const char* id,
    const char* op
) {

    if (!mqttConnected.load()) {

        return false;
    }

    JsonDocument response;

    response["room"] = ROOM;
    response["device"] = deviceId;
    response["id"] = id;
    response["op"] = op;
    response["on"] = readRelay();

    response["kind"] =
        BENCH_MODE ? "bench" : "esp32";

    response["fw"] = VERSION;
    response["board"] = boardId;
    response["session"] = sessionId;
    if (contactReady()) response["contact"] = contactOn();
    if (nvsFault) response["fault"] = "NVS_RELAY";
    if (profileFault.load()) response["wifi_unsaved"] = true;

#ifdef AYUKOST_OTA_LAB
    if (!strcmp(op, "ping")) ayukost_ota::status(response);
    char payload[896];
#else
    char payload[384];
#endif

    size_t length = serializeJson(
        response,
        payload,
        sizeof(payload)
    );

    if (length == 0 || length >= sizeof(payload)) {

        return false;
    }

    int messageId = esp_mqtt_client_enqueue(
        client,
        stateTopic,
        payload,
        static_cast<int>(length),
        1,      // QoS
        0,      // Retain false
        true
    );

    if (messageId < 0) {

        Serial.println("[MQTT] Response queue failed");

        return false;
    }

    Serial.printf(
        "[TX] %s\n",
        payload
    );

    return true;
}

// ==================================================
// 9. COMMAND VALIDATION
// ==================================================

static bool equalsBytes(
    const char* data,
    int length,
    const char* expected
) {

    return data &&
           length == static_cast<int>(strlen(expected)) &&
           memcmp(data, expected, length) == 0;
}

static bool validCommandId(const char* id) {

    if (!id || strlen(id) != 24) {

        return false;
    }

    for (size_t i = 0; i < 24; i++) {

        char c = id[i];

        bool valid =
            (c >= '0' && c <= '9') ||
            (c >= 'a' && c <= 'f');

        if (!valid) {

            return false;
        }
    }

    return true;
}

// ==================================================
// 10. MQTT COMMAND HANDLER
// ==================================================

static void onData(esp_mqtt_event_handle_t event) {

    if (!mqttConnected.load()) return;

    // Abaikan retained command.
    if (event->retain) {

        Serial.println("[DROP] Retained command");

        return;
    }

    // Backend mengirim payload kecil.
    // Fragmented payload tidak dieksekusi.
    if (event->current_data_offset != 0) return;

    if (event->data_len != event->total_data_len) {

        Serial.println("[DROP] Fragmented payload");

        return;
    }

    if (event->data_len <= 0 ||
        event->data_len > static_cast<int>(MAX_PAYLOAD)) {

        return;
    }

    if (!equalsBytes(
            event->topic,
            event->topic_len,
            commandTopic)) {

        return;
    }

    JsonDocument packet;

    DeserializationError error = deserializeJson(
        packet,
        event->data,
        event->data_len,
        DeserializationOption::NestingLimit(4)
    );

    if (error || !packet.is<JsonObject>()) {

        Serial.println("[DROP] Invalid JSON");

        return;
    }

    // Validasi nomor kamar.
    if (!packet["room"].is<int>() ||
        packet["room"].as<int>() != ROOM) {

        Serial.println("[DROP] Wrong room");

        return;
    }

    // Validasi identitas perangkat.
    if (strcmp(
            packet["device"] | "",
            deviceId) != 0) {

        Serial.println("[DROP] Wrong device");

        return;
    }

    const char* id = packet["id"] | "";
    const char* op = packet["op"] | "";

    if (!validCommandId(id)) {

        Serial.println("[DROP] Invalid command ID");

        return;
    }

    bool isPing = strcmp(op, "ping") == 0;
    bool isSet  = strcmp(op, "set") == 0;

    bool isOta = false;
#ifdef AYUKOST_OTA_LAB
    isOta = !strcmp(op, "ota");
#endif
    if (!isPing && !isSet && !isOta) {

        Serial.println("[DROP] Invalid operation");

        return;
    }

    // Validasi waktu.
    if (!timeValid() ||
        !packet["ts"].is<int64_t>() ||
        !packet["expires"].is<int64_t>()) {

        Serial.println("[DROP] Invalid clock");

        return;
    }

    int64_t now = clockMs();

    int64_t created =
        packet["ts"].as<int64_t>();

    int64_t expires =
        packet["expires"].as<int64_t>();

    if (
        created < now - COMMAND_TIMEOUT_MS ||
        created > now + CLOCK_TOLERANCE_MS ||
        expires <= now ||
        expires <= created ||
        expires > created + COMMAND_TIMEOUT_MS
    ) {

        Serial.println("[DROP] Expired command");

        return;
    }

    // PING: hanya melaporkan status.
    if (isPing) {
        if (!BENCH_MODE) openStorage();
        sendResponse(event->client, id, op);

        return;
    }

#ifdef AYUKOST_OTA_LAB
    if (isOta) {
        ayukost_ota::receive(packet, expires);
        return;
    }
    ayukost_ota::SetGuard guard;
    if (!guard.held) return;
#endif
    // SET: harus berisi boolean.
    if (!packet["on"].is<bool>()) {

        Serial.println("[DROP] Invalid relay value");

        return;
    }

    bool requestedState = packet["on"].as<bool>();

    // A reconnect invalidates every SET from the preceding session.
    // The LAB command intentionally uses the legacy RAM-only format.
    if (!BENCH_MODE) {
        if (!sessionId[0] || strcmp(packet["session"] | "", sessionId) != 0) return;
        if (!openStorage() || (contactReady() && contactOn() != readRelay())) {
            sendResponse(event->client, id, op);
            return;
        }
    }

    // Tolak perintah yang lebih lama.
    if (created < newestSet) {

        Serial.println("[DROP] Outdated SET");

        return;
    }

    // MQTT QoS 1 dapat mengirim duplikat.
    if (created == newestSet) {

        if (requestedState == readRelay()) {

            sendResponse(event->client, id, op);
        }

        return;
    }

    // Simpan perintah sebelum mengubah output.
    // Jika NVS gagal, pertahankan output sebelumnya.
    if (!BENCH_MODE && !saveState(requestedState, created)) {

        Serial.println("[NVS] Write failed");

        sendResponse(event->client, id, op);

        return;
    }

    newestSet = created;

    // Hindari switching GPIO jika status sudah sama.
    if (requestedState != readRelay()) {

        writeRelay(requestedState);

        Serial.printf(
            "[RELAY] Room %02d: %s\n",
            ROOM,
            requestedState ? "ON" : "OFF"
        );
    }

    // ACK menggunakan status output aktual.
    sendResponse(event->client, id, op);
}

// ==================================================
// 11. MQTT EVENT HANDLER
// ==================================================

// ESP-MQTT owns reconnect and subscribes from its serialized CONNECTED event.
// Request a clean reconnect on missing or negative SUBACK, without a board reset.
static void armSubscribeTimer() {
    const uint32_t delayMs = (10000U << subscribeMisses) + ROOM * 31U;
    if (subscribeMisses < 3) ++subscribeMisses;
    uint32_t when = millis() + delayMs;
    subscribeDeadline.store(when ? when : 1U);
}

static void superviseSubscription(esp_mqtt_client_handle_t client) {
    uint32_t deadline = subscribeDeadline.load();
    if (!client || !deadline || static_cast<int32_t>(millis() - deadline) < 0) return;
    if (subscribeDeadline.compare_exchange_strong(deadline, 0) && !mqttConnected.load()) {
        Serial.println("[MQTT] Retry subscription via reconnect");
        esp_mqtt_client_disconnect(client);
    }
}

static void mqttEvent(
    void*,
    esp_event_base_t,
    int32_t eventId,
    void* eventData
) {

    auto event =
        static_cast<esp_mqtt_event_handle_t>(eventData);

    switch (eventId) {

        case MQTT_EVENT_CONNECTED:

            mqttConnected.store(false);

            snprintf(sessionId, sizeof(sessionId), "%08x%08x",
                     static_cast<unsigned>(esp_random()), static_cast<unsigned>(esp_random()));
            armSubscribeTimer();
            subscriptionId = esp_mqtt_client_subscribe(event->client, commandTopic, 1);
            if (subscriptionId < 0) {

                Serial.println("[MQTT] Subscribe failed. Retry scheduled");
            }

            break;

        case MQTT_EVENT_SUBSCRIBED:

            // One topic at QoS 1. Accept only the matching successful SUBACK.
            if (event->msg_id != subscriptionId || subscriptionId < 0) break;
            subscriptionId = -1;
            if (!event->data || event->data_len != 1 ||
                static_cast<uint8_t>(event->data[0]) > 1) {
                mqttConnected.store(false);
                Serial.println("[MQTT] Command topic rejected. Check ACL.");
                break;
            }
            subscribeDeadline.store(0);
            subscribeMisses = 0;
            mqttConnected.store(true);

            Serial.println("[MQTT] Subscription ready");

            Serial.printf(
                "[MQTT] Topic: %s\n",
                commandTopic
            );

            break;

        case MQTT_EVENT_DISCONNECTED:
#ifdef AYUKOST_OTA_LAB
            ++ayukost_ota::generation;
#endif
            subscribeDeadline.store(0);
            sessionId[0] = 0;

            subscriptionId = -1;
            mqttConnected.store(false);

            Serial.println("[MQTT] Disconnected");

            // Jangan mengubah status relay.

            break;

        case MQTT_EVENT_DATA:

            onData(event);

            break;

        case MQTT_EVENT_ERROR:

            Serial.println(
                "[MQTT] Check TLS, broker and credentials"
            );

            break;

        default:

            break;
    }
}

// ==================================================
// 12. MQTT INITIALIZATION
// ==================================================

static esp_mqtt_client_handle_t startMqtt() {

    esp_mqtt_client_config_t cfg{};

    cfg.broker.address.uri = URI;

    cfg.broker.verification.crt_bundle_attach =
        esp_crt_bundle_attach;

    cfg.credentials.client_id = deviceId;

    cfg.credentials.username = USER;

    cfg.credentials.authentication.password =
        PASSWORD;

    cfg.session.keepalive = 30;

    // Clean session untuk menghindari antrean
    // command lama dari sesi sebelumnya.
    cfg.session.disable_clean_session = false;

    cfg.network.reconnect_timeout_ms = 5000;

    cfg.network.timeout_ms = 5000;

    cfg.buffer.size = 2048;

    cfg.buffer.out_size = 1024;

    cfg.outbox.limit = 4096;

#ifdef AYUKOST_OTA_LAB
    cfg.task.stack_size = 8192;
#else
    cfg.task.stack_size = 6144;
#endif

    auto client = esp_mqtt_client_init(&cfg);

    if (!client) {

        return nullptr;
    }

    if (
        esp_mqtt_client_register_event(
            client,
            MQTT_EVENT_ANY,
            mqttEvent,
            nullptr
        ) != ESP_OK
        ||
        esp_mqtt_client_start(client) != ESP_OK
    ) {

        esp_mqtt_client_destroy(client);

        return nullptr;
    }

    return client;
}

// ==================================================
// 13. WIFI RECOVERY
// ==================================================

namespace wifiRecovery {

constexpr uint32_t CONNECT_MS = 15000;
constexpr uint32_t PORTAL_MS = 180000;
constexpr uint32_t STABLE_MS = 30000;
constexpr uint32_t VALIDATE_MS = 90000;
constexpr uint32_t RESTART_MS = 300000;
constexpr uint32_t BUTTON_MS = 5000;
constexpr uint8_t BUTTON = 0;  // BOOT on a classic ESP32 DevKit, after startup
constexpr uint8_t ATTEMPTS = 3;
constexpr char PRIMARY[] = "ayu_wifi";
constexpr char BACKUP[] = "ayu_backup";
static std::atomic<bool> synced{false};
static std::atomic<uint32_t> heartbeat{0};

// One NVS blob per profile. The marker is added only after validation.
// CRC detects damaged records. It does not encrypt credentials.
struct Profile {
    char ssid[33]{};
    char password[65]{};
    uint8_t version = 1;
    uint8_t verified = 0;
    uint32_t crc = 0;

    bool present() const { return ssid[0] != 0; }
    bool same(const Profile& other) const {
        return !strcmp(ssid, other.ssid) && !strcmp(password, other.password);
    }
    uint32_t checksum() const {
        return esp_rom_crc32_le(0, reinterpret_cast<const uint8_t*>(this), offsetof(Profile, crc));
    }
    bool valid() const {
        return version == 1 && verified == 1 && present() && !ssid[32] && !password[64]
            && crc == checksum();
    }
};

static Profile load(const char* space) {
    Preferences nvs;
    Profile p;
    if (!nvs.begin(space, true)) return {};
    const bool ok = nvs.getBytesLength("profile") == sizeof(p) &&
                    nvs.getBytes("profile", &p, sizeof(p)) == sizeof(p);
    nvs.end();
    return ok && p.valid() ? p : Profile{};
}

static bool save(const char* space, const Profile& p) {
    Preferences nvs;
    if (!p.valid() || !nvs.begin(space, false)) return false;
    const bool ok = nvs.putBytes("profile", &p, sizeof(p)) == sizeof(p);
    nvs.end();
    return ok && load(space).same(p);
}

static bool promote(Profile p) {
    const Profile previous = load(PRIMARY);
    if (previous.same(p)) return true;
    // Preserve the last working network before replacing it, even on power loss.
    if (previous.present() && !load(BACKUP).same(previous) && !save(BACKUP, previous))
        return false;
    p.verified = 1;
    p.crc = p.checksum();
    return save(PRIMARY, p);
}

// Read the driver profile once for upgrades from 1.0.1, and after portal input.
// The ESP-IDF buffers may be full and have no trailing NUL.
static Profile stationProfile() {
    wifi_config_t cfg{};
    Profile p;
    if (esp_wifi_get_config(WIFI_IF_STA, &cfg) == ESP_OK) {
        memcpy(p.ssid, cfg.sta.ssid, sizeof(cfg.sta.ssid));
        memcpy(p.password, cfg.sta.password, sizeof(cfg.sta.password));
    }
    return p;
}

static bool hasIP() {
    return WiFi.status() == WL_CONNECTED && uint32_t(WiFi.localIP()) != 0;
}

static void stopRadio() {
    // Do not clear the SDK's saved credentials or touch the relay.
    WiFi.persistent(false);
    WiFi.mode(WIFI_OFF);
}

class Recovery {
    enum class Phase { Portal, Wait, Joining, Online };
    WiFiManager wm;
    Profile primary, backup, candidate;
    Phase phase = Phase::Wait;
    uint32_t since = 0, offlineSince = 0, pressedAt = 0;
    uint8_t failures = 0;
    bool secondary = false, submitted = false, pressed = false, handled = false;
    bool needsSave = false, warned = false;
    uint8_t saveAttempts = 0;
    uint32_t lastSave = 0;

    const Profile& selected() const {
        if (candidate.present()) return candidate;
        return secondary ? backup : primary;
    }

    void reload() {
        const Profile stored = load(PRIMARY);
        const Profile fallback = load(BACKUP);
        // Keep the in-memory profile if a read fails during recovery.
        if (stored.present()) primary = stored;
        if (fallback.present()) backup = fallback;
        if (!primary.present() && backup.present()) {
            primary = backup;
            backup = {};
        }
        if (primary.same(backup)) backup = {};
        if (!backup.present()) secondary = false;
    }

    bool requested(uint32_t now) {
        if (digitalRead(BUTTON) != LOW) {
            pressed = handled = false;
        } else if (!pressed) {
            pressed = true;
            pressedAt = now;
        } else if (!handled && now - pressedAt >= BUTTON_MS) {
            handled = true;
            return true;
        }
        return false;
    }

    void waitRetry() {
        phase = Phase::Wait;
        since = millis();
    }

    void portal() {
        if (strlen(AP_PASSWORD) < 8 || strlen(AP_PASSWORD) > 63 ||
            !strcmp(AP_PASSWORD, "GANTI_PASSWORD_AP")) {
            Serial.println("[WiFi] Configure a unique AP_PASSWORD first");
            if (!primary.present()) waitRetry();
            return;
        }
        stopRadio();
        candidate = {};
        submitted = false;
        secondary = false;
        failures = 0;
        phase = Phase::Portal;
        since = millis();
        Serial.printf("[WiFi] Setup AP %s (180 s)\n", apName);
        // In non-blocking mode startConfigPortal can return false on success.
        wm.startConfigPortal(apName, AP_PASSWORD);
    }

    void join() {
        if (!selected().present()) {
            portal();
            return;
        }
        WiFi.persistent(false);
        WiFi.setAutoReconnect(false);  // one retry scheduler, no competing attempts
        phase = Phase::Joining;
        since = millis();
        Serial.printf("[WiFi] Join %s %u/%u\n",
                      candidate.present() ? "candidate" : secondary ? "backup" : "primary",
                      unsigned(failures + 1), unsigned(ATTEMPTS));
        if (WiFi.mode(WIFI_STA) && esp_wifi_set_storage(WIFI_STORAGE_RAM) == ESP_OK)
            WiFi.begin(selected().ssid, selected().password);
    }

    void rejectCandidate() {
        Serial.println("[WiFi] Candidate not confirmed. Stored profiles retained");
        candidate = {};
        stopRadio();
        offlineSince = millis();
        waitRetry();
    }

    void processPortal(uint32_t now) {
        // Elapsed time is independent of portal traffic and survives millis() wrap.
        if (now - since < PORTAL_MS && wm.getConfigPortalActive()) wm.process();
        const bool expired = millis() - since >= PORTAL_MS;
        if (!submitted && !expired && wm.getConfigPortalActive()) return;
        if (submitted && !expired) candidate = stationProfile();
        if (wm.getConfigPortalActive()) wm.stopConfigPortal();
        stopRadio();
        offlineSince = millis();
        if (candidate.present() || primary.present()) join();
        else waitRetry();  // unconfigured boards reopen the portal after a pause
    }

    void failed() {
        if (candidate.present()) {
            rejectCandidate();
            return;
        }
        esp_wifi_disconnect();
        if (++failures >= ATTEMPTS) {
            failures = 0;
            stopRadio();
            reload();
            secondary = backup.present() && !secondary;
            Serial.println("[WiFi] Radio reset. Profiles reloaded");
        }
        waitRetry();
    }

    void connected() {
        phase = Phase::Online;
        since = millis();
        failures = 0;
        warned = false;
        needsSave = candidate.present() || !selected().verified;
        saveAttempts = 0;
        profileFault.store(false);
        // Do not accept a valid clock left over from a different network.
        esp_sntp_stop();
        synced.store(false);
        configTime(0, 0, "pool.ntp.org", "time.google.com");
        Serial.println("[WiFi] Got IP. Waiting for fresh NTP");
    }

    void online(uint32_t now) {
        if (!hasIP()) {
            offlineSince = now;
            if (candidate.present()) rejectCandidate();
            else failedAfterLoss();
            return;
        }
        const bool ntp = synced.load() && timeValid();
        if (!ntp && !warned && now - since >= VALIDATE_MS) {
            warned = true;
            Serial.println("[WiFi] IP OK, NTP unavailable. Check DNS/Internet/UDP 123");
            // Only abandon an unverified change when we have a known fallback.
            if (candidate.present() && primary.present()) rejectCandidate();
            return;
        }
        if (!needsSave || now - since < STABLE_MS || !ntp) return;
        constexpr uint32_t waits[] = {0, 10000, 30000, 120000};
        if (saveAttempts >= 4 || now - lastSave < waits[saveAttempts]) return;
        lastSave = now;
        ++saveAttempts;
        const Profile current = stationProfile();
        if (!current.present() || !current.same(selected()) || !promote(current)) {
            profileFault.store(true);
            Serial.println(saveAttempts == 4 ? "[WiFi] Profile not saved. Check NVS and retry setup"
                                             : "[WiFi] Save failed. Retry scheduled");
            return;
        }
        needsSave = false;
        profileFault.store(false);
        candidate = {};
        secondary = false;
        reload();
        Serial.println("[WiFi] Profile verified (30 s + fresh NTP)");
    }

    void failedAfterLoss() {
        esp_wifi_disconnect();
        Serial.println("[WiFi] Lost IP. Retrying in 10 s");
        waitRetry();
    }

public:
    void begin() {
        pinMode(BUTTON, INPUT_PULLUP);
        reload();
        if (!primary.present() && WiFi.mode(WIFI_STA)) {
            primary = stationProfile();  // provisional legacy SDK profile
            stopRadio();
        }
        sntp_set_time_sync_notification_cb([](struct timeval*) { synced.store(true); });
        wm.setDebugOutput(false);
        wm.setRestorePersistent(false);
        wm.setConfigPortalBlocking(false);
        wm.setWebPortalClientCheck(false);
        wm.setAPClientCheck(false);
        // The application owns the hard deadline and the actual STA connection.
        wm.setConfigPortalTimeout(0);
        wm.setSaveConnect(false);
        wm.setSaveConnectTimeout(1);
        wm.setSaveConfigCallback([this]() { submitted = true; });
        offlineSince = millis();
        join();
    }

    bool tick() {
        const uint32_t now = millis();
        if (requested(now) && phase != Phase::Portal) {
            portal();
        } else if (phase == Phase::Portal) {
            processPortal(now);
        } else if (phase == Phase::Online) {
            online(now);
        } else if (phase == Phase::Joining && hasIP()) {
            connected();
        } else if (BENCH_MODE && primary.present() && now - offlineSince >= RESTART_MS) {
            Serial.println("[WiFi] BENCH offline 5 min. Restart");
            ESP.restart();
        } else if (phase == Phase::Joining && now - since >= CONNECT_MS) {
            failed();
        } else if (phase == Phase::Wait && now - since >= WIFI_RETRY_MS) {
            join();
        }
        return phase == Phase::Online;
    }
};

// Independent heartbeat. Never reset a hardware controller on a network fault.
static void supervise() {
    static bool reported = false;
    const uint32_t last = heartbeat.load();
    if (millis() - last < RESTART_MS) {
        reported = false;
    } else if (!reported) {
        reported = true;
        Serial.println("[SYSTEM] Network task stalled for 5 min");
        if (BENCH_MODE) ESP.restart();
    }
}
}  // namespace wifiRecovery

static void networkTask(void*) {

    // Sebarkan waktu koneksi 60 ESP32 setelah
    // pemadaman listrik agar tidak serentak.
    uint32_t bootDelay =
        static_cast<uint32_t>(ROOM - 1) * 250U;

    vTaskDelay(pdMS_TO_TICKS(bootDelay));

    static wifiRecovery::Recovery wifi;
    wifi.begin();

    uint32_t lastMqttTry = millis() - MQTT_RETRY_MS;

    uint32_t lastDiagnostic = millis();

    for (;;) {

        wifiRecovery::heartbeat.store(millis());
        const bool online = wifi.tick();
        superviseSubscription(mqttClient);
        const uint32_t now = millis();

        if (online &&
            !mqttClient &&
            timeValid() &&
            now - lastMqttTry >= MQTT_RETRY_MS
        ) {

            lastMqttTry = now;

            mqttClient = startMqtt();

            if (!mqttClient) {

                Serial.println("[MQTT] Start failed");
            }
        }

        // Diagnostik lokal tanpa membebani broker.
        if (now - lastDiagnostic >= 60000U) {

            lastDiagnostic = now;

            Serial.printf(
                "[SYSTEM] WiFi=%d MQTT=%d "
                "RSSI=%d Heap=%u Relay=%s\n",
                WiFi.status() == WL_CONNECTED,
                mqttConnected.load(),
                WiFi.RSSI(),
                static_cast<unsigned>(ESP.getFreeHeap()),
                readRelay() ? "ON" : "OFF"
            );
        }

        vTaskDelay(pdMS_TO_TICKS(50));
    }
}

// ==================================================
// 14. SETUP
// ==================================================

void setup() {

    // Bench is RAM-only. Never drive the pin or touch the field NVS record.
    if (!BENCH_MODE) configureRelay();

    Serial.begin(115200);

#if defined(AYUKOST_OTA_COMMISSION) || defined(AYUKOST_OTA_UNIVERSAL)
    ayukost_ota::armBootGuard();
    Serial.println(OTA_IMAGE_MARKER);
    configReady = loadRuntimeConfig();
    if (!configReady) {
        ayukost_ota::failBoot();
        Serial.println("[CONFIG] Invalid or unavailable device configuration; network disabled");
        return;
    }
#endif
    configureIdentity();

    if (!BENCH_MODE) openStorage();
#ifdef AYUKOST_OTA_LAB
    if (!storageReady || !ayukost_ota::begin()) {
        configReady = false;
        ayukost_ota::failBoot();
        Serial.println("[OTA] LAB preflight failed, output remains OFF");
        return;
    }
#endif

    Serial.println();
    Serial.println("==============================");
    Serial.println("MULTITEK - AYUKOST CONTROLLER");
    Serial.println("==============================");

    Serial.printf("Firmware : %s\n", VERSION);
    Serial.printf("Room     : %02d\n", ROOM);
    Serial.printf("Device   : %s\n", deviceId);

    Serial.printf(
        "Mode     : %s\n",
        BENCH_MODE ? "BENCH" : "HARDWARE"
    );

    Serial.printf("Command  : %s\n", commandTopic);
    Serial.printf("State    : %s\n", stateTopic);

    Serial.printf(
        "Relay    : %s\n",
        readRelay() ? "ON" : "OFF"
    );

    wifiRecovery::heartbeat.store(millis());
    if (xTaskCreate(
            networkTask,
            "ayukost-net",
            8192,
            nullptr,
            1,
            nullptr
        ) != pdPASS) {

        Serial.println("[SYSTEM] Network task failed");

        // Output tetap dipertahankan.
        // Supervisor BENCH memantau heartbeat task.
    }
}

// ==================================================
// 15. MAIN LOOP
// ==================================================

void loop() {
#if defined(AYUKOST_OTA_COMMISSION) || defined(AYUKOST_OTA_UNIVERSAL)
    ayukost_ota::checkBoot();
    if (!configReady) { vTaskDelay(pdMS_TO_TICKS(1000)); return; }
#endif

    wifiRecovery::supervise();

    // Disediakan untuk pengembangan:
    // - Power monitoring
    // - PZEM-004T
    // - Local override
    // - Temperature monitoring

    vTaskDelay(pdMS_TO_TICKS(100));
}
