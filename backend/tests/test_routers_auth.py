"""Tests for app.routers.auth (eBay OAuth endpoints)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from app.services.ebay_auth import EbaySignInRequired

# Shared mock status dict reused across tests.
_CONNECTED_STATUS = {
    "connected": True,
    "sandbox": True,
    "username": "testuser",
    "expires_at": "2099-01-01T00:00:00Z",
    "token_lifetime": 7200,
    "expires_in_seconds": 7200,
    "has_refresh_token": True,
}

_DISCONNECTED_STATUS = {
    "connected": False,
    "sandbox": True,
    "username": None,
    "expires_at": None,
    "token_lifetime": 0,
    "expires_in_seconds": 0,
    "has_refresh_token": False,
}


# ---------- GET /api/auth/ebay/login ----------


def test_login_returns_auth_url(app_client):
    mock_settings = MagicMock()
    mock_settings.active_client_id = "test-client-id"
    mock_settings.active_ru_name = "test-ru-name"

    with (
        patch("app.routers.auth.settings", mock_settings),
        patch("app.routers.auth.get_authorization_url", return_value="https://auth.ebay.com/oauth?client_id=test"),
    ):
        resp = app_client.get("/api/auth/ebay/login")

    assert resp.status_code == 200
    assert resp.json()["auth_url"] == "https://auth.ebay.com/oauth?client_id=test"


def test_login_400_if_no_credentials(app_client):
    mock_settings = MagicMock()
    mock_settings.active_client_id = ""
    mock_settings.active_ru_name = ""

    with patch("app.routers.auth.settings", mock_settings):
        resp = app_client.get("/api/auth/ebay/login")

    assert resp.status_code == 400
    assert "client_id" in resp.json()["detail"]


# ---------- GET /api/auth/ebay/callback ----------


def _state() -> str:
    from app.services import ebay_broker

    return ebay_broker.new_state()


def test_callback_exchanges_code(app_client):
    mock_exchange = AsyncMock()
    mock_settings = MagicMock()
    mock_settings.cors_origins = ["http://localhost:5173"]

    with (
        patch("app.routers.auth.exchange_code_for_tokens", mock_exchange),
        patch("app.routers.auth.settings", mock_settings),
    ):
        resp = app_client.get(
            "/api/auth/ebay/callback",
            params={"code": "auth-code-123", "state": _state()},
            follow_redirects=False,
        )

    assert resp.status_code == 302
    assert "/settings/ebay?ebay_connected=true" in resp.headers["location"]
    mock_exchange.assert_awaited_once_with("auth-code-123")


def test_callback_error_redirects_with_message(app_client):
    mock_exchange = AsyncMock(side_effect=RuntimeError("Token exchange failed"))

    with patch("app.routers.auth.exchange_code_for_tokens", mock_exchange):
        resp = app_client.get(
            "/api/auth/ebay/callback",
            params={"code": "bad-code", "state": _state()},
            follow_redirects=False,
        )

    assert resp.status_code == 302
    assert "Token+exchange+failed" in resp.headers["location"]


# ---------- POST /api/auth/ebay/exchange-code ----------


def test_exchange_code_success(app_client):
    mock_exchange = AsyncMock()

    with (
        patch("app.routers.auth.exchange_code_for_tokens", mock_exchange),
        patch("app.routers.auth.get_auth_status", return_value=_CONNECTED_STATUS),
    ):
        resp = app_client.post(
            "/api/auth/ebay/exchange-code",
            json={"code": "manual-code-456", "state": _state()},
        )

    assert resp.status_code == 200
    assert resp.json()["connected"] is True
    mock_exchange.assert_awaited_once_with("manual-code-456")


def test_exchange_code_empty_string_400(app_client):
    resp = app_client.post(
        "/api/auth/ebay/exchange-code",
        json={"code": "   "},
    )
    assert resp.status_code == 400
    assert "required" in resp.json()["detail"].lower()


# ---------- GET /api/auth/ebay/status ----------


def test_status_returns_auth_dict(app_client):
    with patch("app.routers.auth.check_auth_status", new_callable=AsyncMock, return_value=_CONNECTED_STATUS):
        resp = app_client.get("/api/auth/ebay/status")

    assert resp.status_code == 200
    data = resp.json()
    assert data["connected"] is True
    assert data["username"] == "testuser"


# ---------- POST /api/auth/ebay/disconnect ----------


def test_disconnect_works(app_client):
    mock_disconnect = MagicMock()
    mock_clear = MagicMock()

    with (
        patch("app.routers.auth.disconnect", mock_disconnect),
        patch("app.routers.auth.clear_policies", mock_clear),
    ):
        resp = app_client.post("/api/auth/ebay/disconnect")

    assert resp.status_code == 200
    assert resp.json()["status"] == "disconnected"
    mock_disconnect.assert_called_once()
    mock_clear.assert_called_once()


# ---------- POST /api/auth/ebay/set-tokens ----------


def test_set_tokens_saves(app_client):
    mock_save = MagicMock()

    with (
        patch("app.routers.auth.save_manual_tokens", mock_save),
        patch("app.routers.auth.get_auth_status", return_value=_CONNECTED_STATUS),
    ):
        resp = app_client.post(
            "/api/auth/ebay/set-tokens",
            json={"access_token": "v^1.1#i^1#test-token"},
        )

    assert resp.status_code == 200
    assert resp.json()["connected"] is True
    mock_save.assert_called_once_with(access_token="v^1.1#i^1#test-token")


def test_set_tokens_empty_400(app_client):
    resp = app_client.post(
        "/api/auth/ebay/set-tokens",
        json={"access_token": "   "},
    )
    assert resp.status_code == 400
    assert "required" in resp.json()["detail"].lower()


# ---------- POST /api/auth/ebay/set-mode ----------


def test_set_mode_toggles(app_client):
    mock_settings = MagicMock()
    mock_save_mode = MagicMock()

    with (
        patch("app.routers.auth.settings", mock_settings),
        patch("app.routers.auth.save_ebay_mode", mock_save_mode),
        patch("app.routers.auth.get_auth_status", return_value=_DISCONNECTED_STATUS),
    ):
        resp = app_client.post(
            "/api/auth/ebay/set-mode",
            json={"use_sandbox": False},
        )

    assert resp.status_code == 200
    mock_save_mode.assert_called_once_with(False)
    assert True  # assignment happened


# ---------- GET /api/auth/ebay/policies ----------


def test_policies_401_when_not_connected(app_client):
    with patch("app.routers.auth.get_auth_status", return_value=_DISCONNECTED_STATUS):
        resp = app_client.get("/api/auth/ebay/policies")

    assert resp.status_code == 401


def test_policies_returns_cached(app_client):
    cached_data = {"fulfillment": [], "payment": [], "return": []}

    with (
        patch("app.routers.auth.get_auth_status", return_value=_CONNECTED_STATUS),
        patch("app.routers.auth.get_policies", new_callable=AsyncMock, return_value=cached_data),
    ):
        resp = app_client.get("/api/auth/ebay/policies")

    assert resp.status_code == 200
    assert resp.json() == cached_data


def test_policies_auto_refresh_when_none_cached(app_client):
    refreshed = {"fulfillment": [{"id": "1"}], "payment": [], "return": []}

    with (
        patch("app.routers.auth.get_auth_status", return_value=_CONNECTED_STATUS),
        patch("app.routers.auth.get_policies", new_callable=AsyncMock, return_value=None),
        patch("app.routers.auth.refresh_policies", new_callable=AsyncMock, return_value=refreshed),
    ):
        resp = app_client.get("/api/auth/ebay/policies")

    assert resp.status_code == 200
    assert resp.json() == refreshed


# ---------- POST /api/auth/ebay/policies/refresh ----------


def test_policies_refresh_not_connected_401(app_client):
    with patch("app.routers.auth.get_auth_status", return_value=_DISCONNECTED_STATUS):
        resp = app_client.post("/api/auth/ebay/policies/refresh")

    assert resp.status_code == 401


def test_policies_refresh_success(app_client):
    refreshed = {"fulfillment": [{"id": "1"}], "payment": [], "return": []}

    with (
        patch("app.routers.auth.get_auth_status", return_value=_CONNECTED_STATUS),
        patch("app.routers.auth.refresh_policies", new_callable=AsyncMock, return_value=refreshed),
    ):
        resp = app_client.post("/api/auth/ebay/policies/refresh")

    assert resp.status_code == 200
    assert resp.json() == refreshed


def test_set_mode_refuses_sandbox_outside_developer_mode(app_client):
    mock_save_mode = MagicMock()
    with (
        patch("app.routers.auth.sandbox_allowed", return_value=False),
        patch("app.routers.auth.save_ebay_mode", mock_save_mode),
    ):
        resp = app_client.post("/api/auth/ebay/set-mode", json={"use_sandbox": True})

    assert resp.status_code == 400
    assert "Developer mode" in resp.json()["detail"]
    mock_save_mode.assert_not_called()


def test_set_mode_allows_production_outside_developer_mode(app_client):
    with (
        patch("app.routers.auth.sandbox_allowed", return_value=False),
        patch("app.routers.auth.settings", MagicMock()),
        patch("app.routers.auth.save_ebay_mode") as mock_save_mode,
        patch("app.routers.auth.get_auth_status", return_value=_DISCONNECTED_STATUS),
    ):
        resp = app_client.post("/api/auth/ebay/set-mode", json={"use_sandbox": False})

    assert resp.status_code == 200
    mock_save_mode.assert_called_once_with(False)


def test_default_location_needs_a_zip(app_client):
    with patch("app.services.ebay_account.item_location", return_value=("Springfield, IL", "")):
        resp = app_client.post("/api/auth/ebay/locations/default", json={"item_location": "Springfield, IL"})

    assert resp.status_code == 400
    assert "ZIP" in resp.json()["detail"]


def test_default_location_returns_the_new_key(app_client):
    created = {"inventory_locations": [{"id": "cardlister-default"}], "merchant_location_key": "cardlister-default"}
    with patch("app.routers.auth.create_default_location", new_callable=AsyncMock, return_value=created) as create:
        resp = app_client.post(
            "/api/auth/ebay/locations/default",
            json={"item_location": "Springfield, IL", "item_postal_code": "62701"},
        )

    assert resp.status_code == 200
    assert resp.json()["merchant_location_key"] == "cardlister-default"
    create.assert_awaited_once_with("Springfield, IL", "62701")


def test_default_location_when_signed_out_asks_to_sign_in(app_client):
    with (
        patch("app.services.ebay_account.item_location", return_value=("", "62701")),
        patch(
            "app.services.ebay_account.require_user_token",
            new_callable=AsyncMock,
            side_effect=EbaySignInRequired("Sign in to eBay again"),
        ),
    ):
        resp = app_client.post("/api/auth/ebay/locations/default", json={"item_postal_code": "62701"})

    assert resp.status_code == 401
    assert resp.json()["reason"] == "ebay_sign_in_required"
