#!/usr/bin/env bash
# Upgrade a running AyuKost installation. The old runtime and unit remain recoverable.
set -Eeuo pipefail
umask 022
cd -- "$(dirname -- "$0")/.."
APP=/opt/ayukost
DATA=/var/lib/ayukost
UNIT=/etc/systemd/system/ayukost.service
BACK=/var/backups/ayukost
GUARD="$UNIT.d/90-ayukost-monitor-only.conf"
guard_text=$'[Service]\nEnvironment=AYUKOST_MONITOR_ONLY=1'
preproduction=0
check_only=0
fail() { printf 'Batal. %s\n' "$*" >&2; exit 1; }
[[ $EUID == 0 ]] || fail 'Jalankan sebagai root.'
[[ -f "$UNIT" && -f "$DATA/ayukost.sqlite3" && -f "$DATA/broker.key" ]] || fail 'Instalasi awal tidak ditemukan.'
exec 9>/run/lock/ayukost-upgrade.lock
flock -n 9 || fail 'Pembaruan lain sedang berjalan.'
health() {
    local expected=$1
    for i in {1..25}; do
        if systemctl is-active --quiet ayukost.service &&
           curl -fsS --noproxy '*' --max-time 2 http://127.0.0.1:18960/api/health 2>/dev/null |
           grep -Fq "$expected"; then return 0; fi
        sleep 1
    done
    return 1
}
check_monitor() {
    [[ $preproduction == 1 ]] || return 0
    runuser -u ayukost -- python3 -I - <<'PYCODE'
import sqlite3
with sqlite3.connect("file:/var/lib/ayukost/ayukost.sqlite3?mode=ro", uri=True) as con:
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='devices'").fetchone():
        if con.execute("SELECT 1 FROM devices WHERE automatic=1").fetchone():
            raise SystemExit("Ada kamar otomatis. Tinjau dan hentikan otomatisasi secara terencana dahulu.")
PYCODE
}
start_runtime() {
    # An intentional cutover and its rollback can share the unit's start
    # budget. Only retry a rate-limited start, once, on this unit alone.
    if systemctl start ayukost.service; then return 0; fi
    [[ $(systemctl show ayukost.service --property=Result --value) == start-limit-hit ]] || return 1
    echo 'Batas start ayukost.service tercapai. Satu percobaan ulang saat pergantian versi.'
    systemctl reset-failed ayukost.service
    systemctl start ayukost.service
}
restore() {
    local dir=$1
    [[ "$dir" =~ ^/opt/ayukost-backup[.][A-Za-z0-9]{8}$ && -f "$dir/unit" && -f "$dir/runtime/app.py" ]] ||
        fail 'Salinan aplikasi sebelumnya tidak tersedia.'
    systemctl stop ayukost.service
    if [[ -e "$APP" || -L "$APP" ]]; then mv -T "$APP" "$dir/replaced"; fi
    mv -T "$dir/runtime" "$APP"
    install -m 0644 "$dir/unit" "$UNIT"
    if [[ -f "$dir/guard-created" && -f "$GUARD" && $(cat "$GUARD") == "$guard_text" ]]; then
        rm -- "$GUARD"
    fi
    systemctl daemon-reload
    start_runtime
    health '"service":"ayukost"' || fail 'Periksa journalctl -u ayukost.service -n 50'
    echo 'Versi sebelumnya aktif. Database dan kunci dipertahankan.'
}
if [[ ${1:-} == --rollback || ${1:-} == --rollback-r03 || ${1:-} == --rollback-r04 || ${1:-} == --rollback-r05 || ${1:-} == --rollback-ota-lab ]]; then
    [[ $# == 1 && -f "$BACK/last-runtime" ]] || fail 'Tidak ada checkpoint.'
    previous=$(cat "$BACK/last-runtime")
    if [[ $1 != --rollback ]]; then
        expected_version=1.2.4
        if [[ $1 == --rollback-ota-lab ]]; then expected_version=1.3.0-lab; fi
        if [[ $1 == --rollback-r03 ]]; then expected_version=1.2.3; fi
        if [[ $1 == --rollback-r05 ]]; then expected_version=1.2.5; fi
        [[ -f "$previous/to-release" && $(cat "$previous/to-release") == "$(realpath "$APP")" ]] &&
            grep -Fxq "VERSION = \"$expected_version\"" "$APP/app.py" ||
            fail "Checkpoint tidak cocok dengan runtime $expected_version yang sedang terpasang."
        preproduction=1
        check_monitor
    fi
    restore "$previous"
    exit
fi
if [[ ${1:-} == --check ]]; then
    shift
    check_only=1
    preproduction=1
fi
if [[ ${1:-} == --preproduction ]]; then
    shift
    preproduction=1
fi
if [[ -e "$GUARD" || -L "$GUARD" ]]; then
    [[ ! -L "$GUARD" && -f "$GUARD" && $(cat "$GUARD") == "$guard_text" ]] ||
        fail 'Periksa konfigurasi mode pantau di systemd.'
    preproduction=1
fi
[[ $# == 0 && ( $check_only == 1 || -t 0 ) ]] || fail 'Gunakan terminal interaktif untuk pembaruan.'
[[ -f "$APP/app.py" && -x "$APP/.venv/bin/python" ]] || fail 'Runtime lama tidak lengkap.'
systemctl is-active --quiet ayukost.service || fail 'Pastikan layanan lama berjalan.'
[[ $(realpath .) != "$(realpath "$APP")" ]] || fail 'Jalankan dari checkout Git.'
python3 -c 'import sys, ensurepip, sqlite3, hashlib; assert sys.version_info >= (3,11) and hasattr(hashlib,"scrypt")' ||
    fail 'Perlu Python >= 3.11, python3-venv, sqlite3 dan scrypt.'
check_monitor
if [[ $preproduction == 1 ]]; then
    health '"service":"ayukost"' || fail 'Layanan lama tidak menjawab.'
    runuser -u ayukost -- "$APP/.venv/bin/python" -I - <<'PREFLIGHT'
from pathlib import Path
import sqlite3
from cryptography.fernet import Fernet
root = Path("/var/lib/ayukost")
key = Fernet((root / "broker.key").read_bytes())
with sqlite3.connect((root / "ayukost.sqlite3").as_uri()+"?mode=ro", uri=True) as con:
    if con.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise SystemExit("Integritas SQLite gagal.")
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"rooms", "users", "broker", "sessions", "events"} <= tables:
        raise SystemExit("Skema AyuKost tidak lengkap.")
    for table, col in (("rooms", "id"), ("devices", "room")):
        if table in tables and [r[0] for r in con.execute(f"SELECT {col} FROM {table} ORDER BY 1")] != list(range(1,61)):
            raise SystemExit("Periksa ID kamar dan perangkat.")
    for table, col in (("broker","secret"), ("devices","secret"), ("occupant_profiles","ktp_encrypted")):
        if table in tables and col in {r[1] for r in con.execute(f"PRAGMA table_info({table})")}:
            for row in con.execute(f"SELECT {col} FROM {table} WHERE {col} IS NOT NULL"):
                key.decrypt(row[0])
    print("PASS SQLite, kunci dan jumlah kamar. AUTO tersimpan 0.")
PREFLIGHT
fi
if [[ $check_only == 1 ]]; then
    echo 'Pemeriksaan selesai. Tidak ada restart atau migrasi.'
    exit
fi
release=$(mktemp -d /opt/ayukost-release.XXXXXXXX)
backup=$(mktemp -d /opt/ayukost-backup.XXXXXXXX)
switched=0
stopped=0
finish() {
    local code=$?
    trap - EXIT
    if [[ $code != 0 ]]; then
        if [[ $switched == 1 ]]; then
            echo 'Pembaruan gagal. Memulihkan unit dan runtime sebelumnya.' >&2
            restore "$backup"
        elif [[ $stopped == 1 ]]; then
            start_runtime
        fi
        if [[ $switched == 0 && "$release" == /opt/ayukost-release.???????? ]]; then
            rm -rf -- "$release"
            rm -f -- "$backup/unit" "$backup/to-release"
            rmdir "$backup" || true
        fi
    fi
    exit "$code"
}
trap finish EXIT
install -m 0644 app.py bench_commands.py billing.py samples.py storage.py mqtt_service.py manual_control.py ota_api.py ota_service.py ota_jobs.py ota_repository.py ota_releases.py ota_signing.py ota_key_provision.py ota_signer_service.py esp_simulator.py requirements.txt "$release/"
install -d -m 0755 "$release/web"
install -m 0644 web/* "$release/web/"
python3 -m venv "$release/.venv"
# Cache wheels outside the disposable runtime. Resolve dependencies offline first.
WHEELS=/var/cache/ayukost/wheels
install -d -m 0700 /var/cache/ayukost "$WHEELS"
[[ ! -L /var/cache/ayukost && ! -L "$WHEELS" ]] || fail 'Cache wheel tidak valid.'
[[ $(stat -c '%u:%a' /var/cache/ayukost) == 0:700 && $(stat -c '%u:%a' "$WHEELS") == 0:700 ]] ||
    fail 'Cache wheel harus dimiliki root dan privat.'
pip_args=(--disable-pip-version-check --only-binary=:all:)
if ! "$release/.venv/bin/python" -m pip install "${pip_args[@]}" --no-index --find-links "$WHEELS" -r "$release/requirements.txt"; then
    echo 'Cache belum lengkap. Mengunduh dependency sebelum pergantian runtime.'
    "$release/.venv/bin/python" -m pip download "${pip_args[@]}" --find-links "$WHEELS" --dest "$WHEELS" -r "$release/requirements.txt"
    "$release/.venv/bin/python" -m pip install "${pip_args[@]}" --no-index --find-links "$WHEELS" -r "$release/requirements.txt"
fi
"$release/.venv/bin/python" -m pip check
chmod 0755 "$release"
install -m 0644 "$UNIT" "$backup/unit"
printf '%s\n' "$release" > "$backup/to-release"
bash deploy/backup.sh
(
    cd "$release"
    runuser -u ayukost -- env AYUKOST_DATA="$DATA" .venv/bin/python -B -c 'import app, aiomqtt, PIL.Image, openpyxl, reportlab; app.cipher()'
    # Only additive migration while the existing service is still running.
    runuser -u ayukost -- env AYUKOST_DATA="$DATA" .venv/bin/python -B storage.py upgrade
)
systemctl stop ayukost.service
stopped=1
check_monitor
# A relative symlink would break after mv into the backup directory.
if [[ -L "$APP" && $(readlink "$APP") != /* ]]; then
    ln -s "$(realpath "$APP")" "$backup/runtime"
    unlink "$APP"
else
    mv -T "$APP" "$backup/runtime"
fi
switched=1
ln -s "$release" "$APP"
install -m 0644 deploy/ayukost.service "$UNIT"
if [[ $preproduction == 1 && ! -e "$GUARD" ]]; then
    mkdir -p "$UNIT.d"
    touch "$backup/guard-created"
    printf '%s\n' "$guard_text" > "$GUARD"
fi
systemctl daemon-reload
start_runtime
health '"version":"1.3.0-lab"' || fail 'Pemeriksaan HTTP gagal.'
if [[ $preproduction == 1 ]]; then
    health '"monitor_only":true' || fail 'Pengunci pra-produksi tidak aktif.'
fi
curl -fsS --noproxy '*' --max-time 5 http://127.0.0.1:18960/api/health
echo
printf '%s\n' "$backup" > "$BACK/last-runtime.new"
mv -T "$BACK/last-runtime.new" "$BACK/last-runtime"
echo 'AyuKost 1.3.0-lab aktif. Drop-in systemd termasuk Cloudflare dipertahankan.'
echo "Checkpoint runtime tersimpan di $backup"
if [[ $preproduction == 0 && ${AYUKOST_SETUP_SIGNER:-0} == 1 ]]; then
    # Runtime checkpoint is already durable. Signer failure must not roll back normal control.
    if ! bash deploy/setup-signer.sh; then
        echo 'Signer setup gagal; runtime utama tetap aktif. Periksa konfigurasi signer.' >&2
    fi
fi
