import pathlib
import subprocess
import sys
import tempfile
import unittest


class RepositoryBackup(unittest.TestCase):
    def test_repository_snapshot(self):
        script = (pathlib.Path(__file__).resolve().parents[1] / "deploy/backup.sh").read_text()
        code = script.split("<<'PYREPO'\n", 1)[1].split("\nPYREPO\n", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            data, out = root / "data", root / "backup"
            out.mkdir()
            repo = data / "firmware-repository"
            release = repo / "releases" / "ayukost-1.0.5"
            release.mkdir(parents=True)
            files = {"public.pem": b"test public key",
                     "releases/ayukost-1.0.5/firmware.bin": b"binary",
                     "releases/ayukost-1.0.5/manifest.json": b"{}",
                     "releases/ayukost-1.0.5/manifest.sig": b"signature"}
            for name, value in files.items():
                (repo / name).write_bytes(value)
            (repo / "private.pem").write_bytes(b"dummy private key")
            staging = repo / "releases" / ".staging-test"
            staging.mkdir()
            (staging / "firmware.bin").write_bytes(b"partial")
            (out / "ayukost.sqlite3").write_bytes(b"database fixture")
            (out / "broker.key").write_bytes(b"key fixture")
            (out / "SHA256SUMS").write_bytes(subprocess.check_output(
                ["sha256sum", "ayukost.sqlite3", "broker.key"], cwd=out))
            subprocess.run([sys.executable, "-I", "-c", code, str(data), str(out)], check=True)
            subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=out, check=True)
            self.assertEqual(len((out / "SHA256SUMS").read_text().splitlines()), 6)
            copied = out / repo.name
            self.assertEqual({str(p.relative_to(copied)) for p in copied.rglob("*") if p.is_file()}, set(files))
            for name, value in files.items():
                self.assertEqual((copied / name).read_bytes(), value)
