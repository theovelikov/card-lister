"""Card Kingdom buylist queue.

Cards chosen in a session's Card Kingdom preflight are parked here instead of
being downloaded straight away, so several scan sessions can be gathered into
one buylist submission. The queue holds the Review-built listing item itself,
so an export re-validates every card against the buylist as it stands that day
rather than trusting prices captured when it was queued.

Rows are only removed when the user removes them.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from app.db.inventory_db import get_inventory_db

# The photos Review attaches for eBay publishing are megabytes of base64 and
# mean nothing to a buylist CSV, so they never reach the queue.
_DROPPED_FIELDS = ("front_image_b64", "back_image_b64")


def slot_queue_key(location_label: str, position: int | str) -> str:
    """The queue key for a storage slot.

    Split out so callers holding only a ``storage_location`` string (the Card
    Kingdom sell flow confirms by slot, not by listing item) address the same
    row ``queue_key`` would have written.
    """
    return f"slot:{location_label}#{position}"


def queue_key(item: dict[str, Any]) -> str:
    """Identify the physical copy a queued row stands for.

    Storage slot first — that is the one identifier that survives re-scans and
    tells two copies of the same printing apart. SKU next, then the card itself,
    so a card with neither still queues (and re-queues onto the same row).
    """
    storage = item.get("storage") or {}
    label = storage.get("locationLabel")
    position = storage.get("position")
    if label and position is not None:
        return slot_queue_key(label, position)

    sku = item.get("custom_label")
    if sku:
        return f"sku:{sku}"

    card = item.get("card") or {}
    session_id = item.get("source_session_id") or ""
    return f"card:{session_id}:{card.get('id', '')}:{item.get('finish', '')}"


def _storage_label(item: dict[str, Any]) -> str | None:
    storage = item.get("storage") or {}
    label = storage.get("locationLabel")
    position = storage.get("position")
    return f"{label} #{position}" if label and position is not None else None


def _card_name(card: dict[str, Any]) -> str:
    return card.get("name_en") or card.get("name") or ""


def add_items(items: list[dict[str, Any]]) -> dict[str, int]:
    """Queue the given listing items, updating any copy already queued."""
    now = datetime.now(UTC).isoformat()
    added = 0
    updated = 0
    with get_inventory_db() as conn:
        for item in items:
            key = queue_key(item)
            card = item.get("card") or {}
            stored = {k: v for k, v in item.items() if k not in _DROPPED_FIELDS}
            existing = conn.execute("SELECT 1 FROM cardkingdom_queue WHERE queue_key = ?", (key,)).fetchone()
            conn.execute(
                """
                INSERT INTO cardkingdom_queue (
                    queue_key, card_id, card_name, edition, finish, quantity,
                    storage_label, session_id, item_json, added_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(queue_key) DO UPDATE SET
                    card_id = excluded.card_id,
                    card_name = excluded.card_name,
                    edition = excluded.edition,
                    finish = excluded.finish,
                    quantity = excluded.quantity,
                    storage_label = excluded.storage_label,
                    session_id = excluded.session_id,
                    item_json = excluded.item_json
                """,
                (
                    key,
                    card.get("id", ""),
                    _card_name(card),
                    card.get("set_name", ""),
                    item.get("finish", ""),
                    max(int(item.get("quantity") or 1), 1),
                    _storage_label(item),
                    item.get("source_session_id"),
                    json.dumps(stored),
                    now,
                ),
            )
            if existing:
                updated += 1
            else:
                added += 1
    return {"added": added, "updated": updated, "total": count()}


def list_items() -> list[dict[str, Any]]:
    """Every queued card, oldest first, each with its listing item rebuilt.

    Insertion order within a batch, so a session's cards keep the stack order
    the preflight put them in; the queue page sorts by slot for the pull.
    """
    with get_inventory_db() as conn:
        rows = conn.execute("SELECT * FROM cardkingdom_queue ORDER BY added_at, rowid").fetchall()

    queued = []
    for row in rows:
        try:
            item = json.loads(row["item_json"])
        except (TypeError, ValueError):
            continue
        queued.append(
            {
                "queue_key": row["queue_key"],
                "card_name": row["card_name"],
                "edition": row["edition"],
                "finish": row["finish"],
                "quantity": row["quantity"],
                "storage_label": row["storage_label"],
                "session_id": row["session_id"],
                "added_at": row["added_at"],
                "item": item,
            }
        )
    return queued


def count() -> int:
    with get_inventory_db() as conn:
        return int(conn.execute("SELECT COUNT(*) AS n FROM cardkingdom_queue").fetchone()["n"])


def remove_items(keys: list[str]) -> int:
    """Drop the named rows from the queue; returns how many went."""
    if not keys:
        return 0
    with get_inventory_db() as conn:
        placeholders = ",".join("?" for _ in keys)
        cursor = conn.execute(f"DELETE FROM cardkingdom_queue WHERE queue_key IN ({placeholders})", keys)
        return cursor.rowcount


def clear() -> int:
    """Empty the queue (the user's own explicit action — never automatic)."""
    with get_inventory_db() as conn:
        cursor = conn.execute("DELETE FROM cardkingdom_queue")
        return cursor.rowcount
