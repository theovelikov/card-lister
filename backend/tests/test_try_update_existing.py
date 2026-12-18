"""Tests for _try_update_existing in ebay_inventory.py.

Verifies that re-publishing a session with an already-tracked card
does NOT create duplicate inventory rows or inflate eBay quantities.
Also verifies that the title is correctly revised on eBay.
"""

import asyncio
from unittest.mock import AsyncMock, patch

from tests.conftest import _make_card, _make_listing_item, _make_settings

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _item_with_storage(label="Box1", position=5, **overrides):
    """Create an EbayListingItem with a custom_label (used as SKU/storage)."""
    from app.models.card import StorageAssignment

    card = overrides.pop("card", None) or _make_card()
    return _make_listing_item(
        card=card,
        condition="NM",
        finish="Normal",
        custom_label=f"{label} - {position}",
        storage=StorageAssignment(locationLabel=label, position=position),
        **overrides,
    )


def _run(coro):
    """Run an async coroutine synchronously."""
    return asyncio.new_event_loop().run_until_complete(coro)


# Lazy imports inside _try_update_existing mean we must patch at the
# SOURCE module, not at app.services.ebay_inventory.
_P_SEARCH = "app.db.inventory_db.search_existing_listing"
_P_ADD = "app.db.inventory_db.add_location"
_P_LOCS = "app.db.inventory_db.get_locations_for_item"
_P_REVISE = "app.services.ebay_trading_api.revise_item"
_P_REVISE_INV = "app.services.ebay_trading_api._revise_via_inventory_api"
_P_TITLE = "app.services.ebay_export.generate_title"
_P_VARIED_TITLE = "app.services.ebay_listing_dedup.generate_varied_title"
_P_LOAD_CACHE = "app.services.ebay_inventory_cache.load_cache"
_P_MARK_ENDED = "app.db.inventory_db.mark_listing_ended"
_P_GET_ITEM = "app.services.ebay_trading_api.get_item"

# A listing must now be confirmed dead via a live GetItem before its rows are
# marked ended; these helpers stub that confirmation.
_GET_ITEM_ENDED = {"item_id": "ITEM-123", "listing_status": "Completed"}
_GET_ITEM_ACTIVE = {"item_id": "ITEM-123", "listing_status": "Active", "quantity_available": 1}

# Default cache with ITEM-123 active — used by most tests so the
# cache check doesn't interfere with pre-existing assertions.
_ACTIVE_CACHE = {"items": [{"item_id": "ITEM-123"}]}
_EMPTY_CACHE = {"items": []}


# ---------------------------------------------------------------------------
# Tests — original behavior
# ---------------------------------------------------------------------------


def test_no_existing_listing_returns_none():
    """When no existing listing matches, return None (fall through to publish)."""
    item = _item_with_storage()
    settings = _make_settings()

    with patch(_P_SEARCH, return_value=None), patch(_P_ADD) as mock_add, patch(_P_LOCS) as mock_locs:
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(item, AsyncMock(), "fake-token", settings))

    assert result is None
    mock_add.assert_not_called()
    mock_locs.assert_not_called()


def test_existing_listing_adds_location_and_revises():
    """Happy path: new card matches existing listing -> add row + revise qty + title."""
    item = _item_with_storage()
    settings = _make_settings()

    mock_locations = [
        {"status": "available"},
        {"status": "available"},
    ]

    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=42) as mock_add,
        patch(_P_LOCS, return_value=mock_locations),
        patch(_P_REVISE, new_callable=AsyncMock, return_value={"status": "revised"}) as mock_revise,
        patch(_P_VARIED_TITLE, return_value="Test Title"),
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(item, AsyncMock(), "fake-token", settings))

    assert result is not None
    assert result["status"] == "updated_existing"
    assert result["new_quantity"] == 2
    assert result.get("skipped_duplicate") is not True
    mock_add.assert_called_once()
    mock_revise.assert_called_once()


def test_duplicate_location_skips_revision():
    """When add_location returns None (duplicate), skip revise_item entirely."""
    item = _item_with_storage()
    settings = _make_settings()

    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=None),
        patch(_P_LOCS) as mock_locs,
        patch(_P_REVISE, new_callable=AsyncMock) as mock_revise,
        patch(_P_VARIED_TITLE, return_value="Test Title"),
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(item, AsyncMock(), "fake-token", settings))

    assert result is not None
    assert result["status"] == "updated_existing"
    assert result["skipped_duplicate"] is True
    assert result["new_quantity"] is None
    # Critical: eBay revision must NOT be called
    mock_revise.assert_not_called()
    mock_locs.assert_not_called()


def test_revise_failure_returns_error():
    """If eBay revise fails, return error dict (don't crash)."""
    item = _item_with_storage()
    settings = _make_settings()

    mock_locations = [{"status": "available"}]

    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=42),
        patch(_P_LOCS, return_value=mock_locations),
        patch(_P_REVISE, new_callable=AsyncMock, return_value={"status": "error", "error": "API down"}),
        patch(_P_REVISE_INV, new_callable=AsyncMock, return_value={"status": "error", "error": "also down"}),
        patch(_P_VARIED_TITLE, return_value="Test Title"),
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(item, AsyncMock(), "fake-token", settings))

    assert result is not None
    assert result["status"] == "error"
    assert "ReviseItem failed" in result.get("error", "")


def test_rate_limit_rolls_back_the_unlisted_inventory_row(inventory_db_path):
    """A failed eBay revise must not leave the session card recorded as listed."""
    from app.db.inventory_db import get_locations_for_item

    item = _item_with_storage()
    settings = _make_settings()

    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(
            _P_REVISE,
            new_callable=AsyncMock,
            return_value={"status": "error", "error": "Call usage limit has been reached."},
        ),
        patch(_P_VARIED_TITLE, return_value="Test Title"),
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(item, AsyncMock(), "fake-token", settings))

    assert result is not None and result["status"] == "error"
    assert get_locations_for_item("ITEM-123") == []


