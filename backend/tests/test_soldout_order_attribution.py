"""Regression: a listing that sells out must not lose its buyer's copies.

Prod incident (2026-07-30, order 12-00000-00002): a buyer took the last 3 copies
of a listing at 03:56, which sold the listing out — so eBay ended it. At 04:20 a
bulk publish matched that same (now dead) listing for a new copy of the card,
confirmed it ended, and called ``mark_listing_ended``, which flips **every**
available row for the listing to 'ended'. Those rows were the 3 cards the buyer
had just paid for.

Two minutes later the order imported: ``_sync_sold`` found no 'available' copy,
attributed nothing, and the pull sheet fell back to the listing's SKU — the slot
of the copy that seeded the listing back in May and shipped in May. A qty-3 line
printed one long-gone location.

Guarded here from both ends: the publish path imports orders before ending rows,
and order sync can still claim an unclaimed 'ended' row if it loses the race.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.inventory_db import (
    add_location,
    get_locations_by_order,
    mark_listing_ended,
    mark_shipped_status,
    mark_sold,
    update_rows_item_id,
)
from app.services import ebay_inventory
from app.services.order_sync import SyncResult, _sync_sold

ITEM_ID = "SOLDOUT-1"


def _seed_seed_slot() -> None:
    """The slot of the copy that seeded the listing — long since shipped.

    Its presence is what makes the incident reproduce: order sync's
    ``_ensure_inventory_entry`` no-ops on a tracked slot, so the line item's SKU
    contributes nothing and only the real copies can satisfy the order.
    """
    row_id = add_location(ebay_item_id=ITEM_ID, storage_location="Box4-7-6", title="Togepi ...")
    mark_sold(row_id, "OLD-ORDER")
    mark_shipped_status(row_id)


def _seed_copies(count: int) -> list[int]:
    _seed_seed_slot()
    return [
        add_location(
            ebay_item_id=ITEM_ID,
            storage_location=f"Box9-1-{i}",
            title="Togepi - Ascended Heroes (NM) Love Ball Reverse Holo 80/217",
        )
        for i in range(count)
    ]


def _order(qty: int) -> dict:
    return {
        "order_id": "ORD-1",
        "status": "SHIPPED",
        "line_items": [
            {
                "item_id": ITEM_ID,
                # The listing's SKU: a slot that shipped months ago.
                "sku": "Box4-7-6",
                "quantity": qty,
                "title": "Togepi - Ascended Heroes (NM) Love Ball Reverse Holo 80/217",
            }
        ],
    }


def test_order_claims_rows_ended_by_the_sellout_sweep(inventory_db_path):
    """Publish ended the rows first: the order must still find its 3 cards."""
    _seed_copies(3)
    mark_listing_ended(ITEM_ID)  # what the publish path does to a dead listing

    result = SyncResult()
    _sync_sold(_order(3), result)

    assert result.auto_sold == 3
    assert not result.warnings
    claimed = sorted(loc["storage_location"] for loc in get_locations_by_order("ORD-1"))
    assert claimed == ["Box9-1-0", "Box9-1-1", "Box9-1-2"]


def test_ended_rows_already_owed_to_another_order_are_not_re_claimed(inventory_db_path):
    """The fallback must not hand the same physical card to two buyers."""
    _seed_copies(2)
    mark_listing_ended(ITEM_ID)
    first = SyncResult()
    _sync_sold(_order(2), first)
    assert first.auto_sold == 2

    second = SyncResult()
    _sync_sold({**_order(1), "order_id": "ORD-2"}, second)

    assert second.auto_sold == 0
    assert second.warnings  # surfaced as "no available card", not silently re-sold
    assert not get_locations_by_order("ORD-2")


async def test_publish_imports_orders_before_ending_a_dead_listing(inventory_db_path):
    """The sell-out is recorded as a sale first, so nothing is left to mis-end."""
    calls: list[str] = []

    async def fake_sync(*_a, **_kw):
        calls.append("sync")
        return [], SyncResult(), False

    def fake_mark_ended(item_id: str) -> int:
        calls.append("end")
        return 0

    ebay_inventory._last_end_sync = 0.0
    with (
        patch("app.services.order_sync.fetch_orders_and_sync", AsyncMock(side_effect=fake_sync)),
        patch("app.db.inventory_db.mark_listing_ended", fake_mark_ended),
    ):
        await ebay_inventory._end_listing_rows(ITEM_ID)

    assert calls == ["sync", "end"]


async def test_a_failed_order_sync_still_ends_the_listing(inventory_db_path):
    """A dead listing's rows must not be left available just because eBay was down."""
    ended: list[str] = []

    ebay_inventory._last_end_sync = 0.0
    with (
        patch("app.services.order_sync.fetch_orders_and_sync", AsyncMock(side_effect=RuntimeError("eBay down"))),
        patch("app.db.inventory_db.mark_listing_ended", lambda iid: ended.append(iid)),
    ):
        await ebay_inventory._end_listing_rows(ITEM_ID)

    assert ended == [ITEM_ID]


