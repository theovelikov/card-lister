"""Tests for the marketplace adapter layer (the cross-channel takedown contract).

Uses the temp inventory DB and mocks the eBay API services, so row-state
transitions are verified for real without network.
"""

from unittest.mock import AsyncMock, patch

from app.db.inventory_db import (
    add_location,
    get_available_location_by_storage,
    get_listings_for_storage,
    upsert_listing,
)
from app.services.marketplace_adapter import EbayAdapter


async def test_ebay_takedown_revises_down(inventory_db_path):
    """A multi-copy listing is revised down by one when one copy sells elsewhere."""
    add_location(ebay_item_id="E1", storage_location="Box1-1")
    add_location(ebay_item_id="E1", storage_location="Box1-2")
    upsert_listing("Box1-1", "ebay", platform_listing_id="E1", status="listed")

    revise = AsyncMock(return_value={"status": "revised"})
    end = AsyncMock(return_value={"status": "ended"})
    with (
        patch("app.services.ebay_trading_revise.revise_listing", revise),
        patch("app.services.ebay_trading_listings.end_listing", end),
    ):
        res = await EbayAdapter().take_down("Box1-1")

    assert res.ok and res.automatic
    revise.assert_awaited_once()
    assert revise.call_args.kwargs["quantity"] == 1  # one copy remains
    end.assert_not_awaited()
    assert get_available_location_by_storage("Box1-1") is None  # ended
    assert get_listings_for_storage("Box1-1")[0]["status"] == "ended"


async def test_ebay_takedown_absent_slot_is_noop(inventory_db_path):
    res = await EbayAdapter().take_down("GhostSlot")
    assert res.ok and res.automatic
    assert "absent" in res.detail
