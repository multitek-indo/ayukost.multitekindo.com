"""Create private Arduino IDE pilot ZIPs using the deployed public trust anchor."""
import argparse
import os
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from prepare_ota import prepare, ROOT

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-key", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--pin", type=int, choices=(-1,32,33), default=-1)
    parser.add_argument("--isolated-hardware-lab", required=True, action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    out = args.output.resolve()
    if out.is_relative_to(ROOT.parent):
        raise ValueError("Keep credentials and ZIPs outside Git")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        for mode, version in (("commission", "1.0.4"), ("universal", "1.0.6")):
            build = Path(tmp) / mode
            prepare(SimpleNamespace(output=build, mode=mode, version=version,
                origin="https://ayukost.multitekindo.com", production_pilot=True,
                public_key=args.public_key, config=args.config if mode=="commission" else None,
                pin=args.pin, allow_lab_activation=False))
            sketch = build / "AyuKost_OTA"
            archive = out / f"AyuKost_OTA_{mode}_V{version}.zip"
            with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as z:
                for f in sorted(sketch.iterdir()):
                    z.write(f, f.relative_to(build))
            with zipfile.ZipFile(archive) as z:
                if z.testzip() is not None:
                    raise ValueError("ZIP integrity failure")
                assert ("AyuKost_OTA/ayukost_config.h" in z.namelist()) == (mode=="commission")
            print(archive)
if __name__ == "__main__":
    main()
