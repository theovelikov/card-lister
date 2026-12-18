import base64
import io
import os

import pytest
from PIL import Image

from app.infrastructure import local_images
from app.infrastructure.local_images import UnsafeImagePath, resolve_local_image
from app.services import listing_images
from app.services.ebay_inventory_primitives import _load_image_bytes


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 20, 30)).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def roots(tmp_path, monkeypatch):
    uploads = tmp_path / "data" / "uploads"
    assets = tmp_path / "assets"
    (uploads / "watcher" / "w0").mkdir(parents=True)
    assets.mkdir()
    (uploads / "watcher" / "w0" / "scan.png").write_bytes(_png())
    (assets / "back.jpg").write_bytes(_png())
    (tmp_path / "data" / "ebay_tokens_production.json").write_text('{"refresh_token": "secret"}')
    (tmp_path / "private.png").write_bytes(_png())
    monkeypatch.setattr(local_images, "UPLOADS_DIR", uploads)
    monkeypatch.setattr(local_images, "ASSETS_DIR", assets)
    return tmp_path


def test_references_inside_their_folder_resolve(roots):
    assert resolve_local_image("/uploads/watcher/w0/scan.png").read_bytes() == _png()
    assert resolve_local_image("/assets/back.jpg").name == "back.jpg"


@pytest.mark.parametrize(
    "reference",
    [
        "/uploads/../ebay_tokens_production.json",
        "/uploads/watcher/../../private.png",
        "/uploads/..\\..\\private.png",
        "/uploads//etc/passwd",
        "/uploads/C:/Windows/win.ini",
        "/uploads/C:private.png",
        "/uploads/",
        "/assets/../../private.png",
        "/etc/passwd",
        "uploads/watcher/w0/scan.png",
    ],
)
def test_escaping_or_foreign_references_are_refused(roots, reference):
    with pytest.raises(UnsafeImagePath):
        resolve_local_image(reference)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_symlink_out_of_uploads_is_refused(roots):
    link = local_images.UPLOADS_DIR / "watcher" / "w0" / "leak.png"
    link.symlink_to(roots / "private.png")
    with pytest.raises(UnsafeImagePath):
        resolve_local_image("/uploads/watcher/w0/leak.png")


def test_publish_path_reads_only_confined_files(roots):
    assert _load_image_bytes("/uploads/watcher/w0/scan.png") == _png()
    with pytest.raises(UnsafeImagePath):
        _load_image_bytes("/uploads/../../private.png")
    assert listing_images.local_dims("/uploads/../../private.png") is None
    data_uri = "data:image/png;base64," + base64.b64encode(_png()).decode()
    assert _load_image_bytes(data_uri) == _png()


def test_session_store_scan_routes_refuse_traversal(app_client, roots):
    for preview in ("/uploads/../../private.png", "http://127.0.0.1:47615/uploads/../../private.png"):
        resp = app_client.get("/api/session-store/scan-card-quad", params={"preview": preview})
        assert resp.status_code == 404
    ok = app_client.get("/api/session-store/scan-card-quad", params={"preview": "/uploads/watcher/w0/scan.png"})
    assert ok.status_code == 200
