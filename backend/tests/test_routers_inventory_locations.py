"""Tests for app.routers.inventory.locations — bulk location management.

Focus: the /locations/bulk-move conflict logic, in particular that the
"Missing SKU" sentinel is exempt from the duplicate-location check (mirroring
the partial UNIQUE index on the inventory table).
"""

import asyncio
import sqlite3
from unittest.mock import AsyncMock, patch

from app.db.inventory_db import add_location, get_location_by_id
from app.routers.inventory.locations import BulkMoveRequest, bulk_move_locations


def _move(location_ids, target):
    """Invoke the bulk-move endpoint with eBay side effects stubbed out."""
    req = BulkMoveRequest(location_ids=location_ids, target_item_id=target)
    with (
        patch("app.routers.inventory.locations.revise_listing", new=AsyncMock(return_value={"status": "revised"})),
        patch("app.routers.inventory.locations.end_listing", new=AsyncMock(return_value={"status": "ended"})),
    ):
        return asyncio.run(bulk_move_locations(req))


def test_bulk_move_allows_missing_sku(inventory_db_path):
    """Moving a "Missing SKU" row succeeds even when the target already has one."""
    src_id = add_location("SOURCE-1", "Missing SKU")
    add_location("TARGET-1", "Missing SKU")  # target already holds the sentinel

    result = _move([src_id], "TARGET-1")

    assert result["moved"] == 1
    assert result["conflicts"] == []
    assert get_location_by_id(src_id)["ebay_item_id"] == "TARGET-1"


def test_bulk_move_blocks_labeled_duplicate(inventory_db_path):
    """A real labeled location already present on the target is still a conflict."""
    src_id = add_location("SOURCE-2", "Box1 - 1-5")
    # Raw insert the pre-existing collision: add_location now refuses a cross-listing
    # duplicate slot, but bulk-move must still detect/handle one already in the data.
    conn = sqlite3.connect(str(inventory_db_path))
    conn.execute("INSERT INTO inventory (ebay_item_id, storage_location) VALUES ('TARGET-1', 'Box1 - 1-5')")
    conn.commit()
    conn.close()

    result = _move([src_id], "TARGET-1")

    assert result["moved"] == 0
    assert len(result["conflicts"]) == 1
    assert result["conflicts"][0]["storage_location"] == "Box1 - 1-5"
    assert get_location_by_id(src_id)["ebay_item_id"] == "SOURCE-2"
