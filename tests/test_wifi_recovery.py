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

    def test_hardware_boot_and_suback_recovery(self):
        text = (ROOT / "firmware/src/AyuKost V1.0.cpp").read_text()
        source = text[text.index("constexpr int RELAY ="):text.index("static bool sendResponse(")]
        source += text[text.index("static void armSubscribeTimer()"):text.index("static esp_mqtt_client_handle_t startMqtt()")]
        source = source.replace("constexpr bool BENCH_MODE = true;", "constexpr bool BENCH_MODE = false;")
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "relay.inc").write_text(source)
            executable = folder / "test"
            subprocess.run(["g++", "-std=c++17", "-DAYUKOST_CONTACT_PIN=32", "-I", str(folder),
                            str(ROOT / "tests/relay_recovery_host.cpp"), "-o", str(executable)], check=True)
            subprocess.run([str(executable)], timeout=10, check=True)
