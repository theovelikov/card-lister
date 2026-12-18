"""Tests for automatic scan orientation correction (orient_scan)."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.services import orientation
from app.services.orientation import orient_scan

SCANS_DIR = Path(__file__).resolve().parent / "fixtures" / "scans"

try:
    from app.services.tesseract import tesseract_available

    TESSERACT_AVAILABLE = tesseract_available()
except ImportError:
    TESSERACT_AVAILABLE = False


def _load(name: str) -> Image.Image:
    return Image.open(SCANS_DIR / name).convert("RGB")


def _images_equal(a: Image.Image, b: Image.Image) -> bool:
    return a.size == b.size and np.array_equal(np.array(a), np.array(b))


def _make_back(w: int = 620, h: int = 860, red_top: bool = True) -> Image.Image:
    """Synthetic Pokemon-style back: blue card, central ball with red half."""
    img = Image.new("RGB", (w, h), (28, 60, 140))
    draw = ImageDraw.Draw(img)
    cx, cy, r = w // 2, h // 2, int(w * 0.22)
    ball = (cx - r, cy - r, cx + r, cy + r)
    red_arc, white_arc = ((180, 360), (0, 180)) if red_top else ((0, 180), (180, 360))
    draw.pieslice(ball, *red_arc, fill=(210, 30, 30))
    draw.pieslice(ball, *white_arc, fill=(235, 235, 235))
    return img


# ---------------------------------------------------------------------------
# Aspect step (no tesseract required — back path uses the color check)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("transpose,fixture", [(Image.Transpose.ROTATE_90, "artazon.png")])
def test_sideways_scan_restored_to_portrait(transpose, fixture, monkeypatch):
    monkeypatch.setattr(orientation, "_is_upside_down", lambda scan: False)
    original = _load(fixture)
    rotated = original.transpose(transpose)

    result, applied = orient_scan(rotated)

    assert applied == 90
    assert result.height > result.width
    assert result.size == original.size


def test_back_side_never_calls_ocr(monkeypatch):
    calls = []
    monkeypatch.setattr(orientation, "_is_upside_down", lambda scan: calls.append(1))
    rotated = _make_back().transpose(Image.Transpose.ROTATE_90)

    _result, applied = orient_scan(rotated, side="back")

    assert applied == 90
    assert not calls


# ---------------------------------------------------------------------------
# EXIF orientation
# ---------------------------------------------------------------------------


def test_exif_orientation_tag_honored(monkeypatch):
    monkeypatch.setattr(orientation, "_is_upside_down", lambda scan: False)
    original = _load("charizard.png")
    # Tag 6 = "rotate 90 CW to display": store the pixels turned 90 CCW.
    stored = original.transpose(Image.Transpose.ROTATE_90)
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = BytesIO()
    stored.save(buf, "JPEG", quality=95, exif=exif)
    buf.seek(0)

    result, _ = orient_scan(Image.open(buf))

    assert result.size == original.size
    assert result.height > result.width


# ---------------------------------------------------------------------------
# Front 0-vs-180 (OCR-confidence comparison)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture", ["charizard.png", "artazon.png"])
@pytest.mark.skipif(not TESSERACT_AVAILABLE, reason="tesseract not installed")
def test_upside_down_front_restored(fixture):
    original = _load(fixture)
    rotated = original.transpose(Image.Transpose.ROTATE_180)

    result, applied = orient_scan(rotated)

    assert applied == 180
    assert _images_equal(result, original)


@pytest.mark.parametrize("fixture", ["charizard.png", "artazon.png"])
@pytest.mark.skipif(not TESSERACT_AVAILABLE, reason="tesseract not installed")
def test_upright_front_not_flipped(fixture):
    original = _load(fixture)
    result, applied = orient_scan(original)
    assert applied == 0
    assert _images_equal(result, original)


@pytest.mark.skipif(not TESSERACT_AVAILABLE, reason="tesseract not installed")
def test_sideways_and_upside_down_fully_restored():
    original = _load("charizard.png")
    rotated = original.transpose(Image.Transpose.ROTATE_90).transpose(Image.Transpose.ROTATE_180)

    result, applied = orient_scan(rotated)

    assert applied == 270
    assert _images_equal(result, original)


def test_flip_check_failure_is_graceful(monkeypatch):
    def _boom(scan):
        raise RuntimeError("tesseract exploded")

    monkeypatch.setattr(orientation, "_is_upside_down", _boom)
    original = _load("charizard.png")

    result, applied = orient_scan(original)

    assert applied == 0
    assert _images_equal(result, original)


def test_weak_flip_margin_ignored(monkeypatch):
    # Flipped read scores higher but under the 1.5x-and-floor gate — keep as-is.
    scores = iter([600, 700])
    monkeypatch.setattr(orientation, "_ocr_conf_score", lambda img: next(scores))
    original = _load("charizard.png")

    result, applied = orient_scan(original)

    assert applied == 0
    assert _images_equal(result, original)


def test_upright_name_crop_vetoes_false_high_confidence_flip(monkeypatch):
    """Whole-card OCR noise must not flip a scan with an upright card title.

    Regression for the watcher Binacle scan: aggregate confidence was 220
    upright / 885 flipped, but the flipped name strip was legal-text garbage.
    """
    scores = iter([220, 885])
    names = iter([True, False])
    monkeypatch.setattr(orientation, "_ocr_conf_score", lambda img: next(scores))
    monkeypatch.setattr(orientation, "_name_crop_matches_catalog", lambda img: next(names))
    original = _load("charizard.png")

    result, applied = orient_scan(original)

    assert applied == 0
    assert _images_equal(result, original)


# ---------------------------------------------------------------------------
# Back 0-vs-180 (Pokéball red-hemisphere check)
# ---------------------------------------------------------------------------


def test_flipped_back_restored():
    back = _make_back()
    flipped = back.transpose(Image.Transpose.ROTATE_180)

    result, applied = orient_scan(flipped, side="back")

    assert applied == 180
    assert _images_equal(result, back)


def test_sideways_flipped_back_fully_restored():
    back = _make_back()
    rotated = back.transpose(Image.Transpose.ROTATE_90).transpose(Image.Transpose.ROTATE_180)

    result, applied = orient_scan(rotated, side="back")

    assert applied == 270
    assert _images_equal(result, back)


def test_non_pokemon_back_is_noop():
    # MTG-style brown back: no red anywhere → below the floor → untouched.
    brown = Image.new("RGB", (620, 860), (80, 55, 35))
    result, applied = orient_scan(brown, side="back")
    assert applied == 0
    assert _images_equal(result, brown)


# ---------------------------------------------------------------------------
# Failure modes / kill switch
# ---------------------------------------------------------------------------


def test_noise_image_is_noop():
    # Square noise: no card contour and the frame aspect is nowhere near a
    # card's, so neither aspect signal can decide — must be a clean no-op.
    rng = np.random.default_rng(42)
    noise = Image.fromarray(rng.integers(0, 255, (500, 500, 3), dtype=np.uint8))

    result, applied = orient_scan(noise, side="back")

    assert applied == 0
    assert result.size == noise.size


def test_card_shaped_landscape_frame_rotated_via_fallback():
    # A borderless landscape scan (whole frame is the card) rotates even
    # when contour detection finds nothing card-shaped inside it.
    rng = np.random.default_rng(7)
    noise = Image.fromarray(rng.integers(0, 255, (400, 560, 3), dtype=np.uint8))

    result, applied = orient_scan(noise, side="back")

    assert applied == 90
    assert result.height > result.width


def test_sideways_back_inside_scanner_frame_uses_nested_card_contour():
    """An outer scanner-frame edge must not hide a sideways back inside it."""
    back = _make_back(400, 560).transpose(Image.Transpose.ROTATE_90)
    canvas = Image.new("RGB", (900, 1200), (238, 238, 238))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((5, 5, 894, 1194), outline=(20, 20, 20), width=8)
    canvas.paste(back, ((canvas.width - back.width) // 2, (canvas.height - back.height) // 2))

    result, applied = orient_scan(canvas, side="back")

    assert applied == 90
    assert not orientation._back_is_upside_down(result)


def test_kill_switch_disables_rotation(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "auto_orient_enabled", False)
    rotated = _load("charizard.png").transpose(Image.Transpose.ROTATE_90)

    result, applied = orient_scan(rotated)

    assert applied == 0
    assert _images_equal(result, rotated)
