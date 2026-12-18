"""Tests for the phone Lookup endpoint — app.db.inventory_db.search_inventory
and the /api/inventory/search route that enriches its rows from the eBay cache.
"""

import asyncio
from unittest.mock import patch

import pytest

import app.routers.inventory.core as core
from app.db.inventory_db import add_location, get_locations_for_item, mark_sold, search_inventory


@pytest.fixture
def seeded(inventory_db_path):
    """A handful of rows spanning names, sets, numbers and locations."""
    add_location(
        "item-charizard",
        "Box7-22-1",
        title="Charizard - Base Set (NM) Holo 4/102",
        card_name="Charizard",
        set_name="Base Set",
        card_number="4",
        condition="NM",
        finish="Holo",
    )
    add_location(
        "item-charizard",
        "Box7-22-2",
        title="Charizard - Base Set (NM) Holo 4/102",
        card_name="Charizard",
        set_name="Base Set",
        card_number="4",
        condition="NM",
        finish="Holo",
    )
    add_location(
        "item-pikachu",
        "Box1-3-9",
        title="Pikachu - Jungle (LP) 60/64",
        card_name="Pikachu",
        set_name="Jungle",
        card_number="60",
        condition="LP",
        finish="Normal",
    )
    yield inventory_db_path


def test_groups_locations_per_listing(seeded):
    """Two copies of one listing are one row carrying both locations."""
    (row,) = search_inventory("charizard")
    assert row["available_count"] == 2
    assert sorted(row["storage_locations"]) == ["Box7-22-1", "Box7-22-2"]


def test_terms_are_anded(seeded):
    """Every term has to match somewhere, so a wrong set excludes the card."""
    assert search_inventory("charizard base") != []
    assert search_inventory("charizard jungle") == []


def test_matches_on_storage_location(seeded):
    """Searching a box answers "what's in here?"."""
    results = search_inventory("Box1-3-9")
    assert [r["ebay_item_id"] for r in results] == ["item-pikachu"]


def test_blank_query_returns_nothing(seeded):
    assert search_inventory("   ") == []


def test_respects_limit(seeded):
    assert len(search_inventory("a", limit=1)) == 1


def test_available_only_excludes_sold(seeded):
    """Default is in-stock; "All" still finds a card that already sold."""
    loc = get_locations_for_item("item-pikachu")[0]
    mark_sold(loc["id"], "order-1")

    assert search_inventory("pikachu") == []
    assert len(search_inventory("pikachu", available_only=False)) == 1


def test_endpoint_enriches_listed_rows_from_cache(seeded):
    """A row whose item is in the eBay cache gets its live price/title/image."""
    fake_cache = {
        "items": [
            {
                "item_id": "item-charizard",
                "title": "Charizard live title",
                "price": 12.34,
                "image_url": "https://img.example/x.jpg",
                "resolved_condition": "LP",
            }
        ]
    }
    with patch.object(core, "load_cache", lambda: fake_cache):
        payload = asyncio.run(core.search_inventory_endpoint(q="charizard", limit=10, available_only=True))

    (row,) = payload["results"]
    assert row["listed"] is True
    assert row["price"] == 12.34
    assert row["title"] == "Charizard live title"
    assert row["image_url"] == "https://img.example/x.jpg"
    assert row["condition"] == "LP"


def test_endpoint_marks_uncached_rows_unlisted(seeded):
    """An empty cache must not blank out the identity we already hold."""
    with patch.object(core, "load_cache", lambda: {"items": []}):
        payload = asyncio.run(core.search_inventory_endpoint(q="pikachu", limit=10, available_only=True))

    (row,) = payload["results"]
    assert row["listed"] is False
    assert row["card_name"] == "Pikachu"
    assert row["storage_locations"] == ["Box1-3-9"]


def test_finds_stock_that_was_never_listed_on_ebay(seeded):
    add_location("", "Box2-1-1", card_name="Lucario V", set_name="SWSH Black Star Promos", card_number="SWSH213")
    add_location("", "Box2-1-2", card_name="Lucario V", set_name="SWSH Black Star Promos", card_number="SWSH213")

    (row,) = search_inventory("lucario")
    assert row["ebay_item_id"] == ""
    assert row["available_count"] == 2
    assert row["storage_locations"] == ["Box2-1-1", "Box2-1-2"]


def test_endpoint_includes_tcgplayer_stock(seeded, tcgplayer_db_path):
    from app.db import tcgplayer_db

    tcgplayer_db.add_location("5236116", "Box9-1-1", "Xerneas", "Celebrations", "12", "NM", "Holo")
    export_id = tcgplayer_db.upsert_export("s1", 1, "en")
    tcgplayer_db.add_export_item(
        export_id=export_id,
        tcgplayer_sku_id="5236116",
        card_name="Xerneas",
        set_name="Celebrations",
        card_number="12",
        condition="NM",
        finish="Holo",
        quantity=1,
        price=0.99,
        storage_location="Box9-1-1",
        inventory_id=None,
    )

    with patch.object(core, "load_cache", lambda: {"items": []}):
        payload = asyncio.run(core.search_inventory_endpoint(q="xerneas", limit=10, available_only=True))

    (row,) = payload["results"]
    assert row["channel"] == "tcgplayer"
    assert row["key"] == "tcg:5236116"
    assert row["storage_locations"] == ["Box9-1-1"]
    assert row["price"] == 0.99


def test_tcgplayer_search_respects_available_only(tcgplayer_db_path):
    from app.db import tcgplayer_db

    loc_id = tcgplayer_db.add_location("5236116", "Box9-1-1", "Xerneas", "Celebrations", "12", "NM", "Holo")
    tcgplayer_db.mark_sold(loc_id, "order-1")

    assert tcgplayer_db.search_locations("xerneas") == []
    assert len(tcgplayer_db.search_locations("xerneas celebrations", available_only=False)) == 1
