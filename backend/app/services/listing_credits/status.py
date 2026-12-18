"""The composed budget picture: what a cycle has spent and what it will spend.

The headline number is not month-to-date usage — it's the *projection*. Because
every active listing renews exactly once a cycle, the active listing count *is*
the monthly credit burn, and a cycle's fate is decided the day it starts rather
than the day the counter hits the cap. Waiting for usage to reach the cap means
discovering the problem when nothing can be done about it.

Forecasting early and *acting* early are different things, though. ``fee_line_date``
splits them: it is the day the free allotment runs out, and every renewal before it
is free whatever the projection says. The guard shreds nothing until then.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

from app.db import credits_db
from app.services.listing_credits.accounting import forecast_renewals
from app.services.listing_credits.cycle import (
    cycle_bounds,
    cycle_days,
    cycle_of,
    local_date,
)
from app.services.listing_credits.settings import CreditSettings, load_settings

logger = logging.getLogger(__name__)

#: What eBay charges per listing once the free allotment is gone.
OVERAGE_FEE = 0.25


def _active_items() -> tuple[list[dict], float | None]:
    """Live listings from the inventory cache, plus the snapshot's age in hours.

    Returns ``(items, age_hours)``; ``age_hours`` is ``None`` when the cache has
    never been written, which callers must treat as "unknown", never as "fresh".
    """
    from app.services.ebay_inventory_cache import load_cache
    from app.services.ebay_inventory_cache.fetch import _is_active_entry

    cached = load_cache()
    if not cached:
        return [], None
    items = [it for it in cached.get("items", []) if _is_active_entry(it)]
    # Variation listings expand to one entry per variation, but eBay charges per
    # Item — so dedupe before any counting.
    seen: set[str] = set()
    unique = []
    for it in items:
        iid = it.get("item_id")
        if iid and iid not in seen:
            seen.add(iid)
            unique.append(it)

    fetched_at = (cached.get("metadata") or {}).get("fetched_at")
    age_hours = None
    if fetched_at:
        age_hours = max(0.0, (datetime.now(UTC).timestamp() - float(fetched_at)) / 3600)
    return unique, age_hours


def sustainable_active_max(cap: int, reserve: int) -> int:
    """The largest active set that never breaches on renewals alone.

    Renewals are monthly and so is the billing cycle, so an active listing costs
    exactly one credit per cycle whatever the month's length. This used to scale by
    ``cycle_days / 30`` on the belief that GTC renews every 30 days; that shrank the
    October ceiling by ~360 listings for nothing.
    """
    return cap - reserve


def credit_status(cycle: str | None = None, *, settings: CreditSettings | None = None) -> dict:
    """Everything the UI and the jobs need to reason about one cycle's budget."""
    cfg = settings or load_settings()
    now = datetime.now(UTC)
    cycle = cycle or cycle_of(now, start_day=cfg.cycle_start_day)
    cycle_start, cycle_end = cycle_bounds(cycle, start_day=cfg.cycle_start_day)
    days = cycle_days(cycle, start_day=cfg.cycle_start_day)

    anchor = credits_db.latest_reconcile_anchor(cycle)
    if anchor:
        # The anchor replaces history rather than adding to it: everything at or
        # before its timestamp is already inside eBay's own count. This also makes
        # a *backdated* late event (a renewal detected now whose boundary was
        # hours ago, already billed) drop out automatically.
        recorded_after = credits_db.credits_in_cycle(cycle, after=anchor["as_of"])
        used = anchor["reported"] + recorded_after
    else:
        used = credits_db.credits_in_cycle(cycle)

    items, snapshot_age = _active_items()
    held = {r["item_id"] for r in credits_db.pending_relists(status="pending", limit=100_000)}
    forecast = forecast_renewals(items, cycle_start=cycle_start, cycle_end=cycle_end, now=now, exclude_ids=held)

    # Project the whole cycle from the current snapshot rather than adding
    # "remaining" to "used" — derive_renewals and forecast_renewals read the same
    # anchors, so a stale snapshot biases both identically and the error cancels.
    elapsed_days = max(1, (now - cycle_start).days)
    days_remaining = max(0, (cycle_end - now).days)
    refresher_spent = credits_db.credits_for_source(cycle, "refresher")
    projected_refresher = min(
        cfg.refresher_credit_budget,
        round(refresher_spent / elapsed_days * days) if elapsed_days else refresher_spent,
    )
    projected_total = used + forecast["remaining"] + max(0, projected_refresher - refresher_spent)

    hard_ceiling = cfg.cap + cfg.overage_allowance - cfg.hard_margin
    active = len(items)
    ceiling = sustainable_active_max(cfg.cap, cfg.reserve)

    # Where the cycle stops being free. The guard gates every end on this date,
    # so it is derived here rather than in the job — the UI shows the same number.
    burn_down = _burn_down(cycle, forecast["by_date"], now, anchor)
    today = local_date(now)
    fee_line_date = _fee_line(burn_down, cfg.cap - cfg.reserve)
    # The listings the guard can still shed once the fee line is reached. When
    # this is smaller than the overage, waiting genuinely costs money and the
    # catalogue has to shrink instead.
    renewals_after_fee_line = (
        sum(n for d, n in forecast["by_date"].items() if d >= fee_line_date) if fee_line_date else 0
    )
    guard_shed_from = (
        (date.fromisoformat(fee_line_date) - timedelta(days=cfg.guard_fee_line_lead_days)).isoformat()
        if fee_line_date
        else None
    )

    return {
        "cycle": cycle,
        "cycle_start": cycle_start.isoformat(),
        "cycle_end": cycle_end.isoformat(),
        "cycle_days": days,
        "day_of_cycle": elapsed_days,
        "days_remaining": days_remaining,
        "cap": cfg.cap,
        "reserve": cfg.reserve,
        "hard_margin": cfg.hard_margin,
        "overage_allowance": cfg.overage_allowance,
        "hard_ceiling": hard_ceiling,
        "used": used,
        "recorded_by_kind": credits_db.credits_by_kind(cycle, after=anchor["as_of"] if anchor else None),
        "reconcile_anchor": anchor,
        "active_listings": active,
        "projected_renewals_total": forecast["total"],
        "projected_renewals_remaining": forecast["remaining"],
        "double_renewers": forecast["double_renewers"],
        "refresher_spent": refresher_spent,
        "refresher_budget": cfg.refresher_credit_budget,
        "projected_total": projected_total,
        "headroom": hard_ceiling - projected_total,
        "headroom_after_reserve": hard_ceiling - cfg.reserve - projected_total,
        "over_by": max(0, projected_total - cfg.cap),
        "projected_overage_cost": round(max(0, projected_total - cfg.cap) * OVERAGE_FEE, 2),
        "sustainable_active_max": ceiling,
        "excess_active": active - ceiling,
        "burn_down": burn_down,
        "fee_line_date": fee_line_date,
        "fee_line_days_away": _days_between(today, fee_line_date) if fee_line_date else None,
        "renewals_after_fee_line": renewals_after_fee_line,
        "guard_shed_from": guard_shed_from,
        "pending_relist": credits_db.pending_relist_counts(),
        "pending_relist_sources": credits_db.pending_relist_sources(),
        "snapshot_age_hours": round(snapshot_age, 2) if snapshot_age is not None else None,
    }


