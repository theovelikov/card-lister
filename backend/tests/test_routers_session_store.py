"""Tests for the session store router (local_dev SQLite mode), focused on
atomic listed-platform marking and clobber protection on full upserts."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from unittest.mock import MagicMock, patch

import pytest

# Ensure optional deps are available (may not be installed in test env)
for _mod in ("jwt", "asyncpg", "stripe"):
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()

from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@dataclass
class _FakeUser:
    id: str = "test-user"
    email: str = "test@test.com"
    display_name: str | None = None
    avatar_url: str | None = None


@pytest.fixture
def store_client(tmp_path):
    """TestClient with isolated SQLite DB for the session store."""
    db_path = tmp_path / "session_store.db"
    db_dir = tmp_path

    with (
        patch("app.db.session_store_db._SQLITE_PATH", db_path),
        patch("app.db.session_store_db._SQLITE_DIR", db_dir),
        patch("app.db.session_store_db._sqlite_initialized", False),
        patch("app.db.session_store_db._store", None),
        patch("app.config.settings.local_dev", True),
    ):
        from app.auth.dependencies import get_current_user
        from app.main import app

        app.dependency_overrides[get_current_user] = lambda: _FakeUser()
        try:
            with TestClient(app, raise_server_exceptions=False) as client:
                yield client
        finally:
            app.dependency_overrides.pop(get_current_user, None)


def _session_body(session_id: str, **overrides) -> dict:
    session = {
        "id": session_id,
        "name": "Test Session",
        "createdAt": "2026-06-01T00:00:00Z",
        "updatedAt": "2026-06-01T00:00:00Z",
        "cardCount": 0,
        "identifiedCount": 0,
        "cards": [],
        "sessions": [],
        "settings": {},
        **overrides,
    }
    summary = {
        "id": session_id,
        "name": session["name"],
        "createdAt": session["createdAt"],
        "updatedAt": session["updatedAt"],
        "cardCount": session["cardCount"],
        "identifiedCount": session["identifiedCount"],
        "previewCards": [],
    }
    if "listedPlatforms" in overrides:
        summary["listedPlatforms"] = overrides["listedPlatforms"]
    return {"session": session, "summary": summary}


def _put_session(client, session_id: str, **overrides):
    resp = client.put(f"/api/session-store/{session_id}", json=_session_body(session_id, **overrides))
    assert resp.status_code == 200
    return resp


def _get_summary(client, session_id: str, platform: str | None = None) -> dict | None:
    params = {"limit": 50}
    if platform:
        params["platform"] = platform
    resp = client.get("/api/session-store/", params=params)
    assert resp.status_code == 200
    return next((s for s in resp.json()["summaries"] if s["id"] == session_id), None)


# ---------------------------------------------------------------------------
# Atomic platform marking
# ---------------------------------------------------------------------------


class TestUpdateListedPlatforms:
    def test_add_platform(self, store_client):
        _put_session(store_client, "s1")

        resp = store_client.post("/api/session-store/s1/platforms", json={"platforms": ["tcgplayer"]})
        assert resp.status_code == 200
        assert resp.json()["listedPlatforms"] == ["tcgplayer"]

        # Full session blob is updated too
        full = store_client.get("/api/session-store/s1").json()
        assert full["listedPlatforms"] == ["tcgplayer"]

        # Summary column drives badges and the platform filter
        assert _get_summary(store_client, "s1")["listedPlatforms"] == ["tcgplayer"]
        assert _get_summary(store_client, "s1", platform="tcgplayer") is not None

    def test_add_merges_and_is_idempotent(self, store_client):
        _put_session(store_client, "s1")

        store_client.post("/api/session-store/s1/platforms", json={"platforms": ["tcgplayer"]})
        resp = store_client.post("/api/session-store/s1/platforms", json={"platforms": ["ebay"]})
        assert resp.json()["listedPlatforms"] == ["tcgplayer", "ebay"]

        resp = store_client.post("/api/session-store/s1/platforms", json={"platforms": ["ebay"]})
        assert resp.json()["listedPlatforms"] == ["tcgplayer", "ebay"]

    def test_set_replaces_and_clears(self, store_client):
        _put_session(store_client, "s1")
        store_client.post("/api/session-store/s1/platforms", json={"platforms": ["tcgplayer", "ebay"]})

        resp = store_client.post(
            "/api/session-store/s1/platforms",
            json={"platforms": ["ebay"], "mode": "set"},
        )
        assert resp.json()["listedPlatforms"] == ["ebay"]

        # Clearing via set [] stores NULL and matches the unpublished filter
        resp = store_client.post("/api/session-store/s1/platforms", json={"platforms": [], "mode": "set"})
        assert resp.json()["listedPlatforms"] == []
        assert _get_summary(store_client, "s1")["listedPlatforms"] is None
        assert _get_summary(store_client, "s1", platform="unpublished") is not None

    def test_unknown_session_404(self, store_client):
        resp = store_client.post("/api/session-store/nope/platforms", json={"platforms": ["tcgplayer"]})
        assert resp.status_code == 404

    def test_invalid_platform_422(self, store_client):
        _put_session(store_client, "s1")
        resp = store_client.post("/api/session-store/s1/platforms", json={"platforms": ["amazon"]})
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Clobber protection on full upserts
# ---------------------------------------------------------------------------


class TestUpsertPreservesPlatforms:
    def test_stale_full_put_does_not_clobber(self, store_client):
        """A full session PUT (e.g. the app-state autosave) carrying no
        listedPlatforms must not erase a mark set via the atomic endpoint."""
        _put_session(store_client, "s1")
        store_client.post("/api/session-store/s1/platforms", json={"platforms": ["tcgplayer"]})

        # Stale autosave-style PUT: blob and summary both lack the field
        _put_session(store_client, "s1", cardCount=5)

        assert _get_summary(store_client, "s1")["listedPlatforms"] == ["tcgplayer"]
        full = store_client.get("/api/session-store/s1").json()
        assert full["listedPlatforms"] == ["tcgplayer"]
        assert full["cardCount"] == 5  # the rest of the upsert still applied

    def test_stale_full_put_with_old_value_does_not_clobber(self, store_client):
        _put_session(store_client, "s1", listedPlatforms=["ebay"])
        store_client.post("/api/session-store/s1/platforms", json={"platforms": ["tcgplayer"]})

        # Re-PUT the stale session that still says only ["ebay"]
        _put_session(store_client, "s1", listedPlatforms=["ebay"])

        assert _get_summary(store_client, "s1")["listedPlatforms"] == ["ebay", "tcgplayer"]
        assert store_client.get("/api/session-store/s1").json()["listedPlatforms"] == ["ebay", "tcgplayer"]

    def test_insert_honors_summary_platforms(self, store_client):
        _put_session(store_client, "s1", listedPlatforms=["ebay"])

        assert _get_summary(store_client, "s1")["listedPlatforms"] == ["ebay"]
        assert store_client.get("/api/session-store/s1").json()["listedPlatforms"] == ["ebay"]
        assert _get_summary(store_client, "s1", platform="ebay") is not None


# ---------------------------------------------------------------------------
# Server-side scan rotation
# ---------------------------------------------------------------------------


class TestRotatePreview:
    @pytest.fixture
    def scan(self, tmp_path):
        """A landscape scan under an isolated uploads dir, red in the top-left."""
        from PIL import Image

        path = tmp_path / "uploads" / "watcher" / "w1" / "Box7-16" / "img_0019.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (80, 40), "white")
        img.putpixel((0, 0), (255, 0, 0))
        img.save(path)
        with patch("app.infrastructure.local_images.UPLOADS_DIR", tmp_path / "uploads"):
            yield path

    def test_rotates_full_res_file_in_place(self, store_client, scan):
        from PIL import Image

        resp = store_client.post(
            "/api/session-store/rotate-preview",
            json={"preview": "/uploads/watcher/w1/Box7-16/img_0019.png"},
        )
        assert resp.status_code == 200
        # The stored path is unchanged — the card keeps pointing at the original
        assert resp.json()["preview"] == "/uploads/watcher/w1/Box7-16/img_0019.png"

        with Image.open(scan) as rotated:
            assert rotated.size == (40, 80)  # portrait now, at full resolution
            # Clockwise: the top-left pixel lands top-right
            assert rotated.getpixel((39, 0)) == (255, 0, 0)

    def test_rotation_accumulates(self, store_client, scan):
        from PIL import Image

        for _ in range(2):
            store_client.post(
                "/api/session-store/rotate-preview",
                json={"preview": "/uploads/watcher/w1/Box7-16/img_0019.png"},
            )

        with Image.open(scan) as rotated:
            assert rotated.size == (80, 40)
            assert rotated.getpixel((79, 39)) == (255, 0, 0)  # 180° from the corner

    def test_rejects_path_traversal(self, store_client, scan):
        secret = scan.parent.parent.parent.parent.parent / "secret.png"
        secret.write_bytes(b"not an image")

        resp = store_client.post(
            "/api/session-store/rotate-preview",
            json={"preview": "/uploads/../secret.png"},
        )
        assert resp.status_code == 404
        assert secret.read_bytes() == b"not an image"

    def test_rejects_non_upload_preview(self, store_client, scan):
        resp = store_client.post(
            "/api/session-store/rotate-preview",
            json={"preview": "data:image/jpeg;base64,abc"},
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Card quad within a scan
# ---------------------------------------------------------------------------


_QUAD_URL = "/uploads/watcher/w1/Box7-16/card.png"


class TestScanCardQuad:
    @pytest.fixture
    def card_scan(self, tmp_path):
        """A card-shaped light rectangle offset inside a dark frame."""
        from PIL import Image

        from app.routers.session_store import _CARD_QUAD_CACHE

        _CARD_QUAD_CACHE.clear()
        path = tmp_path / "uploads" / "watcher" / "w1" / "Box7-16" / "card.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (520, 600), (12, 12, 12))
        img.paste(Image.new("RGB", (400, 560), (230, 225, 215)), (60, 20))
        img.save(path)
        with patch("app.infrastructure.local_images.UPLOADS_DIR", tmp_path / "uploads"):
            yield path

    def test_returns_card_quad(self, store_client, card_scan):
        resp = store_client.get("/api/session-store/scan-card-quad", params={"preview": _QUAD_URL})
        assert resp.status_code == 200
        tl, tr, br, bl = resp.json()["quad"]
        assert tl == [pytest.approx(60 / 520, abs=0.01), pytest.approx(20 / 600, abs=0.01)]
        assert tr == [pytest.approx(460 / 520, abs=0.01), pytest.approx(20 / 600, abs=0.01)]
        assert br == [pytest.approx(460 / 520, abs=0.01), pytest.approx(580 / 600, abs=0.01)]
        assert bl == [pytest.approx(60 / 520, abs=0.01), pytest.approx(580 / 600, abs=0.01)]

    def test_null_when_no_card_detected(self, store_client, card_scan):
        from PIL import Image

        Image.new("RGB", (520, 600), (128, 128, 128)).save(card_scan)
        resp = store_client.get("/api/session-store/scan-card-quad", params={"preview": _QUAD_URL})
        assert resp.status_code == 200
        assert resp.json()["quad"] is None

    def test_cache_follows_the_file(self, store_client, card_scan):
        """Rotating rewrites the scan in place, so a quad cached under the old
        contents must not survive it."""
        from PIL import Image

        before = store_client.get("/api/session-store/scan-card-quad", params={"preview": _QUAD_URL}).json()["quad"]

        img = Image.new("RGB", (600, 520), (12, 12, 12))
        img.paste(Image.new("RGB", (560, 400), (230, 225, 215)), (20, 60))
        img.save(card_scan)

        after = store_client.get("/api/session-store/scan-card-quad", params={"preview": _QUAD_URL}).json()["quad"]
        assert after is not None
        assert after != before

    def test_rejects_path_traversal(self, store_client, card_scan):
        resp = store_client.get(
            "/api/session-store/scan-card-quad",
            params={"preview": "/uploads/../secret.png"},
        )
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Scan/match alignment
# ---------------------------------------------------------------------------


class TestScanMatchAlignment:
    """The strip's second-order correction: null is always a safe answer, so the
    tests that matter are 'a real pair is corrected' and 'a wrong pair is not'."""

    @staticmethod
    def _card(seed: int):
        import numpy as np
        from PIL import Image

        rng = np.random.default_rng(seed)
        blocks = rng.integers(0, 255, (35, 25, 3), dtype=np.uint8)
        return Image.fromarray(blocks).resize((500, 700), Image.NEAREST)

    @pytest.fixture
    def scan_and_catalog(self, tmp_path):
        """A scan of one card, plus two catalog images: its own, and another's."""
        from PIL import Image

        from app.routers.session_store import _ALIGNMENT_CACHE, _CARD_QUAD_CACHE

        _CARD_QUAD_CACHE.clear()
        _ALIGNMENT_CACHE.clear()

        card, other = self._card(1), self._card(2)
        scan_path = tmp_path / "uploads" / "watcher" / "w1" / "Box7-16" / "card.png"
        scan_path.parent.mkdir(parents=True, exist_ok=True)
        frame = Image.new("RGB", (700, 900), (14, 14, 16))
        frame.paste(card.resize((420, 588)).rotate(-1.4, expand=True, resample=Image.BICUBIC), (130, 140))
        frame.save(scan_path)

        images = tmp_path / "card_images"
        images.mkdir(parents=True, exist_ok=True)
        card.save(images / "match.png")
        other.save(images / "other.png")

        with (
            patch("app.infrastructure.local_images.UPLOADS_DIR", tmp_path / "uploads"),
            patch("app.routers.card_images.CACHE_DIR", images),
        ):
            yield

    def _get(self, client, match: str):
        return client.get(
            "/api/session-store/scan-match-alignment",
            params={"preview": _QUAD_URL, "match": match},
        )

    def test_corrects_a_real_pair(self, store_client, scan_and_catalog):
        body = self._get(store_client, "/card-images/match.png").json()
        assert body["confidence"] > 0.7
        (a, b, tx), (c, d, ty) = body["affine"]
        # Near identity: the quad already did the bulk of the work, and this is
        # the ~1% it leaves behind.
        assert a == pytest.approx(1.0, abs=0.05)
        assert d == pytest.approx(1.0, abs=0.05)
        assert max(abs(b), abs(c), abs(tx), abs(ty)) < 0.05

    def test_null_for_a_mismatched_pair(self, store_client, scan_and_catalog):
        assert self._get(store_client, "/card-images/other.png").json()["affine"] is None

    def test_null_when_the_match_image_is_not_available(self, store_client, scan_and_catalog):
        assert self._get(store_client, "/card-images/nope.png").json()["affine"] is None
        assert self._get(store_client, "https://evil.example.com/card.png").json()["affine"] is None


