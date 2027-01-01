"""Room presence regression with a fake clock and no external MQTT connection."""
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import app
import mqtt_service as mqtt
import storage
from test_ayukost import APIBase


def channel(units, bridge=None):
    ch = object.__new__(mqtt.Channel)
    ch.units = {u["room"]: u for u in units}
    ch.bridge = bridge or mqtt.Bridge()
    ch.devices = {n: mqtt.Device(n, connected=True) for n in ch.units}
    ch.error = ""
    ch.bridge.channels[units[0]["key"]] = ch
    return ch


def rooms(n=1):
    return [dict(room=i, key=(0, 1), automatic=False, stored_automatic=False, sample=False,
                 target=False, cmd=mqtt.topic(i, "cmd"), state=mqtt.topic(i, "state"))
            for i in range(1, n+1)]


async def receive(ch, n, kind="bench", retain=False, **changes):
    async def messages():
        body = {**ch.devices[n].pending, "on": False, "kind": kind, **changes}
        yield SimpleNamespace(topic=ch.units[n]["state"], payload=json.dumps(body), retain=retain)
    await ch.receive(SimpleNamespace(messages=messages()))


class Presence(unittest.IsolatedAsyncioTestCase):
    async def test_60_silent_rooms_then_one_replies(self):
        ch = channel(rooms(60))
        t = 1000
        async def publish(topic, payload, **opts):
            p = json.loads(payload)
            self.assertEqual(p["op"], "ping")
            self.assertNotIn("on", p)
            if t >= 1330 and p["room"] == 1:
                await receive(ch, 1)
        client = SimpleNamespace(publish=publish)
        with patch.object(mqtt, "time", SimpleNamespace(monotonic=lambda:t, time=lambda:t+1800000000)):
            for cycle in range(12):
                for offset in (0,12):
                    t = 1000 + cycle*30 + offset
                    for i in ch.devices:
                        await ch.send_one(client, i)
                state = [{**u, **ch.bridge.status(u)} for u in ch.units.values()]
                summary = ch.bridge.overview(state)
                self.assertTrue(all(d["connected"] for d in state))
                self.assertFalse(any(d["warning"] for d in state))
                self.assertEqual(summary["operational_timeouts"], 0)
                if cycle == 10:
                    self.assertEqual(summary["initial_timeouts"], 660)
                    self.assertEqual(summary["timeouts"], 660)
                    self.assertTrue(all(d["presence"] == "unseen" for d in state))
                    self.assertEqual(ch.bridge.audit.queue.qsize(), 0)
                if cycle == 11:
                    self.assertEqual(state[0]["presence"], "online")
                    self.assertEqual(state[0]["missed_pings"], 0)
                    self.assertEqual(state[0]["initial_timeouts"], 11)
                    self.assertEqual(sum(d["presence"] == "unseen" for d in state), 59)
                    self.assertEqual(summary["initial_timeouts"], 719)

    async def test_retry_alarm_and_recovery_leave_no_stale_output(self):
        ch = channel(rooms())
        d = ch.devices[1]
        u = ch.units[1]
        d.packet()
        await receive(ch, 1, "esp32", on=True, board="1"*12, session="2"*16)
        self.assertTrue(ch.bridge.status(u)["reported"])
        for count, presence in enumerate(("retrying", "fault"), 1):
            d.packet()
            d.due = 0
            await ch.send_one(AsyncMock(), 1)
            s = ch.bridge.status(u)
            self.assertEqual(s["presence"], presence)
            self.assertFalse(s["online"])
            self.assertIsNone(s["reported"])
            self.assertEqual(s["connection"], "")
            self.assertEqual(s["missed_pings"], count)
            self.assertEqual(s["initial_timeouts"], 0)
            self.assertEqual(s["timeouts"], count)
        d.packet()
        await receive(ch, 1, id="stale")
        self.assertEqual(ch.bridge.status(u)["presence"], "fault")
        await receive(ch, 1, "esp32")
        self.assertEqual(ch.bridge.status(u)["presence"], "online")
        self.assertEqual(d.missed_pings, 0)
        self.assertEqual(d.timeouts, 2)
        self.assertEqual(ch.bridge.audit.queue.qsize(), 1)

    async def test_broker_acl_puback_set_and_board_faults_take_priority(self):
        ch = channel(rooms())
        u, d = ch.units[1], ch.devices[1]
        def fault():
            s = ch.bridge.status(u)
            self.assertEqual(s["presence"], "fault")
            self.assertTrue(s["warning"])
        ch.error = "Login MQTT ditolak"
        fault()
        ch.error = ""
        d.warning = "ACL"
        fault()
        d.warning = ""
        client = AsyncMock()
        client.publish.side_effect = TimeoutError
        await ch.send_one(client, 1)
        fault()
        self.assertEqual(d.initial_timeouts, 0)
        d.due = 0
        client.publish.side_effect = None
        await ch.send_one(client, 1)
        self.assertEqual(ch.bridge.status(u)["presence"], "unseen")
        await receive(ch, 1, "esp32", contact=True)
        fault()
        self.assertTrue(ch.bridge.status(u)["online"])
        d.packet()
        await receive(ch, 1, "esp32")
        d.packet(True)
        d.due = 0
        await ch.send_one(client, 1)
        fault()
        self.assertEqual(d.timeouts, 2)
        self.assertEqual(d.initial_timeouts, 0)
        self.assertEqual(d.missed_pings, 0)

    async def test_unseen_never_masks_an_expected_board(self):
        for flag in ({"stored_automatic":True}, {"automatic":True},
                     {"bound_board":"a"*12}, {"first_reply_at":100}):
            ch = channel(rooms())
            u, d = ch.units[1], ch.devices[1]
            u.update(flag)
            self.assertEqual(ch.bridge.status(u)["presence"], "retrying")
            for _ in range(2):
                d.packet()
                d.due = 0
                await ch.send_one(AsyncMock(), 1)
            self.assertEqual(ch.bridge.status(u)["presence"], "fault")
            self.assertEqual(d.initial_timeouts, 0)
            self.assertEqual(d.timeouts, 2)


