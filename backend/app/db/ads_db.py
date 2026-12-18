"""Promoted Listings persistence — daily ad metrics + ad-rate change log."""

from __future__ import annotations

from datetime import UTC, datetime

from app.db.inventory_db import get_inventory_db


def upsert_ad_metrics(rows: list[dict]) -> int:
    """Insert/merge daily ad metric rows keyed on (item_id, date)."""
    if not rows:
        return 0
    now = datetime.now(UTC).isoformat()
    written = 0
    with get_inventory_db() as conn:
        for r in rows:
            if not r.get("item_id") or not r.get("date"):
                continue
            conn.execute(
                "INSERT INTO ad_metrics_daily "
                "(item_id, campaign_id, date, impressions, clicks, ad_fees, sales, sale_amount, "
                " window_start, window_end, synced_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(item_id, date) DO UPDATE SET "
                "campaign_id = excluded.campaign_id, impressions = excluded.impressions, "
                "clicks = excluded.clicks, ad_fees = excluded.ad_fees, sales = excluded.sales, "
                "sale_amount = excluded.sale_amount, window_start = excluded.window_start, "
                "window_end = excluded.window_end, synced_at = excluded.synced_at",
                (
                    r["item_id"],
                    r.get("campaign_id"),
                    r["date"],
                    r.get("impressions"),
                    r.get("clicks"),
                    r.get("ad_fees"),
                    r.get("sales"),
                    r.get("sale_amount"),
                    r.get("window_start"),
                    r.get("window_end"),
                    now,
                ),
            )
            written += 1
    return written


# Account-wide daily rows are stored under this sentinel (matches the one used
# by listing_metrics_daily); per-listing rows are window snapshots and would
# double-count if summed alongside them.
ACCOUNT_ADS_ITEM_ID = "__ACCOUNT__"


def ad_totals(since_date: str) -> dict:
    """Spend / clicks / ad-attributed sales summed since a date (inclusive)."""
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT SUM(impressions) AS impressions, SUM(clicks) AS clicks, SUM(ad_fees) AS spend, "
            "SUM(sales) AS sales, SUM(sale_amount) AS sale_amount, MAX(date) AS latest_date "
            "FROM ad_metrics_daily WHERE date >= ? AND item_id = ?",
            (since_date, ACCOUNT_ADS_ITEM_ID),
        ).fetchone()
    return dict(row) if row else {}


def ad_listing_totals() -> list[dict]:
    """Latest per-listing ad snapshot (one row per listing).

    Per-listing rows are window-total snapshots stamped at each sync's end date
    (eBay can't split listing_id by day), so summing them across dates would
    double-count — we take each listing's most recent snapshot only. Account
    sentinel rows are excluded.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT a.item_id, a.campaign_id, a.date, a.impressions, a.clicks, "
            "       a.ad_fees, a.sales, a.sale_amount "
            "FROM ad_metrics_daily a "
            "JOIN (SELECT item_id, MAX(date) AS d FROM ad_metrics_daily "
            "      WHERE item_id != ? GROUP BY item_id) m "
            "  ON a.item_id = m.item_id AND a.date = m.d "
            "WHERE a.item_id != ? "
            "ORDER BY a.ad_fees DESC",
            (ACCOUNT_ADS_ITEM_ID, ACCOUNT_ADS_ITEM_ID),
        ).fetchall()
    return [dict(r) for r in rows]


def ad_daily_series(since_date: str) -> list[dict]:
    """Per-day spend vs ad-attributed revenue for the trend chart."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT date, SUM(ad_fees) AS spend, SUM(sale_amount) AS sale_amount "
            "FROM ad_metrics_daily WHERE date >= ? AND item_id = ? GROUP BY date ORDER BY date",
            (since_date, ACCOUNT_ADS_ITEM_ID),
        ).fetchall()
    return [dict(r) for r in rows]


def ad_impressions_daily(since_date: str) -> list[dict]:
    """Per-day promoted impressions (account sentinel rows) for the trend chart.

    The promoted half of the impressions trend — pairs with the organic
    __ACCOUNT__ series from ``listing_metrics_daily``.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT date, SUM(impressions) AS impressions, SUM(clicks) AS clicks "
            "FROM ad_metrics_daily WHERE date >= ? AND item_id = ? GROUP BY date ORDER BY date",
            (since_date, ACCOUNT_ADS_ITEM_ID),
        ).fetchall()
    return [dict(r) for r in rows]


def latest_ad_date() -> str | None:
    """Most recent date the account daily series covers (freshness banner).

    Account rows only: per-listing window snapshots are stamped at each sync's
    end date, so counting them let a dead account series look fresh — which is
    how a 3-week ad-data outage went unnoticed in June 2026.
    """
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT MAX(date) AS d FROM ad_metrics_daily WHERE item_id = ?",
            (ACCOUNT_ADS_ITEM_ID,),
        ).fetchone()
        return row["d"] if row and row["d"] else None


def record_ad_rate_changes(campaign_id: str, changes: list[dict]) -> int:
    """Log boost changes (``{item_id, old_bid_pct, new_bid_pct}``) for revert."""
    if not changes:
        return 0
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.executemany(
            "INSERT INTO ad_rate_changes (item_id, campaign_id, old_bid_pct, new_bid_pct, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            [(c["item_id"], campaign_id, c.get("old_bid_pct"), c["new_bid_pct"], now) for c in changes],
        )
    return len(changes)


def open_ad_rate_changes() -> list[dict]:
    """Un-reverted boosts, newest first per listing (the revert set)."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT * FROM ad_rate_changes WHERE reverted_at IS NULL ORDER BY created_at DESC"
        ).fetchall()
    seen: set[str] = set()
    out: list[dict] = []
    for r in rows:
        d = dict(r)
        if d["item_id"] in seen:
            continue
        seen.add(d["item_id"])
        out.append(d)
    return out


def mark_ad_rates_reverted(ids: list[int]) -> int:
    if not ids:
        return 0
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.executemany("UPDATE ad_rate_changes SET reverted_at = ? WHERE id = ?", [(now, i) for i in ids])
    return len(ids)
