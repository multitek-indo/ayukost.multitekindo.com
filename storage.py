import hashlib
import logging
import hmac
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from cryptography.fernet import Fernet

from billing import ROOM_COUNT, details

ROOT = Path(os.getenv("AYUKOST_DATA", "data")).resolve()
password_lock = threading.Lock()
write_lock = threading.Lock()
logger = logging.getLogger("uvicorn.error")
DB_TIMEOUT = 5


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    # Bound concurrent memory use on a shared VPS.
    with password_lock:
        key = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=32768,
                             r=8, p=3, maxmem=64 * 1024 * 1024)
    return salt + "." + key.hex()


def matches(password, saved):
    return hmac.compare_digest(password_hash(password, saved.split(".")[0]), saved)


def cipher():
    return Fernet((ROOT / "broker.key").read_bytes())


@contextmanager
def db(write=False):
    acquired = False
    con = None
    started = time.monotonic()
    transaction_started = None

    try:
        if write:
            acquired = write_lock.acquire(timeout=DB_TIMEOUT)
            if not acquired:
                raise sqlite3.OperationalError(
                    "database write queue timeout"
                )

        con = sqlite3.connect(
            (ROOT / "ayukost.sqlite3").as_uri() + "?mode=rw",
            uri=True,
            timeout=DB_TIMEOUT
        )

        con.row_factory = sqlite3.Row

        with con:
            con.execute(
                "BEGIN IMMEDIATE" if write else "BEGIN"
            )
            transaction_started = time.monotonic()
            yield con

    finally:
        try:
            if con is not None:
                con.close()
        finally:
            if acquired:
                write_lock.release()

        if write:
            elapsed = time.monotonic() - started
            if elapsed >= 1:
                duration = (
                    time.monotonic() - transaction_started
                    if transaction_started is not None else 0
                )
                logger.warning(
                    "Slow database write: total=%.3fs transaction=%.3fs",
                    elapsed, duration
                )


def log(con, who, action, room=None):
    con.execute("INSERT INTO events(at,actor,action,room) VALUES(?,?,?,?)",
                (int(time.time()), who, action, room))


def init(password):
    if not 12 <= len(password) <= 128:
        raise ValueError("Gunakan 12–128 karakter untuk kata sandi awal.")
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = ROOT / "ayukost.sqlite3"
    path.touch(mode=0o600, exist_ok=False)
    with (ROOT / "broker.key").open("xb") as key:
        key.write(Fernet.generate_key())
    with db(True) as con:
        con.executescript("""
        PRAGMA journal_mode=WAL;
        BEGIN IMMEDIATE;
        CREATE TABLE users (
            name TEXT PRIMARY KEY, password TEXT NOT NULL, admin INTEGER DEFAULT 0,
            enabled INTEGER DEFAULT 1, palette TEXT DEFAULT 'jade', mode TEXT DEFAULT 'light'
        );
        CREATE TABLE sessions (token TEXT PRIMARY KEY, username TEXT, expires INTEGER);
        CREATE TABLE rooms (
            id INTEGER PRIMARY KEY, tenant TEXT DEFAULT '', start TEXT, grace INTEGER DEFAULT 0,
            paid INTEGER DEFAULT 0, version INTEGER DEFAULT 0, last_state TEXT DEFAULT 'empty',
            sample INTEGER DEFAULT 0
        );
        CREATE TABLE events (id INTEGER PRIMARY KEY, at INTEGER, actor TEXT, action TEXT, room INTEGER);
        CREATE TABLE broker (
            id INTEGER PRIMARY KEY CHECK(id=1), host TEXT DEFAULT '', port INTEGER DEFAULT 8883,
            username TEXT DEFAULT '', secret BLOB, tls INTEGER DEFAULT 1
        );
        INSERT INTO broker(id) VALUES (1);
        """)
        con.execute("INSERT INTO users(name,password,admin) VALUES('admin',?,1)",
                    (password_hash(password),))
        con.executemany("INSERT INTO rooms(id) VALUES(?)", ((i,) for i in range(1, ROOM_COUNT + 1)))
        log(con, "Sistem", "Simulasi 60 kamar disiapkan")


def sync(con, day):
    """Reconcile after midnight or downtime without emitting any network command."""
    for row in con.execute("SELECT * FROM rooms WHERE start IS NOT NULL").fetchall():
        state = details(row, day)["state"]
        if state != row["last_state"]:
            action = {"grace": "Masa kompensasi dimulai", "off": "Target terputus sesuai jadwal",
                      "active": "Target aktif sesuai jadwal", "planned": "Menunggu tanggal masuk"}
            log(con, "Sistem", action[state], row["id"])
            con.execute("UPDATE rooms SET last_state=?,version=version+1 WHERE id=?", (state, row["id"]))


