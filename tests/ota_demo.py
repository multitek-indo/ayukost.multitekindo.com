"""Interactive loopback-only dashboard demo. No network publisher, credentials or hardware."""
import asyncio
import io
import json
import secrets
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
import mqtt_service as mqtt
import ota_service
import storage
from ota_releases import canonical, publish_release
from test_ota_integration import fixture, sign

ROOM = 1
BOARD = "001122334455"
HOST = "demo.invalid"


async def simulated_bridge(bridge):
    """The actual coordinator polls a synthetic PING responder. Never constructs an MQTT client."""
    unit = mqtt.snapshot()[ROOM-1]
    device = mqtt.Device(ROOM, connected=True)
    bridge.channels[unit["key"]] = SimpleNamespace(devices={ROOM:device}, error="")
    fw, session, step = "1.0.4", secrets.token_hex(8), 0
    status = dict(protocol=1, activation=True, slot=1966080, pin=-1, ready=True, progress=0, state="idle")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url="http://127.0.0.1") as client:
        while True:
            bridge.last_snapshot = time.monotonic()
            raw = bridge.ota.take(unit, device)
            if raw:
                cmd = json.loads(raw)
                status.update({k:cmd[k] for k in ("job","release","seq","rev")})
                if cmd["action"] == "cancel":
                    status.update(state="cancelled", progress=0)
                else:
                    action = cmd["action"]
                    path = "image" if action == "download" else "permit"
                    response = await client.get(f"/api/ota/{path}/{cmd['job']}",
                                                headers={"Authorization":"Bearer " + cmd["ticket"]})
                    if response.status_code != 200:
                        status.update(state="failed")
                    elif action == "download":
                        status.update(state="downloading", progress=0)
                    else:
                        session, fw, step = secrets.token_hex(8), cmd["release"][8:], 0
                        status.update(state="verifying")
            elif status["state"] == "downloading":
                status["progress"] = min(100, status["progress"] + 10)
                if status["progress"] == 100:
                    status["state"] = "ready"
            elif status["state"] == "verifying":
                step += 1
                if step >= 4:
                    status["state"] = "succeeded"
            ping = json.loads(device.packet())
            device.accept(json.dumps(dict(room=ROOM, device=unit["device"], id=ping["id"], op="ping",
                                          on=False, kind="esp32", board=BOARD, session=session, fw=fw, ota=status)))
            await asyncio.sleep(1)


def demo():
    key, pem, manifest, binary = fixture()
    password = secrets.token_urlsafe(18)
    with tempfile.TemporaryDirectory() as folder, patch.object(storage, "ROOT", Path(folder) / "data"), \
            patch.object(app, "SECURE", False), patch.object(app, "HOSTS", {"127.0.0.1"}), \
            patch.object(mqtt.Bridge, "run", simulated_bridge):
        storage.init(password)
        storage.migrate()
        with storage.db(True) as con:
            con.execute("UPDATE property_settings SET name='Simulasi OTA · LAB'")
            con.execute("UPDATE devices SET host=?,secret=?,tls=1 WHERE room=?", (HOST, b"demo", ROOM))

        def isolated(bridge, _):
            ota = ota_service.Coordinator(bridge, storage.ROOT, pem, {ROOM:BOARD}, HOST, True)
            raw = canonical(manifest)
            publish_release(ota.releases, io.BytesIO(binary), raw, sign(key, raw), pem)
            return ota

        @app.app.middleware("http")
        async def restrict(req, call_next):
            if req.method != "GET" and req.url.path not in ("/api/login", "/api/logout") and not (
                    req.method == "POST" and req.url.path.startswith("/api/ota/jobs")):
                return app.error(403, "Simulasi hanya mengizinkan job OTA untuk satu papan virtual.")
            return await call_next(req)

        with patch.object(ota_service, "configured", isolated):
            print("Simulasi lokal di http://127.0.0.1:18961 · admin · kata sandi sekali sesi", password, flush=True)
            uvicorn.run(app.app, host="127.0.0.1", port=18961, proxy_headers=False, access_log=False)


if __name__ == "__main__":
    demo()
