"""Tests for app.services.ebay_auth module."""

import asyncio
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
import respx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.ebay_auth import (
    SANDBOX_TOKEN_URL,
    EbaySignInRequired,
    EbayTokens,
    check_auth_status,
    disconnect,
    exchange_code_for_tokens,
    get_auth_status,
    get_authorization_url,
    get_user_token,
    refresh_access_token,
    require_user_token,
    save_manual_tokens,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _mock_settings():
    """Return a context manager that patches ebay_auth.settings with test values."""
    return patch(
        "app.services.ebay_auth.settings",
        ebay_use_sandbox=True,
        active_client_id="test-client-id",
        active_client_secret="test-secret",
        active_ru_name="test-ru-name",
    )


def _token_file_patch(tmp_path):
    """Return a context manager that patches _token_file to use tmp_path."""
    return patch("app.services.ebay_auth._token_file", return_value=tmp_path / "tokens.json")


def _write_token_file(tmp_path, **overrides):
    """Write a valid token file and return the path."""
    defaults = {
        "access_token": "test-access-token",
        "refresh_token": "test-refresh-token",
        "expires_at": time.time() + 7200,
        "username": "testuser",
        "token_lifetime": 7200,
        "refresh_token_expires_at": time.time() + 47304000,
    }
    defaults.update(overrides)
    path = tmp_path / "tokens.json"
    path.write_text(json.dumps(defaults))
    return path


# ---------------------------------------------------------------------------
# EbayTokens dataclass
# ---------------------------------------------------------------------------


class TestEbayTokens:
    def test_expired_at_60_second_buffer(self):
        tokens = EbayTokens(
            access_token="tok",
            refresh_token="ref",
            expires_at=time.time() + 59,  # less than 60s buffer
        )
        assert tokens.is_expired is True

    def test_not_expired_just_above_buffer(self):
        tokens = EbayTokens(
            access_token="tok",
            refresh_token="ref",
            expires_at=time.time() + 61,
        )
        assert tokens.is_expired is False

    def test_to_dict_roundtrip(self):
        original = EbayTokens(
            access_token="access123",
            refresh_token="refresh456",
            expires_at=1700000000.0,
            username="user1",
            token_lifetime=7200,
            refresh_token_expires_at=1747304000.0,
        )
        d = original.to_dict()
        restored = EbayTokens.from_dict(d)
        assert restored.access_token == original.access_token
        assert restored.refresh_token == original.refresh_token
        assert restored.expires_at == original.expires_at
        assert restored.username == original.username
        assert restored.token_lifetime == original.token_lifetime
        assert restored.refresh_token_expires_at == original.refresh_token_expires_at

    def test_from_dict_missing_optional_fields(self):
        d = {
            "access_token": "a",
            "refresh_token": "r",
            "expires_at": 1700000000.0,
        }
        tokens = EbayTokens.from_dict(d)
        assert tokens.username == ""
        assert tokens.token_lifetime == 0
        assert tokens.refresh_token_expires_at == 0


# ---------------------------------------------------------------------------
# get_authorization_url
# ---------------------------------------------------------------------------


class TestGetAuthorizationUrl:
    def test_contains_client_id(self):
        with _mock_settings():
            url = get_authorization_url("st4te")
        assert "test-client-id" in url
        assert "state=st4te" in url

    def test_contains_redirect_uri(self):
        with _mock_settings():
            url = get_authorization_url("st4te")
        assert "test-ru-name" in url

    def test_uses_sandbox_url(self):
        with _mock_settings():
            url = get_authorization_url("st4te")
        assert "sandbox.ebay.com" in url


# ---------------------------------------------------------------------------
# exchange_code_for_tokens
# ---------------------------------------------------------------------------


class TestExchangeCodeForTokens:
    @respx.mock
    def test_success_saves_tokens(self, tmp_path):
        with _mock_settings(), _token_file_patch(tmp_path):
            respx.post(SANDBOX_TOKEN_URL).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "access_token": "v^1.1#i...",
                        "refresh_token": "v^1.1#r...",
                        "expires_in": 7200,
                        "refresh_token_expires_in": 47304000,
                    },
                )
            )
            tokens = asyncio.run(exchange_code_for_tokens("test-auth-code"))

        assert tokens.access_token == "v^1.1#i..."
        assert tokens.refresh_token == "v^1.1#r..."
        assert tokens.token_lifetime == 7200
        # Token file should be created
        assert (tmp_path / "tokens.json").exists()

    @respx.mock
    def test_failure_raises_runtime_error(self, tmp_path):
        with _mock_settings(), _token_file_patch(tmp_path):
            respx.post(SANDBOX_TOKEN_URL).mock(
                return_value=httpx.Response(
                    400,
                    json={
                        "error": "invalid_grant",
                        "error_description": "Auth code expired",
                    },
                )
            )
            with pytest.raises(RuntimeError, match="token exchange failed"):
                asyncio.run(exchange_code_for_tokens("bad-code"))

    @respx.mock
    def test_failure_non_json_response(self, tmp_path):
        with _mock_settings(), _token_file_patch(tmp_path):
            respx.post(SANDBOX_TOKEN_URL).mock(return_value=httpx.Response(500, text="Internal Server Error"))
            with pytest.raises(RuntimeError):
                asyncio.run(exchange_code_for_tokens("bad-code"))


