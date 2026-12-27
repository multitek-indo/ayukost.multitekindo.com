// ESP32 MQTT bench receiver. Serial and RAM only. No power switching or GPIO.
#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <sys/time.h>
#include "secrets.h"

static_assert(ROOM >= 1 && ROOM <= 60, "ROOM must be between 1 and 60");
WiFiClientSecure transport;
PubSubClient mqtt(transport);
char device[24], commandTopic[40], stateTopic[40];
bool simulatedOn = false;
int64_t newestSet = 0;
uint32_t lastConnect = 0;

int64_t clockMs() {
    timeval wall;
    gettimeofday(&wall, nullptr);
    return int64_t(wall.tv_sec) * 1000 + wall.tv_usec / 1000;
}

void receiveCommand(char* topic, byte* bytes, unsigned int len) {
    if (strcmp(topic, commandTopic) || len > 768) return;
    JsonDocument packet;
    if (deserializeJson(packet, bytes, len)) return;
    const char* id = packet["id"] | "";
    const char* op = packet["op"] | "";
    if (strlen(id) != 24 || packet["room"].as<int>() != ROOM ||
        strcmp(packet["device"] | "", device)) return;
    const int64_t now = clockMs();
    const int64_t created = packet["ts"].as<int64_t>();
    const int64_t expires = packet["expires"].as<int64_t>();
    if (created < now - 12000 || created > now + 3000 || expires <= now ||
        expires <= created || expires > created + 12000) return;
    if (!strcmp(op, "set")) {
        if (!packet["on"].is<bool>() || created < newestSet) return;
        simulatedOn = packet["on"].as<bool>();
        newestSet = created;
    } else if (strcmp(op, "ping")) {
        return;
    }
    JsonDocument reply;
    reply["id"] = id;
    reply["room"] = ROOM;
    reply["device"] = device;
    reply["kind"] = "bench";
    reply["op"] = op;
    reply["on"] = simulatedOn;
    char body[320];
    const size_t size = serializeJson(reply, body, sizeof(body));
    Serial.printf("%s %s · BENCH %s\n", device, op, simulatedOn ? "ON" : "OFF");
    if (!mqtt.publish(stateTopic, reinterpret_cast<const uint8_t*>(body), size, false)) {
        Serial.println("Publish failed");
    }
}

void setup() {
    Serial.begin(115200);
    snprintf(device, sizeof(device), "ayukost-esp-%02d", ROOM);
    snprintf(commandTopic, sizeof(commandTopic), "ayukost/v1/%02d/cmd", ROOM);
    snprintf(stateTopic, sizeof(stateTopic), "ayukost/v1/%02d/state", ROOM);
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.begin(SSID, WIFI_PASSWORD);
    configTime(0, 0, "pool.ntp.org", "time.google.com");
    transport.setCACert(ROOT_CA);
    mqtt.setServer(MQTT_HOST, MQTT_PORT);
    mqtt.setBufferSize(1024);
    mqtt.setCallback(receiveCommand);
}

void loop() {
    if (WiFi.status() != WL_CONNECTED || clockMs() < 1700000000000LL) {
        delay(250);
        return;
    }
    if (!mqtt.connected() && millis() - lastConnect >= 5000) {
        lastConnect = millis();
        if (mqtt.connect(device, MQTT_USER, MQTT_PASSWORD)) {
            if (!mqtt.subscribe(commandTopic, 1)) mqtt.disconnect();
        } else {
            Serial.printf("MQTT connection state %d\n", mqtt.state());
        }
    }
    mqtt.loop();
    delay(10);
}
