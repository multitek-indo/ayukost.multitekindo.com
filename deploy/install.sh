#!/usr/bin/env bash
# Instalasi pertama untuk Debian/Ubuntu berbasis systemd.
set -Eeuo pipefail
umask 022
cd -- "$(dirname -- "$0")/.."
APP=/opt/ayukost
DATA=/var/lib/ayukost
UNIT=/etc/systemd/system/ayukost.service
PORT=18960
fail() { printf 'Batal. %s\n' "$*" >&2; exit 1; }

check_port() {
    local listeners
    listeners=$(ss -H -ltn "sport = :$PORT" 2>&1) || fail 'Gagal memeriksa soket.'
    [[ -z "$listeners" ]] || fail "Port $PORT terpakai atau hasil ss tidak bersih. Tidak menghentikan layanan lain. $listeners"
    python3 - "$PORT" <<'PY'
import socket, sys
with socket.socket() as sock:
    sock.bind(("127.0.0.1",int(sys.argv[1])))
PY
}
for program in python3 ss curl systemctl useradd runuser install getent; do
    command -v "$program" >/dev/null || fail "$program belum tersedia."
done
python3 -c 'import sys, ensurepip, sqlite3, hashlib; assert sys.version_info >= (3,11) and hasattr(hashlib,"scrypt")' ||
    fail 'Perlu Python >= 3.11, python3-venv, sqlite3 dan scrypt.'
check_port
if [[ ${1:-} == --check ]]; then
    echo "Prasyarat aplikasi dan port 127.0.0.1:$PORT tersedia. Tidak ada perubahan."
    exit 0
fi
[[ $# == 0 && $EUID == 0 && -t 0 ]] || fail 'Jalankan sudo bash deploy/install.sh di terminal interaktif.'
[[ -d /run/systemd/system ]] || fail 'systemd tidak aktif.'
for target in "$APP" "$DATA" "$UNIT"; do
    [[ ! -e "$target" && ! -L "$target" ]] || fail "$target sudah ada. Installer tidak menimpa instalasi sebelumnya."
done
[[ $(systemctl show -p LoadState --value ayukost.service) == not-found ]] ||
    fail 'Nama unit ayukost.service sudah dipakai atau systemd tidak dapat diperiksa.'
if getent passwd ayukost >/dev/null || getent group ayukost >/dev/null; then
    fail 'Akun atau grup ayukost sudah ada.'
fi
# Prepare everything before registering the account or enabling the unit.
mkdir -m 0755 "$APP"
prepared=0
cleanup() {
    if [[ $prepared == 0 && "$APP" == /opt/ayukost ]]; then
        rm -rf -- "$APP"
    fi
}
trap cleanup EXIT
install -m 0644 app.py bench_commands.py billing.py storage.py samples.py mqtt_service.py manual_control.py ota_api.py ota_service.py ota_jobs.py ota_repository.py ota_releases.py ota_signing.py ota_key_provision.py ota_signer_service.py esp_simulator.py requirements.txt "$APP/"
install -d -m 0755 "$APP/web"
install -m 0644 web/* "$APP/web/"
python3 -m venv "$APP/.venv"
"$APP/.venv/bin/python" -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: -r "$APP/requirements.txt"
"$APP/.venv/bin/python" -m pip check
(
    cd "$APP"
    .venv/bin/python -B -c 'import app, uvicorn, cryptography, aiomqtt, PIL.Image, openpyxl, reportlab'
    AYUKOST_DATA="$APP/state" .venv/bin/python -B storage.py init
    AYUKOST_DATA="$APP/state" .venv/bin/python -B storage.py reset-default
)
check_port
prepared=1
useradd --system --user-group --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin ayukost
install -d -o ayukost -g ayukost -m 0700 "$DATA"
install -m 0600 -o ayukost -g ayukost "$APP/state/"* "$DATA/"
rm -rf -- "$APP/state"
cd "$APP"
runuser -u ayukost -- env AYUKOST_DATA="$DATA" .venv/bin/python -B -c 'import app; app.cipher(); app.reconcile()'
cd - >/dev/null
install -m 0644 deploy/ayukost.service "$UNIT"
systemctl daemon-reload
systemctl start ayukost.service
for i in {1..20}; do
    if systemctl is-active --quiet ayukost.service &&
       curl -fsS --noproxy '*' --max-time 2 "http://127.0.0.1:$PORT/api/health" 2>/dev/null |
       grep -q '"service":"ayukost"'; then
        systemctl enable ayukost.service
        if [[ ${AYUKOST_SETUP_SIGNER:-0} == 1 ]]; then bash deploy/setup-signer.sh; fi
        echo "AyuKost aktif dalam simulasi di 127.0.0.1:$PORT"
        exit 0
    fi
    sleep 1
done
systemctl stop ayukost.service
fail 'Pemeriksaan HTTP gagal. Periksa journalctl -u ayukost.service -n 50. Data tetap disimpan.'
