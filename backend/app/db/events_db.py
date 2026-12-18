"""Performance events + campaign snapshots persistence.

``performance_events`` holds durable detections (ad-rate/status changes seen by
campaign_watch, future system detections) that annotate the Performance charts.
``campaign_snapshot`` is the daily Promoted Listings state those detections are
diffed from. Kept separate from ``ad_rate_changes``, which carries revert
semantics for app-made boosts only.
"""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime

from app.db.inventory_db import get_inventory_db


def record_events(events: list[dict]) -> int:
    """Insert events, ignoring dedupe_key collisions. Returns rows written."""
    if not events:
        return 0
    now = datetime.now(UTC).isoformat()
    written = 0
    with get_inventory_db() as conn:
        for e in events:
            detail = e.get("detail")
            if isinstance(detail, (dict, list)):
                detail = json.dumps(detail)
            cur = conn.execute(
                "INSERT OR IGNORE INTO performance_events "
                "(event_date, event_type, source, title, detail, dedupe_key, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    e["event_date"],
                    e["event_type"],
                    e.get("source", "system"),
                    e["title"],
                    detail,
                    e.get("dedupe_key"),
                    now,
                ),
            )
            written += cur.rowcount
    return written


def events_since(start_date: str) -> list[dict]:
    """Events on/after a date, oldest first, ``detail`` JSON parsed."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT * FROM performance_events WHERE event_date >= ? ORDER BY event_date",
            (start_date,),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if d.get("detail"):
            with contextlib.suppress(ValueError, TypeError):
                d["detail"] = json.loads(d["detail"])
        out.append(d)
    return out


def save_campaign_snapshot(snapshot_date: str, campaigns: list[dict]) -> int:
    """Upsert one row per campaign for the day. ``listing_rates`` is a dict."""
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        for c in campaigns:
            rates = c.get("listing_rates")
            conn.execute(
                "INSERT INTO campaign_snapshot "
                "(snapshot_date, campaign_id, name, status, funding_model, bid_percentage, "
                " listing_rates, listing_count, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(snapshot_date, campaign_id) DO UPDATE SET "
                "name = excluded.name, status = excluded.status, "
                "funding_model = excluded.funding_model, bid_percentage = excluded.bid_percentage, "
                "listing_rates = excluded.listing_rates, listing_count = excluded.listing_count, "
                "created_at = excluded.created_at",
                (
                    snapshot_date,
                    c["campaign_id"],
                    c.get("name"),
                    c.get("status"),
                    c.get("funding_model"),
                    c.get("bid_percentage"),
                    json.dumps(rates) if rates is not None else None,
                    c.get("listing_count"),
                    now,
                ),
            )
    return len(campaigns)


def latest_campaign_snapshot(before_date: str | None = None) -> tuple[str, list[dict]] | None:
    """The most recent snapshot day (optionally strictly before a date)."""
    with get_inventory_db() as conn:
        if before_date:
            row = conn.execute(
                "SELECT MAX(snapshot_date) AS d FROM campaign_snapshot WHERE snapshot_date < ?",
                (before_date,),
            ).fetchone()
        else:
            row = conn.execute("SELECT MAX(snapshot_date) AS d FROM campaign_snapshot").fetchone()
        if not row or not row["d"]:
            return None
        day = row["d"]
        rows = conn.execute("SELECT * FROM campaign_snapshot WHERE snapshot_date = ?", (day,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if d.get("listing_rates"):
            try:
                d["listing_rates"] = json.loads(d["listing_rates"])
            except (ValueError, TypeError):
                d["listing_rates"] = None
        out.append(d)
    return day, out


def campaign_rate_history(limit: int = 50) -> list[dict]:
    """Detected ad-rate/status change events, newest first (Ad Health card)."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT * FROM performance_events "
            "WHERE event_type IN ('ad_rate_change', 'campaign_status', 'campaign_added', 'campaign_removed') "
            "ORDER BY event_date DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if d.get("detail"):
            with contextlib.suppress(ValueError, TypeError):
                d["detail"] = json.loads(d["detail"])
        out.append(d)
    return out
