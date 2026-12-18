"""Persistence for staged Card Kingdom sell orders.

An order lives between the CSV being generated and the user confirming they
submitted it on cardkingdom.com. Until that confirmation nothing has left eBay,
so the row is the only record that a submission is in flight.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from app.db.inventory_db import get_inventory_db

STATUS_AWAITING = "awaiting_confirmation"
STATUS_COMPLETED = "completed"
STATUS_CANCELLED = "cancelled"

_JSON_FIELDS = ("storage_locations", "accepted_locations", "takedown_json")


def _row_to_order(row) -> dict[str, Any]:
    order = dict(row)
    for field in _JSON_FIELDS:
        raw = order.get(field)
        try:
            order[field] = json.loads(raw) if raw else None
        except (TypeError, ValueError):
            order[field] = None
    return order


def create_order(
    order_id: str,
    storage_locations: list[str],
    csv_content: str,
    *,
    card_count: int,
    line_count: int,
    estimated_cash: float,
    estimated_market: float,
) -> dict[str, Any]:
    with get_inventory_db() as conn:
        conn.execute(
            """
            INSERT INTO cardkingdom_sell_orders (
                order_id, status, storage_locations, csv_content,
                card_count, line_count, estimated_cash, estimated_market, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                STATUS_AWAITING,
                json.dumps(storage_locations),
                csv_content,
                card_count,
                line_count,
                estimated_cash,
                estimated_market,
                datetime.now(UTC).isoformat(),
            ),
        )
    return get_order(order_id)  # type: ignore[return-value]


def get_order(order_id: str) -> dict[str, Any] | None:
    with get_inventory_db() as conn:
        row = conn.execute("SELECT * FROM cardkingdom_sell_orders WHERE order_id = ?", (order_id,)).fetchone()
    return _row_to_order(row) if row else None


def list_orders(status: str | None = None) -> list[dict[str, Any]]:
    with get_inventory_db() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM cardkingdom_sell_orders WHERE status = ? ORDER BY created_at DESC", (status,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM cardkingdom_sell_orders ORDER BY created_at DESC").fetchall()
    return [_row_to_order(row) for row in rows]


def complete_order(order_id: str, accepted_locations: list[str], takedowns: list[dict], error: str | None) -> None:
    with get_inventory_db() as conn:
        conn.execute(
            """UPDATE cardkingdom_sell_orders
               SET status = ?, accepted_locations = ?, takedown_json = ?, error = ?, confirmed_at = ?
               WHERE order_id = ?""",
            (
                STATUS_COMPLETED,
                json.dumps(accepted_locations),
                json.dumps(takedowns),
                error,
                datetime.now(UTC).isoformat(),
                order_id,
            ),
        )


def cancel_order(order_id: str) -> None:
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE cardkingdom_sell_orders SET status = ? WHERE order_id = ? AND status = ?",
            (STATUS_CANCELLED, order_id, STATUS_AWAITING),
        )
