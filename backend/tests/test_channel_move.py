"""Tests for cross-channel moves (eBay <-> TCGplayer) in channel_move.

Uses temp SQLite DBs (monkeypatched paths) so row-state transitions are
verified for real, and mocks the eBay API services + the TCGplayer SKU catalog
so the tests don't depend on network access or the bundled catalog contents.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import inventory_db, tcgplayer_db
from app.models.card import Card
from app.services import channel_move


@pytest.fixture
def temp_dbs(tmp_path, monkeypatch):
    """Point both inventory DBs at fresh temp files and create their schemas."""
    monkeypatch.setattr(inventory_db.connection, "INVENTORY_DB_PATH", tmp_path / "inventory.db")
    monkeypatch.setattr(tcgplayer_db, "TCGPLAYER_DB_PATH", tmp_path / "tcgplayer.db")
    inventory_db.init_inventory_db()
    tcgplayer_db.init_tcgplayer_db()
    yield


def _fake_sku_db(by_id):
    class _DB:
        pass

    db = _DB()
    db.by_id = by_id
    return db


def _add_ebay_row(item_id, storage, **kw):
    return inventory_db.add_location(
        ebay_item_id=item_id,
        storage_location=storage,
        card_name=kw.get("card_name", "Pikachu"),
        set_name=kw.get("set_name", "Base Set"),
        card_number=kw.get("card_number", "58/102"),
        condition=kw.get("condition", "NM"),
        finish=kw.get("finish", "Normal"),
    )


def _fake_card():
    return Card(id="c1", name="Pikachu", number="58/102", set_id="base1", set_name="Base Set")


# ---------------------------------------------------------------------------
# eBay -> TCGplayer
# ---------------------------------------------------------------------------


async def test_ebay_to_tcg_partial_revises_down(temp_dbs):
    """Move 1 of a qty-2 listing → eBay revises to 1, TCG row created, eBay row ended."""
    id1 = _add_ebay_row("A", "Box1-1")
    _add_ebay_row("A", "Box1-2")

    revise = AsyncMock(return_value={"status": "revised"})
    end = AsyncMock(return_value={"status": "ended"})
    with (
        patch.object(channel_move, "find_sku_for_finish", return_value="SKU123"),
        patch.object(channel_move, "_get_sku_db", return_value=_fake_sku_db({"SKU123": {"TCGplayer Id": "SKU123"}})),
        patch.object(channel_move, "revise_listing", revise),
        patch.object(channel_move, "end_listing", end),
    ):
        result = await channel_move.move_ebay_to_tcg([id1])

    assert result["moved"] == 1
    # eBay listing revised down to the 1 remaining copy; not ended.
    revise.assert_awaited_once()
    assert revise.call_args.kwargs["quantity"] == 1
    end.assert_not_awaited()

    # Moved eBay row is ended; the other stays available.
    assert inventory_db.get_location_by_id(id1)["status"] == "ended"
    # TCG row created at the same slot.
    tcg = tcgplayer_db.get_all_locations()
    assert len(tcg) == 1
    assert tcg[0]["storage_location"] == "Box1-1"
    assert tcg[0]["tcgplayer_sku_id"] == "SKU123"
    assert tcg[0]["status"] == "available"
    # Add CSV carries the SKU with a positive quantity.
    assert "SKU123" in result["add_csv"]
    # Invariant: no storage_location is available on both DBs.
    ebay_avail = {r["storage_location"] for r in inventory_db.get_all_locations() if r["status"] == "available"}
    tcg_avail = {r["storage_location"] for r in tcg if r["status"] == "available"}
    assert ebay_avail.isdisjoint(tcg_avail)


async def test_ebay_to_tcg_last_copy_ends_listing(temp_dbs):
    """Moving the only available copy ends the eBay listing."""
    id1 = _add_ebay_row("A", "Box1-1")

    revise = AsyncMock(return_value={"status": "revised"})
    end = AsyncMock(return_value={"status": "ended"})
    with (
        patch.object(channel_move, "find_sku_for_finish", return_value="SKU123"),
        patch.object(channel_move, "_get_sku_db", return_value=_fake_sku_db({"SKU123": {"TCGplayer Id": "SKU123"}})),
        patch.object(channel_move, "revise_listing", revise),
        patch.object(channel_move, "end_listing", end),
    ):
        await channel_move.move_ebay_to_tcg([id1])

    end.assert_awaited_once_with("A")
    revise.assert_not_awaited()


async def test_ebay_to_tcg_no_sku_match_blocks(temp_dbs):
    """A card with no TCGplayer SKU is not moved or stranded — reported as unmatched."""
    id1 = _add_ebay_row("A", "Box1-1")

    with (
        patch.object(channel_move, "find_sku_for_finish", return_value=None),
        patch.object(channel_move, "revise_listing", AsyncMock()),
        patch.object(channel_move, "end_listing", AsyncMock()),
    ):
        result = await channel_move.move_ebay_to_tcg([id1])

    assert result["moved"] == 0
    assert len(result["unmatched"]) == 1
    assert inventory_db.get_location_by_id(id1)["status"] == "available"
    assert tcgplayer_db.get_all_locations() == []


# ---------------------------------------------------------------------------
# TCGplayer -> eBay (confirm-gate)
# ---------------------------------------------------------------------------


def _stage_tcg_move(images=None):
    tcg_id = tcgplayer_db.add_location(
        tcgplayer_sku_id="S1",
        storage_location="Box2-1",
        card_name="Pikachu",
        set_name="Base Set",
        card_number="58/102",
        condition="NM",
        finish="Normal",
    )
    with patch.object(channel_move, "generate_correction_csv", return_value="REMOVAL_CSV"):
        result = channel_move.initiate_tcg_to_ebay([tcg_id], images or {"Box2-1": ["http://img/1.jpg"]})
    return tcg_id, result


async def test_initiate_tcg_to_ebay_stages_without_publishing(temp_dbs):
    tcg_id, result = _stage_tcg_move()

    assert result["status"] == "awaiting_confirmation"
    assert result["staged"] == 1
    assert result["removal_csv"] == "REMOVAL_CSV"
    # Row staged, not deleted, not yet available-elsewhere.
    assert tcgplayer_db.get_location_by_id(tcg_id)["status"] == "pending_move"
    # No eBay rows created at initiate time.
    assert inventory_db.get_all_locations() == []
    # Move recorded as open.
    open_moves = channel_move.list_open_moves()
    assert len(open_moves) == 1
    assert open_moves[0]["direction"] == "tcg_to_ebay"


async def test_initiate_falls_back_to_scan_photo(temp_dbs):
    """Slots without an uploaded image inherit the original session scan."""
    tcg_id = tcgplayer_db.add_location(
        tcgplayer_sku_id="S1",
        storage_location="Box2-1",
        card_name="Pikachu",
        set_name="Base Set",
        card_number="58/102",
        condition="NM",
        finish="Normal",
    )

    def fake_preview(location, side="front"):
        if location == "Box2-1" and side == "front":
            return "/uploads/scan/Box2-1.jpg"
        return None  # no back side

    with (
        patch.object(channel_move, "generate_correction_csv", return_value="REMOVAL_CSV"),
        patch.object(channel_move.scan_preview_index, "get_preview", side_effect=fake_preview),
    ):
        result = channel_move.initiate_tcg_to_ebay([tcg_id], {})  # no uploaded image

    move = inventory_db.get_channel_move(result["move_id"])
    assert move["images"]["Box2-1"] == ["/uploads/scan/Box2-1.jpg"]


async def test_initiate_uploaded_image_wins_over_scan(temp_dbs):
    """A manually uploaded photo is not overwritten by the scan fallback."""
    tcg_id = tcgplayer_db.add_location(
        tcgplayer_sku_id="S1",
        storage_location="Box2-1",
        card_name="Pikachu",
        set_name="Base Set",
        card_number="58/102",
        condition="NM",
        finish="Normal",
    )
    get_preview = patch.object(channel_move.scan_preview_index, "get_preview", return_value="/uploads/scan/x.jpg")
    with patch.object(channel_move, "generate_correction_csv", return_value="REMOVAL_CSV"), get_preview as gp:
        result = channel_move.initiate_tcg_to_ebay([tcg_id], {"Box2-1": ["http://img/up.jpg"]})

    move = inventory_db.get_channel_move(result["move_id"])
    assert move["images"]["Box2-1"] == ["http://img/up.jpg"]
    gp.assert_not_called()  # upload present -> no scan lookup


async def test_confirm_tcg_to_ebay_publishes_and_deletes(temp_dbs):
    tcg_id, init = _stage_tcg_move()
    move_id = init["move_id"]

    publish = AsyncMock(return_value={"published": 1, "updated_existing": 0, "errors": 0, "results": []})
    with (
        patch.object(channel_move, "_lookup_card", return_value=_fake_card()),
        patch.object(channel_move, "compute_listing_price", return_value=1.23),
        patch.object(channel_move, "bulk_publish", publish),
    ):
        result = await channel_move.confirm_move(move_id)

    assert result["status"] == "completed"
    assert result["published"] == 1
    publish.assert_awaited_once()
    items = publish.call_args.args[0]
    assert len(items) == 1
    assert items[0].custom_label == "Box2-1"
    assert items[0].condition == "NM"
    assert items[0].image_urls == ["http://img/1.jpg"]
    assert items[0].price == 1.23
    # Staged TCG row deleted; move completed.
    assert tcgplayer_db.get_location_by_id(tcg_id) is None
    assert inventory_db.get_channel_move(move_id)["status"] == "completed"


async def test_confirm_is_idempotent(temp_dbs):
    _, init = _stage_tcg_move()
    move_id = init["move_id"]

    publish = AsyncMock(return_value={"published": 1, "updated_existing": 0, "errors": 0, "results": []})
    with (
        patch.object(channel_move, "_lookup_card", return_value=_fake_card()),
        patch.object(channel_move, "compute_listing_price", return_value=1.0),
        patch.object(channel_move, "bulk_publish", publish),
    ):
        await channel_move.confirm_move(move_id)
        second = await channel_move.confirm_move(move_id)

    assert second.get("already") is True
    publish.assert_awaited_once()  # not published twice


async def test_confirm_partial_failure_only_removes_confirmed_row_and_retries_pending(temp_dbs):
    first_id = tcgplayer_db.add_location(
        tcgplayer_sku_id="S1",
        storage_location="Box2-1",
        card_name="Pikachu",
        set_name="Base Set",
        card_number="58/102",
        condition="NM",
        finish="Normal",
    )
    second_id = tcgplayer_db.add_location(
        tcgplayer_sku_id="S2",
        storage_location="Box2-2",
        card_name="Pikachu",
        set_name="Base Set",
        card_number="58/102",
        condition="NM",
        finish="Normal",
    )
    with patch.object(channel_move, "generate_correction_csv", return_value="REMOVAL_CSV"):
        init = channel_move.initiate_tcg_to_ebay([first_id, second_id], {})

    publish = AsyncMock(
        side_effect=[
            {
                "published": 1,
                "updated_existing": 0,
                "errors": 0,
                "results": [{"status": "published", "listing_id": "E1"}],
            },
            {
                "published": 0,
                "updated_existing": 0,
                "errors": 1,
                "results": [{"status": "error", "error": "temporary"}],
            },
            {
                "published": 1,
                "updated_existing": 0,
                "errors": 0,
                "results": [{"status": "published", "listing_id": "E2"}],
            },
        ]
    )
    with (
        patch.object(channel_move, "_lookup_card", return_value=_fake_card()),
        patch.object(channel_move, "compute_listing_price", return_value=1.0),
        patch.object(channel_move, "bulk_publish", publish),
    ):
        partial = await channel_move.confirm_move(init["move_id"])
        completed = await channel_move.confirm_move(init["move_id"])

    assert partial["status"] == "partial"
    assert partial["completed"] == 1
    assert partial["pending"] == 1
    assert inventory_db.get_channel_move(init["move_id"])["status"] == "completed"
    assert completed["status"] == "completed"
    assert tcgplayer_db.get_location_by_id(first_id) is None
    assert tcgplayer_db.get_location_by_id(second_id) is None
    assert publish.await_count == 3  # successful first row was not republished


async def test_confirm_publish_exception_leaves_row_staged(temp_dbs):
    tcg_id, init = _stage_tcg_move()

    with (
        patch.object(channel_move, "_lookup_card", return_value=_fake_card()),
        patch.object(channel_move, "compute_listing_price", return_value=1.0),
        patch.object(channel_move, "bulk_publish", AsyncMock(side_effect=RuntimeError("timeout"))),
    ):
        result = await channel_move.confirm_move(init["move_id"])

    assert result["status"] == "partial"
    assert result["completed"] == 0
    assert result["pending"] == 1
    assert tcgplayer_db.get_location_by_id(tcg_id)["status"] == "pending_move"
    assert inventory_db.get_channel_move(init["move_id"])["status"] == "awaiting_confirmation"


async def test_confirm_unmatched_card_reverts_row(temp_dbs):
    """If no card matches in cards.db, nothing publishes and the row reverts."""
    tcg_id, init = _stage_tcg_move()
    move_id = init["move_id"]

    with (
        patch.object(channel_move, "_lookup_card", return_value=None),
        patch.object(channel_move, "bulk_publish", AsyncMock()) as publish,
    ):
        result = await channel_move.confirm_move(move_id)

    assert result["status"] == "error"
    assert result["error"] == "no_cards_matched"
    publish.assert_not_awaited()
    # Row stays staged (move still open for the user to cancel).
    assert tcgplayer_db.get_location_by_id(tcg_id)["status"] == "pending_move"


async def test_cancel_reverts_pending_rows(temp_dbs):
    tcg_id, init = _stage_tcg_move()
    move_id = init["move_id"]

    result = channel_move.cancel_move(move_id)

    assert result["status"] == "cancelled"
    assert tcgplayer_db.get_location_by_id(tcg_id)["status"] == "available"
    assert inventory_db.get_channel_move(move_id)["status"] == "cancelled"


async def test_reinitiate_on_open_move_is_skipped(temp_dbs):
    """A storage_location already in an open move can't be staged again."""
    _stage_tcg_move()
    # A second TCG row at the SAME slot, then try to move it while the first is open.
    dup_id = tcgplayer_db.add_location(
        tcgplayer_sku_id="S1", storage_location="Box2-1", card_name="Pikachu", set_name="Base Set"
    )
    with patch.object(channel_move, "generate_correction_csv", return_value="X"):
        result = channel_move.initiate_tcg_to_ebay([dup_id], {})

    assert result["staged"] == 0
    assert result["skipped"][0]["reason"] == "in_open_move"
