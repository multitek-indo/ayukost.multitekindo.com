"""Development-only release repository. Requires cryptography and a trusted P-256 key.
Root must be private, owned by the service, and not writable by untrusted users.
"""
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

FIELDS = {"schema", "product", "release_id", "version", "hardware",
          "partition_schema", "config_schema", "size", "sha256", "minimum_version"}
VERSION = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")
MAX_IMAGE = 16 * 1024 * 1024

def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate manifest key")
        result[key] = value
    return result

def validate_manifest(raw, signature, trusted_pem):
    if not 0 < len(raw) <= 4096 or not 0 < len(signature) <= 72:
        raise ValueError("invalid manifest or signature size")
    key = serialization.load_pem_public_key(trusted_pem)
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("P-256 key required")
    key.verify(signature, raw, ec.ECDSA(hashes.SHA256()))
    m = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs)
    if not isinstance(m, dict) or set(m) != FIELDS:
        raise ValueError("invalid manifest fields")
    if type(m["schema"]) is not int or m["schema"] != 1 or type(m["config_schema"]) is not int or m["config_schema"] != 1:
        raise ValueError("unsupported schema")
    if (m["product"], m["hardware"], m["partition_schema"]) != ("AyuKost", "esp32-classic", "ota-ab-v1"):
        raise ValueError("incompatible release")
    for field in ("version", "minimum_version"):
        if not isinstance(m[field], str) or not VERSION.fullmatch(m[field]):
            raise ValueError("invalid version")
    if m["release_id"] != "ayukost-" + m["version"]:
        raise ValueError("invalid release ID")
    if tuple(map(int,m["minimum_version"].split("."))) > tuple(map(int,m["version"].split("."))):
        raise ValueError("invalid minimum version")
    if type(m["size"]) is not int or not 0 < m["size"] <= MAX_IMAGE:
        raise ValueError("invalid image size")
    if not isinstance(m["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", m["sha256"]):
        raise ValueError("invalid hash")
    return m

def publish_release(root, stream, raw, signature, trusted_pem):
    m = validate_manifest(raw, signature, trusted_pem)
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = root / m["release_id"]
    staging = Path(tempfile.mkdtemp(prefix=".stage-", dir=root))
    try:
        digest = hashlib.sha256()
        total = 0
        with (staging / "firmware.bin").open("xb") as out:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > m["size"]:
                    raise ValueError("image exceeds signed size")
                digest.update(chunk)
                out.write(chunk)
            if total != m["size"] or digest.hexdigest() != m["sha256"]:
                raise ValueError("image mismatch")
            out.flush()
            os.fsync(out.fileno())
        for name, data in (("manifest.json", raw), ("manifest.sig", signature)):
            with (staging / name).open("xb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
        # Existing nonempty release directories cannot be replaced by rename.
        if target.exists() or target.is_symlink():
            raise FileExistsError(target)
        os.rename(staging, target)
        return m
    finally:
        if staging.exists():
            shutil.rmtree(staging)
# Device-specific capacity, current version, authorization, binary format,
# directory durability and distribution endpoint require integration tests.
