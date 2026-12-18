"""Tests for enrich_orders_with_locations copying structured card fields
from the matched inventory row onto order line items (used by the eBay pull sheet)."""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.inventory_service import enrich_orders_with_locations


def _matched_row():
    return {
        "id": 7,
        "ebay_item_id": "ITEM1",
        "storage_location": "TCG1-2-3",
        "image_url": "http://img/1.jpg",
        "card_name": "Charizard",
        "set_name": "Base Set",
        "card_number": "4/102",
        "condition": "NM",
        "finish": "Holo",
    }


def test_sku_is_not_offered_as_a_location_once_that_slot_shipped():
    """A listing's SKU is the slot of the copy that seeded it. Once that card has
    shipped, printing it on the pull sheet sends you to an empty slot."""
    orders = [
        {
            "order_id": "O3",
            "status": "SHIPPED",
            "line_items": [{"item_id": "ITEM1", "sku": "Box4-7-6", "quantity": 3, "title": "Togepi ..."}],
        }
    ]
    with (
        patch("app.services.inventory_service.get_locations_by_orders_batch", return_value={}),
        patch("app.services.inventory_service.storage_stock_status", return_value={"Box4-7-6": False}),
    ):
        enrich_orders_with_locations(orders)

    li = orders[0]["line_items"][0]
    assert li["storage_location"] is None
    assert li["storage_locations"] == []
    assert li["location_unresolved"] is True


def test_sku_still_used_when_the_slot_is_untracked_or_stocked():
    orders = [
        {
            "order_id": "O4",
            "status": "AWAITING_SHIPMENT",
            "line_items": [
                {"item_id": "A", "sku": "Box1-1-1", "quantity": 1, "title": "untracked"},
                {"item_id": "B", "sku": "Box2-2-2", "quantity": 1, "title": "stocked"},
            ],
        }
    ]
    with (
        patch("app.services.inventory_service.get_locations_by_orders_batch", return_value={}),
        patch("app.services.inventory_service.storage_stock_status", return_value={"Box2-2-2": True}),
    ):
        enrich_orders_with_locations(orders)

    assert orders[0]["line_items"][0]["storage_location"] == "Box1-1-1"
    assert orders[0]["line_items"][1]["storage_location"] == "Box2-2-2"


def test_partial_attribution_is_flagged_unresolved():
    """Two rows resolved for a qty-3 line: the chips must not read as the full pull."""
    rows = [_matched_row(), _matched_row() | {"id": 8, "storage_location": "TCG1-2-4"}]
    orders = [
        {
            "order_id": "O5",
            "status": "AWAITING_SHIPMENT",
            "line_items": [{"item_id": "ITEM1", "sku": "TCG1-2-3", "quantity": 3, "title": "Charizard ..."}],
        }
    ]
    with (
        patch("app.services.inventory_service.get_locations_by_orders_batch", return_value={"O5": rows}),
        patch("app.services.inventory_service.storage_stock_status", return_value={}),
    ):
        enrich_orders_with_locations(orders)

    li = orders[0]["line_items"][0]
    assert li["storage_locations"] == ["TCG1-2-3", "TCG1-2-4"]
    assert li["location_unresolved"] is True


def test_matched_line_item_gets_card_fields():
    orders = [
        {
            "order_id": "O1",
            "status": "AWAITING_SHIPMENT",
            "line_items": [{"item_id": "ITEM1", "sku": "TCG1-2-3", "quantity": 1, "title": "Pokemon Charizard ..."}],
        }
    ]
    with (
        patch(
            "app.services.inventory_service.get_locations_by_orders_batch",
            return_value={"O1": [_matched_row()]},
        ),
        patch("app.services.inventory_service.storage_stock_status", return_value={}),
    ):
        enrich_orders_with_locations(orders)

    li = orders[0]["line_items"][0]
    assert li["card_name"] == "Charizard"
    assert li["set_name"] == "Base Set"
    assert li["card_number"] == "4/102"
    assert li["condition"] == "NM"
    assert li["finish"] == "Holo"
    assert li["storage_location"] == "TCG1-2-3"
    assert li["auto_sold"] is True


def test_blank_row_image_comes_from_the_ebay_cache():
    """A row published without an image still prints a thumbnail, and gets healed."""
    row = _matched_row() | {"image_url": ""}
    orders = [
        {
            "order_id": "O1",
            "status": "AWAITING_SHIPMENT",
            "line_items": [{"item_id": "ITEM1", "sku": "TCG1-2-3", "quantity": 1, "title": "Pokemon Charizard ..."}],
        }
    ]
    with (
        patch(
            "app.services.inventory_service.get_locations_by_orders_batch",
            return_value={"O1": [row]},
        ),
        patch(
            "app.services.inventory_service.load_cache",
            return_value={"items": [{"item_id": "ITEM1", "image_url": "http://img/cached.jpg"}]},
        ),
        patch("app.services.inventory_service.backfill_image_urls") as mock_backfill,
        patch("app.services.inventory_service.storage_stock_status", return_value={}),
    ):
        enrich_orders_with_locations(orders)

    assert orders[0]["line_items"][0]["image_url"] == "http://img/cached.jpg"
    mock_backfill.assert_called_once_with({"ITEM1": "http://img/cached.jpg"})


def test_unmatched_line_item_gets_empty_card_fields():
    orders = [
        {
            "order_id": "O2",
            "status": "AWAITING_SHIPMENT",
            "line_items": [{"item_id": "NOPE", "sku": "PKMN-1", "quantity": 1, "title": "Pokemon Mystery ..."}],
        }
    ]
    with (
        patch(
            "app.services.inventory_service.get_locations_by_orders_batch",
            return_value={},
        ),
        patch("app.services.inventory_service.storage_stock_status", return_value={}),
    ):
        enrich_orders_with_locations(orders)

    li = orders[0]["line_items"][0]
    for key in ("card_name", "set_name", "card_number", "condition", "finish"):
        assert li[key] == ""
    assert li["auto_sold"] is False
