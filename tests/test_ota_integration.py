import asyncio
import base64
import hashlib
import io
import json
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

import mqtt_service as mqtt
from ota_releases import canonical, catalog, open_release, publish_release, validate_manifest
from ota_repository import JobRepository
from ota_service import Coordinator
from test_ayukost import APIBase


def fixture():
    binary = bytearray(4096)
    binary[:2] = b"\xe9\x04"
    binary[32:36] = bytes.fromhex("3254cdab")
    binary.extend(b"AYUKOST-OTA-LAB-1/1.0.5/-1/universal\0")
    manifest = dict(schema=1, config_schema=1, product="AyuKost", version="1.0.5", release_id="ayukost-1.0.5",
                    hardware="esp32-classic", partition_schema="ota-ab-v1", minimum_version="1.0.4", contact_pin=-1,
                    size=len(binary), sha256=hashlib.sha256(binary).hexdigest())
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    return key, pem, manifest, bytes(binary)


def sign(key, raw):
    return key.sign(raw, ec.ECDSA(hashes.SHA256()))


class Releases(unittest.TestCase):
    def setUp(self):
        self.key, self.pem, self.m, self.image = fixture()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.raw = canonical(self.m)
        self.sig = sign(self.key, self.raw)

    def publish(self, image=None):
        return publish_release(self.root, io.BytesIO(image or self.image), self.raw, self.sig, self.pem)

    def test_signature_wrong_key_and_curve(self):
        with self.assertRaises(InvalidSignature):
            validate_manifest(self.raw, self.sig, fixture()[1])
        other = ec.generate_private_key(ec.SECP384R1()).public_key()
        with self.assertRaises(ValueError):
            validate_manifest(self.raw, self.sig, other.public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))

    def test_reject_noncanonical_duplicate_types_and_platform(self):
        for raw in [self.raw + b"\n", b'{"schema":1,' + self.raw[1:]] + [
                canonical({**self.m, k: v}) for k, v in (
                    ("schema", True), ("size", -2), ("minimum_version", "1.0.6"), ("contact_pin", 25),
                    ("hardware", "esp32-s3"), ("release_id", "../x"), ("version", "1.00.5"))]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                validate_manifest(raw, sign(self.key, raw), self.pem)

    def test_atomic_size_hash_and_permissions(self):
        for data in (self.image[:-1], self.image + b"!", b"X" + self.image[1:]):
            with self.assertRaises(ValueError):
                self.publish(data)
            self.assertFalse(list(self.root.iterdir()))
        self.publish()
        with self.assertRaises(FileExistsError):
            self.publish()
        path = self.root / self.m["release_id"]
        self.assertEqual(path.stat().st_mode & 0o777, 0o700)
        self.assertTrue(all(p.stat().st_mode & 0o777 == 0o600 for p in path.iterdir()))
        self.assertEqual(list(catalog(self.root, self.pem)), [self.m])

    def test_same_length_corruption_and_symlinks(self):
        self.publish()
        root = self.root / self.m["release_id"]
        path = root / "firmware.bin"
        path.write_bytes(self.image[:60] + b"!" + self.image[61:])
        with self.assertLogs("uvicorn.error", "WARNING"):
            self.assertEqual(list(catalog(self.root, self.pem)), [])
        path.write_bytes(self.image)
        for name in ("firmware.bin", "manifest.json", "manifest.sig"):
            path = root / name
            backup = self.root / "original"
            path.rename(backup)
            path.symlink_to(backup)
            with self.assertRaises(OSError):
                open_release(self.root, root.name, self.pem)
            path.unlink()
            backup.rename(path)

    def test_signed_but_not_universal(self):
        image = self.image[:-2] + b"xx"
        self.raw = canonical({**self.m, "sha256": hashlib.sha256(image).hexdigest()})
        self.sig = sign(self.key, self.raw)
        with self.assertRaises(ValueError):
            self.publish(image)


