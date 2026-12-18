# refactor-shim
"""
Local inventory database: tracks physical card storage locations.

Each row represents one physical card with its storage location and
the eBay listing it belongs to.  Multiple rows can share the same
ebay_item_id (multi-quantity listing).

Rows are NEVER deleted — only status-updated (available → sold → shipped).

Quantity semantics (eBay APIs):
- Trading API ``Quantity`` includes sold items; subtract ``QuantitySold``
  to get the currently available count.
- Inventory API ``shipToLocationAvailability.quantity`` is available stock
  directly (does not include sold).
- Browse API ``estimatedAvailableQuantity`` is the buyer-visible quantity
  and should be used as ground truth for verification.
- ``ReviseItem`` (Trading API) is **rejected** for Inventory-API-managed
  listings.  The codebase falls back to ``_revise_via_inventory_api()``
  when this happens.
"""

from __future__ import annotations

# NOTE: import order matters — the submodule imports must run before the
# backward-compat re-exports below, because app.db.inventory_import /
# orders_db / settings_db circularly import names from this package.
# Absolute (not relative) submodule imports keep isort from reordering
# them after the app.db.* compat imports.
from app.db.inventory_db.connection import (  # noqa: F401
    INVENTORY_DB_PATH,
    DuplicateSlotError,
    _get_connection,
    get_inventory_db,
    init_inventory_db,
)
from app.db.inventory_db.mutations import (  # noqa: F401
    LISTING_ACTIVE_STATUS,
    LISTING_PLATFORMS,
    add_location,
    attach_rows_to_listing,
    backfill_image_urls,
    insert_channel_move,
    mark_available,
    mark_listing_ended,
    mark_rows_ended,
    mark_shipped_status,
    mark_sold,
    reassign_listing_rows,
    reconcile_platform_listings,
    remove_listing,
    set_listing_status,
    unend_rows,
    unmark_listing_ended,
    update_channel_move_status,
    update_item_id,
    update_row_match,
    update_row_title,
    update_rows_item_id,
    update_storage_location,
    upsert_listing,
)
from app.db.inventory_db.queries import (  # noqa: F401
    _CHANNEL_MOVE_JSON_FIELDS,
    _row_to_move,
    active_listings_for_storage,
    all_listings,
    available_counts_by_listing,
    count_available_for_listing,
    count_by_status,
    count_live_locations,
    export_all,
    find_oversell_conflicts,
    get_all_locations,
    get_available_location,
    get_available_location_by_storage,
    get_channel_move,
    get_channel_moves,
    get_inventory_by_listing,
    get_listings_for_storage,
    get_location_by_id,
    get_locations_by_order,
    get_locations_by_orders_batch,
    get_locations_for_item,
    get_unclaimed_ended_location,
    identity_by_listing,
    listings_by_platform,
    listings_with_rows_created_since,
    location_exists,
    search_existing_listing,
    search_inventory,
    search_listings_by_card,
    set_names_by_item,
    slot_holds_live_card,
    sold_counts_by_listing,
    storage_for_platform_listing,
    storage_locations_in_open_moves,
    storage_stock_status,
    total_count,
)

# Backward compat re-exports — canonical location: app.db.inventory_import
from app.db.inventory_import import (  # noqa: F401
    import_cache_to_inventory,
    reconcile_with_cache,
)

# Backward compat re-exports — canonical location: app.db.orders_db
from app.db.orders_db import (  # noqa: F401
    get_order,
    get_order_line_items,
    update_order_status,
    upsert_order,
    upsert_order_line_items,
)

# Backward compat re-exports — canonical location: app.db.settings_db
from app.db.settings_db import (  # noqa: F401
    get_all_settings,
    get_ebay_export_settings,
    get_setting,
    save_ebay_export_settings,
    save_setting,
)
