"""Super Admin endpoints and a separate, short-lived, job-scoped device download."""
import asyncio
import base64
import logging
import json
import socket
import struct
import io
import stat
import os
import shutil
import re
import sqlite3
import tempfile
from contextlib import contextmanager
from typing import Literal
from types import SimpleNamespace

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.background import BackgroundTask

import mqtt_service
import storage
from ota_releases import catalog, open_release, publish_release, validate_manifest, private_root, public_key, _open
from ota_releases import MAX_IMAGE, version
from ota_repository import public
from ota_service import metadata_hash

logger = logging.getLogger("uvicorn.error")

def signer_available():
    try:
        return stat.S_ISSOCK(os.stat('/run/ayukost-signer.sock').st_mode)
    except OSError:
        return False

# Bound concurrent memory and signer requests per web process.
automatic_upload_lock = asyncio.Lock()


class Download(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    room: int = Field(ge=1, le=60)
    release_id: str = Field(max_length=32)
    revision: str = Field(pattern="^[0-9a-f]{64}$")


class Approval(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: int = Field(ge=0)
    confirm_room: int = Field(ge=1, le=60)


@contextmanager
def checked():
    try:
        yield
    except (OSError, ValueError, InvalidSignature, UnsupportedAlgorithm, sqlite3.Error):
        raise HTTPException(409, "Periksa tanda tangan, berkas, status perangkat dan batas peluncuran.") from None


def service(req):
    ota = req.app.state.bridge.ota
    if not ota:
        raise HTTPException(404, "OTA LAB tidak aktif.")
    return ota


def release_store(req):
    """Storage enabled by provisioned trust key only; never creates a coordinator or publishes MQTT."""
    ota = req.app.state.bridge.ota
    if ota:
        return ota
    root = storage.ROOT / "firmware-repository"
    if not (root / "public.pem").is_file():
        return None
    with checked():
        root = private_root(root)
        with _open(root / "public.pem", 2048) as key_file:
            pem = key_file.read()
        public_key(pem)
        return SimpleNamespace(releases=private_root(root / "releases"), pem=pem)


def build_ota_router(authorize, reauthenticate=None):
    router = APIRouter(prefix="/api/ota")

    def admin(req: Request):
        with authorize(req, admin=True) as (_, user):
            return user["name"]

    @router.get("")
    def overview(req: Request, actor=Depends(admin)):
        ota = req.app.state.bridge.ota
        if not ota:
            bridge = req.app.state.bridge
            devices = []
            for unit in mqtt_service.snapshot():
                status = bridge.status(unit)
                devices.append(dict(room=unit["room"], online=status["online"],
                                    presence=status["presence"], board=status["board"],
                                    version=status["firmware"], kind=status["kind"]))
            try:
                store = release_store(req)
                releases = list(catalog(store.releases, store.pem)) if store else []
            except (HTTPException, OSError, ValueError):
                logger.warning("Firmware repository unavailable; inventory remains active")
                store, releases = None, []
            return dict(enabled=False, activation=False, devices=devices,
                        repository_enabled=bool(store),
                        automatic_signing=bool(store) and signer_available(),
                        releases=releases, jobs=[])
        with checked():
            return dict(enabled=True, activation=ota.activation,
                        production_pilot=ota.production_pilot,
                        automatic_signing=ota.production_pilot and signer_available(),
                        devices=[ota.readiness(u) for u in mqtt_service.snapshot()],
                        releases=[dict(m, rollout=ota.repo.policy(m["release_id"]))
                                  for m in catalog(ota.releases, ota.pem)],
                        jobs=[public(r) for r in ota.repo.jobs()])

    @router.get("/releases")
    def releases(req: Request, actor=Depends(admin)):
        ota = release_store(req)
        if not ota:
            raise HTTPException(404, "Firmware repository tidak aktif.")
        with checked():
            return list(catalog(ota.releases, ota.pem))

    @router.put("/releases")
    async def publish(req: Request, actor=Depends(admin)):
        ota = release_store(req)
        if not ota:
            raise HTTPException(404, "Firmware repository tidak aktif.")
        with checked(), tempfile.TemporaryFile(dir=ota.releases) as f:
            meta = req.headers.get("x-ota-manifest", "")
            signature = req.headers.get("x-ota-signature", "")
            if len(meta) > 684 or len(signature) > 96:
                raise ValueError()
            raw = base64.b64decode(meta, validate=True)
            sig = base64.b64decode(signature, validate=True)
            m = validate_manifest(raw, sig, ota.pem)
            if int(req.headers.get("content-length", "-1")) != m["size"]:
                raise ValueError()
            size = 0
            async for chunk in req.stream():
                size += len(chunk)
                if size > m["size"]:
                    raise ValueError()
                await asyncio.to_thread(f.write, chunk)
            if size != m["size"] or actor != await asyncio.to_thread(admin, req):
                raise ValueError()
            f.seek(0)
            result = await asyncio.to_thread(publish_release, ota.releases, f, raw, sig, ota.pem)
            logger.info("Rilis firmware %s aktor=%s", m["release_id"], actor)
            return result

    @router.put("/releases/automatic")
    async def publish_automatic(req: Request, actor=Depends(admin)):
        if automatic_upload_lock.locked():
            raise HTTPException(429, 'Upload lain sedang berjalan.')
        async with automatic_upload_lock:
            return await automatic_upload(req, actor)

    async def automatic_upload(req, actor):
        # Repository only; never enables the OTA coordinator.
        if req.app.state.bridge.ota and not req.app.state.bridge.ota.production_pilot:
            raise HTTPException(409, "Gunakan penandatanganan offline untuk LAB.")
        store = release_store(req)
        if not store:
            raise HTTPException(404, "Firmware repository tidak aktif.")
        if reauthenticate is None:
            raise HTTPException(503, 'Autentikasi ulang tidak tersedia.')
        credential = req.headers.get('x-ota-confirm', '')
        if not credential or len(credential) > 1024:
            raise HTTPException(403, 'Konfirmasi kata sandi diperlukan.')
        with checked():
            password = base64.b64decode(credential, validate=True).decode('utf-8')
        await asyncio.to_thread(reauthenticate, req, password)
        if not signer_available():
            raise HTTPException(503, 'Signing service tidak tersedia.')
        with checked():
            size = int(req.headers.get("content-length", "-1"))
            target = req.headers.get("x-ota-version", "")
            minimum = req.headers.get("x-ota-minimum-version", "")
            pin = int(req.headers.get("x-ota-contact-pin", "-1"))
            if not 288 <= size <= MAX_IMAGE or version(minimum) >= version(target) or pin not in (-1, 32, 33):
                raise ValueError()
            if (store.releases / ("ayukost-" + target)).exists():
                raise ValueError()
            if shutil.disk_usage(store.releases).free < size * 3 + 128 * 1024 * 1024:
                raise HTTPException(507, 'Ruang penyimpanan tidak cukup.')
            image = bytearray()
            try:
                async with asyncio.timeout(120):
                    async for chunk in req.stream():
                        if len(image) + len(chunk) > size:
                            raise ValueError()
                        image.extend(chunk)
            except TimeoutError:
                raise HTTPException(408, 'Upload melewati batas waktu.') from None
            if len(image) != size or actor != await asyncio.to_thread(admin, req):
                raise ValueError()
            def sign():
                meta = json.dumps(dict(size=size, version=target, minimum_version=minimum,
                                       contact_pin=pin)).encode()
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                    conn.settimeout(45)
                    conn.connect("/run/ayukost-signer.sock")
                    conn.sendall(struct.pack("!I", len(meta)) + meta)
                    conn.sendall(image)
                    def read(n):
                        buf = bytearray()
                        while len(buf) < n:
                            part = conn.recv(n-len(buf))
                            if not part:
                                raise ValueError()
                            buf.extend(part)
                        return bytes(buf)
                    length, = struct.unpack("!I", read(4))
                    if not 1 <= length <= 1024:
                        raise ValueError()
                    result = json.loads(read(length))
                    if set(result) != {"manifest", "signature"}:
                        raise ValueError()
                    return (base64.b64decode(result["manifest"], validate=True),
                            base64.b64decode(result["signature"], validate=True))
            raw, sig = await asyncio.to_thread(sign)
            if actor != await asyncio.to_thread(admin, req):
                raise ValueError()
            m = validate_manifest(raw, sig, store.pem)
            if (m["version"], m["minimum_version"], m["contact_pin"]) != (target, minimum, pin):
                raise ValueError()
            result = await asyncio.to_thread(publish_release, store.releases, io.BytesIO(image), raw, sig, store.pem)
            logger.info("Rilis firmware otomatis %s aktor=%s sha256=%s", target, actor, m["sha256"])
            return result

    @router.post("/jobs")
    def create(req: Request, data: Download, actor=Depends(admin)):
        with checked():
            return service(req).start(data.room, data.release_id, data.revision, actor)

    @router.get("/jobs/{job}")
    def history(req: Request, job: str, actor=Depends(admin)):
        repo = service(req).repo
        row = repo.get(job)
        if not row:
            raise HTTPException(404, "Job tidak ditemukan.")
        return dict(**public(row), events=repo.history(job))

    @router.post("/jobs/{job}/{action}")
    def change(req: Request, job: str, action: Literal["activate", "cancel", "reconcile"],
               data: Approval, actor=Depends(admin)):
        ota = service(req)
        with checked():
            row = ota.repo.get(job)
            if not row or row["room"] != data.confirm_room:
                raise ValueError()
            return ota.action(job, data.revision, action, actor)

    @router.get("/permit/{job}")
    def permit(req: Request, job: str):
        ota = service(req)
        match = re.fullmatch("Bearer ([a-f0-9]{48})", req.headers.get("authorization", ""))
        if not match or mqtt_service.MONITOR_ONLY:
            raise HTTPException(403, "Akses ditolak.")
        with checked(), ota.lock:
            row = ota.repo.get(job)
            if not row or row["state"] != "activating":
                raise ValueError()
            ota._validate(mqtt_service.snapshot()[row["room"] - 1], row, activate=True)
            row = ota.repo.activation_permit(job, match[1])
            fields = ("id", "release_id", "board", "session", "sequence", "command_rev")
            return PlainTextResponse("|".join(str(row[k]) for k in fields))

    @router.get("/image/{job}")
    def image(req: Request, job: str):
        ota = service(req)
        match = re.fullmatch("Bearer ([a-f0-9]{48})", req.headers.get("authorization", ""))
        if not match or mqtt_service.MONITOR_ONLY:
            raise HTTPException(403, "Akses ditolak.")
        with checked():
            row = ota.repo.image_job(job, match[1])
            u = mqtt_service.snapshot()[row["room"] - 1]
            ota._validate(u, row)
            m, _, file = open_release(ota.releases, row["release_id"], ota.pem)
            try:
                if metadata_hash(m) != row["manifest_hash"]:
                    raise ValueError()
                ota.repo.image_job(job, match[1], claim=True)
                return StreamingResponse(iter(lambda: file.read(65536), b""),
                                         headers={"Content-Length": str(m["size"])},
                                         media_type="application/octet-stream",
                                         background=BackgroundTask(file.close))
            except BaseException:
                file.close()
                raise

    return router
