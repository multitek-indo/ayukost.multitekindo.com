"""Socket-activated, single-request signer. Access controlled by Unix socket permissions."""
import base64
import json
import os
import socket
import struct
from pathlib import Path
from ota_releases import MAX_IMAGE
from ota_signing import sign_image
from ota_key_provision import provision

def receive(conn, n):
    data = bytearray()
    while len(data) < n:
        chunk = conn.recv(min(65536, n-len(data)))
        if not chunk:
            raise ValueError("truncated request")
        data.extend(chunk)
    return bytes(data)

def handle(conn, root):
    conn.settimeout(15)
    try:
        length, = struct.unpack("!I", receive(conn, 4))
        if not 1 <= length <= 512:
            raise ValueError("invalid metadata length")
        meta = json.loads(receive(conn, length))
        if set(meta) != {"size", "version", "minimum_version", "contact_pin"}:
            raise ValueError("invalid metadata")
        size = meta["size"]
        if type(size) is not int or not 288 <= size <= MAX_IMAGE:
            raise ValueError("invalid size")
        image = receive(conn, size)
        # Provisioning must have occurred separately; never create a key on request.
        from ota_releases import _open
        from cryptography.hazmat.primitives import serialization
        with _open(root / "private.pem", 2048) as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
        pem = key.public_key().public_bytes(serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo)
        raw, sig = sign_image(image, meta["version"], meta["minimum_version"],
                              meta["contact_pin"], root / "private.pem", pem)
        result = {"manifest": base64.b64encode(raw).decode(),
                  "signature": base64.b64encode(sig).decode()}
    except Exception:
        result = {"error": "signing rejected"}
    data = json.dumps(result, separators=(",", ":")).encode()
    conn.sendall(struct.pack("!I", len(data)) + data)

if __name__ == "__main__":
    import sys
    # systemd Accept=yes, StandardInput=socket; one worker per connection.
    with socket.socket(fileno=os.dup(0)) as conn:
        handle(conn, Path(sys.argv[1]))
