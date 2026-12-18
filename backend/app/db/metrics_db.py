"""Listing performance metrics — daily time-series persistence.

Stores one row per (listing, day) in the ``listing_metrics_daily`` table
(created in ``inventory_db.init_inventory_db``).  Traffic fields come from the
Sell Analytics API; watchers/price/quantity come from the Trading API and the
inventory cache.

Upserts are keyed on ``(item_id, date)`` and use ``COALESCE`` so a partial
write (e.g. the daily watcher/price snapshot) never overwrites a field a prior
write (e.g. the 90-day traffic backfill) already populated.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.inventory_db import get_inventory_db

# Columns the upsert manages, in INSERT order.  ``id``, ``item_id`` and
# ``date`` are handled separately (key + autoincrement).
_METRIC_COLS = (
    "impressions_search",
    "impressions_total",
    "views",
    "ctr",
    "conversion",
    "quantity_sold",
    "watchers",
    "price",
    "quantity_available",
)


def upsert_daily_metrics(rows: list[dict]) -> int:
    """Insert/merge daily metric rows. Returns the number of rows written.

    Each row needs ``item_id`` and ``date`` (``YYYY-MM-DD``); any of
    ``_METRIC_COLS`` plus an optional ``source`` ('backfill' | 'sync').
    On conflict, non-NULL incoming values overwrite; NULLs leave the
    existing value intact (``COALESCE(excluded.col, col)``).
    """
    if not rows:
        return 0

    now = datetime.now(UTC).isoformat()
    set_clause = ", ".join(f"{c} = COALESCE(excluded.{c}, listing_metrics_daily.{c})" for c in _METRIC_COLS)
    insert_cols = ", ".join(("item_id", "date", *_METRIC_COLS, "source", "synced_at"))
    placeholders = ", ".join("?" for _ in range(len(_METRIC_COLS) + 4))

    sql = (
        f"INSERT INTO listing_metrics_daily ({insert_cols}) VALUES ({placeholders}) "
        f"ON CONFLICT(item_id, date) DO UPDATE SET {set_clause}, "
        f"source = excluded.source, synced_at = excluded.synced_at"
    )

    written = 0
    with get_inventory_db() as conn:
        for row in rows:
            item_id = row.get("item_id")
            date = row.get("date")
            if not item_id or not date:
                continue
            params = [item_id, date]
            params.extend(row.get(c) for c in _METRIC_COLS)
            params.append(row.get("source", "sync"))
            params.append(now)
            conn.execute(sql, params)
            written += 1
    return written


def override_latest_metrics(item_id: str, views: int | None = None, watchers: int | None = None) -> None:
    """Manually overwrite views/watchers on a listing's most recent daily row.

    Targets the latest existing row (today when the listing has none) so the
    override doesn't create a sparse new "latest" snapshot that would wipe the
    impressions/CTR context the diagnosis classifier reads.
    """
    with get_inventory_db() as conn:
        row = conn.execute("SELECT MAX(date) AS d FROM listing_metrics_daily WHERE item_id = ?", (item_id,)).fetchone()
    date = (row["d"] if row else None) or datetime.now(UTC).date().isoformat()
    upsert_daily_metrics([{"item_id": item_id, "date": date, "views": views, "watchers": watchers, "source": "manual"}])


def get_metrics_for_item(item_id: str, since: str | None = None) -> list[dict]:
    """All daily rows for one listing, oldest first. Optionally since a date."""
    with get_inventory_db() as conn:
        if since:
            rows = conn.execute(
                "SELECT * FROM listing_metrics_daily WHERE item_id = ? AND date >= ? ORDER BY date",
                (item_id, since),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM listing_metrics_daily WHERE item_id = ? ORDER BY date",
                (item_id,),
            ).fetchall()
        return [dict(r) for r in rows]


def get_metrics_range(start: str, end: str) -> list[dict]:
    """All daily rows across listings within an inclusive date range."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT * FROM listing_metrics_daily WHERE date >= ? AND date <= ? ORDER BY date, item_id",
            (start, end),
        ).fetchall()
        return [dict(r) for r in rows]


def get_latest_views_per_item() -> dict[str, dict]:
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT m.item_id, m.views, m.watchers, m.date FROM listing_metrics_daily m "
            "JOIN (SELECT item_id, MAX(date) AS d FROM listing_metrics_daily GROUP BY item_id) latest "
            "ON m.item_id = latest.item_id AND m.date = latest.d"
        ).fetchall()
    return {r["item_id"]: {"views": r["views"], "watchers": r["watchers"], "date": r["date"]} for r in rows}


