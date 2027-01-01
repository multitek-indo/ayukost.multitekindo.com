"""Offline only. Sign a single LAB universal application, never a merged image."""
import argparse
import getpass
import hashlib
import io
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ota_releases import MAX_IMAGE, canonical, publish_release, public_key, validate_manifest


def sign_image(key, image, version, minimum, pin, root):
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("P-256 signing key required")
    if not 288 <= len(image) <= MAX_IMAGE:
        raise ValueError("invalid application size")
    pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    public_key(pem)
    if pem not in image or b"/commission\0" in image:
        raise ValueError("build with this public key and universal profile")
    m = dict(schema=1, config_schema=1, version=version, minimum_version=minimum,
             product="AyuKost", hardware="esp32-classic", partition_schema="ota-ab-v1",
             release_id="ayukost-" + version, contact_pin=pin, size=len(image),
             sha256=hashlib.sha256(image).hexdigest())
    raw = canonical(m)
    sig = key.sign(raw, ec.ECDSA(hashes.SHA256()))
    validate_manifest(raw, sig, pem)
    return publish_release(root, io.BytesIO(image), raw, sig, pem)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--private-key", required=True, type=Path)
    parser.add_argument("--application", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--minimum", required=True)
    parser.add_argument("--pin", required=True, type=int, choices=(-1, 32, 33))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if any(p.resolve().is_relative_to(ROOT) for p in (args.private_key, args.application, args.output)):
        parser.error("Keep keys, binaries and staging files outside Git")
    if args.private_key.stat().st_mode & 0o077 or args.application.stat().st_size > MAX_IMAGE:
        parser.error("Check private key permissions and application size")
    os.umask(0o077)
    password = getpass.getpass("Passphrase kunci penandatanganan offline: ").encode()
    signing = serialization.load_pem_private_key(args.private_key.read_bytes(), password=password)
    result = sign_image(signing, args.application.read_bytes(), args.version, args.minimum, args.pin, args.output)
    print(result["release_id"], result["sha256"])
