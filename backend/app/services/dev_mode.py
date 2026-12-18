from __future__ import annotations

import json
import logging
import os
import sqlite3
from pathlib import Path

from fastapi import HTTPException

from app.config import DATA_DIR
from app.db.base import connect_readonly
from app.infrastructure.atomic_file import atomic_write_text

logger = logging.getLogger(__name__)

STATE_PATH = DATA_DIR / "dev_mode.json"
INVENTORY_DB_PATH = DATA_DIR / "inventory.db"
PRODUCTION_CACHE_PATH = DATA_DIR / "ebay_inventory_cache_production.json"

_persisted: bool | None = None


def env_forced() -> bool:
    return os.environ.get("CARDLISTER_DEV_MODE", "").strip() == "1"


def _has_inventory_rows(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        conn = connect_readonly(path)
        try:
            return conn.execute("SELECT 1 FROM inventory LIMIT 1").fetchone() is not None
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def is_existing_install() -> bool:
    return PRODUCTION_CACHE_PATH.exists() or _has_inventory_rows(INVENTORY_DB_PATH)


def _read_persisted() -> bool | None:
    try:
        return bool(json.loads(STATE_PATH.read_text())["enabled"])
    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError):
        return None


def _write_persisted(enabled: bool) -> None:
    global _persisted
    atomic_write_text(STATE_PATH, json.dumps({"enabled": enabled}))
    _persisted = enabled


def migrate() -> bool:
    global _persisted
    _persisted = _read_persisted()
    if _persisted is None:
        enabled = is_existing_install()
        _write_persisted(enabled)
        if enabled:
            logger.info("Developer mode turned on for this existing install")
    return bool(_persisted)


def is_enabled() -> bool:
    if env_forced():
        return True
    if _persisted is None:
        return migrate()
    return _persisted


def set_enabled(enabled: bool) -> bool:
    _write_persisted(enabled)
    return is_enabled()


def require_dev_mode() -> None:
    if not is_enabled():
        raise HTTPException(status_code=404, detail="Not Found")
