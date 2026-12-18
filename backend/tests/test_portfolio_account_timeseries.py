"""account_trend assembles the impressions trend series and guards outliers.

The chart that surfaces an impressions decline must not be distorted by a
corrupt sync (a duplicated pull once 100×'d a single day's ad impressions). The
outlier guard drops such points; the rest of the series passes through with a
stable field shape, and _stale_days powers the freshness banner.
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import portfolio_analytics as pa


def _d(days_ago: int) -> str:
    return (datetime.now(UTC).date() - timedelta(days=days_ago)).isoformat()


def _organic_row(date: str, impressions: int) -> dict:
    return {
        "date": date,
        "impressions_total": impressions,
        "impressions_search": impressions - 10,
        "views": 10,
        "ctr": 1.0,
        "conversion": 0.5,
        "quantity_sold": 1,
    }


def test_account_trend_assembles_and_drops_outliers():
    organic = [
        _organic_row(_d(5), 100),
        _organic_row(_d(4), 110),
        _organic_row(_d(3), 105),
        _organic_row(_d(2), 98),
        _organic_row(_d(1), 102),
        _organic_row(_d(0), 9_000_000),  # corrupt spike (~85,000× the median)
    ]
    promoted = [{"date": _d(3), "impressions": 50}, {"date": _d(2), "impressions": 40}]

    with (
        patch.object(pa.metrics_db, "get_metrics_for_item", return_value=organic),
        patch("app.db.ads_db.ad_impressions_daily", return_value=promoted),
    ):
        trend = pa.account_trend(days=30)

    org_dates = [r["date"] for r in trend["organic"]]
    assert _d(0) not in org_dates  # outlier dropped
    assert len(trend["organic"]) == 5
    assert trend["dropped_outliers"] == 1

    # Stable field shape for the frontend chart.
    first = trend["organic"][0]
    assert set(first) == {"date", "impressions", "impressions_search", "views", "ctr", "conversion", "sold"}
    assert first["impressions"] == 100  # impressions_total
    # Promoted rows are normalized to a stable shape (clicks backfilled to 0).
    assert trend["promoted"] == [{**row, "clicks": 0} for row in promoted]


def test_account_trend_keeps_small_series_intact():
    # Below the outlier-guard threshold (needs >= 5 points) the series passes
    # through untouched — a short history isn't second-guessed.
    organic = [_organic_row(_d(2), 100), _organic_row(_d(1), 100_000)]
    with (
        patch.object(pa.metrics_db, "get_metrics_for_item", return_value=organic),
        patch("app.db.ads_db.ad_impressions_daily", return_value=[]),
    ):
        trend = pa.account_trend(days=30)
    assert len(trend["organic"]) == 2
    assert trend["dropped_outliers"] == 0


def test_account_trend_falls_back_to_search_impressions():
    organic = [{"date": _d(1), "impressions_search": 77, "views": 3, "quantity_sold": 0}]
    with (
        patch.object(pa.metrics_db, "get_metrics_for_item", return_value=organic),
        patch("app.db.ads_db.ad_impressions_daily", return_value=[]),
    ):
        trend = pa.account_trend(days=30)
    assert trend["organic"][0]["impressions"] == 77  # used impressions_search when total is absent


def test_stale_days():
    assert pa._stale_days(None) is None
    assert pa._stale_days(_d(0)) == 0
    assert pa._stale_days(_d(7)) == 7
    assert pa._stale_days("not-a-date") is None