def test_unhandled_exception_returns_none():
    """Unhandled exceptions (timeout, parse error) return None, not crash."""
    import httpx as _httpx

    item = _item_with_storage()
    settings = _make_settings()

    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=42),
        patch(_P_LOCS, side_effect=_httpx.TimeoutException("timed out")),
        patch(_P_VARIED_TITLE, return_value="Test Title"),
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(item, AsyncMock(), "fake-token", settings))

    # Should gracefully return None, not raise
    assert result is None


# ---------------------------------------------------------------------------
# Tests — title revision (new behavior)
# ---------------------------------------------------------------------------


def test_revise_passes_template_title():
    """When no custom_title, revise_item should receive template-generated title."""
    item = _item_with_storage()
    settings = _make_settings(title_template="{name} - {set_name} ({condition}) {finish}")

    mock_locations = [{"status": "available"}]

    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=42),
        patch(_P_LOCS, return_value=mock_locations),
        patch(_P_REVISE, new_callable=AsyncMock, return_value={"status": "revised"}) as mock_revise,
        patch(_P_VARIED_TITLE, return_value="Pikachu - Base Set (NM) Normal") as mock_gen,
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(item, AsyncMock(), "fake-token", settings))

    assert result is not None
    # generate_varied_title should have been called (not generate_title with hardcoded template)
    mock_gen.assert_called_once()
    # revise_item should have received the title
    mock_revise.assert_called_once()
    _, kwargs = mock_revise.call_args
    assert kwargs.get("title") == "Pikachu - Base Set (NM) Normal"


def test_revise_fallback_also_gets_title():
    """When Trading API revise fails and falls back to Inventory API, title is still passed."""
    from app.services.ebay_trading_api import INVENTORY_ITEM_ERROR

    item = _item_with_storage(custom_title="Fallback Title Test")
    settings = _make_settings()

    mock_locations = [{"status": "available"}]

    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=42),
        patch(_P_LOCS, return_value=mock_locations),
        patch(
            _P_REVISE,
            new_callable=AsyncMock,
            return_value={"status": "error", "error": f"blah {INVENTORY_ITEM_ERROR} blah"},
        ),
        patch(_P_REVISE_INV, new_callable=AsyncMock, return_value={"status": "revised"}) as mock_inv,
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(item, AsyncMock(), "fake-token", settings))

    assert result is not None
    mock_inv.assert_called_once()
    _, kwargs = mock_inv.call_args
    assert kwargs.get("title") == "Fallback Title Test"


# ---------------------------------------------------------------------------
# Tests — ended listing fall-through
# ---------------------------------------------------------------------------


def test_ended_listing_detected_by_cache():
    """Not in cache AND eBay confirms ended -> mark ended and return None immediately."""
    item = _item_with_storage()
    settings = _make_settings()

    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_EMPTY_CACHE),
        patch(_P_GET_ITEM, new_callable=AsyncMock, return_value=_GET_ITEM_ENDED),
        patch(_P_MARK_ENDED) as mock_ended,
        patch(_P_ADD) as mock_add,
        patch(_P_REVISE, new_callable=AsyncMock) as mock_revise,
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(item, AsyncMock(), "fake-token", settings))

    assert result is None
    mock_ended.assert_called_once_with("ITEM-123")
    mock_add.assert_not_called()
    mock_revise.assert_not_called()


def test_ended_listing_falls_through_to_new_listing():
    """When eBay says 'Auction ended', return None so bulk_publish creates a new listing."""
    item = _item_with_storage()
    settings = _make_settings()

    mock_locations = [{"status": "available"}]

    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=42),
        patch(_P_LOCS, return_value=mock_locations),
        patch(_P_REVISE, new_callable=AsyncMock, return_value={"status": "error", "error": "Auction ended."}),
        patch(_P_GET_ITEM, new_callable=AsyncMock, return_value=_GET_ITEM_ENDED),
        patch(_P_MARK_ENDED) as mock_ended,
        patch(_P_VARIED_TITLE, return_value="Test Title"),
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(item, AsyncMock(), "fake-token", settings))

    assert result is None
    mock_ended.assert_called_once_with("ITEM-123")


def test_ended_listing_via_inventory_api_fallback():
    """When Trading API fails with inventory-item error and fallback says listing ended, fall through."""
    from app.services.ebay_trading_api import INVENTORY_ITEM_ERROR

    item = _item_with_storage()
    settings = _make_settings()

    mock_locations = [{"status": "available"}]

    with (
        patch(_P_SEARCH, return_value="ITEM-123"),
        patch(_P_LOAD_CACHE, return_value=_ACTIVE_CACHE),
        patch(_P_ADD, return_value=42),
        patch(_P_LOCS, return_value=mock_locations),
        patch(
            _P_REVISE,
            new_callable=AsyncMock,
            return_value={"status": "error", "error": f"blah {INVENTORY_ITEM_ERROR} blah"},
        ),
        patch(
            _P_REVISE_INV, new_callable=AsyncMock, return_value={"status": "error", "error": "This listing has ended"}
        ),
        patch(_P_GET_ITEM, new_callable=AsyncMock, return_value=_GET_ITEM_ENDED),
        patch(_P_MARK_ENDED) as mock_ended,
        patch(_P_VARIED_TITLE, return_value="Test Title"),
    ):
        from app.services.ebay_inventory import _try_update_existing

        result = _run(_try_update_existing(item, AsyncMock(), "fake-token", settings))

    assert result is None
    mock_ended.assert_called_once_with("ITEM-123")
