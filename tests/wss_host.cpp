// Host adapter for the unedited WSS controller's command and MQTT handlers.
// Hardware access in BENCH mode is a test failure. No Arduino or ESP-IDF SDK here.
#include <ArduinoJson.h>
#include <atomic>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <string>
#include <sys/time.h>

constexpr int ROOM = 60, HIGH = 1, LOW = 0, OUTPUT = 1;
constexpr int INPUT_PULLUP=2;
struct { uint64_t getEfuseMac() { return 0x123456abcdefULL; } } ESP;
uint32_t esp_random() { return 0x12345678; }
uint32_t millis() { return 10000; }
using gpio_num_t = int;
void gpio_set_level(int, int) { std::abort(); }
void digitalWrite(int, int) { std::abort(); }
int digitalRead(int) { std::abort(); }
void pinMode(int, int) { std::abort(); }
struct Preferences {
    bool isKey(const char*) { std::abort(); }
    void end() { std::abort(); }
    bool begin(const char*, bool) { std::abort(); }
    uint64_t getULong64(const char*, uint64_t) { std::abort(); }
    size_t putULong64(const char*, uint64_t) { std::abort(); }
};
struct {
    void println(const char*) {}
    template<class... T> void printf(const char*, T...) {}
} Serial;
using esp_event_base_t = const char*;
using esp_mqtt_client_handle_t = void*;
enum { MQTT_EVENT_CONNECTED, MQTT_EVENT_SUBSCRIBED, MQTT_EVENT_DISCONNECTED,
       MQTT_EVENT_DATA, MQTT_EVENT_ERROR };
struct Event {
    esp_mqtt_client_handle_t client = nullptr;
    int msg_id = 0, data_len = 0, total_data_len = 0, current_data_offset = 0, topic_len = 0;
    bool retain = false;
    char *data = nullptr, *topic = nullptr;
};
using esp_mqtt_event_handle_t = Event*;
std::string subscription, response;
int esp_mqtt_client_subscribe(void*, const char* topic, int qos) {
    assert(qos == 1);
    subscription = topic;
    return 42;
}
void esp_mqtt_client_disconnect(void*) { std::abort(); }
int esp_mqtt_client_enqueue(void*, const char* topic, const char* data, int size,
                            int qos, int retain, bool) {
    assert(qos == 1 && !retain && response.empty());
    response = std::string(topic) + "\t" + std::string(data, size);
    return 1;
}

#include "controller.inc"

int main() {
    static_assert(BENCH_MODE, "Host diagnostics require BENCH_MODE");
    configureIdentity();
    Event e;
    mqttEvent(nullptr, nullptr, MQTT_EVENT_CONNECTED, &e);
    assert(!mqttConnected && subscription == commandTopic);
    char suback = 1;
    e.msg_id = 42;
    e.data = &suback;
    e.data_len = 1;
    mqttEvent(nullptr, nullptr, MQTT_EVENT_SUBSCRIBED, &e);
    assert(mqttConnected);
    std::cout << deviceId << '\t' << subscription << '\t' << stateTopic << std::endl;
    std::string topic, retained, body;
    while (std::getline(std::cin, topic, '\t') && std::getline(std::cin, retained, '\t')
           && std::getline(std::cin, body)) {
        response.clear();
        e.topic = topic.data();
        e.topic_len = topic.size();
        e.retain = retained == "1";
        e.data = body.data();
        e.data_len = e.total_data_len = body.size();
        mqttEvent(nullptr, nullptr, MQTT_EVENT_DATA, &e);
        std::cout << response << std::endl;
    }
}
