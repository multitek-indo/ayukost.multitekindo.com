#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
[[ $EUID == 0 && $# == 1 && -t 0 ]] || { echo 'Usage: sudo bash deploy/backup-signer.sh /absolute/new-backup.pem' >&2; exit 1; }
key=/var/lib/ayukost-signer/private.pem
pub=/var/lib/ayukost/firmware-repository/public.pem
dest=$1
[[ "$dest" == /* && ! -e "$dest" && ! -L "$dest" ]]
[[ -f "$key" && ! -L "$key" && -f "$pub" && ! -L "$pub" ]]
[[ $(stat -c '%a' "$key") == 600 ]]
expected=$(openssl pkey -pubin -in "$pub" -outform DER | sha256sum)
actual=$(openssl pkey -in "$key" -pubout -outform DER | sha256sum)
[[ "$actual" == "$expected" ]]
tmp=$(mktemp -- "$(dirname "$dest")/.signer-backup.XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
openssl pkcs8 -topk8 -in "$key" -out "$tmp" -v2 aes-256-cbc -iter 600000
# Verify encrypted backup by prompting for its password again.
actual=$(openssl pkey -in "$tmp" -pubout -outform DER | sha256sum)
[[ "$actual" == "$expected" ]]
ln -- "$tmp" "$dest"
echo 'Encrypted backup created and public key verified. Move to secure offline storage.'
