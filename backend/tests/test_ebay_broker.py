import asyncio
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import config
from app.main import app
from app.routers import auth
from app.services import ebay_auth, ebay_broker

BROKER = "https://broker.test"
REAL_FETCH = ebay_broker._fetch_site_config


@pytest.fixture
def broker_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "EBAY_KEYS_PATH", tmp_path / "ebay_keys.json")
    monkeypatch.setattr(config, "_stored_ebay_keys", None)
    for field in (
        "ebay_client_id",
        "ebay_client_secret",
        "ebay_ru_name",
        "ebay_sandbox_client_id",
        "ebay_sandbox_client_secret",
        "ebay_sandbox_ru_name",
    ):
        monkeypatch.setattr(config.settings, field, "")
    monkeypatch.setattr(config.settings, "ebay_use_sandbox", True)
    monkeypatch.setenv("CARDLISTER_EBAY_BROKER_URL", BROKER)
    monkeypatch.setattr(ebay_auth, "DATA_DIR", tmp_path)
    saved_modes: list[bool] = []
    monkeypatch.setattr(ebay_auth, "save_ebay_mode", saved_modes.append)
    monkeypatch.setattr(auth, "DESKTOP", True)
    monkeypatch.setattr(ebay_broker, "_pending_states", {})
    return {"dir": tmp_path, "modes": saved_modes}


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:47615", raise_server_exceptions=False)


def _login_state(client) -> str:
    url = urlparse(client.get("/api/auth/ebay/login").json()["auth_url"])
    return parse_qs(url.query)["state"][0]


def _write_tokens(directory, env: str, **fields) -> None:
    data = {
        "access_token": "old-access",
        "refresh_token": "v^1.1#refresh",
        "expires_at": time.time() - 10,
        "refresh_token_expires_at": time.time() + 1000,
    }
    data.update(fields)
    (directory / f"ebay_tokens_{env}.json").write_text(json.dumps(data))


def test_login_points_at_broker_with_real_port_and_fresh_state(client, broker_env):
    first = urlparse(client.get("/api/auth/ebay/login").json()["auth_url"])
    query = parse_qs(first.query)
    assert f"{first.scheme}://{first.netloc}{first.path}" == f"{BROKER}/ebay/login"
    assert query["port"] == ["47615"]
    state = query["state"][0]
    assert len(state) >= 32 and state in ebay_broker._pending_states
    assert _login_state(client) != state


def test_broker_callback_exchanges_code_and_stores_production_tokens(client, broker_env):
    state = _login_state(client)
    with respx.mock:
        route = respx.post(f"{BROKER}/ebay/token").respond(
            200,
            json={"access_token": "AT", "refresh_token": "RT", "expires_in": 7200, "refresh_token_expires_in": 9000},
        )
        resp = client.get(
            "/api/auth/ebay/broker-callback",
            params={"code": "v^1.1#i^1#code", "state": state},
            follow_redirects=False,
        )
    assert resp.status_code == 302
    assert resp.headers["location"] == "http://127.0.0.1:47615/settings/ebay?ebay_connected=true"
    assert json.loads(route.calls.last.request.content) == {"code": "v^1.1#i^1#code"}
    stored = json.loads((broker_env["dir"] / "ebay_tokens_production.json").read_text())
    assert stored["access_token"] == "AT" and stored["refresh_token"] == "RT" and stored["broker"] is True
    assert config.settings.ebay_use_sandbox is False
    assert broker_env["modes"] == [False]
    assert ebay_auth.get_auth_status()["connected"] is True


def test_broker_callback_rejects_unknown_or_reused_state(client, broker_env):
    state = _login_state(client)
    with respx.mock:
        route = respx.post(f"{BROKER}/ebay/token").respond(200, json={"access_token": "AT", "expires_in": 7200})
        forged = client.get(
            "/api/auth/ebay/broker-callback", params={"code": "c", "state": "forged-state"}, follow_redirects=False
        )
        client.get("/api/auth/ebay/broker-callback", params={"code": "c", "state": state}, follow_redirects=False)
        reused = client.get(
            "/api/auth/ebay/broker-callback", params={"code": "c", "state": state}, follow_redirects=False
        )
    for resp in (forged, reused):
        assert "ebay_error=" in resp.headers["location"]
        assert "ebay_connected" not in resp.headers["location"]
    assert route.call_count == 1


