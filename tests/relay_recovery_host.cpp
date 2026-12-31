// Recovery logic compiled from the controller with fake flash, clock and GPIO.
#include <cstdlib>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <sys/time.h>

constexpr int ROOM=15, HIGH=1, LOW=0, OUTPUT=1, INPUT_PULLUP=2;
using gpio_num_t=int;
uint32_t nowMs=0, disconnects=0;
uint32_t millis() { return nowMs; }
uint32_t esp_random() { static uint32_t id=1; return ++id; }
int level=-1, contact=HIGH;
void gpio_set_level(int, int value) { level=value; }
void digitalWrite(int pin, int value) { assert(pin==25); level=value; }
int digitalRead(int pin) { return pin==25 ? level : contact; }
void pinMode(int, int) {}
struct { uint64_t getEfuseMac() { return 0x123456abcdefULL; } } ESP;
struct {
    void println(const char*) {}
    template<class... T> void printf(const char*, T...) {}
} Serial;
struct Preferences {
    uint64_t stored=0;
    bool available=true, writable=true;
    bool begin(const char*, bool) { return available; }
    bool isKey(const char* key) { assert(!strcmp(key,"r15")); return stored!=0; }
    void end() {}
    uint64_t getULong64(const char*, uint64_t fallback) { return stored ? stored : fallback; }
    size_t putULong64(const char*, uint64_t v) {
        if (!writable) return 0;
        stored=v;
        return sizeof(stored);
    }
};
using esp_event_base_t=const char*;
using esp_mqtt_client_handle_t=void*;
enum {MQTT_EVENT_CONNECTED,MQTT_EVENT_SUBSCRIBED,MQTT_EVENT_DISCONNECTED,MQTT_EVENT_DATA,MQTT_EVENT_ERROR};
struct Event {
    void* client=this;
    int msg_id=42, data_len=1;
    char* data=nullptr;
};
using esp_mqtt_event_handle_t=Event*;
int esp_mqtt_client_subscribe(void*, const char*,int) { return 42; }
void esp_mqtt_client_disconnect(void*) { ++disconnects; }
void onData(Event*) { std::abort(); }
#include "relay.inc"

int main() {
    static_assert(!BENCH_MODE && CONTACT_PIN==32);
    configureIdentity();
    storage.stored = (1798635600000ULL << 1) | 1;
    configureRelay();
    assert(openStorage() && !readRelay() && newestSet==1798635600000LL);
    storageReady=false;
    retryStorage=false;
    storage.available=false;
    assert(!openStorage() && nvsFault && !readRelay());
    storage.available=true;
    nowMs=9999;
    assert(!openStorage());
    nowMs=10000;
    assert(openStorage() && !nvsFault && !readRelay());
    storage.writable=false;
    assert(!saveState(true,1798664400000LL) && !readRelay() && nvsFault);
    nowMs+=10000;
    storage.writable=true;
    assert(saveState(true,1798664400000LL));
    writeRelay(true);
    assert(!contactReady());
    nowMs+=1500;
    assert(contactReady() && !contactOn());
    contact=LOW;
    assert(contactOn() && readRelay());
    Event event;
    char code=static_cast<char>(0x80);
    event.data=&code;
    mqttEvent(nullptr,nullptr,MQTT_EVENT_CONNECTED,&event);
    char first[17]; strcpy(first,sessionId);
    mqttEvent(nullptr,nullptr,MQTT_EVENT_SUBSCRIBED,&event);
    assert(!mqttConnected && subscribeDeadline);
    nowMs=subscribeDeadline.load();
    superviseSubscription(event.client);
    assert(disconnects==1 && readRelay());
    mqttEvent(nullptr,nullptr,MQTT_EVENT_DISCONNECTED,&event);
    mqttEvent(nullptr,nullptr,MQTT_EVENT_CONNECTED,&event);
    assert(strcmp(first,sessionId)!=0);
    // Missing SUBACK must also expire.
    nowMs=subscribeDeadline.load();
    superviseSubscription(event.client);
    assert(disconnects==2);
    mqttEvent(nullptr,nullptr,MQTT_EVENT_DISCONNECTED,&event);
    mqttEvent(nullptr,nullptr,MQTT_EVENT_CONNECTED,&event);
    code=1;
    mqttEvent(nullptr,nullptr,MQTT_EVENT_SUBSCRIBED,&event);
    assert(mqttConnected && !subscribeDeadline && readRelay());
    puts("PASS controlled boot, NVS recovery, auxiliary contact and SUBACK recovery");
}
