"""Tests for the /api/settings endpoints."""

from unittest.mock import patch

import pytest


@pytest.fixture
def settings_client(inventory_db_path):
    """TestClient with isolated inventory DB for settings tests."""
    from fastapi.testclient import TestClient

    from app.main import app

    with patch("app.routers.identify.CardIdentifier") as mock_ci:
        from unittest.mock import MagicMock

        mock_ci.get_instance.return_value = MagicMock()
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client


class TestSettingsEndpoints:
    def test_get_settings_empty(self, settings_client):
        resp = settings_client.get("/api/settings/ebay-export")
        assert resp.status_code == 200
        assert resp.json() == {"settings": None}

    def test_save_and_get_settings(self, settings_client):
        payload = {
            "settings": {
                "shipping_type": "Flat",
                "shipping_service": "USPSPriority",
                "shipping_cost": 3.50,
                "returns_accepted": True,
                "returns_within_days": 30,
                "default_condition": "LP",
                "default_condition_id": 3001,
                "default_finish": "auto",
                "pricing_rule": "low",
                "pricing_adjustment": -0.5,
                "floor_price": 0.49,
                "title_template": "{name} ({condition})",
                "fulfillment_policy_id": "fp-123",
                "payment_policy_id": "pp-456",
                "return_policy_id": "rp-789",
                "merchant_location_key": "warehouse-1",
            }
        }
        resp = settings_client.put("/api/settings/ebay-export", json=payload)
        assert resp.status_code == 200
        assert resp.json() == {"status": "saved"}

        resp = settings_client.get("/api/settings/ebay-export")
        assert resp.status_code == 200
        data = resp.json()["settings"]
        assert data["shipping_service"] == "USPSPriority"
        assert data["shipping_cost"] == 3.50
        assert data["fulfillment_policy_id"] == "fp-123"
        assert data["merchant_location_key"] == "warehouse-1"

    def test_update_partial_settings(self, settings_client):
        # Save initial
        settings_client.put(
            "/api/settings/ebay-export", json={"settings": {"shipping_cost": 1.00, "floor_price": 0.99}}
        )

        # Overwrite with different values
        settings_client.put(
            "/api/settings/ebay-export", json={"settings": {"shipping_cost": 2.00, "floor_price": 1.49}}
        )

        resp = settings_client.get("/api/settings/ebay-export")
        data = resp.json()["settings"]
        assert data["shipping_cost"] == 2.00
        assert data["floor_price"] == 1.49

    def test_old_pokemon_title_default_becomes_brand_token(self, settings_client):
        old = "Pokemon {name} {card_number} {set_name} {rarity} {finish} {condition} TCG"
        settings_client.put("/api/settings/ebay-export", json={"settings": {"title_template": old}})
        data = settings_client.get("/api/settings/ebay-export").json()["settings"]
        assert data["title_template"] == "{brand} {name} {card_number} {set_name} {rarity} {finish} {condition} TCG"

    def test_custom_title_template_is_kept(self, settings_client):
        custom = "Pokemon {name} {set_name} Fast Ship"
        settings_client.put("/api/settings/ebay-export", json={"settings": {"title_template": custom}})
        data = settings_client.get("/api/settings/ebay-export").json()["settings"]
        assert data["title_template"] == custom
