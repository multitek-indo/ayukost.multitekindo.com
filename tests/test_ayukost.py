import os
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app
import storage
from billing import details, monthly


def sample(start="2027-01-05", paid=0, grace=3, day="2027-01-05"):
    return details(dict(start=start, paid=paid, grace=grace), date.fromisoformat(day))


class Calendar(unittest.TestCase):
    def test_cutoff_exact_day(self):
        for day, state, on in [(4, "planned", False), (5, "grace", True),
                               (7, "grace", True), (8, "off", False)]:
            row = sample(day=f"2027-01-{day:02d}")
            self.assertEqual((row["state"], row["on"], row["cutoff"]), (state, on, "2027-01-08"))

    def test_prepaid(self):
        row = sample(paid=1)
        self.assertEqual((row["due"], row["cutoff"], row["state"]), ("2027-02-05", "2027-02-08", "active"))

    def test_february_and_recovery(self):
        for year, last in [(2027, 28), (2028, 29)]:
            a = date(year, 1, 31)
            self.assertEqual(monthly(a, 1), date(year, 2, last))
            self.assertEqual(monthly(a, 2), date(year, 3, 31))

    def test_zero_grace(self):
        self.assertFalse(sample(grace=0)["on"])

    def test_year_rollover(self):
        row = sample(start="2026-12-31", paid=1, grace=5)
        self.assertEqual((row["due"], row["cutoff"]), ("2027-01-31", "2027-02-05"))

    def test_arrears_advance_exactly_one_period(self):
        self.assertEqual(sample(day="2027-03-08", paid=1)["state"], "off")


class APIBase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        root = patch.object(storage, "ROOT", self.root)
        root.start()
        self.addCleanup(root.stop)
        self.day = patch.object(app, "today", return_value=date(2027, 1, 8))
        self.date = self.day.start()
        self.addCleanup(self.day.stop)
        self.password = secrets.token_urlsafe(18)
        mask = os.umask(0o077)
        try:
            storage.init(self.password)
        finally:
            os.umask(mask)
        app.attempts.clear()
        self.http = TestClient(app.app, base_url="http://127.0.0.1:18960", headers={"X-AyuKost": "1"})
        self.http.__enter__()
        self.addCleanup(self.http.__exit__, None, None, None)
        self.lease = dict(tenant="Uji", start="2027-01-05", paid=0, grace=3, version=0)
        self.login()

    def login(self, name="admin", password=None):
        res = self.http.post("/api/login", json=dict(username=name, password=password or self.password))
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def state(self):
        result = self.http.get("/api/dashboard")
        self.assertEqual(result.status_code, 200)
        return result.json()

    def add(self, room=1, **changes):
        return self.http.put(f"/api/rooms/{room}", json={**self.lease, **changes})


