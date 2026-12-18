"""Orders CRUD — persists eBay order and line-item data locally."""

from __future__ import annotations

from datetime import UTC, datetime

from app.db.inventory_db import get_inventory_db


def upsert_order(order: dict) -> tuple[bool, str | None]:
    """Insert or update an order. Returns (is_new, old_status_if_changed)."""
    now = datetime.now(UTC).isoformat()
    ebay_order_id = order["order_id"]
    new_status = order["status"]

    with get_inventory_db() as conn:
        existing = conn.execute(
            "SELECT status FROM orders WHERE ebay_order_id = ?",
            (ebay_order_id,),
        ).fetchone()

        if existing is None:
            conn.execute(
                """INSERT INTO orders
                   (ebay_order_id, status, buyer_name, total,
                    ship_to_name, ship_to_address1, ship_to_address2,
                    ship_to_city, ship_to_state, ship_to_postal_code,
                    ship_to_country, buyer_phone,
                    creation_date, synced_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    ebay_order_id,
                    new_status,
                    order.get("buyer_name", ""),
                    order.get("total", 0),
                    order.get("ship_to_name", ""),
                    order.get("ship_to_address1", ""),
                    order.get("ship_to_address2", ""),
                    order.get("ship_to_city", ""),
                    order.get("ship_to_state", ""),
                    order.get("ship_to_postal_code", ""),
                    order.get("ship_to_country", ""),
                    order.get("buyer_phone", ""),
                    order.get("creation_date", ""),
                    now,
                    now,
                ),
            )
            return True, None

        old_status = existing["status"]
        # Backfill the full ship-to address on re-sync: rows created before the
        # address columns existed (or before this order carried them) get filled
        # in without clobbering anything when the fields come back empty.
        conn.execute(
            """UPDATE orders SET
                   status = ?,
                   ship_to_name = COALESCE(NULLIF(?, ''), ship_to_name),
                   ship_to_address1 = COALESCE(NULLIF(?, ''), ship_to_address1),
                   ship_to_address2 = COALESCE(NULLIF(?, ''), ship_to_address2),
                   ship_to_city = COALESCE(NULLIF(?, ''), ship_to_city),
                   ship_to_state = COALESCE(NULLIF(?, ''), ship_to_state),
                   ship_to_postal_code = COALESCE(NULLIF(?, ''), ship_to_postal_code),
                   ship_to_country = COALESCE(NULLIF(?, ''), ship_to_country),
                   buyer_phone = COALESCE(NULLIF(?, ''), buyer_phone),
                   updated_at = ?
               WHERE ebay_order_id = ?""",
            (
                new_status,
                order.get("ship_to_name", ""),
                order.get("ship_to_address1", ""),
                order.get("ship_to_address2", ""),
                order.get("ship_to_city", ""),
                order.get("ship_to_state", ""),
                order.get("ship_to_postal_code", ""),
                order.get("ship_to_country", ""),
                order.get("buyer_phone", ""),
                now,
                ebay_order_id,
            ),
        )
        changed = old_status if old_status != new_status else None
        return False, changed


def upsert_order_line_items(order_id: str, line_items: list[dict]) -> None:
    """Insert line items for an order (skip if already present)."""
    with get_inventory_db() as conn:
        existing = conn.execute(
            "SELECT COUNT(*) as cnt FROM order_line_items WHERE order_id = ?",
            (order_id,),
        ).fetchone()
        if existing and existing["cnt"] > 0:
            return  # already imported

        for li in line_items:
            conn.execute(
                """INSERT INTO order_line_items
                   (order_id, ebay_item_id, line_item_id, title, sku, quantity, price)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    order_id,
                    li.get("item_id", ""),
                    li.get("line_item_id", ""),
                    li.get("title", ""),
                    li.get("sku", ""),
                    li.get("quantity", 1),
                    li.get("price", 0),
                ),
            )


def get_order(ebay_order_id: str) -> dict | None:
    """Fetch a persisted order."""
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE ebay_order_id = ?",
            (ebay_order_id,),
        ).fetchone()
        return dict(row) if row else None


def get_order_line_items(order_id: str) -> list[dict]:
    """Get line items for an order."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT * FROM order_line_items WHERE order_id = ? ORDER BY id",
            (order_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def update_order_status(ebay_order_id: str, new_status: str) -> None:
    """Update just the status of a persisted order."""
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE orders SET status = ?, updated_at = ? WHERE ebay_order_id = ?",
            (new_status, now, ebay_order_id),
        )
