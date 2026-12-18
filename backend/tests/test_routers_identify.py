"""Tests for app.routers.identify endpoints."""

import io
import sys
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models.card import (
    Card,
    IdentificationResponse,
    IdentificationResult,
)


def _make_mock_response(**overrides) -> IdentificationResponse:
    """Build a valid IdentificationResponse for mocking."""
    defaults = dict(
        top_match=IdentificationResult(
            card=Card(
                id="test-card-1",
                name="Pikachu",
                number="25",
                set_id="base1",
                set_name="Base Set",
            ),
            confidence=95.0,
            phash_distance=3,
            method="phash",
        ),
        needs_review=False,
    )
    defaults.update(overrides)
    return IdentificationResponse(**defaults)


def _png_buffer(color="red", size=(100, 100)) -> io.BytesIO:
    """Create a small in-memory PNG image."""
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return buf


def _text_buffer() -> io.BytesIO:
    """Create a non-image bytes buffer."""
    buf = io.BytesIO(b"this is not an image")
    buf.seek(0)
    return buf


# ---------------------------------------------------------------------------
# POST /api/identify/  (single card)
# ---------------------------------------------------------------------------


class TestIdentifySingle:
    def test_valid_image_returns_200(self, app_client):
        mock_resp = _make_mock_response()
        with patch("app.routers.identify._identify_sync", return_value=mock_resp):
            response = app_client.post(
                "/api/identify/",
                files={"file": ("test.png", _png_buffer(), "image/png")},
            )
        assert response.status_code == 200
        data = response.json()
        assert "top_match" in data
        assert data["top_match"]["card"]["name"] == "Pikachu"
        assert data["top_match"]["confidence"] == 95.0

    def test_non_image_file_returns_400(self, app_client):
        response = app_client.post(
            "/api/identify/",
            files={"file": ("test.txt", _text_buffer(), "text/plain")},
        )
        assert response.status_code == 400
        assert "image" in response.json()["detail"].lower()

    def test_query_params_forwarded(self, app_client):
        mock_resp = _make_mock_response()
        with patch("app.routers.identify._identify_sync", return_value=mock_resp) as mock_fn:
            app_client.post(
                "/api/identify/?use_ocr=false&max_results=10&language=ja",
                files={"file": ("card.png", _png_buffer(), "image/png")},
            )
            call_args = mock_fn.call_args
            # _identify_sync(image, use_ocr, max_results, set_ids, language)
            assert call_args[0][1] is False  # use_ocr
            assert call_args[0][2] == 10  # max_results
            assert call_args[0][4] == "ja"  # language


# ---------------------------------------------------------------------------
# POST /api/identify/batch
# ---------------------------------------------------------------------------


class TestIdentifyBatch:
    def test_batch_exceeds_100_returns_400(self, app_client):
        files = [("files", (f"card{i}.png", _png_buffer(), "image/png")) for i in range(101)]
        response = app_client.post("/api/identify/batch", files=files)
        assert response.status_code == 400
        assert "100" in response.json()["detail"]

    def test_batch_mixed_valid_invalid(self, app_client):
        mock_resp = _make_mock_response()
        with patch("app.routers.identify._identify_sync", return_value=mock_resp):
            files = [
                ("files", ("card.png", _png_buffer(), "image/png")),
                ("files", ("readme.txt", _text_buffer(), "text/plain")),
            ]
            response = app_client.post("/api/identify/batch", files=files)
        assert response.status_code == 200
        data = response.json()
        assert len(data["results"]) == 2
        # The invalid file should have an error-like response
        invalid_result = data["results"][1]
        assert invalid_result["top_match"]["card"]["id"] == "error"
        assert invalid_result["needs_review"] is True

    def test_batch_exactly_100_images(self, app_client):
        mock_resp = _make_mock_response()
        with patch("app.routers.identify._identify_sync", return_value=mock_resp):
            files = [("files", (f"card{i}.png", _png_buffer(), "image/png")) for i in range(100)]
            response = app_client.post("/api/identify/batch", files=files)
        assert response.status_code == 200
        assert len(response.json()["results"]) == 100
