"""Signer core; run only under a separate signing identity, not the web app."""
import hashlib
import io
import struct
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from ota_releases import MAX_IMAGE, _image, _open, canonical, validate_manifest, version

def validate_app_structure(image):
    # Classic ESP32 application image: segment headers, XOR checksum and optional SHA256.
    if len(image) < 288 or image[0] != 0xe9 or not 1 <= image[1] <= 16 or image[23] not in (0, 1):
        raise ValueError("invalid image header")
    offset, checksum = 24, 0xef
    for _ in range(image[1]):
        if offset + 8 > len(image):
            raise ValueError("truncated segment header")
        address, length = struct.unpack_from("<II", image, offset)
        offset += 8
        if length % 4 or offset + length > len(image):
            raise ValueError("invalid segment length")
        for byte in image[offset:offset+length]:
            checksum ^= byte
        offset += length
    end = (offset + 16) & ~15
    if end > len(image) or image[end-1] != checksum or any(image[offset:end-1]):
        raise ValueError("invalid image checksum or padding")
    if image[23]:
        if len(image) != end + 32 or hashlib.sha256(image[:end]).digest() != image[end:]:
            raise ValueError("invalid appended image digest")
    elif len(image) != end:
        raise ValueError("unexpected trailing image data")


def sign_image(image, target, minimum, contact_pin, key_path, trusted_pem):
    if not isinstance(image, bytes) or not 288 <= len(image) <= MAX_IMAGE:
        raise ValueError("invalid image size")
    if version(minimum) >= version(target):
        raise ValueError("invalid version range")
    if type(contact_pin) is not int or contact_pin not in (-1, 32, 33):
        raise ValueError("invalid contact pin")
    manifest = dict(schema=1, product="AyuKost", release_id="ayukost-"+target,
                    version=target, hardware="esp32-classic", partition_schema="ota-ab-v1",
                    config_schema=1, size=len(image), sha256=hashlib.sha256(image).hexdigest(),
                    minimum_version=minimum, contact_pin=contact_pin)
    validate_app_structure(image)
    _image(io.BytesIO(image), manifest)
    with _open(key_path, 2048) as f:
        key = serialization.load_pem_private_key(f.read(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("P-256 private key required")
    raw = canonical(manifest)
    signature = key.sign(raw, ec.ECDSA(hashes.SHA256()))
    validate_manifest(raw, signature, trusted_pem)
    return raw, signature
