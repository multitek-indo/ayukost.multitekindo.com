"""Single-process MQTT bridge. Live state is volatile. First board contact is recorded."""
import asyncio
import json
import logging
import os
import re
import secrets
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field, replace
from aiomqtt.exceptions import MqttError

from billing import details, today
from manual_control import active as manual_active
from storage import cipher, db, digest

logger = logging.getLogger("uvicorn.error")
INTERVAL = 30
TIMEOUT = 12
MISSES_FOR_ALARM = 2
PUBLISH_TIMEOUT = "Publikasi belum terkonfirmasi. Menunggu ping baru."

MQTT_WSS_PORT = 443
MQTT_WS_PATH = "/mqtt"
MONITOR_ONLY = os.environ.get("AYUKOST_MONITOR_ONLY") == "1"


def broker_host(value, port, tls):
    """Persist a hostname only. Never guess a new destination for a saved secret."""
    value = value.strip(" ")
    if value[:6].lower() == "wss://":
        match = re.fullmatch(r"[Ww][Ss][Ss]://([a-zA-Z0-9.-]+)(?::443)?(?:/mqtt|/)?", value)
        if not match or port != 443 or not tls:
            raise ValueError("WSS memerlukan TLS, port 443 dan jalur /mqtt. Contoh wss://broker.example:443/mqtt")
        value = match[1]
    if len(value) > 253 or not all(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
            for label in value.split(".")):
        raise ValueError("Isi nama host atau IPv4 tanpa port, atau URL wss://broker.example:443/mqtt. Gunakan kolom terpisah untuk akun.")
    return value.lower()


def connection_error(exc):
    """Map library exceptions to safe, actionable messages without raw connection data."""
    from aiomqtt.exceptions import MqttConnectError
    from cryptography.fernet import InvalidToken
    from paho.mqtt.client import WebsocketConnectionError

    if isinstance(exc, MqttConnectError):
        code = getattr(exc.rc, "value", exc.rc)
        if code in (4, 5, 134, 135):
            return "Login MQTT ditolak. Periksa akun dan izin koneksi di broker."
        return "Broker menolak koneksi MQTT. Periksa protokol dan konfigurasi listener."
    if isinstance(exc, InvalidToken):
        return "Kredensial tidak dapat dibuka. Periksa kunci pada VPS."
    if isinstance(exc, PermissionError):
        return "Izin berlangganan ditolak. Periksa ACL topik state."
    for cause in (exc, exc.__cause__, exc.__context__):
        if isinstance(cause, socket.gaierror):
            return "Nama host broker tidak dapat diresolusi. Periksa DNS."
        if isinstance(cause, ssl.SSLCertVerificationError):
            return "Sertifikat TLS tidak valid. Periksa hostname, CA dan jam VPS."
        if isinstance(cause, ssl.SSLError):
            return "Negosiasi TLS gagal. Periksa port dan sertifikat broker."
        if isinstance(cause, WebsocketConnectionError):
            return "Handshake WSS gagal. Periksa rute /mqtt dan proxy WebSocket."
        if isinstance(cause, ConnectionRefusedError):
            return "Koneksi ditolak. Periksa port dan listener broker."
        if isinstance(cause, TimeoutError):
            return "Broker tidak merespons dalam batas waktu."
    return "Koneksi MQTT terputus. Periksa jaringan dan pengaturan broker."


def mqtt_connection_options(unit):
    if unit["tls"] and int(unit["port"]) == MQTT_WSS_PORT:
        return {
            "transport": "websockets",
            "websocket_path": MQTT_WS_PATH,
        }
    return {"transport": "tcp"}


def write_events(rows):
    # First board contact is queued once per room alongside audit events.
    # No heartbeat writes, output restoration, binding or control changes.
    markers = [(at, n) for at, action, n in rows if action is None]
    events = [row for row in rows if row[1] is not None]
    with db(True) as con:
        if markers:
            con.executemany("UPDATE devices SET first_reply_at=? WHERE room=? AND first_reply_at=0", markers)
        if events:
            con.executemany("INSERT INTO events(at,actor,action,room) VALUES(?, 'MQTT',?,?)", events)


