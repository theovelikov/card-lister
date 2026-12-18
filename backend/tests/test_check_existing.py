"""Tests for the check-existing listings endpoint and supporting DB function."""

from unittest.mock import patch
from xml.etree import ElementTree

import pytest

from app.db.inventory_db import (
    add_location,
    search_listings_by_card,
)
from app.services.ebay_inventory_cache import _parse_seller_list_item

# ---------------------------------------------------------------------------
# search_listings_by_card
# ---------------------------------------------------------------------------


def test_search_listings_by_card_case_insensitive(inventory_db_path):
    """Matching is case-insensitive for card name and set name."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(
            ebay_item_id="ITEM-200",
            storage_location="Box2",
            card_name="Charizard ex",
            set_name="Obsidian Flames",
            condition="NM",
            finish="Holo",
        )
        results = search_listings_by_card("charizard ex", "obsidian flames")
    assert len(results) == 1
    assert results[0]["ebay_item_id"] == "ITEM-200"


def test_search_listings_by_card_multiple_locations(inventory_db_path):
    """Multiple locations for same listing count correctly."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(
            ebay_item_id="ITEM-400",
            storage_location="Box5",
            card_name="Mew",
            set_name="Celebrations",
            condition="NM",
            finish="Holo",
        )
        add_location(
            ebay_item_id="ITEM-400",
            storage_location="Box6",
            card_name="Mew",
            set_name="Celebrations",
            condition="NM",
            finish="Holo",
        )
        results = search_listings_by_card("Mew", "Celebrations")
    assert len(results) == 1
    assert results[0]["location_count"] == 2


def test_search_listings_by_card_ignores_sold(inventory_db_path):
    """Does not return sold items."""
    from app.db.inventory_db import mark_sold

    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        row_id = add_location(
            ebay_item_id="ITEM-500",
            storage_location="Box7",
            card_name="Mewtwo",
            set_name="Base Set",
            condition="NM",
            finish="Holo",
        )
        mark_sold(row_id)
        results = search_listings_by_card("Mewtwo", "Base Set")
    assert results == []


