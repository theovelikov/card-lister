"""Tests for SPA deep-link fallback.

React Router owns routes like /inventory that have no file on disk. Serving the
built SPA without a fallback 404s every deep link and every refresh — invisible
during laptop dev because the Vite dev server handles it, but the first thing
you hit when opening the app on a phone.
"""

import pytest
from fastapi.testclient import TestClient

from app.config import FRONTEND_DIR as frontend_dir
from app.main import app

pytestmark = pytest.mark.skipif(not frontend_dir.exists(), reason="frontend/dist not built; SPA mount is inactive")


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


class TestClientRoutes:
    @pytest.mark.parametrize(
        "path",
        ["/inventory", "/review/abc123"],
    )
    def test_deep_link_serves_the_spa(self, client, path):
        resp = client.get(path)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/html")
        assert '<div id="root">' in resp.text or "<script" in resp.text

    def test_root_still_serves_the_spa(self, client):
        resp = client.get("/")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/html")


class TestFallbackExclusions:
    def test_unknown_api_path_stays_a_json_404(self, client):
        """An API typo must not get HTML with a 200 — clients parse this."""
        resp = client.get("/api/definitely-not-a-route")
        assert resp.status_code == 404
        assert "text/html" not in resp.headers["content-type"]

    def test_missing_asset_stays_404(self, client):
        """A missing bundle must 404, not return HTML under a JS MIME type."""
        assert client.get("/assets/does-not-exist.js").status_code == 404

    def test_real_api_route_is_unaffected(self, client):
        assert client.get("/api/health").status_code == 200
