"""Staging and confirming a Card Kingdom sell order.

The property that matters most here is the confirm gate: initiating an order
must leave every listing live, because Card Kingdom's importer only reveals
what it will really take after the CSV is uploaded.
"""

from dataclasses import dataclass
from unittest.mock import AsyncMock, patch

import pytest

from app.db import cardkingdom_queue_db as queue
from app.db import cardkingdom_sell_db, inventory_db
from app.services import cardkingdom_sell as sell
from tests.cardkingdom_helpers import ANGEL_QUEUE_ITEM, add_inventory_row, fake_buylist


@dataclass
class _Takedown:
    ok: bool = True
    detail: str = "ended"


@pytest.fixture
def ebay():
    """Stand in for the live eBay takedown; records the slots it was given."""
    with patch.object(sell, "EbayAdapter") as adapter:
        adapter.return_value.take_down = AsyncMock(return_value=_Takedown())
        yield adapter.return_value.take_down


def _stage(slots, **products):
    with patch.object(sell, "validate_buylist", fake_buylist(**products)):
        return sell.initiate_sell(slots)


# ---------------------------------------------------------------------------
# Initiate
# ---------------------------------------------------------------------------


def test_staging_an_order_builds_a_csv_and_leaves_ebay_alone(inventory_db_path, cardkingdom_card_db, ebay):
    add_inventory_row(storage_location="MTG1-1-1")

    result = _stage(["MTG1-1-1"], **{"uuid-angel": {"price_buy": 1.50}})

    order = result["order"]
    assert order["status"] == cardkingdom_sell_db.STATUS_AWAITING
    assert order["storage_locations"] == ["MTG1-1-1"]
    assert order["estimated_cash"] == 1.50
    assert "Angel of Sanctions,Amonkhet Remastered,FALSE,1" in order["csv_content"]
    ebay.assert_not_awaited()
    assert inventory_db.get_all_locations(status="available")


def test_cards_they_will_not_buy_are_rejected_rather_than_shipped(inventory_db_path, cardkingdom_card_db, ebay):
    add_inventory_row(storage_location="MTG1-1-1")
    add_inventory_row(storage_location="MTG1-1-2", card_name="Gust Walker", card_number="2")

    result = _stage(["MTG1-1-1", "MTG1-1-2"], **{"uuid-angel": {"price_buy": 1.50}})

    assert [entry["storage_location"] for entry in result["accepted"]] == ["MTG1-1-1"]
    assert [entry["storage_location"] for entry in result["rejected"]] == ["MTG1-1-2"]
    assert result["order"]["storage_locations"] == ["MTG1-1-1"]


def test_multiple_copies_of_one_printing_become_one_csv_line(inventory_db_path, cardkingdom_card_db, ebay):
    for position in (1, 2, 3):
        add_inventory_row(storage_location=f"MTG1-1-{position}")

    order = _stage([f"MTG1-1-{p}" for p in (1, 2, 3)], **{"uuid-angel": {"price_buy": 1.0}})["order"]

    assert order["card_count"] == 3
    assert order["line_count"] == 1
    assert "Angel of Sanctions,Amonkhet Remastered,FALSE,3" in order["csv_content"]


def test_an_order_nobody_is_buying_is_refused(inventory_db_path, cardkingdom_card_db, ebay):
    add_inventory_row(storage_location="MTG1-1-1")

    with pytest.raises(sell.SellOrderError, match="isn't buying"):
        _stage(["MTG1-1-1"])


def test_a_slot_that_already_sold_cannot_be_staged(inventory_db_path, cardkingdom_card_db, ebay):
    add_inventory_row(storage_location="MTG1-1-1")
    inventory_db.mark_rows_ended([row["id"] for row in inventory_db.get_all_locations()])

    with pytest.raises(sell.SellOrderError, match="still available"):
        _stage(["MTG1-1-1"], **{"uuid-angel": {"price_buy": 1.50}})


# ---------------------------------------------------------------------------
# Confirm
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_confirming_takes_every_staged_copy_off_ebay(inventory_db_path, cardkingdom_card_db, ebay):
    add_inventory_row(storage_location="MTG1-1-1")
    add_inventory_row(storage_location="MTG1-1-2", card_name="Gust Walker", card_number="2")
    products = {"uuid-angel": {"price_buy": 1.5}, "uuid-gust": {"price_buy": 0.4}}
    order = _stage(["MTG1-1-1", "MTG1-1-2"], **products)["order"]

    result = await sell.confirm_sell(order["order_id"])

    assert [call.args[0] for call in ebay.await_args_list] == ["MTG1-1-1", "MTG1-1-2"]
    assert result["ended"] == 2
    assert result["order"]["status"] == cardkingdom_sell_db.STATUS_COMPLETED


