"""events_feed — the unified chart-annotation series.

Pins the three detection sources that explained the June 2026 slump chart:
mass listing-action days, holes in the account traffic series, and an
open-ended ad-data gap when the ad sync dies silently.
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import ads_db, metrics_db
from app.db.inventory_db import get_inventory_db
from app.services.metrics_sync import ACCOUNT_ITEM_ID
from app.services.performance_insights import events as pe


def _day(offset: int) -> str:
    return (datetime.now(UTC).date() - timedelta(days=offset)).isoformat()


def _seed_account_traffic(days: list[str]):
    metrics_db.upsert_daily_metrics(
        [{"item_id": ACCOUNT_ITEM_ID, "date": d, "views": 100, "impressions_total": 1000} for d in days]
    )


def test_mass_action_day_becomes_event(inventory_db_path):
    with get_inventory_db() as conn:
        conn.executemany(
            "INSERT INTO listing_action_log (item_id, action, created_at) VALUES (?, ?, ?)",
            [(f"i{n}", "reindex", f"{_day(3)}T10:00:00+00:00") for n in range(60)],
        )
    events = pe.events_feed(30)
    mass = [e for e in events if e["type"] == "mass_action"]
    assert len(mass) == 1
    assert mass[0]["detail"] == {"action": "reindex", "count": 60}
    assert "60" in mass[0]["label"]


def test_below_threshold_day_is_ignored(inventory_db_path):
    with get_inventory_db() as conn:
        conn.executemany(
            "INSERT INTO listing_action_log (item_id, action, created_at) VALUES (?, ?, ?)",
            [(f"i{n}", "reindex", f"{_day(3)}T10:00:00+00:00") for n in range(10)],
        )
    assert [e for e in pe.events_feed(30) if e["type"] == "mass_action"] == []


def test_traffic_hole_becomes_sync_gap(inventory_db_path):
    # 10 days of traffic with a 4-day hole in the middle.
    days = [_day(o) for o in (12, 11, 10, 5, 4, 3)]
    _seed_account_traffic(days)
    gaps = [e for e in pe.events_feed(30) if e["type"] == "sync_gap"]
    assert len(gaps) == 1
    assert gaps[0]["date"] == _day(9)
    assert gaps[0]["end_date"] == _day(6)
    assert gaps[0]["severity"] == "warning"


def test_dead_ad_series_becomes_open_gap(inventory_db_path):
    # Ad series that stopped 10 days ago → ongoing (end_date None) gap.
    ads_db.upsert_ad_metrics(
        [{"item_id": ads_db.ACCOUNT_ADS_ITEM_ID, "date": _day(o), "impressions": 500} for o in (12, 11, 10)]
    )
    gaps = [e for e in pe.events_feed(30) if e["type"] == "ad_sync_gap"]
    assert len(gaps) == 1
    assert gaps[0]["date"] == _day(9)
    assert gaps[0]["end_date"] is None
    assert gaps[0]["severity"] == "critical"