class AuditQueue:
    """One bounded writer per bridge. Hold new SETs while the sink is unhealthy."""
    def __init__(self):
        self.queue = asyncio.Queue(maxsize=256)
        self.failed = False
        self.inflight = 0

    @property
    def paused(self):
        return self.failed or self.queue.qsize() >= 192

    async def append(self, room, action):
        # At capacity apply backpressure. Do not silently drop events.
        await self.queue.put((int(time.time()), action, room))

    async def first_reply(self, room, at):
        await self.queue.put((at, None, room))

    async def run(self):
        while True:
            batch = [await self.queue.get()]
            while not self.queue.empty() and len(batch) < 64:
                batch.append(self.queue.get_nowait())
            self.inflight = len(batch)
            delay = 1
            while True:
                try:
                    await asyncio.to_thread(write_events, batch)
                    break
                except Exception:
                    self.failed = True
                    logger.exception("Pencatatan MQTT tertunda, SET otomatis ditahan")
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 30)
            self.failed = False
            self.inflight = 0
            for _ in batch:
                self.queue.task_done()


def device_id(room):
    return f"ayukost-esp-{room:02d}"


def topic(room, suffix):
    return f"ayukost/v1/{room:02d}/{suffix}"


def read_config(con):
    main = dict(con.execute("SELECT * FROM broker").fetchone())
    units = []
    day = today()
    for r in con.execute("""SELECT d.*,r.sample,r.start,r.paid,r.grace,r.version
                             FROM devices d JOIN rooms r ON r.id=d.room ORDER BY d.room"""):
        row = dict(r)
        profile = row if r["host"] else main
        enabled = bool(r["host"] or (main["host"] and main["active"]))
        key = (r["room"] if r["host"] else 0, profile["revision"]) if enabled else None
        units.append(dict(room=r["room"], key=key, host=profile["host"], port=profile["port"],
                          username=profile["username"], tls=bool(profile["tls"]),
                          saved=bool(profile["secret"]), custom=bool(r["host"]),
                          control_version=r["control_version"], bound_board=r["bound_board"],
                          first_reply_at=r["first_reply_at"],
                          stored_automatic=bool(r["automatic"]),
                          sample=bool(r["sample"]), automatic=bool(r["automatic"]) and not MONITOR_ONLY,
                          target=details(row, day)["on"], version=r["version"],
                          device=device_id(r["room"]), cmd=topic(r["room"], "cmd"),
                          state=topic(r["room"], "state"), secret=profile["secret"]))
    return main, units


def snapshot():
    with db() as con:
        return read_config(con)[1]


def control_key(u):
    return (u["room"], u["key"], u["control_version"], u["bound_board"],
            u["version"], u["target"], u["automatic"], u["sample"])


def control_revision(u, status):
    # Dialog must describe the same profile, lease, board and live session.
    return digest(repr((control_key(u), status.get("connection"), status.get("board"),
                        status.get("reported"), status.get("kind"))))


def expected_reply(unit, device):
    # Simulator history lasts only for this channel. Never hide a stored AUTO
    # assignment while waiting for a board's first post-upgrade reply.
    return bool((device and (device.seen or device.first_reply_at))
                or unit.get("first_reply_at") or unit.get("stored_automatic")
                or unit.get("automatic") or unit.get("bound_board"))


