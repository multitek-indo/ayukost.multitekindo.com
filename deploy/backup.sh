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
printf 'Salinan lokal tersimpan di %s\n' "$destination"