# ---------------------------------------------------------------------------
# refresh_access_token
# ---------------------------------------------------------------------------


class TestRefreshAccessToken:
    def test_no_refresh_token_returns_none(self, tmp_path):
        _write_token_file(tmp_path, refresh_token="")
        with _mock_settings(), _token_file_patch(tmp_path):
            result = asyncio.run(refresh_access_token())
        assert result is None


# ---------------------------------------------------------------------------
# get_user_token
# ---------------------------------------------------------------------------


class TestGetUserToken:
    def test_returns_token_when_valid(self, tmp_path):
        _write_token_file(tmp_path, expires_at=time.time() + 3600)
        with _mock_settings(), _token_file_patch(tmp_path):
            token = asyncio.run(get_user_token())
        assert token == "test-access-token"

    @respx.mock
    def test_refreshes_when_expired(self, tmp_path):
        _write_token_file(tmp_path, expires_at=time.time() - 100)
        with _mock_settings(), _token_file_patch(tmp_path):
            respx.post(SANDBOX_TOKEN_URL).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "access_token": "refreshed-token",
                        "expires_in": 7200,
                    },
                )
            )
            token = asyncio.run(get_user_token())
        assert token == "refreshed-token"

    def test_returns_none_when_no_tokens(self, tmp_path):
        with _mock_settings(), _token_file_patch(tmp_path):
            token = asyncio.run(get_user_token())
        assert token is None

    @respx.mock
    def test_returns_none_when_refresh_fails(self, tmp_path):
        _write_token_file(tmp_path, expires_at=time.time() - 100)
        with _mock_settings(), _token_file_patch(tmp_path):
            respx.post(SANDBOX_TOKEN_URL).mock(return_value=httpx.Response(401, json={"error": "invalid_token"}))
            token = asyncio.run(get_user_token())
        assert token is None


# ---------------------------------------------------------------------------
# get_auth_status
# ---------------------------------------------------------------------------


class TestGetAuthStatus:
    def test_connected_status(self, tmp_path):
        _write_token_file(tmp_path, username="seller42")
        with _mock_settings(), _token_file_patch(tmp_path):
            status = get_auth_status()
        assert status["connected"] is True
        assert status["username"] == "seller42"
        assert "expires_at" in status
        assert status["has_refresh_token"] is True

    def test_not_connected_when_no_file(self, tmp_path):
        with _mock_settings(), _token_file_patch(tmp_path):
            status = get_auth_status()
        assert status["connected"] is False
        assert status["sandbox"] is True


# ---------------------------------------------------------------------------
# save_manual_tokens
# ---------------------------------------------------------------------------


class TestSaveManualTokens:
    def test_creates_token_file(self, tmp_path):
        with _mock_settings(), _token_file_patch(tmp_path):
            save_manual_tokens("manual-access-tok")
        token_path = tmp_path / "tokens.json"
        assert token_path.exists()
        data = json.loads(token_path.read_text())
        assert data["access_token"] == "manual-access-tok"
        assert data["refresh_token"] == ""
        assert data["token_lifetime"] == 86400

    def test_token_expires_in_future(self, tmp_path):
        with _mock_settings(), _token_file_patch(tmp_path):
            save_manual_tokens("tok")
        data = json.loads((tmp_path / "tokens.json").read_text())
        assert data["expires_at"] > time.time()


# ---------------------------------------------------------------------------
# disconnect
# ---------------------------------------------------------------------------


class TestDisconnect:
    def test_removes_file(self, tmp_path):
        _write_token_file(tmp_path)
        with _mock_settings(), _token_file_patch(tmp_path):
            disconnect()
        assert not (tmp_path / "tokens.json").exists()


