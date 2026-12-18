"""Watcher router – status, configuration, and control for the scan watcher."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.config import DATA_DIR, settings
from app.db import watcher_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/watcher", tags=["watcher"])

NUM_SLOTS = 2

# ---------------------------------------------------------------------------
# Per-slot config model + module-level state
# ---------------------------------------------------------------------------


class WatcherSlotConfig(BaseModel):
    enabled: bool = False
    directory: str = ""
    mode: str = "front-back"
    language: str = "en"
    game: str = "pokemon"
    debounce_seconds: float = 5.0
    move_processed: bool = True
    image_extensions: str = ".jpg,.jpeg,.png,.tiff,.tif,.bmp,.heic,.heif"


_watcher_configs: list[WatcherSlotConfig] = [WatcherSlotConfig() for _ in range(NUM_SLOTS)]


def get_watcher_configs() -> list[WatcherSlotConfig]:
    return _watcher_configs


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class WatcherConfigRequest(BaseModel):
    enabled: bool | None = None
    directory: str | None = None
    mode: str | None = None
    language: str | None = None
    game: str | None = None
    debounce_seconds: float | None = None
    move_processed: bool | None = None
    image_extensions: str | None = None


class ExcludedSetsRequest(BaseModel):
    excluded_set_ids: list[str]


class ValidateDirectoryRequest(BaseModel):
    directory: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _validate_slot(slot: int) -> None:
    if slot < 0 or slot >= NUM_SLOTS:
        raise HTTPException(status_code=400, detail=f"slot must be 0..{NUM_SLOTS - 1}")


def _slot_status(slot: int) -> dict:
    from app.services.scan_watcher import get_watcher

    cfg = _watcher_configs[slot]
    watcher = get_watcher(slot)
    if watcher is None or not watcher.is_running():
        return {
            "slot": slot,
            "enabled": cfg.enabled,
            "running": False,
            "watch_directory": cfg.directory or None,
            "mode": cfg.mode,
            "language": cfg.language,
            "game": cfg.game,
            "debounce_seconds": cfg.debounce_seconds,
            "move_processed": cfg.move_processed,
            "image_extensions": sorted(ext.strip() for ext in cfg.image_extensions.split(",") if ext.strip()),
            "pending_subfolders": [],
            "pending_file_count": 0,
        }
    status = watcher.get_status()
    status["enabled"] = True
    return status


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/status")
def watcher_status():
    error_summary = watcher_db.get_error_summary()
    return {
        "watchers": [_slot_status(s) for s in range(NUM_SLOTS)],
        "stats": watcher_db.get_stats(),
        "error_summary": error_summary,
    }


@router.post("/configure/{slot}")
def configure_watcher_slot(slot: int, body: WatcherConfigRequest):
    """Update settings for one watcher slot and restart if running."""
    _validate_slot(slot)
    from app.services.scan_watcher import get_watcher, start_watcher, stop_watcher

    cfg = _watcher_configs[slot]

    if body.directory is not None:
        d = Path(body.directory)
        if body.directory and not d.is_dir():
            raise HTTPException(status_code=400, detail=f"Directory does not exist: {body.directory}")

    if body.enabled is not None:
        cfg.enabled = body.enabled
    if body.directory is not None:
        cfg.directory = body.directory
    if body.mode is not None:
        if body.mode not in ("front-back", "front-only"):
            raise HTTPException(status_code=400, detail="mode must be 'front-back' or 'front-only'")
        cfg.mode = body.mode
    if body.language is not None:
        if body.language not in ("en", "ja", "ch"):
            raise HTTPException(status_code=400, detail="language must be 'en', 'ja', or 'ch'")
        cfg.language = body.language
    if body.game is not None:
        if body.game not in ("pokemon", "mtg"):
            raise HTTPException(status_code=400, detail="game must be 'pokemon' or 'mtg'")
        cfg.game = body.game
    if body.debounce_seconds is not None:
        if not (1.0 <= body.debounce_seconds <= 30.0):
            raise HTTPException(status_code=400, detail="debounce_seconds must be between 1 and 30")
        cfg.debounce_seconds = body.debounce_seconds
    if body.move_processed is not None:
        cfg.move_processed = body.move_processed
    if body.image_extensions is not None:
        cfg.image_extensions = body.image_extensions

    _persist_watcher_settings()
    logger.info("Watcher slot %d settings saved: enabled=%s, directory=%s", slot, cfg.enabled, cfg.directory)

    watcher = get_watcher(slot)
    needs_restart = False

    if cfg.enabled and cfg.directory:
        if (
            watcher is None
            or not watcher.is_running()
            or (
                str(watcher._watch_dir) != cfg.directory
                or watcher._mode != cfg.mode
                or watcher._language != cfg.language
                or watcher._game != cfg.game
                or watcher._debounce_seconds != cfg.debounce_seconds
                or watcher._move_processed != cfg.move_processed
                or watcher._image_extensions
                != set(ext.strip() for ext in cfg.image_extensions.split(",") if ext.strip())
            )
        ):
            needs_restart = True

        if needs_restart:
            try:
                start_watcher(
                    slot,
                    watch_dir=cfg.directory,
                    debounce_seconds=cfg.debounce_seconds,
                    mode=cfg.mode,
                    language=cfg.language,
                    game=cfg.game,
                    move_processed=cfg.move_processed,
                    image_extensions=cfg.image_extensions,
                )
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {"status": "ok", "running": True, "restarted": needs_restart}
    if watcher and watcher.is_running():
        logger.info("Disabling watcher slot %d — stopping…", slot)
        stop_watcher(slot)
    return {"status": "ok", "running": False, "restarted": False}


@router.post("/restart/{slot}")
def restart_watcher_slot(slot: int):
    """Stop and restart one watcher slot with current settings."""
    _validate_slot(slot)
    from app.services.scan_watcher import start_watcher, stop_watcher

    cfg = _watcher_configs[slot]
    stop_watcher(slot)
    if cfg.enabled and cfg.directory:
        try:
            start_watcher(
                slot,
                watch_dir=cfg.directory,
                debounce_seconds=cfg.debounce_seconds,
                mode=cfg.mode,
                language=cfg.language,
                game=cfg.game,
                move_processed=cfg.move_processed,
                image_extensions=cfg.image_extensions,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {"status": "restarted", "running": True}
    return {"status": "not_configured", "running": False}


@router.post("/scan-now/{slot}")
def scan_now_slot(slot: int):
    """Manually trigger a scan of existing unprocessed files for one slot."""
    _validate_slot(slot)
    from app.services.scan_watcher import get_watcher

    watcher = get_watcher(slot)
    if watcher is None or not watcher.is_running():
        raise HTTPException(status_code=400, detail=f"Watcher slot {slot} is not running")

    watcher._pool.submit(watcher._initial_scan)
    return {"status": "scan_triggered"}


@router.post("/validate-directory")
def validate_directory(body: ValidateDirectoryRequest):
    """Check if a directory exists and list its subfolders."""
    d = Path(body.directory)
    exists = d.exists()
    is_dir = d.is_dir()
    readable = os.access(str(d), os.R_OK) if exists else False

    subfolders: list[str] = []
    if is_dir and readable:
        try:
            subfolders = sorted(
                entry.name
                for entry in d.iterdir()
                if entry.is_dir() and not entry.name.startswith("_") and not entry.name.startswith(".")
            )
        except PermissionError:
            readable = False

    return {
        "valid": is_dir and readable,
        "exists": exists,
        "readable": readable,
        "subfolder_count": len(subfolders),
        "subfolders": subfolders,
    }


class BrowseDirectoryRequest(BaseModel):
    path: str | None = None


@router.post("/browse-directory")
def browse_directory(body: BrowseDirectoryRequest):
    """List subdirectories of a given path for the folder picker UI."""
    if body.path:
        d = Path(body.path)
    else:
        d = Path.home()

    if not d.is_dir():
        raise HTTPException(status_code=400, detail=f"Not a directory: {body.path}")
    if not os.access(str(d), os.R_OK):
        raise HTTPException(status_code=400, detail=f"Not readable: {body.path}")

    entries: list[dict] = []
    try:
        for entry in sorted(d.iterdir(), key=lambda e: e.name.lower()):
            if not entry.is_dir():
                continue
            if entry.name.startswith("."):
                continue
            entries.append(
                {
                    "name": entry.name,
                    "path": str(entry),
                }
            )
    except PermissionError:
        raise HTTPException(status_code=403, detail="Permission denied")

    parent = str(d.parent) if d != d.parent else None

    return {
        "current": str(d),
        "parent": parent,
        "directories": entries,
    }


@router.post("/retry-errors")
def retry_errors(
    subfolder: str | None = Query(None, description="Retry only this subfolder's errors"),
):
    """Clear error records and trigger a re-scan so the watcher retries failed files."""
    from app.services.scan_watcher import NUM_WATCHER_SLOTS, get_watcher

    cleared = watcher_db.clear_error_files(subfolder)
    if cleared == 0:
        return {"cleared": 0, "scan_triggered": False}

    scan_triggered = False
    for s in range(NUM_WATCHER_SLOTS):
        watcher = get_watcher(s)
        if watcher and watcher.is_running():
            watcher._pool.submit(watcher._initial_scan)
            scan_triggered = True

    return {"cleared": cleared, "scan_triggered": scan_triggered, "subfolder": subfolder}


@router.delete("/processed")
def clear_processed(
    subfolder: str | None = Query(None, description="Clear only this subfolder's records"),
):
    """Clear processed file tracking records (allows re-processing)."""
    count = watcher_db.clear_processed_files(subfolder)
    return {"cleared": count, "subfolder": subfolder}


# ---------------------------------------------------------------------------
# Excluded sets
# ---------------------------------------------------------------------------


@router.get("/excluded-sets")
def get_excluded_sets():
    """Return the current set exclusion list and defaults."""
    from app.services.identification.hash_index import DEFAULT_EXCLUDED_SET_IDS

    return {
        "excluded_set_ids": settings.excluded_set_ids or sorted(DEFAULT_EXCLUDED_SET_IDS),
        "defaults": sorted(DEFAULT_EXCLUDED_SET_IDS),
    }


@router.put("/excluded-sets")
def update_excluded_sets(body: ExcludedSetsRequest):
    """Replace the excluded-set list, persist, and rebuild the hash index."""
    from app.services.identification import CardIdentifier

    settings.excluded_set_ids = body.excluded_set_ids
    _persist_watcher_settings()

    # Atomic swap — never clears the live index in place, so concurrent identify()
    # calls (e.g. an in-progress watcher scan) never see a half-built index.
    CardIdentifier.rebuild()

    return {
        "status": "ok",
        "excluded_count": len(body.excluded_set_ids),
    }


# ---------------------------------------------------------------------------
# Settings persistence
# ---------------------------------------------------------------------------

_WATCHER_SETTINGS_FILE = DATA_DIR / "watcher_settings.json"


def _persist_watcher_settings() -> None:
    """Save current watcher settings to a JSON file (version 2 format)."""
    data = {
        "version": 2,
        "watchers": [cfg.model_dump() for cfg in _watcher_configs],
        "excluded_set_ids": settings.excluded_set_ids,
    }
    _WATCHER_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    _WATCHER_SETTINGS_FILE.write_text(json.dumps(data, indent=2))


def load_persisted_watcher_settings() -> None:
    """Load watcher settings from the persisted JSON file, with v1→v2 migration."""
    global _watcher_configs
    try:
        data = json.loads(_WATCHER_SETTINGS_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return

    if "excluded_set_ids" in data:
        settings.excluded_set_ids = data["excluded_set_ids"]

    if data.get("version", 1) >= 2:
        watchers_raw = data.get("watchers", [])
        for i in range(NUM_SLOTS):
            if i < len(watchers_raw):
                _watcher_configs[i] = WatcherSlotConfig(**watchers_raw[i])
    else:
        # v1 migration: old flat format → slot 0
        _watcher_configs[0] = WatcherSlotConfig(
            enabled=data.get("watcher_enabled", False),
            directory=data.get("watcher_directory", ""),
            debounce_seconds=data.get("watcher_debounce_seconds", 5.0),
            mode=data.get("watcher_mode", "front-back"),
            language=data.get("watcher_language", "en"),
            move_processed=data.get("watcher_move_processed", True),
            image_extensions=data.get("watcher_image_extensions", ".jpg,.jpeg,.png,.tiff,.tif,.bmp,.heic,.heif"),
        )
        _watcher_configs[1] = WatcherSlotConfig()
        _persist_watcher_settings()
        logger.info("Migrated watcher settings from v1 to v2 format")

    # Sync global settings fields for backward compat with any code
    # still reading from the settings object
    cfg0 = _watcher_configs[0]
    settings.watcher_enabled = cfg0.enabled
    settings.watcher_directory = cfg0.directory
    settings.watcher_debounce_seconds = cfg0.debounce_seconds
    settings.watcher_mode = cfg0.mode
    settings.watcher_language = cfg0.language
    settings.watcher_move_processed = cfg0.move_processed
    settings.watcher_image_extensions = cfg0.image_extensions
