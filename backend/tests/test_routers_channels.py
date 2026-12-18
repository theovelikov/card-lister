"""Tests for the /api/channels endpoints (registry, conflicts, audit)."""

from app.db import tcgplayer_db
from app.db.inventory_db import add_location, mark_sold
from app.routers.channels import conflicts, registry, run_audit


async def test_registry_groups_by_storage(inventory_db_path, tcgplayer_db_path):
    add_location(ebay_item_id="E1", storage_location="Box1-1")
    tcgplayer_db.add_location(tcgplayer_sku_id="S1", storage_location="Box1-1")
    await run_audit()  # rebuilds the registry projection from both tables

    res = registry()
    assert res["total"] == 1
    card = res["cards"][0]
    assert card["storage_location"] == "Box1-1"
    assert {p["platform"] for p in card["platforms"]} == {"ebay", "tcgplayer"}
    assert set(res["platforms"]) == {"ebay", "tcgplayer"}


async def test_conflicts_endpoint_flags_stuck_takedown(inventory_db_path, tcgplayer_db_path):
    eid = add_location(ebay_item_id="E1", storage_location="Box1-1")
    tcgplayer_db.add_location(tcgplayer_sku_id="S1", storage_location="Box1-1")
    mark_sold(eid, "ORDER1")  # sold on eBay, still available on TCG
    await run_audit()

    res = conflicts()
    assert res["total"] == 1
    assert res["conflicts"][0]["storage_location"] == "Box1-1"
    assert res["conflicts"][0]["sold_on"] == "ebay"
    assert res["conflicts"][0]["still_listed_on"] == "tcgplayer"