class Transactions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = JobRepository(Path(tmp.name) / "lab.sqlite3")
        self.repo.initialize()

    def create(self, room):
        try:
            return self.repo.create(room, "ayukost-1.0.5", f"{room:012x}", "admin",
                                    session="a"*16, source_version="1.0.4", binding="c"*64, manifest_hash="1"*64)
        except (ValueError, sqlite3.IntegrityError):
            return None

    def report(self, row, state, **changes):
        data = dict(job=row["id"], release=row["release_id"], seq=row["sequence"],
                    rev=row["command_rev"], state=state, progress=100)
        return self.repo.report(row["id"], row["revision"], {**data, **changes}, board=row["board"],
                                session="b"*16 if state in ("succeeded", "rolled_back") else row["session"],
                                firmware="1.0.5" if state == "succeeded" else "1.0.4")

    def activating(self):
        job = self.create(1)
        row = self.repo.issue(job, 0, "ticket")
        self.repo.image_job(job, "ticket", claim=True)
        row = self.report(row, "ready")
        row = self.repo.request(job, row["revision"], "activate", "admin", row["session"])
        sent = self.repo.issue(job, row["revision"], "permit")
        self.repo.activation_permit(job, "permit")
        return sent

    def test_concurrent_canary_then_global_limit(self):
        with ThreadPoolExecutor(8) as pool:
            jobs = list(filter(None, pool.map(self.create, range(1, 10))))
            self.assertEqual(len(jobs), 1)
            self.repo.request(jobs[0], 0, "cancel", "admin", "a"*16)
            row = self.activating()
            row = self.report(row, "succeeded")
            self.assertEqual(row["state"], "succeeded")
            self.assertEqual(len(list(filter(None, pool.map(self.create, range(2, 16))))), 3)
            self.assertIsNone(self.create(3))
            self.assertEqual(len(self.repo.jobs(True)), 3)
            self.assertEqual(len(self.repo.history(row["id"])), row["revision"] + 1)

    def test_stale_duplicate_and_wrong_ack(self):
        row = self.repo.issue(self.create(1), 0, "test")
        for wrong in (dict(seq=0), dict(seq=True), dict(rev=5), dict(job="x"), dict(release="other")):
            with self.assertRaises(ValueError):
                self.report(row, "ready", **wrong)
        with self.assertRaises(ValueError):
            self.repo.issue(row["id"], 0, "again")
        self.repo.image_job(row["id"], "test", claim=True)
        self.report(row, "ready")
        with self.assertRaises(ValueError):
            self.report(row, "ready")

    def test_expiry_and_restart_never_reissue(self):
        row = self.activating()
        self.repo.expire(restart=True)
        self.assertEqual(self.repo.get(row["id"])["state"], "unknown")
        self.assertIsNone(self.create(2))
        with self.assertRaises(ValueError):
            self.repo.issue(row["id"], row["revision"]+1, "")

    def test_command_expiry(self):
        row = self.repo.issue(self.create(1), 0, "ticket")
        with patch("ota_repository.now", return_value=row["deadline"]):
            self.repo.expire()
            self.assertEqual(self.repo.get(row["id"])["state"], "unknown")
            with self.assertRaises(ValueError):
                self.repo.image_job(row["id"], "ticket")

    def test_rollback_halts_release(self):
        row = self.report(self.activating(), "rolled_back")
        self.assertEqual(row["state"], "rolled_back")
        self.assertIsNone(self.create(2))


