"""Repair endpoints must sync the latest orders before touching eBay quantities.

Guards the "recreated a sold listing" failure mode: if a copy sells and the
order isn't synced, local still reads ``available`` and a Phase-2 ``ebay_under``
revise would bump the sold copy back up. Preview refreshes best-effort; execute
forces a fresh fetch+sync and refuses to run if it fails.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.order_sync import SyncResult


@pytest.fixture
def repair_client(inventory_db_path):
    from fastapi.testclient import TestClient

    from app.main import app

    with patch("app.routers.identify.CardIdentifier") as mock_ci:
        mock_ci.get_instance.return_value = MagicMock()
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client


_EMPTY_DISC = {
    "orphans": {"reassignments": [], "unmatched": []},
    "available_mismatches": [],
    "false_ended": [],
    "duplicate_slots": [],
    "summary": {"total_checked": 0, "matched_count": 0},
}


def test_preview_schedules_background_refresh_when_orders_stale(repair_client):
    """Preview never blocks on a foreground fetch — it kicks a background refresh
    when orders are stale and renders current data immediately."""
    fetch = AsyncMock()
    sched = MagicMock()
    with (
        patch("app.services.ebay_orders.peek_orders_cache", MagicMock(return_value=([], False))),
        patch("app.routers.inventory.orders._schedule_refresh", sched),
        patch("app.routers.inventory.repair.fetch_orders_and_sync", fetch),
        patch("app.routers.inventory.repair.load_cache", return_value={"items": []}),
        patch("app.routers.inventory.repair.find_all_discrepancies", return_value=_EMPTY_DISC),
        patch("app.services.ebay_inventory_cache.active_set.refresh_active_ids", AsyncMock(return_value=set())),
    ):
        resp = repair_client.get("/api/inventory/repair-orphans/preview?fresh=true")

    assert resp.status_code == 200
    sched.assert_called_once()  # background, non-blocking
    fetch.assert_not_awaited()  # never a foreground fetch+sync on the preview path


def test_preview_skips_refresh_when_orders_fresh(repair_client):
    sched = MagicMock()
    with (
        patch("app.services.ebay_orders.peek_orders_cache", MagicMock(return_value=([], True))),
        patch("app.routers.inventory.orders._schedule_refresh", sched),
        patch("app.routers.inventory.repair.load_cache", return_value={"items": []}),
        patch("app.routers.inventory.repair.find_all_discrepancies", return_value=_EMPTY_DISC),
        patch("app.services.ebay_inventory_cache.active_set.refresh_active_ids", AsyncMock(return_value=set())),
    ):
        resp = repair_client.get("/api/inventory/repair-orphans/preview?fresh=true")

    assert resp.status_code == 200
    sched.assert_not_called()


def test_preview_reads_persisted_nightly_artifact_without_ebay_calls(repair_client):
    preview = {
        "total": 0,
        "proposals": [],
        "unmatched": [{"ebay_item_id": "ENDED", "title": "Card", "available_rows": 1}],
        "total_unmatched": 1,
        "available_mismatches": [],
        "false_ended": [],
        "duplicate_slots": [],
        "oversold_orders": [],
        "sync_gaps": [],
        "mixed_identity": [],
        "summary": {"orphan_count": 1},
        "generated_at": "2026-09-01T06:53:56+00:00",
        "source": "nightly",
    }
    with (
        patch("app.services.integrity_audit.load_repair_preview", return_value=preview),
        patch("app.routers.inventory.repair.load_cache") as load_cache,
        patch("app.routers.inventory.repair.find_all_discrepancies") as find_disc,
        patch("app.services.ebay_inventory_cache.active_set.refresh_active_ids", AsyncMock()) as refresh,
    ):
        resp = repair_client.get("/api/inventory/repair-orphans/preview")

    assert resp.status_code == 200
    assert resp.json() == preview
    load_cache.assert_not_called()
    find_disc.assert_not_called()
    refresh.assert_not_awaited()


def test_execute_forces_fresh_orders_before_repair(repair_client):
    calls: list[str] = []
    fetch = AsyncMock(side_effect=lambda *a, **k: calls.append("fetch") or ([], SyncResult(), False))
    flow = AsyncMock(side_effect=lambda *a, **k: calls.append("flow") or {"status": "ok", "repaired": 0})
    with (
        patch("app.routers.inventory.repair.fetch_orders_and_sync", fetch),
        patch("app.routers.inventory.repair.load_cache", return_value={"items": []}),
        patch("app.routers.inventory.repair.repair_orphans_flow", flow),
    ):
        resp = repair_client.post("/api/inventory/repair-orphans?types=qty")

    assert resp.status_code == 200
    fetch.assert_awaited_once_with(force=True)
    # Orders must be synced before the repair flow runs.
    assert calls == ["fetch", "flow"]


def test_execute_aborts_when_orders_refresh_fails(repair_client):
    """If we can't get fresh orders, refuse to revise eBay quantities."""
    fetch = AsyncMock(side_effect=RuntimeError("ebay down"))
    flow = AsyncMock(return_value={"status": "ok", "repaired": 0})
    with (
        patch("app.routers.inventory.repair.fetch_orders_and_sync", fetch),
        patch("app.routers.inventory.repair.load_cache", return_value={"items": []}),
        patch("app.routers.inventory.repair.repair_orphans_flow", flow),
    ):
        resp = repair_client.post("/api/inventory/repair-orphans?types=qty")

    assert resp.status_code == 502
    flow.assert_not_awaited()
