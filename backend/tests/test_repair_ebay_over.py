"""Tests for the ebay_over repair branch in repair_orphans_flow.

eBay-over mismatches split into two sub-types:
- ``oversell``    → live-verify, then revise eBay DOWN to local stock. When the
  target is 0 (no local copy left) the listing is ENDED, not revised to a
  zombie 0-quantity listing.
- ``under_recorded`` → revise eBay DOWN to local stock too, EXCEPT when local
  available is 0: a real untracked card may exist, so those stay flagged.

A live-verified no-op reconciles the cache to what eBay actually reports so the
phantom mismatch can't re-surface on the next run.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import inventory_service

_RECON = {
    "matched": 0,
    "ebay_over": [],
    "ebay_under": [],
    "total_over_gap": 0,
    "total_under_gap": 0,
}


def _disc(mismatches):
    return {
        "orphans": {"reassignments": [], "unmatched": []},
        "available_mismatches": mismatches,
        "false_ended": [],
        "summary": {"matched_count": 0},
    }


def _patches(disc, get_item_ret, revise_ret=None, end_ret=None):
    """Patch every external collaborator of repair_orphans_flow's qty phase."""
    targets = {m["ebay_item_id"]: m["local_available"] for m in disc["available_mismatches"]}
    reads: dict[str, int] = {}

    async def _get_item(item_id):
        reads[item_id] = reads.get(item_id, 0) + 1
        if reads[item_id] == 1:
            return get_item_ret
        return {**get_item_ret, "quantity_available": targets[item_id]}

    return [
        patch.object(inventory_service, "find_all_discrepancies", MagicMock(return_value=disc)),
        patch.object(inventory_service, "reconcile_with_cache", MagicMock(return_value=_RECON)),
        patch.object(inventory_service, "load_cache", MagicMock(return_value={"items": []})),
        patch.object(inventory_service, "get_item", AsyncMock(side_effect=_get_item)),
        patch.object(
            inventory_service,
            "revise_listing",
            AsyncMock(return_value=revise_ret or {"status": "revised"}),
        ),
        patch.object(
            inventory_service,
            "end_listing",
            AsyncMock(return_value=end_ret or {"item_id": "A", "status": "ended"}),
        ),
        patch.object(inventory_service, "_update_cache_item", MagicMock()),
        patch.object(inventory_service, "_remove_cache_item", MagicMock()),
    ]


async def _run_qty_repair(disc, get_item_ret, revise_ret=None, end_ret=None):
    ctxs = _patches(disc, get_item_ret, revise_ret, end_ret)
    for c in ctxs:
        c.start()
    try:
        result = await inventory_service.repair_orphans_flow({"items": []}, repair_types={"qty"})
        # Capture live mock references before teardown restores the originals, so
        # callers can assert on end_listing / cache helpers after the run.
        mocks = {
            "revise_listing": inventory_service.revise_listing,
            "end_listing": inventory_service.end_listing,
            "_update_cache_item": inventory_service._update_cache_item,
            "_remove_cache_item": inventory_service._remove_cache_item,
        }
        return result, mocks
    finally:
        for c in ctxs:
            c.stop()


async def test_oversell_revises_ebay_down():
    """oversell + eBay still over live → revise DOWN to local available."""
    disc = _disc(
        [
            {
                "ebay_item_id": "A",
                "direction": "ebay_over",
                "subtype": "oversell",
                "local_available": 2,
                "ebay_available": 3,
                "gap": 1,
            }
        ]
    )
    result, mocks = await _run_qty_repair(disc, get_item_ret={"quantity_available": 3, "quantity_sold": 0})
    revise = mocks["revise_listing"]

    revise.assert_awaited_once()
    _, kwargs = revise.call_args
    assert kwargs["quantity"] == 2  # down to local stock
    assert result["ebay_revised"] == 1
    fix = result["available_fixes"][0]
    assert fix["status"] == "revised"
    assert fix["new_ebay_qty"] == 2


async def test_under_recorded_revises_down_when_local_nonzero():
    """under_recorded with local > 0 → revise DOWN to local stock."""
    disc = _disc(
        [
            {
                "ebay_item_id": "B",
                "direction": "ebay_over",
                "subtype": "under_recorded",
                "local_available": 2,
                "ebay_available": 3,
                "gap": 1,
            }
        ]
    )
    result, mocks = await _run_qty_repair(disc, get_item_ret={"quantity_available": 3, "quantity_sold": 0})
    revise = mocks["revise_listing"]

    revise.assert_awaited_once()
    _, kwargs = revise.call_args
    assert kwargs["quantity"] == 2  # down to local stock
    assert result["ebay_revised"] == 1
    assert result["available_fixes"][0]["status"] == "revised"


