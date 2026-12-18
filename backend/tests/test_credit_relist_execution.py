"""Relist queue execution stops when eBay reports an exhausted call quota."""

from unittest.mock import AsyncMock, patch

from app.services.listing_credits.relist_job import run_credit_relist
from app.services.listing_credits.settings import CreditSettings


async def test_quota_error_defers_the_rest_of_the_queue(inventory_db_path):
    queue = [
        {
            "item_id": f"ended-{index}",
            "ended_at": f"2026-09-01T00:00:0{index}+00:00",
            "row_ids": [index],
            "price": 2.0,
            "relist_deadline": None,
        }
        for index in range(5)
    ]
    status = {
        "cycle": "2026-09",
        "cycle_start": "2026-09-01T00:00:00+00:00",
        "cycle_end": "2026-10-01T00:00:00+00:00",
        "cap": 11_000,
        "reserve": 0,
        "projected_total": 10_000,
        "projected_renewals_total": 10_000,
    }
    relist = AsyncMock(
        return_value={
            "ended_item_id": "ended-0",
            "status": "error",
            "error": "Call usage limit has been reached.",
        }
    )

    with (
        patch("app.services.listing_credits.relist_job.credit_status", return_value=status),
        patch("app.db.credits_db.expire_pending_relists", return_value=0),
        patch("app.db.credits_db.pending_relists", return_value=queue),
        patch("app.db.credits_db.mark_relist_failed") as mark_failed,
        patch("app.services.listing_credits.relist_job.relist_and_migrate", relist),
    ):
        result = await run_credit_relist(
            settings=CreditSettings(reserve=0, max_relists_per_run=100),
        )

    assert relist.await_count <= 3
    assert result["relisted"] == 0
    assert result["deferred"] >= 2
    assert "left untouched" in result["reason"]
    # A quota outage says nothing about the listing, so no row burns a retry.
    assert mark_failed.call_count == 0


def test_queue_rows_whose_cards_moved_or_sold_are_closed(inventory_db_path):
    from app.db import credits_db
    from app.db.inventory_db import get_inventory_db

    with get_inventory_db() as conn:
        conn.executemany(
            "INSERT INTO inventory (id, ebay_item_id, title, status, storage_location) VALUES (?, ?, ?, ?, 'Box ' || ?)",
            [
                (1, "live-new", "Goblin Wizardry", "available", 1),  # relisted by a path the queue never heard about
                (2, "live-new", "Goblin Wizardry (2)", "available", 2),
                (3, "ended-sold", "Sold Card", "sold", 3),
                (4, "ended-waiting", "Waiting Card", "available", 4),
            ],
        )
    credits_db.add_pending_relists(
        [
            {"item_id": "ended-moved", "ended_at": "2026-09-20T00:00:00+00:00", "row_ids": [1, 2]},
            {"item_id": "ended-sold", "ended_at": "2026-09-20T00:00:00+00:00", "row_ids": [3]},
            {"item_id": "ended-waiting", "ended_at": "2026-09-20T00:00:00+00:00", "row_ids": [4]},
        ]
    )

    assert credits_db.close_settled_relists() == {"already_live": 1, "no_stock": 1}

    rows = {r["item_id"]: r for r in credits_db.pending_relists(status="relisted")}
    assert rows["ended-moved"]["new_item_id"] == "live-new"
    assert [r["item_id"] for r in credits_db.pending_relists(status="dropped")] == ["ended-sold"]
    assert [r["item_id"] for r in credits_db.pending_relists(status="pending")] == ["ended-waiting"]
