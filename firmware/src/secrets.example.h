#pragma once
// Copy to secrets.h locally. Use separate device credentials with per-room ACLs.
constexpr int ROOM = 1;
constexpr char SSID[] = "";
constexpr char WIFI_PASSWORD[] = "";
constexpr char MQTT_HOST[] = "";
constexpr uint16_t MQTT_PORT = 8883;
constexpr char MQTT_USER[] = "";
constexpr char MQTT_PASSWORD[] = "";
constexpr char ROOT_CA[] = R"PEM(-----BEGIN CERTIFICATE-----
REPLACE_WITH_THE_ROOT_CA_FOR_THIS_BROKER
-----END CERTIFICATE-----
)PEM";
