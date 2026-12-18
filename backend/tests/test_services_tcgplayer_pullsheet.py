"""Tests for tcgplayer_pullsheet — result ordering."""

from unittest.mock import patch

from app.services.tcgplayer_pullsheet import parse_pullsheet, process_pullsheet


def test_process_pullsheet_sorts_results_by_natural_location():
    csv = (
        "Product Line,Product Name,Condition,Number,Set,Rarity,"
        "Quantity,Main Photo URL,Set Release Date,SkuId,Order Quantity\n"
        "Pokemon,CardA,NM,1,SetA,R,1,,2024-01-01,SKU-A,ORD-1:1\n"
        "Pokemon,CardB,NM,2,SetB,R,1,,2024-01-01,SKU-B,ORD-1:1\n"
        "Pokemon,CardC,NM,3,SetC,R,1,,2024-01-01,SKU-C,ORD-1:1\n"
        "Orders Contained in Pull Sheet:,ORD-1\n"
    )
    parsed = parse_pullsheet(csv)

    def mock_get_available(sku_id, limit):
        return {
            "SKU-A": [{"id": 1, "storage_location": "tcg1-27-15"}],
            "SKU-B": [{"id": 2, "storage_location": "tcg1-7-77"}],
            "SKU-C": [{"id": 3, "storage_location": "tcg1-3-1"}],
        }.get(sku_id, [])

    with (
        patch("app.services.tcgplayer_pullsheet.get_available_locations", side_effect=mock_get_available),
        patch("app.services.tcgplayer_pullsheet.mark_sold_bulk"),
    ):
        result = process_pullsheet(parsed)

    locs = [item["storage_locations"][0] for item in result["items"] if item["storage_locations"]]
    assert locs == ["tcg1-3-1", "tcg1-7-77", "tcg1-27-15"]


def test_process_pullsheet_unmatched_items_sort_last():
    csv = (
        "Product Line,Product Name,Condition,Number,Set,Rarity,"
        "Quantity,Main Photo URL,Set Release Date,SkuId,Order Quantity\n"
        "Pokemon,CardA,NM,1,SetA,R,1,,2024-01-01,SKU-A,ORD-1:1\n"
        "Pokemon,CardB,NM,2,SetB,R,1,,2024-01-01,SKU-B,ORD-1:1\n"
        "Orders Contained in Pull Sheet:,ORD-1\n"
    )
    parsed = parse_pullsheet(csv)

    def mock_get_available(sku_id, limit):
        return {
            "SKU-A": [{"id": 1, "storage_location": "tcg1-7-77"}],
            "SKU-B": [],
        }.get(sku_id, [])

    with (
        patch("app.services.tcgplayer_pullsheet.get_available_locations", side_effect=mock_get_available),
        patch("app.services.tcgplayer_pullsheet.mark_sold_bulk"),
    ):
        result = process_pullsheet(parsed)

    names = [item["product_name"] for item in result["items"]]
    assert names == ["CardA", "CardB"]
    assert result["items"][0]["status"] == "matched"
    assert result["items"][1]["status"] == "unmatched"
