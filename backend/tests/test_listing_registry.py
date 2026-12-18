"""Tests for the unified cross-channel listing registry.

Covers the ``listings`` table, the projection rebuild from the eBay +
TCGplayer per-platform tables, the oversell-guard query surface, and the
reconciliation conflict finder.
"""

from app.db import tcgplayer_db
from app.db.inventory_db import (
    active_listings_for_storage,
    add_location,
    find_oversell_conflicts,
    get_listings_for_storage,
    listings_by_platform,
    remove_listing,
    set_listing_status,
    upsert_listing,
)
from app.services.listing_registry import rebuild_listings_projection


def test_rebuild_projects_ebay_and_tcg(inventory_db_path, tcgplayer_db_path):
    add_location(ebay_item_id="E1", storage_location="Box1-1", card_name="Pikachu")
    tcgplayer_db.add_location(tcgplayer_sku_id="S1", storage_location="Box1-1", card_name="Pikachu")
    tcgplayer_db.add_location(tcgplayer_sku_id="S2", storage_location="Box2-2", card_name="Charizard")

    counts = rebuild_listings_projection()
    assert counts == {"ebay": 1, "tcgplayer": 2}

    rows = {(r["platform"], r["status"], r["platform_listing_id"]) for r in get_listings_for_storage("Box1-1")}
    assert rows == {("ebay", "listed", "E1"), ("tcgplayer", "listed", "S1")}


def test_active_listings_excludes_selling_platform(inventory_db_path, tcgplayer_db_path):
    add_location(ebay_item_id="E1", storage_location="Box1-1")
    tcgplayer_db.add_location(tcgplayer_sku_id="S1", storage_location="Box1-1")
    rebuild_listings_projection()

    # Card just sold on eBay -> where else is it still live?
    still_live = active_listings_for_storage("Box1-1", exclude_platform="ebay")
    assert [r["platform"] for r in still_live] == ["tcgplayer"]


def test_find_oversell_conflicts(inventory_db_path, tcgplayer_db_path):
    add_location(ebay_item_id="E1", storage_location="Box1-1")
    tcgplayer_db.add_location(tcgplayer_sku_id="S1", storage_location="Box1-1")
    rebuild_listings_projection()

    assert find_oversell_conflicts() == []  # both live, no conflict yet

    set_listing_status("Box1-1", "ebay", "sold")  # sold on eBay, still live on TCG
    conflicts = find_oversell_conflicts()
    assert len(conflicts) == 1
    assert conflicts[0]["storage_location"] == "Box1-1"
    assert conflicts[0]["sold_on"] == "ebay"
    assert conflicts[0]["still_listed_on"] == "tcgplayer"


def test_missing_sku_not_projected(inventory_db_path, tcgplayer_db_path):
    add_location(ebay_item_id="E1", storage_location="Missing SKU")
    rebuild_listings_projection()
    assert listings_by_platform("ebay") == []


def test_upsert_preserves_listed_at_and_price(inventory_db_path):
    upsert_listing("Box1-1", "shopify", platform_listing_id="V1", status="listed", price=9.99)
    first = get_listings_for_storage("Box1-1")[0]

    # Status-only refresh (price=None) must not wipe the stored price.
    upsert_listing("Box1-1", "shopify", platform_listing_id="V1", status="sold")
    after = get_listings_for_storage("Box1-1")[0]
    assert after["status"] == "sold"
    assert after["price"] == 9.99
    assert after["listed_at"] == first["listed_at"]


def test_rebuild_prunes_removed_tcg_row_but_keeps_api_channels(inventory_db_path, tcgplayer_db_path):
    rid = tcgplayer_db.add_location(tcgplayer_sku_id="S1", storage_location="Box1-1")
    # An API-only channel (no per-platform table) lives only in `listings`.
    upsert_listing("Box9-9", "shopify", platform_listing_id="V9", status="listed")
    rebuild_listings_projection()
    assert len(listings_by_platform("tcgplayer")) == 1

    # Card pulled from TCGplayer (rows are deleted there) -> projection prunes it.
    tcgplayer_db.delete_locations([rid])
    rebuild_listings_projection()
    assert listings_by_platform("tcgplayer") == []
    # The Shopify row a reconcile has no authority over must survive.
    assert [r["storage_location"] for r in listings_by_platform("shopify")] == ["Box9-9"]


def test_remove_listing(inventory_db_path):
    upsert_listing("Box1-1", "ebay", platform_listing_id="E1")
    assert get_listings_for_storage("Box1-1")
    remove_listing("Box1-1", "ebay")
    assert get_listings_for_storage("Box1-1") == []
