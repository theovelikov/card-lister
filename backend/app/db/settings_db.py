"""Settings persistence — key-value store in the inventory SQLite database."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from app.db.inventory_db import get_inventory_db


def get_setting(key: str) -> str | None:
    """Get a setting value by key. Returns None if not found."""
    with get_inventory_db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None


def save_setting(key: str, value: str) -> None:
    """Upsert a setting value."""
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
            "updated_at = excluded.updated_at",
            (key, value, now),
        )


def get_all_settings() -> dict[str, str]:
    """Return all settings as a dict."""
    with get_inventory_db() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}


_LEGACY_TITLE_TEMPLATE = "Pokemon {name} {card_number} {set_name} {rarity} {finish} {condition} TCG"
_BRAND_TITLE_TEMPLATE = "{brand} {name} {card_number} {set_name} {rarity} {finish} {condition} TCG"


def get_ebay_export_settings() -> dict | None:
    """Load persisted EbayExportSettings from the database."""
    raw = get_setting("ebay_export_settings")
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(data, dict) and data.get("title_template") == _LEGACY_TITLE_TEMPLATE:
        data["title_template"] = _BRAND_TITLE_TEMPLATE
    return data


def save_ebay_export_settings(settings_dict: dict) -> None:
    """Persist EbayExportSettings to the database."""
    save_setting("ebay_export_settings", json.dumps(settings_dict))