def test_broker_callback_reports_decline_and_broker_errors(client, broker_env):
    declined = client.get(
        "/api/auth/ebay/broker-callback",
        params={"error": "access_denied", "state": _login_state(client)},
        follow_redirects=False,
    )
    assert "cancelled" in parse_qs(urlparse(declined.headers["location"]).query)["ebay_error"][0]
    with respx.mock:
        respx.post(f"{BROKER}/ebay/token").respond(400, json={"error": "invalid_grant", "error_description": "expired"})
        failed = client.get(
            "/api/auth/ebay/broker-callback",
            params={"code": "c", "state": _login_state(client)},
            follow_redirects=False,
        )
    assert "expired" in parse_qs(urlparse(failed.headers["location"]).query)["ebay_error"][0]
    assert not (broker_env["dir"] / "ebay_tokens_production.json").exists()


def test_expired_broker_token_refreshes_through_broker(broker_env, monkeypatch):
    monkeypatch.setattr(config.settings, "ebay_use_sandbox", False)
    _write_tokens(broker_env["dir"], "production", broker=True)
    with respx.mock:
        route = respx.post(f"{BROKER}/ebay/refresh").respond(200, json={"access_token": "fresh", "expires_in": 7200})
        token = asyncio.run(ebay_auth.get_user_token())
    assert token == "fresh"
    assert json.loads(route.calls.last.request.content) == {"refresh_token": "v^1.1#refresh"}
    stored = json.loads((broker_env["dir"] / "ebay_tokens_production.json").read_text())
    assert stored["access_token"] == "fresh" and stored["broker"] is True


def test_broker_refresh_failure_returns_none(broker_env, monkeypatch):
    monkeypatch.setattr(config.settings, "ebay_use_sandbox", False)
    _write_tokens(broker_env["dir"], "production", broker=True)
    with respx.mock:
        respx.post(f"{BROKER}/ebay/refresh").mock(side_effect=httpx.ConnectError("down"))
        assert asyncio.run(ebay_auth.get_user_token()) is None


def test_own_keys_win_over_broker(client, broker_env, monkeypatch):
    config.save_ebay_keys("Own-PRD-1", "own-secret", "Own-RuName")
    monkeypatch.setattr(config.settings, "ebay_use_sandbox", False)
    url = urlparse(client.get("/api/auth/ebay/login").json()["auth_url"])
    assert url.netloc == "auth.ebay.com"
    assert parse_qs(url.query)["client_id"] == ["Own-PRD-1"]
    info = client.get("/api/app/info").json()["ebay"]
    assert info["mode"] == "own_keys" and info["broker_available"] is True

    _write_tokens(broker_env["dir"], "production")
    with respx.mock:
        own = respx.post(ebay_auth.PROD_TOKEN_URL).respond(200, json={"access_token": "own-fresh", "expires_in": 7200})
        assert asyncio.run(ebay_auth.get_user_token()) == "own-fresh"
    assert own.calls.last.request.headers["authorization"].startswith("Basic ")


def test_app_info_reports_sign_in_mode(client, broker_env, monkeypatch):
    ebay = client.get("/api/app/info").json()["ebay"]
    assert ebay["mode"] == "broker" and ebay["broker_available"] is True
    monkeypatch.delenv("CARDLISTER_EBAY_BROKER_URL")
    ebay = client.get("/api/app/info").json()["ebay"]
    assert ebay["mode"] == "none" and ebay["broker_available"] is False


def test_site_config_is_fetched_at_most_once_a_day(monkeypatch):
    monkeypatch.setattr(ebay_broker, "_fetch_site_config", REAL_FETCH)
    with respx.mock:
        route = respx.get(ebay_broker.SITE_CONFIG_URL).respond(200, json={"ebay_broker_url": "https://b.example/"})
        assert ebay_broker.broker_url() == "https://b.example"
        assert ebay_broker.broker_url() == "https://b.example"
        assert route.call_count == 1
        cached = json.loads(ebay_broker.CONFIG_CACHE_PATH.read_text())
        cached["fetched_at"] = time.time() - 2 * 86400
        ebay_broker.CONFIG_CACHE_PATH.write_text(json.dumps(cached))
        route.respond(200, json={"ebay_broker_url": "https://c.example"})
        assert ebay_broker.broker_url() == "https://c.example"
        assert route.call_count == 2


