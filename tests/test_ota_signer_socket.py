import base64
import hashlib
import json
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path

from ota_key_provision import provision
from ota_signer_service import handle, receive
from ota_releases import validate_manifest

class SignerSocketTests(unittest.TestCase):
    def exchange(self, root, meta, image):
        client, server = socket.socketpair()
        def worker():
            with server:
                handle(server, root)
        thread = threading.Thread(target=worker)
        thread.start()
        try:
            with client:
                client.settimeout(5)
                raw = json.dumps(meta).encode()
                client.sendall(struct.pack("!I", len(raw)) + raw + image)
                client.shutdown(socket.SHUT_WR)
                length, = struct.unpack("!I", receive(client, 4))
                return json.loads(receive(client, length))
        finally:
            thread.join(6)
            self.assertFalse(thread.is_alive())

    def test_protocol(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "signer"
            pem = provision(root)
            image = bytearray(512)
            image[0:2] = bytes([0xe9, 1])
            image[24:28] = (0x3f400020).to_bytes(4, 'little')
            image[28:32] = (464).to_bytes(4, 'little')
            image[32:36] = bytes.fromhex("3254cdab")
            marker = b"AYUKOST-OTA-LAB-1/1.0.4/-1/universal\x00"
            image[128:128+len(marker)] = marker
            checksum = 0xef
            for byte in image[32:496]:
                checksum ^= byte
            image[511] = checksum
            meta = dict(size=len(image), version="1.0.4", minimum_version="1.0.3", contact_pin=-1)
            result = self.exchange(root, meta, image)
            manifest = validate_manifest(base64.b64decode(result["manifest"]),
                                         base64.b64decode(result["signature"]), pem)
            self.assertEqual(manifest["sha256"], hashlib.sha256(image).hexdigest())
            self.assertEqual(self.exchange(root, dict(meta, version="1.0.5"), image),
                             {"error": "signing rejected"})
            self.assertEqual(self.exchange(root, meta, image[:-1]),
                             {"error": "signing rejected"})
