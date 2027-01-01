import tempfile
import unittest
from pathlib import Path
from ota_key_provision import provision

class ProvisionTests(unittest.TestCase):
    def test_continuity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "signer"
            public = provision(root)
            key = root / "private.pem"
            original = key.read_bytes()
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            self.assertEqual(provision(root), public)
            self.assertEqual(key.read_bytes(), original)
            key.write_bytes(b"invalid")
            with self.assertRaises(ValueError):
                provision(root)
            self.assertEqual(key.read_bytes(), b"invalid")
