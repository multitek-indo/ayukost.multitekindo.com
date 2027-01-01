"""One lab coordinator. The existing MQTT Channel remains the only publisher."""
import asyncio
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm

import mqtt_service as mqtt
import storage
from ota_releases import canonical, open_release, private_root, public_key, version
from ota_repository import JobRepository, public

logger = logging.getLogger("uvicorn.error")


def configured(bridge, https):
    pilot = os.getenv("AYUKOST_OTA_PRODUCTION_PILOT") == "1"
    lab = os.getenv("AYUKOST_OTA_LAB") == "1"
    if pilot == lab:
        return None
    try:
        broker = mqtt.broker_host("mqttweb.multitekindo.com" if pilot else os.environ["AYUKOST_OTA_LAB_BROKER"], 443, True)
        if (not https or (pilot and storage.ROOT.resolve() != Path("/var/lib/ayukost"))
                or (not pilot and (storage.ROOT.resolve().is_relative_to("/var/lib/ayukost")
                or broker == "mqttweb.multitekindo.com"))):
            raise ValueError("LAB only")
        boards = {}
        for pair in os.environ["AYUKOST_OTA_PILOT_BOARDS" if pilot else "AYUKOST_OTA_LAB_BOARDS"].split(","):
            room, board = pair.split("=")
            n = int(room)
            if (not 1 <= n <= 60 or n in boards or board in boards.values()
                    or not re.fullmatch("[0-9a-f]{12}", board)):
                raise ValueError("invalid board list")
            boards[n] = board
        if pilot and len(boards) != 1:
            raise ValueError("Exactly one pilot board required")
        root = private_root(storage.ROOT / ("firmware-repository" if pilot else "ota-lab"))
        pem = (root / "public.pem").read_bytes()
        coordinator = Coordinator(bridge, root, pem, boards, broker, not pilot and os.getenv("AYUKOST_OTA_LAB_ACTIVATION") == "1")
        coordinator.production_pilot = pilot
        return coordinator
    except (KeyError, OSError, ValueError, UnsupportedAlgorithm, sqlite3.Error):
        logger.error("Konfigurasi OTA LAB ditolak. OTA dinonaktifkan.")
        return None


def binding(unit):
    return storage.digest(repr((unit["key"], unit["host"], unit["port"], unit["control_version"],
                                unit["bound_board"], unit["stored_automatic"], unit["version"])))


def metadata_hash(m):
    return storage.digest(canonical(m).decode("ascii"))


