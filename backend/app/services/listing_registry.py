"""Cross-channel listing registry: keeps the unified ``listings`` table in sync.

The ``listings`` table (in inventory.db) is the single index of "which physical
card is listed on which marketplace, at what status/price." It is the source of
truth the oversell guard reads when a card sells on one channel and has to come
down everywhere else.

Two marketplaces own their own per-platform detail tables today — eBay
(``inventory``) and TCGplayer (``tcgplayer_inventory``). For those, this module
can fully *reconcile* the projection from the authoritative table (self-healing
any drift from a missed write). Channels without a per-platform table (Shopify)
live ONLY in ``listings``, so a reconcile never touches them — it only reconciles
the platforms it has an authoritative source for.
"""

from __future__ import annotations

import logging

from app.db import inventory_db, tcgplayer_db

logger = logging.getLogger(__name__)

# Per-platform physical-card status -> unified listing status.
_STATUS_MAP = {
    "available": "listed",
    "pending_move": "pending",
    "sold": "sold",
    "shipped": "sold",
    "ended": "ended",
}

# Collapse priority when one storage_location has several rows on a platform
# (e.g. an 'ended' row on an old eBay listing plus an 'available' row on the
# relist): keep the most-live status.
_STATUS_PRIORITY = {"listed": 4, "pending": 3, "sold": 2, "ended": 1}

# Platforms whose per-platform table is authoritative and can drive a full
# reconcile (including pruning rows that vanished from that table).
RECONCILABLE_PLATFORMS = ("ebay", "tcgplayer")


def _map_status(raw: str | None) -> str:
    return _STATUS_MAP.get((raw or "").strip(), "ended")


def _collapse(rows: list[dict], id_field: str) -> dict[str, tuple[str, str]]:
    """Collapse per-platform rows to {storage_location: (platform_listing_id, status)}.

    Skips the shared 'Missing SKU' sentinel and blank slots — neither is a
    uniquely identifiable physical card, so neither can be cross-channel synced.
    On a tie keeps the highest-priority (most live) status.
    """
    best: dict[str, tuple[str, str]] = {}
    for r in rows:
        loc = (r.get("storage_location") or "").strip()
        if not loc or loc == "Missing SKU":
            continue
        status = _map_status(r.get("status"))
        listing_id = str(r.get(id_field) or "")
        prev = best.get(loc)
        if prev is None or _STATUS_PRIORITY[status] > _STATUS_PRIORITY[prev[1]]:
            best[loc] = (listing_id, status)
    return best


def _reconcile_platform(platform: str, desired: dict[str, tuple[str, str]]) -> int:
    """Make the ``listings`` rows for one platform match ``desired`` exactly.

    Upserts every desired row and prunes any existing row for this platform whose
    storage_location is no longer present in the authoritative table (e.g. a
    TCGplayer card that was removed). Returns the number of upserts.

    Delegates to the batched DB reconcile so the whole platform is one transaction
    rather than a fresh connection + commit per card (which made the full rebuild
    O(inventory) fsyncs).
    """
    return inventory_db.reconcile_platform_listings(platform, desired)


def rebuild_listings_projection() -> dict[str, int]:
    """Rebuild the unified ``listings`` rows for eBay + TCGplayer from their tables.

    Idempotent and safe to run at startup and in the reconciliation audit. Leaves
    API-only channels (Shopify) untouched — they are the sole source of truth for
    their own ``listings`` rows.
    """
    ebay_desired = _collapse(inventory_db.get_all_locations(), "ebay_item_id")
    tcg_desired = _collapse(tcgplayer_db.get_all_locations(), "tcgplayer_sku_id")

    counts = {
        "ebay": _reconcile_platform("ebay", ebay_desired),
        "tcgplayer": _reconcile_platform("tcgplayer", tcg_desired),
    }
    logger.info(
        "Listing registry rebuilt: %d eBay, %d TCGplayer rows",
        counts["ebay"],
        counts["tcgplayer"],
    )
    return counts
