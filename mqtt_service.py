"""Single-process MQTT bridge. Runtime telemetry is intentionally not persisted."""
import asyncio
import json
import logging
import secrets
import ssl
import time
from dataclasses import dataclass, field

from billing import details, today
from storage import cipher, db, log

logger = logging.getLogger("uvicorn.error")
INTERVAL = 30
TIMEOUT = 12

MQTT_WS_PATH = "/mqtt"
MQTT_WSS_PORT = 443
MQTT_CLIENT_PREFIX = "ayukost-hub"


def mqtt_connection_options(unit):
    """
    Resolve MQTT transport without changing
    existing database schema.

    TLS + port 443 : MQTT over WSS
    Other ports   : Existing MQTT TCP transport
    """

    port = int(unit["port"])
    tls = bool(unit["tls"])

    transport = (
        "websockets"
        if tls and port == MQTT_WSS_PORT
        else "tcp"
    )

    options = {
        "transport": transport,
    }

    if transport == "websockets":
        options["websocket_path"] = MQTT_WS_PATH
