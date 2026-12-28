"""No external broker. The TLS / WSS integration suite exercises the real wire."""
import asyncio
import json
import os
import secrets
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bench_commands as bench
import mqtt_service as mqtt
import storage
from test_ayukost import APIBase


class BenchCommands(APIBase):
    path = "/api/mqtt/59/bench"

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AYUKOST_BENCH_BROKER="lab.example:443"))
        with storage.db(True) as con:
            con.execute("""UPDATE devices SET host='lab.example',port=443,username='qa',secret=?
                WHERE room=59""", (storage.cipher().encrypt(b"synthetic"),))
        self.live = dict(online=True, kind="bench", warning="")
        self.enterContext(patch.object(mqtt.Bridge, "status", return_value=self.live))
        self.revision = self.http.get("/api/mqtt").json()["devices"][58]["bench_revision"]
        self.payload = dict(revision=self.revision, on=True)

    def test_access_and_strict_command(self):
        with patch.object(bench, "send") as send:
            for fields in ({"on":1}, {"on":"false"}, {"topic":"test"}, {"retain":True}):
                self.assertEqual(self.http.post(self.path, json={**self.payload, **fields}).status_code, 422)
            self.assertEqual(self.http.post(self.path, json=self.payload, headers={"X-AyuKost":""}).status_code, 403)
            user = dict(username="operator", password=secrets.token_hex(14))
            self.http.post("/api/users", json=user)
            self.login(user["username"], user["password"])
            self.assertEqual(self.http.post(self.path, json=self.payload).status_code, 403)
            self.http.post("/api/logout", json={})
            self.assertEqual(self.http.post(self.path, json=self.payload).status_code, 401)
            send.assert_not_awaited()

    def test_locks_and_profile_change(self):
        def blocked():
            self.assertEqual(self.http.post(self.path, json=self.payload).status_code, 409)

        with patch.object(bench, "send") as send:
            for broker in ("", "lab.example:8883", "other.example:443"):
                with patch.dict(os.environ, AYUKOST_BENCH_BROKER=broker):
                    blocked()
            with patch.object(mqtt, "MONITOR_ONLY", True):
                blocked()
            for changes in ({"kind":"esp32"}, {"kind":"sim"}, {"online":False}, {"warning":"ACL"}):
                with patch.dict(self.live, changes):
                    blocked()
            with storage.db(True) as con:
                con.execute("UPDATE devices SET automatic=1 WHERE room=59")
            blocked()
            with storage.db(True) as con:
                con.execute("UPDATE devices SET automatic=0 WHERE room=59")
                con.execute("UPDATE rooms SET sample=1 WHERE id=59")
            blocked()
            with storage.db(True) as con:
                con.execute("UPDATE rooms SET sample=0 WHERE id=59")
                con.execute("UPDATE devices SET revision=revision+1 WHERE room=59")
            blocked()
            send.assert_not_awaited()

    def test_revalidate_before_set_and_no_database_writes(self):
        async def exchange(unit, target, tls, recheck):
            with patch.dict(self.live, kind="esp32"):
                await recheck()
            self.fail("A device changed identity between ping and SET")

        with storage.db() as con:
            before = list(con.iterdump())
        with patch.object(bench, "send", side_effect=exchange) as send:
            self.assertEqual(self.http.post(self.path, json=self.payload).status_code, 409)
            send.assert_awaited_once()
        with patch.object(bench, "send", side_effect=TimeoutError) as send:
            self.assertEqual(self.http.post(self.path, json=self.payload).status_code, 504)
            send.assert_awaited_once()
        with patch.object(bench, "send", return_value={"id":"x","on":True,"at":1}):
            result = self.http.post(self.path, json=self.payload)
            self.assertEqual(result.json()["device"], "ayukost-esp-59")
            self.assertNotIn("synthetic", result.text)
        with storage.db() as con:
            self.assertEqual(list(con.iterdump()), before)

    def test_bad_reply_cannot_confirm_set(self):
        unit = mqtt.snapshot()[58]

        async def exercise(changes, retain=False):
            client = AsyncMock()

            async def messages():
                command = json.loads(client.publish.await_args.args[1])
                reply = {**command, "kind":"bench", **changes}
                yield SimpleNamespace(payload=json.dumps(reply), retain=retain, topic=unit["state"])

            client.messages = messages()
            with self.assertRaises(bench.BenchError):
                await bench.exchange(client, unit, True)
            client.publish.assert_awaited_once()
            self.assertEqual(client.publish.await_args.kwargs, {"qos":1, "retain":False})

        for update in ({"id":"old"}, {"op":"ping"}, {"device":"wrong"}, {"room":58}, {"kind":"esp32"},
                       {"kind":"sim"}, {"on":False}, {"on":1}):
            asyncio.run(exercise(update))
        asyncio.run(exercise({}, retain=True))
