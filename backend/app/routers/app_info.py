from __future__ import annotations

import asyncio
import os
import tempfile

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.config import APP_VERSION, DATA_DIR, DESKTOP, save_ebay_keys, save_ebay_mode, settings, stored_ebay_keys
from app.infrastructure import data_restore
from app.services import backup, card_db_install, dev_mode, ebay_broker
from app.services.ebay_auth import get_auth_status
from app.services.tesseract import tesseract_info

router = APIRouter(tags=["app"])


class DevModeBody(BaseModel):
    enabled: bool


class EbayKeysBody(BaseModel):
    client_id: str
    client_secret: str | None = None
    ru_name: str


@router.get("/api/health")
def health():
    return {"ok": True}


@router.get("/api/app/info")
async def app_info():
    card_db = await asyncio.to_thread(card_db_install.installed_info)
    tesseract = await asyncio.to_thread(tesseract_info)
    broker_url = await asyncio.to_thread(ebay_broker.broker_url)
    mode = await asyncio.to_thread(ebay_broker.sign_in_mode)
    return {
        "version": APP_VERSION,
        "desktop": DESKTOP,
        "dev_mode": dev_mode.is_enabled(),
        "data_dir": str(DATA_DIR),
        "restore_error": data_restore.restore_error,
        "card_db": card_db,
        "tesseract": tesseract,
        "ebay": {
            "configured": bool(settings.active_client_id and settings.active_client_secret and settings.active_ru_name),
            "connected": bool(get_auth_status().get("connected")),
            "broker_available": bool(broker_url),
            "mode": mode,
        },
    }


@router.post("/api/app/card-db/install")
def install_card_db():
    return card_db_install.start_install()


@router.get("/api/app/card-db/status")
def card_db_status():
    return card_db_install.status()


@router.get("/api/app/dev-mode")
def get_dev_mode():
    return {"enabled": dev_mode.is_enabled()}


@router.put("/api/app/dev-mode")
def put_dev_mode(body: DevModeBody):
    return {"enabled": dev_mode.set_enabled(body.enabled)}


def _ebay_keys_response() -> dict:
    stored = stored_ebay_keys()
    if settings.ebay_client_id or settings.ebay_client_secret or settings.ebay_ru_name:
        source = "env"
    elif stored.get("client_id"):
        source = "settings"
    else:
        source = "none"
    return {
        "client_id": settings.ebay_client_id or stored.get("client_id", ""),
        "has_secret": bool(settings.ebay_client_secret or stored.get("client_secret")),
        "ru_name": settings.ebay_ru_name or stored.get("ru_name", ""),
        "source": source,
    }


@router.get("/api/app/ebay-keys")
def get_ebay_keys():
    return _ebay_keys_response()


@router.put("/api/app/ebay-keys")
def put_ebay_keys(body: EbayKeysBody):
    client_id = body.client_id.strip()
    secret = body.client_secret.strip() if body.client_secret is not None else None
    save_ebay_keys(client_id, secret, body.ru_name.strip())
    if client_id and settings.ebay_use_sandbox and not settings.ebay_sandbox_client_id:
        settings.ebay_use_sandbox = False
        save_ebay_mode(False)
    return _ebay_keys_response()


def _build_backup() -> str:
    fd, path = tempfile.mkstemp(prefix="cardlister-backup-", suffix=".zip")
    try:
        with os.fdopen(fd, "wb") as fh:
            backup.write_backup(fh)
    except BaseException:
        os.unlink(path)
        raise
    return path


@router.get("/api/app/backup")
async def download_backup():
    path = await asyncio.to_thread(_build_backup)
    return FileResponse(
        path,
        media_type="application/zip",
        filename=backup.backup_filename(),
        background=BackgroundTask(os.unlink, path),
    )


@router.post("/api/app/restore")
async def restore_backup(file: UploadFile = File(...)):
    try:
        await asyncio.to_thread(backup.stage_restore, file.file)
    except backup.RestoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "restart_required": True}
