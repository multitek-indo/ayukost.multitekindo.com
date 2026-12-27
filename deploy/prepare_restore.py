"""Verify a trusted V1.2 backup and prepare a *new* offline data directory."""
import argparse
import hashlib
import os
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import tempfile

from cryptography.fernet import Fernet, InvalidToken


def checksum(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def prepare(source, destination):
    if destination.exists() or destination.is_symlink():
        raise ValueError("Tujuan harus berupa direktori baru.")
    names = ("ayukost.sqlite3", "broker.key")
    if any((source / name).is_symlink() or not (source / name).is_file()
           for name in (*names, "SHA256SUMS")):
        raise ValueError("Berkas cadangan tidak lengkap.")
    if any(source.glob("ayukost.sqlite3-*")):
        raise ValueError("Gunakan snapshot backup.sh yang bersih, tanpa WAL atau journal.")
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp) / "data"
        staged.mkdir(mode=0o700)
        for name in names:
            target = staged / name
            shutil.copyfile(source / name, target)
            target.chmod(0o600)
        manifest = "".join(f"{checksum(staged/name)}  {name}\n" for name in names)
        if manifest != (source / "SHA256SUMS").read_text():
            raise ValueError("Checksum tidak sesuai.")
        key = Fernet((staged / "broker.key").read_bytes())
        with closing(sqlite3.connect(staged / "ayukost.sqlite3")) as con:
            if con.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Integritas SQLite gagal.")
            if con.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Relasi data tidak lengkap.")
            for table, column in (("rooms", "id"), ("devices", "room")):
                ids = [r[0] for r in con.execute(f"SELECT {column} FROM {table} ORDER BY 1")]
                if ids != list(range(1, 61)):
                    raise ValueError("Periksa pemetaan 60 kamar dan perangkat.")
            if not con.execute("SELECT 1 FROM users WHERE enabled=1 AND admin=1 AND reset_until=0").fetchone():
                raise ValueError("Tidak ada admin aktif.")
            for table, field in (("broker", "secret"), ("devices", "secret"),
                                 ("occupant_profiles", "ktp_encrypted")):
                for (value,) in con.execute(f"SELECT {field} FROM {table} WHERE {field} IS NOT NULL"):
                    key.decrypt(value)
            counts = {table: con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                      for table in ("rooms", "devices", "users", "occupant_profiles", "cashflow")}
            with con:
                con.execute("DELETE FROM sessions")
                con.execute("UPDATE users SET reset_until=1, reset_digest=NULL WHERE reset_until>0")
                con.execute("UPDATE devices SET automatic=0")
            if con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                raise ValueError("Checkpoint SQLite gagal.")
        # Publish only after all checks. Never open the live service database.
        staged.rename(destination)
        return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        print("Snapshot siap, otomatisasi nonaktif.", prepare(args.snapshot, args.output))
    except InvalidToken:
        parser.error("Kunci tidak cocok atau data terenkripsi rusak.")
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))