def migrate():
    """Add fields in place to legacy installations. An old saved broker stays paused."""
    with db(True) as con:
        for table, name, sql_type in [
            ("users", "reset_until", "INTEGER DEFAULT 0"),
            ("users", "reset_digest", "TEXT"),
            ("broker", "active", "INTEGER DEFAULT 0"),
            ("broker", "revision", "INTEGER DEFAULT 0"),
        ]:
            if name not in {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")
        con.execute("""CREATE TABLE IF NOT EXISTS reset_config (
            id INTEGER PRIMARY KEY CHECK(id=1), password TEXT NOT NULL)""")
        con.execute("""CREATE TABLE IF NOT EXISTS devices (
            room INTEGER PRIMARY KEY REFERENCES rooms(id), automatic INTEGER DEFAULT 0,
            host TEXT DEFAULT '', port INTEGER DEFAULT 8883, username TEXT DEFAULT '',
            secret BLOB, tls INTEGER DEFAULT 1, revision INTEGER DEFAULT 0)""")
        for name, declaration in (("first_reply_at", "INTEGER NOT NULL DEFAULT 0"),
                                  ("control_version", "INTEGER NOT NULL DEFAULT 0"),
                                  ("bound_board", "TEXT NOT NULL DEFAULT ''")):
            if name not in {r["name"] for r in con.execute("PRAGMA table_info(devices)")}:
                con.execute(f"ALTER TABLE devices ADD COLUMN {name} {declaration}")
        con.execute("""CREATE TABLE IF NOT EXISTS firmware_inventory (
            room INTEGER PRIMARY KEY REFERENCES rooms(id),
            board TEXT NOT NULL, version TEXT NOT NULL, seen INTEGER NOT NULL)""")
        # Management data is isolated from billing and MQTT configuration.
        con.execute("""CREATE TABLE IF NOT EXISTS property_settings (
            id INTEGER PRIMARY KEY CHECK(id=1), name TEXT NOT NULL)""")
        con.execute("INSERT OR IGNORE INTO property_settings VALUES(1,'Ayu Kost')")
        con.execute("""CREATE TABLE IF NOT EXISTS room_locations (
            room INTEGER PRIMARY KEY REFERENCES rooms(id), label TEXT NOT NULL)""")
        con.execute("""CREATE TABLE IF NOT EXISTS occupant_profiles (
            room INTEGER PRIMARY KEY REFERENCES rooms(id),
            tenant TEXT NOT NULL, start TEXT NOT NULL,
            phone TEXT NOT NULL, address TEXT NOT NULL,
            family_name TEXT NOT NULL, family_phone TEXT NOT NULL,
            ktp_encrypted BLOB, ktp_type TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS cashflow (
            id INTEGER PRIMARY KEY, day TEXT NOT NULL,
            direction TEXT NOT NULL CHECK(direction IN ('income','expense')),
            amount INTEGER NOT NULL CHECK(amount > 0),
            category TEXT NOT NULL, description TEXT NOT NULL,
            actor TEXT NOT NULL, created_at INTEGER NOT NULL)""")
        con.execute("CREATE INDEX IF NOT EXISTS cashflow_day ON cashflow(day,id)")
        if "request_id" not in {r["name"] for r in con.execute("PRAGMA table_info(cashflow)")}:
            con.execute("ALTER TABLE cashflow ADD COLUMN request_id TEXT")
        con.execute("""CREATE UNIQUE INDEX IF NOT EXISTS cashflow_request
                       ON cashflow(actor,request_id) WHERE request_id IS NOT NULL""")
        con.execute("INSERT OR IGNORE INTO devices(room) SELECT id FROM rooms")
        if con.execute("SELECT count(*) FROM devices").fetchone()[0] != ROOM_COUNT:
            raise RuntimeError("Jumlah perangkat tidak sesuai dengan kamar")


def set_reset_default(password):
    if not 12 <= len(password) <= 128:
        raise ValueError("Panjang kata sandi reset harus 12–128 karakter.")
    hashed = password_hash(password)
    with db(True) as con:
        con.execute("INSERT OR REPLACE INTO reset_config VALUES(1,?)", (hashed,))
        con.execute("UPDATE users SET reset_until=1,reset_digest=NULL WHERE reset_until>0")


if __name__ == "__main__":
    import getpass
    import sys
    if sys.argv[1:] == ["upgrade"]:
        migrate()
        with db() as con:
            configured = con.execute("SELECT 1 FROM reset_config WHERE id=1").fetchone()
        if configured:
            sys.exit(0)
    if sys.argv[1:] in (["reset-default"], ["upgrade"]):
        temporary = getpass.getpass("Password sementara untuk reset pengguna: ")
        if temporary != getpass.getpass("Ulangi password sementara: "):
            sys.exit("Kata sandi tidak sama.")
        migrate()
        set_reset_default(temporary)
        sys.exit(0)
    if sys.argv[1:] != ["init"]:
        sys.exit("Gunakan python storage.py init, upgrade atau reset-default")
    pwd = getpass.getpass("Kata sandi awal admin (12–128 karakter): ")
    if pwd != getpass.getpass("Ulangi kata sandi: "):
        sys.exit("Kata sandi tidak sama.")
    init(pwd)
    print("Akun admin dan 60 kamar telah dibuat.")
