import asyncio
import json
import secrets
import socket
import ssl
import time
import unittest
from unittest.mock import AsyncMock, patch

from aiomqtt.exceptions import MqttConnectError, MqttError
from paho.mqtt.client import WebsocketConnectionError

import mqtt_service as mqtt
import storage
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
        unit = dict(automatic=True, sample=False, target=True, cmd="test")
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
                        state=mqtt.topic(n,"state"), cmd=mqtt.topic(n,"cmd"), automatic=False, room=n)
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
