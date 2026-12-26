"""A real authenticated TLS Mosquitto, 60 independent MQTT clients and the ASGI app."""
import asyncio
import os
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from datetime import timedelta

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
import storage
from billing import today
from esp_simulator import SimulatedESP
import mqtt_service


def run(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def exercise(port, password, admin):
    context = ssl.create_default_context()
    nodes = [SimulatedESP(n) for n in range(1, 61)]
    tasks = [asyncio.create_task(node.run("127.0.0.1", port, "qa", password, context)) for node in nodes]
    try:
        await asyncio.wait_for(asyncio.gather(*(node.ready.wait() for node in nodes)), 40)
        with TestClient(app.app, base_url="http://127.0.0.1:18960", headers={"X-AyuKost":"1"}) as client:
            def call(method, path, body=None):
                res = client.request(method, "/api/" + path, json=body)
                assert res.status_code == 200, (path, res.status_code, res.text[:150])
                return res.json()

            async def wait_for(condition, seconds=40):
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    for t in tasks:
                        if t.done() and not t.cancelled():
                            t.result()
                    data = call("GET", "mqtt")["devices"]
                    if condition(data):
                        return data
                    await asyncio.sleep(.25)
                raise AssertionError((sum(u["online"] for u in data), data[0], data[-1]))

            call("POST", "login", dict(username="admin", password=admin))
            profile = dict(host="127.0.0.1", port=port, username="qa", password=password, tls=True)
            call("PUT", "mqtt", profile)
            devices = await wait_for(lambda units: len(units) == 60 and all(u["online"] for u in units))
            assert all(d["kind"] == "sim" and d["reported"] is False for d in devices)
            assert all(not node.commands for node in nodes)
            print("PASS 60/60 distinct MQTT clients, TLS + auth, correlated response, monitor only")
            call("PUT", "mqtt/60", {**profile, "password":secrets.token_hex(12)})
            await wait_for(lambda u: u[-1]["warning"] and not u[-1]["connected"] and u[0]["online"])
            print("PASS rejected credentials on independent profile 60")
            call("PUT", "mqtt/60", profile)
            await wait_for(lambda u: u[-1]["online"] and u[-1]["custom"] and u[0]["online"])
            old_seen = int(time.time())
            call("POST", "mqtt/60/test", {})
            await wait_for(lambda u: u[-1]["seen"] >= old_seen and u[-1]["online"])
            start = today().isoformat()
            call("PUT", "rooms/60", dict(tenant="QA", start=start, grace=0, paid=0, version=0))
            call("PUT", "mqtt/60/mode", dict(automatic=True, version=1, target=False))
            call("POST", "rooms/60/extend", dict(version=1))
            await wait_for(lambda u: u[-1]["reported"] is True and u[-1]["ack"])
            # Exercise a real billing boundary without changing the OS clock.
            future = today() + timedelta(days=33)
            from unittest.mock import patch
            with patch.object(mqtt_service, "today", return_value=future):
                await wait_for(lambda u: u[-1]["reported"] is False and u[-1]["ack"])
                call("PUT", "mqtt/60/mode", dict(automatic=False, version=2, target=False))
            assert nodes[59].commands == [True,False]
            assert all(not x.commands for x in nodes[:59])
            print("PASS renewal ON -> due date OFF, two ACKs isolated to room 60")
            tasks[59].cancel()
            await asyncio.gather(tasks[59], return_exceptions=True)
            call("POST", "mqtt/60/test", {})
            await wait_for(lambda u: u[-1]["connected"] and not u[-1]["online"]
                           and u[-1]["reported"] is None and u[0]["online"], seconds=25)
            print("PASS missing ESP response marked offline while broker remains connected")
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=os.getenv("MQTT_TEST_DIR")) as tmp:
        base = Path(tmp)
        storage.ROOT = base / "database"
        admin, secret = secrets.token_hex(20), secrets.token_hex(18)
        storage.init(admin)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cert, key, pw = base/"cert.pem", base/"key.pem", base/"users"
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
            "-out", str(cert), "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1")
        run("mosquitto_passwd", "-b", "-c", str(pw), "qa", secret)
        os.environ["SSL_CERT_FILE"] = str(cert)
        cfg = base/"mosquitto.conf"
        cfg.write_text(f"listener {port} 127.0.0.1\nallow_anonymous false\npassword_file {pw}\n"
                       f"certfile {cert}\nkeyfile {key}\npersistence false\nlog_type error\n")
        proc = subprocess.Popen([shutil.which("mosquitto") or "/usr/sbin/mosquitto", "-c", str(cfg)])
        try:
            time.sleep(.6)
            assert proc.poll() is None
            asyncio.run(exercise(port, secret, admin))
        finally:
            proc.terminate()
            proc.wait(timeout=5)
