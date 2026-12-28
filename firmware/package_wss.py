"""Build or compare the Arduino IDE archive using only the reference config."""
import argparse
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
CODE = (SRC / "AyuKost V1.0.cpp").read_bytes()
VERSION = re.search(rb'constexpr char VERSION\[\] = "(\d+\.\d+\.\d+)";', CODE)[1].decode()
ARCHIVE = SRC / f"AyuKost_WSS_{VERSION}_Arduino_IDE.zip"


def files():
    config = (SRC / "ayukost_config.example.h").read_bytes()
    if b'"GANTI_PASSWORD_AP"' not in config or b'"GANTI_PASSWORD_MQTT"' not in config:
        raise ValueError("Only ship the unconfigured example")
    return {
        "AyuKost_WSS/AyuKost_WSS.ino": (
            f"// AyuKost WSS {VERSION}, ESP32 klasik. Baca PETUNJUK.txt sebelum Upload.\n"
            "// Isi ayukost_config.h. setup() dan loop() berada di ayukost.cpp.\n"
        ).encode(),
        "AyuKost_WSS/ayukost.cpp": CODE,
        "AyuKost_WSS/ayukost_config.example.h": config,
        "AyuKost_WSS/ayukost_config.h": config,
        "PETUNJUK.txt": (ROOT / "PETUNJUK.txt").read_bytes(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    check = parser.parse_args().check
    data = files()
    if not check:
        with ZipFile(ARCHIVE, "w") as z:
            for name, raw in data.items():
                z.writestr(ZipInfo(name), raw, compress_type=ZIP_DEFLATED)
    with ZipFile(ARCHIVE) as z:
        if z.namelist() != list(data) or any(z.read(k) != v for k, v in data.items()):
            raise SystemExit("Rebuild the Arduino archive using python firmware/package_wss.py")
    print("PASS", ARCHIVE.name, "matches source, guide and example only")


if __name__ == "__main__":
    main()
