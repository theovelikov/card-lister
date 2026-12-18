"""Tests for the /card-images proxy + disk cache (app.routers.card_images)."""

from __future__ import annotations

import pytest


class _FakeResponse:
    def __init__(self, content: bytes):
        self.content = content

    def raise_for_status(self):
        return None


class _SyncPool:
    """Stand-in for the warm ThreadPoolExecutor that runs work inline, so warm
    behaviour is deterministic in tests."""

    def submit(self, fn, *args):
        fn(*args)


@pytest.fixture
def proxy_client(tmp_path, monkeypatch):
    """Minimal app with only the card_images router, an isolated cache dir, and
    a mocked HTTP fetch that records how many times it ran."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routers import card_images

    monkeypatch.setattr(card_images, "CACHE_DIR", tmp_path / "card_images")
    monkeypatch.setattr(card_images, "_warm_pool", _SyncPool())

    fetches: list[str] = []

    def fake_get(url, *args, **kwargs):
        fetches.append(url)
        return _FakeResponse(b"\x89PNG\r\n\x1a\nFAKEIMAGEBYTES")

    monkeypatch.setattr(card_images._client, "get", fake_get)

    app = FastAPI()
    app.include_router(card_images.router)
    with TestClient(app, raise_server_exceptions=False) as client:
        client.fetches = fetches  # type: ignore[attr-defined]
        client.cache_dir = tmp_path / "card_images"  # type: ignore[attr-defined]
        yield client


GOOD_URL = "https://images.pokemontcg.io/base1/1.png"
GOOD_URL2 = "https://tcgplayer-cdn.tcgplayer.com/product/680449_200w.jpg"


def test_allowlisted_url_caches_and_serves(proxy_client):
    resp = proxy_client.get("/card-images", params={"url": GOOD_URL})

    assert resp.status_code == 200
    assert resp.content == b"\x89PNG\r\n\x1a\nFAKEIMAGEBYTES"
    assert "immutable" in resp.headers["cache-control"]
    # downloaded exactly once, and a file landed in the cache dir
    assert len(proxy_client.fetches) == 1
    assert list(proxy_client.cache_dir.iterdir())


def test_second_request_served_from_disk(proxy_client):
    proxy_client.get("/card-images", params={"url": GOOD_URL})
    resp = proxy_client.get("/card-images", params={"url": GOOD_URL})

    assert resp.status_code == 200
    # no second network fetch — served from disk
    assert len(proxy_client.fetches) == 1


def test_off_allowlist_host_rejected(proxy_client):
    resp = proxy_client.get("/card-images", params={"url": "http://evil.example/x.png"})

    assert resp.status_code == 400
    assert proxy_client.fetches == []  # never fetched


def test_local_file_served_from_disk(proxy_client):
    # Catalog rows for promo/reprint sets store a local /card-images/<id>.png path.
    proxy_client.cache_dir.mkdir(parents=True, exist_ok=True)
    (proxy_client.cache_dir / "mcd24-6.png").write_bytes(b"\x89PNGLOCALCARD")

    resp = proxy_client.get("/card-images/mcd24-6.png")
    assert resp.status_code == 200
    assert resp.content == b"\x89PNGLOCALCARD"
    assert "immutable" in resp.headers["cache-control"]
    assert proxy_client.fetches == []  # served from disk, never hit the network


def test_local_file_missing_404(proxy_client):
    proxy_client.cache_dir.mkdir(parents=True, exist_ok=True)
    assert proxy_client.get("/card-images/does-not-exist.png").status_code == 404


def test_local_file_path_traversal_blocked(proxy_client):
    proxy_client.cache_dir.mkdir(parents=True, exist_ok=True)
    # A traversal attempt must never escape the cache dir.
    assert proxy_client.get("/card-images/..%2f..%2fsecret.db").status_code == 404


def test_warm_batch_downloads_and_skips(proxy_client):
    resp = proxy_client.post(
        "/card-images/warm",
        json={"urls": [GOOD_URL, GOOD_URL2, GOOD_URL, "http://evil.example/x.png"]},
    )

    assert resp.status_code == 200
    # two unique allowlisted URLs queued; the dup and bad host dropped
    assert resp.json() == {"queued": 2, "cached": 0}
    assert len(proxy_client.fetches) == 2

    # warming again finds them already cached — no new fetches
    resp2 = proxy_client.post("/card-images/warm", json={"urls": [GOOD_URL, GOOD_URL2]})
    assert resp2.json() == {"queued": 0, "cached": 2}
    assert len(proxy_client.fetches) == 2
