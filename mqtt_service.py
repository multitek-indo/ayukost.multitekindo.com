"""Single-process MQTT bridge. Runtime telemetry is intentionally not persisted."""
import asyncio
import json
import logging
import secrets
import ssl
import time
from dataclasses import dataclass, field

from billing import details, today
from storage import cipher, db, log

logger = logging.getLogger("uvicorn.error")
INTERVAL = 30
TIMEOUT = 12

MQTT_WSS_PORT = 443
MQTT_WS_PATH = "/mqtt"


def mqtt_connection_options(unit):
    if unit["tls"] and int(unit["port"]) == MQTT_WSS_PORT:
        return {
            "transport": "websockets",
            "websocket_path": MQTT_WS_PATH,
        }
    return {"transport": "tcp"}


async def safe_record(room, action):
    try:
        await asyncio.to_thread(record, room, action)
    except Exception:
        logger.exception(
            "MQTT event recording failed: room=%02d", room
        )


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
                          sample=bool(r["sample"]), automatic=bool(r["automatic"]),
                          target=details(row, day)["on"], version=r["version"],
                          device=device_id(r["room"]), cmd=topic(r["room"], "cmd"),
                          state=topic(r["room"], "state"), secret=profile["secret"]))
    return main, units


def snapshot():
    with db() as con:
        return read_config(con)[1]


def record(room, action):
    with db(True) as con:
        log(con, "MQTT", action, room)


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

    def live(self):
        return self.connected and self.last_rx > 0 and time.monotonic() - self.last_rx < INTERVAL + TIMEOUT

    def packet(self, target=None):
        now = int(time.time() * 1000)
        body = dict(room=self.room, device=device_id(self.room), id=secrets.token_hex(12),
                    op="ping" if target is None else "set", ts=now, expires=now + TIMEOUT * 1000)
        if target is not None:
            body["on"] = target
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
        self.pending = {}
        self.reported, self.kind = msg["on"], msg["kind"]
        self.seen, self.last_rx = int(time.time()), time.monotonic()
        self.due = self.last_rx + INTERVAL
        self.warning = ""
        if p["op"] == "set":
            if self.reported != p["on"]:
                self.warning = "Laporan perangkat berbeda dari target"
                self.retry = self.due
            else:
                self.ack = self.seen
        return True


def still_current(unit):
    with db() as con:
        current = read_config(con)[1][unit["room"] - 1]
    return (current["key"] == unit["key"] and current["automatic"] and not current["sample"]
            and current["version"] == unit["version"] and current["target"] == unit["target"])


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
                    if not codes or any(getattr(c, "value", c) >= 128 for c in codes):
                        raise PermissionError("subscribe")
                    logger.info(
                        "MQTT connected profile=%d rooms=%d",
                        unit["key"][0], len(self.units)
                    )
                    self.error = ""
                    delay = 2
                    for d in self.devices.values():
                        d.connected = True
                        d.due = 0
                        d.pending = {}
                        d.last_rx = 0
                    receiver = asyncio.create_task(self.receive(client))
                    try:
                        while not receiver.done():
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
                        await asyncio.gather(receiver, return_exceptions=True)
            except Exception as exc:
                # Do not expose broker messages, credentials, or raw network exceptions.
                self.error = ("Izin berlangganan ditolak" if isinstance(exc, PermissionError)
                              else "Gagal terhubung. Periksa alamat, TLS, akun dan ACL.")
                logger.warning("MQTT profil %d terputus (%s), ulang %d s",
                               next(iter(self.units.values()))["key"][0], type(exc).__name__, delay)
            finally:
                for d in self.devices.values():
                    d.connected = False
                    d.pending = {}
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    async def receive(self, client):
        topics = {u["state"]: self.devices[n] for n, u in self.units.items()}
        async for msg in client.messages:
            d = topics.get(str(msg.topic))
            if not d:
                continue
            sent = d.pending.get("op")
            if d.accept(msg.payload, msg.retain) and sent == "set":
                outcome = d.warning or ("ACK ON" if d.reported else "ACK OFF")
                await safe_record(d.room, f"{d.kind} · {outcome}")

    async def send(self, client, n):
        async with self.slots:
            await self.send_one(client, n)

    async def send_one(self, client, n):
        d, u = self.devices[n], self.units[n]
        now = time.monotonic()
        if d.pending:
            if now < d.due:
                return
            missed = d.pending["op"]
            d.pending = {}
            d.last_rx = 0
            d.warning = "Tidak ada balasan ESP32"
            d.due = now + INTERVAL - TIMEOUT
            if missed == "set":
                await safe_record(n, "Batas waktu ACK terlewati. Periksa perangkat.")
        automatic = u["automatic"] and not u["sample"] and d.kind == "esp32"
        if automatic and d.live() and d.reported != u["target"] and now >= d.retry:
            if not await asyncio.to_thread(still_current, u) or not d.connected:
                return
            payload = d.packet(u["target"])
        elif now >= d.due or n in self.bridge.probes:
            self.bridge.probes.discard(n)
            payload = d.packet()
        else:
            return
        await client.publish(u["cmd"], payload, qos=1, retain=False)


class Bridge:
    def __init__(self):
        self.channels = {}
        self.probes = set()
        self.tls = None

    async def run(self):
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
                except Exception:
                    logger.exception("Rekonsiliasi profil MQTT gagal")
                await asyncio.sleep(2)
        finally:
            tasks = [ch.task for ch in self.channels.values()]
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.channels.clear()

    def status(self, unit):
        channel = self.channels.get(unit["key"])
        d = channel.devices.get(unit["room"]) if channel else None
        online = bool(d and d.live())
        return dict(configured=unit["key"] is not None, connected=bool(d and d.connected),
                    online=online, reported=d.reported if online else None,
                    kind=d.kind if online else "", seen=d.seen if d else 0,
                    ack=d.ack if d else 0, pending=d.pending.get("op") if d else None,
                    warning=(channel.error or (d.warning if d else "")) if channel else "")

    def public_unit(self, u):
        return {**{k: v for k, v in u.items() if k not in ("secret", "key")}, **self.status(u)}
