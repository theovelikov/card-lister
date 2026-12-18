"""Learned revise-channel cache.

eBay's Trading-API ``ReviseItem`` is rejected for Inventory-API-managed
listings ("This operation is not allowed for inventory items"), so revising one
always burns a Trading API call before falling back to the Inventory API. We
remember each listing's channel the first time we learn it (on a successful
ReviseItem -> ``trading``; on the inventory-item rejection -> ``inventory``) so
later revises can skip straight to the right API.

Keyed by ``item_id`` and stored in the inventory SQLite DB, so the hint survives
full cache resyncs. A relist mints a new ``item_id`` and re-learns once.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.db.inventory_db import get_inventory_db

TRADING = "trading"
INVENTORY = "inventory"


def get_channel(item_id: str) -> str | None:
    """Return the learned channel for a listing, or ``None`` if unknown."""
    if not item_id:
        return None
    with get_inventory_db() as conn:
        row = conn.execute("SELECT channel FROM listing_channel WHERE item_id = ?", (item_id,)).fetchone()
        return row["channel"] if row else None


def set_channel(item_id: str, channel: str) -> None:
    """Record the channel a listing must be revised through."""
    if not item_id or channel not in (TRADING, INVENTORY):
        return
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            "INSERT INTO listing_channel (item_id, channel, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(item_id) DO UPDATE SET channel = excluded.channel, updated_at = excluded.updated_at",
            (item_id, channel, now),
        )


def clear_channel(item_id: str) -> None:
    """Forget a listing's channel (e.g. a stale ``inventory`` hint that failed)."""
    if not item_id:
        return
    with get_inventory_db() as conn:
        conn.execute("DELETE FROM listing_channel WHERE item_id = ?", (item_id,))


def inventory_managed_ids() -> set[str]:
    """All item_ids known to be Inventory-API-managed (can't be soft-reindexed).

    One query for the whole set, so the diagnosis audit can flag rows without an
    N+1 of :func:`get_channel`. Best-effort and learned-only — an item we've
    never tried to revise won't appear yet."""
    with get_inventory_db() as conn:
        rows = conn.execute("SELECT item_id FROM listing_channel WHERE channel = ?", (INVENTORY,)).fetchall()
    return {r["item_id"] for r in rows}
