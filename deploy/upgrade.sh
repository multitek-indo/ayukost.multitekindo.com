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
restore() {
    local dir=$1
    [[ "$dir" == /opt/ayukost-backup.* && -f "$dir/unit" && -f "$dir/runtime/app.py" ]] ||
        fail 'Salinan aplikasi sebelumnya tidak tersedia.'
    systemctl stop ayukost.service
    if [[ -e "$APP" || -L "$APP" ]]; then mv -T "$APP" "$dir/replaced"; fi
    mv -T "$dir/runtime" "$APP"
    install -m 0644 "$dir/unit" "$UNIT"
    if [[ -f "$dir/guard-created" && -f "$GUARD" && $(cat "$GUARD") == "$guard_text" ]]; then
        rm -- "$GUARD"
    fi
    systemctl daemon-reload
    systemctl start ayukost.service
    health '"service":"ayukost"' || fail 'Periksa journalctl -u ayukost.service -n 50'
    echo 'Versi sebelumnya aktif. Database dan kunci dipertahankan.'
}
if [[ ${1:-} == --rollback ]]; then
    [[ -f "$BACK/last-runtime" ]] || fail 'Tidak ada checkpoint.'
    restore "$(cat "$BACK/last-runtime")"
    exit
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
[[ $# == 0 && -t 0 ]] || fail 'Gunakan terminal interaktif untuk pembaruan.'
[[ -f "$APP/app.py" && -x "$APP/.venv/bin/python" ]] || fail 'Runtime lama tidak lengkap.'
systemctl is-active --quiet ayukost.service || fail 'Pastikan layanan lama berjalan.'
[[ $(realpath .) != "$(realpath "$APP")" ]] || fail 'Jalankan dari checkout Git.'
python3 -c 'import sys, ensurepip, sqlite3, hashlib; assert sys.version_info >= (3,11) and hasattr(hashlib,"scrypt")' ||
    fail 'Perlu Python >= 3.11, python3-venv, sqlite3 dan scrypt.'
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
check_monitor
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
            systemctl start ayukost.service
        fi
        if [[ $switched == 0 && "$release" == /opt/ayukost-release.???????? ]]; then
            rm -rf -- "$release"
            rm -f -- "$backup/unit"
            rmdir "$backup" || true
        fi
    fi
    exit "$code"
}
trap finish EXIT
install -m 0644 app.py bench_commands.py billing.py samples.py storage.py mqtt_service.py esp_simulator.py requirements.txt "$release/"
install -d -m 0755 "$release/web"
install -m 0644 web/* "$release/web/"
python3 -m venv "$release/.venv"
"$release/.venv/bin/python" -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: -r "$release/requirements.txt"
"$release/.venv/bin/python" -m pip check
chmod 0755 "$release"
install -m 0644 "$UNIT" "$backup/unit"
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
mv -T "$APP" "$backup/runtime"
switched=1
ln -s "$release" "$APP"
install -m 0644 deploy/ayukost.service "$UNIT"
if [[ $preproduction == 1 && ! -e "$GUARD" ]]; then
    mkdir -p "$UNIT.d"
    touch "$backup/guard-created"
    printf '%s\n' "$guard_text" > "$GUARD"
fi
systemctl daemon-reload
systemctl start ayukost.service
health '"version":"1.2.2"' || fail 'Pemeriksaan HTTP gagal.'
if [[ $preproduction == 1 ]]; then
    health '"monitor_only":true' || fail 'Pengunci pra-produksi tidak aktif.'
fi
printf '%s\n' "$backup" > "$BACK/last-runtime.new"
mv -T "$BACK/last-runtime.new" "$BACK/last-runtime"
echo 'AyuKost 1.2.2 aktif. Drop-in systemd termasuk Cloudflare dipertahankan.'
curl -fsS --noproxy '*' http://127.0.0.1:18960/api/health
echo
