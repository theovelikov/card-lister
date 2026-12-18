"""Slump detection — structured alerts when the store's funnel breaks.

Methodology follows how the seller actually reads swings (see
``sales_cadence``): same-weekday-vs-last-week days and full-week WoW totals,
never smoothed long-window aggregates. A third, baseline check catches a slump
that has already settled — after a few weeks, this-week-vs-last compares flat
even though the store is running far below its pre-drop level (exactly the
June 2026 collapse: rate cut → traffic halved → three weeks later WoW looked
"stable").

Each alert carries attribution: events from the events feed that landed just
before the drop started, so the banner can say "views −46% since Jun 10 —
ad rate cut to 3% on Jun 9" instead of just "views down".
"""

from __future__ import annotations

import logging
import statistics
from datetime import date, timedelta

from app.db import metrics_db
from app.services.metrics_sync import ACCOUNT_ITEM_ID

logger = logging.getLogger(__name__)

SLUMP_DROP_PCT = 30.0
SLUMP_MIN_DAYS = 5  # sustained same-weekday days required (of last 7)
BASELINE_TRAILING_DAYS = 7
BASELINE_PRIOR_DAYS = 28
ATTRIBUTION_BEFORE_DAYS = 7
ATTRIBUTION_AFTER_DAYS = 2

# When one metric trips more than one detector, keep the most specific story.
_METHOD_PRIORITY = ("same_weekday", "wow", "baseline")

_METRIC_LABELS = {
    "views": "Views",
    "impressions": "Impressions",
    "ctr": "CTR",
    "orders": "Orders",
    "sales": "Sales",
    "revenue": "Revenue",
}


def _pct(cur: float, prev: float) -> float | None:
    if not prev:
        return None
    return round((cur - prev) / prev * 100, 1)


def _attribute(alert: dict, events: list[dict]) -> None:
    """Attach events landing in [started − 7d, started + 2d] as likely causes."""
    try:
        started = date.fromisoformat(alert["started"])
    except (ValueError, TypeError):
        alert["likely_causes"] = []
        alert["suggested_action"] = None
        return
    lo = started - timedelta(days=ATTRIBUTION_BEFORE_DAYS)
    hi = started + timedelta(days=ATTRIBUTION_AFTER_DAYS)
    causes = []
    for e in events:
        try:
            d = date.fromisoformat(e["date"])
        except (ValueError, TypeError):
            continue
        in_window = lo <= d <= hi
        # An ongoing gap that began before the drop is still a live suspect.
        spans_start = e.get("end_date") is None and e["type"].endswith("_gap") and d <= started
        if not (in_window or spans_start):
            continue
        causes.append({"event_id": e["id"], "label": e["label"], "confidence": _cause_confidence(e), "type": e["type"]})
    causes.sort(key=lambda c: c["confidence"])  # "likely" before "possible"
    alert["likely_causes"] = causes

    suggested = None
    for c in causes:
        if c["type"] == "ad_rate_change" and c["confidence"] == "likely":
            suggested = (
                "Check the Promoted Listings ad rate in Seller Hub — a rate cut throttles promoted traffic within days."
            )
            break
        if c["type"] == "ad_sync_gap":
            suggested = "Run an ad-metrics sync to restore visibility into promoted traffic."
    alert["suggested_action"] = suggested
    for c in causes:
        c.pop("type", None)


def _cause_confidence(event: dict) -> str:
    """How plausibly this event explains a traffic DROP.

    A rate change only earns "likely" when it was a cut — a raise moving with
    a decline is coincident context, not a cause (June 2026: the rate went
    2%→3% while both organic and promoted traffic slid; blaming the raise
    would have pointed the operator at exactly the wrong lever).
    """
    if event["type"] == "ad_rate_change":
        detail = event.get("detail") or {}
        from_rate = detail.get("from_rate", detail.get("median_before"))
        to_rate = detail.get("to_rate", detail.get("median_after"))
        if from_rate is not None and to_rate is not None and to_rate < from_rate:
            return "likely"
        return "possible"
    if event["type"] in ("campaign_status", "ad_sync_gap"):
        return "likely"
    return "possible"


def _account_series(days: int) -> list[dict]:
    latest = metrics_db.latest_metric_date()
    if not latest:
        return []
    since = (date.fromisoformat(latest) - timedelta(days=days)).isoformat()
    return metrics_db.get_metrics_for_item(ACCOUNT_ITEM_ID, since=since)


def _metric_value(row: dict, metric: str) -> float | None:
    if metric == "impressions":
        return row.get("impressions_total")
    if metric == "sales":
        return row.get("quantity_sold")
    return row.get(metric)


def _same_weekday_alerts(rows_by_date: dict[str, dict]) -> list[dict]:
    """≥ SLUMP_MIN_DAYS of the last 7 data days down ≥30% vs same weekday."""
    if not rows_by_date:
        return []
    days = sorted(rows_by_date)
    recent = days[-7:]
    alerts = []
    for metric in ("views", "impressions"):
        drops = []
        for d in recent:
            prev_day = (date.fromisoformat(d) - timedelta(days=7)).isoformat()
            cur = _metric_value(rows_by_date[d], metric)
            prev = _metric_value(rows_by_date.get(prev_day, {}), metric)
            if cur is None or not prev:
                continue
            delta = _pct(cur, prev)
            if delta is not None and delta <= -SLUMP_DROP_PCT:
                drops.append((d, delta))
        if len(drops) >= SLUMP_MIN_DAYS:
            started = drops[0][0]
            avg_drop = round(sum(x[1] for x in drops) / len(drops), 1)
            alerts.append(
                {
                    "id": f"{metric}_same_weekday",
                    "metric": metric,
                    "change_pct": avg_drop,
                    "started": started,
                    "methodology": "same_weekday",
                    "sustained_days": len(drops),
                    "severity": "critical",
                    "summary": (
                        f"{_METRIC_LABELS[metric]} down {abs(avg_drop):g}% vs the same weekday last week, "
                        f"sustained {len(drops)} of the last 7 days (since {started})."
                    ),
                }
            )
    return alerts


