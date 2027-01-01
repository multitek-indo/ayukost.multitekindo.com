"""Private, immutable application releases. Only offline signers hold private keys."""
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

logger = logging.getLogger("uvicorn.error")
FIELDS = {"schema", "product", "release_id", "version", "hardware", "partition_schema",
          "config_schema", "size", "sha256", "minimum_version", "contact_pin"}
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}")
RELEASE = re.compile("ayukost-" + VERSION.pattern)
MAX_IMAGE = 16 * 1024 * 1024


def version(value):
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ValueError("invalid version")
    return tuple(map(int, value.split(".")))


def canonical(manifest):
    return json.dumps(manifest, separators=(",", ":"), sort_keys=True).encode("ascii")


def public_key(pem):
    if len(pem) > 2048:
        raise ValueError("invalid PEM size")
    key = serialization.load_pem_public_key(pem)
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("P-256 public key required")
    return key


def validate_manifest(raw, signature, trusted_pem):
    if not 0 < len(raw) <= 512 or not 0 < len(signature) <= 72:
        raise ValueError("invalid manifest or signature size")
    public_key(trusted_pem).verify(signature, raw, ec.ECDSA(hashes.SHA256()))
    m = json.loads(raw.decode("ascii"))
    # The exact same representation is checked on the device. This also
    # rejects duplicate keys, alternate escapes and trailing bytes.
    if not isinstance(m, dict) or set(m) != FIELDS or canonical(m) != raw:
        raise ValueError("invalid manifest encoding")
    for field in ("schema", "config_schema"):
        if type(m[field]) is not int or m[field] != 1:
            raise ValueError("unsupported schema")
    if (m["product"], m["hardware"], m["partition_schema"]) != ("AyuKost", "esp32-classic", "ota-ab-v1"):
        raise ValueError("incompatible release")
    if version(m["minimum_version"]) >= version(m["version"]):
        raise ValueError("no eligible source version")
    if m["release_id"] != "ayukost-" + m["version"]:
        raise ValueError("invalid release ID")
    if type(m["contact_pin"]) is not int or m["contact_pin"] not in (-1, 32, 33):
        raise ValueError("invalid input configuration")
    if type(m["size"]) is not int or not 288 <= m["size"] <= MAX_IMAGE:
        raise ValueError("invalid image size")
    if not isinstance(m["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", m["sha256"]):
        raise ValueError("invalid digest")
    return m


def private_root(root):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("private directory required")
    return root


def _sync(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _open(path, limit):
    fd = os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit
            or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        os.close(fd)
        raise ValueError("invalid release file")
    return os.fdopen(fd, "rb")


def _image(stream, m, output=None):
    marker = f"AYUKOST-OTA-LAB-1/{m['version']}/{m['contact_pin']}/universal".encode() + b"\0"
    digest = hashlib.sha256()
    total = 0
    seen = False
    tail = b""
    while chunk := stream.read(65536):
        if not total:
            # ESP32 classic chip ID and ESP application descriptor, never a merged flash image.
            if (len(chunk) < 36 or chunk[0] != 0xe9 or not 1 <= chunk[1] <= 16
                    or chunk[12:14] != b"\0\0" or chunk[32:36] != bytes.fromhex("3254cdab")):
                raise ValueError("expected ESP32 application")
        total += len(chunk)
        if total > m["size"]:
            raise ValueError("oversized image")
        seen |= marker in tail + chunk
        tail = chunk[-len(marker):]
        digest.update(chunk)
        if output is not None:
            output.write(chunk)
    if not seen or total != m["size"] or digest.hexdigest() != m["sha256"]:
        raise ValueError("wrong universal image, length or hash")


def publish_release(root, stream, raw, signature, trusted_pem):
    m = validate_manifest(raw, signature, trusted_pem)
    root = private_root(root)
    target = root / m["release_id"]
    staging = Path(tempfile.mkdtemp(prefix=".stage-", dir=root))
    try:
        for name, data in (("firmware.bin", None), ("manifest.json", raw), ("manifest.sig", signature)):
            with (staging / name).open("xb") as out:
                os.fchmod(out.fileno(), 0o600)
                if data is None:
                    _image(stream, m, out)
                else:
                    out.write(data)
                out.flush()
                os.fsync(out.fileno())
        _sync(staging)
        if os.path.lexists(target):
            raise FileExistsError(target)
        os.rename(staging, target)
        _sync(root)
        return m
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def open_release(root, release_id, pem):
    """Return verified metadata, signature and the SAME open descriptor for streaming."""
    if not RELEASE.fullmatch(release_id):
        raise ValueError("invalid release")
    directory = private_root(root) / release_id
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid():
        raise ValueError("invalid release directory")
    with _open(directory / "manifest.json", 512) as f:
        raw = f.read()
    with _open(directory / "manifest.sig", 72) as f:
        sig = f.read()
    m = validate_manifest(raw, sig, pem)
    if m["release_id"] != release_id:
        raise ValueError("wrong directory")
    image = _open(directory / "firmware.bin", m["size"])
    try:
        _image(image, m)
        image.seek(0)
        return m, sig, image
    except BaseException:
        image.close()
        raise


def catalog(root, pem):
    for path in sorted(private_root(root).iterdir()):
        if RELEASE.fullmatch(path.name):
            try:
                m, _, f = open_release(root, path.name, pem)
                f.close()
                yield m
            except (OSError, ValueError, InvalidSignature, UnsupportedAlgorithm):
                logger.warning("Rilis OTA tidak valid, diabaikan %s", path.name)
