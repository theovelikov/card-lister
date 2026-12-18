"""A live listing missing from the eBay cache must never be relinked.

The repair flow uses one paginated active-listing snapshot to distinguish live
cache gaps from ended listings. It must fail closed when that snapshot cannot be
loaded, without falling back to one API request per orphan.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import inventory_service


async def _run_flow(disc, available_counts, active_ids=frozenset({"OTHER"}), repair_types=None):
    """Run repair_orphans_flow with every external boundary stubbed out."""
    empty_reconcile = {
        "matched": 0,
        "ebay_over": [],
        "ebay_under": [],
        "total_over_gap": 0,
        "total_under_gap": 0,
    }
    refresh = AsyncMock()
    if active_ids is None:
        refresh.side_effect = RuntimeError("active set unavailable")
    else:
        refresh.return_value = set(active_ids)
    batch = AsyncMock()
    with (
        patch.object(inventory_service, "load_active_ids", return_value=active_ids),
        patch("app.services.ebay_inventory_cache.active_set.refresh_active_ids", refresh),
        patch.object(inventory_service, "find_all_discrepancies", return_value=disc),
        patch.object(inventory_service, "get_items_batch", batch),
        patch.object(inventory_service, "available_counts_by_listing", return_value=available_counts),
        patch.object(inventory_service, "identity_by_listing", return_value={}),
        patch.object(inventory_service, "reassign_listing_rows", return_value=0) as reassign,
        patch.object(inventory_service, "reconcile_with_cache", return_value=empty_reconcile),
        patch.object(inventory_service, "load_cache", return_value={"items": []}),
        patch.object(
            inventory_service,
            "get_item",
            AsyncMock(return_value={"quantity_available": 3, "quantity_sold": 0}),
        ),
        patch.object(inventory_service, "revise_listing", AsyncMock(return_value={"status": "revised"})),
    ):
        result = await inventory_service.repair_orphans_flow({"items": []}, repair_types=repair_types)
    return result, reassign, batch


def _disc(reassignments=(), unmatched=(), mismatches=()):
    return {
        "orphans": {"reassignments": list(reassignments), "unmatched": list(unmatched)},
        "available_mismatches": list(mismatches),
        "false_ended": [],
        "duplicate_slots": [],
        "oversold_orders": [],
        "summary": {},
    }


async def test_still_live_orphan_is_not_relinked():
    """The active-set scan excludes live listings before orphan repair starts."""
    disc = _disc()
    result, reassign, batch = await _run_flow(disc, {"LIVE": 3}, active_ids={"LIVE"})
    reassign.assert_not_called()
    batch.assert_not_awaited()
    assert result["healed_live_orphans"] == []


async def test_dead_orphan_still_relinks(inventory_db_path):
    """A genuinely ended listing keeps the old relink behaviour."""
    disc = _disc(reassignments=[{"old_item_id": "DEAD", "new_item_id": "OTHER", "available_rows": 2}])
    result, reassign, batch = await _run_flow(disc, {"DEAD": 0})
    reassign.assert_called_once()
    batch.assert_not_awaited()
    assert result["healed_live_orphans"] == []


async def test_unreachable_orphan_is_left_alone():
    """If the bulk active-set scan fails, all orphan writes fail closed."""
    disc = _disc(
        reassignments=[{"old_item_id": "UNREACHABLE", "new_item_id": "OTHER", "available_rows": 2}],
        unmatched=[{"ebay_item_id": "ALSO_UNREACHABLE", "title": "t", "available_rows": 1}],
    )
    result, reassign, batch = await _run_flow(disc, {}, active_ids=None)
    reassign.assert_not_called()
    batch.assert_not_awaited()
    assert result["unverified_orphans"] == ["ALSO_UNREACHABLE", "UNREACHABLE"]
    assert result["unmatched"] == []
    assert result["retired_dead_orphans"] == []


async def _run_retire(open_order_row, repair_types=frozenset({"retire_dead"})):
    """Run the flow over one confirmed-dead orphan, stubbing the open-order probe
    and the row write (which opens its own DB connection)."""
    import app.db.inventory_db as inventory_db

    disc = _disc(unmatched=[{"ebay_item_id": "DEAD", "title": "t", "available_rows": 1}])
    with (
        patch.object(inventory_service, "get_inventory_db") as db,
        patch.object(inventory_db, "mark_listing_ended", return_value=1) as mark,
    ):
        db.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = open_order_row
        result, _, _ = await _run_flow(disc, {}, repair_types=repair_types)
    return result, mark


async def test_confirmed_dead_orphan_is_retired_when_asked():
    """eBay positively reported the listing gone and nothing is owed on it, so
    the rows can be retired — but only because the caller asked by name."""
    result, mark = await _run_retire(open_order_row=None)
    assert [r["ebay_item_id"] for r in result["retired_dead_orphans"]] == ["DEAD"]
    assert result["unmatched"] == []
    mark.assert_called_once_with("DEAD")


async def test_the_unattended_audit_never_retires():
    """Every unmatched orphan still holds available stock — that is what makes it
    an orphan. Retiring it hides real cards and drops them out of the relist
    flow, so the nightly run-everything pass must not do it on its own."""
    result, mark = await _run_retire(open_order_row=None, repair_types=None)
    assert result["retired_dead_orphans"] == []
    assert [u["ebay_item_id"] for u in result["unmatched"]] == ["DEAD"]
    mark.assert_not_called()


async def test_dead_orphan_with_an_unshipped_order_is_kept():
    """Retiring those rows would take the card out of the fulfillment views —
    they are the only record of what to pull off the shelf."""
    result, mark = await _run_retire(open_order_row=(1,))
    assert result["retired_dead_orphans"] == []
    assert [u["ebay_item_id"] for u in result["unmatched"]] == ["DEAD"]
    mark.assert_not_called()
