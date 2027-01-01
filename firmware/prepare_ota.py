"""Generate one private Arduino sketch outside the checkout. No build or upload here."""
import argparse
import os
import re
import shutil
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from ota_releases import VERSION, public_key


def prepare(args):
    target = args.output.resolve() / "AyuKost_OTA"
    if target.is_relative_to(ROOT.parent):
        raise ValueError("Use a new private directory outside Git")
    if not VERSION.fullmatch(args.version) or not re.fullmatch(r"https://[A-Za-z0-9.-]{1,180}", args.origin):
        raise ValueError("Use a semantic version and a fixed HTTPS LAB origin without a path")
    pilot = getattr(args, "production_pilot", False)
    if pilot and args.origin != "https://ayukost.multitekindo.com":
        raise ValueError("Pilot requires the production HTTPS origin")
    if not pilot and args.origin.lower() == "https://ayukost.multitekindo.com":
        raise ValueError("Use a dedicated LAB host")
    pem = public_key(args.public_key.read_bytes()).public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    if (args.mode == "commission") != bool(args.config):
        raise ValueError("Only commissioning requires and accepts local credentials")
    if not pilot and args.config and b"mqttweb.multitekindo.com" in args.config.read_bytes():
        raise ValueError("Use isolated LAB credentials and broker")
    if pilot and args.allow_lab_activation:
        raise ValueError("Production pilot activation remains locked pending qualification")
    os.umask(0o077)
    target.mkdir(parents=True, exist_ok=False)
    src = ROOT / "src"
    for pattern in ("device_*.h", "ota_*.h"):
        for header in src.glob(pattern):
            shutil.copyfile(header, target / header.name)
    if args.config:
        shutil.copyfile(args.config, target / "ayukost_config.h")
    (target / "AyuKost_OTA.ino").write_text("// setup and loop in ayukost.cpp. Isolated LAB only.\n")
    (target / "ayukost.cpp").write_bytes(
        f"#define AYUKOST_OTA_{args.mode.upper()} 1\n".encode() + (src / "AyuKost V1.0.cpp").read_bytes())
    marker = f"AYUKOST-OTA-LAB-1/{args.version}/{args.pin}/{args.mode}"
    (target / "ota_build.h").write_text(f'''#pragma once
#define AYUKOST_FW_VERSION "{args.version}"
#define AYUKOST_CONTACT_PIN {args.pin}
constexpr char OTA_ORIGIN[] = "{args.origin}";
constexpr char OTA_IMAGE_MARKER[] = "{marker}";
constexpr bool OTA_ACTIVATION = {str(args.allow_lab_activation).lower()};
constexpr char OTA_PUBLIC_KEY[] = R"pem({pem})pem";
''')
    print(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("commission", "universal"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--public-key", required=True, type=Path)
    parser.add_argument("--pin", type=int, choices=(-1, 32, 33), default=-1)
    parser.add_argument("--allow-lab-activation", action="store_true")
    parser.add_argument("--production-pilot", action="store_true",
                        help="prepare a production-origin sketch for isolated bench qualification")
    parser.add_argument("--isolated-hardware-lab", action="store_true", required=True,
                        help="confirm isolated setup, GPIO25 enabled, no mains load")
    prepare(parser.parse_args())
