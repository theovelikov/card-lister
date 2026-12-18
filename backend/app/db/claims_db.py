"""Shipping-insurance claims persistence.

One row per order flagged as a claimable lost-or-damaged refund. Candidate rows
are recomputed on every sync by ``app.services.shipcover_claims``; user-set fields
— the outcome (filed / paid / denied / dismissed) and the loss-vs-damage reason —
are sticky and never clobbered by a re-sync.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.db.inventory_db import get_inventory_db

# Statuses the user owns. Once a claim reaches one of these, re-syncing refreshes
# only the computed fields (deadline, tracking, …) and leaves the status alone.
USER_STATUSES = {"filed", "paid", "denied", "dismissed"}

# Computed lifecycle statuses the service (re)assigns from the filing window.
COMPUTED_STATUSES = {"too_early", "eligible", "expired"}

_UPSERT_COLS = (
    "ship_date",
    "est_delivery",
    "window_open",
    "deadline",
    "tracking_number",
    "carrier",
    "delivery_status",
    "recoverable_value",
    "refund_total",
    "label_cost",
    "claim_path",
    "buyer_name",
)
# NB: `reason` is absent above on purpose — it's user-set, so the sync reads it
# (get_claim_reasons) to compute the window but never writes it back.


def get_refund_candidates(since_iso: str) -> list[dict]:
    """Shipped orders with a refund on record — the raw pool for lost-package claims.

    ``refund_total > 0`` is the "we gave money back" signal; ``status != CANCELLED``
    drops orders cancelled before they ever shipped. Reason (lost vs. return vs.
    remorse) isn't in this data — the user confirms each candidate downstream.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT ebay_order_id, buyer_name, total, refund_total, creation_date, status, "
            "COALESCE(shipping_cost, 0) AS shipping_cost "
            "FROM orders "
            "WHERE COALESCE(refund_total, 0) > 0 AND status != 'CANCELLED' "
            "AND creation_date >= ? "
            "ORDER BY creation_date DESC",
            (since_iso,),
        ).fetchall()
        return [dict(r) for r in rows]


def upsert_shipcover_claims(claims: list[dict]) -> int:
    """Insert/refresh candidate claim rows. Returns rows written.

    Idempotent. For a row already in a USER_STATUS, only the computed columns are
    refreshed — its status/filed_at/payout/notes are preserved so a re-sync never
    reopens or downgrades a claim the user has already acted on.
    """
    if not claims:
        return 0
    now = datetime.now(UTC).isoformat()
    written = 0
    with get_inventory_db() as conn:
        for c in claims:
            order_id = c["order_id"]
            existing = conn.execute(
                "SELECT status FROM shipcover_claims WHERE order_id = ?",
                (order_id,),
            ).fetchone()
            values = [c.get(col) for col in _UPSERT_COLS]

            if existing is None:
                conn.execute(
                    f"""INSERT INTO shipcover_claims
                        (order_id, {", ".join(_UPSERT_COLS)}, status, synced_at, updated_at)
                        VALUES (?, {", ".join("?" for _ in _UPSERT_COLS)}, ?, ?, ?)""",
                    (order_id, *values, c.get("status", "eligible"), now, now),
                )
            elif existing["status"] in USER_STATUSES:
                # Preserve the user's decision; only refresh computed fields.
                conn.execute(
                    f"""UPDATE shipcover_claims
                        SET {", ".join(f"{col} = ?" for col in _UPSERT_COLS)}, synced_at = ?
                        WHERE order_id = ?""",
                    (*values, now, order_id),
                )
            else:
                conn.execute(
                    f"""UPDATE shipcover_claims
                        SET {", ".join(f"{col} = ?" for col in _UPSERT_COLS)},
                            status = ?, synced_at = ?, updated_at = ?
                        WHERE order_id = ?""",
                    (*values, c.get("status", "eligible"), now, now, order_id),
                )
            written += 1
    return written


def get_shipcover_claims() -> list[dict]:
    """All claims, deadline-ascending, with a card-title summary per order."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            """
            SELECT c.*,
                   (SELECT GROUP_CONCAT(li.title, ' | ')
                      FROM order_line_items li WHERE li.order_id = c.order_id) AS items,
                   (SELECT COUNT(*)
                      FROM order_line_items li WHERE li.order_id = c.order_id) AS item_count
            FROM shipcover_claims c
            ORDER BY (c.deadline IS NULL), c.deadline ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def get_claim_reasons() -> dict[str, str]:
    """order_id → the user's loss/damage call, so a re-sync recomputes the right window."""
    with get_inventory_db() as conn:
        rows = conn.execute("SELECT order_id, COALESCE(reason, 'loss') AS reason FROM shipcover_claims").fetchall()
        return {r["order_id"]: r["reason"] for r in rows}


def set_claim_reason(order_id: str, reason: str, window: dict, status: str) -> bool:
    """Store the loss/damage reason together with the window it implies.

    Reason and window are written as one statement because they can't disagree:
    damage opens the filing window immediately, loss makes it wait. Returns False
    if the order isn't a tracked claim.
    """
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        cur = conn.execute(
            """UPDATE shipcover_claims
               SET reason = ?, est_delivery = ?, window_open = ?, deadline = ?,
                   status = ?, updated_at = ?
               WHERE order_id = ?""",
            (
                reason,
                window.get("est_delivery"),
                window.get("window_open"),
                window.get("deadline"),
                status,
                now,
                order_id,
            ),
        )
        return cur.rowcount > 0


def get_shipcover_claim(order_id: str) -> dict | None:
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT * FROM shipcover_claims WHERE order_id = ?",
            (order_id,),
        ).fetchone()
        return dict(row) if row else None


def set_claim_status(
    order_id: str,
    status: str,
    *,
    payout_amount: float | None = None,
    notes: str | None = None,
) -> bool:
    """Set a user-owned outcome on a claim. Returns False if the order is unknown.

    Stamps ``filed_at`` the first time a claim is marked ``filed``.
    """
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT filed_at FROM shipcover_claims WHERE order_id = ?",
            (order_id,),
        ).fetchone()
        if row is None:
            return False
        filed_at = row["filed_at"]
        if status == "filed" and not filed_at:
            filed_at = now
        conn.execute(
            """UPDATE shipcover_claims
               SET status = ?, filed_at = ?, payout_amount = COALESCE(?, payout_amount),
                   notes = COALESCE(?, notes), updated_at = ?
               WHERE order_id = ?""",
            (status, filed_at, payout_amount, notes, now, order_id),
        )
        return True
