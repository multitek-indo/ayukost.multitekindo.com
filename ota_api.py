"""Opt-in OTA API foundation. Not mounted in production.
Mutations intentionally unavailable until authorization, dispatch and device
correlation are integrated. The injected dependency must enforce super admin.
"""
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from ota_releases import validate_manifest
import re

def build_ota_router(repository, release_root, trusted_pem, require_super_admin):
    if not callable(require_super_admin):
        raise ValueError("super admin dependency required")
    root = Path(release_root)
    router = APIRouter(prefix="/api/ota",
                       dependencies=[Depends(require_super_admin)])

    @router.get("/releases")
    def releases():
        result = []
        if not root.exists():
            return result
        for path in sorted(root.iterdir()):
            if path.is_symlink() or not path.is_dir():
                continue
            if not re.fullmatch(r"ayukost-[0-9]+\.[0-9]+\.[0-9]+", path.name):
                continue
            try:
                with (path / "manifest.json").open("rb") as f:
                    raw = f.read(4097)
                with (path / "manifest.sig").open("rb") as f:
                    sig = f.read(73)
                manifest = validate_manifest(raw, sig, trusted_pem)
                image = path / "firmware.bin"
                if manifest["release_id"] != path.name or image.is_symlink() or not image.is_file():
                    continue
                if image.stat().st_size != manifest["size"]:
                    continue
                result.append(manifest)
            except Exception:
                # Fail closed; operational logging is required before mounting.
                continue
        return result

    @router.get("/jobs/{job_id}")
    def get_job(job_id: str):
        if not re.fullmatch("[0-9a-f]{32}", job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        job = repository.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return job

    return router
# Listing validates signed metadata and file size, not the current binary hash.
# No upload, activation, cancellation or binary distribution endpoints yet.
