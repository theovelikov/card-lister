"""The nightly integrity audit — the Repair modal's reconcile, run unattended.

Drift only ever got fixed when the user opened the Repair modal, so it
accumulated silently. The audit runs repair_orphans_flow daily (orders synced
first, per-item live verification inside the flow) and surfaces the outcome as
a performance_events entry.
"""

import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import integrity_audit


async def test_runs_repair_flow_and_records_event(inventory_db_path):
    flow = AsyncMock(
        return_value={
            "repaired": 2,
            "rows_updated": 7,
            "ebay_revised": 1,
            "false_ended_fixed": 0,
            "reconciliation": {"ebay_over": [{"gap": 1}], "ebay_under": []},
        }
    )
    record = Mock(return_value=1)
    with (
        patch("app.services.order_sync.fetch_orders_and_sync", AsyncMock()) as orders,
        patch("app.services.ebay_inventory_cache.load_cache", return_value={"items": []}),
        patch("app.services.inventory_service.repair_orphans_flow", flow),
        patch("app.db.events_db.record_events", record),
    ):
        summary = await integrity_audit.run_integrity_audit()

    orders.assert_awaited_once()  # fresh sold state before any qty revise
    assert summary["orphans_relinked"] == 2
    assert summary["rows_updated"] == 7
    assert summary["unresolved_over"] == 1
    record.assert_called_once()
    event = record.call_args.args[0][0]
    assert event["event_type"] == "integrity_drift"
    assert event["detail"]["qty_revised"] == 1
    assert event["dedupe_key"].startswith("integrity:")
    preview = integrity_audit.load_repair_preview()
    assert preview is not None
    assert preview["source"] == "nightly"
    assert preview["generated_at"]


async def test_skips_when_cache_lost_most_listings(inventory_db_path):
    """A gutted cache (truncated/half-written sync) turns the whole inventory
    into orphans. Wait for a healthy sync instead of acting on it."""
    flow = AsyncMock()
    with (
        patch("app.services.order_sync.fetch_orders_and_sync", AsyncMock()),
        patch("app.services.ebay_inventory_cache.load_cache", return_value={"items": [{"item_id": "A"}]}),
        patch("app.db.inventory_db.available_counts_by_listing", return_value={str(i): 1 for i in range(50)}),
        patch("app.services.inventory_service.repair_orphans_flow", flow),
        patch("app.db.events_db.record_events", Mock()),
    ):
        summary = await integrity_audit.run_integrity_audit()

    assert summary["skipped"] == "cache_incomplete"
    flow.assert_not_awaited()


async def test_clean_run_records_no_event(inventory_db_path):
    flow = AsyncMock(
        return_value={
            "repaired": 0,
            "rows_updated": 0,
            "ebay_revised": 0,
            "false_ended_fixed": 0,
            "reconciliation": {"ebay_over": [], "ebay_under": []},
        }
    )
    record = Mock()
    with (
        patch("app.services.order_sync.fetch_orders_and_sync", AsyncMock()),
        patch("app.services.ebay_inventory_cache.load_cache", return_value={"items": []}),
        patch("app.services.inventory_service.repair_orphans_flow", flow),
        patch("app.db.events_db.record_events", record),
    ):
        await integrity_audit.run_integrity_audit()

    record.assert_not_called()  # no drift → no noise in the events feed


async def test_no_cache_skips(inventory_db_path):
    with (
        patch("app.services.order_sync.fetch_orders_and_sync", AsyncMock()),
        patch("app.services.ebay_inventory_cache.load_cache", return_value=None),
    ):
        summary = await integrity_audit.run_integrity_audit()
    assert summary == {"skipped": "no_cache"}


async def test_disabled_setting_skips(inventory_db_path):
    with (
        patch("app.db.settings_db.get_setting", return_value=json.dumps({"enabled": False})),
        patch.object(integrity_audit, "run_integrity_audit", AsyncMock()) as run,
    ):
        result = await integrity_audit.maybe_run_integrity_audit()
    assert result is None
    run.assert_not_awaited()


async def test_enabled_by_default_and_respects_24h_gate(inventory_db_path):
    run = AsyncMock(return_value={"orphans_relinked": 0})
    saved = {}

    def _get(key):
        return saved.get(key)

    def _save(key, value):
        saved[key] = value

    with (
        patch("app.db.settings_db.get_setting", side_effect=_get),
        patch("app.db.settings_db.save_setting", side_effect=_save),
        patch.object(integrity_audit, "run_integrity_audit", run),
        patch("app.services.ebay_auth.get_auth_status", return_value={"connected": True}),
    ):
        first = await integrity_audit.maybe_run_integrity_audit()
        second = await integrity_audit.maybe_run_integrity_audit()

    assert first is not None  # no settings saved → default enabled
    assert second is None  # within the 24h window
    run.assert_awaited_once()


async def test_skips_quietly_when_ebay_is_not_connected(inventory_db_path):
    run = AsyncMock(return_value={"orphans_relinked": 0})
    with (
        patch("app.db.settings_db.get_setting", return_value=None),
        patch.object(integrity_audit, "run_integrity_audit", run),
        patch("app.services.ebay_auth.get_auth_status", return_value={"connected": False}),
    ):
        assert await integrity_audit.maybe_run_integrity_audit() is None
    run.assert_not_awaited()
