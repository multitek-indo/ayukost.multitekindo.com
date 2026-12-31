// Only the I/O is simulated. The controller source is extracted by test_wifi_recovery.py.
#include <atomic>
#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <functional>
#include <map>
#include <string>
#include <vector>
#include <sys/time.h>

constexpr bool BENCH_MODE = TEST_BENCH;
constexpr char apName[] = "AyuKost-60", AP_PASSWORD[] = "synthetic-test";
constexpr int LOW = 0, INPUT_PULLUP = 1, WIFI_STA = 1, WIFI_OFF = 0, WL_CONNECTED = 3;
constexpr int WIFI_IF_STA = 0, WIFI_STORAGE_RAM = 1, ESP_OK = 0;
struct wifi_config_t { struct { uint8_t ssid[32], password[64]; } sta; };
std::atomic<bool> profileFault{false};
struct Lab {
    uint32_t now = 0;
    bool button = false, ip = false, associated = false, persistent = true, portal = false;
    bool submit = false, haveTime = true;
    int writes = 0, resets = 0, portals = 0, processes = 0, radiosOff = 0;
    std::string failWrite;
    std::vector<std::string> joins;
    std::map<std::string, std::string> nvs;
    wifi_config_t config{};
    void network(const char* name, const char* pass = "synthetic") {
        config = {};
        assert(strlen(name) <= 32 && strlen(pass) <= 64);
        memcpy(config.sta.ssid, name, strlen(name));
        memcpy(config.sta.password, pass, strlen(pass));
    }
    void drop() { ip = associated = false; }
} lab;
uint32_t millis() { return lab.now; }
void pinMode(int pin, int mode) { assert(pin == 0 && mode == INPUT_PULLUP); }
int digitalRead(int pin) { assert(pin == 0); return !lab.button; }
struct { void restart() { ++lab.resets; } } ESP;
struct {
    void println(const char*) {}
    template<class... T> void printf(const char*, T...) {}
} Serial;
int esp_wifi_get_config(int, wifi_config_t* cfg) { *cfg = lab.config; return ESP_OK; }
int esp_wifi_set_storage(int mode) { assert(mode == WIFI_STORAGE_RAM); return ESP_OK; }
int esp_wifi_disconnect() { lab.drop(); return ESP_OK; }
struct {
    bool mode(int m) {
        if (m == WIFI_OFF) {
            ++lab.radiosOff;
            lab.drop();
            lab.config = {};
        }
        return true;
    }
    void persistent(bool value) { lab.persistent = value; }
    void setAutoReconnect(bool on) { assert(!on); }
    void begin(const char* ssid, const char* password) {
        assert(!lab.persistent && !lab.portal);
        lab.network(ssid, password);
        lab.joins.emplace_back(ssid);
    }
    int status() { return lab.associated ? WL_CONNECTED : 0; }
    uint32_t localIP() { return lab.ip; }
} WiFi;
struct WiFiManager {
    std::function<void()> onSave;
    void setDebugOutput(bool x) { assert(!x); }
    void setRestorePersistent(bool x) { assert(!x); }
    void setConfigPortalBlocking(bool x) { assert(!x); }
    void setWebPortalClientCheck(bool x) { assert(!x); }
    void setAPClientCheck(bool x) { assert(!x); }
    void setConfigPortalTimeout(int) {}
    void setSaveConnect(bool x) { assert(!x); }
    void setSaveConnectTimeout(int) {}
    void setSaveConfigCallback(std::function<void()> fn) { onSave = fn; }
    bool getConfigPortalActive() { return lab.portal; }
    bool startConfigPortal(const char*, const char*) {
        assert(!lab.persistent && !lab.portal);
        ++lab.portals;
        lab.portal = true;
        return false;  // WiFiManager returns before any connection
    }
    void process() {
        ++lab.processes;
        if (lab.submit) { lab.submit = false; onSave(); }
    }
    void stopConfigPortal() { lab.portal = false; }
};
struct Preferences {
    std::string ns;
    bool begin(const char* name, bool ro) {
        ns = name;
        assert(ns == "ayu_wifi" || ns == "ayu_backup");  // never use the relay record
        return !ro || lab.nvs.count(ns);
    }
    size_t getBytesLength(const char*) { return lab.nvs[ns].size(); }
    size_t getBytes(const char*, void* buf, size_t size) {
        memcpy(buf, lab.nvs[ns].data(), size);
        return size;
    }
    size_t putBytes(const char*, const void* buf, size_t size) {
        if (ns == lab.failWrite) return 0;
        ++lab.writes;
        lab.nvs[ns].assign(static_cast<const char*>(buf), size);
        return size;
    }
    void end() {}
};
// Substitute checksum for fault injection only. Target build uses the ESP32 ROM.
uint32_t esp_rom_crc32_le(uint32_t x, const uint8_t* bytes, uint32_t count) {
    while (count--) x = x * 31 + *bytes++;
    return x;
}
void (*syncClock)(timeval*) = nullptr;
void sntp_set_time_sync_notification_cb(void (*cb)(timeval*)) { syncClock = cb; }
void esp_sntp_stop() {}
void configTime(int, int, const char*, const char*) {}
bool timeValid() { return lab.haveTime; }

