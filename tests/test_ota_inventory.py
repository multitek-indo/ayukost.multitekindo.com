"""Read-only inventory must not unlock OTA or disclose broker credentials."""
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from ota_api import build_ota_router, service


class InventoryTests(unittest.TestCase):
    def test_disabled_coordinator_rejects_mutating_operations(self):
        req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            bridge=SimpleNamespace(ota=None))))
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
        with patch("ota_api.mqtt_service.snapshot", return_value=units):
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
