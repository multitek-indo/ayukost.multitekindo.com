#!/usr/bin/env bash
# Local consistency snapshot. Does not stop the service or copy live WAL files.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 ]] || { echo 'Jalankan dengan sudo.' >&2; exit 1; }
data=/var/lib/ayukost
[[ -f "$data/ayukost.sqlite3" && -f "$data/broker.key" ]] || { echo 'Instalasi tidak lengkap.' >&2; exit 1; }
install -d -m 0700 /var/backups/ayukost
destination=$(mktemp -d "/var/backups/ayukost/$(date -u +%Y%m%d-%H%M%S)-XXXXXX")
python3 -I - "$destination" <<'PY'
import pathlib
import sqlite3
import sys
from contextlib import closing

out = pathlib.Path(sys.argv[1])
with closing(sqlite3.connect("file:/var/lib/ayukost/ayukost.sqlite3?mode=ro", uri=True)) as src:
    with closing(sqlite3.connect(out / "ayukost.sqlite3")) as dst:
        src.backup(dst, pages=128)
        # A restored snapshot must never reactivate earlier sign-ins.
        dst.execute("DELETE FROM sessions")
        dst.commit()
        if dst.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            sys.exit("Pemeriksaan integritas gagal.")
PY
install -m 0600 "$data/broker.key" "$destination/broker.key"
(
    cd "$destination"
    sha256sum ayukost.sqlite3 broker.key > SHA256SUMS
)
# Published releases are immutable and atomically renamed into place.
# Exclude transient upload staging and never copy a signing private key.
python3 -I - "$data" "$destination" <<'PYREPO'
import hashlib
import os
import pathlib
import re
import shutil
import stat
import sys

source = pathlib.Path(sys.argv[1]) / "firmware-repository"
out = pathlib.Path(sys.argv[2])
def copy_regular(src, dst, limit):
    fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise ValueError("Invalid repository file")
        with dst.open("xb") as target:
            shutil.copyfileobj(f, target)
    with dst.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    with (out / "SHA256SUMS").open("a") as checksums:
        checksums.write(f"{digest}  {dst.relative_to(out)}\\n")

if source.exists():
    if source.is_symlink() or not source.is_dir():
        raise ValueError("Invalid repository root")
    dest = out / source.name
    dest.mkdir(mode=0o700)
    if (source / "public.pem").exists():
        copy_regular(source / "public.pem", dest / "public.pem", 2048)
    releases = source / "releases"
    if releases.exists():
        if releases.is_symlink() or not releases.is_dir():
            raise ValueError("Invalid releases directory")
        (dest / "releases").mkdir(mode=0o700)
        for entry in sorted(releases.iterdir()):
            if not re.fullmatch(r"ayukost-[0-9]+\\.[0-9]+\\.[0-9]+", entry.name):
                continue
            if entry.is_symlink() or not entry.is_dir():
                raise ValueError("Invalid release directory")
            target = dest / "releases" / entry.name
            target.mkdir(mode=0o700)
            for name, limit in (("firmware.bin", 16777216), ("manifest.json", 512), ("manifest.sig", 72)):
                copy_regular(entry / name, target / name, limit)
PYREPO
(
    cd "$destination"
    sha256sum -c SHA256SUMS
)
printf 'Salinan lokal tersimpan di %s\n' "$destination"