def _fee_line(burn_down: list[dict], threshold: int) -> str | None:
    """The Pacific date on which the free allotment runs out, or ``None``.

    Every renewal before this date is free; every one on or after it costs
    ``OVERAGE_FEE``. This is the only date the guard has any business acting on —
    ending a listing that renews while credits are still free saves a credit the
    cycle was never going to be charged for, and forfeits the visibility anyway.
    """
    for point in burn_down:
        if point["cumulative"] > threshold:
            return point["date"]
    return None


def _days_between(start: str, end: str) -> int:
    """Whole days from one ``YYYY-MM-DD`` to another; negative when ``end`` is past."""
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def _credits_per_day(rows: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in rows:
        out[row["date"]] = out.get(row["date"], 0) + row["credits"]
    return out


def _burn_down(cycle: str, forecast_by_date: dict[str, int], now: datetime, anchor: dict | None = None) -> list[dict]:
    """Per-day actual-then-forecast series, split at today.

    With a reconcile anchor, eBay's count replaces the ledger up to the anchor day
    (the running total is held under it before, and starts from it on that day) and
    only later spends add on top, so the series ends at the same ``used`` the
    status reports and the fee line falls where eBay will actually start billing.
    """
    today = local_date(now)
    actual = _credits_per_day(credits_db.credits_by_day(cycle))
    after = _credits_per_day(credits_db.credits_by_day(cycle, after=anchor["as_of"])) if anchor else {}
    anchor_day = local_date(datetime.fromisoformat(anchor["as_of"])) if anchor else None

    out: list[dict] = []
    before_running = 0
    after_running = 0
    for day in sorted(set(actual) | set(forecast_by_date)):
        spent = actual.get(day, 0) if day <= today else 0
        projected = forecast_by_date.get(day, 0) if day >= today else 0
        spent_after = after.get(day, 0) if day <= today else 0
        before_running += spent - spent_after
        after_running += spent_after + projected
        if anchor is None:
            cumulative = before_running + after_running
        elif day >= anchor_day:
            cumulative = anchor["reported"] + after_running
        else:
            cumulative = min(before_running, anchor["reported"]) + after_running
        out.append(
            {
                "date": day,
                "actual": spent if day <= today else None,
                "forecast": projected if day >= today else None,
                "cumulative": cumulative,
            }
        )
    return out


def forecast_cycles(months: int = 3, *, settings: CreditSettings | None = None) -> list[dict]:
    """Renewal projection for the next N cycles from the current active set.

    This is the endpoint that earns its keep: it shows a 31-day month breaching
    the cap weeks before the counter does, which is the only point at which
    anything can still be done cheaply.
    """
    cfg = settings or load_settings()
    now = datetime.now(UTC)
    items, _ = _active_items()
    held = {r["item_id"] for r in credits_db.pending_relists(status="pending", limit=100_000)}

    out: list[dict] = []
    cycle = cycle_of(now, start_day=cfg.cycle_start_day)
    for _ in range(max(1, months)):
        start, end = cycle_bounds(cycle, start_day=cfg.cycle_start_day)
        days = cycle_days(cycle, start_day=cfg.cycle_start_day)
        forecast = forecast_renewals(items, cycle_start=start, cycle_end=end, now=now, exclude_ids=held)
        renewals = forecast["total"]
        out.append(
            {
                "cycle": cycle,
                "cycle_days": days,
                "renewals": renewals,
                "double_renewers": forecast["double_renewers"],
                "cap": cfg.cap,
                "headroom": cfg.cap - renewals,
                "over_by": max(0, renewals - cfg.cap),
                "overage_cost": round(max(0, renewals - cfg.cap) * OVERAGE_FEE, 2),
                "sustainable_active_max": sustainable_active_max(cfg.cap, cfg.reserve),
            }
        )
        year, month = (int(p) for p in cycle.split("-"))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        cycle = f"{year:04d}-{month:02d}"
    return out


def sync_renewal_schedule() -> int:
    """Refresh ``listing_renewal`` from the inventory cache. Returns rows written.

    Cheap enough to run after any full sync; the guard job then queries an index
    instead of rescanning a 13 MB JSON file on every tick.
    """
    from app.services.listing_credits.cycle import format_ebay_ts, renewal_anchor

    now = datetime.now(UTC)
    items, _ = _active_items()
    rows = []
    for it in items:
        anchor = renewal_anchor(it.get("start_time"), it.get("end_time"), now)
        if anchor is None:
            continue
        rows.append(
            {
                "item_id": it["item_id"],
                "start_time": it.get("start_time"),
                "end_time": format_ebay_ts(anchor),
                "quantity_sold": it.get("quantity_sold") or 0,
                "price": it.get("price"),
                "title": it.get("title"),
                "source": "cache",
            }
        )
    credits_db.upsert_renewals(rows)

    # Drop listings the cache no longer reports as live, so the guard can't plan
    # against a listing that already ended or sold out.
    live = {r["item_id"] for r in rows}
    stale = [r["item_id"] for r in credits_db.renewals_between("", "9999", limit=100_000) if r["item_id"] not in live]
    credits_db.drop_renewals(stale)
    return len(rows)


def reconcile_renewals(cycle: str | None = None, *, settings: CreditSettings | None = None) -> int:
    """Rewrite the derived renewal rows for this cycle. Returns rows written.

    Idempotent by construction — the dedupe key is the renewal instant, so running
    this after every sync costs nothing and a skipped sync loses nothing.

    The derivation is also *authoritative*: whatever it produces replaces the
    derived rows already on file for the listings it just looked at. Insert-only
    reconciliation left a wrong boundary standing next to the corrected one, so
    every listing whose anchor moved got charged twice for one renewal.
    """
    from app.services.listing_credits.accounting import derive_renewals

    cfg = settings or load_settings()
    now = datetime.now(UTC)
    cycle = cycle or cycle_of(now, start_day=cfg.cycle_start_day)
    cycle_start, _ = cycle_bounds(cycle, start_day=cfg.cycle_start_day)
    items, snapshot_age = _active_items()
    if not items:
        return 0
    events = derive_renewals(items, cycle=cycle, cycle_start=cycle_start, now=now)
    written = credits_db.record_credits(events)

    # Prune against the listings we actually derived from, not the whole cycle:
    # a listing that has since ended is missing from the snapshot, and its real
    # renewal must survive.
    pruned = credits_db.prune_derived_renewals(
        cycle,
        {e["dedupe_key"] for e in events},
        [it["item_id"] for it in items if it.get("item_id")],
    )
    if written or pruned:
        logger.info(
            "Listing credits: %s — recorded %d derived renewals, pruned %d superseded (snapshot %sh old)",
            cycle,
            written,
            pruned,
            round(snapshot_age, 1) if snapshot_age is not None else "?",
        )
    return written
