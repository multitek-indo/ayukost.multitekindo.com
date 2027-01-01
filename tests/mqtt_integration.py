"""A real authenticated TLS Mosquitto, 60 independent MQTT clients and the ASGI app."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch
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
import esp_simulator
from esp_simulator import SimulatedESP
import mqtt_service


def run(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def exercise(port, password, admin, controller=None):
    context = ssl.create_default_context()
    nodes = [SimulatedESP(n) for n in range(1, 61)]
    tasks = [asyncio.create_task(node.run("127.0.0.1", port, "qa", password, context)) for node in nodes]
    # Test-only wire identity emulation on the disposable broker.
    fixture_kind = None

    def fixture_dumps(reply, *args, **kwargs):
        if fixture_kind and reply.get("room") == 60:
            reply = {**reply, "kind": fixture_kind}
        return json.dumps(reply, *args, **kwargs)

    codec = patch.object(esp_simulator, "json", SimpleNamespace(loads=json.loads, dumps=fixture_dumps))
    codec.start()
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
            assert all(d["presence"] == "online" and not d["first_reply_at"] for d in devices)
            assert all(not node.commands for node in nodes)
            print("PASS 60/60 distinct MQTT clients, TLS + auth, correlated response, monitor only")
            probe = await asyncio.to_thread(call, "POST", "mqtt/60/diagnose", {})
            assert all(probe[k] for k in ("connected","subscribed","published","reply","bridge"))
            assert probe["kind"] == "sim" and probe["peers_online"] == 59
            assert all(not node.commands for node in nodes)
            print("PASS independent route diagnostic and 59 peers, no SET")
            call("PUT", "mqtt/60", {**profile, "password":secrets.token_hex(12)})
            await wait_for(lambda u: u[-1]["presence"] == "fault" and u[-1]["warning"]
                           and not u[-1]["connected"] and u[0]["online"])
            failure = await asyncio.to_thread(call, "POST", "mqtt/60/diagnose", {})
            assert not failure["connected"] and not failure["published"] and not failure["reply"]
            print("PASS rejected credentials on independent profile 60")
            call("PUT", "mqtt/60", profile)
            await wait_for(lambda u: u[-1]["online"] and u[-1]["custom"] and u[0]["online"])
            probe = call("POST", "mqtt/60/test", {})["probe"]
            await wait_for(lambda u: u[-1]["completed_probe"] == probe and u[-1]["probe_ok"])
            print("PASS manual probe matched its own ping")
            start = today().isoformat()
            call("PUT", "rooms/60", dict(tenant="QA", start=start, grace=0, paid=0, version=0))
            mode = dict(automatic=True, version=1, target=False)
            rejected = client.put("/api/mqtt/60/mode", json=mode)
            assert rejected.status_code == 409, rejected.text
            assert "ESP32 fisik" in rejected.json()["detail"]
            assert not call("GET", "mqtt")["devices"][-1]["automatic"]
            assert all(not node.commands for node in nodes)
            print("PASS simulator cannot enable automatic mode")
            fixture_kind = "bench"
            tokens = set()
            for _ in range(3):
                token = call("POST", "mqtt/60/test", {})["probe"]
                assert token not in tokens
                tokens.add(token)
                units = await wait_for(lambda u: u[-1]["completed_probe"] == token and u[-1]["probe_ok"])
                assert units[-1]["kind"] == "bench" and units[-1]["reported"] is False
                assert all(u["completed_probe"] != token for u in units[:-1])
            assert client.put("/api/mqtt/60/mode", json=mode).status_code == 409
            assert all(not node.commands for node in nodes)
            print("PASS three distinct bench pings, no SET, automatic mode blocked")
            assert units[-1]["first_reply_at"] and units[-1]["presence"] == "online"
            assert not any(u["first_reply_at"] for u in units[:-1])
            # Exercise real SET packets on the disposable broker only. Keep the
            # simulator loop pumping while the ASGI handler waits for each ACK.
            assert units[-1]["bench_revision"] is None
            with patch.dict(os.environ, AYUKOST_BENCH_BROKER=f"127.0.0.1:{port}"):
                bench = call("GET", "mqtt")["devices"][-1]
                command = dict(revision=bench["bench_revision"], on=True)
                ids = set()
                for target in (True, False):
                    ack = await asyncio.to_thread(call, "POST", "mqtt/60/bench", {**command, "on":target})
                    assert ack["on"] is target and ack["room"] == 60 and ack["device"] == bench["device"]
                    assert ack["id"] not in ids
                    ids.add(ack["id"])
                    await wait_for(lambda u: u[-1]["reported"] is target and not u[-1]["automatic"])
                assert nodes[-1].commands == [True, False] and all(not n.commands for n in nodes[:-1])
                assert not call("GET", "mqtt")["devices"][-1]["ack"]
                print("PASS LAB SET ON and OFF, correlated bench ACKs on room 60 only")
            fixture_kind = "esp32"
            call("POST", "mqtt/60/test", {})
            await wait_for(lambda u: u[-1]["online"] and u[-1]["kind"] == "esp32")
            mode["control_revision"] = call("GET", "mqtt")["devices"][-1]["control_revision"]
            call("PUT", "mqtt/60/mode", mode)
            call("POST", "rooms/60/extend", dict(version=1))
            await wait_for(lambda u: u[-1]["reported"] is True and u[-1]["ack"])
            # Exercise a real billing boundary without changing the OS clock.
            future = today() + timedelta(days=33)
            with patch.object(mqtt_service, "today", return_value=future):
                await wait_for(lambda u: u[-1]["reported"] is False and u[-1]["ack"])
                call("PUT", "mqtt/60/mode", dict(automatic=False, version=2, target=False))
            assert nodes[59].commands == [True,False,True,False]
            assert all(not x.commands for x in nodes[:59])
            print("PASS renewal ON -> due date OFF, two ACKs isolated to room 60")
            tasks[59].cancel()
            await asyncio.gather(tasks[59], return_exceptions=True)
            call("POST", "mqtt/60/test", {})
            await wait_for(lambda u: u[-1]["connected"] and not u[-1]["online"]
                           and u[-1]["presence"] == "retrying" and u[-1]["missed_pings"] == 1
                           and u[-1]["reported"] is None and u[0]["online"], seconds=25)
            call("POST", "mqtt/60/test", {})
            await wait_for(lambda u: u[-1]["presence"] == "fault" and u[-1]["missed_pings"] >= 2
                           and not u[-1]["online"] and all(i["online"] for i in u[:-1]), seconds=25)
            print("PASS two lost replies trigger alarm and 59 peers stay online")
            offline = await asyncio.to_thread(call, "POST", "mqtt/60/diagnose", {})
            assert offline["connected"] and offline["published"] and not offline["reply"]
            print("PASS broker reachable while board absent")
            if controller:
                # The simulator for room 60 is stopped. No synthetic identity for the controller.
                import wss_host
                fixture_kind = None
                ready, commands = asyncio.Event(), []
                tasks.append(asyncio.create_task(wss_host.run_board(controller, port, password, context, ready, commands)))
                await asyncio.wait_for(ready.wait(), 10)
                call("POST", "mqtt/60/test", {})
                states = await wait_for(lambda u: u[-1]["online"] and u[-1]["kind"]=="bench")
                assert states[-1]["reported"] is False
                assert states[-1]["presence"] == "online" and states[-1]["missed_pings"] == 0
                with patch.dict(os.environ, AYUKOST_BENCH_BROKER=f"127.0.0.1:{port}"):
                    revision = call("GET","mqtt")["devices"][-1]["bench_revision"]
                    expected = []
                    for value in (True, False):
                        ack = await asyncio.to_thread(call, "POST", "mqtt/60/bench", dict(revision=revision,on=value))
                        expected.append((ack["id"],value))
                        assert commands == expected and ack["on"] is value
                        check = await asyncio.to_thread(call, "POST", "mqtt/60/diagnose", {})
                        assert check["reply"] and check["kind"]=="bench" and check["on"] is value
                        assert check["id"] != ack["id"]
                    assert all(not node.commands for node in nodes[:-1])
                    print("PASS API -> WSS -> Arduino ZIP 1.0.3 C++ handlers -> ACK + readback ON/OFF, room 60 only")
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        codec.stop()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--wss", action="store_true")
    wss = parser.parse_args().wss
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        controller = None
        if wss:
            import wss_host
            controller = wss_host.build(base)
        storage.ROOT = base / "database"
        admin, secret = secrets.token_hex(20), secrets.token_hex(18)
        storage.init(admin)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cert, key, pw = base/"cert.pem", base/"key.pem", base/"users"
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
            "-out", str(cert), "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1")
        os.environ["SSL_CERT_FILE"] = str(cert)
        # Run the official broker as the test UID with only disposable broker inputs.
        image = "eclipse-mosquitto:2"
        folder = base / "broker"
        folder.mkdir()
        shutil.copy(cert, folder / "cert.pem")
        shutil.copy(key, folder / "key.pem")
        docker = ["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}"]
        subprocess.run(docker + ["-v", f"{folder}:/mosquitto/config",
                       "--entrypoint", "mosquitto_passwd", image, "-b", "-c",
                       "/mosquitto/config/users", "qa", secret], check=True)
        cfg = folder / "mosquitto.conf"
        tls = "certfile /mosquitto/config/cert.pem\nkeyfile /mosquitto/config/key.pem\n"
        # Some versions of Mosquitto require one TCP listener even for a WSS-only test.
        # Only the listener under test is mapped to the runner's loopback interface.
        listeners = "listener 8883 0.0.0.0\nprotocol mqtt\n" + tls
        if wss:
            listeners += "listener 8084 0.0.0.0\nprotocol websockets\n" + tls
        internal_port = 8084 if wss else 8883
        cfg.write_text("allow_anonymous false\npassword_file /mosquitto/config/users\n"
                       "persistence false\nlog_type error\n" + listeners)
        name = "ayukost-test-"+secrets.token_hex(5)
        proc = subprocess.Popen(docker + ["--name",name,"-v",f"{folder}:/mosquitto/config:ro",
                       "-p",f"127.0.0.1:{port}:{internal_port}","--entrypoint","mosquitto",image,
                       "-c","/mosquitto/config/mosquitto.conf"])
        try:
            for _ in range(60):
                assert proc.poll() is None
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.3):
                        break
                except OSError:
                    time.sleep(.25)
            time.sleep(.5)
            print("Testing WSS /mqtt" if wss else "Testing MQTT over TLS", flush=True)
            with patch.object(mqtt_service, "MQTT_WSS_PORT", port if wss else 443):
                asyncio.run(exercise(port, secret, admin, controller))
                from ota_wire import exercise_ota
                asyncio.run(exercise_ota(port, secret, wss))
        finally:
            subprocess.run(["docker", "stop", "-t", "2", name], check=False)
            proc.wait(timeout=10)
