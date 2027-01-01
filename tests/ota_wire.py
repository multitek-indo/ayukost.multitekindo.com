"""Isolated broker contract test. ASGI for HTTP, simulated ESP32, real MQTT TLS/WSS."""
import asyncio
import base64
import json
import os
import secrets
import ssl
import tempfile
from pathlib import Path
from unittest.mock import patch

import aiomqtt
from fastapi.testclient import TestClient

import app
import mqtt_service as mqtt
import storage
from ota_releases import canonical, validate_manifest
from test_ota_integration import fixture, sign


async def exercise_ota(port, password, wss):
    room, board = 59, "aabbccddeeff"
    user = secrets.token_hex(20)
    key, pem, manifest, image = fixture()
    raw = canonical(manifest)
    headers = {"Content-Type":"application/octet-stream", "X-OTA-Manifest":base64.b64encode(raw).decode(),
               "X-OTA-Signature":base64.b64encode(sign(key, raw)).decode()}
    with tempfile.TemporaryDirectory() as tmp, patch.object(storage, "ROOT", Path(tmp) / "db"), \
            patch.object(app, "SECURE", True), patch.dict(
                os.environ, AYUKOST_OTA_LAB="1", AYUKOST_OTA_LAB_BOARDS=f"{room}={board}",
                AYUKOST_OTA_LAB_BROKER="127.0.0.1", AYUKOST_OTA_LAB_ACTIVATION="1"):
        storage.init(user)
        root = storage.ROOT / "ota-lab"
        root.mkdir(mode=0o700)
        (root / "public.pem").write_bytes(pem)
        options = {"transport":"websockets","websocket_path":"/mqtt"} if wss else {}
        async with aiomqtt.Client("127.0.0.1", port, username="qa", password=password,
                                  tls_context=ssl.create_default_context(), **options) as device:
            await device.subscribe(mqtt.topic(room, "cmd"), qos=1)
            with TestClient(app.app, base_url="https://127.0.0.1", headers={"X-AyuKost":"1"}) as http:
                def api(method, path, **kwargs):
                    res = http.request(method, "/api/" + path, **kwargs)
                    assert res.status_code == 200, (method, path, res.status_code, res.text[:140])
                    return res.json()

                api("POST", "login", json={"username":"admin", "password":user})
                api("PUT", "ota/releases", content=image, headers=headers)
                api("PUT", f"mqtt/{room}", json=dict(host="127.0.0.1", port=port, tls=True,
                                                       username="qa", password=password))
                commands = []
                fw, session = "1.0.4", secrets.token_hex(8)
                status = dict(protocol=1, activation=True, ready=True, slot=1966080, pin=-1, progress=0, state="idle")
                created = approved = False
                async with asyncio.timeout(45):
                    async for msg in device.messages:
                        packet = json.loads(msg.payload)
                        assert not msg.retain and packet["room"] == room and packet["device"] == mqtt.device_id(room)
                        if packet["op"] == "ota":
                            assert packet["board"] == board and packet["session"] == session
                            assert packet["job"] == job and packet["release"] == manifest["release_id"]
                            assert 0 < packet["expires"] - packet["ts"] <= 12000
                            commands.append(packet["action"])
                            status.update({k:packet[k] for k in ("job", "release", "rev", "seq")})
                            auth = {"Authorization":"Bearer " + packet["ticket"]}
                            if commands == ["download"]:
                                assert validate_manifest(packet["manifest"].encode(), bytes.fromhex(packet["sig"]), pem) == manifest
                                assert http.get("/api/ota/image/" + job, headers=auth).content == image
                                status.update(state="ready", progress=100)
                            else:
                                assert approved and commands == ["download", "activate"]
                                permit = http.get("/api/ota/permit/" + job, headers=auth)
                                assert permit.status_code == 200 and permit.text.startswith(job + "|")
                                status.update(state="succeeded")
                                fw, session = "1.0.5", secrets.token_hex(8)
                            continue
                        assert packet["op"] == "ping"
                        reply = dict(room=room, device=packet["device"], id=packet["id"], op="ping", on=False,
                                     board=board, session=session, kind="esp32", fw=fw, ota=status)
                        await device.publish(mqtt.topic(room, "state"), json.dumps(reply), qos=1, retain=False)
                        if not created:
                            for _ in range(30):
                                await asyncio.sleep(.1)
                                info = api("GET", "ota")["devices"][room-1]
                                if not info["reason"]:
                                    break
                            assert not info["reason"], info["reason"]
                            job = api("POST", "ota/jobs", json=dict(room=room, release_id=manifest["release_id"],
                                                                      revision=info["revision"]))["id"]
                            created = True
                        elif status["state"] in ("ready", "succeeded"):
                            for _ in range(25):
                                await asyncio.sleep(.1)
                                row = api("GET", "ota/jobs/" + job)
                                if row["state"] == status["state"]:
                                    break
                            assert row["state"] == status["state"], row["state"]
                            if row["state"] == "succeeded":
                                assert commands == ["download", "activate"]
                                print("PASS OTA signed download, one-shot permit, fresh boot session, zero SET")
                                return
                            if not approved:
                                api("POST", f"ota/jobs/{job}/activate",
                                    json=dict(revision=row["revision"], confirm_room=room))
                                approved = True
                raise AssertionError("MQTT disconnected during OTA")
