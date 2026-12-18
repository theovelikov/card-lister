"""The authoritative set of item IDs eBay reports as Active.

The inventory cache is built from ``GetSellerList``, which drops listings: a
50-page fetch takes ~12 minutes, ``TotalNumberOfPages`` is recomputed by eBay on
every page, and a page that comes back without an ``ItemArray`` is indistinguishable
from an empty one. A single 2026-08-12 sync parsed 8797 listings against eBay's
own ``TotalNumberOfEntries`` of 9932.

That shortfall is not cosmetic. Everything downstream treats "not in the cache"
as "not on eBay" — the repair audit calls those rows *orphans* and offers to
repoint them onto lookalike listings, which would abandon a live listing and
oversell the target.

``GetMyeBaySelling``/``ActiveList`` answers the one question the cache cannot:
which listings are actually active. It is a different API surface (so it doesn't
share GetSellerList's failure mode), has no ``EndTime`` window (so it can't
include ended-with-future-end-time listings), reads ``TotalNumberOfPages`` once
from page 1, and costs ~50 calls instead of 9932. It is already fetched daily by
the metrics sync — this module persists it so every consumer can use it.

The ID set is deliberately stored apart from the inventory cache: it must stay
readable when the cache is the thing under suspicion.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

from app.config import settings
from app.services.cache_store import JsonCacheFile

logger = logging.getLogger(__name__)

# Refreshed once per full sync (~daily). A day and change of slack keeps a
# skipped sync from invalidating the set, while still expiring it long before it
# could vouch for listings that ended in the meantime.
DEFAULT_MAX_AGE_HOURS = 26.0


def _active_ids_file() -> JsonCacheFile:
    env = "sandbox" if settings.ebay_use_sandbox else "production"
    return JsonCacheFile(f"ebay_active_listing_ids_{env}.json")


async def refresh_active_ids() -> set[str]:
    """Fetch every active listing ID from eBay and persist it.

    Raises whatever the Trading call raises — callers decide whether a failure
    is fatal. A partial answer is never written: a truncated set would read as
    "these listings are gone".
    """
    from app.services.ebay_trading_read import fetch_watch_counts

    counts = await fetch_watch_counts()
    item_ids = sorted(counts)
    now = time.time()
    _active_ids_file().save(
        {
            "fetched_at": now,
            "fetched_at_iso": datetime.fromtimestamp(now, tz=UTC).isoformat(),
            "count": len(item_ids),
            "environment": "sandbox" if settings.ebay_use_sandbox else "production",
            "item_ids": item_ids,
        }
    )
    logger.info("Active-listing oracle refreshed: %d active listing(s)", len(item_ids))
    return set(item_ids)


def load_active_ids(max_age_hours: float = DEFAULT_MAX_AGE_HOURS) -> set[str] | None:
    """The persisted active-ID set, or ``None`` when we don't know.

    ``None`` is not "no listings are active" — it means the oracle is missing or
    stale and the caller must not draw conclusions from absence. Every consumer
    is expected to fail closed on it.
    """
    data = _active_ids_file().load()
    if not isinstance(data, dict):
        return None
    item_ids = data.get("item_ids")
    if not isinstance(item_ids, list) or not item_ids:
        return None
    age_hours = (time.time() - float(data.get("fetched_at") or 0)) / 3600
    if age_hours > max_age_hours:
        logger.warning(
            "Active-listing oracle is %.1fh old (max %.1fh) — treating as unknown",
            age_hours,
            max_age_hours,
        )
        return None
    return {str(iid) for iid in item_ids}
