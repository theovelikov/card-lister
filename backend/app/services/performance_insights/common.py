"""Shared plumbing for store insights: seller timezone, localized sold items,
listing ages, and the cached price-audit target map."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.db.settings_db import get_setting

logger = logging.getLogger(__name__)

SELLER_TZ_KEY = "seller_timezone"
DEFAULT_SELLER_TZ = "America/New_York"

DOW_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

# Dead stock = old + nobody is even looking at it.
DEAD_STOCK_AGE_DAYS = 90
DEAD_STOCK_MAX_VIEWS_30D = 5
DEAD_STOCK_MAX_WATCHERS = 1


def seller_tz() -> ZoneInfo:
    """The seller's local timezone (persisted setting, US Eastern default)."""
    name = get_setting(SELLER_TZ_KEY) or DEFAULT_SELLER_TZ
    try:
        return ZoneInfo(name)
    except KeyError:
        logger.warning("Unknown seller timezone %r — falling back to %s", name, DEFAULT_SELLER_TZ)
        return ZoneInfo(DEFAULT_SELLER_TZ)


def _local_sold_items(days: int) -> list[tuple[datetime, int, float]]:
    """(local_datetime, qty, line_revenue) per sold line item in the window."""
    from app.services.portfolio_analytics import _parse_dt, _sold_line_items

    tz = seller_tz()
    out: list[tuple[datetime, int, float]] = []
    for li in _sold_line_items(days):
        dt = _parse_dt(li.get("creation_date"))
        if dt is None:
            continue
        qty = li.get("quantity") or 0
        # ``price`` is the eBay line total (unit × qty); use it as the line
        # revenue directly. ``qty`` stays as the unit count.
        out.append((dt.astimezone(tz), qty, li.get("price") or 0.0))
    return out


def _listing_age_days(start_time: str | None, now: datetime) -> int | None:
    if not start_time:
        return None
    try:
        started = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return max(0, (now - started).days)


def _audit_target_map() -> dict[str, dict]:
    """item_id -> {price_target, direction, difference} from the cached audit."""
    try:
        from app.services.price_audit import load_cached_audit

        audit = load_cached_audit()
    except Exception as e:  # audit is optional context
        logger.warning("Could not load price audit for insights: %s", e)
        return {}
    if not audit:
        return {}
    out = {}
    for it in audit.get("items", []):
        iid = it.get("item_id")
        if iid:
            out[iid] = {
                "price_target": it.get("target_price"),
                "direction": it.get("direction"),
                "difference": it.get("difference"),
            }
    return out
