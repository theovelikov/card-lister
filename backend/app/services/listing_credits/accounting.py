"""Deriving and forecasting the renewal credits a cycle spends.

eBay never tells us a renewal happened — there is no event, no webhook, and the
fee only surfaces on the monthly invoice. But a GTC listing's renewals are a
strict monthly series off its next-renewal anchor, so a *single* snapshot of
the active set reconstructs both the renewals already spent this cycle and the
ones still to come.

That property matters more than it looks. Diffing ``end_time`` between two cache
syncs would need a baseline we don't have and would silently lose a renewal
whenever a sync is skipped; walking the series needs neither. And because
:func:`derive_renewals` and :func:`renewals_in_cycle` read the *same* anchor, a
stale snapshot biases both in the same direction and the error cancels — so the
projected total stays right even when the cache is a day old. The two must never
be computed from snapshots of different ages.

Everything here is pure; the I/O lives in ``status.py`` and the job modules.
"""

from __future__ import annotations

from datetime import datetime

from app.services.listing_credits.cycle import (
    add_months,
    local_date,
    months_between,
    parse_ebay_ts,
    renewal_anchor,
    utc_iso,
)


def renewal_boundaries_in(
    anchor: datetime,
    window_start: datetime,
    window_end: datetime,
    *,
    not_before: datetime | None = None,
) -> list[datetime]:
    """Every renewal instant for one listing inside ``[window_start, window_end)``.

    Walks the monthly series both backwards and forwards from ``anchor`` (the next
    renewal), so one call covers renewals already spent *and* renewals still due.
    ``not_before`` clips the backward walk at the listing's start time. The clip is
    **strict**: the start instant is the original publish, which is already counted
    as a ``publish`` credit — counting it again here would charge every new listing
    twice.

    Every boundary is ``add_months(anchor, k)`` off the one anchor rather than an
    accumulated step, so a short month can't drift the series off its renewal day.
    """
    if window_end <= window_start:
        return []

    # One step before the window's month, so the walk can't start past a boundary.
    step = months_between(anchor, window_start) - 1
    out: list[datetime] = []
    while True:
        boundary = add_months(anchor, step)
        if boundary >= window_end:
            return out
        if boundary >= window_start and (not_before is None or boundary > not_before):
            out.append(boundary)
        step += 1


def renewals_in_cycle(
    anchor: datetime | None,
    cycle_start: datetime,
    cycle_end: datetime,
    *,
    start_time: datetime | None = None,
) -> int:
    """How many credits one listing spends on renewals during a cycle.

    Effectively always 1, because both the renewal and the billing cycle run on
    calendar months. The exception is the DST week: a cycle boundary shifts by an
    hour, so a listing anchored inside that hour can fit two renewals in one cycle.
    """
    if anchor is None:
        return 0
    return len(renewal_boundaries_in(anchor, cycle_start, cycle_end, not_before=start_time))


def derive_renewals(
    items: list[dict],
    *,
    cycle: str,
    cycle_start: datetime,
    now: datetime,
) -> list[dict]:
    """Ledger events for every renewal that has already fired this cycle.

    Emits one event per listing per boundary in ``[cycle_start, now]``. The
    ``dedupe_key`` is ``renewal:{item_id}:{boundary}``, so re-deriving from a later
    snapshot writes nothing new — that is the whole idempotency story, and it needs
    no watermark table.

    Blind spot worth stating: a listing that renewed early in the cycle and then
    sold out or was ended is no longer in the active set, so its renewal is
    invisible here. The undercount is bounded by ended+sold volume for the cycle
    and is what the manual reconcile anchor exists to absorb.
    """
    events: list[dict] = []
    for item in items:
        item_id = item.get("item_id")
        if not item_id:
            continue
        anchor = renewal_anchor(item.get("start_time"), item.get("end_time"), now)
        if anchor is None:
            continue
        start = parse_ebay_ts(item.get("start_time"))
        for boundary in renewal_boundaries_in(anchor, cycle_start, now, not_before=start):
            events.append(
                {
                    "cycle": cycle,
                    "occurred_at": utc_iso(boundary),
                    "occurred_date_pt": local_date(boundary),
                    "kind": "renewal",
                    "item_id": item_id,
                    "sku": item.get("sku") or None,
                    "source": "derived",
                    "credits": 1,
                    "dedupe_key": f"renewal:{item_id}:{utc_iso(boundary)}",
                    "detail": None,
                }
            )
    return events


def forecast_renewals(
    items: list[dict],
    *,
    cycle_start: datetime,
    cycle_end: datetime,
    now: datetime,
    exclude_ids: set[str] | None = None,
) -> dict:
    """Whole-cycle renewal projection for the active set.

    Returns ``{total, remaining, by_date, double_renewers}``. ``total`` counts the
    entire cycle (including renewals already spent) because that is the figure the
    cap has to be compared against; ``remaining`` counts only what is still ahead
    and is what the guard can still act on. ``by_date`` is the burn-down forecast,
    keyed by Pacific date.
    """
    exclude = exclude_ids or set()
    total = 0
    remaining = 0
    double = 0
    by_date: dict[str, int] = {}

    for item in items:
        item_id = item.get("item_id")
        if not item_id or item_id in exclude:
            continue
        anchor = renewal_anchor(item.get("start_time"), item.get("end_time"), now)
        if anchor is None:
            continue
        start = parse_ebay_ts(item.get("start_time"))
        boundaries = renewal_boundaries_in(anchor, cycle_start, cycle_end, not_before=start)
        total += len(boundaries)
        if len(boundaries) > 1:
            double += 1
        for boundary in boundaries:
            if boundary > now:
                remaining += 1
                key = local_date(boundary)
                by_date[key] = by_date.get(key, 0) + 1

    return {"total": total, "remaining": remaining, "by_date": by_date, "double_renewers": double}


def relist_cost_in_cycle(when: datetime, cycle_end: datetime) -> int:
    """Credits a relist performed at ``when`` costs before the cycle rolls over.

    A relist always spends one credit immediately, and spends another for every
    monthly boundary it then crosses inside the same cycle. Under monthly renewal
    that second credit is essentially unreachable — a listing relisted inside a
    cycle renews in the *next* one — so this is 1 outside the DST-shifted hour.
    """
    if when >= cycle_end:
        return 1
    cost = 1
    step = 1
    while add_months(when, step) < cycle_end:
        cost += 1
        step += 1
    return cost


def renewal_aligned(item: dict, now: datetime, *, window_hours: int = 24) -> bool:
    """Whether relisting this listing right now is effectively free.

    At its renewal boundary the credit is being spent either way, so relisting
    there costs nothing extra and buys a fresh month plus the Best Match boost
    a new listing date earns. Relisting mid-cycle spends a credit *and* forfeits
    the days already paid for.
    """
    anchor = renewal_anchor(item.get("start_time"), item.get("end_time"), now)
    if anchor is None:
        return False
    return (anchor - now).total_seconds() <= window_hours * 3600
