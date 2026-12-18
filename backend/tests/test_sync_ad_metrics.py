"""``sync_ad_metrics`` — the shared Promoted Listings fetch.

Folded into the automatic freshness pass (so ad spend/impressions don't rot when
nobody opens the Marketing tab) and reused by the manual refresh endpoint. Both
rely on the same row shaping: account-daily rows land under the ``__ACCOUNT__``
sentinel, per-listing totals get stamped with the window-end date.
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import metrics_sync


async def _run(*, daily, listing_totals, days=14):
    captured = {}

    def _upsert(rows):
        captured["rows"] = rows
        return len(rows)

    with (
        patch("app.services.ebay_marketing.fetch_ad_account_daily", AsyncMock(return_value=daily)),
        patch("app.services.ebay_marketing.fetch_ad_listing_totals", AsyncMock(return_value=listing_totals)),
        patch("app.db.ads_db.upsert_ad_metrics", side_effect=_upsert),
    ):
        summary = await metrics_sync.sync_ad_metrics(days=days)
    return summary, captured["rows"]


async def test_row_shaping_and_summary():
    summary, rows = await _run(
        daily=[{"date": "2026-06-25", "impressions": 100}, {"date": "2026-06-26", "impressions": 120}],
        listing_totals=[{"item_id": "111", "impressions": 9}, {"item_id": "222", "impressions": 4}],
    )
    # Window end is yesterday (today − 1).
    end_date = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()

    account_rows = [r for r in rows if r["item_id"] == metrics_sync.ACCOUNT_ITEM_ID]
    listing_rows = [r for r in rows if r["item_id"] != metrics_sync.ACCOUNT_ITEM_ID]

    # Account-daily rows keep their own date, tagged with the sentinel id.
    assert len(account_rows) == 2
    assert {r["date"] for r in account_rows} == {"2026-06-25", "2026-06-26"}
    # Per-listing totals are stamped with the window-end date.
    assert len(listing_rows) == 2
    assert all(r["date"] == end_date for r in listing_rows)
    assert {r["item_id"] for r in listing_rows} == {"111", "222"}

    assert summary == {
        "rows": 4,
        "account_days": 2,
        "listings": 2,
        "from": (datetime.now(UTC) - timedelta(days=1) - timedelta(days=14)).date().isoformat(),
        "to": end_date,
    }


async def test_days_window_is_clamped():
    # Oversized window clamps to 90 days back from the end.
    summary, _ = await _run(daily=[], listing_totals=[], days=1000)
    end = datetime.now(UTC) - timedelta(days=1)
    assert summary["from"] == (end - timedelta(days=90)).date().isoformat()


async def test_listing_rows_carry_window_bounds():
    _, rows = await _run(daily=[], listing_totals=[{"item_id": "111", "impressions": 9}])
    (listing_row,) = rows
    end = (datetime.now(UTC) - timedelta(days=1)).date()
    assert listing_row["window_end"] == end.isoformat()
    assert listing_row["window_start"] == (end - timedelta(days=14)).isoformat()


async def test_tracked_wrapper_retries_then_succeeds(inventory_db_path):
    calls = {"n": 0}

    async def _flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("report task timed out")
        return []

    with (
        patch("app.services.ebay_marketing.fetch_ad_account_daily", side_effect=_flaky),
        patch("app.services.ebay_marketing.fetch_ad_listing_totals", AsyncMock(return_value=[])),
        patch("app.services.metrics_sync.asyncio.sleep", AsyncMock()),
    ):
        summary = await metrics_sync.sync_ad_metrics_tracked(days=7)
    assert summary["rows"] == 0
    status = metrics_sync.get_ad_sync_status()
    assert status["last_success_at"]
    assert status["last_error"] is None  # cleared by the eventual success


async def test_tracked_wrapper_records_final_error(inventory_db_path):
    import pytest

    with (
        patch(
            "app.services.ebay_marketing.fetch_ad_account_daily",
            AsyncMock(side_effect=RuntimeError("403 — scope problem")),
        ),
        patch("app.services.ebay_marketing.fetch_ad_listing_totals", AsyncMock(return_value=[])),
        patch("app.services.metrics_sync.asyncio.sleep", AsyncMock()),
        pytest.raises(RuntimeError),
    ):
        await metrics_sync.sync_ad_metrics_tracked(days=7)
    status = metrics_sync.get_ad_sync_status()
    assert "403" in status["last_error"]
    assert status["last_error_at"]
    assert "last_success_at" not in status
