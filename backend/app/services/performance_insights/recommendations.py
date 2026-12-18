"""Slow-day recommendations — the "what do I actually DO" list."""

from __future__ import annotations

from datetime import UTC, datetime

from app.db import metrics_db
from app.services.ebay_inventory_cache import load_cache
from app.services.performance_insights.common import (
    DEAD_STOCK_AGE_DAYS,
    _audit_target_map,
    _listing_age_days,
)


def _slowest_day_phrase(slow: dict) -> str | None:
    """e.g. "Tuesday revenue runs 38% below your daily average"."""
    rows = [d for d in slow.get("by_dow", []) if d["dow"] in slow.get("slow_days", [])]
    if not rows:
        return None
    worst = min(rows, key=lambda d: d["index"])
    pct_below = round((1 - worst["index"]) * 100)
    return f"{worst['name']} revenue runs {pct_below}% below your daily average"


def slow_day_recommendations(slow: dict, aging: dict, diagnoses: list[dict]) -> list[dict]:
    """Ranked, concrete levers for slow days. Offers are excluded — they're
    already automated. Each rec carries the rows its one-click action needs."""
    from app.services.portfolio_analytics import _conversion_drop_target, _pct_vs_market

    recs: list[dict] = []
    anchor = _slowest_day_phrase(slow)
    cached = load_cache()
    now = datetime.now(UTC)
    targets = _audit_target_map()

    # 1. Targeted price drops: overpriced (per the audit) AND aging out.
    drop_rows: list[dict] = []
    seen: set[str] = set()
    for it in (cached or {}).get("items", []):
        iid = it.get("item_id")
        if not iid or iid in seen:
            continue
        seen.add(iid)
        t = targets.get(iid)
        if not t or t.get("direction") != "overpriced":
            continue
        age = _listing_age_days(it.get("start_time"), now)
        if age is None or age <= 60:
            continue
        row = {
            "item_id": iid,
            "card_name": (it.get("aspects") or {}).get("Card Name"),
            "title": it.get("title"),
            "set_name": (it.get("aspects") or {}).get("Set"),
            "image_url": it.get("image_url"),
            "price": it.get("price"),
            "age_days": age,
            "price_target": t.get("price_target"),
            "diagnosis": "STALE",
            "recommended_action": "drop_price",
        }
        row["pct_vs_market"] = _pct_vs_market(row)
        row["suggested_price"], row["action_detail"] = _conversion_drop_target(row)
        if row["suggested_price"]:
            drop_rows.append(row)
    drop_rows.sort(key=lambda r: (r["price"] or 0) - (r["suggested_price"] or 0), reverse=True)
    if drop_rows:
        lead = f"{anchor}. " if anchor else ""
        recs.append(
            {
                "id": "price_drops",
                "title": f"Drop {len(drop_rows)} overpriced, aging listings to market",
                "detail": (
                    f"{lead}These listings are over the market target and have sat 60+ days — "
                    "reprice them the evening before your slow day so they surface fresh."
                ),
                "action": "drop_price",
                "enabled": True,
                "count": len(drop_rows),
                "items": drop_rows,
            }
        )

    # 2. Refresh timing: invisible + stale listings get re-indexed the evening
    # before the slowest day (the freshness boost lands when traffic is thin).
    reindex_rows = [
        d
        for d in diagnoses
        if d.get("diagnosis") == "VISIBILITY_PROBLEM" and (d.get("age_days") or 0) >= DEAD_STOCK_AGE_DAYS
    ]
    if reindex_rows:
        lead = f"{anchor}. " if anchor else ""
        recs.append(
            {
                "id": "refresh_stale",
                "title": f"Re-index {len(reindex_rows)} invisible listings 90+ days old",
                "detail": (
                    f"{lead}Search isn't surfacing these and they've gone stale — refresh them the "
                    "night before your slow day to catch the freshness boost."
                ),
                "action": "reindex",
                "enabled": True,
                "count": len(reindex_rows),
                "items": reindex_rows,
            }
        )

    # 3. Ad boost: good listings nobody sees — decent CTR but bottom-quartile
    # impressions, or simply aging out. Applied via the Marketing API; the
    # endpoint logs old rates so the boost is one-click revertible.
    ad_rows = _ad_boost_candidates(cached, now)
    if ad_rows:
        lead = f"{anchor}. " if anchor else ""
        recs.append(
            {
                "id": "ad_boost",
                "title": f"Boost ad rate +3pts on {len(ad_rows)} good-but-unseen listings",
                "detail": (
                    f"{lead}These listings convert clicks fine but barely get impressions — a temporary "
                    "Promoted Listings boost before your slow day buys them placement. Revert it after the week."
                ),
                "action": "ad_boost",
                "enabled": True,
                "count": len(ad_rows),
                "items": ad_rows,
            }
        )

    # 4. Markdown sale: eBay-side scheduled discount aimed at the slow days.
    dead_rows = [r for r in aging.get("dead_stock", []) if (r.get("pct_vs_market") or 0) >= 0]
    dead_value = sum(r.get("price") or 0.0 for r in dead_rows)
    recs.append(
        {
            "id": "markdown",
            "title": "Schedule a midweek markdown sale",
            "detail": (
                f"${dead_value:.0f} across {len(dead_rows)} listings has sat 90+ days unseen — a scheduled "
                "10–15% off sale on your slow days moves dead stock without babysitting."
                if dead_rows
                else "Schedule a 10–15% off sale targeted at your slow days (requires an eBay Store)."
            ),
            "action": "markdown",
            "enabled": bool(dead_rows),
            "count": len(dead_rows),
            "items": dead_rows,
        }
    )

    return recs


