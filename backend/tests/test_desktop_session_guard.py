import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config
from app.infrastructure import desktop_guard
from app.infrastructure.desktop_guard import SESSION_COOKIE
from app.main import app, uploads_dir

TOKEN = "s3cr3t-per-launch-token"
BACKEND_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture
def desktop(monkeypatch):
    monkeypatch.setattr(config, "DESKTOP", True)
    monkeypatch.setattr(config, "SESSION_TOKEN", TOKEN)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def signed_in(desktop):
    desktop.cookies.set(SESSION_COOKIE, TOKEN)
    return desktop


@pytest.mark.parametrize(
    "path",
    ["/api/app/dev-mode", "/api/app/backup", "/uploads/x.png", "/card-images/x.png", "/openapi.json", "/docs"],
)
def test_requests_without_the_cookie_are_refused(desktop, path):
    assert desktop.get(path).status_code == 401


@pytest.mark.parametrize("cookie", ["", "wrong", TOKEN[:-1], TOKEN + "x"])
def test_a_wrong_cookie_is_refused(desktop, cookie):
    desktop.cookies.set(SESSION_COOKIE, cookie)
    assert desktop.get("/api/app/dev-mode").status_code == 401


def test_the_matching_cookie_reaches_the_api(signed_in):
    assert signed_in.get("/api/app/dev-mode").status_code == 200


def test_health_and_browser_callbacks_stay_open(desktop):
    assert desktop.get("/api/health").status_code == 200
    broker = desktop.get("/api/auth/ebay/broker-callback", params={"state": "nope"}, follow_redirects=False)
    assert broker.status_code == 302
    own = desktop.get("/api/auth/ebay/callback", params={"state": "nope"}, follow_redirects=False)
    assert own.status_code == 302


def test_cross_site_api_requests_are_refused_even_with_the_cookie(signed_in):
    cross = {"Sec-Fetch-Site": "cross-site"}
    assert signed_in.get("/api/app/dev-mode", headers=cross).status_code == 403
    assert signed_in.get("/api/app/dev-mode", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200
    callback = signed_in.get("/api/auth/ebay/broker-callback", headers=cross, follow_redirects=False)
    assert callback.status_code == 302


@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://127.0.0.1:3000", "chrome-extension://abcdef"])
def test_desktop_writes_trust_only_the_apps_own_origin(signed_in, origin):
    assert signed_in.put("/api/app/dev-mode", json={"enabled": False}, headers={"Origin": origin}).status_code == 403
    own = signed_in.put("/api/app/dev-mode", json={"enabled": False}, headers={"Origin": "http://testserver"})
    assert own.status_code == 200


def test_browser_landing_page_is_a_notice_not_the_app(desktop):
    resp = desktop.get("/settings/ebay", params={"ebay_error": "<script>alert(1)</script>"})
    assert resp.status_code == 200
    assert "&lt;script&gt;" in resp.text
    assert "<script>" not in resp.text
    connected = desktop.get("/settings", params={"ebay_connected": "true"})
    assert "eBay is connected." in connected.text


def test_without_a_token_nothing_is_enforced(monkeypatch):
    monkeypatch.setattr(config, "DESKTOP", True)
    monkeypatch.setattr(config, "SESSION_TOKEN", "")
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/api/app/dev-mode").status_code == 200


def test_every_server_route_is_behind_the_guard():
    paths = {route.path for route in app.routes if getattr(route, "path", "") not in ("", "/")}
    unguarded = sorted(path for path in paths if not desktop_guard.is_protected(path))
    assert unguarded == []


def test_app_pages_refuse_framing(signed_in):
    resp = signed_in.get("/api/health")
    assert resp.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in resp.headers["content-security-policy"]
    notice = TestClient(app).get("/")
    assert notice.headers["x-frame-options"] == "DENY"


def test_uploads_are_served_sandboxed(signed_in):
    target = uploads_dir / "guard-test" / "card.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("<script>alert(1)</script>")
    try:
        resp = signed_in.get("/uploads/guard-test/card.html")
    finally:
        target.unlink()
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-security-policy"].startswith("sandbox")
    assert resp.headers["x-frame-options"] == "DENY"


def test_desktop_env_wires_the_token_and_drops_dev_cors(tmp_path):
    script = textwrap.dedent(
        f"""
        from fastapi.testclient import TestClient
        from app.main import app
        client = TestClient(app, raise_server_exceptions=False)
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/app/dev-mode").status_code == 401
        client.cookies.set("{SESSION_COOKIE}", "{TOKEN}")
        resp = client.get("/api/app/dev-mode", headers={{"Origin": "http://localhost:5173"}})
        assert resp.status_code == 200, resp.status_code
        assert "access-control-allow-origin" not in resp.headers
        print("ok")
        """
    )
    env = {
        **os.environ,
        "CARDLISTER_DESKTOP": "1",
        "CARDLISTER_SESSION_TOKEN": TOKEN,
        "CARDLISTER_DATA_DIR": str(tmp_path),
    }
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=BACKEND_DIR, env=env, capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().endswith("ok")


def test_electron_and_backend_agree_on_the_cookie_and_env_names():
    desktop_src = BACKEND_DIR.parent / "desktop" / "src"
    assert f'"{SESSION_COOKIE}"' in (desktop_src / "session.js").read_text()
    assert "CARDLISTER_SESSION_TOKEN: sessionToken" in (desktop_src / "backend.js").read_text()
