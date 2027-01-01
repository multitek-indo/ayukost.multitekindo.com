#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
cd -- "$(dirname -- "$0")/.."
[[ $EUID == 0 && $# == 0 ]]
APP=/opt/ayukost
KEY=/var/lib/ayukost-signer
REPO=/var/lib/ayukost/firmware-repository
[[ -f "$APP/ota_signer_service.py" && -f "$APP/ota_key_provision.py" ]]
exec 9>/run/lock/ayukost-signer-setup.lock
flock -n 9
[[ ! -L "$KEY" && ! -L "$REPO" && ! -L "$REPO/public.pem" ]]
# Never generate a new key when a repository trust anchor already exists.
if [[ -e "$REPO/public.pem" && ! -f "$KEY/private.pem" ]]; then
    echo 'Trust anchor existing: import matching signing key through controlled migration.' >&2
    exit 1
fi
if ! getent passwd ayukost-signer >/dev/null; then
    useradd --system --user-group --home-dir "$KEY" --no-create-home --shell /usr/sbin/nologin ayukost-signer
fi
[[ $(id -u ayukost-signer) != 0 && $(id -u ayukost-signer) != "$(id -u ayukost)" ]]
install -d -m 0700 -o ayukost-signer -g ayukost-signer "$KEY"
install -d -m 0700 -o ayukost -g ayukost "$REPO"
tmp=$(mktemp)
trap 'rm -f -- "$tmp"' EXIT
runuser -u ayukost-signer -- "$APP/.venv/bin/python" -B "$APP/ota_key_provision.py" "$KEY" > "$tmp"
if [[ -e "$REPO/public.pem" ]]; then
    cmp -s "$tmp" "$REPO/public.pem" || { echo 'Trust anchor mismatch; no replacement.' >&2; exit 1; }
else
    # Exclusive creation under application identity.
    runuser -u ayukost -- sh -c 'umask 077; set -C; cat > "$1"' sh "$REPO/public.pem" < "$tmp"
fi
systemd-analyze verify deploy/ayukost-signer.socket deploy/ayukost-signer@.service
install -m 0644 deploy/ayukost-signer.socket deploy/ayukost-signer@.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now ayukost-signer.socket
systemctl is-active --quiet ayukost-signer.socket
echo 'Signing socket active. OTA distribution remains independently locked.'
