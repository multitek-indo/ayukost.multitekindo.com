import hashlib
import tempfile
import unittest
from pathlib import Path
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from ota_signing import sign_image
from ota_releases import validate_manifest

class SigningTests(unittest.TestCase):
    def test_sign_and_reject(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = ec.generate_private_key(ec.SECP256R1())
            path = Path(tmp) / "private.pem"
            path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            path.chmod(0o600)
            def public(k):
                return k.public_key().public_bytes(serialization.Encoding.PEM,
                    serialization.PublicFormat.SubjectPublicKeyInfo)
            pem = public(key)
            image = bytearray(512)
            image[0:2] = bytes([0xe9, 1])
            image[24:28] = (0x3f400020).to_bytes(4, 'little')
            image[28:32] = (464).to_bytes(4, 'little')
            image[32:36] = bytes.fromhex("3254cdab")
            marker = b"AYUKOST-OTA-LAB-1/1.0.4/-1/universal\x00"
            image[64:64+len(marker)] = marker
            checksum = 0xef
            for byte in image[32:496]:
                checksum ^= byte
            image[511] = checksum
            image = bytes(image)
            raw, sig = sign_image(image, "1.0.4", "1.0.3", -1, path, pem)
            self.assertEqual(validate_manifest(raw, sig, pem)["sha256"], hashlib.sha256(image).hexdigest())
            with self.assertRaises(ValueError):
                sign_image(image, "1.0.5", "1.0.3", -1, path, pem)
            with self.assertRaises(ValueError):
                sign_image(image, "1.0.4", "1.0.4", -1, path, pem)
            with self.assertRaises(InvalidSignature):
                sign_image(image, "1.0.4", "1.0.3", -1, path, public(ec.generate_private_key(ec.SECP256R1())))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                sign_image(image, "1.0.4", "1.0.3", -1, path, pem)
