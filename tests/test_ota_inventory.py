"""Read-only inventory must not unlock OTA or disclose broker credentials."""
import unittest
import tempfile
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import serialization
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from ota_api import build_ota_router, service, release_store


class InventoryTests(unittest.TestCase):
    def test_disabled_coordinator_rejects_mutating_operations(self):
        req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            bridge=SimpleNamespace(ota=None))))
        with self.assertRaises(HTTPException) as error:
            service(req)
        self.assertEqual(error.exception.status_code, 404)

    def test_repository_independent_of_coordinator(self):
        req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            bridge=SimpleNamespace(ota=None))))
        with tempfile.TemporaryDirectory() as tmp, patch("ota_api.storage.ROOT", Path(tmp)):
            self.assertIsNone(release_store(req))
            root = Path(tmp) / "firmware-repository"
            root.mkdir(mode=0o700)
            key = ec.generate_private_key(ec.SECP256R1())
            (root / "public.pem").write_bytes(key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
            (root / "public.pem").chmod(0o600)
            store = release_store(req)
            self.assertEqual(store.releases, root / "releases")
            self.assertTrue(store.releases.is_dir())
            (root / "public.pem").write_bytes(b"invalid key")
            with self.assertRaises(HTTPException) as invalid:
                release_store(req)
            self.assertEqual(invalid.exception.status_code, 409)
            with self.assertRaises(HTTPException) as error:
                service(req)
            self.assertEqual(error.exception.status_code, 404)

    def test_disabled_inventory(self):
        @contextmanager
        def authorize(req, admin=False):
            self.assertTrue(admin)
            yield None, {"name": "admin"}

        units = [{"room": 3, "secret": "not-public"}, {"room": 4}]
        def status(unit):
            online = unit["room"] == 3
            return dict(online=online, presence="online" if online else "unseen",
                        board="6098c54185c8" if online else "",
                        firmware="1.0.3" if online else "", kind="esp32" if online else "")
        bridge = SimpleNamespace(ota=None, status=status)
        req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bridge=bridge)))
        router = build_ota_router(authorize)
        route = next(r for r in router.routes if r.path == "/api/ota")
        with patch("ota_api.mqtt_service.snapshot", return_value=units), patch("ota_api.release_store", return_value=None):
            result = route.endpoint(req, actor="admin")
        self.assertFalse(result["enabled"])
        self.assertFalse(result["activation"])
        self.assertEqual(result["releases"], [])
        self.assertEqual(result["jobs"], [])
        self.assertEqual(result["devices"][0]["version"], "1.0.3")
        self.assertEqual(result["devices"][1]["version"], "")
        self.assertNotIn("secret", result["devices"][0])


if __name__ == "__main__":
    unittest.main()