@dataclass
class Device:
    room: int
    pending: dict = field(default_factory=dict)
    seen: int = 0
    last_rx: float = 0
    due: float = 0
    reported: bool | None = None
    kind: str = ""
    warning: str = ""
    retry: float = 0
    ack: int = 0
    connected: bool = False
    queued_probe: str = ""
    pending_probe: str = ""
    completed_probe: str = ""
    probe_ok: bool = False
    probe_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    connection: str = field(default_factory=lambda: secrets.token_hex(12))
    session: str = ""
    board: str = ""
    contact: bool | None = None
    fault: str = ""
    firmware: str = ""
    ota: dict = field(default_factory=dict)
    ota_seen: float = 0
    wifi_unsaved: bool = False
    ping_key: tuple | None = None
    confirmed: tuple | None = None
    timeouts: int = 0
    initial_timeouts: int = 0
    missed_pings: int = 0
    first_reply_at: int = 0
    publish_failed: bool = False

    def invalidate(self):
        self.finish_probe(False)
        self.pending = {}
        self.last_rx = 0
        self.ota = {}
        self.ota_seen = 0
        self.confirmed = None
        self.connection = secrets.token_hex(12)

    def request_probe(self):
        with self.probe_lock:
            if not self.queued_probe:
                self.queued_probe = secrets.token_hex(8)
            return self.queued_probe

    def finish_probe(self, ok):
        if self.pending_probe:
            self.probe_ok = ok
            self.completed_probe = self.pending_probe
            self.pending_probe = ""

    def live(self):
        return self.connected and self.last_rx > 0 and time.monotonic() - self.last_rx < INTERVAL + TIMEOUT

    def packet(self, target=None, *, key=None):
        now = int(time.time() * 1000)
        body = dict(room=self.room, device=device_id(self.room), id=secrets.token_hex(12),
                    op="ping" if target is None else "set", ts=now, expires=now + TIMEOUT * 1000)
        if target is not None:
            body["on"] = target
            if self.session:
                body["session"] = self.session
        else:
            self.ping_key = key
            with self.probe_lock:
                self.pending_probe, self.queued_probe = self.queued_probe, ""
        self.pending = body
        self.due = time.monotonic() + TIMEOUT
        return json.dumps(body, separators=(",", ":"))

    def accept(self, raw, retained=False):
        # Broker PUBACK is not an ESP acknowledgement. Require fresh correlation.
        p = self.pending
        if retained or not p or len(raw) > 1024 or time.monotonic() >= self.due:
            return False
        try:
            msg = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            return False
        if not (isinstance(msg, dict) and msg.get("room") == self.room
                and type(msg.get("room")) is int and msg.get("device") == p["device"]
                and msg.get("id") == p["id"] and msg.get("op") == p["op"]
                and msg.get("kind") in ("esp32", "bench", "sim")
                and type(msg.get("on")) is bool):
            return False
        if p["op"] == "set" and msg["kind"] != "esp32":
            return False
        session, board = msg.get("session", ""), msg.get("board", "")
        fault, fw, contact = msg.get("fault", ""), msg.get("fw", ""), msg.get("contact")
        if not (isinstance(session, str) and re.fullmatch(r"(?:[0-9a-f]{16})?", session)
                and isinstance(board, str) and re.fullmatch(r"(?:[0-9a-f]{12})?", board)
                and isinstance(fw, str) and re.fullmatch(r"[0-9.]{0,20}", fw)
                and isinstance(fault, str) and re.fullmatch(r"[A-Z_]{0,24}", fault)
                and type(msg.get("wifi_unsaved", False)) is bool
                and (contact is None or type(contact) is bool)):
            return False
        if p["op"] == "set" and (session != self.session or board != self.board):
            return False
        if (self.session, self.board, self.kind) != (session, board, msg["kind"]):
            self.connection = secrets.token_hex(12)
            self.ack = 0
        # Only a fresh, non-retained reply to this channel's own PING can report OTA.
        if p["op"] == "ping":
            self.ota = msg["ota"] if msg["kind"] == "esp32" and isinstance(msg.get("ota"), dict) else {}
            self.ota_seen = time.time()
        self.session, self.board = session, board
        self.contact, self.fault, self.firmware = contact, fault, fw
        self.wifi_unsaved = msg.get("wifi_unsaved", False)
        if contact is not None and contact != msg["on"]:
            self.fault = "CONTACT_MISMATCH"
        self.confirmed = self.ping_key if p["op"] == "ping" else None
        self.pending = {}
        self.reported, self.kind = msg["on"], msg["kind"]
        self.seen, self.last_rx = int(time.time()), time.monotonic()
        self.missed_pings = 0
        self.publish_failed = False
        self.due = self.last_rx + INTERVAL
        self.warning = f"Gangguan ESP32 · {self.fault}" if self.fault else ""
        self.finish_probe(True)
        if p["op"] == "set":
            if self.fault:
                self.retry = self.due
            elif self.reported != p["on"]:
                self.warning = "Laporan perangkat berbeda dari target"
                self.retry = self.due
            else:
                self.ack = self.seen
                # Collect contact feedback after settling, independently of SET.
                self.due = self.last_rx + 2
        return True


def still_current(unit):
    with db() as con:
        current = read_config(con)[1][unit["room"] - 1]
    return current["automatic"] and not current["sample"] and control_key(current) == control_key(unit)


