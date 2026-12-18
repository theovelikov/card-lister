"""detect_slumps — the three-method slump detector.

Pins: a fresh sustained same-weekday drop fires with event attribution; a
noisy one-day dip stays quiet; and a weeks-old settled collapse (the June 2026
shape — this-week-vs-last compares flat while the level is far below the old
baseline) is caught by the baseline method.
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import metrics_db
from app.services.metrics_sync import ACCOUNT_ITEM_ID
from app.services.performance_insights import slump


def _day(offset: int) -> str:
    return (datetime.now(UTC).date() - timedelta(days=offset)).isoformat()


def _seed(views_by_offset: dict[int, int]):
    metrics_db.upsert_daily_metrics(
        [
            {
                "item_id": ACCOUNT_ITEM_ID,
                "date": _day(o),
                "views": v,
                "impressions_total": v * 50,
                "quantity_sold": max(1, v // 40),
            }
            for o, v in views_by_offset.items()
        ]
    )


def test_fresh_sustained_drop_fires_with_attribution(inventory_db_path):
    # 6 weeks at ~400 views/day, halved for the last 6 days.
    series = {o: 400 for o in range(6, 45)}
    series.update({o: 190 for o in range(6)})
    _seed(series)
    rate_event = {
        "id": "ad_rate_change:C1:x",
        "date": _day(6),
        "end_date": None,
        "type": "ad_rate_change",
        "label": "Ad rate 8% → 3%",
        "detail": {"from_rate": 8.0, "to_rate": 3.0},
        "severity": "warning",
    }
    res = slump.detect_slumps(events=[rate_event])
    views = next(a for a in res["alerts"] if a["metric"] == "views")
    assert views["methodology"] == "same_weekday"
    assert views["change_pct"] <= -30
    causes = {c["event_id"]: c["confidence"] for c in views["likely_causes"]}
    assert causes == {"ad_rate_change:C1:x": "likely"}
    assert "ad rate" in (views["suggested_action"] or "").lower()


def test_noisy_single_dip_stays_quiet(inventory_db_path):
    series = {o: 400 for o in range(45)}
    series[2] = 150  # one bad day is not a slump
    _seed(series)
    res = slump.detect_slumps()
    assert res["alerts"] == []
    assert res["has_data"] is True


def test_settled_slump_caught_by_baseline(inventory_db_path):
    # Collapse 20 days ago; the last two weeks are flat vs each other, so only
    # the baseline method can still see it.
    series = {o: 400 for o in range(20, 55)}
    series.update({o: 200 for o in range(20)})
    _seed(series)
    res = slump.detect_slumps()
    views = next(a for a in res["alerts"] if a["metric"] == "views")
    assert views["methodology"] == "baseline"
    assert views["change_pct"] <= -30
    assert views["started"] == _day(19)
    assert "below" in views["summary"]


def test_rate_raise_is_not_a_likely_cause(inventory_db_path):
    # A raise moving with a decline is context, not cause (June 2026: rate went
    # 2%→3% while traffic slid — blaming it would point at the wrong lever).
    series = {o: 400 for o in range(6, 45)}
    series.update({o: 190 for o in range(6)})
    _seed(series)
    raise_event = {
        "id": "ad_rate_change:C1:raise",
        "date": _day(6),
        "end_date": None,
        "type": "ad_rate_change",
        "label": "Ad rate 2% → 3%",
        "detail": {"from_rate": 2.0, "to_rate": 3.0},
        "severity": "info",
    }
    res = slump.detect_slumps(events=[raise_event])
    views = next(a for a in res["alerts"] if a["metric"] == "views")
    (cause,) = views["likely_causes"]
    assert cause["confidence"] == "possible"
    assert views["suggested_action"] is None
