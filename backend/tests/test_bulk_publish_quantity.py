"""Regression tests for eBay quantity sync when publishing multiple copies.

Guards against the bug where publishing several copies of an already-listed
card in one batch left the eBay listing short: ``_try_update_existing`` revised
eBay using the available row count taken BEFORE the merged "extras" were
inserted, and the extras were then added with no further revise.  Net effect was
``eBay = prior + 1`` while local ended at ``prior + N`` (e.g. the Wooper listing
that showed 2 available on eBay but 6 locally).

The fix re-revises once to the final available count after all extras are
inserted, while preserving the no-phantom-bump behaviour on full re-publish.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.inventory_db import add_location, get_locations_for_item
from app.services.ebay_inventory import bulk_publish
from tests.conftest import _make_card, _make_listing_item, _make_settings

ITEM_ID = "ITEM-1"


def _available_count(item_id: str) -> int:
    return sum(1 for loc in get_locations_for_item(item_id) if loc["status"] == "available")


def _patches(*, revise_item, revise_listing):
    """Patch every eBay/network boundary bulk_publish touches.

    add_location / get_locations_for_item are left REAL so they hit the temp
    inventory DB; search/cache lookups and both revise calls are mocked.
    """
    return (
        patch("app.services.ebay_inventory.get_user_token", AsyncMock(return_value="fake-token")),
        patch("app.services.ebay_inventory.build_existing_titles_from_cache", return_value={}),
        patch("app.db.inventory_db.search_existing_listing", return_value=ITEM_ID),
        patch(
            "app.services.ebay_inventory_cache.load_cache",
            return_value={"items": [{"item_id": ITEM_ID, "image_url": "http://img/listing.jpg"}]},
        ),
        patch("app.services.ebay_trading_api.revise_item", revise_item),
        patch("app.services.ebay_trading_revise.revise_listing", revise_listing),
    )


async def test_extras_trigger_final_revise_to_full_quantity(inventory_db_path):
    """Publishing N copies of an already-listed card revises eBay to prior + N."""
    # One pre-existing copy already tracked/listed (the "prior" Box-0).
    add_location(ebay_item_id=ITEM_ID, storage_location="Box-0", card_name="Pikachu", set_name="Base Set")

    # A batch of 3 more copies of the SAME card, each scanned to a distinct box.
    items = [_make_listing_item(custom_label=loc) for loc in ("Box-1", "Box-2", "Box-3")]

    revise_item = AsyncMock(return_value={"status": "revised"})
    revise_listing = AsyncMock(return_value={"status": "revised"})

    p = _patches(revise_item=revise_item, revise_listing=revise_listing)
    with p[0], p[1], p[2], p[3], p[4], p[5]:
        await bulk_publish(items, _make_settings())

    # Local DB now holds all 4 physical copies.
    assert _available_count(ITEM_ID) == 4

    # The primary's mid-insert revise saw only prior + itself = 2 (the bug's
    # leftover value)...
    assert revise_item.await_args.kwargs["quantity"] == 2

    # ...and the fix re-revises exactly once to the final count of 4 = prior + N.
    assert revise_listing.await_count == 1
    assert revise_listing.await_args.args[0] == ITEM_ID
    assert revise_listing.await_args.kwargs["quantity"] == 4


async def test_extras_store_the_listing_image(inventory_db_path):
    """Rows merged onto a live listing carry its picture, so the pull sheet has a thumbnail."""
    add_location(ebay_item_id=ITEM_ID, storage_location="Box-0", card_name="Pikachu", set_name="Base Set")

    items = [_make_listing_item(custom_label=loc) for loc in ("Box-1", "Box-2")]

    p = _patches(
        revise_item=AsyncMock(return_value={"status": "revised"}),
        revise_listing=AsyncMock(return_value={"status": "revised"}),
    )
    with p[0], p[1], p[2], p[3], p[4], p[5]:
        await bulk_publish(items, _make_settings())

    inserted = {loc["storage_location"]: loc["image_url"] for loc in get_locations_for_item(ITEM_ID)}
    assert inserted["Box-1"] == "http://img/listing.jpg"
    assert inserted["Box-2"] == "http://img/listing.jpg"


async def test_full_republish_no_phantom_bump(inventory_db_path):
    """Re-publishing already-tracked copies inserts nothing and never revises."""
    for loc in ("Box-0", "Box-1", "Box-2", "Box-3"):
        add_location(ebay_item_id=ITEM_ID, storage_location=loc, card_name="Pikachu", set_name="Base Set")

    items = [_make_listing_item(custom_label=loc) for loc in ("Box-1", "Box-2", "Box-3")]

    revise_item = AsyncMock(return_value={"status": "revised"})
    revise_listing = AsyncMock(return_value={"status": "revised"})

    p = _patches(revise_item=revise_item, revise_listing=revise_listing)
    with p[0], p[1], p[2], p[3], p[4], p[5]:
        await bulk_publish(items, _make_settings())

    # No new rows, so no eBay writes of any kind.
    assert _available_count(ITEM_ID) == 4
    assert revise_item.await_count == 0
    assert revise_listing.await_count == 0


async def test_quota_error_stops_the_batch_immediately(inventory_db_path):
    """One quota response stops later cards instead of multiplying failures."""
    items = [
        _make_listing_item(card=_make_card(id=f"card-{i}", number=str(i)), custom_label=f"Box-{i}") for i in range(3)
    ]
    update = AsyncMock(
        side_effect=[
            {"sku": "Box-0", "listing_id": "ITEM-0", "status": "updated_existing"},
            {"sku": "Box-1", "status": "error", "error": "Call usage limit has been reached."},
        ]
    )

    with (
        patch("app.services.ebay_inventory.get_user_token", AsyncMock(return_value="fake-token")),
        patch("app.services.ebay_inventory.build_existing_titles_from_cache", return_value={}),
        patch("app.services.ebay_inventory._try_update_existing", update),
    ):
        result = await bulk_publish(items, _make_settings())

    assert update.await_count == 2
    assert result["rate_limited"] is True
    assert result["deferred"] == 2
    assert [row["status"] for row in result["results"]] == ["updated_existing", "rate_limited"]