@pytest.mark.asyncio
async def test_confirming_a_subset_leaves_the_refused_cards_listed(inventory_db_path, cardkingdom_card_db, ebay):
    add_inventory_row(storage_location="MTG1-1-1")
    add_inventory_row(storage_location="MTG1-1-2", card_name="Gust Walker", card_number="2")
    products = {"uuid-angel": {"price_buy": 1.5}, "uuid-gust": {"price_buy": 0.4}}
    order = _stage(["MTG1-1-1", "MTG1-1-2"], **products)["order"]

    result = await sell.confirm_sell(order["order_id"], ["MTG1-1-1"])

    assert [call.args[0] for call in ebay.await_args_list] == ["MTG1-1-1"]
    assert result["order"]["accepted_locations"] == ["MTG1-1-1"]


@pytest.mark.asyncio
async def test_confirming_clears_exactly_those_cards_from_the_pull_queue(inventory_db_path, cardkingdom_card_db, ebay):
    add_inventory_row(storage_location="MTG1-1-1")
    add_inventory_row(storage_location="MTG1-1-2", card_name="Gust Walker", card_number="2")
    from app.services.cardkingdom_offers import listing_item_for_row, sellable_mtg_rows

    queue.add_items([listing_item_for_row(row, card).model_dump() for row, card in sellable_mtg_rows()])
    products = {"uuid-angel": {"price_buy": 1.5}, "uuid-gust": {"price_buy": 0.4}}
    order = _stage(["MTG1-1-1", "MTG1-1-2"], **products)["order"]

    await sell.confirm_sell(order["order_id"], ["MTG1-1-1"])

    assert [row["storage_label"] for row in queue.list_items()] == ["MTG1-1 #2"]


@pytest.mark.asyncio
async def test_a_failed_takedown_is_reported_without_stopping_the_rest(inventory_db_path, cardkingdom_card_db, ebay):
    add_inventory_row(storage_location="MTG1-1-1")
    add_inventory_row(storage_location="MTG1-1-2", card_name="Gust Walker", card_number="2")
    ebay.side_effect = [_Takedown(ok=False, detail="eBay said no"), _Takedown()]
    products = {"uuid-angel": {"price_buy": 1.5}, "uuid-gust": {"price_buy": 0.4}}
    order = _stage(["MTG1-1-1", "MTG1-1-2"], **products)["order"]

    result = await sell.confirm_sell(order["order_id"])

    assert result["ended"] == 1
    assert result["failed"] == ["MTG1-1-1"]
    assert "MTG1-1-1" in result["order"]["error"]


@pytest.mark.asyncio
async def test_an_order_cannot_be_confirmed_twice(inventory_db_path, cardkingdom_card_db, ebay):
    add_inventory_row(storage_location="MTG1-1-1")
    order = _stage(["MTG1-1-1"], **{"uuid-angel": {"price_buy": 1.5}})["order"]
    await sell.confirm_sell(order["order_id"])

    with pytest.raises(sell.SellOrderError, match="already completed"):
        await sell.confirm_sell(order["order_id"])


# ---------------------------------------------------------------------------
# Cancel
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancelling_changes_nothing_but_the_order(inventory_db_path, cardkingdom_card_db, ebay):
    add_inventory_row(storage_location="MTG1-1-1")
    order = _stage(["MTG1-1-1"], **{"uuid-angel": {"price_buy": 1.5}})["order"]

    result = sell.cancel_sell(order["order_id"])

    assert result["order"]["status"] == cardkingdom_sell_db.STATUS_CANCELLED
    ebay.assert_not_awaited()
    assert [row["storage_location"] for row in inventory_db.get_all_locations(status="available")] == ["MTG1-1-1"]
    assert sell.open_sell_orders() == []


# ---------------------------------------------------------------------------
# Cards queued from Review, never listed on eBay
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_confirming_an_unlisted_card_is_harmless(inventory_db_path, cardkingdom_card_db, ebay):
    queue.add_items([{**ANGEL_QUEUE_ITEM, "storage": {"locationLabel": "MTG9-9", "position": 4}}])
    order = _stage(["MTG9-9-4"], **{"uuid-angel": {"price_buy": 2.0}})["order"]

    result = await sell.confirm_sell(order["order_id"])

    assert result["ended"] == 1
    assert queue.list_items() == []