async def test_the_order_sync_is_throttled_across_a_bulk_publish(inventory_db_path):
    """A batch that hits several dead listings re-fetches orders once, not per item."""
    syncs = AsyncMock(return_value=([], SyncResult(), False))

    ebay_inventory._last_end_sync = 0.0
    with (
        patch("app.services.order_sync.fetch_orders_and_sync", syncs),
        patch("app.db.inventory_db.mark_listing_ended", lambda iid: 0),
    ):
        await ebay_inventory._end_listing_rows("DEAD-1")
        await ebay_inventory._end_listing_rows("DEAD-2")
        await ebay_inventory._end_listing_rows("DEAD-3")

    assert syncs.await_count == 1


def test_a_sold_card_moved_to_a_relisted_listing_is_not_claimed_again(inventory_db_path):
    """A relist moved the buyer's card to a new listing id; the next sync must not mint a second copy."""
    row_id = add_location(ebay_item_id="OLD-LISTING", storage_location="Box3-13-262", title="Eevee")
    order = {
        "order_id": "ORD-9",
        "status": "AWAITING_SHIPMENT",
        "line_items": [{"item_id": "OLD-LISTING", "sku": "Box3-13-262", "quantity": 1, "title": "Eevee"}],
    }
    _sync_sold(order, SyncResult())
    update_rows_item_id([row_id], "NEW-LISTING")

    again = SyncResult()
    _sync_sold(order, again)

    assert again.auto_sold == 0
    assert [loc["id"] for loc in get_locations_by_order("ORD-9")] == [row_id]


def test_both_copies_of_a_two_card_line_moved_to_a_relisted_listing_count_as_sold(inventory_db_path):
    first = add_location(ebay_item_id="OLD-LISTING", storage_location="Box2-1", title="Glaceon")
    second = add_location(ebay_item_id="OLD-LISTING", storage_location="Box2-2", title="Glaceon")
    order = {
        "order_id": "ORD-10",
        "status": "AWAITING_SHIPMENT",
        "line_items": [{"item_id": "OLD-LISTING", "sku": "Box2-1", "quantity": 2, "title": "Glaceon"}],
    }
    _sync_sold(order, SyncResult())
    update_rows_item_id([first, second], "NEW-LISTING")

    again = SyncResult()
    _sync_sold(order, again)

    assert again.auto_sold == 0
    assert sorted(loc["id"] for loc in get_locations_by_order("ORD-10")) == [first, second]


def test_a_listing_with_no_rows_does_not_mint_a_second_copy_at_its_sold_sku_slot(inventory_db_path):
    """Two listings sold the same cards; the buyer's listing had no rows of its own.

    The first sync sells the SKU slot's row (owned by the other listing). The next
    sync must not mint a fresh row at that slot to cover the second copy: the slot
    held one card, and it is already owed to this order.
    """
    at_sku = add_location(ebay_item_id="OTHER-LISTING", storage_location="Box2 - 21-117", title="Mewtwo")
    add_location(ebay_item_id="OTHER-LISTING", storage_location="Box3-10-80", title="Mewtwo")
    order = {
        "order_id": "ORD-11",
        "status": "AWAITING_SHIPMENT",
        "line_items": [{"item_id": "DUP-LISTING", "sku": "Box2 - 21-117", "quantity": 2, "title": "Mewtwo"}],
    }
    _sync_sold(order, SyncResult())

    again = SyncResult()
    _sync_sold(order, again)

    assert again.auto_sold == 0
    assert [loc["id"] for loc in get_locations_by_order("ORD-11")] == [at_sku]
