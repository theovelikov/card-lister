"""Order financials persistence — fees per order + net-proceeds rollups."""

from __future__ import annotations

from app.db.inventory_db import get_inventory_db


def apply_order_financials(rollups: dict[str, dict]) -> int:
    """Persist per-order fee rows + financial columns. Returns orders updated.

    Idempotent: each synced order's fee rows are replaced wholesale, and the
    rollup columns recomputed, so re-syncing a window never double-counts.
    Orders not present locally (outside the synced order history) are skipped.
    """
    if not rollups:
        return 0
    updated = 0
    with get_inventory_db() as conn:
        for order_id, b in rollups.items():
            row = conn.execute("SELECT total FROM orders WHERE ebay_order_id = ?", (order_id,)).fetchone()
            if row is None:
                continue
            conn.execute("DELETE FROM order_fees WHERE order_id = ?", (order_id,))
            conn.executemany(
                "INSERT INTO order_fees (order_id, line_item_id, fee_type, amount, transaction_date) "
                "VALUES (?, ?, ?, ?, ?)",
                [(order_id, f["line_item_id"], f["fee_type"], f["amount"], f["date"]) for f in b["fees"]],
            )
            total = row["total"] or 0.0
            net = round(total - b["total_fees"] - b["shipping_cost"] - b["refund_total"], 2)
            conn.execute(
                "UPDATE orders SET total_fees = ?, shipping_cost = ?, refund_total = ?, net_proceeds = ? "
                "WHERE ebay_order_id = ?",
                (b["total_fees"], b["shipping_cost"], b["refund_total"], net, order_id),
            )
            updated += 1
    return updated


def net_proceeds_gap(window_days: int = 60, min_age_days: int = 3) -> dict:
    """Recent orders whose fee data hasn't landed yet (``net_proceeds`` NULL).

    Only counts orders older than ``min_age_days`` — eBay Finances transactions
    genuinely lag a few days, so brand-new orders aren't a gap. Drives the
    auto finances sync and the dashboard's fee-freshness signal.
    """
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n, MIN(date(creation_date)) AS oldest, MAX(date(creation_date)) AS newest "
            "FROM orders WHERE net_proceeds IS NULL AND status != 'CANCELLED' "
            "AND date(creation_date) >= date('now', ?) AND date(creation_date) <= date('now', ?)",
            (f"-{window_days} days", f"-{min_age_days} days"),
        ).fetchone()
    return {
        "orders_missing": row["n"] or 0,
        "oldest_missing": row["oldest"],
        "newest_missing": row["newest"],
        "window_days": window_days,
    }


def fees_summary(since_iso: str) -> dict:
    """Windowed net-proceeds rollup + fee breakdown for the dashboard."""
    with get_inventory_db() as conn:
        totals = conn.execute(
            "SELECT COUNT(*) AS orders_total, "
            "SUM(CASE WHEN net_proceeds IS NOT NULL THEN 1 ELSE 0 END) AS orders_covered, "
            "SUM(CASE WHEN net_proceeds IS NOT NULL THEN total ELSE 0 END) AS gross, "
            "SUM(total_fees) AS fees, SUM(shipping_cost) AS shipping, "
            "SUM(refund_total) AS refunds, SUM(net_proceeds) AS net "
            "FROM orders WHERE status != 'CANCELLED' AND creation_date >= ?",
            (since_iso,),
        ).fetchone()
        breakdown = conn.execute(
            "SELECT f.fee_type, SUM(f.amount) AS amount FROM order_fees f "
            "JOIN orders o ON f.order_id = o.ebay_order_id "
            "WHERE o.status != 'CANCELLED' AND o.creation_date >= ? "
            "GROUP BY f.fee_type ORDER BY amount DESC",
            (since_iso,),
        ).fetchall()

    t = dict(totals) if totals else {}
    gross = t.get("gross") or 0.0
    net = t.get("net") or 0.0
    covered = t.get("orders_covered") or 0
    return {
        "has_data": covered > 0,
        "orders_total": t.get("orders_total") or 0,
        "orders_covered": covered,
        "gross_revenue": round(gross, 2),
        "total_fees": round(t.get("fees") or 0.0, 2),
        "shipping_cost": round(t.get("shipping") or 0.0, 2),
        "refunds": round(t.get("refunds") or 0.0, 2),
        "net_proceeds": round(net, 2),
        "net_margin": round(net / gross, 4) if gross else None,
        "breakdown": [{"fee_type": r["fee_type"], "amount": round(r["amount"], 2)} for r in breakdown],
    }