# ---------------------------------------------------------------------------
# Ingest status column
# ---------------------------------------------------------------------------


class TestSessionStatus:
    """The ``status`` column is owned by the background ingest job. Client
    saves know nothing about it and must never write it."""

    @staticmethod
    def _store():
        from app.db.session_store_db import get_session_store

        return get_session_store()

    def test_legacy_session_reads_as_ready(self, store_client):
        _put_session(store_client, "s1")
        assert _get_summary(store_client, "s1")["status"] == "ready"
        assert store_client.get("/api/session-store/s1").json()["status"] == "ready"

    def test_client_save_does_not_demote_identifying_session(self, store_client):
        import anyio

        _put_session(store_client, "s1")
        anyio.run(self._store().set_status, "test-user", "s1", "identifying")
        assert _get_summary(store_client, "s1")["status"] == "identifying"

        # A full upsert from the browser — its summary has no status at all.
        _put_session(store_client, "s1", name="Renamed")

        assert _get_summary(store_client, "s1")["status"] == "identifying"
        assert _get_summary(store_client, "s1")["name"] == "Renamed"
        assert store_client.get("/api/session-store/s1").json()["status"] == "identifying"

    def test_errored_count_is_derived_from_cards(self, store_client):
        cards = [
            {"id": "c1", "preview": "", "sessionId": "u1", "status": "identified"},
            {"id": "c2", "preview": "", "sessionId": "u1", "status": "error"},
            {"id": "c3", "preview": "", "sessionId": "u1", "status": "pending"},
        ]
        _put_session(store_client, "s1", cards=cards, cardCount=3, identifiedCount=1)

        summary = _get_summary(store_client, "s1")
        assert summary["erroredCount"] == 1

    def test_list_identifying(self, store_client):
        import anyio

        _put_session(store_client, "s1")
        _put_session(store_client, "s2")
        anyio.run(self._store().set_status, "test-user", "s2", "identifying")

        rows = anyio.run(self._store().list_identifying)
        assert [r["id"] for r in rows] == ["s2"]
        assert rows[0]["userId"] == "test-user"