def test_site_config_failures_keep_the_cached_url(monkeypatch):
    monkeypatch.setattr(ebay_broker, "_fetch_site_config", REAL_FETCH)
    stale = {"fetched_at": time.time() - 2 * 86400, "ebay_broker_url": "https://b.example"}
    ebay_broker.CONFIG_CACHE_PATH.write_text(json.dumps(stale))
    with respx.mock:
        route = respx.get(ebay_broker.SITE_CONFIG_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
        assert ebay_broker.broker_url() == "https://b.example"
        assert ebay_broker.broker_url() == "https://b.example"
        assert route.call_count == 1


@pytest.mark.parametrize("body", [{"ebay_broker_url": "http://plain.example"}, {"ebay_broker_url": 5}, ["x"], {}])
def test_site_config_ignores_unusable_values(monkeypatch, body):
    monkeypatch.setattr(ebay_broker, "_fetch_site_config", REAL_FETCH)
    with respx.mock:
        respx.get(ebay_broker.SITE_CONFIG_URL).respond(200, json=body)
        assert ebay_broker.broker_url() == ""


def test_env_override_skips_discovery(monkeypatch):
    monkeypatch.setattr(ebay_broker, "_fetch_site_config", REAL_FETCH)
    monkeypatch.setenv("CARDLISTER_EBAY_BROKER_URL", "http://127.0.0.1:8787/")
    with respx.mock:
        route = respx.get(ebay_broker.SITE_CONFIG_URL).respond(200, json={"ebay_broker_url": "https://b.example"})
        assert ebay_broker.broker_url() == "http://127.0.0.1:8787"
        assert route.call_count == 0


def test_stateless_legacy_callback_never_uses_the_broker(client, broker_env):
    _login_state(client)
    with respx.mock:
        route = respx.post(f"{BROKER}/ebay/token").respond(200, json={"access_token": "AT", "expires_in": 7200})
        resp = client.get("/api/auth/ebay/callback", params={"code": "attacker-code"}, follow_redirects=False)
    assert resp.status_code == 400
    assert route.call_count == 0
    assert not (broker_env["dir"] / "ebay_tokens_production.json").exists()


def test_pasted_code_in_broker_mode_needs_a_login_the_app_started(client, broker_env):
    with respx.mock:
        route = respx.post(f"{BROKER}/ebay/token").respond(200, json={"access_token": "AT", "expires_in": 7200})
        unsolicited = client.post("/api/auth/ebay/exchange-code", json={"code": "attacker-code"})
        state = _login_state(client)
        pasted = client.post("/api/auth/ebay/exchange-code", json={"code": "my-code"})
        replayed = client.post("/api/auth/ebay/exchange-code", json={"code": "my-code"})
    assert unsolicited.status_code == 400 and "Start the eBay sign-in" in unsolicited.json()["detail"]
    assert pasted.status_code == 200 and pasted.json()["connected"] is True
    assert replayed.status_code == 400
    assert route.call_count == 1
    assert state not in ebay_broker._pending_states


def test_pasted_code_ignores_expired_login_states(client, broker_env, monkeypatch):
    ebay_broker._pending_states["stale"] = time.time() - ebay_broker.STATE_TTL_SECONDS - 1
    with respx.mock:
        route = respx.post(f"{BROKER}/ebay/token").respond(200, json={"access_token": "AT", "expires_in": 7200})
        resp = client.post("/api/auth/ebay/exchange-code", json={"code": "c"})
    assert resp.status_code == 400 and route.call_count == 0


def test_own_keys_callback_and_pasted_code_exchange_with_own_keys(client, broker_env, monkeypatch):
    config.save_ebay_keys("Own-PRD-1", "own-secret", "Own-RuName")
    monkeypatch.setattr(config.settings, "ebay_use_sandbox", False)
    with respx.mock:
        broker = respx.post(f"{BROKER}/ebay/token").respond(200, json={"access_token": "B", "expires_in": 7200})
        own = respx.post(ebay_auth.PROD_TOKEN_URL).respond(200, json={"access_token": "own", "expires_in": 7200})
        callback = client.get("/api/auth/ebay/callback", params={"code": "c1"}, follow_redirects=False)
        pasted = client.post("/api/auth/ebay/exchange-code", json={"code": "c2"})
    assert callback.status_code == 307 and "ebay_connected=true" in callback.headers["location"]
    assert pasted.status_code == 200
    assert own.call_count == 2 and broker.call_count == 0
