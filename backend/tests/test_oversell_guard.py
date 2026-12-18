"""Tests for the cross-channel oversell guard fan-out.

A single physical raw card (one storage_location) listed on two channels must
come down on the other channel the instant it sells on one — live for API
channels (eBay), staged + removal-CSV for file channels (TCGplayer). Uses temp
DBs and mocks the eBay API + the TCGplayer correction-CSV builder.
"""

from unittest.mock import AsyncMock, patch

from app.db import inventory_db, tcgplayer_db
from app.db.inventory_db import add_location, get_available_location_by_storage
from app.services import channel_move
from app.services.oversell_guard import fan_out_takedowns, run_oversell_audit


async def test_ebay_sale_stages_tcg_removal(inventory_db_path, tcgplayer_db_path):
    """Card sold on eBay -> its TCGplayer copy is staged for removal + a CSV task."""
    eid = add_location(ebay_item_id="E1", storage_location="Box1-1")
    inventory_db.mark_sold(eid, "ORDER1")  # eBay reports it sold
    trow = tcgplayer_db.add_location(tcgplayer_sku_id="S1", storage_location="Box1-1")

    with patch("app.services.tcgplayer_export.generate_correction_csv", return_value="REMOVAL_CSV"):
        results = await fan_out_takedowns("ebay", ["Box1-1"])

    assert len(results) == 1 and results[0].platform == "tcgplayer" and not results[0].automatic
    assert tcgplayer_db.get_location_by_id(trow)["status"] == "pending_move"
    moves = inventory_db.get_channel_moves(status="awaiting_confirmation")
    assert [m["direction"] for m in moves] == ["oversell_removal"]
    assert moves[0]["removal_csv"] == "REMOVAL_CSV"
    # No conflict remains: TCG is now 'pending', not 'listed'.
    assert await run_oversell_audit() == []


async def test_tcg_sale_takes_down_ebay_live(inventory_db_path, tcgplayer_db_path):
    """Card sold on TCGplayer -> its eBay listing is ended live (last copy)."""
    add_location(ebay_item_id="E1", storage_location="Box1-1")
    trow = tcgplayer_db.add_location(tcgplayer_sku_id="S1", storage_location="Box1-1")
    tcgplayer_db.mark_sold(trow, "TCGORDER1")

    revise = AsyncMock(return_value={"status": "revised"})
    end = AsyncMock(return_value={"status": "ended"})
    with (
        patch("app.services.ebay_trading_revise.revise_listing", revise),
        patch("app.services.ebay_trading_listings.end_listing", end),
    ):
        results = await fan_out_takedowns("tcgplayer", ["Box1-1"])

    assert len(results) == 1 and results[0].platform == "ebay" and results[0].automatic
    end.assert_awaited_once_with("E1")  # only copy -> end the listing
    assert get_available_location_by_storage("Box1-1") is None
    assert await run_oversell_audit() == []


async def test_no_other_channel_is_noop(inventory_db_path, tcgplayer_db_path):
    eid = add_location(ebay_item_id="E1", storage_location="Box1-1")
    inventory_db.mark_sold(eid, "ORDER1")
    results = await fan_out_takedowns("ebay", ["Box1-1"])
    assert results == []


async def test_confirm_oversell_removal_deletes_staged_row(inventory_db_path, tcgplayer_db_path):
    trow = tcgplayer_db.add_location(tcgplayer_sku_id="S1", storage_location="Box1-1")
    tcgplayer_db.mark_pending_move([trow])
    move_id = inventory_db.insert_channel_move(
        direction="oversell_removal",
        status="awaiting_confirmation",
        storage_locations=["Box1-1"],
        tcg_row_ids=[trow],
        removal_csv="REMOVAL_CSV",
    )

    res = await channel_move.confirm_move(move_id)
    assert res["status"] == "completed" and res["removed"] == 1
    assert tcgplayer_db.get_location_by_id(trow) is None  # genuinely gone