def test_search_listings_by_card_filters_by_card_number(inventory_db_path):
    """Different card numbers for the same name/set are not cross-matched."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(
            ebay_item_id="ITEM-DR",
            storage_location="Box1",
            card_name="Volcanion ex",
            set_name="Journey Together",
            card_number="31",
            condition="NM",
            finish="Holo",
        )
        add_location(
            ebay_item_id="ITEM-UR",
            storage_location="Box2",
            card_name="Volcanion ex",
            set_name="Journey Together",
            card_number="171",
            condition="NM",
            finish="Holo",
        )
        results_31 = search_listings_by_card("Volcanion ex", "Journey Together", "31")
        results_171 = search_listings_by_card("Volcanion ex", "Journey Together", "171")
        results_all = search_listings_by_card("Volcanion ex", "Journey Together")
    assert len(results_31) == 1
    assert results_31[0]["ebay_item_id"] == "ITEM-DR"
    assert len(results_171) == 1
    assert results_171[0]["ebay_item_id"] == "ITEM-UR"
    assert len(results_all) == 2


# ---------------------------------------------------------------------------
# check-existing endpoint (via TestClient)
# ---------------------------------------------------------------------------


@pytest.fixture
def client(inventory_db_path):
    """FastAPI test client with isolated inventory DB."""
    with (
        patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path),
        patch("app.routers.inventory.core.search_listings_by_card") as mock_search,
        patch("app.routers.inventory.core.load_cache") as mock_cache,
    ):
        mock_search.side_effect = search_listings_by_card
        mock_cache.return_value = None

        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.routers.inventory import router

        app = FastAPI()
        app.include_router(router)
        yield TestClient(app), mock_cache


def test_endpoint_exact_match_with_cache_price(client):
    """Price is enriched from eBay cache when available."""
    test_client, mock_cache = client
    mock_cache.return_value = {"items": [{"item_id": "ITEM-E2", "price": 9.99, "quantity": 3, "title": "Cached Title"}]}
    add_location(
        ebay_item_id="ITEM-E2",
        storage_location="A2",
        card_name="Charizard",
        set_name="Base Set",
        condition="NM",
        finish="Holo",
    )
    resp = test_client.post(
        "/api/inventory/check-existing",
        json={"cards": [{"card_name": "Charizard", "set_name": "Base Set", "condition": "NM", "finish": "Holo"}]},
    )
    match = resp.json()["matches"]["Charizard|Base Set||Holo|NM|en"]
    assert match["exact_match"]["price"] == 9.99
    assert match["exact_match"]["quantity"] == 3


def test_endpoint_related_only(client):
    """Card with different finish shows as related, not exact."""
    test_client, _ = client
    add_location(
        ebay_item_id="ITEM-R1",
        storage_location="B1",
        card_name="Eevee",
        set_name="Jungle",
        condition="NM",
        finish="Normal",
    )
    resp = test_client.post(
        "/api/inventory/check-existing",
        json={"cards": [{"card_name": "Eevee", "set_name": "Jungle", "condition": "NM", "finish": "Holo"}]},
    )
    match = resp.json()["matches"]["Eevee|Jungle||Holo|NM|en"]
    assert match["exact_match"] is None
    assert len(match["related"]) == 1
    assert match["related"][0]["finish"] == "Normal"


def test_endpoint_different_card_numbers_no_cross_match(client):
    """Cards with same name/set but different card numbers must not cross-match."""
    test_client, _ = client
    add_location(
        ebay_item_id="ITEM-DR",
        storage_location="Box1",
        card_name="Volcanion ex",
        set_name="Journey Together",
        card_number="31",
        condition="NM",
        finish="Holo",
    )
    resp = test_client.post(
        "/api/inventory/check-existing",
        json={
            "cards": [
                {
                    "card_name": "Volcanion ex",
                    "set_name": "Journey Together",
                    "card_number": "171",
                    "condition": "NM",
                    "finish": "Holo",
                }
            ]
        },
    )
    data = resp.json()
    key = "Volcanion ex|Journey Together|171|Holo|NM|en"
    assert key not in data["matches"] or data["matches"][key]["exact_match"] is None


# ---------------------------------------------------------------------------
# Multi-variation cache parsing (_parse_seller_list_item)
# ---------------------------------------------------------------------------

NS = "urn:ebay:apis:eBLBaseComponents"


def _make_item_xml(item_id, title, sku="", qty=5, sold=1, price=1.99, variations=None):
    """Build a minimal <Item> XML element for testing."""
    xml = (
        f'<Item xmlns="{NS}">'
        f"<ItemID>{item_id}</ItemID>"
        f"<Title>{title}</Title>"
        f"<SKU>{sku}</SKU>"
        f"<Quantity>{qty}</Quantity>"
        f"<SellingStatus><QuantitySold>{sold}</QuantitySold><CurrentPrice>{price}</CurrentPrice></SellingStatus>"
        f"<PictureDetails><PictureURL>https://img.example.com/pic.jpg</PictureURL></PictureDetails>"
        f"<PrimaryCategory><CategoryID>183454</CategoryID></PrimaryCategory>"
    )
    if variations:
        xml += f"<Variations>{variations}</Variations>"
    xml += "</Item>"
    return ElementTree.fromstring(xml)


def test_parse_non_variation_listing():
    """Non-variation listing returns a single-item list."""
    el = _make_item_xml("111", "Pikachu - Paldean Fates (NM) Holo", qty=10, sold=2, price=0.99)
    result = _parse_seller_list_item(el)
    assert len(result) == 1
    assert result[0]["item_id"] == "111"
    assert result[0]["price"] == 0.99
    assert result[0]["quantity"] == 8  # 10 - 2
    assert "variation" not in result[0]


def test_parse_variation_listing():
    """Multi-variation listing returns one entry per variation."""
    variations = (
        f'<Variation xmlns="{NS}">'
        f"<SKU>SKU-NM</SKU>"
        f"<Quantity>5</Quantity>"
        f"<StartPrice>0.50</StartPrice>"
        f"<SellingStatus><QuantitySold>1</QuantitySold><CurrentPrice>0.50</CurrentPrice></SellingStatus>"
        f"<VariationSpecifics><NameValueList><Name>Finish</Name><Value>Normal</Value></NameValueList></VariationSpecifics>"
        f"</Variation>"
        f'<Variation xmlns="{NS}">'
        f"<SKU>SKU-RH</SKU>"
        f"<Quantity>3</Quantity>"
        f"<StartPrice>1.99</StartPrice>"
        f"<SellingStatus><QuantitySold>0</QuantitySold><CurrentPrice>1.99</CurrentPrice></SellingStatus>"
        f"<VariationSpecifics><NameValueList><Name>Finish</Name><Value>Reverse Holo</Value></NameValueList></VariationSpecifics>"
        f"</Variation>"
    )
    el = _make_item_xml("222", "Pikachu - Paldean Fates (NM)", variations=variations)
    result = _parse_seller_list_item(el)

    assert len(result) == 2

    normal = next(r for r in result if r["finish"] == "Normal")
    assert normal["item_id"] == "222"
    assert normal["sku"] == "SKU-NM"
    assert normal["price"] == 0.50
    assert normal["quantity"] == 4  # 5 - 1
    assert normal["variation"] is True

    reverse = next(r for r in result if r["finish"] == "Reverse Holo")
    assert reverse["item_id"] == "222"
    assert reverse["sku"] == "SKU-RH"
    assert reverse["price"] == 1.99
    assert reverse["quantity"] == 3  # 3 - 0
    assert reverse["variation"] is True


def test_parse_variation_card_finish_key():
    """Variation with 'Card Finish' key (alternate naming) is parsed."""
    variations = (
        f'<Variation xmlns="{NS}">'
        f"<SKU>SKU-H</SKU>"
        f"<Quantity>2</Quantity>"
        f"<StartPrice>3.00</StartPrice>"
        f"<SellingStatus><QuantitySold>0</QuantitySold></SellingStatus>"
        f"<VariationSpecifics><NameValueList><Name>Card Finish</Name><Value>Holo</Value></NameValueList></VariationSpecifics>"
        f"</Variation>"
    )
    el = _make_item_xml("333", "Charizard - Base Set", variations=variations)
    result = _parse_seller_list_item(el)
    assert len(result) == 1
    assert result[0]["finish"] == "Holo"


# ---------------------------------------------------------------------------
# Cache enrichment with multi-variation items
# ---------------------------------------------------------------------------


def test_endpoint_cache_enrichment_multi_variation(client):
    """Cache with multiple variations enriches the correct variant's price/qty."""
    test_client, mock_cache = client
    mock_cache.return_value = {
        "items": [
            {"item_id": "ITEM-MV", "price": 0.50, "quantity": 4, "finish": "Normal", "title": "Pikachu (NM)"},
            {"item_id": "ITEM-MV", "price": 1.99, "quantity": 3, "finish": "Reverse Holo", "title": "Pikachu (NM)"},
        ]
    }
    add_location(
        ebay_item_id="ITEM-MV",
        storage_location="A1",
        card_name="Pikachu",
        set_name="Paldean Fates",
        condition="NM",
        finish="Reverse Holo",
    )
    add_location(
        ebay_item_id="ITEM-MV",
        storage_location="A2",
        card_name="Pikachu",
        set_name="Paldean Fates",
        condition="NM",
        finish="Normal",
    )
    # Ask for Reverse Holo specifically
    resp = test_client.post(
        "/api/inventory/check-existing",
        json={
            "cards": [
                {"card_name": "Pikachu", "set_name": "Paldean Fates", "condition": "NM", "finish": "Reverse Holo"}
            ]
        },
    )
    match = resp.json()["matches"]["Pikachu|Paldean Fates||Reverse Holo|NM|en"]
    assert match["exact_match"]["price"] == 1.99
    assert match["exact_match"]["quantity"] == 3

    # Ask for Normal
    resp = test_client.post(
        "/api/inventory/check-existing",
        json={"cards": [{"card_name": "Pikachu", "set_name": "Paldean Fates", "condition": "NM", "finish": "Normal"}]},
    )
    match = resp.json()["matches"]["Pikachu|Paldean Fates||Normal|NM|en"]
    assert match["exact_match"]["price"] == 0.50
    assert match["exact_match"]["quantity"] == 4
