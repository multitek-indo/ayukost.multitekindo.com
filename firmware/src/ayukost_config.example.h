#pragma once
// Local WSS controller settings. Copy to ayukost_config.h outside Git.
// Choose a unique room, broker user, MQTT password and provisioning AP password.
constexpr int ROOM = 1;

constexpr char URI[] =
    "wss://mqttweb.multitekindo.com:443/mqtt";

constexpr char USER[] =
    "ayukost-esp-01";

constexpr char PASSWORD[] =
    "GANTI_PASSWORD_MQTT";

constexpr char AP_PASSWORD[] =
    "GANTI_PASSWORD_AP";
