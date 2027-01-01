from test_ayukost import APIBase
from ota_releases import MAX_IMAGE


class AutomaticUploadMiddleware(APIBase):
    path = "/api/ota/releases/automatic"
    headers = {"Content-Type": "application/octet-stream"}

    def test_binary_above_default_limit_reaches_repository_gate(self):
        # Isolated APIBase has no repository public key or signer.
        response = self.http.put(self.path, headers=self.headers, content=b"x" * 16384)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["detail"], "Firmware repository tidak aktif.")

    def test_size_and_content_type(self):
        response = self.http.put(self.path, headers=self.headers, content=b"x" * (MAX_IMAGE + 1))
        self.assertEqual(response.status_code, 413, response.text)
        response = self.http.put(self.path, json={})
        self.assertEqual(response.status_code, 415, response.text)
        response = self.http.put("/api/rooms/1", headers=self.headers, content=b"x" * 16384)
        self.assertEqual(response.status_code, 413, response.text)

    def test_csrf_and_authentication(self):
        response = self.http.put(self.path, headers={**self.headers, "Origin": "https://evil.example"},
                                 content=b"x" * 16384)
        self.assertEqual(response.status_code, 403, response.text)
        self.http.post("/api/logout", json={})
        response = self.http.put(self.path, headers=self.headers, content=b"x" * 16384)
        self.assertEqual(response.status_code, 401, response.text)
