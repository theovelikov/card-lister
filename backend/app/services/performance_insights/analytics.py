"""Store analytics: slow-day profile, week-over-week deltas, inventory aging,
pricing rollup, sold-vs-market segments, and ad performance."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

from app.db import metrics_db
from app.db.inventory_db import get_inventory_db
from app.services.ebay_inventory_cache import load_cache
from app.services.metrics_sync import ACCOUNT_ITEM_ID
from app.services.performance_insights.common import (
    DEAD_STOCK_AGE_DAYS,
    DEAD_STOCK_MAX_VIEWS_30D,
    DEAD_STOCK_MAX_WATCHERS,
    DOW_NAMES,
    _audit_target_map,
    _listing_age_days,
    _local_sold_items,
    seller_tz,
)

logger = logging.getLogger(__name__)

# A day whose revenue-per-occurrence runs below this fraction of the all-day
# average is a "slow day" — the anchor for every recommendation downstream.
SLOW_DAY_INDEX = 0.75

_AGING_BUCKETS = [
    (0, 30, "0–30d"),
    (31, 60, "31–60d"),
    (61, 90, "61–90d"),
    (91, 10**9, "90d+"),
]

# Price-audit results older than this surface a "re-run the audit" nudge
# instead of stale numbers.
PRICING_ROLLUP_STALE_HOURS = 24

# Median premium beyond ±this and a real sample size → a recommendation.
PREMIUM_SIGNAL_PCT = 5.0
PREMIUM_MIN_SAMPLE = 3

# Cards whose market value sits below this are excluded from the premium
# analysis: eBay's de-facto ~$1 listing floor means a $0.10-market common
# "sells 1000% over market" on every sale, drowning the real signal.
PREMIUM_MIN_MARKET = 1.0


# ---------------------------------------------------------------------------
# Slow-day analytics
# ---------------------------------------------------------------------------


def slow_day_insights(days: int = 90) -> dict:
    """Day-of-week revenue profile + the slow days recommendations target."""
    tz = seller_tz()
    today = datetime.now(tz).date()
    sold = _local_sold_items(days)

    revenue = [0.0] * 7
    units = [0] * 7
    for dt, qty, rev in sold:
        revenue[dt.weekday()] += rev
        units[dt.weekday()] += qty

    # How many Mondays/Tuesdays/… the window actually contained, so a 90-day
    # window with 13 Tuesdays but 12 Mondays doesn't bias the comparison.
    occurrences = [0] * 7
    for i in range(days):
        occurrences[(today - timedelta(days=i)).weekday()] += 1

    per_occ = [revenue[d] / occurrences[d] if occurrences[d] else 0.0 for d in range(7)]
    overall = sum(per_occ) / 7 if any(per_occ) else 0.0

    by_dow = []
    for d in range(7):
        index = per_occ[d] / overall if overall else 0.0
        by_dow.append(
            {
                "dow": d,
                "name": DOW_NAMES[d],
                "revenue": round(revenue[d], 2),
                "units": units[d],
                "rev_per_day": round(per_occ[d], 2),
                "index": round(index, 2),
            }
        )

    weekday_avg = sum(per_occ[0:5]) / 5
    weekend_avg = sum(per_occ[5:7]) / 2
    slow_days = [d["dow"] for d in by_dow if d["index"] < SLOW_DAY_INDEX] if overall else []

    # Weekly weekday-vs-weekend split for the trend bars (last ~12 ISO weeks).
    weekly: dict[str, dict] = {}
    for dt, _qty, rev in sold:
        iso = dt.isocalendar()
        key = f"{iso[0]}-W{iso[1]:02d}"
        w = weekly.setdefault(key, {"week": key, "weekday_revenue": 0.0, "weekend_revenue": 0.0})
        w["weekday_revenue" if dt.weekday() < 5 else "weekend_revenue"] += rev
    weekly_rows = sorted(weekly.values(), key=lambda w: w["week"])[-12:]
    for w in weekly_rows:
        w["weekday_revenue"] = round(w["weekday_revenue"], 2)
        w["weekend_revenue"] = round(w["weekend_revenue"], 2)

    return {
        "days": days,
        "timezone": str(tz),
        "by_dow": by_dow,
        "weekday_avg": round(weekday_avg, 2),
        "weekend_avg": round(weekend_avg, 2),
        "slow_days": slow_days,
        "weekly": weekly_rows,
        "has_data": bool(sold),
    }


# ---------------------------------------------------------------------------
# Week-over-week deltas
# ---------------------------------------------------------------------------


def _delta_pct(cur: float, prev: float) -> float | None:
    if not prev:
        return None
    return round((cur - prev) / prev * 100, 1)


def wow_deltas() -> dict:
    """Last 7 full days vs the prior 7: sales from orders, traffic from the
    account-wide daily series (which lags ~2 days, so its window is anchored to
    the latest synced report date rather than today)."""
    tz = seller_tz()
    now = datetime.now(tz)
    week_ago = now - timedelta(days=7)
    two_weeks_ago = now - timedelta(days=14)

    cur = {"revenue": 0.0, "units": 0}
    prev = {"revenue": 0.0, "units": 0}
    for dt, qty, rev in _local_sold_items(14):
        bucket = cur if dt >= week_ago else (prev if dt >= two_weeks_ago else None)
        if bucket is not None:
            bucket["revenue"] += rev
            bucket["units"] += qty
    cur["revenue"] = round(cur["revenue"], 2)
    prev["revenue"] = round(prev["revenue"], 2)

    # Traffic: anchor to the data that actually exists.
    latest = metrics_db.latest_metric_date()
    if latest:
        end = datetime.fromisoformat(latest).date()
        start = (end - timedelta(days=13)).isoformat()
        rows = metrics_db.get_metrics_for_item(ACCOUNT_ITEM_ID, since=start)
        mid = (end - timedelta(days=6)).isoformat()
        for r in rows:
            bucket = cur if r["date"] >= mid else prev
            bucket["impressions"] = bucket.get("impressions", 0) + (r.get("impressions_total") or 0)
            bucket["views"] = bucket.get("views", 0) + (r.get("views") or 0)
    for bucket in (cur, prev):
        imp = bucket.get("impressions") or 0
        views = bucket.get("views") or 0
        bucket["ctr"] = round(views / imp * 100, 2) if imp else None

    deltas = {}
    for key in ("revenue", "units", "impressions", "views", "ctr"):
        c, p = cur.get(key), prev.get(key)
        deltas[key] = _delta_pct(c, p) if c is not None and p is not None else None

    return {"current": cur, "previous": prev, "delta_pct": deltas, "has_data": bool(cur["units"] or prev["units"])}


# How many recent days the same-weekday comparison spans, and how many ISO weeks
# the week-over-week totals cover.
CADENCE_RECENT_DAYS = 14
CADENCE_WEEKS = 8


def sales_cadence(recent_days: int = CADENCE_RECENT_DAYS, weeks: int = CADENCE_WEEKS) -> dict:
    """Short-horizon sales momentum the way a seller actually reads it.

    Two views that long-window aggregates (month-over-month, 90-day trends)
    smooth away — they average out the swings a seller feels day to day:

    - ``daily``: each of the last ``recent_days`` days vs the SAME WEEKDAY a week
      earlier (this Tuesday vs last Tuesday), with the delta. Day-of-week is the
      honest unit because eBay sales have strong weekday/weekend rhythm.
    - ``weekly``: week-over-week order/revenue totals for the last ``weeks`` ISO
      weeks. The current (partial) week is compared like-for-like against the
      same number of elapsed days of the prior week, so a Wednesday isn't judged
      against a full Mon–Sun.

    Orders are distinct non-cancelled orders (a multi-item order counts once),
    bucketed in the seller's timezone. Revenue is the eBay line total.
    """
    from app.services.portfolio_analytics import _parse_dt, _sold_line_items

    tz = seller_tz()
    today = datetime.now(tz).date()

    # Enough history to give the oldest weekly row a prior week to compare
    # against (weeks + 1), plus a small buffer.
    span_days = (weeks + 1) * 7 + 2
    orders_by_day: dict[date, set[str]] = {}
    units_by_day: dict[date, int] = {}
    rev_by_day: dict[date, float] = {}
    for li in _sold_line_items(span_days):
        dt = _parse_dt(li.get("creation_date"))
        if dt is None:
            continue
        d = dt.astimezone(tz).date()
        orders_by_day.setdefault(d, set()).add(li.get("order_id") or "")
        units_by_day[d] = units_by_day.get(d, 0) + (li.get("quantity") or 0)
        rev_by_day[d] = rev_by_day.get(d, 0.0) + (li.get("price") or 0.0)

    def day_orders(d: date) -> int:
        return len(orders_by_day.get(d, ()))

    # --- Same-weekday-vs-last-week, last ``recent_days`` days ---
    daily = []
    for i in range(recent_days - 1, -1, -1):
        d = today - timedelta(days=i)
        cur = day_orders(d)
        prev = day_orders(d - timedelta(days=7))
        daily.append(
            {
                "date": d.isoformat(),
                "dow": d.weekday(),
                "name": DOW_NAMES[d.weekday()][:3],
                "orders": cur,
                "revenue": round(rev_by_day.get(d, 0.0), 2),
                "prev_orders": prev,
                "delta_pct": _delta_pct(cur, prev),
                "partial": d == today,
            }
        )

    # --- Week-over-week totals, last ``weeks`` ISO weeks (Mon-anchored) ---
    this_monday = today - timedelta(days=today.weekday())
    weekly = []
    for w in range(weeks - 1, -1, -1):
        ws = this_monday - timedelta(days=7 * w)
        partial = ws == this_monday
        elapsed = max(1, min(7, (today - ws).days + 1)) if partial else 7
        # Like-for-like: a partial current week vs the same elapsed days of the
        # prior week; a full week vs the full prior week.
        cur = sum(day_orders(ws + timedelta(days=k)) for k in range(elapsed))
        prev = sum(day_orders(ws - timedelta(days=7) + timedelta(days=k)) for k in range(elapsed))
        units = sum(units_by_day.get(ws + timedelta(days=k), 0) for k in range(elapsed))
        rev = sum(rev_by_day.get(ws + timedelta(days=k), 0.0) for k in range(elapsed))
        iso = ws.isocalendar()
        weekly.append(
            {
                "week": f"{iso[0]}-W{iso[1]:02d}",
                "week_start": ws.isoformat(),
                "orders": cur,
                "units": units,
                "revenue": round(rev, 2),
                "prev_orders": prev,
                "delta_pct": _delta_pct(cur, prev),
                "partial": partial,
                "days": elapsed,
            }
        )

    return {
        "timezone": str(tz),
        "today": today.isoformat(),
        "daily": daily,
        "weekly": weekly,
        "has_data": any(orders_by_day.values()),
    }


def relist_check() -> dict:
    """Did relisting (reindex) cause the sales drop? Counts distinct reindexed
    listings and how many ever recorded a sale.

    The exoneration figure behind the slump guide: reindexing dead stock can't
    move overall sales, so a low sold-share clears relisting as a cause. A
    listing "ever sold" if any ``listing_metrics_daily`` row logged
    ``quantity_sold > 0``."""
    with get_inventory_db() as conn:
        total = conn.execute(
            "SELECT COUNT(DISTINCT item_id) FROM listing_action_log WHERE action = 'reindex'"
        ).fetchone()[0]
        if not total:
            return {"reindexed": 0, "sold": 0, "sold_pct": 0.0, "has_data": False}
        sold = conn.execute(
            "SELECT COUNT(DISTINCT l.item_id) FROM listing_action_log l "
            "JOIN listing_metrics_daily m ON m.item_id = l.item_id "
            "WHERE l.action = 'reindex' AND COALESCE(m.quantity_sold, 0) > 0"
        ).fetchone()[0]
    return {"reindexed": total, "sold": sold, "sold_pct": round(sold / total * 100, 1), "has_data": True}


# ---------------------------------------------------------------------------
# Inventory aging
# ---------------------------------------------------------------------------


def inventory_aging() -> dict:
    """Aging buckets ($ tied up per bucket) + the dead-stock list.

    Ages count from the listing's eBay ``StartTime``; a "Sell Similar" relist
    resets it, so this is really "time since last relist".

    Dead stock rows are shaped like ``ListingDiagnosis`` so the frontend can
    reuse the Needs-Attention row + bulk-action machinery on them.
    """
    from app.services.portfolio_analytics import _dead_stock_remediation, _pct_vs_market

    cached = load_cache()
    items = (cached or {}).get("items", [])
    now = datetime.now(UTC)

    try:
        latest_metrics = metrics_db.get_latest_per_item()
    except Exception as e:
        logger.warning("Could not load listing metrics for aging: %s", e)
        latest_metrics = {}
    targets = _audit_target_map()

    buckets = [{"label": label, "count": 0, "value": 0.0} for _, _, label in _AGING_BUCKETS]
    dead: list[dict] = []
    seen: set[str] = set()
    unknown_age = 0

    for it in items:
        iid = it.get("item_id")
        if not iid or iid in seen:
            continue
        seen.add(iid)
        age = _listing_age_days(it.get("start_time"), now)
        if age is None:
            unknown_age += 1
            continue
        price = it.get("price") or 0.0
        value = price * (it.get("quantity") or 1)
        for i, (lo, hi, _label) in enumerate(_AGING_BUCKETS):
            if lo <= age <= hi:
                buckets[i]["count"] += 1
                buckets[i]["value"] += value
                break

        # The per-listing metrics row is a trailing-30-day snapshot, so its
        # views field is already "views in the last 30 days".
        m = latest_metrics.get(iid) or {}
        views_30d = m.get("views") or 0
        watchers = m.get("watchers") or 0
        if age > DEAD_STOCK_AGE_DAYS and views_30d < DEAD_STOCK_MAX_VIEWS_30D and watchers <= DEAD_STOCK_MAX_WATCHERS:
            t = targets.get(iid) or {}
            row = {
                "item_id": iid,
                "card_name": (it.get("aspects") or {}).get("Card Name"),
                "title": it.get("title"),
                "set_name": (it.get("aspects") or {}).get("Set"),
                "image_url": it.get("image_url"),
                "price": price,
                "age_days": age,
                "views": views_30d,
                "watchers": watchers,
                "price_target": t.get("price_target"),
                "diagnosis": "STALE",
            }
            row["pct_vs_market"] = _pct_vs_market(row)
            action, sp, detail = _dead_stock_remediation(row)
            row["recommended_action"] = action
            row["suggested_price"], row["action_detail"] = sp, detail
            dead.append(row)

    dead.sort(key=lambda r: r["price"] or 0.0, reverse=True)
    for b in buckets:
        b["value"] = round(b["value"], 2)

    return {
        "buckets": buckets,
        "dead_stock": dead,
        "dead_stock_count": len(dead),
        "dead_stock_value": round(sum(r["price"] or 0.0 for r in dead), 2),
        "unknown_age_count": unknown_age,
        "has_data": bool(seen),
    }


# ---------------------------------------------------------------------------
# Pricing competitiveness rollup
# ---------------------------------------------------------------------------


def pricing_rollup(stale_item_ids: set[str] | None = None) -> dict:
    """Aggregate the cached price audit for the dashboard."""
    try:
        from app.services.price_audit import load_cached_audit

        audit = load_cached_audit()
    except Exception as e:
        logger.warning("Could not load price audit for rollup: %s", e)
        audit = None
    if not audit:
        return {"available": False}

    items = audit.get("items", [])
    over = [i for i in items if i.get("direction") == "overpriced"]
    total_over = sum(i.get("difference") or 0.0 for i in over)
    pcts = [
        (i.get("difference") or 0.0) / i["target_price"] * 100
        for i in over
        if i.get("target_price") and i["target_price"] > 0
    ]
    scanned_at = audit.get("scanned_at")
    age_hours = (datetime.now(UTC).timestamp() - scanned_at) / 3600 if scanned_at else None

    return {
        "available": True,
        "overpriced_count": len(over),
        "underpriced_count": sum(1 for i in items if i.get("direction") == "underpriced"),
        "total_over_market": round(total_over, 2),
        "avg_pct_over": round(sum(pcts) / len(pcts), 1) if pcts else 0.0,
        "overlap_with_stale": sum(1 for i in over if i.get("item_id") in (stale_item_ids or set())),
        "scanned_at": scanned_at,
        "stale": age_hours is None or age_hours > PRICING_ROLLUP_STALE_HOURS,
    }


# ---------------------------------------------------------------------------
# Sold over/under market
# ---------------------------------------------------------------------------


def _median(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    if not n:
        return 0.0
    mid = n // 2
    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2


def sold_vs_market(days: int = 365) -> dict:
    """Where do realized sale prices sit vs market, per segment?

    Uses the market-price snapshots stamped on order line items. ``proxy``
    rows were backfilled from *today's* market rather than the market at sale
    time — segments lean on them only when nothing better exists, and the
    share is reported so the UI can caveat it.
    """
    from app.db.inventory_db import set_names_by_item
    from app.services.card_matching import resolve_set_from_title
    from app.services.grading import is_graded
    from app.services.portfolio_analytics import _price_band, _since_iso

    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT li.ebay_item_id, li.title, li.price, li.quantity, li.market_price, li.target_price, "
            "       li.market_source "
            "FROM order_line_items li JOIN orders o ON li.order_id = o.ebay_order_id "
            "WHERE o.status != 'CANCELLED' AND o.creation_date >= ? AND li.market_price IS NOT NULL",
            (_since_iso(days),),
        ).fetchall()

    inv_set = set_names_by_item()
    segments: dict[tuple[str, str], dict] = {}
    premiums_all: list[float] = []
    premiums_exact: list[float] = []
    vs_target_all: list[float] = []
    proxy_rows = 0
    floor_excluded = 0

    for r in rows:
        market = r["market_price"]
        price = r["price"]
        qty = r["quantity"] or 1
        if not market or market <= 0 or price is None:
            continue
        unit_price = price / qty if qty else price
        # Realized vs the app's own target price (floor/adjustment-aware) —
        # meaningful for every card, including penny commons.
        target = r["target_price"]
        if target and target > 0:
            vs_target_all.append((unit_price - target) / target * 100)
        if market < PREMIUM_MIN_MARKET:
            floor_excluded += 1
            continue
        premium = (unit_price - market) / market * 100
        premiums_all.append(premium)
        is_proxy = r["market_source"] == "proxy_current"
        if is_proxy:
            proxy_rows += 1
        else:
            premiums_exact.append(premium)

        title = r["title"] or ""
        set_name = inv_set.get(r["ebay_item_id"]) or resolve_set_from_title(title) or "Unknown"
        graded = "Graded" if is_graded({"title": title}) else "Raw"
        for dim, key in (("set", set_name), ("graded", graded), ("price_band", _price_band(unit_price))):
            seg = segments.setdefault(
                (dim, key),
                {"dimension": dim, "key": key, "premiums": [], "exact": [], "proxy": 0},
            )
            seg["premiums"].append(premium)
            if is_proxy:
                seg["proxy"] += 1
            else:
                seg["exact"].append(premium)

    seg_rows = []
    for seg in segments.values():
        n = len(seg["premiums"])
        n_exact = len(seg["exact"])
        proxy_share = round(seg["proxy"] / n, 2) if n else 0.0
        # Headline premium uses exact (sale-time) snapshots; proxy rows are
        # backfilled from *today's* market and only measure price drift, so they
        # back the number only when there's nothing exact (then it's flagged).
        estimated = n_exact == 0
        median = _median(seg["exact"]) if n_exact else _median(seg["premiums"])
        # Only advise when enough real snapshots back it and it isn't mostly
        # proxy drift — otherwise a near-100%-proxy segment flashes false advice.
        rec = None
        if n_exact >= PREMIUM_MIN_SAMPLE and proxy_share <= 0.5:
            if median >= PREMIUM_SIGNAL_PCT:
                rec = "sells_above_market"
            elif median <= -PREMIUM_SIGNAL_PCT:
                rec = "sells_below_market"
        seg_rows.append(
            {
                "dimension": seg["dimension"],
                "key": seg["key"],
                "n": n,
                "n_exact": n_exact,
                "median_premium_pct": round(median, 1),
                "proxy_share": proxy_share,
                "estimated": estimated,
                "signal": rec,
            }
        )
    seg_rows.sort(key=lambda s: s["median_premium_pct"], reverse=True)

    overall_exact = bool(premiums_exact)
    return {
        "days": days,
        "segments": seg_rows,
        "overall_median_premium_pct": round(_median(premiums_exact if overall_exact else premiums_all), 1),
        "overall_estimated": not overall_exact,
        "median_vs_target_pct": round(_median(vs_target_all), 1) if vs_target_all else None,
        "covered": len(premiums_all),
        "exact_covered": len(premiums_exact),
        "floor_excluded": floor_excluded,
        "proxy_share": round(proxy_rows / len(premiums_all), 2) if premiums_all else 0.0,
        "has_data": bool(premiums_all),
    }


# ---------------------------------------------------------------------------
# Promoted Listings performance (Marketing API data, synced separately)
# ---------------------------------------------------------------------------


def ad_performance(days: int = 30) -> dict:
    """Spend / ROAS / ad-attributed share from ``ad_metrics_daily``."""
    from app.db import ads_db
    from app.services.portfolio_analytics import _since_iso

    since = (datetime.now(UTC).date() - timedelta(days=days)).isoformat()
    totals = ads_db.ad_totals(since)
    spend = totals.get("spend") or 0.0
    ad_revenue = totals.get("sale_amount") or 0.0
    if not totals.get("latest_date"):
        return {"has_data": False, "days": days}

    # eBay reports ad sale_amount inclusive of shipping, so the share denominator
    # must be gross order totals (also shipping-inclusive) — using line-item
    # subtotals understates it and lets the share exceed 100%. Clamp regardless.
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(total), 0) AS gross FROM orders WHERE status != 'CANCELLED' AND creation_date >= ?",
            (_since_iso(days),),
        ).fetchone()
    total_gross = (row["gross"] if row else 0.0) or 0.0
    share = min(1.0, ad_revenue / total_gross) if total_gross else None

    return {
        "has_data": True,
        "days": days,
        "spend": round(spend, 2),
        "clicks": totals.get("clicks") or 0,
        "impressions": totals.get("impressions") or 0,
        "ad_sales": totals.get("sales") or 0,
        "ad_revenue": round(ad_revenue, 2),
        "roas": round(ad_revenue / spend, 2) if spend else None,
        "ad_share_of_revenue": round(share, 3) if share is not None else None,
        "daily": ads_db.ad_daily_series(since),
        "latest_date": totals.get("latest_date"),
    }


def ad_listing_roi(limit: int = 20) -> dict:
    """Per-listing ad ROI from the per-listing snapshots the sync already stores
    but nothing reads. Surfaces the worst payback first: listings burning ad
    spend with little or no attributed return are the weekly "cut the ad rate"
    candidates; consistent winners are where to lean in.
    """
    from app.db import ads_db

    rows = ads_db.ad_listing_totals()
    if not rows:
        return {"has_data": False, "listings": [], "as_of": None}

    cached = load_cache() or {}
    by_id = {it.get("item_id"): it for it in cached.get("items", []) if it.get("item_id")}

    listings = []
    for r in rows:
        spend = r.get("ad_fees") or 0.0
        revenue = r.get("sale_amount") or 0.0
        impressions = r.get("impressions") or 0
        if not (spend or revenue or impressions):
            continue
        it = by_id.get(r["item_id"]) or {}
        listings.append(
            {
                "item_id": r["item_id"],
                "title": it.get("title"),
                "card_name": (it.get("aspects") or {}).get("Card Name"),
                "image_url": it.get("image_url"),
                "price": it.get("price"),
                "spend": round(spend, 2),
                "ad_revenue": round(revenue, 2),
                "ad_sales": r.get("sales") or 0,
                "clicks": r.get("clicks") or 0,
                "impressions": impressions,
                "roas": round(revenue / spend, 2) if spend else None,
                "ad_fee_pct_of_sale": round(spend / revenue * 100, 1) if revenue else None,
            }
        )

    # Worst payback first: spend-with-no-return (roas None → sort as -1) then
    # lowest ROAS, biggest spenders breaking ties.
    listings.sort(key=lambda x: (x["roas"] if x["roas"] is not None else -1.0, -x["spend"]))
    return {"has_data": bool(listings), "listings": listings[:limit], "as_of": rows[0]["date"]}
