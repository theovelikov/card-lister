"""campaign_watch — daily campaign snapshot + external-change detection.

The June 2026 rate cut was made in Seller Hub and invisible locally; these
tests pin the diff logic that would have caught it: a campaign-level rate
change between snapshots becomes exactly one durable performance_event,
re-detection is idempotent, and a single campaign's failing ads fetch can't
kill the snapshot.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import events_db
from app.services import campaign_watch


def _campaign(rate="8.0", status="RUNNING", cid="C1"):
    return {
        "campaign_id": cid,
        "name": "General",
        "status": status,
        "funding_model": "COST_PER_SALE",
        "bid_percentage": rate,
        "supports_listing_rates": True,
    }


async def _snapshot(campaigns, ads=None, ads_error=False):
    ads_mock = AsyncMock(return_value=ads or {})
    if ads_error:
        ads_mock = AsyncMock(side_effect=RuntimeError("smart campaign rejects ads call"))
    with (
        patch("app.services.ebay_marketing.get_campaigns", AsyncMock(return_value=campaigns)),
        patch("app.services.ebay_marketing.get_campaign_ads", ads_mock),
    ):
        return await campaign_watch.snapshot_and_diff()


def _backdate_snapshot(days: int = 1):
    """Shift the stored snapshot to a prior day — diffs only run across days
    (the daily gate means consecutive real snapshots always straddle dates)."""
    from datetime import UTC, datetime, timedelta

    from app.db.inventory_db import get_inventory_db

    past = (datetime.now(UTC).date() - timedelta(days=days)).isoformat()
    with get_inventory_db() as conn:
        conn.execute("UPDATE campaign_snapshot SET snapshot_date = ?", (past,))


async def test_rate_cut_emits_one_event(inventory_db_path):
    await _snapshot([_campaign("8.0")])
    _backdate_snapshot()
    summary = await _snapshot([_campaign("3.0")])
    assert summary["events_recorded"] == 1
    events = events_db.events_since("2000-01-01")
    assert len(events) == 1
    ev = events[0]
    assert ev["event_type"] == "ad_rate_change"
    assert ev["detail"] == {"campaign_id": "C1", "from_rate": 8.0, "to_rate": 3.0}
    assert "8% → 3%" in ev["title"]


async def test_unchanged_snapshot_emits_nothing(inventory_db_path):
    await _snapshot([_campaign("8.0")])
    _backdate_snapshot()
    summary = await _snapshot([_campaign("8.0")])
    assert summary["events_recorded"] == 0


async def test_redetection_is_idempotent(inventory_db_path):
    await _snapshot([_campaign("8.0")])
    _backdate_snapshot()
    await _snapshot([_campaign("3.0")])
    # Same diff re-run on the same day (prior-day snapshot unchanged) must not
    # duplicate the event thanks to dedupe_key.
    await _snapshot([_campaign("3.0")])
    assert len(events_db.events_since("2000-01-01")) == 1


async def test_status_change_and_removal(inventory_db_path):
    await _snapshot([_campaign(), _campaign(cid="C2")])
    _backdate_snapshot()
    summary = await _snapshot([_campaign(status="PAUSED")])
    types = {e["event_type"] for e in events_db.events_since("2000-01-01")}
    assert types == {"campaign_status", "campaign_removed"}
    assert summary["events_recorded"] == 2


async def test_ads_fetch_failure_does_not_kill_snapshot(inventory_db_path):
    summary = await _snapshot([_campaign()], ads_error=True)
    assert summary["campaigns"] == 1
    _day, rows = events_db.latest_campaign_snapshot()
    assert rows[0]["listing_rates"] is None  # failed fetch recorded as absent


async def test_daily_gate_skips_second_run(inventory_db_path):
    with (
        patch("app.services.ebay_marketing.get_campaigns", AsyncMock(return_value=[_campaign()])),
        patch("app.services.ebay_marketing.get_campaign_ads", AsyncMock(return_value={})),
    ):
        first = await campaign_watch.maybe_snapshot_campaigns()
        second = await campaign_watch.maybe_snapshot_campaigns()
    assert first is not None
    assert second is None
