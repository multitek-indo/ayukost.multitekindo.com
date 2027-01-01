"""Compile the isolated LAB targets, inspect A/B capacity and sign the real application."""
import os
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from firmware.sign_ota import sign_image
from ota_releases import canonical, open_release


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def verify(folder):
    key = ec.generate_private_key(ec.SECP256R1())
    pub = folder / "public.pem"
    pub.write_bytes(key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    private_marker = secrets.token_hex(18)
    config = folder / "lab.h"
    config.write_text((ROOT / "firmware/src/ayukost_config.example.h").read_text()
                      .replace("mqttweb.multitekindo.com", "broker.lab.example")
                      .replace("GANTI_PASSWORD_MQTT", private_marker)
                      .replace("GANTI_PASSWORD_AP", secrets.token_hex(14)))
    for mode, version, pilot in (("commission", "1.0.4", False), ("universal", "1.0.5", False),
                                 ("commission", "1.0.4", True), ("universal", "1.0.6", True)):
        build = folder / (mode + ("-pilot" if pilot else ""))
        run(sys.executable, ROOT / "firmware/prepare_ota.py", mode, "--isolated-hardware-lab",
            "--public-key", pub, "--origin", "https://ayukost.multitekindo.com" if pilot else "https://ota.lab.example", "--version", version,
            "--output", build, *(["--production-pilot"] if pilot else ["--allow-lab-activation"]),
            *(["--config", config] if mode == "commission" else []))
        if pilot:
            assert "OTA_ACTIVATION = false;" in (build / "AyuKost_OTA/ota_build.h").read_text()
        output = build / "out"
        run("arduino-cli", "compile", "--jobs", "4", "--fqbn", "esp32:esp32:esp32:PartitionScheme=min_spiffs",
            "--output-dir", output, build / "AyuKost_OTA")
        image = (output / "AyuKost_OTA.ino.bin").read_bytes()
        entries = (output / "AyuKost_OTA.ino.partitions.bin").read_bytes()
        slots = {}
        for off in range(0, len(entries)-31, 32):
            magic, kind, sub, addr, size = struct.unpack_from("<HBBII", entries, off)
            if magic != 0x50aa:
                break
            slots[kind, sub] = (addr, size)
        assert slots[1, 0][1] >= 8192
        assert all(len(image) <= slots[0, s][1] for s in (16, 17))
        assert slots[0, 16][0] + slots[0, 16][1] <= slots[0, 17][0]
        assert (private_marker.encode() in image) == (mode == "commission")
        print("PASS", mode, len(image), "bytes, ota_0 / ota_1", slots[0, 16], slots[0, 17])
        if mode == "commission":
            try:
                sign_image(key, image, version, "1.0.3", -1, folder / "rejected")
            except ValueError:
                continue
            raise AssertionError("commissioning binary accepted")
        releases = build / "store"
        manifest = sign_image(key, image, version, "1.0.4", -1, releases)
        m, _, stream = open_release(releases, manifest["release_id"], pub.read_bytes())
        with stream:
            assert stream.read() == image and m == manifest
        for suffix in ("bootloader.", "partitions.", "merged."):
            try:
                sign_image(key, (output / f"AyuKost_OTA.ino.{suffix}bin").read_bytes(),
                           version, "1.0.4", -1, folder / "rejected")
            except ValueError:
                continue
            raise AssertionError("invalid image accepted")
        user = Path(os.environ.get("ARDUINO_DIRECTORIES_USER", Path.home() / "Arduino"))
        inc = user / "libraries/ArduinoJson/src"
        run("g++", "-std=c++17", "-I", inc, "-I", ROOT / "firmware/src",
            ROOT / "tests/ota_manifest_host.cpp", "-o", build / "parser")
        run(build / "parser", version, input=canonical(manifest))
        print("PASS ephemeral signature and real application readback")


if __name__ == "__main__":
    if not shutil.which("arduino-cli"):
        sys.exit("arduino-cli is required")
    with tempfile.TemporaryDirectory() as tmp:
        verify(Path(tmp))
