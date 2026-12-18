"""Daily Promoted Listings campaign snapshot + external-change detection.

The June 2026 sales collapse traced back to a campaign ad-rate cut made in
Seller Hub — invisible to the app, which only logs its own boosts. This
service snapshots every campaign's rate/status once a day and diffs against
the previous snapshot, so changes made outside the app become durable
``performance_events`` (annotating the Performance charts and the Ad Health
card) instead of mysteries.
"""

from __future__ import annotations

import asyncio
import logging
import statistics
from datetime import UTC, datetime

from app.db import events_db

logger = logging.getLogger(__name__)

_SNAPSHOT_SETTING = "campaign_snapshot_last_date"

# Per-listing rates move in bulk (boosts, campaign-wide edits); a median shift
# below this is noise from a handful of listings, not a campaign-level change.
_MEDIAN_SHIFT_MIN_PTS = 0.5


def _fmt_rate(value: float | None) -> str:
    return "?" if value is None else f"{value:g}%"


def _to_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _diff_events(today: str, prev: list[dict], curr: list[dict]) -> list[dict]:
    """Compare two snapshot days and describe what changed."""
    events: list[dict] = []
    prev_by_id = {c["campaign_id"]: c for c in prev}
    curr_by_id = {c["campaign_id"]: c for c in curr}

    for cid, c in curr_by_id.items():
        p = prev_by_id.get(cid)
        name = c.get("name") or cid
        if p is None:
            events.append(
                {
                    "event_date": today,
                    "event_type": "campaign_added",
                    "source": "campaign_watch",
                    "title": f"Campaign '{name}' appeared ({_fmt_rate(c.get('bid_percentage'))})",
                    "detail": {"campaign_id": cid, "bid_percentage": c.get("bid_percentage")},
                    "dedupe_key": f"campaign_added:{cid}:{today}",
                }
            )
            continue

        old_rate, new_rate = p.get("bid_percentage"), c.get("bid_percentage")
        if old_rate is not None and new_rate is not None and old_rate != new_rate:
            events.append(
                {
                    "event_date": today,
                    "event_type": "ad_rate_change",
                    "source": "campaign_watch",
                    "title": f"Campaign '{name}' ad rate {_fmt_rate(old_rate)} → {_fmt_rate(new_rate)}",
                    "detail": {"campaign_id": cid, "from_rate": old_rate, "to_rate": new_rate},
                    "dedupe_key": f"ad_rate_change:{cid}:{today}",
                }
            )

        if p.get("status") != c.get("status"):
            events.append(
                {
                    "event_date": today,
                    "event_type": "campaign_status",
                    "source": "campaign_watch",
                    "title": f"Campaign '{name}' {p.get('status')} → {c.get('status')}",
                    "detail": {"campaign_id": cid, "from": p.get("status"), "to": c.get("status")},
                    "dedupe_key": f"campaign_status:{cid}:{today}",
                }
            )

        # Per-listing rates: one aggregated event when the median moves — a
        # per-listing event per change would be thousands of rows on a bulk edit.
        old_rates, new_rates = p.get("listing_rates") or {}, c.get("listing_rates") or {}
        if old_rates and new_rates:
            old_med = statistics.median(old_rates.values())
            new_med = statistics.median(new_rates.values())
            if abs(new_med - old_med) >= _MEDIAN_SHIFT_MIN_PTS:
                changed = sum(1 for lid, r in new_rates.items() if lid in old_rates and old_rates[lid] != r)
                events.append(
                    {
                        "event_date": today,
                        "event_type": "ad_rate_change",
                        "source": "campaign_watch",
                        "title": (
                            f"Campaign '{name}' listing rates: median "
                            f"{_fmt_rate(old_med)} → {_fmt_rate(new_med)} ({changed} listings)"
                        ),
                        "detail": {
                            "campaign_id": cid,
                            "median_before": old_med,
                            "median_after": new_med,
                            "listings_changed": changed,
                        },
                        "dedupe_key": f"ad_rate_change_listings:{cid}:{today}",
                    }
                )

    for cid, p in prev_by_id.items():
        if cid not in curr_by_id:
            name = p.get("name") or cid
            events.append(
                {
                    "event_date": today,
                    "event_type": "campaign_removed",
                    "source": "campaign_watch",
                    "title": f"Campaign '{name}' disappeared",
                    "detail": {"campaign_id": cid},
                    "dedupe_key": f"campaign_removed:{cid}:{today}",
                }
            )
    return events


async def snapshot_and_diff() -> dict:
    """Snapshot campaigns now, diff vs the previous snapshot, record events."""
    from app.services.ebay_marketing import get_campaign_ads, get_campaigns

    campaigns = await get_campaigns()
    today = datetime.now(UTC).date().isoformat()

    snapshot: list[dict] = []
    for c in campaigns:
        entry = {
            "campaign_id": c["campaign_id"],
            "name": c.get("name"),
            "status": c.get("status"),
            "funding_model": c.get("funding_model"),
            "bid_percentage": _to_float(c.get("bid_percentage")),
            "listing_rates": None,
            "listing_count": None,
        }
        # Per-campaign best-effort: a smart/CPC campaign rejects the ads call
        # and must not kill the snapshot of the others.
        if c.get("supports_listing_rates") and c.get("status") != "ENDED":
            try:
                rates = await get_campaign_ads(c["campaign_id"])
                entry["listing_rates"] = rates
                entry["listing_count"] = len(rates)
            except Exception as e:
                logger.warning("Campaign %s ads fetch failed: %s", c["campaign_id"], e)
        snapshot.append(entry)

    prior = await asyncio.to_thread(events_db.latest_campaign_snapshot, today)
    await asyncio.to_thread(events_db.save_campaign_snapshot, today, snapshot)

    recorded = 0
    if prior is not None:
        _, prev = prior
        events = _diff_events(today, prev, snapshot)
        recorded = await asyncio.to_thread(events_db.record_events, events)
    return {"campaigns": len(snapshot), "events_recorded": recorded}


async def maybe_snapshot_campaigns() -> dict | None:
    """Daily-gated snapshot; the 6h metrics ticker calls this every pass."""
    from app.db.settings_db import get_setting, save_setting

    today = datetime.now(UTC).date().isoformat()
    last = await asyncio.to_thread(get_setting, _SNAPSHOT_SETTING)
    if last == today:
        return None
    try:
        summary = await snapshot_and_diff()
    except Exception as e:  # not-connected / auth / transient — retry next tick
        logger.warning("Campaign snapshot skipped: %s", e)
        return None
    await asyncio.to_thread(save_setting, _SNAPSHOT_SETTING, today)
    logger.info("Campaign snapshot done: %s", summary)
    return summary
