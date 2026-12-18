"""The auto metrics-sync gate (maybe_sync_metrics).

sync_metrics otherwise only runs on the manual "Refresh analytics" button, so
this gate is what keeps the daily series fresh. It must: respect the (default-on)
enable flag, skip when the freshest attainable day is already stored, sync when
the data is stale, and swallow a not-connected/transient failure (retry next
tick) rather than crash the ticker.
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import metrics_sync


def _days_ago(days: int) -> str:
    return (datetime.now(UTC).date() - timedelta(days=days)).isoformat()


async def _run(*, flag, latest, sync_ret=None, sync_exc=None):
    sync_mock = AsyncMock(return_value=sync_ret if sync_ret is not None else {"ok": True})
    if sync_exc:
        sync_mock.side_effect = sync_exc
    with (
        patch("app.db.settings_db.get_setting", return_value=flag),
        patch.object(metrics_sync.metrics_db, "latest_metric_date", return_value=latest),
        patch.object(metrics_sync, "sync_metrics", sync_mock),
    ):
        result = await metrics_sync.maybe_sync_metrics()
    return result, sync_mock


async def test_disabled_setting_skips():
    result, sync_mock = await _run(flag="false", latest=_days_ago(10))
    assert result is None
    sync_mock.assert_not_awaited()


async def test_fresh_data_skips():
    # latest == the freshest attainable day (today − report lag) → nothing to do.
    result, sync_mock = await _run(flag=None, latest=_days_ago(metrics_sync._REPORT_LAG_DAYS))
    assert result is None
    sync_mock.assert_not_awaited()


async def test_stale_data_syncs():
    result, sync_mock = await _run(flag=None, latest=_days_ago(10), sync_ret={"report_date": "x"})
    assert result == {"report_date": "x"}
    sync_mock.assert_awaited_once()


async def test_empty_db_syncs():
    # No metrics yet → must sync (the first run backfills).
    result, sync_mock = await _run(flag=None, latest=None, sync_ret={"backfilled": True})
    assert result == {"backfilled": True}
    sync_mock.assert_awaited_once()


async def test_enabled_flag_true_syncs():
    result, sync_mock = await _run(flag="true", latest=_days_ago(10))
    assert result == {"ok": True}
    sync_mock.assert_awaited_once()


async def test_sync_failure_is_swallowed():
    # Not connected / transient → return None, don't propagate (ticker survives).
    result, sync_mock = await _run(flag=None, latest=_days_ago(10), sync_exc=RuntimeError("Not connected to eBay"))
    assert result is None
    sync_mock.assert_awaited_once()
