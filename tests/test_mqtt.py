import asyncio
import json
import secrets
import socket
import ssl
import sqlite3
import time
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

from aiomqtt.exceptions import MqttConnectError, MqttError
from paho.mqtt.client import WebsocketConnectionError

import app
import mqtt_service as mqtt
import storage
from manual_control import create_override
from test_ayukost import APIBase


class BrokerSettings(APIBase):
    def profile(self, **changes):
        return {**dict(host="wss://Broker.Example:443/mqtt", port=443, tls=True,
                       username="qa", password=secrets.token_hex(12)), **changes}

    def test_full_wss_url_and_reuse_on_both_profiles(self):
        for path in ("/api/mqtt", "/api/mqtt/15"):
            payload = self.profile()
            self.assertEqual(self.http.put(path, json=payload).status_code, 200)
            updated = self.http.get("/api/mqtt")
            self.assertNotIn(payload["password"], updated.text)
            profile = updated.json() if path=="/api/mqtt" else updated.json()["devices"][14]
            self.assertEqual((profile["host"], profile["port"], profile["tls"]), ("broker.example", 443, True))
            self.assertTrue(profile["saved"])
            self.assertEqual(self.http.put(path, json=self.profile(host="broker.example", password="")).status_code, 200)
            changed = self.profile(host="wss://different.example/mqtt", password="")
            self.assertEqual(self.http.put(path, json=changed).status_code, 400)

    def test_reject_ambiguous_wss_without_persisting_or_echoing_credentials(self):
        marker = secrets.token_hex(12)
        for changes in ({"host":"wss://broker.example:8883/mqtt"}, {"host":"wss://broker.example/ws"},
                        {"host":"wss://broker.example/mqtt?x=1"}, {"host":f"wss://u:{marker}@broker.example/mqtt"},
                        {"host":"ws://broker.example:443/mqtt"}, {"host":"broker..example"},
                        {"tls":False}, {"port":8883}, {"port":65536}, {"port":"443"}):
            response = self.http.put("/api/mqtt", json=self.profile(password=marker, **changes))
            self.assertEqual(response.status_code, 422)
            self.assertNotIn(marker, response.text)
            self.assertNotIn("tanggal", response.text)
        self.assertFalse(self.http.get("/api/mqtt").json()["active"])

    def test_manual_probe_access_and_no_persistent_changes(self):
        endpoint = "/api/mqtt/59/test"
        self.assertEqual(self.http.post(endpoint, json={}).status_code, 409)
        self.assertEqual(self.http.post("/api/mqtt/61/test", json={}).status_code, 404)
        with storage.db() as con:
            before = list(con.iterdump())
        with patch.object(mqtt.Bridge, "probe", return_value="test-token") as probe:
            with patch.object(mqtt, "MONITOR_ONLY", True), self.assertLogs("uvicorn.error") as logs:
                reply = self.http.post(endpoint, json={})
            self.assertEqual(reply.json(), {"queued":True, "probe":"test-token"})
            self.assertIn("aktor=admin kamar=59", logs.output[0])
            self.assertNotIn("test-token", logs.output[0])
            self.assertEqual(probe.call_args.args[0]["room"], 59)
            with storage.db() as con:
                self.assertEqual(before, list(con.iterdump()))
            user = {"username":"operator", "password":secrets.token_urlsafe(20)}
            self.assertEqual(self.http.post("/api/users", json=user).status_code, 200)
            self.login(user["username"], user["password"])
            self.assertEqual(self.http.post(endpoint, json={}).status_code, 403)
            self.http.post("/api/logout", json={})
            self.assertEqual(self.http.post(endpoint, json={}).status_code, 401)
            probe.assert_called_once()

    def test_guard_blocks_saved_automatic_and_new_activation(self):
        with patch.object(mqtt, "MONITOR_ONLY", True):
            with storage.db(True) as con:
                con.execute("UPDATE devices SET automatic=1 WHERE room=15")
            health = self.http.get("/api/health").json()
            self.assertTrue(health["monitor_only"])
            self.assertEqual(health["mode"], "simulation")
            self.assertFalse(mqtt.snapshot()[14]["automatic"])
            state = self.http.get("/api/mqtt").json()
            self.assertTrue(state["monitor_only"])
            self.assertFalse(state["devices"][14]["automatic"])
            request = dict(version=0, automatic=True, target=False)
            response = self.http.put("/api/mqtt/15/mode", json=request)
            self.assertEqual(response.status_code, 409)
            self.assertIn("Pra-produksi", response.text)
            request["automatic"] = False
            self.assertEqual(self.http.put("/api/mqtt/15/mode", json=request).status_code, 200)

    def test_manual_override_api_revision_rbac_guard_status_and_cancel(self):
        with storage.db(True) as con:
            con.execute("UPDATE broker SET host='broker.example',active=1,revision=1")
            con.execute("UPDATE devices SET automatic=1,bound_board='board00000001' WHERE room=15")
        status = dict(configured=True, connected=True, online=True, reported=False, kind="esp32",
                      warning="", connection="connection1", board="board00000001", session="session1",
                      pending=None, contact=False, ack=0)
        with patch.object(mqtt.Bridge, "status", side_effect=lambda unit: dict(status)):
            device = self.http.get("/api/mqtt").json()["devices"][14]
            body = dict(target=True, duration=300, control_revision=device["control_revision"])
            path = "/api/mqtt/15/manual"
            for invalid in (dict(body, duration=301), dict(body, duration=True),
                            dict(body, target=1), dict(body, extra="rejected")):
                self.assertEqual(self.http.post(path, json=invalid).status_code, 422)
            self.assertEqual(self.http.post(path, json=dict(body, control_revision="stale")).status_code, 409)
            accepted = self.http.post(path, json=body)
            self.assertEqual(accepted.status_code, 200, accepted.text)
            result = accepted.json()
            self.assertEqual((result["accepted"], result["room"], result["target"]), (True, 15, True))
            self.assertGreater(result["expires"], int(time.time()))
            current = self.http.get("/api/mqtt").json()["devices"][14]
            self.assertTrue(current["manual_override"])
            self.assertTrue(current["manual_target"])
            self.assertFalse(current["manual_sent"])
            self.assertEqual(current["manual_ack_at"], 0)
            self.assertGreater(current["manual_remaining"], 0)
            self.assertEqual(self.http.post(path, json=body).status_code, 409)
            self.assertEqual(self.http.request("DELETE", path, json={"revision":"stale"}).status_code, 409)
            canceled = self.http.request("DELETE", path, json={"revision":result["revision"]})
            self.assertEqual(canceled.status_code, 200, canceled.text)
            self.assertFalse(self.http.get("/api/mqtt").json()["devices"][14]["manual_override"])

            operator = {"username":"operator", "password":secrets.token_urlsafe(20)}
            self.assertEqual(self.http.post("/api/users", json=operator).status_code, 200)
            self.login(operator["username"], operator["password"])
            self.assertEqual(self.http.post(path, json=body).status_code, 403)

            self.login()
            with patch.object(mqtt, "MONITOR_ONLY", True):
                self.assertEqual(self.http.post(path, json=body).status_code, 409)

    def test_manual_override_is_removed_when_durable_audit_fails(self):
        with storage.db(True) as con:
            con.execute("UPDATE broker SET host='broker.example',active=1,revision=1")
            con.execute("UPDATE devices SET automatic=1,bound_board='board00000001' WHERE room=15")
        status = dict(configured=True, connected=True, online=True, reported=False, kind="esp32",
                      warning="", connection="connection1", board="board00000001", session="session1",
                      pending=None, contact=False, ack=0)
        with patch.object(mqtt.Bridge, "status", side_effect=lambda unit: dict(status)):
            device = self.http.get("/api/mqtt").json()["devices"][14]
            body = dict(target=True, duration=30, control_revision=device["control_revision"])

            def failing_write(write=False):
                if write:
                    raise sqlite3.OperationalError("audit sink unavailable")
                return storage.db(False)

            with patch.object(app, "db", side_effect=failing_write):
                response = self.http.post("/api/mqtt/15/manual", json=body)
            self.assertEqual(response.status_code, 503)
            self.assertIn("Audit tidak tersimpan", response.text)
            self.assertFalse(self.http.get("/api/mqtt").json()["devices"][14]["manual_override"])


