"""Unified performance-events feed — the "what changed and when" series.

Merges durable detections (campaign_watch → ``performance_events``), mass
listing-action days, app-made ad boosts, and computed sync gaps into one
chronological list the frontend draws as chart annotations. When traffic
swings, the answer to "what happened around then?" should be on the chart,
not in a shell session.
"""

from __future__ import annotations

import itertools
import logging
from datetime import UTC, datetime, timedelta

from app.db import ads_db, events_db, metrics_db
from app.services.metrics_sync import ACCOUNT_ITEM_ID

logger = logging.getLogger(__name__)

# A day with this many identical actions is a bulk operation, not routine
# listing upkeep (routine days run well under 50).
MASS_ACTION_THRESHOLD = 50
SYNC_GAP_MIN_DAYS = 3

_ACTION_LABELS = {
    "reindex": "listings re-indexed",
    "refresh": "listings relisted (end + relist)",
    "drop_price": "prices dropped",
    "optimize": "listings optimized",
    "send_offer": "offers sent",
    "markdown": "markdowns scheduled",
    "ad_boost": "ad rates boosted",
}


def _severity_for(event_type: str, detail: dict | None) -> str:
    if event_type == "ad_rate_change":
        d = detail or {}
        from_rate, to_rate = d.get("from_rate"), d.get("to_rate")
        if from_rate is not None and to_rate is not None and to_rate < from_rate:
            return "warning"
        return "info"
    if event_type in ("campaign_status", "campaign_removed"):
        return "warning"
    if event_type == "integrity_drift":
        d = detail or {}
        unresolved = (d.get("unresolved_over") or 0) + (d.get("unresolved_under") or 0)
        return "warning" if unresolved else "info"
    return "info"


def _stored_events(since: str) -> list[dict]:
    out = []
    for e in events_db.events_since(since):
        detail = e.get("detail") if isinstance(e.get("detail"), dict) else None
        out.append(
            {
                "id": e.get("dedupe_key") or f"{e['event_type']}:{e['event_date']}:{e['id']}",
                "date": e["event_date"],
                "end_date": None,
                "type": e["event_type"],
                "label": e["title"],
                "detail": detail,
                "severity": _severity_for(e["event_type"], detail),
                "source": e.get("source", "system"),
            }
        )
    return out


def _mass_action_events(since: str) -> list[dict]:
    out = []
    for row in metrics_db.action_counts_by_day(since):
        if row["count"] < MASS_ACTION_THRESHOLD:
            continue
        action = row["action"]
        event_type = "price_drop_wave" if action == "drop_price" else "mass_action"
        label = _ACTION_LABELS.get(action, f"{action} actions")
        out.append(
            {
                "id": f"mass_action:{action}:{row['day']}",
                "date": row["day"],
                "end_date": None,
                "type": event_type,
                "label": f"{row['count']:,} {label}",
                "detail": {"action": action, "count": row["count"]},
                "severity": "info",
                "source": "action_log",
            }
        )
    return out


def _ad_boost_events(since: str) -> list[dict]:
    """App-made per-listing rate boosts, one aggregated event per day."""
    from app.db.inventory_db import get_inventory_db

    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT date(created_at) AS day, COUNT(*) AS count "
            "FROM ad_rate_changes WHERE created_at >= ? GROUP BY day ORDER BY day",
            (since,),
        ).fetchall()
    return [
        {
            "id": f"ad_boost:{r['day']}",
            "date": r["day"],
            "end_date": None,
            "type": "ad_boost",
            "label": f"{r['count']:,} listing ad rates boosted",
            "detail": {"count": r["count"]},
            "severity": "info",
            "source": "app",
        }
        for r in rows
    ]


def _series_gaps(dates: list[str], through: str, kind: str, label: str) -> list[dict]:
    """Holes of >= SYNC_GAP_MIN_DAYS in a daily date series, incl. a trailing
    open-ended gap when the series stops short of ``through``."""
    from datetime import date as date_cls

    if not dates:
        return []
    parsed = sorted(date_cls.fromisoformat(d) for d in set(dates))
    end = date_cls.fromisoformat(through)
    gaps = []
    for a, b in itertools.pairwise(parsed):
        missing = (b - a).days - 1
        if missing >= SYNC_GAP_MIN_DAYS:
            gaps.append((a + timedelta(days=1), b - timedelta(days=1), False))
    trailing = (end - parsed[-1]).days
    if trailing >= SYNC_GAP_MIN_DAYS:
        gaps.append((parsed[-1] + timedelta(days=1), None, True))
    out = []
    for start, stop, ongoing in gaps:
        stop_str = stop.isoformat() if stop else None
        suffix = "ongoing" if ongoing else f"through {stop_str}"
        out.append(
            {
                "id": f"{kind}:{start.isoformat()}",
                "date": start.isoformat(),
                "end_date": stop_str,
                "type": kind,
                "label": f"{label} ({suffix})",
                "detail": {"ongoing": ongoing},
                "severity": "critical" if ongoing else "warning",
                "source": "system",
            }
        )
    return out


def events_feed(days: int = 180) -> list[dict]:
    """All performance events in the window, oldest first."""
    since = (datetime.now(UTC).date() - timedelta(days=days)).isoformat()
    events = _stored_events(since)
    events += _mass_action_events(since)
    events += _ad_boost_events(since)

    # Sync gaps: judge each series against the freshest day it could contain
    # (traffic lags ~2 days; ad reports ~1).
    today = datetime.now(UTC).date()
    traffic_rows = metrics_db.get_metrics_for_item(ACCOUNT_ITEM_ID, since=since)
    events += _series_gaps(
        [r["date"] for r in traffic_rows],
        (today - timedelta(days=3)).isoformat(),
        "sync_gap",
        "Traffic data missing",
    )
    ad_rows = ads_db.ad_impressions_daily(since)
    events += _series_gaps(
        [r["date"] for r in ad_rows],
        (today - timedelta(days=2)).isoformat(),
        "ad_sync_gap",
        "Ad data missing",
    )

    events.sort(key=lambda e: e["date"])
    return events