class Channel:
    """One connection per profile, including the rooms inheriting the main profile."""
    def __init__(self, units, bridge):
        self.bridge = bridge
        self.units = units
        self.devices = {n: Device(n) for n in units}
        self.error = ""
        self.slots = asyncio.Semaphore(8)
        self.task = asyncio.create_task(self.run())

    async def run(self):
        delay = 2
        while True:
            try:
                import aiomqtt
                unit = next(iter(self.units.values()))
                password = cipher().decrypt(unit["secret"]).decode() if unit["secret"] else None
                client = aiomqtt.Client(
                    unit["host"], unit["port"], username=unit["username"] or None, password=password,
                    identifier="ayu-hub-" + secrets.token_hex(6), timeout=8, keepalive=45,
                    tls_context=self.bridge.tls if unit["tls"] else None,
                    max_queued_incoming_messages=256,
                    max_queued_outgoing_messages=64,
                    **mqtt_connection_options(unit))
                logger.info(
                    "MQTT connecting profile=%d host=%s port=%s transport=%s",
                    unit["key"][0], unit["host"], unit["port"],
                    mqtt_connection_options(unit)["transport"]
                )
                async with client:
                    codes = await client.subscribe([(u["state"], 1) for u in self.units.values()])
                    if not codes or len(codes) != len(self.devices):
                        raise ConnectionError("Incomplete SUBACK")
                    allowed = [getattr(code, "value", code) in (0, 1) for code in codes]
                    if not any(allowed):
                        raise PermissionError("subscribe")
                    logger.info(
                        "MQTT connected profile=%d rooms=%d",
                        unit["key"][0], len(self.units)
                    )
                    self.error = ""
                    delay = 2
                    for d, granted in zip(self.devices.values(), allowed):
                        d.connected = granted
                        d.warning = "" if granted else "ACL menolak langganan topik state kamar ini."
                        d.due = 0
                        d.invalidate()
                    denied = [n for n, d in self.devices.items() if not d.connected]
                    retry_acl = asyncio.create_task(self.retry_subscriptions(client, denied)) if denied else None
                    receiver = asyncio.create_task(self.receive(client))
                    try:
                        while not receiver.done():
                            if retry_acl and retry_acl.done():
                                await retry_acl
                                retry_acl = None
                            results = await asyncio.gather(
                                *(self.send(client, n) for n in self.devices),
                                return_exceptions=True
                            )
                            for result in results:
                                if isinstance(result, BaseException):
                                    raise result
                            await asyncio.sleep(0.5)
                        await receiver
                        raise ConnectionError
                    finally:
                        receiver.cancel()
                        if retry_acl:
                            retry_acl.cancel()
                            await asyncio.gather(retry_acl, return_exceptions=True)
                        await asyncio.gather(receiver, return_exceptions=True)
            except Exception as exc:
                # Do not expose broker messages, credentials, or raw network exceptions.
                self.error = connection_error(exc)
                logger.warning("MQTT profil %d terputus (%s), ulang %d s",
                               next(iter(self.units.values()))["key"][0], type(exc).__name__, delay)
            finally:
                for d in self.devices.values():
                    d.connected = False
                    d.invalidate()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    async def retry_subscriptions(self, client, denied):
        # Do not interrupt the receive loop or resubscribe healthy peers.
        delay = 10
        while denied:
            await asyncio.sleep(delay + secrets.randbelow(4))
            codes = await client.subscribe([(self.units[n]["state"], 1) for n in denied])
            if not codes or len(codes) != len(denied):
                raise ConnectionError("Incomplete SUBACK")
            for n, code in zip(denied, codes):
                if getattr(code, "value", code) in (0, 1):
                    d = self.devices[n]
                    d.invalidate()
                    d.warning, d.connected, d.due = "", True, 0
            denied = [n for n in denied if not self.devices[n].connected]
            delay = min(delay * 2, 120)

    async def receive(self, client):
        topics = {u["state"]: self.devices[n] for n, u in self.units.items()}
        async for msg in client.messages:
            d = topics.get(str(msg.topic))
            if not d:
                continue
            sent = d.pending.get("op")
            prior = d.fault
            if not d.accept(msg.payload, msg.retain):
                continue
            if (sent == "ping" and d.kind in ("bench", "esp32")
                    and not d.first_reply_at and not self.units[d.room].get("first_reply_at")):
                d.first_reply_at = d.seen
                await self.bridge.audit.first_reply(d.room, d.seen)
            if sent == "set":
                manual = await self.bridge.record_manual_ack(d.room, d.reported)
                outcome = d.warning or ("ACK ON" if d.reported else "ACK OFF")
                if manual:
                    outcome = f"Override manual aktor={manual.actor} lease_sampai={int(manual.expires)} · {outcome}"
                await self.bridge.audit.append(d.room, f"{d.kind} · {outcome}")
            elif prior != d.fault:
                await self.bridge.audit.append(d.room, d.warning or "Gangguan perangkat pulih")

    async def send(self, client, n):
        async with self.slots:
            await self.send_one(client, n)

    async def send_one(self, client, n):
        d, u = self.devices[n], self.units[n]
        if not d.connected:
            return
        now = time.monotonic()
        if d.pending:
            if now < d.due:
                return
            missed = d.pending["op"]
            d.invalidate()
            d.timeouts += 1
            d.due = now + INTERVAL - TIMEOUT
            if missed == "set":
                d.warning = "ACK perintah SET belum diterima. Periksa perangkat."
                await self.bridge.audit.append(n, "Batas waktu ACK terlewati. Periksa perangkat.")
            else:
                d.missed_pings += 1
                if not expected_reply(u, d):
                    d.initial_timeouts += 1
        override = await self.bridge.override_for(u, d)
        automatic = not MONITOR_ONLY and u["automatic"] and not u["sample"] and d.kind == "esp32"
        mismatched_board = u.get("bound_board") and u["bound_board"] != d.board
        key = (control_key(u), override.revision if override else "") if "control_version" in u else None
        target = override.target if override else u["target"]
        manual_send_due = bool(override and not override.sent)
        if (automatic and d.live() and not d.fault and not mismatched_board
                and (d.reported != target or manual_send_due) and now >= d.retry):
            if (not await asyncio.to_thread(still_current, u) or not d.live()
                    or self.units[n] != u
                    or not self.bridge.override_is_current(n, override)):
                return
            if MONITOR_ONLY:
                return
            if self.bridge.audit.paused:
                if now < d.due and not d.queued_probe:
                    return
                payload = d.packet(key=key)
            elif key is None or d.confirmed != key or time.monotonic() - d.last_rx > 5:
                # Reconcile against a fresh PING for this exact decision.
                payload = d.packet(key=key)
            else:
                payload = d.packet(target)
                if override:
                    self.bridge.mark_manual_sent(n, override)
        elif now >= d.due or d.queued_probe:
            payload = d.packet(key=key)
        elif self.bridge.ota and n in self.bridge.ota.active:
            # OTA never consumes the SET/PING acknowledgement slot. Poll state
            # through the existing PING path. Never reissue a lost command.
            payload = self.bridge.ota.take(u, d)
            if payload is None:
                if now - d.last_rx < 3:
                    return
                payload = d.packet(key=key)
            else:
                d.due = now + 1
                try:
                    await client.publish(u["cmd"], payload, qos=1, retain=False)
                except (TimeoutError, MqttError):
                    logger.warning("Publikasi OTA kamar %02d belum pasti", n)
                return
        else:
            return
        pending = d.pending
        try:
            await client.publish(u["cmd"], payload, qos=1, retain=False)
            d.publish_failed = False
        except (TimeoutError, MqttError) as exc:
            # aiomqtt 2.4 wraps a missing PUBACK. Actual transport errors
            # still propagate to run(), which reconnects the entire channel.
            if not isinstance(exc, TimeoutError) and not isinstance(exc.__context__, TimeoutError):
                raise
            if d.pending is pending:
                d.invalidate()
                d.timeouts += 1
                d.publish_failed = True
                d.due = time.monotonic() + 5
                if pending.get("op") == "set":
                    d.warning = "Publikasi SET belum terkonfirmasi. Periksa perangkat."
                    await self.bridge.audit.append(n, d.warning)