class OTALab(APIBase):
    def setUp(self):
        super().setUp()
        key, self.pem, self.m, self.image = fixture()
        raw = canonical(self.m)
        self.headers = {"Content-Type": "application/octet-stream", "X-OTA-Manifest": base64.b64encode(raw).decode(),
                        "X-OTA-Signature": base64.b64encode(sign(key, raw)).decode()}
        disabled = self.http.get("/api/ota")
        self.assertEqual(disabled.status_code, 200)
        inventory = disabled.json()
        self.assertIs(inventory["enabled"], False)
        self.assertIs(inventory["activation"], False)
        self.assertEqual(inventory["releases"], [])
        self.assertEqual(inventory["jobs"], [])
        self.assertEqual(sorted(d["room"] for d in inventory["devices"]), list(range(1, 61)))
        self.bridge = self.http.app.state.bridge
        self.unit = dict(mqtt.snapshot()[0], key=(0, 1), host="lab.example", port=443, tls=True, saved=True)
        snapshot = patch.object(mqtt, "snapshot", return_value=[self.unit])
        snapshot.start()
        self.addCleanup(snapshot.stop)
        self.d = mqtt.Device(1, connected=True)
        self.board = "aabbccddeeff"
        self.session = "f"*16
        self.channel = object.__new__(mqtt.Channel)
        self.channel.bridge, self.channel.units, self.channel.devices = self.bridge, {1:self.unit}, {1:self.d}
        self.channel.error = ""
        self.channel.task = SimpleNamespace(done=lambda: False)
        # No network channel is created by the live bridge.
        self.bridge.channels[self.unit["key"]] = self.channel
        self.addCleanup(self.bridge.channels.clear)
        self.ota = Coordinator(self.bridge, self.root, self.pem, {1:self.board}, "lab.example", True)
        self.bridge.ota = self.ota
        self.ping("idle")

    def ping(self, state, command=None, firmware="1.0.4"):
        d = self.d
        ping = json.loads(d.packet())
        cap = dict(protocol=1, activation=True, ready=True, slot=1966080, pin=-1, state=state, progress=100 if state=="ready" else 0)
        if command:
            cap.update({k: command[k] for k in ("seq","rev","release","job")})
        msg = dict(room=1, device=mqtt.device_id(1), op="ping", id=ping["id"], kind="esp32", on=False,
                   board=self.board, session=self.session, fw=firmware, ota=cap)
        self.assertFalse(d.accept(json.dumps(msg), retained=True))
        self.assertTrue(d.accept(json.dumps(msg)))
        self.assertFalse(d.accept(json.dumps(msg)))
        self.ota.poll()

    def start(self):
        res = self.http.put("/api/ota/releases", headers=self.headers, content=self.image)
        self.assertEqual(res.status_code, 200, res.text)
        view = self.http.get("/api/ota").json()
        self.assertNotIn(self.session, json.dumps(view))
        self.payload = dict(room=1, release_id=self.m["release_id"], revision=view["devices"][0]["revision"])
        res = self.http.post("/api/ota/jobs", json=self.payload)
        self.assertEqual(res.status_code, 200, res.text)
        self.url = "/api/ota/jobs/" + res.json()["id"]

    def action(self, op):
        rev = self.http.get(self.url).json()["revision"]
        return self.http.post(self.url + "/" + op, json=dict(confirm_room=1, revision=rev))

    def send(self):
        self.ota.poll()
        client = SimpleNamespace(publish=AsyncMock())
        asyncio.run(self.channel.send_one(client, 1))
        client.publish.assert_awaited_once()
        args = client.publish.call_args
        self.assertEqual(args.kwargs, {"qos":1, "retain":False})
        self.assertEqual(args.args[0], self.unit["cmd"])
        raw = args.args[1]
        self.assertLessEqual(len(raw), 1024)
        self.assertFalse(self.d.pending)
        self.assertIsNone(self.ota.take(self.unit, self.d))
        return json.loads(raw)

    def fetch(self, cmd):
        response = self.http.get("/api/ota/image/" + cmd["job"],
                                 headers={"Authorization":"Bearer " + cmd["ticket"]})
        self.assertEqual(response.content, self.image)
        return cmd

    def test_actor_rbac_and_csrf(self):
        self.assertEqual(self.http.post("/api/ota/jobs", headers={"Origin":"https://evil.example"}, json={}).status_code, 403)
        self.http.post("/api/users", json=dict(username="staff", password=self.password))
        self.login("staff", self.password)
        self.assertEqual(self.http.get("/api/ota").status_code, 403)
        self.assertEqual(self.http.put("/api/ota/releases", headers=self.headers, content=self.image).status_code, 403)
        self.http.post("/api/logout", json={})
        self.assertEqual(self.http.get("/api/ota").status_code, 401)

    def test_download_approval_reboot_and_history(self):
        self.start()
        self.assertEqual(self.action("activate").status_code, 409)
        cmd = self.send()
        self.assertEqual(cmd["action"], "download")
        self.assertEqual(validate_manifest(cmd["manifest"].encode(), bytes.fromhex(cmd["sig"]), self.pem), self.m)
        path = "/api/ota/image/" + cmd["job"]
        self.assertEqual(self.http.get(path).status_code, 403)
        auth = {"Authorization": "Bearer " + cmd["ticket"]}
        self.assertEqual(self.http.get(path, headers=auth).content, self.image)
        self.assertEqual(self.http.get(path, headers=auth).status_code, 409)
        self.ping("downloading", cmd)
        self.ping("ready", cmd)
        self.assertNotEqual(self.http.get(path, headers=auth).status_code, 200)
        self.bridge.overrides[1] = object()
        self.assertEqual(self.action("activate").status_code, 409)
        self.bridge.overrides.clear()
        self.d.reported = True
        self.assertEqual(self.action("activate").status_code, 409)
        self.d.reported = False
        self.assertEqual(self.action("activate").status_code, 200)
        self.assertIn(1, self.ota.blocked)
        activate = self.send()
        self.assertEqual(activate["action"], "activate")
        permit = "/api/ota/permit/" + activate["job"]
        ticket = {"Authorization":"Bearer " + activate["ticket"]}
        self.assertEqual(self.http.get(permit).status_code, 403)
        self.assertEqual(self.http.get(permit, headers=auth).status_code, 409)
        self.assertEqual(self.http.get(permit, headers=ticket).text,
                         "|".join(str(activate[k]) for k in ("job","release","board","session","seq","rev")))
        self.assertEqual(self.http.get(permit, headers=ticket).status_code, 409)
        self.ping("succeeded", activate, "1.0.5")
        self.assertEqual(self.http.get(self.url).json()["state"], "activating")
        self.session = "2"*16
        self.ping("succeeded", activate, "1.0.5")
        detail = self.http.get(self.url)
        self.assertEqual(detail.json()["state"], "succeeded")
        self.assertNotIn(cmd["ticket"], detail.text)
        self.assertNotIn(1, self.ota.blocked)

    def test_cannot_claim_success_without_https_permit(self):
        self.start()
        self.ping("ready", self.fetch(self.send()))
        self.assertEqual(self.action("activate").status_code, 200)
        activation = self.send()
        self.session = "2"*16
        self.ping("succeeded", activation, "1.0.5")
        self.assertEqual(self.http.get(self.url).json()["state"], "activating")

    def test_cancel_needs_device_ack(self):
        self.start()
        cmd = self.fetch(self.send())
        self.ping("ready", cmd)
        self.assertEqual(self.action("cancel").json()["state"], "cancelling")
        cancel = self.send()
        self.assertEqual(cancel["action"], "cancel")
        self.ping("cancelled", cancel)
        self.assertEqual(self.http.get(self.url).json()["state"], "cancelled")

    def test_expiry_only_manual_reconciliation(self):
        self.start()
        cmd = self.fetch(self.send())
        self.ota.repo.expire(restart=True)
        self.ping("ready", cmd)
        self.assertEqual(self.http.get(self.url).json()["state"], "unknown")
        self.assertEqual(self.action("reconcile").json()["state"], "ready")

    def test_no_publish_on_session_change_or_server_lock(self):
        self.start()
        self.ota.poll()
        with patch.object(mqtt, "MONITOR_ONLY", True):
            self.assertIsNone(self.ota.take(self.unit, self.d))

    def test_no_dispatch_after_device_reconnect(self):
        self.start()
        self.ota.poll()
        self.assertIn(1, self.ota.outbox)
        self.d.session = "a"*16
        self.assertIsNone(self.ota.take(self.unit, self.d))

    def test_no_ready_without_download(self):
        self.start()
        cmd = self.send()
        self.ping("ready", cmd)
        self.assertEqual(self.http.get(self.url).json()["state"], "precheck")

    def test_single_use_permit_expires_before_job_deadline(self):
        self.start()
        self.ping("ready", self.fetch(self.send()))
        self.assertEqual(self.action("activate").status_code, 200)
        cmd = self.send()
        issued = self.ota.repo.get(cmd["job"])["updated_at"]
        with patch("ota_repository.now", return_value=issued + 12), self.assertRaises(ValueError):
            self.ota.repo.activation_permit(cmd["job"], cmd["ticket"])

    def test_no_activation_for_download_only_build(self):
        self.start()
        self.ping("ready", self.fetch(self.send()))
        self.d.ota["activation"] = False
        self.assertEqual(self.action("activate").status_code, 409)
        self.assertNotIn(1, self.ota.blocked)

    def test_wrong_pin_or_capacity_rejected(self):
        self.start()
        self.assertEqual(self.action("cancel").status_code, 200)
        for changed in ({"pin":32}, {"pin":-1,"slot":512}):
            self.d.ota.update(changed)
            self.assertEqual(self.http.post("/api/ota/jobs", json=self.payload).status_code, 409)
