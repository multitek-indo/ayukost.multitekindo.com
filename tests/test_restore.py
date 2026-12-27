import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet, InvalidToken

import storage
from deploy.prepare_restore import prepare, checksum


class Restore(unittest.TestCase):
    def test_offline_restore_with_encrypted_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, out = Path(tmp)/"snapshot", Path(tmp)/"staged"
            with patch.object(storage, "ROOT", source):
                mask = os.umask(0o077)
                try:
                    storage.init(secrets.token_urlsafe(16))
                finally:
                    os.umask(mask)
                storage.migrate()
                token = storage.cipher().encrypt(b"synthetic")
                with storage.db(True) as con:
                    con.execute("UPDATE devices SET automatic=1,secret=? WHERE room=15", (token,))
                    con.execute("INSERT INTO sessions VALUES('old','admin',1)")
                    con.execute("UPDATE rooms SET tenant='QA',start='2026-12-01',paid=2 WHERE id=15")
                    con.execute("INSERT INTO occupant_profiles VALUES(15,'QA','2026-12-01','1','A','B','2',?,'image/png')", (token,))
                    con.execute("INSERT INTO cashflow(day,direction,amount,category,description,actor,created_at) "
                                "VALUES('2026-12-01','income',100,'A','B','admin',1)")
                key = (source/"broker.key").read_bytes()

            def manifest():
                (source/"SHA256SUMS").write_text("".join(
                    f"{checksum(source/name)}  {name}\n" for name in ("ayukost.sqlite3", "broker.key")))

            manifest()
            (source/"broker.key").write_bytes(Fernet.generate_key())
            with self.assertRaises(ValueError):
                prepare(source, out)
            manifest()
            with self.assertRaises(InvalidToken):
                prepare(source, out)
            self.assertFalse(out.exists())
            (source/"broker.key").write_bytes(key)
            manifest()
            original = checksum(source/"ayukost.sqlite3")
            self.assertEqual(prepare(source, out)["occupant_profiles"], 1)
            self.assertEqual(checksum(source/"ayukost.sqlite3"), original)
            with self.assertRaises(ValueError):
                prepare(source, out)
            with patch.object(storage, "ROOT", out):
                storage.migrate()
                with storage.db() as con:
                    self.assertIsNone(con.execute("SELECT 1 FROM devices WHERE automatic=1").fetchone())
                    self.assertIsNone(con.execute("SELECT 1 FROM sessions").fetchone())
                    self.assertEqual(con.execute("SELECT paid FROM rooms WHERE id=15").fetchone()[0], 2)
                    self.assertEqual(con.execute("SELECT amount FROM cashflow").fetchone()[0], 100)
                    self.assertEqual(storage.cipher().decrypt(con.execute(
                        "SELECT ktp_encrypted FROM occupant_profiles WHERE room=15").fetchone()[0]), b"synthetic")