#include "recovery.inc"

using namespace wifiRecovery;
bool step(Recovery& r, uint32_t ms) { lab.now += ms; return r.tick(); }
void button(Recovery& r) {
    lab.button = true;
    step(r, 0);
    step(r, 4999);
    assert(!lab.portal);
    step(r, 1);
    assert(lab.portal);
    lab.button = false;
    step(r, 1);
}
void submit(Recovery& r, const char* name) {
    lab.network(name);
    lab.submit = true;
    step(r, 1);
    assert(!lab.portal && lab.joins.back() == name);
}
void address(Recovery& r) {
    lab.ip = lab.associated = true;
    assert(step(r, 1));
}
void validate(Recovery& r) {
    address(r);
    syncClock(nullptr);
    assert(step(r, STABLE_MS));
}

int main() {
    lab.now = UINT32_MAX - 5000;  // force millis wrap during provisioning
    Recovery r;
    r.begin();
    assert(lab.portal);
    for (int i = 0; i < 179; ++i) step(r, 1000);
    assert(lab.processes == 179 && lab.portal);
    step(r, 1000);
    assert(!lab.portal && !lab.writes);
    step(r, WIFI_RETRY_MS);
    assert(lab.portal && lab.portals == 2);
    submit(r, "first");
    lab.associated = true;
    assert(!step(r, 1));  // no DHCP address
    address(r);
    syncClock(nullptr);
    step(r, STABLE_MS - 1);
    assert(!lab.writes);
    step(r, 1);
    assert(lab.writes == 1 && !strcmp(load(PRIMARY).ssid, "first"));
    auto first = lab.nvs;
    button(r);
    submit(r, "bad-password");
    step(r, CONNECT_MS);
    step(r, WIFI_RETRY_MS);
    assert(lab.joins.back() == "first" && lab.nvs == first);
    validate(r);
    button(r);
    submit(r, "no-internet");
    address(r);  // previous NTP sync must not validate this network
    step(r, VALIDATE_MS);
    step(r, WIFI_RETRY_MS);
    assert(lab.joins.back() == "first" && lab.writes == 1);
    address(r);
    step(r, RESTART_MS * 4);
    assert(!lab.resets && lab.writes == 1);  // no NTP or MQTT, but IP remains
    button(r);
    submit(r, "second");
    validate(r);
    assert(!strcmp(load(PRIMARY).ssid, "second") && !strcmp(load(BACKUP).ssid, "first"));
    assert(lab.writes == 3);
    button(r);
    step(r, PORTAL_MS);
    assert(lab.joins.back() == "second" && !lab.portal);
    validate(r);
    lab.drop();
    step(r, 1);
    step(r, WIFI_RETRY_MS);
    int off = lab.radiosOff;
    for (int n = 0; n < 3; ++n) {
        assert(lab.joins.back() == "second");
        step(r, CONNECT_MS);
        step(r, WIFI_RETRY_MS);
    }
    assert(lab.radiosOff > off && lab.joins.back() == "first");
    validate(r);
    assert(lab.writes == 3);  // no rotation or writes on automatic fallback
    const auto saved = lab.nvs;
    button(r);
    submit(r, "third");
    lab.failWrite = BACKUP;
    validate(r);
    assert(lab.nvs == saved);
    lab = Lab{};
    lab.nvs = saved;
    lab.nvs[PRIMARY][0] ^= 1;
    Recovery corrupted;
    corrupted.begin();
    assert(lab.joins.back() == "first" && !lab.portal);
    lab = Lab{};
    lab.network("legacy");
    Recovery upgrade;
    upgrade.begin();
    assert(!lab.portal && lab.joins.back() == "legacy");
    validate(upgrade);
    assert(lab.writes == 1);
    lab.drop();
    step(upgrade, 0);
    for (int i = 1; i < 300; ++i) step(upgrade, 1000);
    assert(!lab.resets && !lab.portals);
    step(upgrade, 1000);
    assert(lab.resets == int(BENCH_MODE));
    heartbeat.store(millis());
    supervise();
    lab.now += RESTART_MS;
    supervise();
    supervise();
    assert(lab.resets == 2 * int(BENCH_MODE));
    assert(!lab.portals && lab.writes == 1);

    // First install without NTP: keep the new link in RAM until a fresh sync.
    lab = Lab{};
    Recovery initial;
    initial.begin();
    submit(initial, "unconfirmed");
    address(initial);
    step(initial, RESTART_MS * 2);
    assert(!lab.writes && !lab.resets && hasIP());
    lab.drop();
    step(initial, 1);
    step(initial, WIFI_RETRY_MS);
    assert(!lab.writes && lab.portal);
    submit(initial, "unconfirmed");
    address(initial);
    lab.haveTime = false;
    syncClock(nullptr);
    step(initial, STABLE_MS);
    assert(!lab.writes);
    lab.haveTime = true;
    syncClock(nullptr);
    step(initial, 1);
    assert(lab.writes == 1);

    // Only an edge can reopen the manual portal. A stuck BOOT must not trap STA.
    lab.button = true;
    step(initial, 1);
    step(initial, BUTTON_MS);
    assert(lab.portal);
    step(initial, PORTAL_MS);
    int count = lab.portals;
    validate(initial);
    assert(!lab.portal && lab.portals == count && lab.writes == 1);

    // Legacy ESP-IDF fields are allowed to use all 32 / 64 bytes without a NUL.
    lab = Lab{};
    const std::string fullName(32, 'a'), fullKey(64, 'b');
    lab.network(fullName.c_str(), fullKey.c_str());
    Recovery full;
    full.begin();
    validate(full);
    assert(load(PRIMARY).ssid == fullName && load(PRIMARY).password == fullKey);
    auto before = lab.nvs[PRIMARY];
    lab.failWrite = PRIMARY;
    button(full);
    submit(full, "alternate");
    validate(full);
    assert(lab.nvs[PRIMARY] == before && lab.nvs[BACKUP] == before);
    assert(profileFault);
    lab.failWrite.clear();
    step(full, 9999);
    assert(lab.nvs[PRIMARY] == before);
    step(full, 1);
    assert(!profileFault && !strcmp(load(PRIMARY).ssid, "alternate"));
    // A permanently failing flash must not be written every tick.
    button(full);
    submit(full, "another");
    lab.failWrite = PRIMARY;
    validate(full);
    for (int i = 0; i < 1000; ++i) step(full, 1000);
    assert(profileFault);
    lab.failWrite.clear();
    step(full, 300000);
    assert(!strcmp(load(PRIMARY).ssid, "alternate"));
    puts(BENCH_MODE ? "PASS BENCH recovery and restart" : "PASS hardware policy without full restart");
}