def _wow_alerts(cadence: dict | None, wow: dict | None) -> list[dict]:
    """Last full week ≤ −30% vs prior (orders from cadence, traffic from wow)."""
    alerts = []
    full_weeks = [w for w in (cadence or {}).get("weekly", []) if not w.get("partial")]
    if full_weeks:
        last = full_weeks[-1]
        delta = last.get("delta_pct")
        if delta is not None and delta <= -SLUMP_DROP_PCT:
            # Two consecutive sinking weeks is a trend, not a blip.
            prior_delta = full_weeks[-2].get("delta_pct") if len(full_weeks) > 1 else None
            severity = "critical" if prior_delta is not None and prior_delta <= -SLUMP_DROP_PCT else "warning"
            alerts.append(
                {
                    "id": "orders_wow",
                    "metric": "orders",
                    "change_pct": delta,
                    "started": last.get("week_start"),
                    "methodology": "wow",
                    "sustained_days": last.get("days", 7),
                    "severity": severity,
                    "summary": (
                        f"Orders down {abs(delta):g}% week-over-week "
                        f"({last.get('prev_orders')} → {last.get('orders')} in week {last.get('week')})."
                    ),
                }
            )
    deltas = (wow or {}).get("delta_pct") or {}
    for metric in ("views", "impressions", "ctr", "revenue"):
        delta = deltas.get(metric)
        if delta is not None and delta <= -SLUMP_DROP_PCT:
            alerts.append(
                {
                    "id": f"{metric}_wow",
                    "metric": metric,
                    "change_pct": delta,
                    "started": None,  # wow_deltas doesn't expose window edges; summary carries the story
                    "methodology": "wow",
                    "sustained_days": 7,
                    "severity": "warning",
                    "summary": f"{_METRIC_LABELS[metric]} down {abs(delta):g}% vs the previous 7 days.",
                }
            )
    return alerts


def _baseline_alerts(rows_by_date: dict[str, dict]) -> list[dict]:
    """Trailing 7-day mean ≤ −30% vs the median of the prior 28 days.

    The only detector that still fires weeks after a collapse settles.
    """
    days = sorted(rows_by_date)
    if len(days) < BASELINE_TRAILING_DAYS + BASELINE_PRIOR_DAYS:
        return []
    trailing = days[-BASELINE_TRAILING_DAYS:]
    prior = days[-(BASELINE_TRAILING_DAYS + BASELINE_PRIOR_DAYS) : -BASELINE_TRAILING_DAYS]
    alerts = []
    for metric in ("views", "impressions", "sales"):
        t_vals = [v for d in trailing if (v := _metric_value(rows_by_date[d], metric)) is not None]
        p_vals = [v for d in prior if (v := _metric_value(rows_by_date[d], metric)) is not None]
        if len(t_vals) < 4 or len(p_vals) < 14:
            continue
        t_mean = sum(t_vals) / len(t_vals)
        p_med = statistics.median(p_vals)
        delta = _pct(t_mean, p_med)
        if delta is None or delta > -SLUMP_DROP_PCT:
            continue
        # Walk back to where the series first fell below the old baseline and
        # stayed there — the honest "since" date for a settled slump.
        threshold = p_med * (1 - SLUMP_DROP_PCT / 100)
        started = trailing[0]
        for d in reversed(days[:-1]):
            v = _metric_value(rows_by_date[d], metric)
            if v is not None and v > threshold:
                break
            started = d
        alerts.append(
            {
                "id": f"{metric}_baseline",
                "metric": metric,
                "change_pct": delta,
                "started": started,
                "methodology": "baseline",
                "sustained_days": BASELINE_TRAILING_DAYS,
                "severity": "warning",
                "summary": (
                    f"{_METRIC_LABELS[metric]} still running {abs(delta):g}% below the pre-slump "
                    f"baseline (7-day average {t_mean:,.0f}/day vs {p_med:,.0f}/day median of the "
                    f"4 weeks before; below since {started})."
                ),
            }
        )
    return alerts


def detect_slumps(
    events: list[dict] | None = None,
    cadence: dict | None = None,
    wow: dict | None = None,
) -> dict:
    """Run all three detectors and return attributed, deduped alerts."""
    rows = _account_series(BASELINE_TRAILING_DAYS + BASELINE_PRIOR_DAYS + 14)
    rows_by_date = {r["date"]: r for r in rows}

    candidates = _same_weekday_alerts(rows_by_date)
    candidates += _wow_alerts(cadence, wow)
    candidates += _baseline_alerts(rows_by_date)

    # One alert per metric; the fresher/more specific method wins.
    best: dict[str, dict] = {}
    for a in candidates:
        prev = best.get(a["metric"])
        if prev is None or _METHOD_PRIORITY.index(a["methodology"]) < _METHOD_PRIORITY.index(prev["methodology"]):
            best[a["metric"]] = a
    alerts = sorted(best.values(), key=lambda a: a["change_pct"])

    for a in alerts:
        _attribute(a, events or [])

    checked_through = max(rows_by_date) if rows_by_date else None
    return {"alerts": alerts, "has_data": bool(rows_by_date), "checked_through": checked_through}
