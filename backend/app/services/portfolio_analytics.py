"""Portfolio analytics — aggregate sales/traffic for the Performance dashboard.

Most metrics come from data already on disk (the ``orders`` / ``order_line_items``
/ ``inventory`` tables and the eBay inventory cache).  The conversion funnel and
per-listing traffic trends come from ``listing_metrics_daily`` (populated by
``metrics_sync``); the account-wide daily series lives under the
``ACCOUNT_ITEM_ID`` sentinel.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from datetime import UTC, date, datetime, timedelta

from app.db import metrics_db
from app.db.inventory_db import get_inventory_db, set_names_by_item
from app.services.cache_store import JsonCacheFile
from app.services.card_matching import resolve_set_from_title
from app.services.ebay_inventory_cache import load_cache, sellable_items
from app.services.metrics_sync import ACCOUNT_ITEM_ID

logger = logging.getLogger(__name__)

_CACHE_FILE = JsonCacheFile("performance_analytics_cache.json")

_PRICE_BANDS = [
    (0, 2, "< $2"),
    (2, 5, "$2–5"),
    (5, 10, "$5–10"),
    (10, 25, "$10–25"),
    (25, 50, "$25–50"),
    (50, 100, "$50–100"),
    (100, float("inf"), "$100+"),
]

_DTS_BUCKETS = [
    (0, 7, "0–7d"),
    (8, 14, "8–14d"),
    (15, 30, "15–30d"),
    (31, 60, "31–60d"),
    (61, 90, "61–90d"),
    (91, 10**9, "90d+"),
]


def _price_band(price: float | None) -> str:
    if price is None:
        return "Unknown"
    for lo, hi, label in _PRICE_BANDS:
        if lo <= price < hi:
            return label
    return "Unknown"


def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    # Stored timestamps are a mix of naive and tz-aware strings. Normalize to
    # aware UTC so comparisons/subtractions never raise on offset mismatch.
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _since_iso(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


# ---------------------------------------------------------------------------
# Sales / revenue (orders)
# ---------------------------------------------------------------------------


# Per-build memo: a single dashboard build calls _sold_line_items ~10+ times
# across 3 windows (kpis, sell_through, sales_over_time, 3× segment_breakdown,
# slow_day, action_effectiveness, ad_performance). Each call opens a fresh
# SQLite connection and re-runs the orders JOIN, holding the single writer
# longer. Memoizing by `days` for the build's duration collapses the repeats to
# one query per distinct window. Thread-local so the GET threadpool worker and
# the background-rebuild daemon never share state.
_build_memo = threading.local()


def _begin_build_memo() -> None:
    _build_memo.sold = {}


def _end_build_memo() -> None:
    _build_memo.sold = None


def _sold_line_items(days: int) -> list[dict]:
    """Line items from non-cancelled orders within the window, with order date.

    Read-only callers must not mutate the returned list/dicts — within a build
    it's a shared memoized instance.
    """
    memo = getattr(_build_memo, "sold", None)
    if memo is not None and days in memo:
        return memo[days]
    since = _since_iso(days)
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT li.ebay_item_id, li.title, li.sku, li.quantity, li.price, "
            "       o.ebay_order_id AS order_id, o.creation_date, o.status "
            "FROM order_line_items li JOIN orders o ON li.order_id = o.ebay_order_id "
            "WHERE o.status != 'CANCELLED' AND o.creation_date >= ? ",
            (since,),
        ).fetchall()
    result = [dict(r) for r in rows]
    if memo is not None:
        memo[days] = result
    return result


def sales_over_time(days: int = 90, granularity: str = "day") -> list[dict]:
    """Revenue / units / order count bucketed by day or week."""
    items = _sold_line_items(days)
    buckets: dict[str, dict] = {}
    order_keys: dict[str, set] = {}
    for li in items:
        dt = _parse_dt(li.get("creation_date"))
        if dt is None:
            continue
        if granularity == "week":
            iso = dt.isocalendar()
            key = f"{iso[0]}-W{iso[1]:02d}"
        else:
            key = dt.date().isoformat()
        b = buckets.setdefault(key, {"date": key, "revenue": 0.0, "units": 0, "orders": 0})
        qty = li.get("quantity") or 0
        # ``price`` is the eBay line total (unit × quantity); do NOT multiply by
        # qty again. ``units`` still sums quantity for the unit count.
        b["revenue"] += li.get("price") or 0.0
        b["units"] += qty
        # Count distinct orders, not (item, timestamp) pairs: a multi-item order
        # is one order, and two same-second orders for one item are two orders.
        order_keys.setdefault(key, set()).add(li.get("order_id") or "")
    for key, b in buckets.items():
        b["orders"] = len(order_keys.get(key, set()))
        b["revenue"] = round(b["revenue"], 2)
    return sorted(buckets.values(), key=lambda x: x["date"])


# ---------------------------------------------------------------------------
# Sell-through + days-to-sell (inventory + cache)
# ---------------------------------------------------------------------------


def _active_listing_count() -> int:
    cached = load_cache()
    if not cached:
        return 0
    # Sell-through denominator: count only live, in-stock listings — a sold/
    # shipped copy is no longer an active listing.
    return len({it.get("item_id") for it in sellable_items(cached) if it.get("item_id")})


def sell_through(days: int = 90) -> dict:
    """Monthly sell-through rate: units sold (scaled to a 30-day equivalent)
    over that scaled flow plus current active listings.

    The active count is a present-day snapshot with no window, so dividing a
    window's raw sold count by it makes a longer range mechanically inflate the
    rate (1y ≈ 12× the 30d for identical performance). Scaling sold to a 30-day
    equivalent keeps all three windows comparable.
    """
    items = _sold_line_items(days)
    sold = sum(li.get("quantity") or 0 for li in items)
    sold_monthly = sold * 30 / days if days else sold
    active = _active_listing_count()
    denom = sold_monthly + active
    rate = (sold_monthly / denom) if denom else 0.0
    return {"sold": sold, "active": active, "sell_through_rate": round(rate, 4), "basis": "monthly", "days": days}


def days_to_sell_distribution(days: int | None = None) -> dict:
    """Distribution of days from a listing going live to its sale.

    The age anchor is the earliest day we observed the listing live in
    ``listing_metrics_daily`` (a real eBay signal), falling back to the
    inventory import timestamp when there's no traffic history — import time
    alone is unreliable because a bulk import stamps many cards with one date.
    ``days`` restricts to sales within the trailing window (so the KPI tracks
    the range selector); ``None`` covers all time for the distribution chart.
    Mean/median are ``None`` (not 0) when there's no sample.
    """
    where = "WHERE i.status IN ('sold', 'shipped') AND i.sold_at IS NOT NULL AND i.sold_at != ''"
    params: list = []
    if days is not None:
        where += " AND i.sold_at >= ?"
        params.append(_since_iso(days))
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT i.created_at, i.sold_at, "
            "       (SELECT MIN(m.date) FROM listing_metrics_daily m WHERE m.item_id = i.ebay_item_id) AS first_seen "
            f"FROM inventory i {where}",
            params,
        ).fetchall()

    spans: list[int] = []
    for r in rows:
        listed = _parse_dt(r["first_seen"]) or _parse_dt(r["created_at"])
        sold = _parse_dt(r["sold_at"])
        if listed and sold and sold >= listed:
            spans.append((sold - listed).days)

    dist = [{"label": label, "count": 0} for _, _, label in _DTS_BUCKETS]
    for span in spans:
        for i, (lo, hi, _label) in enumerate(_DTS_BUCKETS):
            if lo <= span <= hi:
                dist[i]["count"] += 1
                break

    spans_sorted = sorted(spans)
    median = spans_sorted[len(spans_sorted) // 2] if spans_sorted else None
    mean = round(sum(spans) / len(spans), 1) if spans else None
    return {"distribution": dist, "median": median, "mean": mean, "sample": len(spans)}


# ---------------------------------------------------------------------------
# Conversion funnel + trends (snapshots)
# ---------------------------------------------------------------------------


def conversion_funnel(days: int = 30) -> dict:
    """Impressions → views → sales over the window (account-wide daily rows)."""
    start = (datetime.now(UTC).date() - timedelta(days=days)).isoformat()
    end = datetime.now(UTC).date().isoformat()
    rows = [r for r in metrics_db.get_metrics_for_item(ACCOUNT_ITEM_ID, since=start) if r["date"] <= end]
    impressions = sum(r.get("impressions_total") or 0 for r in rows)
    views = sum(r.get("views") or 0 for r in rows)
    sales = sum(r.get("quantity_sold") or 0 for r in rows)
    ctr = round(views / impressions * 100, 2) if impressions else 0.0
    conversion = round(sales / views * 100, 2) if views else 0.0
    return {
        "impressions": impressions,
        "views": views,
        "sales": sales,
        "ctr": ctr,
        "conversion": conversion,
        "has_data": bool(rows),
        "days": days,
    }


def listing_trend(item_id: str, days: int = 90) -> list[dict]:
    """Per-listing daily series for the sparkline."""
    start = (datetime.now(UTC).date() - timedelta(days=days)).isoformat()
    rows = metrics_db.get_metrics_for_item(item_id, since=start)
    return [
        {
            "date": r["date"],
            "impressions": r.get("impressions_total"),
            "views": r.get("views"),
            "watchers": r.get("watchers"),
            "ctr": r.get("ctr"),
            "conversion": r.get("conversion"),
            "price": r.get("price"),
        }
        for r in rows
    ]


# Full retained history; the frontend filters to the active 30/90/365 range.
_TREND_MAX_DAYS = 180
# A daily point whose value exceeds this multiple of the series median is almost
# certainly a corrupt sync (e.g. a duplicated ad pull that 100×'d impressions on
# one day), not a real spike — drop it so it can't blow out the chart axis.
_OUTLIER_FACTOR = 12.0


def _drop_outliers(series: list[dict], key: str) -> tuple[list[dict], int]:
    """Drop points whose ``key`` value exceeds ``_OUTLIER_FACTOR`` × the median.

    Needs a few points to have a stable median; below that it leaves the series
    untouched. Returns ``(kept, dropped_count)``.
    """
    vals = sorted(v for r in series if (v := r.get(key)) and v > 0)
    if len(vals) < 5:
        return series, 0
    median = vals[len(vals) // 2]
    if median <= 0:
        return series, 0
    cap = median * _OUTLIER_FACTOR
    kept = [r for r in series if (r.get(key) or 0) <= cap]
    return kept, len(series) - len(kept)


def account_trend(days: int = _TREND_MAX_DAYS) -> dict:
    """Account-wide daily traffic series for the impressions trend chart.

    Organic/total traffic comes from the ``ACCOUNT_ITEM_ID`` rows in
    ``listing_metrics_daily``; promoted impressions from ``ad_metrics_daily``.
    Corrupt single-day spikes are dropped (see ``_drop_outliers``) so a bad sync
    can't distort the chart. Returns ``{organic, promoted, dropped_outliers}``.
    """
    from app.db import ads_db

    start = (datetime.now(UTC).date() - timedelta(days=days)).isoformat()
    organic = [
        {
            "date": r["date"],
            "impressions": r.get("impressions_total") or r.get("impressions_search") or 0,
            "impressions_search": r.get("impressions_search") or 0,
            "views": r.get("views") or 0,
            "ctr": r.get("ctr"),
            "conversion": r.get("conversion"),
            "sold": r.get("quantity_sold") or 0,
        }
        for r in metrics_db.get_metrics_for_item(ACCOUNT_ITEM_ID, since=start)
    ]
    organic, dropped_org = _drop_outliers(organic, "impressions")

    promoted = [
        # clicks = promoted views, letting the chart split organic vs promoted
        # views the same way it already splits impressions.
        {"date": r["date"], "impressions": r.get("impressions") or 0, "clicks": r.get("clicks") or 0}
        for r in ads_db.ad_impressions_daily(start)
    ]
    promoted, dropped_promo = _drop_outliers(promoted, "impressions")

    return {"organic": organic, "promoted": promoted, "dropped_outliers": dropped_org + dropped_promo}


def _stale_days(through: str | None) -> int | None:
    """Calendar days between ``through`` (YYYY-MM-DD) and today, or None."""
    if not through:
        return None
    try:
        return (datetime.now(UTC).date() - date.fromisoformat(through)).days
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Segment breakdown + best time to list
# ---------------------------------------------------------------------------


def _cache_segment_map(by: str) -> tuple[dict[str, str], dict[str, int]]:
    """(item_id -> segment, segment -> active count) from the inventory cache."""
    cached = load_cache()
    seg_of: dict[str, str] = {}
    active: dict[str, int] = {}
    if not cached:
        return seg_of, active
    seen: set[str] = set()
    # Segment active counts exclude sold/shipped listings (live + in stock only).
    for it in sellable_items(cached):
        iid = it.get("item_id")
        if not iid or iid in seen:
            continue
        seen.add(iid)
        aspects = it.get("aspects") or {}
        if by == "condition":
            graded = it.get("condition_id") == 2750
            seg = "Graded" if graded else (aspects.get("Card Condition") or aspects.get("Condition") or "Ungraded")
        elif by == "price_band":
            seg = _price_band(it.get("price"))
        else:  # set
            seg = aspects.get("Set") or resolve_set_from_title(it.get("title")) or "Unknown"
        seg_of[iid] = seg
        active[seg] = active.get(seg, 0) + 1
    return seg_of, active


def segment_breakdown(by: str = "set", days: int = 90) -> dict:
    """Active count / units sold / revenue / sell-through per segment."""
    if by not in ("set", "condition", "price_band"):
        by = "set"
    seg_of, active = _cache_segment_map(by)
    # Sold/ended listings have dropped out of the active cache, so resolve their
    # set from persistent sources: the inventory table (set_name survives a sale)
    # then the eBay listing title. This is what keeps the bulk of sold revenue
    # out of the "Unknown" bucket.
    inv_set = set_names_by_item() if by == "set" else {}

    agg: dict[str, dict] = {}
    for seg, cnt in active.items():
        agg[seg] = {"key": seg, "active": cnt, "units_sold": 0, "revenue": 0.0}

    for li in _sold_line_items(days):
        iid = li.get("ebay_item_id", "")
        if by == "price_band":
            seg = _price_band(li.get("price"))
        elif by == "set":
            seg = inv_set.get(iid) or seg_of.get(iid) or resolve_set_from_title(li.get("title")) or "Unknown"
        else:
            seg = seg_of.get(iid, "Unknown")
        row = agg.setdefault(seg, {"key": seg, "active": 0, "units_sold": 0, "revenue": 0.0})
        qty = li.get("quantity") or 0
        row["units_sold"] += qty
        # ``price`` is the line total — add it directly, don't re-multiply by qty.
        row["revenue"] += li.get("price") or 0.0

    rows = []
    for row in agg.values():
        # Scale sold to a 30-day equivalent before dividing by the present-day
        # active count, matching sell_through() so the rate is window-comparable.
        sold_monthly = row["units_sold"] * 30 / days if days else row["units_sold"]
        denom = sold_monthly + row["active"]
        row["sell_through"] = round(sold_monthly / denom, 4) if denom else 0.0
        row["revenue"] = round(row["revenue"], 2)
        rows.append(row)

    # Drop "Unknown" — the residual is genuinely unidentifiable (sealed lots,
    # jumbo/oversized, non-card items), and a giant Unknown bar drowns out the
    # real sets. (condition uses Graded/Ungraded, so this only affects set/price.)
    unknown = next((r for r in rows if r["key"] == "Unknown"), None)
    if unknown:
        logger.info(
            "segment_breakdown(%s): hiding Unknown (%d sold, $%.2f revenue)",
            by,
            unknown["units_sold"],
            unknown["revenue"],
        )
        rows = [r for r in rows if r["key"] != "Unknown"]

    rows.sort(key=lambda r: r["revenue"], reverse=True)
    return {"dimension": by, "rows": rows}


def best_time_to_list(days: int = 365) -> dict:
    """Sales counts bucketed by weekday and by hour (buyer purchase timing).

    Buckets in the seller's timezone — order timestamps are UTC, and bucketing
    them raw shifts US-evening sales into the next weekday.
    """
    from app.services.performance_insights import seller_tz

    tz = seller_tz()
    by_weekday = [0] * 7
    by_hour = [0] * 24
    cells: dict[tuple[int, int], int] = {}
    for li in _sold_line_items(days):
        dt = _parse_dt(li.get("creation_date"))
        if dt is None:
            continue
        dt = dt.astimezone(tz)
        qty = li.get("quantity") or 1
        by_weekday[dt.weekday()] += qty
        by_hour[dt.hour] += qty
        cells[(dt.weekday(), dt.hour)] = cells.get((dt.weekday(), dt.hour), 0) + qty
    grid = [{"dow": dow, "hour": hour, "sales": n} for (dow, hour), n in cells.items()]
    return {
        "by_weekday": [{"dow": i, "sales": by_weekday[i]} for i in range(7)],
        "by_hour": [{"hour": i, "sales": by_hour[i]} for i in range(24)],
        "grid": grid,
    }


# ---------------------------------------------------------------------------
# Portfolio KPI roll-up
# ---------------------------------------------------------------------------


def portfolio_kpis(days: int = 90, *, st: dict | None = None, funnel: dict | None = None) -> dict:
    """Headline numbers for the KPI card row.

    ``st``/``funnel`` may be passed in by ``_window_metrics`` (which needs them
    standalone too) so the sell-through and funnel queries aren't computed twice
    per window.
    """
    items = _sold_line_items(days)
    units = sum(li.get("quantity") or 0 for li in items)
    # ``price`` is the line total (unit × quantity) — sum it directly.
    revenue = round(sum(li.get("price") or 0.0 for li in items), 2)
    st = st or sell_through(days)
    dts = days_to_sell_distribution(days)
    # Funnel honors the selected window so CTR/Conversion track 30d/90d/1y.
    # Account traffic retention (~90 days) naturally caps the 365 window.
    funnel = funnel or conversion_funnel(days)
    return {
        "total_sales": units,
        "revenue": revenue,
        "avg_sell_through": st["sell_through_rate"],
        "avg_days_to_sell": dts["mean"],
        "portfolio_ctr": funnel["ctr"],
        "portfolio_conversion": funnel["conversion"],
        "days": days,
    }


# ---------------------------------------------------------------------------
# Dashboard assembler (combines everything + per-listing diagnoses)
# ---------------------------------------------------------------------------


def _suggested_drop_price(price: float | None) -> float | None:
    """A ~10% markdown rounded to a .99 charm price, for conversion problems.

    Returns None when the charm-rounded result wouldn't actually fall below the
    current price — cheap ``.99`` cards where 10% rounds back to the same charm
    price would otherwise produce a useless "drop to the price you're already at"
    suggestion. The epsilon keeps float rounding noise from passing as a drop.
    """
    if not price:
        return None
    dropped = price * 0.9
    suggested = max(0.99, round(dropped) - 0.01)
    return suggested if suggested + 0.005 < price else None


def _conversion_drop_target(item: dict) -> tuple[float | None, str | None]:
    """(suggested_price, action_detail) for a conversion problem.

    Prefer the market-anchored target from the price audit (condition-adjusted,
    .99-rounded, respects the user's pricing settings). Fall back to a flat ~10%
    markdown only when the listing has no usable target (unmatched cards, or the
    listing is already at/under market so the audit target wouldn't lower it).
    """
    price = item.get("price")
    target = item.get("price_target")
    if target and price and float(target) < float(price):
        target = round(float(target), 2)
        pct_over = round((price - target) / target * 100) if target else 0
        suffix = f" (≈{pct_over}% over market)" if pct_over > 0 else " (to market)"
        return target, f"Drop to ${target:.2f}{suffix}"
    sp = _suggested_drop_price(price)
    if sp:
        return sp, f"Drop to ${sp:.2f}"
    return None, None


def _pct_vs_market(item: dict) -> int | None:
    """How far the asking price sits above (+) / below (-) the market target."""
    price = item.get("price")
    target = item.get("price_target")
    if target and price and float(target) > 0:
        return round((float(price) - float(target)) / float(target) * 100)
    return None


def _dead_stock_remediation(item: dict) -> tuple[str, float | None, str | None]:
    """Pick the right lever for a dead-stock listing from its signals.

    Dead stock is invisible by definition (views < 5, watchers <= 1), so a price
    nudge nobody sees does nothing — the default fix is to refresh search
    visibility (re-index). Only when the price audit says the card sits
    meaningfully over market do we recommend a real, market-anchored drop.

    Returns ``(recommended_action, suggested_price, action_detail)``.
    """
    pct = _pct_vs_market(item)
    if item.get("price_target") and pct is not None and pct >= 10:
        sp, detail = _conversion_drop_target(item)
        if sp:
            return "drop_price", sp, detail
    return "reindex", None, "Re-index — refresh search visibility"


def _suggested_offer_pct(item: dict) -> int:
    """Watcher-offer discount, scaled by how far over market the price sits.

    Research: 5% is the floor, 10–15% moves slow stock. Nudge harder when the
    listing is also overpriced, gentler when it's already at/under market.
    """
    pct_over = _pct_vs_market(item)
    if pct_over is None:
        return 10
    if pct_over >= 20:
        return 15
    if pct_over >= 10:
        return 12
    if pct_over <= 0:
        return 8
    return 10


_ACTION_COOLDOWN_DAYS = 14


def _severity(diagnosis: str, price: float | None, signals: dict) -> float:
    """Rank a diagnosis by money at stake × strength of the evidence.

    Demand-proven problems (watchers waiting, traffic that won't convert) on
    expensive cards rank first; a $1 common with thin impressions ranks last.
    """
    value = max(price or 0.0, 1.0)
    watchers = signals.get("watchers") or 0
    views = signals.get("views") or 0
    impressions = signals.get("impressions") or 0
    if diagnosis == "WATCHER_NO_BUY":
        signal = 1.0 + min(watchers * 0.25, 1.0)
    elif diagnosis == "CONVERSION_PROBLEM":
        signal = 0.8 + min(views / 100.0, 0.6)
    elif diagnosis == "CLICK_PROBLEM":
        signal = 0.6 + min(impressions / 2000.0, 0.4)
    else:  # VISIBILITY_PROBLEM
        signal = 0.5
    return round(value * signal, 2)


def _extract_diagnoses(health: dict) -> list[dict]:
    """Pull the per-listing 'needs attention' rows out of a health audit result.

    Listings acted on (reindex/drop_price/send_offer/optimize) within the last
    ``_ACTION_COOLDOWN_DAYS`` are suppressed so they don't immediately reappear
    before eBay metrics can change. Rows are sorted by ``severity`` so the
    frontend can show the highest-stakes problems first.
    """
    on_cooldown = metrics_db.actioned_within(_ACTION_COOLDOWN_DAYS)
    out = []
    for it in health.get("items", []):
        diagnosis = it.get("diagnosis")
        if diagnosis in (None, "HEALTHY", "NO_DATA"):
            continue
        if it.get("item_id") in on_cooldown:
            continue
        signals = it.get("perf_signals") or {}
        action = it.get("recommended_action") or "none"
        action_detail = None
        suggested_price = None
        suggested_discount_pct = None
        if action == "drop_price":
            suggested_price, action_detail = _conversion_drop_target(it)
        elif action == "send_offer":
            suggested_discount_pct = _suggested_offer_pct(it)
            action_detail = f"Send {suggested_discount_pct}% offer"
        out.append(
            {
                "item_id": it.get("item_id"),
                "card_name": it.get("card_name"),
                "title": it.get("title"),
                "set_name": it.get("set_name"),
                "image_url": it.get("image_url"),
                "price": it.get("price"),
                "health_score": it.get("health_score"),
                "performance_score": it.get("performance_score"),
                "impressions": signals.get("impressions"),
                "views": signals.get("views"),
                "ctr": signals.get("ctr"),
                "conversion": signals.get("conversion"),
                "watchers": signals.get("watchers"),
                "diagnosis": diagnosis,
                "severity": _severity(diagnosis, it.get("price"), signals),
                "age_days": it.get("age_days"),
                "recommended_action": action,
                "action_detail": action_detail,
                "suggested_price": suggested_price,
                "suggested_discount_pct": suggested_discount_pct,
                "price_target": it.get("price_target"),
                "pct_vs_market": _pct_vs_market(it),
                "missing_specifics": it.get("missing_specifics"),
                # Refresh disposition: inventory-managed listings can't be soft-
                # reindexed and may only relist if dead stock (else the reason).
                "inventory_managed": it.get("inventory_managed", False),
                "relist_eligible": it.get("relist_eligible", True),
                "relist_block_reason": it.get("relist_block_reason"),
            }
        )
    out.sort(key=lambda d: d["severity"], reverse=True)
    return out


_WINDOWS = (30, 90, 365)


def _window_metrics(days: int) -> dict:
    """Window-dependent slice of the dashboard (kpis/funnel/sell-through/
    timeseries/segments) for a single range. Precomputed for every window so
    the frontend can switch 30d/90d/1y instantly with no refetch."""
    from app.db import finances_db
    from app.services import performance_insights

    # Compute funnel + sell-through once and hand them to portfolio_kpis instead
    # of letting it recompute them (they're surfaced standalone here too).
    funnel = conversion_funnel(days)
    st = sell_through(days)
    return {
        "kpis": portfolio_kpis(days, st=st, funnel=funnel),
        "funnel": funnel,
        "sell_through": st,
        "timeseries": sales_over_time(days, "day"),
        "segments": {
            "set": segment_breakdown("set", days)["rows"],
            "condition": segment_breakdown("condition", days)["rows"],
            "price_band": segment_breakdown("price_band", days)["rows"],
        },
        "fees": _safe("fees", finances_db.fees_summary, _since_iso(days)),
        "slow_day": _safe("slow_day", performance_insights.slow_day_insights, days),
        "ads": _safe("ads", performance_insights.ad_performance, days),
    }


def _ad_health_block(ads_through: str | None) -> dict:
    """Ad-sync status + campaign snapshot state for the Ad Health card.

    Everything reads local state (settings JSON, snapshot tables) — no live
    eBay calls, so the dashboard build stays fast and offline-safe.
    """
    from app.db import events_db
    from app.services.metrics_sync import get_ad_sync_status

    status = get_ad_sync_status()
    last_success = status.get("last_success_at")
    last_sync_at = None
    if last_success:
        with contextlib.suppress(ValueError, TypeError):
            last_sync_at = int(datetime.fromisoformat(last_success).timestamp())
    if status.get("last_error"):
        sync_status = "error"
    elif last_success:
        sync_status = "ok"
    else:
        sync_status = "never"

    campaigns = []
    snapshot = events_db.latest_campaign_snapshot()
    if snapshot:
        _, rows = snapshot
        campaigns = [
            {
                "campaign_id": c["campaign_id"],
                "name": c.get("name"),
                "status": c.get("status"),
                "funding_model": c.get("funding_model"),
                "ad_rate": c.get("bid_percentage"),
            }
            for c in rows
        ]

    rate_history = []
    for e in events_db.campaign_rate_history():
        if e.get("event_type") != "ad_rate_change":
            continue
        detail = e.get("detail") if isinstance(e.get("detail"), dict) else {}
        rate_history.append(
            {
                "date": e["event_date"],
                "campaign_id": detail.get("campaign_id"),
                "campaign_name": e.get("title"),
                "from_rate": detail.get("from_rate", detail.get("median_before")),
                "to_rate": detail.get("to_rate", detail.get("median_after")),
            }
        )

    return {
        "has_data": bool(status or campaigns or ads_through),
        "last_sync_at": last_sync_at,
        "last_sync_status": sync_status,
        "last_error": status.get("last_error"),
        "ads_through": ads_through,
        "stale_days": _stale_days(ads_through),
        "campaigns": campaigns,
        "rate_history": rate_history,
    }


def _safe(label: str, fn, *args, fallback=None):
    """Run one dashboard section, degrading to ``fallback`` instead of taking
    the whole payload down — sections draw on optional caches (price audit,
    metrics) that may be absent."""
    try:
        return fn(*args)
    except Exception as e:
        logger.warning("Dashboard section %s failed: %s", label, e)
        return fallback if fallback is not None else {"has_data": False}


def build_performance_dashboard(days: int = 90, refresh_health: bool = False) -> dict:
    """Assemble the full Performance-tab payload and cache it.

    Window-dependent metrics are precomputed for all of ``_WINDOWS`` under
    ``windows`` so the range selector switches client-side without a refetch.
    ``days_to_sell``/``best_time`` and the health-derived fields are
    window-independent and stay at the top level. ``days`` is retained for API
    compatibility but no longer drives the windowing.
    """
    from app.services import action_effectiveness, performance_insights
    from app.services.listing_health import load_cached_health, run_health_audit

    _begin_build_memo()
    try:
        health = (None if refresh_health else load_cached_health()) or run_health_audit()
        diagnoses = _extract_diagnoses(health)

        aging = _safe("aging", performance_insights.inventory_aging)
        stale_ids = {r["item_id"] for r in aging.get("dead_stock", [])}
        slow = _safe("slow_day", performance_insights.slow_day_insights, 90)

        from app.db import ads_db, finances_db

        metrics_through = _safe("metrics_through", metrics_db.latest_metric_date, fallback=None)
        ads_through = _safe("ads_through", ads_db.latest_ad_date, fallback=None)

        # Events feed first: the slump detector attributes its alerts to it.
        events = _safe("events", performance_insights.events_feed, fallback=[])
        cadence = _safe("sales_cadence", performance_insights.sales_cadence)
        wow = _safe("wow", performance_insights.wow_deltas)
        alerts = _safe(
            "alerts",
            lambda: performance_insights.detect_slumps(events, cadence, wow)["alerts"],
            fallback=[],
        )

        windows = {str(w): _window_metrics(w) for w in _WINDOWS}
        result = {
            "computed_at": int(time.time()),
            "windows": windows,
            # Account-wide daily traffic for the impressions/views trend chart,
            # plus how current the underlying metrics are (freshness banner).
            "account_timeseries": _safe(
                "account_timeseries", account_trend, fallback={"organic": [], "promoted": [], "dropped_outliers": 0}
            ),
            "metrics_through": metrics_through,
            "ads_through": ads_through,
            "metrics_stale_days": _stale_days(metrics_through),
            "ads_stale_days": _stale_days(ads_through),
            # Ad-sync health + campaign state, chart-annotation events, and
            # slump alerts (attributed against those events).
            "ad_health": _safe("ad_health", _ad_health_block, ads_through, fallback={"has_data": False}),
            "events": events,
            "alerts": alerts,
            "finances_gap": _safe("finances_gap", finances_db.net_proceeds_gap, fallback={"orders_missing": 0}),
            "days_to_sell": days_to_sell_distribution(),
            "best_time": best_time_to_list(),
            "score_dist": health.get("score_distribution", {}),
            "diagnosis_breakdown": health.get("diagnosis_breakdown", {}),
            "diagnoses": diagnoses,
            # Store Insights sections (window-independent). The per-window
            # slow-day profiles live under windows[*].slow_day; this 90d one
            # anchors the recommendations (and old cached payloads).
            "slow_day": slow,
            "wow": wow,
            # Same-weekday-vs-last-week + week-over-week order totals — the
            # short-horizon momentum the long-window charts smooth away.
            "sales_cadence": cadence,
            # Relist-exoneration figure for the slump guide (reindexed listings
            # vs how many ever sold).
            "relist_check": _safe("relist_check", performance_insights.relist_check, fallback={"has_data": False}),
            "aging": aging,
            "pricing_rollup": _safe(
                "pricing_rollup", performance_insights.pricing_rollup, stale_ids, fallback={"available": False}
            ),
            "sold_vs_market": _safe("sold_vs_market", performance_insights.sold_vs_market, 365),
            "action_effectiveness": _safe("action_effectiveness", action_effectiveness.action_effectiveness),
            # Mirror the 30-day window for old clients reading the top-level key;
            # the range-aware copies live under windows[*].ads.
            "ads": windows["30"]["ads"],
            "ad_listings": _safe(
                "ad_listings", performance_insights.ad_listing_roi, fallback={"has_data": False, "listings": []}
            ),
            "slow_day_recs": _safe(
                "slow_day_recs", performance_insights.slow_day_recommendations, slow, aging, diagnoses, fallback=[]
            ),
        }
    finally:
        _end_build_memo()
    _save_cache(result)
    return result


_rebuild_lock = threading.Lock()


def rebuild_dashboard_async(max_age_hours: float | None = None) -> bool:
    """Rebuild the cached dashboard on a background daemon thread.

    Single-flight: skipped when a rebuild is already running. When
    ``max_age_hours`` is given, also skipped while the cache is newer than
    that. Returns True if a rebuild actually started.

    This is the only auto-refresh mechanism the app has (there's no scheduler):
    order syncs trigger it on new sales, and the cached-dashboard read triggers
    it once the payload is older than a day.
    """
    if max_age_hours is not None:
        cached = load_cached_dashboard()
        computed_at = (cached or {}).get("computed_at")
        if computed_at and (time.time() - computed_at) / 3600 < max_age_hours:
            return False
    if not _rebuild_lock.acquire(blocking=False):
        return False

    def _run() -> None:
        try:
            build_performance_dashboard()
            logger.info("Background dashboard rebuild complete")
        except Exception as e:
            logger.warning("Background dashboard rebuild failed: %s", e)
        finally:
            _rebuild_lock.release()

    threading.Thread(target=_run, daemon=True, name="dashboard-rebuild").start()
    return True


async def daily_rebuild_loop(check_interval_hours: float = 1.0) -> None:
    """Guarantee the dashboard is recomputed at least once a day.

    The app has no scheduler; order/inventory syncs keep the dashboard fresh
    when the user is active, but an idle account would otherwise let it go
    stale forever. This ticks every ``check_interval_hours`` and asks for a
    rebuild only when the cache is older than 24h — a cheap timestamp check
    that no-ops while recent syncs have already refreshed it, and a daemon
    rebuild otherwise (including a warm-up build when no cache exists yet).
    Started/cancelled by the FastAPI lifespan hook.
    """
    # Let boot work (DB init, identifier load) settle before the first tick.
    await asyncio.sleep(60)
    while True:
        try:
            rebuild_dashboard_async(max_age_hours=24)
        except Exception:
            logger.exception("Daily dashboard rebuild tick failed")
        await asyncio.sleep(check_interval_hours * 3600)


def _save_cache(result: dict) -> None:
    _CACHE_FILE.save(result)


def load_cached_dashboard() -> dict | None:
    return _CACHE_FILE.load()
