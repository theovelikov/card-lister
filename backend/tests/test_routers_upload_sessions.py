"""Tests for the upload sessions CRUD router (local_dev SQLite mode)."""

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
def upload_client(tmp_path):
    """TestClient with isolated SQLite DB for upload sessions."""
    db_path = tmp_path / "upload_sessions.db"
    db_dir = tmp_path

    with (
        patch("app.db.upload_sessions_db._SQLITE_PATH", db_path),
        patch("app.db.upload_sessions_db._SQLITE_DIR", db_dir),
        patch("app.db.upload_sessions_db._sqlite_initialized", False),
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


# ---------------------------------------------------------------------------
# Session CRUD
# ---------------------------------------------------------------------------


class TestSessionCRUD:
    def test_create_session(self, upload_client):
        resp = upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Test Session",
                "language": "en",
                "mode": "front-back",
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["id"] == "s1"
        assert data["name"] == "Test Session"
        assert data["language"] == "en"

    def test_list_sessions_pagination(self, upload_client):
        for i in range(5):
            upload_client.post(
                "/api/upload-sessions/",
                json={
                    "id": f"s{i}",
                    "name": f"Session {i}",
                },
            )

        resp = upload_client.get("/api/upload-sessions/?limit=2&offset=0")
        data = resp.json()
        assert len(data["sessions"]) == 2
        assert data["has_more"] is True

        resp2 = upload_client.get("/api/upload-sessions/?limit=2&offset=4")
        data2 = resp2.json()
        assert len(data2["sessions"]) == 1
        assert data2["has_more"] is False

    def test_get_session(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "My Session",
            },
        )
        resp = upload_client.get("/api/upload-sessions/s1")
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == "s1"
        assert data["name"] == "My Session"
        assert data["cards"] == []

    def test_update_session(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Original",
            },
        )
        resp = upload_client.put(
            "/api/upload-sessions/s1",
            json={
                "name": "Updated",
                "card_count": 10,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "Updated"
        assert data["card_count"] == 10

    def test_update_session_not_found(self, upload_client):
        resp = upload_client.put(
            "/api/upload-sessions/nonexistent",
            json={
                "name": "X",
            },
        )
        assert resp.status_code == 404

    def test_update_session_empty_body(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "X",
            },
        )
        resp = upload_client.put("/api/upload-sessions/s1", json={})
        assert resp.status_code == 400

    def test_delete_session(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Doomed",
            },
        )
        resp = upload_client.delete("/api/upload-sessions/s1")
        assert resp.status_code == 204

        resp2 = upload_client.get("/api/upload-sessions/s1")
        assert resp2.status_code == 404

    def test_delete_session_not_found(self, upload_client):
        resp = upload_client.delete("/api/upload-sessions/nonexistent")
        assert resp.status_code == 404

    def test_update_session_with_settings_json(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "X",
            },
        )
        resp = upload_client.put(
            "/api/upload-sessions/s1",
            json={
                "settings_json": {"floor_price": 2.5, "title_template": "{name}"},
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["settings_json"]["floor_price"] == 2.5


# ---------------------------------------------------------------------------
# Card CRUD
# ---------------------------------------------------------------------------


class TestCardCRUD:
    def test_add_cards_session_not_found(self, upload_client):
        resp = upload_client.post(
            "/api/upload-sessions/nonexistent/cards",
            json={
                "cards": [{"id": "c1"}],
            },
        )
        assert resp.status_code == 404

    def test_add_cards_with_json_fields(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Session",
            },
        )
        resp = upload_client.post(
            "/api/upload-sessions/s1/cards",
            json={
                "cards": [
                    {
                        "id": "c1",
                        "status": "identified",
                        "result_json": {"top_match": {"card": {"id": "base1-25"}}},
                        "listing_json": {"price": 5.99},
                        "storage_json": {"locationLabel": "Box-A", "position": 1},
                    }
                ],
            },
        )
        assert resp.status_code == 201
        card = resp.json()["cards"][0]
        assert card["result_json"]["top_match"]["card"]["id"] == "base1-25"
        assert card["listing_json"]["price"] == 5.99
        assert card["storage_json"]["locationLabel"] == "Box-A"

    def test_update_card(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Session",
            },
        )
        upload_client.post(
            "/api/upload-sessions/s1/cards",
            json={
                "cards": [{"id": "c1", "status": "pending"}],
            },
        )

        resp = upload_client.put(
            "/api/upload-sessions/s1/cards/c1",
            json={
                "status": "identified",
                "result_json": {"top_match": {"card": {"id": "xy1-1"}}},
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "identified"
        assert data["result_json"]["top_match"]["card"]["id"] == "xy1-1"

    def test_update_card_not_found(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Session",
            },
        )
        resp = upload_client.put(
            "/api/upload-sessions/s1/cards/nonexistent",
            json={
                "status": "error",
            },
        )
        assert resp.status_code == 404

    def test_update_card_empty_body(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Session",
            },
        )
        upload_client.post(
            "/api/upload-sessions/s1/cards",
            json={
                "cards": [{"id": "c1"}],
            },
        )
        resp = upload_client.put("/api/upload-sessions/s1/cards/c1", json={})
        assert resp.status_code == 400

    def test_bulk_update_cards(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Session",
            },
        )
        upload_client.post(
            "/api/upload-sessions/s1/cards",
            json={
                "cards": [
                    {"id": "c1", "status": "pending"},
                    {"id": "c2", "status": "pending"},
                    {"id": "c3", "status": "pending"},
                ],
            },
        )

        resp = upload_client.put(
            "/api/upload-sessions/s1/cards",
            json={
                "card_ids": ["c1", "c3"],
                "updates": {"status": "identified"},
            },
        )
        assert resp.status_code == 200
        cards = resp.json()["cards"]
        statuses = {c["id"]: c["status"] for c in cards}
        assert statuses["c1"] == "identified"
        assert statuses["c3"] == "identified"

    def test_delete_card(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Session",
            },
        )
        upload_client.post(
            "/api/upload-sessions/s1/cards",
            json={
                "cards": [{"id": "c1"}, {"id": "c2"}],
            },
        )

        resp = upload_client.delete("/api/upload-sessions/s1/cards/c1")
        assert resp.status_code == 204

        # Verify only c2 remains
        session = upload_client.get("/api/upload-sessions/s1").json()
        assert len(session["cards"]) == 1
        assert session["cards"][0]["id"] == "c2"

    def test_delete_card_not_found(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Session",
            },
        )
        resp = upload_client.delete("/api/upload-sessions/s1/cards/nonexistent")
        assert resp.status_code == 404

    def test_cards_upsert_on_readd(self, upload_client):
        """Adding a card with the same ID should update, not duplicate."""
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Session",
            },
        )
        upload_client.post(
            "/api/upload-sessions/s1/cards",
            json={
                "cards": [{"id": "c1", "status": "pending"}],
            },
        )
        # Re-add with updated status
        upload_client.post(
            "/api/upload-sessions/s1/cards",
            json={
                "cards": [{"id": "c1", "status": "identified"}],
            },
        )

        session = upload_client.get("/api/upload-sessions/s1").json()
        c1_cards = [c for c in session["cards"] if c["id"] == "c1"]
        assert len(c1_cards) == 1
        assert c1_cards[0]["status"] == "identified"

    def test_get_session_includes_cards(self, upload_client):
        upload_client.post(
            "/api/upload-sessions/",
            json={
                "id": "s1",
                "name": "Session",
            },
        )
        upload_client.post(
            "/api/upload-sessions/s1/cards",
            json={
                "cards": [
                    {"id": "c1", "sort_order": 2},
                    {"id": "c2", "sort_order": 1},
                ],
            },
        )

        session = upload_client.get("/api/upload-sessions/s1").json()
        assert len(session["cards"]) == 2
        # Should be ordered by sort_order
        assert session["cards"][0]["id"] == "c2"
        assert session["cards"][1]["id"] == "c1"
