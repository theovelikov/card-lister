"""The publish-into-existing-listing path must mirror its revise into the cache.

Every audit surface (repair preview, Local Inventory, integrity audit) compares
local rows against the *cached* eBay quantity. ``_try_update_existing`` revises
eBay directly through the low-level Trading call, so without an explicit cache
write every merged copy looks like a fresh "eBay under local" discrepancy until
the next full sync — which is what kept re-filling the Repair modal.
"""

import asyncio
from unittest.mock import AsyncMock, patch

from tests.conftest import _make_card, _make_listing_item, _make_settings

_P_SEARCH = "app.db.inventory_db.search_existing_listing"
_P_ADD = "app.db.inventory_db.add_location"
_P_LOCS = "app.db.inventory_db.get_locations_for_item"
_P_REVISE = "app.services.ebay_trading_api.revise_item"
_P_REVISE_INV = "app.services.ebay_trading_api._revise_via_inventory_api"
_P_VARIED_TITLE = "app.services.ebay_listing_dedup.generate_varied_title"
_P_LOAD_CACHE = "app.services.ebay_inventory_cache.load_cache"
_P_UPDATE_CACHE = "app.services.ebay_trading_cache_sync._update_cache_item"

_ACTIVE_CACHE = {"items": [{"item_id": "ITEM-123", "quantity": 1}]}


def _item():
    from app.models.card import StorageAssignment

    return _make_listing_item(
        card=_make_card(),
        condition="NM",
        finish="Normal",
        custom_label="Box1 - 5",
        storage=StorageAssignment(locationLabel="Box1", position=5),
    )


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_successful_revise_writes_quantity_to_cache():
    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=42),
        patch(_P_LOCS, return_value=[{"status": "available"}, {"status": "available"}]),
        patch(_P_REVISE, new_callable=AsyncMock, return_value={"status": "revised"}),
        patch(_P_VARIED_TITLE, return_value="Test Title"),
        patch(_P_UPDATE_CACHE) as mock_cache,
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(_item(), AsyncMock(), "fake-token", _make_settings()))

    assert result["status"] == "updated_existing"
    mock_cache.assert_called_once()
    _, kwargs = mock_cache.call_args
    assert kwargs["quantity"] == 2
    assert kwargs["title"] == "Test Title"


def test_inventory_api_fallback_also_writes_cache():
    from app.services.ebay_trading_api import INVENTORY_ITEM_ERROR

    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=42),
        patch(_P_LOCS, return_value=[{"status": "available"}]),
        patch(
            _P_REVISE,
            new_callable=AsyncMock,
            return_value={"status": "error", "error": f"x {INVENTORY_ITEM_ERROR} x"},
        ),
        patch(_P_REVISE_INV, new_callable=AsyncMock, return_value={"status": "revised"}),
        patch(_P_VARIED_TITLE, return_value="Test Title"),
        patch(_P_UPDATE_CACHE) as mock_cache,
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(_item(), AsyncMock(), "fake-token", _make_settings()))

    assert result["status"] == "updated_existing"
    mock_cache.assert_called_once()
    assert mock_cache.call_args.kwargs["quantity"] == 1


def test_failed_revise_leaves_cache_alone(inventory_db_path):
    """eBay refused the change — the cache must keep showing eBay's real value."""
    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=42),
        patch(_P_LOCS, return_value=[{"status": "available"}]),
        patch(_P_REVISE, new_callable=AsyncMock, return_value={"status": "error", "error": "API down"}),
        patch(_P_REVISE_INV, new_callable=AsyncMock, return_value={"status": "error", "error": "also down"}),
        patch(_P_VARIED_TITLE, return_value="Test Title"),
        patch(_P_UPDATE_CACHE) as mock_cache,
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(_item(), AsyncMock(), "fake-token", _make_settings()))

    assert result["status"] == "error"
    mock_cache.assert_not_called()


def test_duplicate_row_writes_nothing():
    """Re-publishing an already-tracked copy revises nothing, so it caches nothing."""
    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=None),
        patch(_P_REVISE, new_callable=AsyncMock) as mock_revise,
        patch(_P_VARIED_TITLE, return_value="Test Title"),
        patch(_P_UPDATE_CACHE) as mock_cache,
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(_item(), AsyncMock(), "fake-token", _make_settings()))

    assert result["skipped_duplicate"] is True
    mock_revise.assert_not_called()
    mock_cache.assert_not_called()
