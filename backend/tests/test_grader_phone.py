"""Phone camera captures through the grader router: a handheld shot grades, an unusable one is a 422 to reshoot."""

import io
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pillow_heif import register_heif_opener

import app.services.grader as grader_service
from app.config import settings
from app.models.grader import AnalysisResult
from app.routers import grader
from tests.grader_helpers import card_rgb

register_heif_opener()

REAL_PHOTO = Path(__file__).parent / "data" / "snorlax_phone.heic"  # iPhone 12 MP, card on a wooden table
PHONE_SIZE = (3024, 4032)


@pytest.fixture
def client(inventory_db_path, tmp_path, monkeypatch):
    monkeypatch.setattr(grader_service, "UPLOAD_ROOT", tmp_path / "uploads" / "grader")
    monkeypatch.setattr(settings, "auto_orient_enabled", False)  # OCR orientation isn't under test here
    app = FastAPI()
    app.include_router(grader.router)
    with TestClient(app) as c:
        yield c


def _table(seed: int = 3) -> np.ndarray:
    """A dark wood-grain table (RGB) at phone resolution."""
    rng = np.random.default_rng(seed)
    w, h = PHONE_SIZE
    x = np.arange(w, dtype=np.float32)
    grain = 10 * np.sin(x / 23.0) + 6 * np.sin(x / 7.3 + 1.0)
    base = np.array([74, 50, 34], np.float32)
    table = base + grain[None, :, None] * np.array([1.0, 0.75, 0.5], np.float32) + rng.normal(0, 4, (h, w, 1))
    return np.clip(table, 0, 255).astype(np.uint8)


def _handheld(borders: tuple[int, int, int, int]) -> Image.Image:
    """A synthetic card (``borders`` px at 2000 px wide) shot at an angle: rotated, keystoned, ~50% of the frame."""
    card, mask = card_rgb(2000, borders)
    ch, cw = mask.shape
    src = np.array([[0, 0], [cw, 0], [cw, ch], [0, ch]], np.float32)
    # Far edge narrower than the near one (tilted phone), plus a ~5 degree turn.
    dst = np.array([[820, 700], [2330, 820], [2440, 3040], [640, 2920]], np.float32)
    m = cv2.getPerspectiveTransform(src, dst)
    size = PHONE_SIZE
    warped = cv2.warpPerspective(card, m, size, flags=cv2.INTER_LINEAR)
    alpha = cv2.warpPerspective(mask, m, size, flags=cv2.INTER_LINEAR)[:, :, None] / 255.0
    shot = alpha * warped + (1 - alpha) * _table()
    return Image.fromarray(shot.astype(np.uint8), "RGB")


def _with_glare(image: Image.Image) -> Image.Image:
    """A blown-out lamp reflection (~8 x 5 mm) across the card's upper half."""
    shot = np.asarray(image).copy()
    cv2.ellipse(shot, (1500, 1300), (110, 70), 20, 0, 360, (255, 255, 255), -1)
    return Image.fromarray(shot)


def _real_photo() -> Image.Image:
    return Image.open(REAL_PHOTO).convert("RGB")


def _blurred(image: Image.Image, sigma: float = 3.0) -> Image.Image:
    return Image.fromarray(cv2.GaussianBlur(np.asarray(image), (0, 0), sigma))


def _jpeg(image: Image.Image) -> io.BytesIO:
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=92)
    buf.seek(0)
    return buf


def _post(client: TestClient, front: Image.Image, back: Image.Image | None = None, camera: bool = True):
    files = {"front": ("front.jpg", _jpeg(front), "image/jpeg")}
    if back is not None:
        files["back"] = ("back.jpg", _jpeg(back), "image/jpeg")
    return client.post("/api/grader/analyze", files=files, data={"camera": str(camera).lower()})


@pytest.mark.parametrize("shot", ["real", "synthetic"])
def test_handheld_capture_grades(client, shot):
    image = _real_photo() if shot == "real" else _handheld((140, 100, 110, 110))
    resp = _post(client, image)
    assert resp.status_code == 200, resp.text
    front = AnalysisResult.model_validate(resp.json()).front
    assert front is not None
    assert not {"card_not_detected", "card_fills_frame", "card_cut_off", "photo_blurry"} & set(front.flags)
    assert front.px_per_mm > 25  # the card fills ~half a 12 MP frame
    if shot == "synthetic":
        # Keystone removed: the known 140/100 px side borders come back as 58/42 centering.
        assert front.centering.lr[0] == pytest.approx(100 * 140 / 240, abs=1.5)
        assert front.centering.tb[0] == pytest.approx(50.0, abs=1.5)


@pytest.mark.parametrize(
    ("front", "back", "expected"),
    [
        (lambda: _blurred(_real_photo()), None, "Front photo: photo is blurry"),
        (lambda: Image.fromarray(_table()), None, "Front photo: card not found"),
        (lambda: _with_glare(_handheld((120, 120, 110, 110))), None, "Front photo: too much glare"),
        (lambda: _handheld((120, 120, 110, 110)), lambda: _blurred(_handheld((120, 120, 110, 110))), "Back photo:"),
    ],
    ids=["blurry", "no-card", "glare", "blurry-back"],
)
def test_unusable_capture_is_rejected(client, front, back, expected):
    resp = _post(client, front(), back() if back else None)
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"].startswith(expected)


def test_upload_is_not_gated(client):
    # The same blurry shot as a plain upload grades, flagged and noted instead of rejected.
    resp = _post(client, _blurred(_real_photo()), camera=False)
    assert resp.status_code == 200, resp.text
    result = AnalysisResult.model_validate(resp.json())
    assert "photo_blurry" in result.front.flags
    assert any("out of focus" in note for note in result.grade.notes)