class Coordinator:
    def __init__(self, bridge, root, pem, boards, broker, allow_activation=False):
        public_key(pem)
        self.bridge, self.pem, self.boards, self.broker = bridge, pem, boards, broker
        self.activation = allow_activation
        self.production_pilot = False
        self.releases = private_root(root / "releases")
        self.repo = JobRepository(root / "jobs.sqlite3")
        self.repo.initialize()
        self.repo.expire(restart=True)
        self.outbox = {}
        self.lock = threading.RLock()
        self.active = set()
        self.blocked = set()
        self._sync()

    def _sync(self):
        rows = self.repo.jobs(active=True)
        self.active = {r["room"] for r in rows}
        with self.bridge.override_lock:
            self.blocked = {r["room"] for r in rows if r["state"] in ("activating", "verifying")
                            or r["state"] == "unknown" and r["previous"] in ("activating", "verifying")}
        return rows

    def device(self, unit):
        return self.bridge.device(unit)

    def reason(self, unit, d):
        room = unit["room"]
        if room not in self.boards:
            return "Belum terdaftar di LAB"
        if mqtt.MONITOR_ONLY or self.bridge.audit.paused:
            return "Pengunci server atau audit aktif"
        if (unit["host"] != self.broker or not unit["tls"] or not unit["saved"]
                or unit["sample"] or not unit["key"]):
            return "Profil broker LAB tidak sesuai atau data contoh"
        if not d or not d.live() or not d.session or d.kind != "esp32":
            return "Menunggu ESP32 fisik online"
        if d.board != self.boards[room] or unit["bound_board"] not in ("", d.board):
            return "Identitas papan berbeda"
        if d.warning or d.fault or d.wifi_unsaved:
            return "Periksa kesehatan perangkat"
        cap = d.ota
        if (not cap or type(cap.get("protocol")) is not int or cap.get("protocol") != 1 or cap.get("ready") is not True
                or type(cap.get("slot")) is not int or cap["slot"] < 288
                or type(cap.get("pin")) is not int or cap["pin"] not in (-1, 32, 33)):
            return "Periksa commissioning, slot A/B dan rollback"
        return ""

    def readiness(self, unit):
        d = self.device(unit)
        reason = self.reason(unit, d)
        return dict(room=unit["room"], board=d.board if d and d.live() else "",
                    version=d.firmware if d and d.live() else "", reason=reason,
                    slot=d.ota.get("slot", 0) if not reason else 0,
                    activation=bool(not reason and self.activation and d.ota.get("activation") is True
                                    and d.reported is False and d.contact is not True and not unit["target"]),
                    manual=unit["room"] in self.bridge.overrides,
                    revision=mqtt.control_revision(unit, self.bridge.status(unit)))

    def _validate(self, unit, row=None, *, activate=False):
        d = self.device(unit)
        reason = self.reason(unit, d)
        if reason:
            raise ValueError(reason)
        if row and (d.board != row["board"] or binding(unit) != row["binding"]
                    or d.session != row["session"] or d.firmware != row["source_version"]):
            raise ValueError("Konteks atau sesi berubah.")
        if activate and (not self.activation or d.ota.get("activation") is not True
                         or d.ota.get("state") != "ready" or d.ota.get("job") != row["id"]
                         or d.ota.get("release") != row["release_id"]
                         or unit["room"] in self.bridge.overrides or d.pending.get("op") == "set"
                         or d.reported is not False or d.contact is True or unit["target"]):
            raise ValueError("Aktivasi terkunci. Periksa izin LAB, override, target dan relay OFF.")
        return d

    def _verified(self, release, row=None):
        m, sig, image = open_release(self.releases, release, self.pem)
        image.close()
        if row and metadata_hash(m) != row["manifest_hash"]:
            raise ValueError("Rilis berubah.")
        return m, sig

    def start(self, room, release, revision, actor):
        if self.production_pilot:
            raise ValueError("Pilot download locked pending hardware qualification.")
        m, _ = self._verified(release)
        with self.lock:
            u = mqtt.snapshot()[room - 1]
            d = self._validate(u)
            if self.readiness(u)["revision"] != revision:
                raise ValueError("Perangkat berubah. Muat ulang.")
            if (not version(m["minimum_version"]) <= version(d.firmware) < version(m["version"])
                    or m["size"] > d.ota["slot"] or m["contact_pin"] != d.ota["pin"]
                    or d.ota.get("state") not in ("idle", "succeeded", "failed", "cancelled", "rolled_back")):
                raise ValueError("Versi, pin, kapasitas atau status papan tidak sesuai.")
            job = self.repo.create(room, release, d.board, actor, session=d.session,
                                   source_version=d.firmware, binding=binding(u), manifest_hash=metadata_hash(m))
            self._sync()
            return public(self.repo.get(job))

    def action(self, job, revision, action, actor):
        with self.lock:
            row = self.repo.get(job)
            if not row or row["revision"] != revision:
                raise ValueError("Job berubah.")
            room = row["room"]
            unit = mqtt.snapshot()[room - 1]
            if action == "reconcile":
                d = self._validate(unit)
                if row["state"] != "unknown" or row["binding"] != binding(unit) or d.ota_seen <= row["updated_at"]:
                    raise ValueError("Tunggu PING baru dari papan yang sama.")
                result = self._report(row, d, actor)
            else:
                if action == "activate":
                    self._verified(row["release_id"], row)
                if row["state"] != "queued" or action != "cancel":
                    self._validate(unit, row, activate=action == "activate")
                if action == "activate":
                    with self.bridge.override_lock:
                        if room in self.bridge.overrides:
                            raise ValueError("Override manual aktif.")
                        self.blocked.add(room)
                try:
                    result = self.repo.request(job, revision, action, actor, row["session"])
                    self.outbox.pop(room, None)
                finally:
                    self._sync()
            self._sync()
            return public(result)

    def _dispatch(self, row, u, d):
        op = row["outgoing"]
        self._validate(u, row, activate=op == "activate")
        if d.pending or time.monotonic() - d.last_rx > 6:
            return
        args = {}
        if op != "cancel":
            m, sig = self._verified(row["release_id"], row)
            args["ticket"] = secrets.token_hex(24)
            if op == "download":
                args.update(manifest=canonical(m).decode("ascii"), sig=sig.hex())
        sent = self.repo.issue(row["id"], row["revision"], args.get("ticket", ""))
        ts = int(time.time() * 1000)
        packet = dict(op="ota", action=op, id=secrets.token_hex(12), room=u["room"], device=u["device"],
                      board=sent["board"], session=sent["session"], job=sent["id"], release=sent["release_id"],
                      seq=sent["sequence"], rev=sent["command_rev"], ts=ts, expires=ts + 12000, **args)
        raw = json.dumps(packet, separators=(",", ":"))
        if len(raw) > 1024:
            raise ValueError("OTA packet too large")
        self.outbox[u["room"]] = (sent, raw, time.monotonic() + 8, packet["expires"], op)

    def take(self, unit, d):
        # Never stall the relay loop on disk, TLS, or an API transaction.
        if not self.lock.acquire(blocking=False):
            return None
        try:
            entry = self.outbox.pop(unit["room"], None)
            if not entry:
                return None
            row, raw, stop, expires, op = entry
            if time.monotonic() >= stop or time.time() * 1000 >= expires or d.pending:
                return None
            if self._validate(unit, row, activate=op == "activate") is not d:
                return None
            return raw
        except ValueError:
            return None
        finally:
            self.lock.release()

    def _report(self, row, d, actor=None):
        return self.repo.report(row["id"], row["revision"], d.ota, board=d.board, session=d.session,
                                firmware=d.firmware, reconcile_by=actor)

    def poll(self):
        with self.lock:
            rows = self._sync()
            for room, (sent, _, _, _, op) in list(self.outbox.items()):
                if not any(r["id"] == sent["id"] and r["revision"] == sent["revision"]
                           and r["state"] != "unknown" for r in rows) or (
                        op != "cancel" and self.repo.policy(sent["release_id"]) == "halted"):
                    self.outbox.pop(room, None)
            if not rows:
                return
            if any(r["state"] != "unknown" and r["deadline"] <= time.time() for r in rows):
                self.repo.expire()
                rows = self._sync()
            units = mqtt.snapshot()
            for row in rows:
                u = units[row["room"] - 1]
                d = self.device(u)
                if not d or self.reason(u, d) or row["binding"] != binding(u) or row["state"] == "unknown":
                    continue
                try:
                    if row["outgoing"]:
                        self._dispatch(row, u, d)
                    elif (d.ota.get("job") == row["id"] and d.ota.get("seq") == row["sequence"]
                          and (d.ota.get("state") != row["state"]
                               or d.ota.get("progress") != row["progress"])):
                        self._report(row, d)
                except (ValueError, InvalidSignature, OSError):
                    # No inferred ACK. Stale or invalid reports leave the deadline intact.
                    continue
            self._sync()

    async def run(self):
        while True:
            try:
                await asyncio.to_thread(self.poll)
            except Exception:
                logger.exception("Pemeriksaan OTA LAB gagal")
            await asyncio.sleep(1)