class PresenceHistory(APIBase):
    def setUp(self):
        self.enterContext(patch.object(mqtt.Bridge, "run", AsyncMock()))
        super().setUp()

    def test_first_matched_board_ping_survives_restart_without_restoring_online(self):
        def devices():
            return self.http.get("/api/mqtt").json()["devices"]
        self.assertTrue(all(d["presence"] == "unconfigured" for d in devices()))
        with storage.db(True) as con:
            con.execute("UPDATE broker SET active=1,host='broker.example'")
        before = mqtt.snapshot()
        ch = channel(before, app.app.state.bridge)

        async def exercise():
            for n, kind, extra in [(1,"sim",{}), (2,"bench",dict(retain=True)),
                                   (3,"esp32",dict(id="old")), (4,"bench",{}), (5,"esp32",{})]:
                ch.devices[n].packet()
                await receive(ch, n, kind, **extra)
            audit = ch.bridge.audit
            self.assertEqual(audit.queue.qsize(), 2)
            writer = asyncio.create_task(audit.run())
            try:
                await asyncio.wait_for(audit.queue.join(), 3)
            finally:
                writer.cancel()
                await asyncio.gather(writer, return_exceptions=True)

        asyncio.run(exercise())
        active = devices()
        self.assertEqual(active[0]["kind"], "sim")
        self.assertEqual(active[3]["presence"], "online")
        self.assertTrue(active[4]["first_reply_at"])
        # Recreate all volatile state and repeat the additive migration.
        storage.migrate()
        app.app.state.bridge = mqtt.Bridge()
        fresh = devices()
        self.assertEqual([d["presence"] for d in fresh[:5]], ["unseen"]*3+["retrying"]*2)
        self.assertFalse(any(d["online"] or d["reported"] is not None or d["ack"] for d in fresh))
        mqtt.write_events([(1800000001,None,4),(1800000002,"audit test",4)])
        after = mqtt.snapshot()
        self.assertEqual(after[3]["first_reply_at"], active[3]["first_reply_at"])
        for old, new in zip(before, after):
            self.assertEqual(old, {**new, "first_reply_at":0})
        with storage.db() as con:
            self.assertEqual([r[0] for r in con.execute("SELECT action FROM events WHERE actor='MQTT'")],
                             ["audit test"])
