"""Billing-cycle and GTC-renewal date math.

Two clocks have to be reconciled here and they do not line up:

* eBay's **free-listing allotment** resets on a monthly billing cycle. We model it
  as a calendar month in ``America/Los_Angeles`` (with a configurable start day,
  because a store's billing anniversary is not necessarily the 1st).
* A **GTC listing** renews on the same calendar day each month, spending one
  listing credit each time. eBay's docs say "every 30 days" and that is wrong:
  ``ListingDetails/EndTime`` lands on the start day-of-month for 12,826 of our
  12,828 active listings (the two exceptions are DST shifting the hour, not the
  day). A 30-day model over-counts a 31-day month and under-counts February.

Because both clocks are monthly, a listing costs exactly one credit per cycle —
the *only* exception is the DST week, where a cycle boundary moves an hour and a
listing anchored inside that hour can renew twice in one cycle.

Every function here is pure. All comparisons happen in UTC; Pacific is used only
to place cycle boundaries and to bucket events onto local calendar days, so a
DST transition can't silently shift a boundary by an hour.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")


def add_months(dt: datetime, months: int) -> datetime:
    """Shift a timestamp by whole calendar months — the GTC renewal step.

    Clamps to the last day of a short target month (Jan 31 + 1 month = Feb 28), so
    always index off a single anchor with :func:`add_months(anchor, k)` rather than
    stepping repeatedly: clamping is not reversible, and accumulating it would walk
    a listing's series off its real renewal day.
    """
    total = dt.month - 1 + months
    year = dt.year + total // 12
    month = total % 12 + 1
    day = min(dt.day, _days_in_month(year, month))
    return dt.replace(year=year, month=month, day=day)


def months_between(earlier: datetime, later: datetime) -> int:
    """Whole calendar months from one timestamp's month to another's (may be negative)."""
    return (later.year - earlier.year) * 12 + (later.month - earlier.month)


def _days_in_month(year: int, month: int) -> int:
    return monthrange(year, month)[1]


def parse_ebay_ts(value: str | None) -> datetime | None:
    """Parse an eBay ``2026-08-27T00:39:43.000Z`` timestamp to an aware UTC datetime.

    Returns ``None`` for missing or unparseable input so callers can fall back
    rather than crash a whole sync on one malformed row.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def format_ebay_ts(dt: datetime) -> str:
    """Render an aware datetime in the ``...T...Z`` form eBay and the cache use."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def utc_iso(dt: datetime) -> str:
    """Canonical timestamp for ledger rows: UTC, ``+00:00``, microsecond precision.

    Ledger queries compare ``occurred_at`` as a *string* (SQLite has no datetime
    type), so every writer must agree on one representation. Mixing this with
    :func:`format_ebay_ts` would sort wrongly at the same instant — ``'Z'`` orders
    after ``'+00:00'`` — which would silently misfile events either side of a
    reconcile anchor.
    """
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


def cycle_of(dt: datetime, *, start_day: int = 1) -> str:
    """The billing cycle label (``'YYYY-MM'``) that ``dt`` falls in.

    With the default ``start_day=1`` this is simply the Pacific calendar month —
    note that ``2026-10-01T05:00:00Z`` is September 30th in Pacific and so belongs
    to ``2026-09``. A ``start_day`` above 1 shifts the boundary: with
    ``start_day=16``, October 10th belongs to cycle ``2026-09``.
    """
    local = dt.astimezone(PACIFIC)
    year, month = local.year, local.month
    if local.day < start_day:
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return f"{year:04d}-{month:02d}"


def cycle_bounds(cycle: str, *, start_day: int = 1) -> tuple[datetime, datetime]:
    """Half-open UTC bounds ``[start, end)`` of a cycle label.

    Built by constructing the boundary as a Pacific-aware datetime and converting,
    so the UTC offset follows DST (07:00Z in summer, 08:00Z in winter) instead of
    being hardcoded to either.
    """
    year, month = (int(part) for part in cycle.split("-"))
    start = datetime(year, month, start_day, tzinfo=PACIFIC)
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    end = datetime(next_year, next_month, start_day, tzinfo=PACIFIC)
    return start.astimezone(UTC), end.astimezone(UTC)


def cycle_days(cycle: str, *, start_day: int = 1) -> int:
    """Length of a cycle in days — 28 to 31, and the reason October overspends."""
    start, end = cycle_bounds(cycle, start_day=start_day)
    return round((end - start).total_seconds() / 86400)


def local_date(dt: datetime) -> str:
    """``'YYYY-MM-DD'`` in Pacific — the axis the burn-down chart is drawn on."""
    return dt.astimezone(PACIFIC).strftime("%Y-%m-%d")


def renewal_anchor(start_time: str | None, end_time: str | None, now: datetime) -> datetime | None:
    """A listing's next renewal instant — the moment it next spends a credit.

    Prefers eBay's ``EndTime`` (authoritative: it *is* the next scheduled end) and
    falls back to projecting forward from ``StartTime`` in whole-month steps, so
    the accounting works on caches written before ``end_time`` was captured.

    The two paths must agree on the step. They used to not — the fallback walked in
    30 days while eBay renews monthly — which put a listing's derived renewal a few
    days off its real one, and since a ledger row is keyed by its renewal instant,
    re-deriving after ``end_time`` arrived wrote a *second* row instead of matching
    the first. That double-charged 990 listings in one cycle.

    Returns ``None`` when neither timestamp is usable.
    """
    end = parse_ebay_ts(end_time)
    if end is not None and end > now:
        return end

    start = parse_ebay_ts(start_time)
    if start is None:
        return None
    if start > now:
        return add_months(start, 1)
    # Step forward to the first boundary strictly after now. The month-delta gets
    # within one step; the loop settles the day-of-month and clamping edges.
    step = max(1, months_between(start, now))
    while add_months(start, step) <= now:
        step += 1
    return add_months(start, step)