def get_latest_per_item() -> dict[str, dict]:
    """Most-recent daily row per listing, plus a window rollup.

    Returns ``{item_id: row}`` where each row is the latest day's snapshot
    augmented with ``win_impressions``, ``win_views``, ``win_sold`` summed over
    that listing's full retained history (used by the diagnosis classifier,
    which needs cumulative engagement, not just the latest day).
    """
    with get_inventory_db() as conn:
        # Window rollups across all retained days per listing.
        agg = {
            r["item_id"]: r
            for r in conn.execute(
                "SELECT item_id, "
                "SUM(impressions_total) AS win_impressions, "
                "SUM(views) AS win_views, "
                "SUM(quantity_sold) AS win_sold, "
                "MAX(watchers) AS win_watchers "
                "FROM listing_metrics_daily GROUP BY item_id"
            ).fetchall()
        }
        # Latest row per listing.
        rows = conn.execute(
            "SELECT m.* FROM listing_metrics_daily m "
            "JOIN (SELECT item_id, MAX(date) AS d FROM listing_metrics_daily GROUP BY item_id) latest "
            "ON m.item_id = latest.item_id AND m.date = latest.d"
        ).fetchall()

    result: dict[str, dict] = {}
    for r in rows:
        d = dict(r)
        a = agg.get(d["item_id"], {})
        d["win_impressions"] = a["win_impressions"] if a else None
        d["win_views"] = a["win_views"] if a else None
        d["win_sold"] = a["win_sold"] if a else None
        d["win_watchers"] = a["win_watchers"] if a else d.get("watchers")
        result[d["item_id"]] = d
    return result


def aggregate_daily_totals(start: str, end: str) -> list[dict]:
    """Account-wide daily sums of impressions/views/sold across listings."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT date, "
            "SUM(impressions_total) AS impressions, "
            "SUM(views) AS views, "
            "SUM(quantity_sold) AS quantity_sold "
            "FROM listing_metrics_daily WHERE date >= ? AND date <= ? "
            "GROUP BY date ORDER BY date",
            (start, end),
        ).fetchall()
        return [dict(r) for r in rows]


def latest_metric_date() -> str | None:
    """The most recent date any metric row was recorded for (or None if empty)."""
    with get_inventory_db() as conn:
        row = conn.execute("SELECT MAX(date) AS d FROM listing_metrics_daily").fetchone()
        return row["d"] if row and row["d"] else None


def prune_older_than(cutoff_date: str) -> int:
    """Delete rows strictly older than ``cutoff_date``. Returns rows removed."""
    with get_inventory_db() as conn:
        cur = conn.execute("DELETE FROM listing_metrics_daily WHERE date < ?", (cutoff_date,))
        return cur.rowcount


def action_counts_by_day(since_iso: str) -> list[dict]:
    """Per-day action counts from the listing action log (events feed).

    ``{day, action, count}`` rows — the raw material for detecting mass
    reindex/relist/price-drop days that annotate the Performance charts.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT date(created_at) AS day, action, COUNT(*) AS count "
            "FROM listing_action_log WHERE created_at >= ? "
            "GROUP BY day, action ORDER BY day",
            (since_iso,),
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Listing action log — Needs-Attention cooldown
# ---------------------------------------------------------------------------


def record_actions(
    item_ids: list[str],
    action: str,
    created_at: str | None = None,
    window_end: str | None = None,
    detail: float | None = None,
) -> int:
    """Log a user action (reindex/drop_price/send_offer/optimize/markdown) per
    listing.

    Used to suppress a listing from Needs Attention for a cooldown window so it
    doesn't reappear before eBay metrics can change, and to attribute later
    sales to the action. ``created_at`` defaults to now, but scheduled promos
    (markdowns) pass the promo's start so attribution lines up with when the
    discount is actually live; ``window_end``/``detail`` carry the promo's end
    date and scheduled depth. Returns rows written.
    """
    ids = [iid for iid in dict.fromkeys(item_ids) if iid]
    if not ids:
        return 0
    ts = created_at or datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.executemany(
            "INSERT INTO listing_action_log (item_id, action, created_at, window_end, detail) VALUES (?, ?, ?, ?, ?)",
            [(iid, action, ts, window_end, detail) for iid in ids],
        )
    return len(ids)


def actioned_within(days: int) -> set[str]:
    """Item IDs acted on within the last ``days`` (the cooldown set)."""
    cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT item_id FROM listing_action_log WHERE created_at >= ?",
            (cutoff,),
        ).fetchall()
    return {r["item_id"] for r in rows}
