"""Tests for the post-sale eBay quantity reconcile in order_sync.

After order sync marks a copy sold, the affected listings are live-verified:
eBay quantity is pushed DOWN to local stock when eBay still over-advertises
(never upward), and the cached quantity is refreshed to eBay's real value either
way. That cache write is what stops every sale from surfacing as a phantom
"eBay over local" discrepancy until the next full sync.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import order_sync


def _live(*pairs):
    return {iid: {"listing_status": "Active", "quantity_available": q, "quantity_sold": 0} for iid, q in pairs}


async def _run(item_ids, live, local_counts):
    revise = AsyncMock(return_value={"status": "revised"})
    batch = AsyncMock(return_value=live)
    with (
        patch("app.services.ebay_trading_read.get_items_batch", batch),
        patch("app.services.ebay_trading_revise.revise_listing", revise),
        patch("app.services.ebay_trading_cache_sync._update_cache_item") as cache,
        patch.object(order_sync, "_local_available_count", side_effect=lambda iid: local_counts[iid]),
    ):
        revised = await order_sync.reconcile_sold_quantities(set(item_ids))
    return revised, revise, cache


async def test_revises_down_when_ebay_over():
    """Live eBay 3, local 2 → revise down to 2."""
    revised, revise, _ = await _run(["A"], _live(("A", 3)), {"A": 2})
    assert revised == 1
    revise.assert_awaited_once()
    assert revise.call_args.kwargs["quantity"] == 2


async def test_matched_listing_refreshes_cache_without_revising():
    """eBay already decremented itself — no eBay write, but the cache must learn it."""
    revised, revise, cache = await _run(["A"], _live(("A", 2)), {"A": 2})
    assert revised == 0
    revise.assert_not_awaited()
    cache.assert_called_once()
    assert cache.call_args.kwargs["quantity"] == 2


async def test_never_revises_up():
    """Live eBay 1, local 2 (eBay under) → never push eBay up from this path."""
    revised, revise, cache = await _run(["A"], _live(("A", 1)), {"A": 2})
    assert revised == 0
    revise.assert_not_awaited()
    # Still records eBay's real number so the audit sees the true gap.
    assert cache.call_args.kwargs["quantity"] == 1


async def test_unverifiable_listing_is_left_untouched():
    """GetItem failed — don't guess at eBay's quantity in either direction."""
    revised, revise, cache = await _run(["A"], {"A": {"status": "error", "error": "boom"}}, {"A": 2})
    assert revised == 0
    revise.assert_not_awaited()
    cache.assert_not_called()


async def test_empty_set_is_noop():
    revised, revise, cache = await _run([], {}, {})
    assert revised == 0
    revise.assert_not_awaited()
    cache.assert_not_called()


def test_sync_sold_collects_item_ids():
    """_sync_sold records each sold row's listing id in sold_item_ids."""
    result = order_sync.SyncResult()
    order = {
        "order_id": "ORD1",
        "line_items": [{"item_id": "A", "quantity": 1, "sku": "BOX-1", "title": "Pikachu"}],
    }
    with (
        patch.object(order_sync, "get_locations_by_order", return_value=[]),
        patch.object(order_sync, "_ensure_inventory_entry", return_value=False),
        patch.object(order_sync, "get_available_location", return_value={"id": 7, "ebay_item_id": "A"}),
        patch.object(order_sync, "mark_sold") as mark_sold,
    ):
        order_sync._sync_sold(order, result)

    mark_sold.assert_called_once_with(7, "ORD1")
    assert result.sold_item_ids == {"A"}
    assert result.auto_sold == 1


async def test_every_sync_caller_reconciles_not_just_the_orders_tab():
    """fetch_orders_and_sync runs the write-back itself, so the audit / repair /
    refresher paths can't consume a sale and leave the cache stale."""
    sync_result = order_sync.SyncResult()
    sync_result.sold_item_ids = {"A"}
    reconcile = AsyncMock(return_value=1)
    with (
        patch("app.services.ebay_orders.fetch_recent_orders", AsyncMock(return_value=([], False))),
        patch.object(order_sync, "sync_orders", return_value=sync_result),
        patch.object(order_sync, "reconcile_sold_quantities", reconcile),
    ):
        await order_sync.fetch_orders_and_sync(force=True)
    reconcile.assert_awaited_once_with({"A"})


async def test_reconcile_can_be_deferred_by_the_orders_tab():
    """The Orders tab keeps the write-back off the request path (it spawns it)."""
    sync_result = order_sync.SyncResult()
    sync_result.sold_item_ids = {"A"}
    reconcile = AsyncMock(return_value=1)
    with (
        patch("app.services.ebay_orders.fetch_recent_orders", AsyncMock(return_value=([], False))),
        patch.object(order_sync, "sync_orders", return_value=sync_result),
        patch.object(order_sync, "reconcile_sold_quantities", reconcile),
    ):
        await order_sync.fetch_orders_and_sync(force=True, reconcile_ebay=False)
    reconcile.assert_not_awaited()
