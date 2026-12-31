"""R03 regression tests. No production broker, disk or hardware."""
import asyncio
import json
import secrets
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import app
import mqtt_service as mqtt
import storage
from test_ayukost import APIBase


def answer(d, **changes):
    return d.accept(json.dumps({**d.pending, "kind": "esp32", "on": False, **changes}))


class Operator(APIBase):
    def setUp(self):
        self.enterContext(patch.object(mqtt, "MONITOR_ONLY", False))
        self.enterContext(patch.object(mqtt.Bridge, "run", AsyncMock()))
        super().setUp()
        self.profile = dict(host="broker.example", port=443, tls=True,
                            username="test", password=secrets.token_hex(12))
        self.assertEqual(self.http.put("/api/mqtt", json=self.profile).status_code, 200)
        self.bridge = app.app.state.bridge

    def connect(self):
        unit = mqtt.snapshot()[14]
        device = mqtt.Device(15, connected=True)
        device.packet()
        self.assertTrue(answer(device, session="a"*16, board="1"*12))
        self.bridge.channels[unit["key"]] = SimpleNamespace(devices={15:device}, error="")
        return device

    def devices(self):
        return self.http.get("/api/mqtt").json()["devices"]

    def confirmation(self):
        d = self.devices()[14]
        self.assertTrue(d["online"])
        return dict(automatic=True, target=d["target"], version=d["version"],
                    control_revision=d["control_revision"])

    def test_unchanged_main_and_impact(self):
        with storage.db(True) as con:
            con.execute("UPDATE devices SET automatic=1")
        before = mqtt.snapshot()
        for password in ("", self.profile["password"]):
            reply = self.http.put("/api/mqtt", json={**self.profile,
                                  "host":"wss://BROKER.example:443/mqtt", "password":password})
            self.assertEqual(reply.json(), {"unchanged":True})
            self.assertEqual(before, mqtt.snapshot())
        changed = {**self.profile, "host":"new.example"}
        self.assertEqual(self.http.put("/api/mqtt", json=changed).status_code, 409)
        self.assertEqual(self.http.request("DELETE", "/api/mqtt", json={}).status_code, 409)
        self.assertEqual(self.http.put("/api/mqtt", json={**changed, "confirm_rooms":[1]}).status_code, 409)
        self.assertEqual(self.http.put("/api/mqtt", json={**changed, "confirm_rooms":list(range(1,61))}).status_code, 200)
        self.assertFalse(any(d["stored_automatic"] for d in self.devices()))

    def test_stale_dialog_profile_session_and_mode(self):
        self.connect()
        path = "/api/mqtt/15/mode"
        old = self.confirmation()
        self.assertEqual(self.http.put("/api/mqtt/15", json={**self.profile,"host":"lab.example"}).status_code, 200)
        self.connect()
        self.assertEqual(self.http.put(path, json=old).status_code, 409)
        data = self.confirmation()
        self.connect()
        self.assertEqual(self.http.put(path, json=data).status_code, 409)
        fresh = self.confirmation()
        self.assertEqual(self.http.put(path, json=fresh).status_code, 200)
        self.assertEqual(self.devices()[14]["bound_board"], "1"*12)
        same = {**self.profile,"host":"lab.example","password":""}
        self.assertTrue(self.http.put("/api/mqtt/15", json=same).json()["unchanged"])
        self.assertTrue(self.devices()[14]["automatic"])
        self.assertEqual(self.http.put(path, json={**fresh, "automatic":False}).status_code, 200)
        self.assertEqual(self.http.put(path, json=fresh).status_code, 409)

    def test_liveness_separate_from_readiness_and_guard(self):
        with storage.db(True) as con:
            con.execute("UPDATE devices SET automatic=1")
        self.assertEqual(self.http.get("/api/health").json()["mode"], "auto")
        summary = self.http.get("/api/mqtt").json()["operations"]
        self.assertTrue(summary["stale"])
        self.assertEqual(len(summary["offline_auto"]), 60)
        with patch.object(mqtt, "MONITOR_ONLY", True):
            state = self.http.get("/api/mqtt").json()
            self.assertEqual(state["operations"]["stored"], 60)
            self.assertFalse(any(d["automatic"] for d in state["devices"]))

    def test_renewal_and_optional_income_commit_once_with_name(self):
        self.add(room=15, tenant="Nama uji")
        body = {"version":1, "cash_amount":800000}
        path = "/api/rooms/15/extend"
        self.assertEqual(self.http.post(path, json=body).status_code, 200)
        self.assertEqual(self.http.post(path, json=body).status_code, 409)
        self.assertEqual(self.http.post("/api/rooms/15/end", json={"version":2}).status_code, 200)
        with storage.db() as con:
            self.assertEqual([r[0] for r in con.execute("SELECT amount FROM cashflow")], [800000])
        self.assertIn("Nama uji", self.http.get("/api/events?room=15").json()[0]["action"])