class TestRequestedScopes:
    def test_public_user_is_not_asked_for_label_access(self):
        with _mock_settings(), patch("app.services.ebay_auth.dev_mode.is_enabled", return_value=False):
            url = get_authorization_url("state123")
        assert "sell.logistics" not in url
        assert "sell.inventory" in url

    def test_developer_mode_keeps_label_access(self):
        with _mock_settings(), patch("app.services.ebay_auth.dev_mode.is_enabled", return_value=True):
            url = get_authorization_url("state123")
        assert "sell.logistics" in url


class TestSignInRequired:
    @respx.mock
    def test_rejected_refresh_reports_sign_in_needed(self, tmp_path):
        _write_token_file(tmp_path, expires_at=time.time() - 100)
        with _mock_settings(), _token_file_patch(tmp_path):
            respx.post(SANDBOX_TOKEN_URL).mock(return_value=httpx.Response(400, json={"error": "invalid_grant"}))
            status = asyncio.run(check_auth_status())
        assert status["connected"] is False
        assert status["needs_sign_in"] is True
        assert "Sign in to eBay again" in status["message"]
        assert status["username"] == "testuser"

    @respx.mock
    def test_network_failure_keeps_connection(self, tmp_path):
        _write_token_file(tmp_path, expires_at=time.time() - 100)
        with _mock_settings(), _token_file_patch(tmp_path):
            respx.post(SANDBOX_TOKEN_URL).mock(return_value=httpx.Response(503, text="down"))
            status = asyncio.run(check_auth_status())
        assert status["connected"] is True

    @respx.mock
    def test_successful_refresh_clears_the_flag(self, tmp_path):
        _write_token_file(tmp_path, expires_at=time.time() - 100, reauth_required=True)
        with _mock_settings(), _token_file_patch(tmp_path):
            respx.post(SANDBOX_TOKEN_URL).mock(
                return_value=httpx.Response(200, json={"access_token": "fresh", "expires_in": 7200})
            )
            status = asyncio.run(check_auth_status())
        assert status["connected"] is True
        assert json.loads((tmp_path / "tokens.json").read_text())["reauth_required"] is False

    def test_expired_refresh_token_needs_sign_in(self, tmp_path):
        _write_token_file(tmp_path, expires_at=time.time() - 100, refresh_token_expires_at=time.time() - 10)
        with _mock_settings(), _token_file_patch(tmp_path):
            status = get_auth_status()
        assert status["connected"] is False
        assert status["needs_sign_in"] is True

    def test_require_user_token_says_sign_in_again(self, tmp_path):
        _write_token_file(tmp_path, expires_at=time.time() - 100, reauth_required=True)
        with (
            _mock_settings(),
            _token_file_patch(tmp_path),
            patch("app.services.ebay_auth.refresh_access_token", return_value=None),
            pytest.raises(EbaySignInRequired, match="Sign in to eBay again"),
        ):
            asyncio.run(require_user_token())

    def test_require_user_token_without_tokens_says_connect(self, tmp_path):
        with (
            _mock_settings(),
            _token_file_patch(tmp_path),
            pytest.raises(EbaySignInRequired, match="Not connected"),
        ):
            asyncio.run(require_user_token())


class TestSandboxGuard:
    def test_public_user_leaves_sandbox_without_sandbox_keys(self):
        saved = []
        with (
            patch("app.services.ebay_auth.settings", ebay_use_sandbox=True, ebay_sandbox_client_id=""),
            patch("app.services.ebay_auth.dev_mode.is_enabled", return_value=False),
            patch("app.services.ebay_auth.save_ebay_mode", saved.append),
        ):
            from app.services.ebay_auth import leave_unusable_sandbox, settings

            leave_unusable_sandbox()
            assert settings.ebay_use_sandbox is False
        assert saved == [False]

    def test_developer_mode_keeps_sandbox(self):
        saved = []
        with (
            patch("app.services.ebay_auth.settings", ebay_use_sandbox=True, ebay_sandbox_client_id=""),
            patch("app.services.ebay_auth.dev_mode.is_enabled", return_value=True),
            patch("app.services.ebay_auth.save_ebay_mode", saved.append),
        ):
            from app.services.ebay_auth import leave_unusable_sandbox, settings

            leave_unusable_sandbox()
            assert settings.ebay_use_sandbox is True
        assert saved == []
