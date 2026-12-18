"""eBay Trading API operations: ReviseItem, EndItem, AddFixedPriceItem,
GetItem, RelistItem, and combined listing operations.

This module is a thin facade.  The implementations live in focused modules:

* ``ebay_trading_revise``     — ReviseItem + Inventory API revise fallback
* ``ebay_trading_read``       — GetItem / GetMyeBaySelling reads + watch counts
* ``ebay_trading_listings``   — end / relist / combine / create
* ``ebay_trading_cache_sync`` — local JSON cache sync helpers

XML infrastructure (constants, headers, parsing) lives in ebay_trading_xml.
Imports are re-exported here for backward compatibility.
"""

from __future__ import annotations

from app.services.ebay_trading_cache_sync import _remove_cache_item, _update_cache_item
from app.services.ebay_trading_listings import (
    _end_via_inventory_api,
    add_fixed_price_item,
    build_add_fixed_price_item_xml,
    combine_listings,
    end_item,
    end_listing,
    relist_inventory_listing,
    relist_item,
)
from app.services.ebay_trading_read import (
    fetch_ended_listings,
    fetch_watch_counts,
    get_item,
    get_items_batch,
)
from app.services.ebay_trading_revise import (
    ALREADY_ENDED_MARKERS,
    CALL_USAGE_LIMIT_ERROR,
    CANNOT_MODIFY_ERROR,
    INVENTORY_ITEM_ERROR,
    _is_already_ended_error,
    _revise_via_inventory_api,
    _should_fallback_to_inventory_api,
    build_revise_item_xml,
    revise_item,
    revise_listing,
    revise_titles,
)

__all__ = [
    "ALREADY_ENDED_MARKERS",
    "CALL_USAGE_LIMIT_ERROR",
    "CANNOT_MODIFY_ERROR",
    "INVENTORY_ITEM_ERROR",
    "_end_via_inventory_api",
    "_is_already_ended_error",
    "_remove_cache_item",
    "_revise_via_inventory_api",
    "_should_fallback_to_inventory_api",
    "_update_cache_item",
    "add_fixed_price_item",
    "build_add_fixed_price_item_xml",
    "build_revise_item_xml",
    "combine_listings",
    "end_item",
    "end_listing",
    "fetch_ended_listings",
    "fetch_watch_counts",
    "get_item",
    "get_items_batch",
    "relist_inventory_listing",
    "relist_item",
    "revise_item",
    "revise_listing",
    "revise_titles",
]
