"""Action effectiveness — do the levers (price drops, offers, re-indexes,
optimizes) actually sell cards?

Reads the ``listing_action_log`` (written every time the user acts on a flagged
listing) and attributes a "win" to an action when the same listing sells within
that action's attribution window. Compared against a baseline sell probability
so slow-but-inevitable sales don't credit the action.

Purely read-side: no new instrumentation. Marketing actions (``ad_boost``,
``markdown``) flow through automatically once they log to the same table.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from app.db.inventory_db import get_inventory_db

logger = logging.getLogger(__name__)

# How long after an action a sale still plausibly credits it. Offers expire
# after 2 days (eBay's offer validity), so their window is tight; visibility
# fixes take days to propagate through search.
ATTRIBUTION_WINDOW_DAYS = {
    "send_offer": 2,
    "drop_price": 7,
    "reindex": 14,
    "optimize": 14,
    "ad_boost": 7,
    "markdown": 2,
}

# A scheduled promo (markdown) logs its real end date in ``window_end``; a buyer
# who saw the sale price may still convert just after it lapses, so attribution
# runs to the promo end plus this grace.
SCHEDULED_GRACE_DAYS = 1

# Below this many determined attempts the win rate is noise — the UI shows
# "not enough data yet" instead of a percentage.
MIN_ATTEMPTS = 5

_BASELINE_DAYS = 90


def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _baseline_daily_rate() -> float:
    """P(a random active listing sells on a given day), from recent history."""
    from app.services.portfolio_analytics import _active_listing_count, _sold_line_items

    units = sum(li.get("quantity") or 0 for li in _sold_line_items(_BASELINE_DAYS))
    active = _active_listing_count()
    if not active:
        return 0.0
    return min(1.0, (units / _BASELINE_DAYS) / active)


def _price_change_depth(item_id: str, action_dt: datetime) -> float | None:
    """Discount depth (%) across a drop_price action, from the daily price
    snapshots straddling the action date. None when either side is missing."""
    action_date = action_dt.date().isoformat()
    with get_inventory_db() as conn:
        before = conn.execute(
            "SELECT price FROM listing_metrics_daily "
            "WHERE item_id = ? AND date <= ? AND price IS NOT NULL ORDER BY date DESC LIMIT 1",
            (item_id, action_date),
        ).fetchone()
        after = conn.execute(
            "SELECT price FROM listing_metrics_daily "
            "WHERE item_id = ? AND date > ? AND price IS NOT NULL ORDER BY date ASC LIMIT 1",
            (item_id, action_date),
        ).fetchone()
    if not before or not after or not before["price"]:
        return None
    depth = (before["price"] - after["price"]) / before["price"] * 100
    return depth if depth > 0 else None


def action_effectiveness() -> dict:
    """Per-action win rate vs baseline + revenue recovered.

    An *attempt* is a logged action whose attribution window has fully elapsed
    (outcome is determined) and which falls inside order-history coverage. A
    *win* is a non-cancelled sale of the same listing inside the window.
    """
    now = datetime.now(UTC)

    with get_inventory_db() as conn:
        log_rows = conn.execute(
            "SELECT item_id, action, created_at, window_end, detail FROM listing_action_log ORDER BY created_at"
        ).fetchall()
        sale_rows = conn.execute(
            "SELECT li.ebay_item_id, li.quantity, li.price, o.creation_date "
            "FROM order_line_items li JOIN orders o ON li.order_id = o.ebay_order_id "
            "WHERE o.status != 'CANCELLED'"
        ).fetchall()

    sales_by_item: dict[str, list[tuple[datetime, float]]] = {}
    earliest_order: datetime | None = None
    for r in sale_rows:
        dt = _parse_dt(r["creation_date"])
        if dt is None:
            continue
        if earliest_order is None or dt < earliest_order:
            earliest_order = dt
        # ``price`` is the eBay line total — use directly, don't re-multiply qty.
        revenue = r["price"] or 0.0
        sales_by_item.setdefault(r["ebay_item_id"], []).append((dt, revenue))

    daily_rate = _baseline_daily_rate()

    stats: dict[str, dict] = {}
    for row in log_rows:
        action = row["action"]
        window = ATTRIBUTION_WINDOW_DAYS.get(action)
        if window is None:
            continue
        ts = _parse_dt(row["created_at"])
        if ts is None:
            continue
        # Scheduled promos (markdowns) record their real end in window_end;
        # attribute to that end + grace instead of a fixed created_at+N that
        # would close before the discount is live. Others use the default.
        win_end = _parse_dt(row["window_end"])
        win_end = win_end + timedelta(days=SCHEDULED_GRACE_DAYS) if win_end else ts + timedelta(days=window)
        eff_days = max(1, (win_end - ts).days)
        # Outcome not determined yet, or before we have order coverage.
        if win_end > now:
            continue
        if earliest_order is None or ts < earliest_order:
            continue

        s = stats.setdefault(
            action,
            {
                "attempts": 0,
                "wins": 0,
                "revenue_recovered": 0.0,
                "days_to_sale": [],
                "discount_depths": [],
                "baseline_sum": 0.0,
                "eff_days_sum": 0,
            },
        )
        s["attempts"] += 1
        # Baseline accrues per row over that row's actual window length, so a
        # variable-length markdown isn't compared against a fixed-window baseline.
        s["baseline_sum"] += (1 - (1 - daily_rate) ** eff_days) if daily_rate else 0.0
        s["eff_days_sum"] += eff_days

        won = False
        for sold_at, revenue in sales_by_item.get(row["item_id"], []):
            if ts < sold_at <= win_end:
                if not won:
                    s["wins"] += 1
                    s["days_to_sale"].append((sold_at - ts).days)
                    won = True
                s["revenue_recovered"] += revenue

        if action == "drop_price":
            depth = _price_change_depth(row["item_id"], ts)
            if depth is not None:
                s["discount_depths"].append(depth)
        elif action == "markdown" and row["detail"] is not None:
            # eBay-side promo: the listing price doesn't move in our daily
            # snapshots, so credit the scheduled depth recorded at creation.
            s["discount_depths"].append(float(row["detail"]))

    actions = []
    for action, s in stats.items():
        attempts = s["attempts"]
        win_rate = s["wins"] / attempts if attempts else 0.0
        baseline = s["baseline_sum"] / attempts if attempts else 0.0
        window = round(s["eff_days_sum"] / attempts) if attempts else ATTRIBUTION_WINDOW_DAYS[action]
        days_sorted = sorted(s["days_to_sale"])
        depths = s["discount_depths"]
        actions.append(
            {
                "action": action,
                "attempts": attempts,
                "wins": s["wins"],
                "win_rate": round(win_rate, 4),
                "baseline": round(baseline, 4),
                "lift": round(win_rate - baseline, 4),
                "revenue_recovered": round(s["revenue_recovered"], 2),
                "median_days_to_sale": days_sorted[len(days_sorted) // 2] if days_sorted else None,
                "avg_discount_pct": round(sum(depths) / len(depths), 1) if depths else None,
                "window_days": window,
                "small_sample": attempts < MIN_ATTEMPTS,
            }
        )
    actions.sort(key=lambda a: a["attempts"], reverse=True)

    return {
        "actions": actions,
        "coverage_start": earliest_order.isoformat() if earliest_order else None,
        "baseline_daily_rate": round(daily_rate, 6),
        "has_data": bool(actions),
    }
