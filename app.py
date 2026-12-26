import asyncio
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections import deque
from contextlib import asynccontextmanager, contextmanager, suppress
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

import samples
from billing import details, today
from storage import cipher, db, digest, log, matches, password_hash, sync

COOKIE = "ayukost_session"
LIFETIME = 8 * 3600
SECURE = os.getenv("AYUKOST_HTTPS") == "1"
HOSTS = os.getenv("AYUKOST_HOSTS", "127.0.0.1,localhost").split(",")
WEB = Path(__file__).parent / "web"
logger = logging.getLogger("uvicorn.error")


def reconcile():
    with db(True) as con:
        sync(con, today())
        con.execute("DELETE FROM sessions WHERE expires<=?", (int(time.time()),))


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
    reconcile()
    task = asyncio.create_task(tick())
    try:
        yield
    finally:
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
    if req.method not in ("GET", "HEAD"):
        origin = req.headers.get("origin")
        if (req.headers.get("x-ayukost") != "1" or
                (origin and origin != ("https://" if SECURE else "http://") + host)):
            return error(403, "Permintaan tidak diizinkan.")
        size = req.headers.get("content-length", "")
        if not size.isdecimal() or len(size) > 5 or int(size) > 8192:
            return error(413, "Permintaan terlalu besar.")
        if req.headers.get("content-type", "").split(";")[0] != "application/json":
            return error(415, "Format permintaan tidak sesuai.")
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
    return error(422, "Periksa isian, rentang tanggal, dan panjang kata sandi.")


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(Payload):
    username: str = Field(pattern=r"^[A-Za-z0-9._-]{3,32}$")
    password: str = Field(min_length=1, max_length=128)


class Password(Payload):
    old: str = Field(min_length=1, max_length=128)
    new: str = Field(min_length=12, max_length=128)


class Version(Payload):
    version: int = Field(ge=0, strict=True)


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


class Broker(Payload):
    host: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}$")
    port: int = Field(ge=1, le=65535, strict=True)
    username: str = Field(max_length=128)
    password: str = Field(max_length=512)
    tls: bool


def me(user):
    return dict(name=user["name"], admin=bool(user["admin"]), palette=user["palette"], mode=user["mode"])


@contextmanager
def authorized(req, *, write=False, admin=False):
    with db(write) as con:
        user = con.execute("""SELECT users.* FROM users JOIN sessions ON name=username
                              WHERE enabled=1 AND token=? AND expires>?""",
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
    return {"service": "ayukost", "mode": "simulation"}


@app.post("/api/login")
def login(data: Credentials, response: Response, req: Request):
    attempt = throttle()
    with db() as con:
        user = con.execute("SELECT * FROM users WHERE name=?", (data.username.lower(),)).fetchone()
    valid = matches(data.password, user["password"] if user else "00" * 16 + "." + "00" * 64)
    if not user or not valid or not user["enabled"]:
        raise HTTPException(401, "Nama pengguna atau kata sandi salah, atau akun nonaktif.")
    token = secrets.token_urlsafe(32)
    with db(True) as con:
        current = con.execute("SELECT * FROM users WHERE name=? AND enabled=1 AND password=?",
                              (user["name"], user["password"])).fetchone()
        if not current:
            raise HTTPException(401, "Akun berubah. Silakan masuk kembali.")
        con.execute("DELETE FROM sessions WHERE token=?", (digest(req.cookies.get(COOKIE, "")),))
        con.execute("INSERT INTO sessions VALUES(?,?,?)",
                    (digest(token), user["name"], int(time.time()) + LIFETIME))
    forget_attempt(attempt)
    response.set_cookie(COOKIE, token, max_age=LIFETIME, httponly=True, secure=SECURE, samesite="strict")
    return me(current)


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
        return dict(user=me(user), today=day, now=int(time.time()), rooms=rooms, events=events)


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
        new = details(dict(start=str(data.start), paid=data.paid, grace=data.grace), day)
        label = "Mengubah sewa" if old["start"] else "Menambah penghuni"
        if old["sample"]:
            label += " (contoh)"
        log(con, actor, f"{label} · tempo {new['due']} · kompensasi {data.grace} hari · putus {new['cutoff']}", number)
    return {}


@app.post("/api/rooms/{number}/extend")
def extend(number: int, data: Version, req: Request):
    with changing(req, number, data) as (con, old, day, actor):
        if not old["start"] or old["paid"] >= 1200:
            raise HTTPException(400, "Periode ini tidak dapat diperpanjang.")
        con.execute("UPDATE rooms SET paid=paid+1 WHERE id=?", (number,))
        log(con, actor, f"Pembayaran dikonfirmasi · tempo {old['due']} → {old['next_due']}", number)
        return {"due": old["next_due"], "cutoff": old["next_cutoff"]}


@app.post("/api/rooms/{number}/end")
def end(number: int, data: Version, req: Request):
    with changing(req, number, data) as (con, old, _, actor):
        if not old["start"]:
            raise HTTPException(400, "Kamar sudah kosong.")
        con.execute("UPDATE rooms SET tenant='',start=NULL,grace=0,paid=0,sample=0 WHERE id=?", (number,))
        log(con, actor, "Mengakhiri sewa dan mengosongkan kamar", number)
    return {}


@app.post("/api/samples/{action}")
def sample_rooms(action: Literal["load", "clear"], req: Request):
    with authorized(req, write=True, admin=True) as (con, user):
        if action == "load":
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
        return [dict(row) for row in con.execute("SELECT name,enabled,admin FROM users ORDER BY admin DESC,name")]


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
        return dict(con.execute("SELECT host,port,username,tls,secret IS NOT NULL AS saved FROM broker").fetchone())


@app.put("/api/mqtt")
def save_broker(data: Broker, req: Request):
    with authorized(req, write=True, admin=True) as (con, user):
        current = con.execute("SELECT * FROM broker").fetchone()
        if not data.tls and data.password:
            raise HTTPException(400, "Aktifkan TLS untuk menyimpan kata sandi.")
        secret = cipher().encrypt(data.password.encode()) if data.password else None
        same = all(current[k] == getattr(data, k) for k in ("host", "port", "username", "tls"))
        if not secret and current["secret"]:
            if not same:
                raise HTTPException(400, "Isi ulang kata sandi saat tujuan berubah atau hapus konfigurasi lama.")
            secret = current["secret"]
        con.execute("UPDATE broker SET host=?,port=?,username=?,tls=?,secret=?",
                    (data.host, data.port, data.username, int(data.tls), secret))
        log(con, user["name"], "Menyimpan konfigurasi MQTT")
    return {}


@app.delete("/api/mqtt")
def clear_broker(req: Request):
    with authorized(req, write=True, admin=True) as (con, user):
        con.execute("INSERT OR REPLACE INTO broker(id) VALUES(1)")
        log(con, user["name"], "Menghapus konfigurasi MQTT")
    return {}


app.mount("/", StaticFiles(directory=WEB, html=True))