def _ad_boost_candidates(cached: dict | None, now: datetime, cap: int = 40) -> list[dict]:
    """Listings worth a temporary ad-rate boost: CTR at/above the account
    median but impressions in the bottom quartile, or simply 31–90 days old
    with thin traffic. Cheap cards are skipped — ad fees eat sub-$3 sales."""
    try:
        latest = metrics_db.get_latest_per_item()
    except Exception:
        return []
    items = (cached or {}).get("items", [])
    if not items or not latest:
        return []

    ctrs = sorted(m["ctr"] for m in latest.values() if m.get("ctr") is not None)
    imps = sorted((m.get("impressions_total") or 0) for m in latest.values())
    if not ctrs or not imps:
        return []
    median_ctr = ctrs[len(ctrs) // 2]
    q1_imp = imps[len(imps) // 4]

    rows: list[dict] = []
    seen: set[str] = set()
    for it in items:
        iid = it.get("item_id")
        if not iid or iid in seen:
            continue
        seen.add(iid)
        price = it.get("price") or 0.0
        if price < 3.0:
            continue
        m = latest.get(iid) or {}
        impressions = m.get("impressions_total") or 0
        ctr = m.get("ctr")
        age = _listing_age_days(it.get("start_time"), now)
        good_but_unseen = ctr is not None and ctr >= median_ctr and impressions <= q1_imp
        aging_out = age is not None and 31 <= age <= 90 and impressions <= q1_imp
        if not (good_but_unseen or aging_out):
            continue
        rows.append(
            {
                "item_id": iid,
                "card_name": (it.get("aspects") or {}).get("Card Name"),
                "title": it.get("title"),
                "set_name": (it.get("aspects") or {}).get("Set"),
                "image_url": it.get("image_url"),
                "price": price,
                "age_days": age,
                "impressions": impressions,
                "ctr": ctr,
                "diagnosis": "VISIBILITY_PROBLEM",
                "recommended_action": "none",
            }
        )
    rows.sort(key=lambda r: r["price"] or 0.0, reverse=True)
    return rows[:cap]
