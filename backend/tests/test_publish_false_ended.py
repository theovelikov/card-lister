"""Regression tests: the publish flow must never mark a LIVE listing ended.

Root cause this guards against (confirmed in prod data): ``_try_update_existing``
marked a matched listing ``ended`` on weak signals — "not in the cached snapshot"
or a broad ReviseItem error string — without asking eBay.  A freshly created
listing isn't in the cache yet, so a never-sold card got its rows flipped to
``ended``.

The fix verifies with a live GetItem (``_listing_liveness``) before any
``mark_listing_ended``, and surfaces the failure to the user (an ``error`` result
that the publish UI renders) instead of only logging it.
"""

import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.inventory_db import get_locations_for_item
from app.services import ebay_inventory
from app.services.ebay_inventory import _try_update_existing
from tests.conftest import _make_listing_item, _make_settings

ITEM_ID = "ITEM-FE-1"


def _available_count(item_id: str) -> int:
    return sum(1 for loc in get_locations_for_item(item_id) if loc["status"] == "available")


@contextmanager
def _boundaries(*, cache, get_item, revise_item, mark_ended, order_sync):
    """Patch every eBay/network boundary; leave the inventory DB real."""
    with (
        patch("app.db.inventory_db.search_existing_listing", return_value=ITEM_ID),
        patch("app.services.ebay_inventory_cache.load_cache", return_value=cache),
        patch("app.services.ebay_trading_api.get_item", get_item),
        patch("app.services.ebay_trading_api.revise_item", revise_item),
        patch("app.db.inventory_db.mark_listing_ended", mark_ended),
        patch("app.services.order_sync.fetch_orders_and_sync", order_sync),
    ):
        yield


async def _run(item, *, cache, get_item_ret, revise_ret, order_sync=None):
    get_item = AsyncMock(return_value=get_item_ret)
    revise_item = AsyncMock(return_value=revise_ret)
    mark_ended = MagicMock(return_value=1)
    order_sync = order_sync or AsyncMock(return_value=([], None, False))
    # The end path throttles its order sync process-wide; reset it so each test
    # exercises the sync rather than inheriting a neighbour's cooldown.
    ebay_inventory._last_end_sync = 0.0
    with _boundaries(
        cache=cache,
        get_item=get_item,
        revise_item=revise_item,
        mark_ended=mark_ended,
        order_sync=order_sync,
    ):
        result = await _try_update_existing(item, AsyncMock(), "tok", _make_settings(), existing_titles={})
    return result, get_item, revise_item, mark_ended


async def test_cache_miss_but_live_reuses_without_marking_ended(inventory_db_path):
    """Listing missing from a stale cache but live on eBay → reuse it, don't end it."""
    item = _make_listing_item(custom_label="BoxLive")
    result, get_item, revise_item, mark_ended = await _run(
        item,
        cache={"items": []},  # truthy snapshot that simply lacks ITEM_ID
        get_item_ret={"item_id": ITEM_ID, "listing_status": "Active", "quantity_available": 1},
        revise_ret={"status": "revised"},
    )

    mark_ended.assert_not_called()
    get_item.assert_awaited_once()
    revise_item.assert_awaited_once()  # fell through and reused the live listing
    assert result["status"] == "updated_existing"
    assert _available_count(ITEM_ID) == 1


async def test_cache_miss_and_confirmed_ended_marks_ended(inventory_db_path):
    """Listing missing from cache AND eBay confirms it's Completed → mark ended."""
    item = _make_listing_item(custom_label="BoxEnded")
    result, _get_item, revise_item, mark_ended = await _run(
        item,
        cache={"items": []},
        get_item_ret={"item_id": ITEM_ID, "listing_status": "Completed"},
        revise_ret={"status": "revised"},
    )

    mark_ended.assert_called_once_with(ITEM_ID)
    revise_item.assert_not_awaited()
    assert result is None  # caller goes on to create a fresh listing
    assert _available_count(ITEM_ID) == 0


async def test_cache_miss_and_getitem_error_surfaces_error_without_marking_ended(inventory_db_path):
    """GetItem fails → don't mark ended, and surface the failure to the user."""
    item = _make_listing_item(custom_label="BoxUnknown")
    result, _get_item, revise_item, mark_ended = await _run(
        item,
        cache={"items": []},
        get_item_ret={"item_id": ITEM_ID, "status": "error", "error": "HTTP 500"},
        revise_ret={"status": "revised"},
    )

    mark_ended.assert_not_called()
    revise_item.assert_not_awaited()
    assert result["status"] == "error"
    assert ITEM_ID in result["error"]  # user-visible message names the listing
    assert _available_count(ITEM_ID) == 0


async def test_revise_ended_error_but_live_surfaces_error_without_marking_ended(inventory_db_path):
    """ReviseItem returns an 'ended-like' error but eBay shows it live → keep it,
    surface the error, never mark ended."""
    item = _make_listing_item(custom_label="BoxReviseLive")
    result, get_item, _revise_item, mark_ended = await _run(
        item,
        cache={"items": [{"item_id": ITEM_ID}]},  # cache HIT → skip branch 1
        get_item_ret={"item_id": ITEM_ID, "listing_status": "Active", "quantity_available": 1},
        revise_ret={"status": "error", "error": "Auction ended"},
    )

    mark_ended.assert_not_called()
    get_item.assert_awaited_once()  # the revise-error verification
    assert result["status"] == "error"
    assert "quantity not synced" in result["error"]
    # eBay was left untouched, so the optimistically-inserted row is rolled back
    # too (49dd333). Keeping it would be phantom local stock: one more copy on
    # hand than the listing actually offers, which reads downstream as drift.
    assert _available_count(ITEM_ID) == 0
