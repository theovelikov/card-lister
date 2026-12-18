"""Pricing eBay-listed Magic against the Card Kingdom buylist."""

from unittest.mock import patch

import pytest

from app.db import cardkingdom_queue_db as queue
from app.db import inventory_db
from app.services import cardkingdom_offers as offers
from tests.cardkingdom_helpers import add_inventory_row, fake_buylist

# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def test_resolves_listed_magic_copies_and_leaves_pokemon_out(inventory_db_path, cardkingdom_card_db):
    add_inventory_row(storage_location="MTG1-1-1")
    add_inventory_row(storage_location="MTG1-1-2", card_name="Gust Walker", card_number="2")
    add_inventory_row(
        storage_location="PKM1-1-1", card_name="Sprigatito", set_name="Scarlet & Violet", card_number="25"
    )

    resolved = offers.sellable_mtg_rows()

    assert {card.id for _, card in resolved} == {"mtg-akr-1-en", "mtg-akr-2-en"}


def test_skips_copies_that_are_not_on_ebay(inventory_db_path, cardkingdom_card_db):
    add_inventory_row(storage_location="MTG1-1-1")
    add_inventory_row(storage_location="MTG1-1-2", ebay_item_id=None)

    assert [row["storage_location"] for row, _ in offers.sellable_mtg_rows()] == ["MTG1-1-1"]


def test_skips_non_english_copies_card_kingdom_will_not_buy(inventory_db_path, cardkingdom_card_db):
    add_inventory_row(storage_location="MTG1-1-1", language="ja")

    assert offers.sellable_mtg_rows() == []


def test_a_slot_queued_from_here_shares_its_key_with_the_review_flow(inventory_db_path, cardkingdom_card_db):
    add_inventory_row(storage_location="MTG1-2-9")
    (row, card) = offers.sellable_mtg_rows()[0]

    from_inventory = queue.queue_key(offers.listing_item_for_row(row, card).model_dump())
    from_review = queue.queue_key({"storage": {"locationLabel": "MTG1-2", "position": 9}})

    assert from_inventory == from_review == "slot:MTG1-2#9"


# ---------------------------------------------------------------------------
# The scan
# ---------------------------------------------------------------------------


@pytest.fixture
def quiet_pricing(tmp_path):
    """Neutralise the network-bound TCGplayer refresh and the eBay cache read.

    Also pins the scan's result cache into tmp_path. The module already sends
    writes to a .pytest.json file under pytest, but a test's fixture shelf has
    no business surviving in the data dir at all.
    """
    from app.services.cache_store import JsonCacheFile

    cache = JsonCacheFile(tmp_path / "cardkingdom_offers_cache.json")
    with (
        patch.object(offers, "enrich_cards", lambda ids, force=False: None),
        patch.object(offers, "load_cache", lambda: None),
        patch.object(offers, "_listing_context", dict),
        patch.object(offers, "_cache_file", lambda: cache),
    ):
        yield


def test_prices_a_buying_card_against_its_tcgplayer_market(inventory_db_path, cardkingdom_card_db, quiet_pricing):
    add_inventory_row(storage_location="MTG1-1-1")

    with patch.object(offers, "validate_buylist", fake_buylist(**{"uuid-angel": {"price_buy": 1.20}})):
        result = offers.run_cardkingdom_offer_scan()

    (item,) = result["items"]
    assert item["ck_cash"] == 1.20
    assert item["market_price"] == 2.00
    assert result["ck_cash_total"] == 1.20
    assert result["total_buying"] == 1


def test_applies_the_condition_schedule_to_a_played_copy(inventory_db_path, cardkingdom_card_db, quiet_pricing):
    add_inventory_row(storage_location="MTG1-1-1", condition="MP")

    with patch.object(offers, "validate_buylist", fake_buylist(**{"uuid-angel": {"price_buy": 10.00}})):
        (item,) = offers.run_cardkingdom_offer_scan()["items"]

    assert item["ck_cash"] == 7.00  # VG, under $15


def test_the_buy_limit_is_spread_across_copies_of_one_printing(inventory_db_path, cardkingdom_card_db, quiet_pricing):
    for position in (1, 2, 3):
        add_inventory_row(storage_location=f"MTG1-1-{position}")

    with patch.object(offers, "validate_buylist", fake_buylist(**{"uuid-angel": {"price_buy": 1.0, "qty_buying": 2}})):
        result = offers.run_cardkingdom_offer_scan()

    assert result["total_buying"] == 2
    assert [item["ck_status"] for item in result["items"]] == ["available", "available", "not_buying"]


def test_a_card_they_are_not_buying_carries_no_offer(inventory_db_path, cardkingdom_card_db, quiet_pricing):
    add_inventory_row(storage_location="MTG1-1-1")

    with patch.object(offers, "validate_buylist", fake_buylist()):
        (item,) = offers.run_cardkingdom_offer_scan()["items"]

    assert item["ck_cash"] is None
    assert item["ck_status"] == "unmatched"


def test_a_variation_is_surfaced_because_the_csv_cannot_express_it(
    inventory_db_path, cardkingdom_card_db, quiet_pricing
):
    add_inventory_row(storage_location="MTG1-1-1")
    product = {"price_buy": 3.0, "variation": "Extended Art"}

    with patch.object(offers, "validate_buylist", fake_buylist(**{"uuid-angel": product})):
        (item,) = offers.run_cardkingdom_offer_scan()["items"]

    assert item["ck_variation"] == "Extended Art"


def test_the_cached_scan_drops_copies_that_have_since_sold(
    inventory_db_path, cardkingdom_card_db, quiet_pricing, tmp_path
):
    add_inventory_row(storage_location="MTG1-1-1")
    add_inventory_row(storage_location="MTG1-1-2", card_name="Gust Walker", card_number="2")

    with patch.object(offers, "validate_buylist", fake_buylist(**{"uuid-angel": {"price_buy": 1.0}})):
        assert offers.run_cardkingdom_offer_scan()["total_scanned"] == 2

    inventory_db.mark_rows_ended([row["id"] for row in inventory_db.get_all_locations()][:1])
    cached = offers.load_cached_offers()

    assert [item["storage_location"] for item in cached["items"]] == ["MTG1-1-2"]
    assert cached["total_scanned"] == 1