class API(APIBase):
    def test_initial_state_and_login_required(self):
        rooms = self.state()["rooms"]
        self.assertEqual(len(rooms), 60)
        self.assertTrue(all(not r["on"] and r["va"] == 900 for r in rooms))
        self.assertEqual(self.http.get("/").status_code, 200)
        self.assertEqual(self.http.get("/api/health").json()["mode"], "simulation")
        self.http.post("/api/logout", json={})
        for path in ("dashboard", "events", "mqtt", "users"):
            self.assertEqual(self.http.get("/api/" + path).status_code, 401)
        self.assertEqual(self.add().status_code, 401)

    def test_confirm_payment_and_end_lease(self):
        self.assertEqual(self.add(60).status_code, 200)
        room = self.state()["rooms"][-1]
        self.assertEqual(room["state"], "off")
        paid = self.http.post("/api/rooms/60/extend", json={"version":room["version"]})
        self.assertEqual(paid.json(), {"due":"2027-02-05", "cutoff":"2027-02-08"})
        room = self.state()["rooms"][-1]
        self.assertTrue(room["on"])
        self.http.post("/api/rooms/60/end", json={"version":room["version"]})
        self.assertEqual(self.state()["rooms"][-1]["state"], "empty")
        self.assertEqual(len(self.http.get("/api/events?room=60").json()), 3)

    def test_two_operators(self):
        self.add()
        with ThreadPoolExecutor(2) as worker:
            codes = list(worker.map(lambda _: self.http.post("/api/rooms/1/extend",
                                                              json={"version": 1}).status_code, range(2)))
        self.assertEqual(sorted(codes), [200, 409])
        self.assertEqual(self.state()["rooms"][0]["paid"], 1)
        self.assertEqual(self.add(version=1, paid=7).status_code, 409)

    def test_early_renewal(self):
        self.add(paid=1)
        self.http.post("/api/rooms/1/extend", json={"version":1})
        self.assertEqual(self.state()["rooms"][0]["due"], "2027-03-05")

    def test_restart_reconciles_once(self):
        self.date.return_value = date(2027, 1, 7)
        self.add()
        self.assertEqual(self.state()["rooms"][0]["state"], "grace")
        self.date.return_value = date(2027, 1, 8)
        app.reconcile()
        app.reconcile()
        state = self.state()
        self.assertEqual(state["rooms"][0]["state"], "off")
        self.assertEqual(sum("terputus" in e["action"] for e in state["events"]), 1)

    def test_invalid_and_empty(self):
        self.assertEqual(self.add(61).status_code, 404)
        for changes in [dict(grace=-1), dict(paid=-1), dict(start="2026-02-29"), dict(grace=32),
                        dict(tenant="  "), dict(sample=True), dict(grace=1.5)]:
            self.assertGreaterEqual(self.add(**changes).status_code, 400)
        self.assertEqual(self.http.post("/api/rooms/1/extend", json={"version":0}).status_code, 400)

    def test_access_and_preferences(self):
        worker = dict(username="operator", password=secrets.token_urlsafe(15))
        self.assertEqual(self.http.post("/api/users", json=worker).status_code, 200)
        self.assertEqual(self.http.post("/api/users", json=worker).status_code, 409)
        self.assertEqual(self.http.put("/api/users/admin", json={"enabled":False}).status_code, 400)
        self.assertFalse(self.login("operator", worker["password"])["admin"])
        self.assertEqual(self.http.get("/api/events").json(), [])
        self.assertEqual(self.state()["events"], [])
        for path in ("mqtt", "users"):
            self.assertEqual(self.http.get("/api/" + path).status_code, 403)
        self.assertEqual(self.http.request("DELETE", "/api/mqtt", json={}).status_code, 403)
        self.assertEqual(self.http.put("/api/mqtt", json=dict(host="localhost",port=8883,username="",
                                                              password="",tls=True)).status_code, 403)
        self.assertEqual(self.http.post("/api/users", json=worker).status_code, 403)
        self.assertEqual(self.http.post("/api/samples/load", json={}).status_code, 403)
        self.assertEqual(self.add().status_code, 200)
        self.assertEqual(self.http.post("/api/theme", json={"palette":"berry","mode":"dark"}).status_code, 200)
        self.assertEqual(self.state()["user"]["palette"], "berry")
        self.assertEqual(self.login()["palette"], "jade")
        self.assertEqual(self.http.put("/api/users/operator", json={"enabled":False}).status_code, 200)
        self.assertEqual(self.http.post("/api/login", json=worker).status_code, 401)

    def test_secrets_and_destination_change(self):
        request = dict(host="broker.example", port=8883, tls=True, username="client", password=secrets.token_hex(16))
        self.assertEqual(self.http.put("/api/mqtt", json=request).status_code, 200)
        result = self.http.get("/api/mqtt")
        self.assertTrue(result.json()["saved"])
        self.assertNotIn(request["password"], result.text + self.http.get("/api/events").text)
        with storage.db() as con:
            secret = con.execute("SELECT secret FROM broker").fetchone()[0]
            self.assertNotIn(request["password"].encode(), secret)
            self.assertEqual(storage.cipher().decrypt(secret).decode(), request["password"])
        request["password"] = ""
        self.assertEqual(self.http.put("/api/mqtt", json=request).status_code, 200)
        request["host"] = "other.example"
        self.assertEqual(self.http.put("/api/mqtt", json=request).status_code, 400)
        self.http.request("DELETE", "/api/mqtt", json={})
        self.assertFalse(self.http.get("/api/mqtt").json()["saved"])

    def test_password_rotation(self):
        new = secrets.token_hex(12)
        self.assertEqual(self.http.post("/api/password", json={"old":self.password,"new":new}).status_code, 200)
        self.assertEqual(self.http.get("/api/dashboard").status_code, 401)
        self.login(password=new)
        with storage.db() as con:
            self.assertNotIn(new, con.execute("SELECT password FROM users").fetchone()[0])

    def test_csrf_and_host(self):
        self.assertEqual(self.http.get("/", headers={"Host":"other.example"}).status_code, 400)
        self.assertEqual(self.http.post("/api/logout", headers={"Origin":"https://other.example"},json={}).status_code,403)
        self.assertEqual(self.http.post("/api/logout", headers={"X-AyuKost":""},json={}).status_code,403)
        self.assertEqual(self.http.get("/api/dashboard").status_code,200)

    def test_sample_data_does_not_clear_real_lease(self):
        self.assertEqual(self.http.post("/api/samples/load",json={}).status_code,200)
        self.assertEqual(sum(r["sample"] for r in self.state()["rooms"]),52)
        self.assertEqual(self.add(6).status_code,200)
        self.http.post("/api/samples/clear",json={})
        self.assertEqual(self.state()["rooms"][5]["tenant"],"Uji")
        self.assertEqual(self.http.post("/api/samples/load",json={}).status_code,409)

    def test_reset_revokes_sessions_and_requires_private_code(self):
        temporary, old, new = [secrets.token_hex(12) for _ in range(3)]
        storage.set_reset_default(temporary)
        self.http.post("/api/users", json=dict(username="user01",password=old))
        admin_cookie = self.http.cookies.get(app.COOKIE)
        self.http.cookies.clear()
        self.login("user01", old)
        worker_cookie = self.http.cookies.get(app.COOKIE)
        self.assertEqual(self.http.post("/api/users/user01/reset",json={}).status_code,403)
        def set_session(token):
            self.http.cookies.clear()
            self.http.cookies.set(app.COOKIE,token)
        set_session(admin_cookie)
        self.assertEqual(self.http.post("/api/users/admin/reset",json={}).status_code,400)
        reset = self.http.post("/api/users/user01/reset",json={}).json()
        self.assertEqual(len(reset["code"]),8)
        self.assertNotIn(reset["code"], self.http.get("/api/events").text)
        set_session(worker_cookie)
        self.assertEqual(self.http.get("/api/dashboard").status_code,401)
        self.http.cookies.clear()
        self.assertEqual(self.http.post("/api/login",json=dict(username="user01",password=old)).status_code,401)
        self.assertEqual(self.login("user01",temporary),{"reset_required":True})
        self.assertEqual(self.http.get("/api/dashboard").status_code,401)
        payload=dict(username="user01",password=temporary,code=reset["code"],new=new)
        self.assertEqual(self.http.post("/api/complete-reset",json={**payload,"code":"XXXXXXXX"}).status_code,400)
        self.assertEqual(self.http.post("/api/complete-reset",json=payload).status_code,200)
        self.assertEqual(self.http.post("/api/complete-reset",json=payload).status_code,400)
        self.assertFalse(self.login("user01",new)["admin"])

    def test_reset_expired_and_ordinary_access(self):
        temporary=secrets.token_hex(12)
        storage.set_reset_default(temporary)
        self.http.post("/api/users",json=dict(username="user02",password=secrets.token_hex(15)))
        self.http.post("/api/users/user02/reset",json={})
        with storage.db(True) as con:
            con.execute("UPDATE users SET reset_until=1 WHERE name='user02'")
        self.assertEqual(self.http.post("/api/login",json=dict(username="user02",password=temporary)).status_code,401)

    def test_profiles_and_interlocks(self):
        storage.migrate()
        profiles=self.http.get("/api/mqtt").json()["devices"]
        self.assertEqual(len(profiles),60)
        for key in ("room","device","cmd","state"):
            self.assertEqual(len({r[key] for r in profiles}),60)
        self.assertFalse(any(d["connected"] for d in profiles))
        profile=dict(host="broker.example",port=8883,tls=True,username="u",password=secrets.token_hex(16))
        self.assertEqual(self.http.put("/api/mqtt/1",json=profile).status_code,200)
        config=self.http.get("/api/mqtt")
        self.assertNotIn(profile["password"],config.text)
        rows=config.json()["devices"]
        self.assertTrue(rows[0]["custom"])
        self.assertFalse(rows[-1]["configured"])
        self.assertEqual(self.http.put("/api/mqtt/61",json=profile).status_code,404)
        self.assertEqual(self.http.put("/api/mqtt/1/mode",json=dict(automatic=True,version=0,target=False)).status_code,409)
        self.assertEqual(self.http.put("/api/mqtt/2",json={**profile,"tls":False}).status_code,400)
        self.assertEqual(self.http.request("DELETE","/api/mqtt/1",json={}).status_code,200)

    def test_mqtt_wrong_or_stale_response(self):
        import json
        import mqtt_service
        d=mqtt_service.Device(1)
        message=json.loads(d.packet(True))
        for kind in ("bench", "sim"):
            self.assertFalse(d.accept(json.dumps({**message, "kind":kind})))
        reply={**message,"kind":"esp32"}
        for update in ({"room":2},{"device":"other"},{"id":"old"},{"on":"false"},{"op":"ping"}):
            self.assertFalse(d.accept(json.dumps({**reply,**update})))
        self.assertFalse(d.accept(json.dumps(reply),True))
        self.assertTrue(d.accept(json.dumps(reply)))
        self.assertFalse(d.accept(json.dumps(reply)))
        self.assertTrue(d.reported and d.ack)
        d.packet(False)
        d.due=0
        self.assertFalse(d.accept(json.dumps({**d.pending,"kind":"bench"})))