async def test_under_recorded_zero_local_is_flagged():
    """under_recorded with local 0 → flagged, never revised to 0 (would end the
    listing and a real untracked card might exist)."""
    disc = _disc(
        [
            {
                "ebay_item_id": "B",
                "direction": "ebay_over",
                "subtype": "under_recorded",
                "local_available": 0,
                "ebay_available": 2,
                "gap": 2,
            }
        ]
    )
    result, mocks = await _run_qty_repair(disc, get_item_ret={"quantity_available": 2, "quantity_sold": 0})
    revise = mocks["revise_listing"]

    revise.assert_not_awaited()
    assert result["ebay_revised"] == 0
    assert result["available_fixes"][0]["status"] == "flagged"


async def test_oversell_already_decremented_no_write():
    """oversell but live eBay already matches local (eBay decremented since the
    cache snapshot) → no revise; direction-safe guard never pushes eBay up."""
    disc = _disc(
        [
            {
                "ebay_item_id": "A",
                "direction": "ebay_over",
                "subtype": "oversell",
                "local_available": 2,
                "ebay_available": 3,
                "gap": 1,
            }
        ]
    )
    result, mocks = await _run_qty_repair(disc, get_item_ret={"quantity_available": 2, "quantity_sold": 0})
    revise = mocks["revise_listing"]

    revise.assert_not_awaited()
    assert result["available_fixes"][0]["status"] == "already_matched"
    # Cache self-heals to live truth so this phantom can't re-surface next run.
    mocks["_update_cache_item"].assert_called_once_with("A", quantity=2)


async def test_oversell_zero_local_ends_listing():
    """oversell with local 0 → END the listing (no zombie 0-qty listing)."""
    disc = _disc(
        [
            {
                "ebay_item_id": "A",
                "direction": "ebay_over",
                "subtype": "oversell",
                "local_available": 0,
                "ebay_available": 4,
                "gap": 4,
            }
        ]
    )
    result, mocks = await _run_qty_repair(disc, get_item_ret={"quantity_available": 4, "quantity_sold": 4})
    revise = mocks["revise_listing"]

    revise.assert_not_awaited()
    mocks["end_listing"].assert_awaited_once()
    _, kwargs = mocks["end_listing"].call_args
    assert kwargs["mark_ended"] is False  # don't clobber sold/shipped rows
    assert result["ebay_revised"] == 1
    fix = result["available_fixes"][0]
    assert fix["status"] == "ended"
    assert fix["new_ebay_qty"] == 0


async def test_oversell_zero_local_already_ended_on_ebay():
    """oversell local 0 but eBay already closed it → treat as ended, drop cache."""
    disc = _disc(
        [
            {
                "ebay_item_id": "A",
                "direction": "ebay_over",
                "subtype": "oversell",
                "local_available": 0,
                "ebay_available": 4,
                "gap": 4,
            }
        ]
    )
    result, mocks = await _run_qty_repair(
        disc,
        get_item_ret={"quantity_available": 4, "quantity_sold": 4},
        end_ret={"item_id": "A", "status": "error", "error": "This listing has ended or is no longer available"},
    )

    assert result["available_fixes"][0]["status"] == "ended"
    mocks["_remove_cache_item"].assert_called_once_with("A")


async def test_ebay_under_still_revises_up():
    """Existing ebay_under behaviour is unchanged: revise UP to local."""
    disc = _disc(
        [{"ebay_item_id": "C", "direction": "ebay_under", "local_available": 3, "ebay_available": 1, "gap": 2}]
    )
    result, mocks = await _run_qty_repair(disc, get_item_ret={"quantity_available": 1, "quantity_sold": 0})
    revise = mocks["revise_listing"]

    revise.assert_awaited_once()
    _, kwargs = revise.call_args
    assert kwargs["quantity"] == 3
    assert kwargs["quantity_sold"] == 0  # live sold threaded through to the Trading conversion
    assert result["available_fixes"][0]["status"] == "revised"


async def test_revision_ack_without_live_change_is_an_error():
    """Never clear a mismatch merely because ReviseItem acknowledged it."""
    disc = _disc(
        [{"ebay_item_id": "C", "direction": "ebay_under", "local_available": 3, "ebay_available": 1, "gap": 2}]
    )
    patches = _patches(disc, {"quantity_available": 1, "quantity_sold": 0})
    # Override the normal helper's successful second read: eBay retained 1.
    patches[3] = patch.object(
        inventory_service,
        "get_item",
        AsyncMock(return_value={"quantity_available": 1, "quantity_sold": 0}),
    )
    for ctx in patches:
        ctx.start()
    try:
        result = await inventory_service.repair_orphans_flow({"items": []}, repair_types={"qty"})
        assert result["ebay_revised"] == 0
        assert result["available_fixes"][0]["status"] == "error"
        assert "retained quantity 1" in result["available_fixes"][0]["error"]
    finally:
        for ctx in patches:
            ctx.stop()
