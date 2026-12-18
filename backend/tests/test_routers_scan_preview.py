"""Scanned-photo lookup + serving for inventory slots.

Covers the SKU/storage-location join (``scan_preview_index``) and the
``/api/inventory/scan-preview`` endpoint: ``/uploads`` previews redirect, inline
``data:`` previews stream decoded bytes, and unmatched slots 404.
"""

import base64
import json
import sqlite3

import pytest

from app.services import scan_preview_index

# 1x1 transparent PNG.
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
_DATA_URI = "data:image/png;base64," + base64.b64encode(_PNG).decode()


def _write_session_store(path):
    """Build a minimal session_store.db with two scanned cards:
    one with a /uploads URL preview, one with an inline base64 preview."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE session_store (id TEXT, user_id TEXT, data TEXT NOT NULL)")
    session = {
        "cards": [
            {
                "id": "card-url",
                "preview": "/uploads/watcher/w1/Box3-8/img_0001.png",
                "backPreview": "/uploads/watcher/w1/Box3-8/img_0002.png",
                "storage": {"locationLabel": "Box3-8", "position": 1},
            },
            {
                "id": "card-b64",
                "preview": _DATA_URI,
                "storage": {"locationLabel": "Box A", "position": 7},
            },
            {
                # No storage info — must be ignored by the index.
                "id": "card-nostorage",
                "preview": _DATA_URI,
            },
        ]
    }
    conn.execute(
        "INSERT INTO session_store (id, user_id, data) VALUES (?, ?, ?)",
        ("watcher-w1-box3-8", "u1", json.dumps(session)),
    )
    conn.commit()
    conn.close()


@pytest.fixture
def scan_store(tmp_path, monkeypatch):
    """Point scan_preview_index at an isolated session_store.db and reset cache."""
    db_path = tmp_path / "session_store.db"
    _write_session_store(db_path)
    monkeypatch.setattr(scan_preview_index, "_DB_PATH", db_path)
    monkeypatch.setattr(scan_preview_index, "_cache", {"mtime": None, "index": {}})
    return db_path


def test_has_scan(scan_store):
    assert scan_preview_index.has_scan("Box3-8-1") is True
    assert scan_preview_index.has_scan("Box A-7") is True
    assert scan_preview_index.has_scan("Nope-999") is False


def test_get_index_missing_db_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(scan_preview_index, "_DB_PATH", tmp_path / "absent.db")
    monkeypatch.setattr(scan_preview_index, "_cache", {"mtime": None, "index": {}})
    assert scan_preview_index.get_index() == {}


def test_endpoint_uploads_redirects(app_client, scan_store):
    resp = app_client.get("/api/inventory/scan-preview", params={"location": "Box3-8-1"}, follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"] == "/uploads/watcher/w1/Box3-8/img_0001.png"


def test_scan_locations_endpoint(app_client, scan_store):
    resp = app_client.get("/api/inventory/scan-locations")
    assert resp.status_code == 200
    assert set(resp.json()["locations"]) == {"Box3-8-1", "Box A-7"}


def test_endpoint_base64_streams_image(app_client, scan_store):
    resp = app_client.get("/api/inventory/scan-preview", params={"location": "Box A-7"})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.content == _PNG


def test_endpoint_back_side(app_client, scan_store):
    resp = app_client.get(
        "/api/inventory/scan-preview",
        params={"location": "Box3-8-1", "side": "back"},
        follow_redirects=False,
    )
    assert resp.status_code == 307
    assert resp.headers["location"].endswith("img_0002.png")


def test_endpoint_missing_slot_404(app_client, scan_store):
    resp = app_client.get("/api/inventory/scan-preview", params={"location": "Nope-999"})
    assert resp.status_code == 404


def test_endpoint_rejects_bad_side(app_client, scan_store):
    resp = app_client.get("/api/inventory/scan-preview", params={"location": "Box3-8-1", "side": "sideways"})
    assert resp.status_code == 422


@pytest.fixture
def hostile_store(tmp_path, monkeypatch):
    db_path = tmp_path / "session_store.db"
    previews = {
        "Bad-1": "data:text/html;base64," + base64.b64encode(b"<script>alert(1)</script>").decode(),
        "Bad-2": "data:image/svg+xml;base64," + base64.b64encode(b"<svg onload='alert(1)'/>").decode(),
        "Bad-3": "/uploads/../ebay_tokens_production.json",
        "Bad-4": "https://evil.example/x.png",
        "Bad-5": "/api/app/backup",
    }
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE session_store (id TEXT, user_id TEXT, data TEXT NOT NULL)")
    cards = [
        {"id": f"card-{n}", "preview": preview, "storage": {"locationLabel": label.split("-")[0], "position": n}}
        for n, (label, preview) in enumerate(previews.items(), start=1)
    ]
    conn.execute("INSERT INTO session_store VALUES (?, ?, ?)", ("s1", "u1", json.dumps({"cards": cards})))
    conn.commit()
    conn.close()
    monkeypatch.setattr(scan_preview_index, "_DB_PATH", db_path)
    monkeypatch.setattr(scan_preview_index, "_cache", {"mtime": None, "index": {}})
    return [f"Bad-{n}" for n in range(1, len(previews) + 1)]


def test_endpoint_refuses_non_image_and_escaping_previews(app_client, hostile_store):
    for location in hostile_store:
        resp = app_client.get("/api/inventory/scan-preview", params={"location": location}, follow_redirects=False)
        assert resp.status_code == 404, location


def test_endpoint_image_bytes_are_sandboxed(app_client, scan_store):
    resp = app_client.get("/api/inventory/scan-preview", params={"location": "Box A-7"})
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-security-policy"].startswith("sandbox")
