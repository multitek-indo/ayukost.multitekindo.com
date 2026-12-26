import hashlib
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
    con = sqlite3.connect(f"file:{ROOT / 'ayukost.sqlite3'}?mode=rw", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        with con:
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield con
    finally:
        con.close()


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
            action = {"grace": "Masa kompensasi dimulai", "off": "Listrik terputus sesuai jadwal",
                      "active": "Listrik aktif sesuai jadwal", "planned": "Menunggu tanggal masuk"}
            log(con, "Sistem", action[state], row["id"])
            con.execute("UPDATE rooms SET last_state=?,version=version+1 WHERE id=?", (state, row["id"]))


if __name__ == "__main__":
    import getpass
    import sys
    if sys.argv[1:] != ["init"]:
        sys.exit("Gunakan python storage.py init")
    pwd = getpass.getpass("Kata sandi awal admin (12–128 karakter): ")
    if pwd != getpass.getpass("Ulangi kata sandi: "):
        sys.exit("Kata sandi tidak sama.")
    init(pwd)
    print("Akun admin dan 60 kamar telah dibuat.")
