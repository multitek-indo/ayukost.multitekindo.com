import asyncio
import base64
import binascii
import re
import logging
import hmac
from ipaddress import ip_address
import os
import secrets
import sqlite3
import threading
import time
from io import BytesIO
from collections import deque
from contextlib import asynccontextmanager, contextmanager, suppress
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator

import samples
import bench_commands
import mqtt_service
import manual_control
import ota_api
import ota_service
from ota_releases import MAX_IMAGE
from mqtt_service import Bridge, read_config
from storage import migrate
from billing import details, today
from storage import cipher, db, digest, log, matches, password_hash, sync

COOKIE = "ayukost_session"
LIFETIME = 8 * 3600
SECURE = os.getenv("AYUKOST_HTTPS") == "1"
HOSTS = {h.strip().lower() for h in os.getenv("AYUKOST_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()}
VERSION = "1.3.0-lab"
WEB = Path(__file__).parent / "web"
logger = logging.getLogger("uvicorn.error")


def reconcile():
    day = today()
    now = int(time.time())

    # Avoid taking a write lock when no changes are needed.
    with db() as con:
        expired = con.execute(
            "SELECT 1 FROM sessions WHERE expires<=? LIMIT 1",
            (now,)
        ).fetchone()

        changed = any(
            details(row, day)["state"] != row["last_state"]
            for row in con.execute(
                "SELECT * FROM rooms WHERE start IS NOT NULL"
            )
        )

    if not expired and not changed:
        return

    # Re-evaluate current state under the write transaction.
    with db(True) as con:
        sync(con, today())
        con.execute(
            "DELETE FROM sessions WHERE expires<=?",
            (int(time.time()),)
        )


async def tick():
    while True:
        await asyncio.sleep(30)
        try:
            await asyncio.to_thread(reconcile)
        except Exception:
            logger.exception("Gagal memperbarui simulasi. Akan dicoba kembali.")


@asynccontextmanager
async def lifespan(app):
    cipher()
    migrate()
    reconcile()
    app.state.large_request = asyncio.Lock()
    app.state.bench_lock = asyncio.Lock()
    app.state.bridge = Bridge()
    app.state.bridge.ota = ota_service.configured(app.state.bridge, SECURE)
    ota = asyncio.create_task(app.state.bridge.ota.run()) if app.state.bridge.ota else None
    mqtt = asyncio.create_task(app.state.bridge.run())
    task = asyncio.create_task(tick())
    try:
        yield
    finally:
        if ota:
            ota.cancel()
            await asyncio.gather(ota, return_exceptions=True)
        mqtt.cancel()
        await asyncio.gather(mqtt, return_exceptions=True)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


def error(code, message):
    return JSONResponse({"detail": message}, status_code=code)


@app.middleware("http")
async def security(req: Request, call_next):
    host = req.headers.get("host", "").lower()
    if host.split(":")[0] not in HOSTS:
        return error(400, "Host tidak diizinkan.")
    ota_upload = req.method == "PUT" and req.url.path in (
        "/api/ota/releases", "/api/ota/releases/automatic"
    )
    if req.method not in ("GET", "HEAD"):
        origin = req.headers.get("origin")
        if (req.headers.get("x-ayukost") != "1" or
                (origin and origin != ("https://" if SECURE else "http://") + host)):
            return error(403, "Permintaan tidak diizinkan.")
        size = req.headers.get("content-length", "")
        ktp_upload = req.method == "PUT" and re.fullmatch(r"/api/management/occupants/[0-9]+/ktp", req.url.path)
        limit = MAX_IMAGE if ota_upload else 2800000 if ktp_upload else 8192
        if not size.isdecimal() or len(size) > len(str(limit)) or int(size) > limit:
            return error(413, "Permintaan terlalu besar.")
        content_type = "application/octet-stream" if ota_upload else "application/json"
        if req.headers.get("content-type", "").split(";")[0] != content_type:
            return error(415, "Format permintaan tidak sesuai.")
    # The service is limited to 256 MiB. Admit just one large decode/export
    # before parsing the request body, without blocking billing or device polls.
    if (ota_upload or re.fullmatch(r"/api/management/occupants/[0-9]+/ktp/?", req.url.path)
            or req.url.path.startswith("/api/management/cashflow/export.")):
        if req.app.state.large_request.locked():
            return error(503, "Foto atau laporan sedang diproses. Coba lagi sebentar.")
        async with req.app.state.large_request:
            response = await call_next(req)
    else:
        response = await call_next(req)
    response.headers.update({
        "Cache-Control": "no-store" if req.url.path.startswith("/api/") else "no-cache",
        "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; "
                                   "base-uri 'none'; form-action 'self'",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
    })
    return response


@app.exception_handler(RequestValidationError)
async def invalid(req, exc):
    # Never echo validation inputs such as a broker password.
    if req.url.path.endswith("/bench"):
        return error(422, "Perintah BENCH tidak valid. Muat ulang detail perangkat.")
    if req.url.path == "/api/mqtt" or req.url.path.startswith("/api/mqtt/"):
        return error(422, "Periksa host MQTT, port 1–65535, TLS, akun dan format data perangkat.")
    return error(422, "Periksa isian, rentang tanggal, dan panjang kata sandi.")


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(Payload):
    username: str = Field(pattern=r"^[A-Za-z0-9._-]{3,32}$")
    password: str = Field(min_length=1, max_length=128)


class Password(Payload):
    old: str = Field(min_length=1, max_length=128)
    new: str = Field(min_length=12, max_length=128)


class ResetLogin(Credentials):
    code: str = Field(min_length=8, max_length=8)
    new: str = Field(min_length=12, max_length=128)


class Automation(Payload):
    control_revision: str | None = Field(default=None, max_length=64)
    automatic: bool = Field(strict=True)
    version: int = Field(ge=0, strict=True)
    target: bool


class ManualCommand(Payload):
    target: bool = Field(strict=True)
    duration: int = Field(ge=1, le=manual_control.MAX_DURATION, strict=True)
    control_revision: str = Field(min_length=1, max_length=96)


class ManualCancel(Payload):
    revision: str = Field(min_length=1, max_length=96)


class Version(Payload):
    version: int = Field(ge=0, strict=True)


class Renewal(Version):
    cash_amount: int | None = Field(default=None, ge=1, le=1000000000000, strict=True)


class Lease(Version):
    tenant: str = Field(min_length=1, max_length=64)
    start: date
    grace: int = Field(ge=0, le=31, strict=True)
    paid: int = Field(ge=0, le=1200, strict=True)


class Theme(Payload):
    palette: Literal["jade", "indigo", "blue", "berry", "orange"]
    mode: Literal["light", "dark", "system"]


class Access(Payload):
    enabled: bool


class ProfileImpact(Payload):
    confirm_rooms: list[int] | None = Field(default=None, max_length=60)


class Broker(ProfileImpact):
    host: str = Field(min_length=1, max_length=300)
    port: int = Field(ge=1, le=65535, strict=True)
    username: str = Field(max_length=128)
    password: str = Field(max_length=512)
    tls: bool = Field(strict=True)

    @model_validator(mode="after")
    def normalize_broker(self):
        try:
            self.host = mqtt_service.broker_host(self.host, self.port, self.tls)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return self


def me(user):
    return dict(name=user["name"], admin=bool(user["admin"]), palette=user["palette"], mode=user["mode"])


@contextmanager
def authorized(req, *, write=False, admin=False):
    with db(write) as con:
        user = con.execute("""SELECT users.* FROM users JOIN sessions ON name=username
                              WHERE enabled=1 AND reset_until=0 AND token=? AND expires>?""",
                           (digest(req.cookies.get(COOKIE, "")), int(time.time()))).fetchone()
        if not user:
            raise HTTPException(401, "Silakan masuk kembali.")
        if admin and not user["admin"]:
            raise HTTPException(403, "Hanya untuk super admin.")
        yield con, user


# A single small deployment behind a tunnel. Limit across the entire instance.
attempts = deque()
rate_lock = threading.Lock()


def throttle():
    now = time.monotonic()
    with rate_lock:
        while attempts and now - attempts[0] > 60:
            attempts.popleft()
        if len(attempts) >= 12:
            raise HTTPException(429, "Terlalu banyak percobaan. Tunggu satu menit.")
        attempts.append(now)
    return now


def forget_attempt(now):
    with rate_lock, suppress(ValueError):
        attempts.remove(now)


@app.get("/api/health")
def health():
    with db() as con:
        if con.execute("SELECT count(*) FROM rooms").fetchone()[0] != 60:
            raise HTTPException(503, "Periksa database.")
        mode = service_mode(con)
    return {"service": "ayukost", "mode": mode, "release": "mqtt-1", "version": VERSION,
            "monitor_only": mqtt_service.MONITOR_ONLY}


def service_mode(con):
    if not mqtt_service.MONITOR_ONLY and con.execute("SELECT 1 FROM devices WHERE automatic=1").fetchone():
        return "auto"
    if con.execute("SELECT 1 FROM broker WHERE active=1 UNION SELECT 1 FROM devices WHERE host!=''").fetchone():
        return "monitor"
    return "simulation"


@app.post("/api/login")
def login(data: Credentials, response: Response, req: Request):
    attempt = throttle()
    with db() as con:
        user = con.execute("SELECT * FROM users WHERE name=?", (data.username.lower(),)).fetchone()
        reset = con.execute("SELECT password FROM reset_config").fetchone()
    temporary = user and user["reset_until"] > 0
    check = reset if temporary else user
    valid = matches(data.password, check["password"] if check else "00" * 16 + "." + "00" * 64)
    if not user or not valid or not user["enabled"]:
        raise HTTPException(401, "Nama pengguna atau kata sandi salah, atau akun nonaktif.")
    if temporary:
        if user["reset_until"] <= time.time():
            raise HTTPException(401, "Masa reset berakhir. Hubungi super admin.")
        forget_attempt(attempt)
        return {"reset_required": True}
    token = secrets.token_urlsafe(32)
    with db(True) as con:
        current = con.execute("SELECT * FROM users WHERE name=? AND enabled=1 AND reset_until=0 AND password=?",
                              (user["name"], user["password"])).fetchone()
        if not current:
            raise HTTPException(401, "Akun berubah. Silakan masuk kembali.")
        con.execute("DELETE FROM sessions WHERE token=?", (digest(req.cookies.get(COOKIE, "")),))
        con.execute("INSERT INTO sessions VALUES(?,?,?)",
                    (digest(token), user["name"], int(time.time()) + LIFETIME))
    forget_attempt(attempt)
    response.set_cookie(COOKIE, token, max_age=LIFETIME, httponly=True, secure=SECURE, samesite="strict")
    return me(current)


@app.post("/api/users/{name}/reset")
def reset_user(name: str, req: Request):
    code = secrets.token_hex(4).upper()
    until = int(time.time()) + 900
    with authorized(req, admin=True):
        pass
    reset_hash = password_hash(secrets.token_urlsafe(32))
    with authorized(req, write=True, admin=True) as (con, user):
        if not con.execute("SELECT 1 FROM reset_config").fetchone():
            raise HTTPException(409, "Atur password sementara di VPS dengan storage.py reset-default.")
        if not con.execute("""UPDATE users SET password=?,reset_until=?,reset_digest=?
            WHERE name=? AND enabled=1 AND admin=0""",
            (reset_hash, until, digest(code), name)).rowcount:
            raise HTTPException(400, "Hanya pengelola aktif yang dapat direset.")
        con.execute("DELETE FROM sessions WHERE username=?", (name,))
        log(con, user["name"], "Mereset kata sandi pengelola " + name)
    return {"code": code, "until": until}


@app.post("/api/complete-reset")
def complete_reset(data: ResetLogin):
    attempt = throttle()
    name = data.username.lower()
    with db() as con:
        row = con.execute("""SELECT reset_until,reset_digest,c.password FROM users u
            CROSS JOIN reset_config c WHERE name=? AND admin=0 AND enabled=1""", (name,)).fetchone()
    if (not row or row["reset_until"] <= time.time()
            or not hmac.compare_digest(row["reset_digest"] or "", digest(data.code.upper()))
            or not matches(data.password, row["password"])):
        raise HTTPException(400, "Kode atau password sementara salah atau kedaluwarsa.")
    if data.new == data.password:
        raise HTTPException(400, "Gunakan password pribadi yang berbeda.")
    hashed = password_hash(data.new)
    with db(True) as con:
        if not con.execute("""UPDATE users SET password=?,reset_until=0,reset_digest=NULL
            WHERE name=? AND enabled=1 AND admin=0 AND reset_digest=? AND reset_until>?""",
            (hashed, name, row["reset_digest"], int(time.time()))).rowcount:
            raise HTTPException(409, "Reset telah berubah atau kedaluwarsa.")
        con.execute("DELETE FROM sessions WHERE username=?", (name,))
        log(con, name, "Menyelesaikan reset kata sandi")
    forget_attempt(attempt)
    return {}


@app.post("/api/logout")
def logout(req: Request, response: Response):
    with db(True) as con:
        con.execute("DELETE FROM sessions WHERE token=?", (digest(req.cookies.get(COOKIE, "")),))
    response.delete_cookie(COOKIE, httponly=True, secure=SECURE, samesite="strict")
    return {}


@app.post("/api/password")
def password(data: Password, req: Request, response: Response):
    with authorized(req) as (_, user):
        attempt = throttle()
        if not matches(data.old, user["password"]) or data.old == data.new:
            raise HTTPException(400, "Periksa kata sandi lama dan pilih kata sandi berbeda.")
    hashed = password_hash(data.new)
    with authorized(req, write=True) as (con, user):
        con.execute("UPDATE users SET password=? WHERE name=?", (hashed, user["name"]))
        con.execute("DELETE FROM sessions WHERE username=?", (user["name"],))
        log(con, user["name"], "Mengganti kata sandi")
    forget_attempt(attempt)
    response.delete_cookie(COOKIE, httponly=True, secure=SECURE, samesite="strict")
    return {}


@app.post("/api/theme")
def theme(data: Theme, req: Request):
    with authorized(req, write=True) as (con, user):
        con.execute("UPDATE users SET mode=?,palette=? WHERE name=?", (data.mode, data.palette, user["name"]))
    return data


@app.get("/api/dashboard")
def dashboard(req: Request):
    with authorized(req) as (con, user):
        day = today()
        rooms = [details(row, day) for row in con.execute(
            "SELECT id,tenant,start,grace,paid,version,sample FROM rooms ORDER BY id")]
        events = [dict(row) for row in con.execute(
            "SELECT * FROM events WHERE ? OR room IS NOT NULL ORDER BY id DESC LIMIT 5",
            (user["admin"],))]
        mode = service_mode(con)
        if mode != "simulation":
            _, units = read_config(con)
            for room, unit in zip(rooms, units):
                status = req.app.state.bridge.status(unit)
                room["device"] = dict(automatic=unit["automatic"], online=status["online"],
                                      reported=status["reported"], kind=status["kind"])
        locations = dict(con.execute("SELECT room,label FROM room_locations").fetchall())
        for room in rooms:
            room["location"] = locations.get(room["id"], "")
        property_name = con.execute("SELECT name FROM property_settings WHERE id=1").fetchone()[0]
        return dict(user=me(user), today=day, now=int(time.time()), rooms=rooms, events=events, mode=mode,
                    property_name=property_name)


@app.get("/api/events")
def events(req: Request, before: int = 0, room: int = 0):
    with authorized(req) as (con, user):
        return [dict(row) for row in con.execute("""SELECT * FROM events WHERE (? OR room IS NOT NULL)
            AND (?=0 OR id<?) AND (?=0 OR room=?) ORDER BY id DESC LIMIT 50""",
            (user["admin"], before, before, room, room))]


@contextmanager
def changing(req, number, data):
    with authorized(req, write=True) as (con, user):
        row = con.execute("SELECT * FROM rooms WHERE id=?", (number,)).fetchone()
        if not row:
            raise HTTPException(404, "Kamar tidak ditemukan.")
        if row["version"] != data.version:
            raise HTTPException(409, "Data kamar telah berubah. Buka kembali detailnya.")
        day = today()
        old = details(row, day)
        yield con, old, day, user["name"]
        current = details(con.execute("SELECT * FROM rooms WHERE id=?", (number,)).fetchone(), day)
        con.execute("UPDATE rooms SET version=version+1,last_state=? WHERE id=?", (current["state"], number))


@app.put("/api/rooms/{number}")
def save_room(number: int, data: Lease, req: Request):
    name = data.tenant.strip()
    if (not name or any(ord(c) < 32 for c in name) or
            not date(2000, 1, 1) <= data.start <= date(2100, 12, 31)):
        raise HTTPException(400, "Periksa nama penghuni dan tanggal masuk (2000–2100).")
    with changing(req, number, data) as (con, old, day, actor):
        con.execute("UPDATE rooms SET tenant=?,start=?,grace=?,paid=? WHERE id=?",
                    (name, data.start.isoformat(), data.grace, data.paid, number))
        con.execute("DELETE FROM occupant_profiles WHERE room=? AND (tenant!=? OR start!=?)",
                    (number, name, data.start.isoformat()))
        new = details(dict(start=str(data.start), paid=data.paid, grace=data.grace), day)
        label = "Mengubah sewa" if old["start"] else "Menambah penghuni"
        if old["sample"]:
            label += " (contoh)"
        log(con, actor, f"{label} · {name} · masuk {data.start} · tempo {new['due']} · kompensasi {data.grace} hari · putus {new['cutoff']}", number)
    return {}


@app.post("/api/rooms/{number}/extend")
def extend(number: int, data: Renewal, req: Request):
    with changing(req, number, data) as (con, old, day, actor):
        if not old["start"] or old["paid"] >= 1200:
            raise HTTPException(400, "Periode ini tidak dapat diperpanjang.")
        con.execute("UPDATE rooms SET paid=paid+1 WHERE id=?", (number,))
        # Expected lease version and cash row are in the same transaction.
        cash = ""
        if data.cash_amount is not None:
            if old["sample"]:
                raise HTTPException(409, "Data contoh tidak boleh dicatat ke kas.")
            reference = f"renew:{number}:{old['version']}"
            entry = con.execute("""INSERT INTO cashflow(day,direction,amount,category,description,actor,created_at,request_id)
                VALUES(?, 'income', ?, 'Sewa', ?, ?, ?, ?)""",
                (day.isoformat(), data.cash_amount, f"Kamar {number:02d} · periode sampai {old['next_due']}",
                 actor, int(time.time()), reference))
            cash = f" · kas #{entry.lastrowid}"
        log(con, actor, f"Pembayaran dikonfirmasi · {old['tenant']}{cash} · tempo {old['due']} → {old['next_due']}", number)
        return {"due": old["next_due"], "cutoff": old["next_cutoff"]}


@app.post("/api/rooms/{number}/end")
def end(number: int, data: Version, req: Request):
    with changing(req, number, data) as (con, old, _, actor):
        if not old["start"]:
            raise HTTPException(400, "Kamar sudah kosong.")
        con.execute("UPDATE rooms SET tenant='',start=NULL,grace=0,paid=0,sample=0 WHERE id=?", (number,))
        con.execute("DELETE FROM occupant_profiles WHERE room=?", (number,))
        log(con, actor, f"Mengakhiri sewa dan mengosongkan kamar · {old['tenant']} · masuk {old['start']}", number)
    return {}


@app.post("/api/samples/{action}")
def sample_rooms(action: Literal["load", "clear"], req: Request):
    with authorized(req, write=True, admin=True) as (con, user):
        if action == "load":
            if service_mode(con) == "auto":
                raise HTTPException(409, "Hentikan semua mode otomatis sebelum memuat contoh.")
            if not samples.load(con, today(), user["name"]):
                raise HTTPException(409, "Data contoh hanya dapat dimuat saat semua kamar kosong.")
        else:
            con.execute("""UPDATE rooms SET tenant='',start=NULL,grace=0,paid=0,sample=0,
                version=version+1,last_state='empty' WHERE sample=1""")
            log(con, user["name"], "Membersihkan kamar contoh")
    return {}


@app.get("/api/users")
def users(req: Request):
    with authorized(req, admin=True) as (con, _):
        return [dict(row) for row in con.execute("SELECT name,enabled,admin,reset_until FROM users ORDER BY admin DESC,name")]


@app.post("/api/users")
def add_user(data: Credentials, req: Request):
    with authorized(req, admin=True):
        if len(data.password) < 12:
            raise HTTPException(400, "Gunakan minimal 12 karakter.")
    hashed = password_hash(data.password)
    name = data.username.lower()
    with authorized(req, write=True, admin=True) as (con, user):
        try:
            con.execute("INSERT INTO users(name,password) VALUES(?,?)", (name, hashed))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Nama pengguna sudah digunakan.")
        log(con, user["name"], "Menambahkan pengguna " + name)
    return {}


@app.put("/api/users/{name}")
def access(name: str, data: Access, req: Request):
    with authorized(req, write=True, admin=True) as (con, user):
        if not con.execute("UPDATE users SET enabled=? WHERE name=? AND admin=0",
                           (int(data.enabled), name)).rowcount:
            raise HTTPException(400, "Akun ini tidak dapat diubah.")
        con.execute("DELETE FROM sessions WHERE username=?", (name,))
        log(con, user["name"], ("Mengaktifkan " if data.enabled else "Menonaktifkan ") + name)
    return {}


@app.get("/api/mqtt")
def broker(req: Request):
    with authorized(req, admin=True) as (con, _):
        main, units = read_config(con)
        bridge = req.app.state.bridge
        devices = [dict(bridge.public_unit(u), bench_revision=bench_commands.revision(u)) for u in units]
        return dict(host=main["host"], port=main["port"], username=main["username"],
                    monitor_only=mqtt_service.MONITOR_ONLY,
                    tls=bool(main["tls"]), saved=bool(main["secret"]), active=bool(main["active"]),
                    devices=devices, operations=bridge.overview(devices))


def check_manual(req, number, command):
    with authorized(req, admin=True) as (con, user):
        get_device(con, number)
        if mqtt_service.MONITOR_ONLY:
            raise HTTPException(409, "Monitor Only aktif. Perintah manual dikunci oleh server.")
        unit = read_config(con)[1][number - 1]
        bridge = req.app.state.bridge
        status = bridge.status(unit)
        if command.control_revision != mqtt_service.control_revision(unit, status):
            raise HTTPException(409, "Profil, sesi, jadwal atau kondisi perangkat berubah. Muat ulang kamar.")
        try:
            override = manual_control.create_override(
                unit, status, mqtt_service.control_key(unit), command.target, command.duration,
                time.time(), secrets.token_urlsafe(24), monitor_only=mqtt_service.MONITOR_ONLY,
                audit_paused=bridge.audit.paused, actor=user["name"])
        except ValueError:
            raise HTTPException(409, "Override manual memerlukan AUTO dan ESP32 fisik sehat serta terhubung.") from None
        return unit, status, override, user["name"]


@app.post("/api/mqtt/{number}/manual")
async def manual_command(number: int, command: ManualCommand, req: Request):
    bridge = req.app.state.bridge
    unit, status, override, actor = await asyncio.to_thread(check_manual, req, number, command)
    try:
        await bridge.install_override(unit, status, override)
    except ValueError as exc:
        message = ("Override manual kamar ini masih aktif." if "already active" in str(exc)
                   else "Profil, sesi atau kondisi perangkat berubah. Muat ulang kamar.")
        raise HTTPException(409, message) from None
    try:
        with db(True) as con:
            log(con, actor, f"Override manual {'ON' if command.target else 'OFF'} diterima server sampai {int(override.expires)}",
                number)
    except sqlite3.Error:
        bridge.cancel_override(number, override.revision)
        raise HTTPException(503, "Audit tidak tersimpan. Perintah manual dibatalkan.") from None
    return dict(accepted=True, room=number, device=unit["device"], target=command.target,
                expires=int(override.expires), revision=override.revision)


@app.delete("/api/mqtt/{number}/manual")
async def cancel_manual(number: int, command: ManualCancel, req: Request):
    with authorized(req, admin=True) as (con, user):
        get_device(con, number)
    bridge = req.app.state.bridge
    try:
        override = bridge.override_for_cancel(number, command.revision)
    except ValueError:
        raise HTTPException(409, "Override sudah berakhir atau revisinya berubah. Muat ulang kamar.") from None
    try:
        with db(True) as con:
            log(con, user["name"], f"Override manual {'ON' if override.target else 'OFF'} sampai {int(override.expires)} dibatalkan",
                number)
    except sqlite3.Error:
        raise HTTPException(503, "Audit tidak tersimpan. Override belum dibatalkan.") from None
    bridge.cancel_override(number, command.revision)
    await bridge.audit.append(
        number, f"Override manual dibatalkan aktor={user['name']} target={'ON' if override.target else 'OFF'} lease_sampai={int(override.expires)}")
    return {"cancelled": True, "room": number, "revision": override.revision}


def broker_secret(data, current):
    if not data.tls:
        try:
            local = ip_address(data.host).is_loopback
        except ValueError:
            local = False
        if not local:
            raise HTTPException(400, "Gunakan TLS untuk broker di luar loopback VPS.")
    if data.password and not data.username:
        raise HTTPException(400, "Isi username untuk autentikasi MQTT.")
    if data.password:
        from cryptography.fernet import InvalidToken
        key = cipher()
        if current["secret"]:
            with suppress(InvalidToken):
                if hmac.compare_digest(key.decrypt(current["secret"]), data.password.encode()):
                    return current["secret"]
        return key.encrypt(data.password.encode())
    if current["secret"] and (current["host"].lower() != data.host or not all(
            current[k] == getattr(data, k) for k in ("port", "username", "tls"))):
        raise HTTPException(400, "Masukkan ulang password saat mengubah tujuan atau hapus konfigurasi.")
    return current["secret"]


def same_profile(row, data, secret):
    return (row["host"].lower() == data.host and row["secret"] == secret
            and all(row[k] == getattr(data, k) for k in ("port", "username", "tls")))


def check_impact(con, data, room=None):
    if room is None:
        rows = con.execute("SELECT room FROM devices WHERE host='' AND automatic=1 ORDER BY room")
    else:
        rows = con.execute("SELECT room FROM devices WHERE room=? AND automatic=1", (room,))
    affected = [r[0] for r in rows]
    if affected != ((data.confirm_rooms if data else None) or []):
        raise HTTPException(409, "Daftar kamar otomatis berubah. Muat ulang dan konfirmasi dampak profil.")


@app.put("/api/mqtt")
def save_broker(data: Broker, req: Request):
    with authorized(req, write=True, admin=True) as (con, user):
        current = con.execute("SELECT * FROM broker").fetchone()
        secret = broker_secret(data, current)
        if current["active"] and same_profile(current, data, secret):
            return {"unchanged": True}
        check_impact(con, data)
        con.execute("""UPDATE broker SET host=?,port=?,username=?,tls=?,secret=?,
                       active=1,revision=revision+1""",
                    (data.host, data.port, data.username, int(data.tls), secret))
        con.execute("UPDATE devices SET automatic=0,bound_board='',control_version=control_version+1 WHERE host=''")
        log(con, user["name"], "Menghubungkan broker utama dalam mode pantau")
    return {}


@app.delete("/api/mqtt")
def clear_broker(req: Request, data: ProfileImpact | None = None):
    with authorized(req, write=True, admin=True) as (con, user):
        check_impact(con, data)
        con.execute("""UPDATE broker SET host='',port=8883,username='',tls=1,secret=NULL,
                       active=0,revision=revision+1""")
        con.execute("UPDATE devices SET automatic=0,bound_board='',control_version=control_version+1 WHERE host=''")
        log(con, user["name"], "Menghapus broker utama")
    return {}


def get_device(con, number):
    device = con.execute("SELECT * FROM devices WHERE room=?", (number,)).fetchone()
    if not device:
        raise HTTPException(404, "Kamar tidak ditemukan.")
    return device


@app.put("/api/mqtt/{number}")
def custom_profile(number: int, data: Broker, req: Request):
    with authorized(req, write=True, admin=True) as (con, user):
        current = get_device(con, number)
        secret = broker_secret(data, current)
        if current["host"] and same_profile(current, data, secret):
            return {"unchanged": True}
        check_impact(con, data, number)
        con.execute("""UPDATE devices SET host=?,port=?,username=?,tls=?,secret=?,automatic=0,
                       revision=revision+1,bound_board='',control_version=control_version+1 WHERE room=?""",
                    (data.host, data.port, data.username, data.tls, secret, number))
        log(con, user["name"], f"Mengatur profil MQTT khusus kamar {number:02d}")
    return {}


@app.delete("/api/mqtt/{number}")
def inherit_profile(number: int, req: Request, data: ProfileImpact | None = None):
    with authorized(req, write=True, admin=True) as (con, user):
        if not get_device(con, number)["host"]:
            return {"unchanged": True}
        check_impact(con, data, number)
        con.execute("""UPDATE devices SET host='',port=8883,username='',tls=1,secret=NULL,
                       automatic=0,revision=revision+1,bound_board='',control_version=control_version+1 WHERE room=?""", (number,))
        log(con, user["name"], f"Kamar {number:02d} kembali memakai broker utama")
    return {}


@app.post("/api/mqtt/{number}/test")
def probe(number: int, req: Request):
    with authorized(req, admin=True) as (con, user):
        get_device(con, number)
        unit = read_config(con)[1][number - 1]
        token = req.app.state.bridge.probe(unit)
        if not token:
            raise HTTPException(409, "Broker belum terhubung. Tunggu atau periksa konfigurasi.")
        logger.info("Uji ping masuk antrean aktor=%s kamar=%02d", user["name"], number)
    return {"queued": True, "probe": token}


def diagnostic_room(req, number):
    with authorized(req, admin=True) as (con, _):
        get_device(con, number)
        units = read_config(con)[1]
        unit = units[number - 1]
        if not unit["key"]:
            raise HTTPException(409, "Broker kamar belum aktif.")
        return unit, [u for u in units if u["key"] == unit["key"] and u["room"] != number]


@app.post("/api/mqtt/{number}/diagnose")
async def diagnose_room(number: int, req: Request, data: Payload):
    state = req.app.state
    unit, _ = await asyncio.to_thread(diagnostic_room, req, number)
    if state.bench_lock.locked():
        raise HTTPException(409, "Uji lain sedang berlangsung. Tunggu hasilnya.")
    async with state.bench_lock:
        result = await bench_commands.diagnose(unit, state.bridge.tls)
        current, peers = await asyncio.to_thread(diagnostic_room, req, number)
        if current["key"] != unit["key"]:
            raise HTTPException(409, "Profil berubah. Ulangi pemeriksaan.")
        status = state.bridge.status(current)
        return dict(room=number, device=current["device"], at=int(time.time()),
                    bridge=status["connected"], warning=status["warning"],
                    peers=len(peers), peers_online=sum(state.bridge.status(u)["online"] for u in peers),
                    **result)


class BenchCommand(Payload):
    on: bool = Field(strict=True)
    revision: str = Field(min_length=1, max_length=96)


def check_bench(req, number, command):
    with authorized(req, admin=True) as (con, user):
        get_device(con, number)
        unit = read_config(con)[1][number - 1]
        if command.revision != bench_commands.revision(unit):
            raise HTTPException(409, "Broker LAB tidak diizinkan atau konfigurasi berubah.")
        status = req.app.state.bridge.status(unit)
        if (unit["sample"] or unit["automatic"] or not status["online"]
                or status["kind"] != "bench" or status["warning"]):
            raise HTTPException(409, "Perlu papan BENCH online dalam mode pantau tanpa data contoh.")
        return unit, user["name"]


@app.post("/api/mqtt/{number}/bench")
async def bench_command(number: int, command: BenchCommand, req: Request):
    state = req.app.state
    unit, actor = await asyncio.to_thread(check_bench, req, number, command)
    if state.bench_lock.locked():
        raise HTTPException(409, "Perintah LAB lain sedang berlangsung. Tunggu hasilnya.")
    async with state.bench_lock:
        async def recheck():
            # Revalidate the session, room and profile after the live ping.
            current, current_actor = await asyncio.to_thread(check_bench, req, number, command)
            if current != unit or actor != current_actor:
                raise HTTPException(409, "Sesi atau konfigurasi berubah. Buka ulang detail kamar.")
            if await req.is_disconnected():
                raise HTTPException(409, "Permintaan uji dibatalkan.")

        logger.info("BENCH mulai aktor=%s kamar=%02d on=%s", actor, number, command.on)
        try:
            async with asyncio.timeout(30):
                result = await bench_commands.send(unit, command.on, state.bridge.tls, recheck)
        except HTTPException:
            logger.warning("BENCH dibatalkan aktor=%s kamar=%02d", actor, number)
            raise
        except bench_commands.BenchError as exc:
            logger.warning("BENCH gagal aktor=%s kamar=%02d", actor, number)
            raise HTTPException(502, str(exc)) from None
        except TimeoutError:
            logger.warning("BENCH timeout aktor=%s kamar=%02d", actor, number)
            raise HTTPException(504, "Waktu habis. Status belum pasti. Uji balasan sebelum mengulang.") from None
        except Exception as exc:
            logger.warning("BENCH terputus aktor=%s kamar=%02d jenis=%s", actor, number, type(exc).__name__)
            raise HTTPException(502, "ACK belum terkonfirmasi. Periksa broker dan papan LAB.") from None
        logger.info("BENCH ACK aktor=%s kamar=%02d on=%s id=%s", actor, number, command.on, result["id"])
        state.bridge.probe(unit)
        return {"room": number, "device": unit["device"], **result}


@app.put("/api/mqtt/{number}/mode")
def automation(number: int, data: Automation, req: Request):
    with authorized(req, write=True, admin=True) as (con, user):
        get_device(con, number)
        u = read_config(con)[1][number - 1]
        if data.automatic:
            if mqtt_service.MONITOR_ONLY:
                raise HTTPException(409, "Pra-produksi hanya mengizinkan mode pantau.")
            status = req.app.state.bridge.status(u)
            if u["sample"] or not status["online"] or status["kind"] != "esp32":
                raise HTTPException(
                    409,
                    "Mode otomatis memerlukan ESP32 fisik online dan kamar tanpa data contoh."
                )
            if u["version"] != data.version or u["target"] != data.target:
                raise HTTPException(409, "Jadwal berubah. Periksa kembali target kamar.")
            if status["warning"] or data.control_revision != mqtt_service.control_revision(u, status):
                raise HTTPException(409, "Profil, sesi atau kondisi perangkat berubah. Periksa ulang kamar.")
            if req.app.state.bridge.audit.paused:
                raise HTTPException(409, "Pencatatan MQTT tertunda. Periksa penyimpanan.")
        board = status.get("board", "") if data.automatic else ""
        con.execute("""UPDATE devices SET automatic=?,bound_board=?,control_version=control_version+1
                       WHERE room=?""", (data.automatic, board, number))
        log(con, user["name"], f"Kamar {number:02d} · MQTT " + ("otomatis" if data.automatic else "pantau"))
    return {}


class PropertyName(Payload):
    name: str = Field(min_length=1, max_length=100)


class RoomLocation(Payload):
    first: int = Field(ge=1, le=60, strict=True)
    last: int = Field(ge=1, le=60, strict=True)
    label: str = Field(max_length=80)


def management_text(value):
    value = value.strip()
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise HTTPException(400, "Teks mengandung karakter tidak valid.")
    return value


@app.get("/api/branding")
def login_branding():
    # The login page is public. Never return the full settings or dashboard.
    with db() as con:
        return {"name": con.execute("SELECT name FROM property_settings WHERE id=1").fetchone()[0]}


@app.get("/api/management/property")
def property_settings(req: Request):
    with authorized(req) as (con, _):
        return dict(con.execute("SELECT name FROM property_settings WHERE id=1").fetchone())


@app.put("/api/management/property")
def save_property(data: PropertyName, req: Request):
    name = management_text(data.name)
    if not name:
        raise HTTPException(400, "Nama kos wajib diisi.")
    with authorized(req, write=True, admin=True) as (con, user):
        con.execute("UPDATE property_settings SET name=? WHERE id=1", (name,))
        log(con, user["name"], "Mengubah nama kos")
    return {"name": name}


@app.get("/api/management/locations")
def room_locations(req: Request):
    with authorized(req) as (con, _):
        return [dict(row) for row in con.execute(
            """SELECT rooms.id AS room, COALESCE(room_locations.label,'') AS label
            FROM rooms LEFT JOIN room_locations ON rooms.id=room_locations.room ORDER BY rooms.id""")]


@app.put("/api/management/locations")
def save_locations(data: RoomLocation, req: Request):
    label = management_text(data.label)
    if data.first > data.last:
        raise HTTPException(400, "Rentang kamar tidak valid.")
    with authorized(req, write=True, admin=True) as (con, user):
        con.executemany(
            """INSERT INTO room_locations(room,label) VALUES(?,?)
            ON CONFLICT(room) DO UPDATE SET label=excluded.label""",
            ((number, label) for number in range(data.first, data.last+1)))
        log(con, user["name"], f"Mengatur lokasi kamar {data.first}–{data.last}")
    return {"updated": data.last-data.first+1}


class OccupantRegistration(Lease):
    phone: str = Field(min_length=1, max_length=40)
    address: str = Field(min_length=1, max_length=500)
    family_name: str = Field(min_length=1, max_length=100)
    family_phone: str = Field(min_length=1, max_length=40)


class KtpUpload(Version):
    image: str = Field(min_length=1, max_length=2796204)


def occupant_room(con, number):
    row = con.execute("SELECT * FROM rooms WHERE id=?", (number,)).fetchone()
    if not row:
        raise HTTPException(404, "Kamar tidak ditemukan.")
    return row


@app.get("/api/management/occupants/{number}")
def occupant_profile(number: int, req: Request):
    with authorized(req) as (con, _):
        room = occupant_room(con, number)
        row = con.execute("""SELECT phone,address,family_name,family_phone,
            ktp_encrypted IS NOT NULL AS has_ktp FROM occupant_profiles
            WHERE room=? AND tenant=? AND start=?""",
            (number, room["tenant"], room["start"])).fetchone()
        return {"version": room["version"], "tenant": room["tenant"], "start": room["start"],
                "paid": room["paid"], "grace": room["grace"], "sample": bool(room["sample"]),
                "profile": dict(row) if row else None}


@app.put("/api/management/occupants/{number}")
def register_occupant(number: int, data: OccupantRegistration, req: Request):
    name = management_text(data.tenant)
    fields = [management_text(getattr(data, key)) for key in
              ("phone", "address", "family_name", "family_phone")]
    if not name or not all(fields) or not date(2000,1,1) <= data.start <= date(2100,12,31):
        raise HTTPException(400, "Periksa data penghuni.")
    with changing(req, number, data) as (con, old, day, actor):
        if old["sample"]:
            raise HTTPException(409, "Bersihkan data contoh terlebih dahulu.")
        start = data.start.isoformat()
        con.execute("DELETE FROM occupant_profiles WHERE room=? AND (tenant!=? OR start!=?)",
                    (number, name, start))
        con.execute("UPDATE rooms SET tenant=?,start=?,grace=?,paid=? WHERE id=?",
                    (name, start, data.grace, data.paid, number))
        con.execute("""INSERT INTO occupant_profiles(room,tenant,start,phone,address,family_name,family_phone)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(room) DO UPDATE SET
            phone=excluded.phone,address=excluded.address,family_name=excluded.family_name,
            family_phone=excluded.family_phone""", (number,name,start,*fields))
        log(con, actor, f"Memperbarui registrasi penghuni · {name} · masuk {start}", number)
    return {}


def identity_mime(raw):
    from PIL import Image
    try:
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG")) as image:
            if image.width * image.height > 16_000_000:
                raise HTTPException(413, "Resolusi foto maksimum 16 megapiksel.")
            if getattr(image, "is_animated", False):
                raise HTTPException(400, "Gunakan foto tanpa animasi.")
            mime = Image.MIME[image.format]
            image.verify()
        # verify() checks PNG chunks but does not decode the actual pixels.
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG")) as image:
            image.draft("RGB", (1024, 1024))
            image.load()
        return mime
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(400, "Gunakan foto JPEG atau PNG yang valid.") from None


@app.put("/api/management/occupants/{number}/ktp")
def upload_ktp(number: int, data: KtpUpload, req: Request):
    with authorized(req) as (con, _):
        occupant_room(con, number)
    try:
        raw = base64.b64decode(data.image, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(400, "Encoding foto tidak valid.")
    if len(raw) > 2097152:
        raise HTTPException(413, "Maksimum foto 2 MiB.")
    mime = identity_mime(raw)
    encrypted = cipher().encrypt(raw)
    with changing(req, number, data) as (con, old, day, actor):
        if not con.execute("""UPDATE occupant_profiles SET ktp_encrypted=?,ktp_type=?
            WHERE room=? AND tenant=(SELECT tenant FROM rooms WHERE id=?)
            AND start=(SELECT start FROM rooms WHERE id=?)""",
            (encrypted,mime,number,number,number)).rowcount:
            raise HTTPException(409, "Registrasi penghuni terlebih dahulu.")
        log(con, actor, "Memperbarui foto identitas penghuni", number)
    return {}


@app.get("/api/management/occupants/{number}/ktp")
def read_ktp(number: int, req: Request, version: int | None = None):
    with authorized(req) as (con, _):
        room = occupant_room(con, number)
        if version is not None and version != room["version"]:
            raise HTTPException(409, "Data kamar telah berubah. Buka kembali detailnya.")
        row = con.execute("""SELECT ktp_encrypted,ktp_type FROM occupant_profiles
            WHERE room=? AND tenant=? AND start=?""",
            (number,room["tenant"],room["start"])).fetchone()
        if not row or not row["ktp_encrypted"]:
            raise HTTPException(404, "Foto tidak tersedia.")
        return Response(cipher().decrypt(row["ktp_encrypted"]), media_type=row["ktp_type"],
                        headers={"Content-Disposition": "attachment", "Cache-Control": "no-store"})


class CashflowEntry(Payload):
    request_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")
    day: date
    direction: Literal["income", "expense"]
    amount: int = Field(ge=1, le=1000000000000, strict=True)
    category: str = Field(min_length=1, max_length=80)
    description: str = Field(max_length=500)


def cashflow_period(start, end):
    if start is None or end is None:
        current = today()
        start = start or current.replace(day=1)
        end = end or current
    if not date(2000,1,1) <= start <= end <= date(2100,12,31):
        raise HTTPException(400, "Periode transaksi tidak valid.")
    return start.isoformat(), end.isoformat()


@app.get("/api/management/cashflow")
def list_cashflow(req: Request, start: date | None = None, end: date | None = None,
                  before: int = 0):
    start, end = cashflow_period(start, end)
    with authorized(req) as (con, _):
        totals = dict(con.execute("""SELECT
            COALESCE(SUM(CASE WHEN direction='income' THEN amount ELSE 0 END),0) AS income,
            COALESCE(SUM(CASE WHEN direction='expense' THEN amount ELSE 0 END),0) AS expense
            FROM cashflow WHERE day BETWEEN ? AND ?""", (start,end)).fetchone())
        rows = [dict(row) for row in con.execute("""SELECT id,day,direction,amount,category,description,actor,created_at FROM cashflow
            WHERE day BETWEEN ? AND ? AND (?=0 OR id<?)
            ORDER BY id DESC LIMIT 101""", (start,end,before,before))]
        return {"start":start,"end":end,**totals,"net":totals["income"]-totals["expense"],
                "entries":rows[:100],"next_before":rows[99]["id"] if len(rows)>100 else None}


@app.post("/api/management/cashflow")
def add_cashflow(data: CashflowEntry, req: Request):
    category = management_text(data.category)
    description = management_text(data.description)
    if not category or not date(2000,1,1) <= data.day <= date(2100,12,31):
        raise HTTPException(400, "Periksa kategori dan tanggal transaksi.")
    with authorized(req, write=True) as (con, user):
        values = (data.day.isoformat(), data.direction, data.amount, category, description)
        if data.request_id:
            previous = con.execute("""SELECT id,day,direction,amount,category,description FROM cashflow
                WHERE actor=? AND request_id=?""", (user["name"], data.request_id)).fetchone()
            if previous:
                if tuple(previous)[1:] != values:
                    raise HTTPException(409, "Transaksi sebelumnya tersimpan. Periksa daftar sebelum menambah transaksi.")
                return {"id": previous["id"]}
        entry = con.execute("""INSERT INTO cashflow(day,direction,amount,category,description,actor,created_at,request_id)
            VALUES(?,?,?,?,?,?,?,?)""", (*values, user["name"], int(time.time()), data.request_id))
        log(con,user["name"],f"Mencatat transaksi kas #{entry.lastrowid}")
        return {"id":entry.lastrowid}


def export_cashflow_data(req, start, end):
    start, end = cashflow_period(start, end)
    with authorized(req) as (con, _):
        name = con.execute("SELECT name FROM property_settings WHERE id=1").fetchone()[0]
        rows = [dict(row) for row in con.execute(
            "SELECT * FROM cashflow WHERE day BETWEEN ? AND ? ORDER BY day,id LIMIT 5001",
            (start,end))]
    if len(rows)>5000:
        raise HTTPException(413, "Pilih periode lebih pendek (maksimum 5000 transaksi).")
    income = sum(r["amount"] for r in rows if r["direction"]=="income")
    expense = sum(r["amount"] for r in rows if r["direction"]=="expense")
    return name,start,end,rows,income,expense


@app.get("/api/management/cashflow/export.xlsx")
def cashflow_excel(req: Request, start: date | None = None, end: date | None = None):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font
    name,start,end,rows,income,expense = export_cashflow_data(req,start,end)
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Cashflow")
    ws.freeze_panes = "A7"
    for key, width in zip("ABCDEF", (16,18,28,55,22,22)):
        ws.column_dimensions[key].width = width
    def append(values, heading=False):
        cells = []
        for value in values:
            cell = WriteOnlyCell(ws, value=value)
            if isinstance(value, str):
                cell.data_type = "s"  # Never evaluate user text as a formula.
            if isinstance(value, int):
                cell.number_format = "#,##0"
            if heading:
                cell.font = Font(bold=True)
            cells.append(cell)
        ws.append(cells)
    append([name])
    append(["Periode",start,end])
    append(["Pemasukan",income])
    append(["Pengeluaran",expense])
    append(["Arus kas bersih",income-expense])
    append(["Tanggal","Jenis","Kategori","Deskripsi","Nominal (Rp)","Pengguna"], heading=True)
    for r in rows:
        append([r["day"],"Pemasukan" if r["direction"]=="income" else "Pengeluaran",
                r["category"],r["description"],r["amount"],r["actor"]])
    ws.auto_filter.ref = f"A6:F{len(rows)+6}"
    out = BytesIO()
    wb.save(out)
    return Response(out.getvalue(),media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition":f'attachment; filename="cashflow-{start}-{end}.xlsx"'})


@app.get("/api/management/cashflow/export.pdf")
def cashflow_pdf(req: Request, start: date | None = None, end: date | None = None):
    from xml.sax.saxutils import escape
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import Paragraph
    name,start,end,rows,income,expense = export_cashflow_data(req,start,end)
    out = BytesIO()
    styles = getSampleStyleSheet()
    normal = styles["BodyText"]
    normal.fontSize = 8
    normal.leading = 11
    def p(value):
        return Paragraph(escape(str(value)),normal)
    def rp(value):
        return "Rp " + format(value,",").replace(",",".")
    # Render one row at a time. Keeping 30,000 Paragraph objects and a
    # LongTable in memory competes with the MQTT bridge on small VPS hosts.
    width, height = landscape(A4)
    canvas = Canvas(out, pagesize=(width, height))
    canvas.setTitle("Laporan arus kas")
    widths = (75, 75, 125, 245, 115, 105)
    left = (width - sum(widths)) / 2
    def page_header():
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(width-left, 20, f"Halaman {canvas.getPageNumber()}")
        y = height - 32
        for block in (Paragraph(escape(name), styles["Title"]),
                      Paragraph("Laporan arus kas", styles["Heading2"]),
                      p(f"Periode: {start} sampai {end}"),
                      p(f"Pemasukan: {rp(income)} | Pengeluaran: {rp(expense)} | Arus kas bersih: {rp(income-expense)}")):
            y -= block.wrap(sum(widths), y)[1]
            block.drawOn(canvas, left, y)
            y -= 5
        y -= 26
        canvas.setFillColor(colors.HexColor("#dce5e8"))
        canvas.rect(left, y, sum(widths), 22, fill=1, stroke=0)
        canvas.setFillColor(colors.black)
        canvas.setFont("Helvetica-Bold", 8)
        x = left
        for label, w in zip(("Tanggal","Jenis","Kategori","Deskripsi","Nominal","Pengguna"), widths):
            canvas.drawString(x+6, y+8, label)
            x += w
        return y

    y = page_header()
    for i, r in enumerate(rows):
        cells = [p(value) for value in (r["day"], "Pemasukan" if r["direction"]=="income" else "Pengeluaran",
                                        r["category"], r["description"], rp(r["amount"]), r["actor"])]
        heights = [cell.wrap(w-12, height)[1] for cell, w in zip(cells, widths)]
        row_height = max(heights) + 8
        if y - row_height < 36:
            canvas.showPage()
            y = page_header()
        if i % 2:
            canvas.setFillColor(colors.HexColor("#f3f5f6"))
            canvas.rect(left, y-row_height, sum(widths), row_height, fill=1, stroke=0)
        x = left
        for cell, w, h in zip(cells, widths, heights):
            cell.drawOn(canvas, x+6, y-4-h)
            x += w
        y -= row_height
    canvas.save()
    return Response(out.getvalue(),media_type="application/pdf",
                    headers={"Content-Disposition":f'attachment; filename="cashflow-{start}-{end}.pdf"'})


def ota_reauthenticate(req, password):
    attempt = throttle()
    with authorized(req, admin=True) as (_, user):
        if not matches(password, user["password"]):
            raise HTTPException(403, "Kata sandi tidak cocok.")
    forget_attempt(attempt)

app.include_router(ota_api.build_ota_router(authorized, ota_reauthenticate))
app.mount("/", StaticFiles(directory=WEB, html=True))
