#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
[[ $EUID == 0 && $# == 1 && -t 0 ]]
root=/var/lib/ayukost-signer
pub=/var/lib/ayukost/firmware-repository/public.pem
[[ -d "$root" && ! -L "$root" && -f "$pub" && ! -L "$pub" ]]
[[ ! -e "$root/private.pem" && ! -L "$root/private.pem" ]]
[[ $(stat -c '%u:%a' "$root") == "$(id -u ayukost-signer):700" ]]
[[ $(systemctl show -p ActiveState --value ayukost-signer.socket) == inactive ]]
exec 9>/run/lock/ayukost-signer-setup.lock
flock -n 9
tmp=$(mktemp "$root/.restore.XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
openssl pkey -in "$1" -out "$tmp"
openssl pkey -in "$tmp" -check -noout
actual=$(openssl pkey -in "$tmp" -pubout -outform DER | sha256sum)
expected=$(openssl pkey -pubin -in "$pub" -outform DER | sha256sum)
[[ "$actual" == "$expected" ]] || { echo 'Trust anchor mismatch.' >&2; exit 1; }
chown ayukost-signer:ayukost-signer "$tmp"
chmod 0600 "$tmp"
ln -- "$tmp" "$root/private.pem"
rm -- "$tmp"
echo 'Matching key restored. Run signer setup and health tests before enabling uploads.'