class Bridge:
    def __init__(self):
        self.channels = {}
        self.tls = None
        self.audit = AuditQueue()
        self.last_snapshot = 0.0
        self.overrides = {}
        self.ota = None
        self.override_lock = threading.RLock()

    def probe(self, unit):
        channel = self.channels.get(unit["key"])
        device = channel.devices.get(unit["room"]) if channel else None
        return device.request_probe() if device and device.connected else None

    async def run(self):
        writer = asyncio.create_task(self.audit.run())
        try:
            while True:
                try:
                    units = await asyncio.to_thread(snapshot)
                    groups = {}
                    for u in units:
                        if u["key"] is not None:
                            groups.setdefault(u["key"], {})[u["room"]] = u
                    if groups and self.tls is None:
                        self.tls = await asyncio.to_thread(ssl.create_default_context)
                    for key, channel in list(self.channels.items()):
                        if channel.task.done() or channel.units.keys() != groups.get(key, {}).keys():
                            self.channels.pop(key)
                            channel.task.cancel()
                            await asyncio.gather(channel.task, return_exceptions=True)
                    for key, members in groups.items():
                        if key in self.channels:
                            self.channels[key].units = members
                        else:
                            self.channels[key] = Channel(members, self)
                    await self.reconcile_overrides(units)
                    self.last_snapshot = time.monotonic()
                except Exception:
                    logger.exception("Rekonsiliasi profil MQTT gagal")
                await asyncio.sleep(2)
        finally:
            tasks = [ch.task for ch in self.channels.values()]
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.channels.clear()
            with self.override_lock:
                leases = list(self.overrides.values())
                self.overrides.clear()
            for override in leases:
                try:
                    await asyncio.wait_for(self.audit.append(
                        override.room,
                        f"Override manual dibatalkan saat layanan berhenti aktor={override.actor} target={'ON' if override.target else 'OFF'} lease_sampai={int(override.expires)}"),
                        timeout=2)
                except TimeoutError:
                    logger.error("Audit pembatalan override manual tidak masuk antrean saat layanan berhenti")
            try:
                await asyncio.wait_for(self.audit.queue.join(), timeout=8)
            except TimeoutError:
                logger.error("Log MQTT belum tersimpan saat layanan berhenti")
            finally:
                writer.cancel()
                await asyncio.gather(writer, return_exceptions=True)

    def status(self, unit):
        channel = self.channels.get(unit["key"])
        d = channel.devices.get(unit["room"]) if channel else None
        online = bool(d and d.live())
        warning = (channel.error or (d.warning if d else "")) if channel else ""
        if not warning and d and d.publish_failed:
            warning = PUBLISH_TIMEOUT
        if online and unit.get("bound_board") and unit["bound_board"] != d.board:
            warning = "Identitas papan berubah. Periksa kamar dan konfirmasi ulang AUTO."
        if unit["key"] is None:
            presence = "unconfigured"
        elif warning:
            presence = "fault"
        elif online:
            presence = "online"
        elif not expected_reply(unit, d):
            presence = "unseen"
        elif d and d.missed_pings >= MISSES_FOR_ALARM:
            presence = "fault"
            warning = f"{d.missed_pings} ping berturut-turut tanpa balasan. Periksa jalur koneksi."
        else:
            presence = "retrying"
        return dict(configured=unit["key"] is not None, connected=bool(d and d.connected),
                    presence=presence, missed_pings=d.missed_pings if d else 0,
                    first_reply_at=unit.get("first_reply_at") or (d.first_reply_at if d else 0),
                    initial_timeouts=d.initial_timeouts if d else 0,
                    online=online, reported=d.reported if online else None,
                    kind=d.kind if online else "", seen=d.seen if d else 0,
                    ack=d.ack if d else 0, pending=d.pending.get("op") if d else None,
                    completed_probe=d.completed_probe if d else "", probe_ok=d.probe_ok if d else False,
                    connection=d.connection if online else "", board=d.board if online else "",
                    session=d.session if online else "",
                    wifi_unsaved=bool(online and d.wifi_unsaved),
                    contact=d.contact if online else None, firmware=d.firmware if online else "",
                    timeouts=d.timeouts if d else 0, warning=warning)

    def public_unit(self, u):
        status = self.status(u)
        revision = control_revision(u, status)
        manual = self.override_view(u, status)
        status.pop("session", None)
        public = {k: v for k, v in u.items() if k not in ("secret", "key")}
        return {**public, **status, **manual, "control_revision": revision}

    def override_view(self, unit, status):
        with self.override_lock:
            override = self.overrides.get(unit["room"])
        if not override:
            return dict(manual_override=False, manual_target=None, manual_expires=0,
                        manual_sent=False, manual_remaining=0, manual_revision="", manual_ack_at=0)
        valid = manual_active(override, unit, status, control_key(unit), time.time(),
                             monitor_only=MONITOR_ONLY, audit_paused=self.audit.paused)
        return dict(manual_override=valid,
                    manual_target=override.target if valid else None,
                    manual_sent=override.sent if valid else False,
                    manual_expires=int(override.expires) if valid else 0,
                    manual_remaining=max(0, int(override.expires-time.time()+0.999)) if valid else 0,
                    manual_revision=override.revision if valid else "",
                    manual_ack_at=override.ack_at if valid else 0)

    async def override_for(self, unit, device):
        with self.override_lock:
            override = self.overrides.get(unit["room"])
        if not override:
            return None
        status = self.status(unit)
        if manual_active(override, unit, status, control_key(unit), time.time(),
                         monitor_only=MONITOR_ONLY, audit_paused=self.audit.paused):
            return override
        with self.override_lock:
            removed = self.overrides.pop(unit["room"], None) if self.overrides.get(unit["room"]) is override else None
        if removed:
            if device:
                device.confirmed = None
            reason = "berakhir" if time.time() >= override.expires else "dibatalkan karena koneksi, identitas, konfigurasi, jadwal, atau pengunci berubah"
            await self.audit.append(unit["room"], f"Override manual {reason} aktor={override.actor} target={'ON' if override.target else 'OFF'} lease_sampai={int(override.expires)}")
        return None

    async def reconcile_overrides(self, units):
        for unit in units:
            await self.override_for(unit, self.device(unit))

    def device(self, unit):
        channel = self.channels.get(unit["key"])
        return channel.devices.get(unit["room"]) if channel else None

    async def install_override(self, unit, status, override):
        current = await asyncio.to_thread(snapshot)
        current = current[unit["room"] - 1]
        current_status = self.status(current)
        if (control_key(current) != control_key(unit)
                or control_revision(current, current_status) != control_revision(unit, status)
                or not manual_active(override, current, current_status, control_key(current), time.time(),
                                     monitor_only=MONITOR_ONLY, audit_paused=self.audit.paused)):
            raise ValueError("Hardware control unavailable")
        with self.override_lock:
            if self.ota and unit["room"] in self.ota.blocked:
                raise ValueError("Activation in progress")
            current = self.overrides.get(unit["room"])
            if current and time.time() < current.expires:
                raise ValueError("Manual override already active")
            self.overrides[unit["room"]] = override
        device = self.device(unit)
        if device:
            device.confirmed = None

    def cancel_override(self, room, revision):
        with self.override_lock:
            override = self.overrides.get(room)
            if not override or not secrets.compare_digest(override.revision, revision):
                raise ValueError("Manual override revision changed")
            self.overrides.pop(room)
        for channel in self.channels.values():
            device = channel.devices.get(room)
            if device:
                device.confirmed = None
        return override

    def override_for_cancel(self, room, revision):
        with self.override_lock:
            override = self.overrides.get(room)
            if not override or not secrets.compare_digest(override.revision, revision):
                raise ValueError("Manual override revision changed")
            return override

    def override_is_current(self, room, expected):
        with self.override_lock:
            return self.overrides.get(room) is expected

    def mark_manual_sent(self, room, expected):
        with self.override_lock:
            if self.overrides.get(room) is expected:
                self.overrides[room] = replace(expected, sent=True)

    async def record_manual_ack(self, room, reported):
        with self.override_lock:
            override = self.overrides.get(room)
            if not override or reported is not override.target or time.time() >= override.expires:
                return None
            updated = replace(override, ack_at=int(time.time()))
            self.overrides[room] = updated
            return updated

    def overview(self, devices):
        age = int(time.monotonic() - self.last_snapshot) if self.last_snapshot else None
        timeouts = sum(d.get("timeouts", 0) for d in devices)
        initial = sum(d.get("initial_timeouts", 0) for d in devices)
        return dict(snapshot_age=age, stale=age is None or age > 10,
                    log_queue=self.audit.queue.qsize() + self.audit.inflight,
                    log_failed=self.audit.failed, paused=self.audit.paused,
                    stored=sum(d["stored_automatic"] for d in devices),
                    offline_auto=[d["room"] for d in devices if d["automatic"] and not d["online"]],
                    mismatch=[d["room"] for d in devices if d["automatic"] and d["online"]
                              and d.get("reported") != d["target"]],
                    timeouts=timeouts, initial_timeouts=initial, operational_timeouts=timeouts-initial)
