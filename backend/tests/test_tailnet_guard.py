"""Tests for the Host/identity guard that fronts the app for Tailscale access.

The API is effectively unauthenticated in local dev, so the guard is what keeps
phone access from becoming public access. It runs before routing, so these
tests probe an unrouted path: a request the guard lets through 404s, one it
rejects 403s.

The probe sits under /api/ because non-API paths fall back to index.html for
SPA client-side routing (see test_spa_fallback.py), which would mask the
difference between "allowed" and "rejected" behind a 200.
"""

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

PROBE = "/api/__tailnet_guard_probe__"
TAILNET_HOST = "my-laptop.example-tailnet.ts.net"
ALLOWED_LOGIN = "owner@example.com"


@pytest.fixture
def client():
    # No `with` block: the guard sits above routing, so these tests need no
    # lifespan (DB init, background supervisors, watcher).
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def tailnet_configured(monkeypatch):
    monkeypatch.setattr(settings, "tailnet_host", TAILNET_HOST)
    monkeypatch.setattr(settings, "tailnet_allowed_logins", [ALLOWED_LOGIN])


class TestLoopbackHosts:
    @pytest.mark.parametrize(
        "host",
        ["localhost:8000", "127.0.0.1:8000", "[::1]:8000", "testserver"],
    )
    def test_loopback_passes_through(self, client, tailnet_configured, host):
        """Laptop dev, the Vite proxy, and the Chrome extension all use these."""
        resp = client.get(PROBE, headers={"Host": host})
        assert resp.status_code == 404


class TestTailnetHost:
    def test_allowed_login_passes(self, client, tailnet_configured):
        resp = client.get(
            PROBE,
            headers={"Host": f"{TAILNET_HOST}:8443", "Tailscale-User-Login": ALLOWED_LOGIN},
        )
        assert resp.status_code == 404

    def test_login_match_is_case_insensitive(self, client, tailnet_configured):
        resp = client.get(
            PROBE,
            headers={"Host": TAILNET_HOST, "Tailscale-User-Login": ALLOWED_LOGIN.upper()},
        )
        assert resp.status_code == 404

    def test_missing_identity_header_is_rejected(self, client, tailnet_configured):
        """This is the shape of a Funnel request — Funnel injects no identity."""
        resp = client.get(PROBE, headers={"Host": f"{TAILNET_HOST}:8443"})
        assert resp.status_code == 403
        assert resp.json() == {"detail": "Forbidden"}

    def test_non_allowlisted_login_is_rejected(self, client, tailnet_configured):
        resp = client.get(
            PROBE,
            headers={"Host": TAILNET_HOST, "Tailscale-User-Login": "someone-else@example.com"},
        )
        assert resp.status_code == 403

    def test_empty_allowlist_accepts_any_tailnet_identity(self, client, monkeypatch):
        monkeypatch.setattr(settings, "tailnet_host", TAILNET_HOST)
        monkeypatch.setattr(settings, "tailnet_allowed_logins", [])
        resp = client.get(PROBE, headers={"Host": TAILNET_HOST, "Tailscale-User-Login": "anyone@example.com"})
        assert resp.status_code == 404

    def test_empty_allowlist_still_requires_an_identity(self, client, monkeypatch):
        monkeypatch.setattr(settings, "tailnet_host", TAILNET_HOST)
        monkeypatch.setattr(settings, "tailnet_allowed_logins", [])
        assert client.get(PROBE, headers={"Host": TAILNET_HOST}).status_code == 403


class TestOtherHosts:
    def test_unknown_host_is_rejected(self, client, tailnet_configured):
        """A browser tricked into resolving evil.example to 127.0.0.1."""
        resp = client.get(PROBE, headers={"Host": "evil.example"})
        assert resp.status_code == 403

    def test_identity_header_does_not_rescue_an_unknown_host(self, client, tailnet_configured):
        resp = client.get(PROBE, headers={"Host": "evil.example", "Tailscale-User-Login": ALLOWED_LOGIN})
        assert resp.status_code == 403

    def test_unset_tailnet_host_allows_loopback_only(self, client, monkeypatch):
        monkeypatch.setattr(settings, "tailnet_host", "")
        monkeypatch.setattr(settings, "tailnet_allowed_logins", [])
        assert client.get(PROBE, headers={"Host": "localhost"}).status_code == 404
        blocked = client.get(PROBE, headers={"Host": TAILNET_HOST, "Tailscale-User-Login": ALLOWED_LOGIN})
        assert blocked.status_code == 403
