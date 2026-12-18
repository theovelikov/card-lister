from __future__ import annotations

import time
from unittest.mock import AsyncMock, patch

from app.services.ebay_auth import EbayTokens
from tests.conftest import _make_listing_item, _make_settings


def _publish(app_client):
    return app_client.post(
        "/api/export/ebay-api/bulk-publish",
        json={
            "items": [_make_listing_item().model_dump(mode="json")],
            "settings": _make_settings().model_dump(mode="json"),
        },
    )


def test_expired_sign_in_returns_a_sign_in_again_error(app_client):
    stale = EbayTokens(access_token="old", refresh_token="revoked", expires_at=time.time() - 100, reauth_required=True)
    with (
        patch("app.services.ebay_inventory.get_user_token", new_callable=AsyncMock, return_value=None),
        patch("app.services.ebay_auth._load_tokens", return_value=stale),
    ):
        resp = _publish(app_client)

    assert resp.status_code == 401
    body = resp.json()
    assert body["reason"] == "ebay_sign_in_required"
    assert "Sign in to eBay again" in body["detail"]


def test_never_connected_says_connect(app_client):
    with (
        patch("app.services.ebay_inventory.get_user_token", new_callable=AsyncMock, return_value=None),
        patch("app.services.ebay_auth._load_tokens", return_value=None),
    ):
        resp = _publish(app_client)

    assert resp.status_code == 401
    assert "Not connected to eBay" in resp.json()["detail"]
