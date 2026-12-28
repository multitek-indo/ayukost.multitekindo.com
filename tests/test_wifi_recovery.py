"""Drive the real recovery state machine with a virtual clock and fake ESP32 I/O."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class WifiRecovery(unittest.TestCase):
    def test_archive(self):
        subprocess.run(["python3", "firmware/package_wss.py", "--check"], cwd=ROOT, check=True)

    def test_profiles_portal_and_recovery(self):
        source = (ROOT / "firmware/src/AyuKost V1.0.cpp").read_text()
        start = source.index("namespace wifiRecovery {")
        end = source.index("static void networkTask", start)
        delay = re.search(r"constexpr uint32_t WIFI_RETRY_MS = \d+;", source)[0]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "recovery.inc").write_text(delay + "\n" + source[start:end])
            for bench in (1, 0):
                with self.subTest(bench=bench):
                    exe = folder / "wifi"
                    subprocess.run(["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                    f"-DTEST_BENCH={bench}", "-I", str(folder),
                                    str(ROOT / "tests/wifi_recovery_host.cpp"), "-o", str(exe)], check=True)
                    subprocess.run([str(exe)], timeout=10, check=True)
