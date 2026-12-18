from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.fixture
def fresh_client(inventory_db_path):
    from fastapi.testclient import TestClient

    from app.main import app

    with (
        patch("app.routers.identify.CardIdentifier") as mock_ci,
        patch("app.services.listing_health.audit.load_cache", return_value=None),
        patch("app.services.aspect_audit.load_cache", return_value=None),
        patch("app.services.portfolio_analytics.load_cache", return_value=None),
        patch("app.services.listing_health.load_cached_health", return_value=None),
        patch("app.services.portfolio_analytics._save_cache"),
    ):
        mock_ci.get_instance.return_value = MagicMock()
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client


def test_listing_health_is_empty_before_any_ebay_sync(fresh_client):
    resp = fresh_client.get("/api/inventory/listing-health")
    assert resp.status_code == 200
    assert resp.json()["total_checked"] == 0
    assert resp.json()["items"] == []


def test_aspect_audit_is_empty_before_any_ebay_sync(fresh_client):
    resp = fresh_client.get("/api/inventory/aspect-audit")
    assert resp.status_code == 200
    assert resp.json()["total_mismatched"] == 0
    assert resp.json()["items"] == []


def test_performance_analytics_computes_before_any_ebay_sync(fresh_client):
    resp = fresh_client.get("/api/inventory/analytics")
    assert resp.status_code == 200
    assert resp.json()["computed_at"]


def test_orders_are_empty_when_ebay_is_not_connected(fresh_client):
    fetch = AsyncMock()
    with (
        patch("app.routers.inventory.orders.peek_orders_cache", return_value=(None, False)),
        patch("app.routers.inventory.orders.get_auth_status", return_value={"connected": False}),
        patch("app.routers.inventory.orders._fetch_and_sync", fetch),
    ):
        resp = fresh_client.get("/api/inventory/orders?days=30&force=true")
    assert resp.status_code == 200
    assert resp.json()["orders"] == []
    fetch.assert_not_called()


def test_orders_still_report_ebay_failures_when_connected(fresh_client):
    with (
        patch("app.routers.inventory.orders.peek_orders_cache", return_value=(None, False)),
        patch("app.routers.inventory.orders.get_auth_status", return_value={"connected": True}),
        patch("app.routers.inventory.orders._fetch_and_sync", AsyncMock(side_effect=RuntimeError("token expired"))),
    ):
        resp = fresh_client.get("/api/inventory/orders?days=30")
    assert resp.status_code == 502