class Transport(unittest.IsolatedAsyncioTestCase):
    def test_diagnostics_are_specific_without_leaking_input(self):
        for error, expected in ((socket.gaierror(), "dns"), (ssl.SSLCertVerificationError(), "sertifikat"),
                                (WebsocketConnectionError(), "wss"), (PermissionError(), "acl"),
                                (MqttConnectError(5), "login"), (ConnectionRefusedError(), "listener")):
            wrapped = MqttError("private")
            wrapped.__context__ = error
            message = mqtt.connection_error(error if isinstance(error, (MqttConnectError, PermissionError)) else wrapped)
            self.assertIn(expected, message.lower())
            self.assertNotIn("private", message)

    def test_probe_never_accepts_an_earlier_periodic_reply(self):
        device = mqtt.Device(15, connected=True)
        periodic = json.loads(device.packet())
        token = device.request_probe()
        self.assertTrue(device.accept(json.dumps(dict(periodic, kind="sim", on=False))))
        self.assertNotEqual(device.completed_probe, token)
        ping = json.loads(device.packet())
        self.assertFalse(device.accept(json.dumps(dict(periodic, kind="sim", on=False))))
        self.assertTrue(device.accept(json.dumps(dict(ping, kind="sim", on=False))))
        self.assertEqual(device.completed_probe, token)
        self.assertTrue(device.probe_ok)

    async def test_no_set_when_restricted_or_stale(self):
        channel = object.__new__(mqtt.Channel)
        channel.bridge = mqtt.Bridge()
        unit = dict(room=15, automatic=True, sample=False, target=True, cmd="test")
        channel.units = {15: unit}
        device = mqtt.Device(15, connected=True, kind="esp32", last_rx=time.monotonic(),
                             reported=False, due=time.monotonic()+30)
        channel.devices = {15:device}
        client = AsyncMock()
        with patch.object(mqtt, "MONITOR_ONLY", True):
            await channel.send_one(client, 15)
            client.publish.assert_not_awaited()
            device.request_probe()
            await channel.send_one(client, 15)
            self.assertEqual(json.loads(client.publish.await_args.args[1])["op"], "ping")
            device.due = 0
            await channel.send_one(client, 15)
            self.assertFalse(device.probe_ok)
            self.assertFalse(device.live())
        device.last_rx = time.monotonic()
        with patch.object(mqtt, "still_current", return_value=False):
            await channel.send_one(client, 15)
        self.assertEqual(client.publish.await_count, 1)

    async def test_manual_override_uses_existing_channel_ping_and_set_path(self):
        bridge = mqtt.Bridge()
        unit = dict(room=1, key=(0, 1), control_version=1, bound_board="0123456789ab",
                    version=1, target=False, automatic=True, sample=False,
                    cmd=mqtt.topic(1, "cmd"))
        device = mqtt.Device(1, connected=True, kind="esp32", last_rx=time.monotonic(),
                             reported=False, due=time.monotonic()+30,
                             board="0123456789ab", session="0123456789abcdef")
        channel = object.__new__(mqtt.Channel)
        channel.bridge = bridge
        channel.error = ""
        channel.units = {1:unit}
        channel.devices = {1:device}
        bridge.channels[(0, 1)] = channel
        status = bridge.status(unit)
        override = create_override(unit, status, mqtt.control_key(unit), True, 300,
                                   time.time(), "lease-revision", monitor_only=False,
                                   audit_paused=False, actor="admin")
        bridge.overrides[1] = override
        client = AsyncMock()
        client.publish.return_value = None
        with patch.object(mqtt, "still_current", return_value=True):
            await channel.send_one(client, 1)
            ping = json.loads(client.publish.await_args.args[1])
            self.assertEqual(ping["op"], "ping")
            self.assertEqual(client.publish.await_args.args[0], unit["cmd"])
            self.assertTrue(device.accept(json.dumps({
                "room":1, "device":mqtt.device_id(1), "id":ping["id"], "op":"ping",
                "kind":"esp32", "on":False, "session":device.session, "board":device.board
            })))
            await channel.send_one(client, 1)
            manual_set = json.loads(client.publish.await_args.args[1])
            self.assertTrue(bridge.override_view(unit, bridge.status(unit))["manual_sent"])
            self.assertTrue(device.accept(json.dumps({
                "room":1, "device":mqtt.device_id(1), "id":manual_set["id"], "op":"set",
                "kind":"esp32", "on":True, "session":device.session, "board":device.board
            })))
            await bridge.record_manual_ack(1, True)
            bridge.overrides[1] = replace(bridge.overrides[1], expires=time.time()-1)
            device.due = 0
            await channel.send_one(client, 1)
            restore_ping = json.loads(client.publish.await_args.args[1])
            self.assertEqual(restore_ping["op"], "ping")
            self.assertTrue(device.accept(json.dumps({
                "room":1, "device":mqtt.device_id(1), "id":restore_ping["id"], "op":"ping",
                "kind":"esp32", "on":True, "session":device.session, "board":device.board
            })))
            await channel.send_one(client, 1)
        sent = [json.loads(call.args[1]) for call in client.publish.await_args_list]
        self.assertEqual([packet["op"] for packet in sent], ["ping", "set", "ping", "set"])
        self.assertIs(sent[1]["on"], True)
        self.assertIs(sent[3]["on"], False)
        self.assertTrue(all(call.args[0] == unit["cmd"] for call in client.publish.await_args_list))

    async def test_manual_target_matching_report_still_publishes_set(self):
        bridge = mqtt.Bridge()
        unit = dict(room=1, key=(0, 1), control_version=1, bound_board="0123456789ab",
                    version=1, target=True, automatic=True, sample=False,
                    cmd=mqtt.topic(1, "cmd"))
        device = mqtt.Device(1, connected=True, kind="esp32", last_rx=time.monotonic(),
                             reported=False, due=time.monotonic()+30,
                             board="0123456789ab", session="0123456789abcdef")
        channel = object.__new__(mqtt.Channel)
        channel.bridge = bridge
        channel.error = ""
        channel.units = {1:unit}
        channel.devices = {1:device}
        bridge.channels[(0, 1)] = channel
        override = create_override(unit, bridge.status(unit), mqtt.control_key(unit), False, 60,
                                   time.time(), "matching-target", monitor_only=False,
                                   audit_paused=False, actor="admin")
        bridge.overrides[1] = override
        client = AsyncMock()
        client.publish.return_value = None
        with patch.object(mqtt, "still_current", return_value=True):
            await channel.send_one(client, 1)
            ping = json.loads(client.publish.await_args.args[1])
            self.assertEqual(ping["op"], "ping")
            self.assertTrue(device.accept(json.dumps({
                "room":1, "device":mqtt.device_id(1), "id":ping["id"], "op":"ping",
                "kind":"esp32", "on":False, "session":device.session, "board":device.board
            })))
            await channel.send_one(client, 1)
        command = json.loads(client.publish.await_args.args[1])
        self.assertEqual(command["op"], "set")
        self.assertIs(command["on"], False)
        self.assertTrue(bridge.override_view(unit, bridge.status(unit))["manual_sent"])

    async def test_partial_suback_keeps_permitted_rooms_running(self):
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.subscribe.return_value = [1,128]
        client.publish.return_value = None
        event = asyncio.Event()

        async def messages():
            await event.wait()
            if event.is_set():
                yield None

        client.messages = messages()
        units = {n:dict(host="broker.example", port=443, tls=True, key=(0,1), username="", secret=None,
                        state=mqtt.topic(n,"state"), cmd=mqtt.topic(n,"cmd"), automatic=False,
                        target=False, sample=False, room=n)
                 for n in (1,2)}
        bridge = mqtt.Bridge()
        with patch("aiomqtt.Client", return_value=client):
            channel = mqtt.Channel(units, bridge)
            bridge.channels[(0,1)] = channel
            try:
                for _ in range(50):
                    if client.publish.await_count:
                        break
                    await asyncio.sleep(.01)
                self.assertTrue(bridge.status(units[1])["connected"])
                self.assertFalse(bridge.status(units[2])["connected"])
                self.assertIn("ACL", bridge.status(units[2])["warning"])
                self.assertEqual([c.args[0] for c in client.publish.await_args_list], [mqtt.topic(1, "cmd")])
                self.assertIsNone(bridge.probe(units[2]))
            finally:
                channel.task.cancel()
                await asyncio.gather(channel.task, return_exceptions=True)