def group(size=1):
    ch = object.__new__(mqtt.Channel)
    ch.bridge = mqtt.Bridge()
    ch.units = {i:dict(room=i, key=(0,1), version=1, target=True, automatic=True,
                       bound_board="", control_version=1, sample=False,
                       cmd=mqtt.topic(i,"cmd"), state=mqtt.topic(i,"state"))
                for i in range(1, size+1)}
    ch.devices = {i:mqtt.Device(i, connected=True) for i in ch.units}
    return ch


class Recovery(unittest.IsolatedAsyncioTestCase):
    async def test_60_acks_do_not_wait_for_sqlite(self):
        ch = group(60)

        async def messages():
            for i,d in ch.devices.items():
                body = dict(json.loads(d.packet(True)),kind="esp32")
                yield SimpleNamespace(topic=ch.units[i]["state"], payload=json.dumps(body), retain=False)

        # No writer running until all replies have been ingested.
        await ch.receive(SimpleNamespace(messages=messages()))
        self.assertEqual(sum(bool(d.ack) for d in ch.devices.values()),60)
        audit = ch.bridge.audit
        self.assertEqual(audit.queue.qsize(),60)
        with patch.object(mqtt, "write_events") as write:
            writer = asyncio.create_task(audit.run())
            try:
                await asyncio.wait_for(audit.queue.join(),2)
                self.assertEqual(len(write.call_args.args[0]),60)
            finally:
                writer.cancel()
                await asyncio.gather(writer,return_exceptions=True)

    async def test_timeout_keeps_shared_channel_and_retries_ping(self):
        ch = group(60)
        client = AsyncMock()
        async def publish(topic, *args, **kw):
            if topic == ch.units[15]["cmd"]:
                try:
                    raise TimeoutError
                except TimeoutError:
                    raise mqtt.MqttError("Operation timed out") from None
        client.publish.side_effect = publish
        await asyncio.gather(*(ch.send_one(client,n) for n in ch.units))
        self.assertTrue(all(d.connected for d in ch.devices.values()))
        self.assertEqual(sum(bool(d.pending) for d in ch.devices.values()),59)
        self.assertEqual(ch.devices[15].timeouts,1)
        client.publish.side_effect = mqtt.MqttError("transport")
        ch.devices[15].due = 0
        with self.assertRaises(mqtt.MqttError):
            await ch.send_one(client,15)

    async def test_partial_acl_can_recover(self):
        ch = group(2)
        ch.devices[2].connected = False
        client = AsyncMock()
        client.subscribe.return_value = [1]
        with patch("mqtt_service.asyncio.sleep", new=AsyncMock()):
            await ch.retry_subscriptions(client,[2])
        client.subscribe.assert_awaited_once_with([(ch.units[2]["state"],1)])
        self.assertTrue(ch.devices[2].connected)
        self.assertFalse(ch.devices[2].live())

    async def test_ping_before_set_then_session_and_board_guard(self):
        ch = group()
        d = ch.devices[1]
        client = AsyncMock()
        chip = "a"*12
        session = "1"*16
        d.packet()
        self.assertTrue(answer(d, board=chip, session=session))
        with patch.object(mqtt,"still_current",return_value=True), patch.object(mqtt,"MONITOR_ONLY",False):
            await ch.send_one(client,1)
            self.assertEqual(d.pending["op"],"ping")
            self.assertTrue(answer(d, board=chip, session=session))
            await ch.send_one(client,1)
            self.assertEqual(d.pending["op"],"set")
            self.assertEqual(d.pending["session"],session)
            self.assertFalse(answer(d, board=chip, session="2"*16, on=True))
            self.assertTrue(answer(d, board=chip, session=session, on=True))
            ch.units[1].update(target=False, bound_board="f"*12)
            await ch.send_one(client,1)
            self.assertEqual(client.publish.await_count,2)
            ch.units[1]["bound_board"] = chip
            d.packet()
            self.assertTrue(answer(d, board=chip, session=session, on=True, contact=False))
            await ch.send_one(client,1)
            self.assertEqual(client.publish.await_count,2)
            self.assertEqual(d.fault,"CONTACT_MISMATCH")

    async def test_queue_pressure_holds_new_set(self):
        ch = group()
        d = ch.devices[1]
        d.packet(key=mqtt.control_key(ch.units[1]))
        self.assertTrue(answer(d))
        client = AsyncMock()
        for _ in range(192):
            await ch.bridge.audit.append(1, "test")
        with patch.object(mqtt, "still_current", return_value=True):
            await ch.send_one(client,1)
        client.publish.assert_not_awaited()
