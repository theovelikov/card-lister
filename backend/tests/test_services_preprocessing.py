"""Tests for app.services.preprocessing — image transforms and crop coordinates."""

import math
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.preprocessing import (
    card_quad_fractions,
    crop_hp_region,
    crop_name_region,
    crop_set_number_region,
    cv2_to_pil,
    detect_card_border_insets,
    extract_card_from_scan,
    four_point_transform,
    order_points,
    pil_to_cv2,
    preprocess_for_ocr,
)


def _make_pil_image(width: int = 400, height: int = 560, color=(128, 128, 128)) -> Image.Image:
    """Create a solid-color PIL image at card-like dimensions."""
    return Image.new("RGB", (width, height), color)


def _make_scan(card_w: int = 400, card_h: int = 560, pad_left: int = 60, pad_top: int = 20) -> Image.Image:
    """A light card-shaped rectangle on a dark background, offset in the frame."""
    img = Image.new("RGB", (card_w + pad_left * 2, card_h + pad_top * 2), (12, 12, 12))
    card = Image.new("RGB", (card_w, card_h), (230, 225, 215))
    img.paste(card, (pad_left, pad_top))
    return img


# ---------------------------------------------------------------------------
# pil_to_cv2 / cv2_to_pil roundtrip
# ---------------------------------------------------------------------------


class TestImageConversion:
    def test_roundtrip_preserves_pixel_data(self):
        pil = Image.new("RGB", (10, 10), (255, 0, 0))
        cv = pil_to_cv2(pil)
        result = cv2_to_pil(cv)
        assert result.getpixel((5, 5)) == (255, 0, 0)

    def test_handles_rgba_input(self):
        pil = Image.new("RGBA", (10, 10), (255, 0, 0, 128))
        cv = pil_to_cv2(pil)
        # Should convert RGBA → RGB → BGR, not crash
        assert cv.shape == (10, 10, 3)


# ---------------------------------------------------------------------------
# order_points
# ---------------------------------------------------------------------------


class TestOrderPoints:
    def test_shuffled_points_reordered(self):
        # Scrambled order: BR, TL, BL, TR
        pts = np.array([[100, 100], [0, 0], [0, 100], [100, 0]], dtype=np.float32)
        result = order_points(pts)
        np.testing.assert_array_equal(result[0], [0, 0])  # TL
        np.testing.assert_array_equal(result[1], [100, 0])  # TR
        np.testing.assert_array_equal(result[2], [100, 100])  # BR
        np.testing.assert_array_equal(result[3], [0, 100])  # BL


# ---------------------------------------------------------------------------
# four_point_transform
# ---------------------------------------------------------------------------


class TestFourPointTransform:
    def test_axis_aligned_rectangle_correct_dimensions(self):
        # Create a 200x300 white rectangle on a 400x400 black background
        img = np.zeros((400, 400, 3), dtype=np.uint8)
        img[50:350, 100:300] = 255

        pts = np.array([[100, 50], [300, 50], [300, 350], [100, 350]], dtype=np.float32)
        result = four_point_transform(img, pts)

        assert result.shape[0] == 300  # height
        assert result.shape[1] == 200  # width


# ---------------------------------------------------------------------------
# Crop functions
# ---------------------------------------------------------------------------


class TestCropNameRegion:
    def test_returns_correct_region(self):
        img = _make_pil_image(400, 560)
        region = crop_name_region(img)
        w, h = region.size
        # Name region: left=6%, right=75%, top=2%, bottom=9%
        assert w > 0 and h > 0
        expected_w = int(400 * 0.75) - int(400 * 0.06)
        expected_h = int(560 * 0.09) - int(560 * 0.02)
        assert w == expected_w
        assert h == expected_h


class TestCropSetNumberRegion:
    def test_wide_produces_taller_crop(self):
        img = _make_pil_image(400, 560)
        normal = crop_set_number_region(img, wide=False)
        wide = crop_set_number_region(img, wide=True)
        assert wide.size[1] > normal.size[1]  # taller
        assert wide.size[0] >= normal.size[0]  # at least as wide


class TestCropHPRegion:
    def test_returns_top_right_region(self):
        img = _make_pil_image(400, 560)
        region = crop_hp_region(img)
        w, h = region.size
        # HP region: left=70%, right=95%, top=2%, bottom=9%
        expected_w = int(400 * 0.95) - int(400 * 0.70)
        expected_h = int(560 * 0.09) - int(560 * 0.02)
        assert w == expected_w
        assert h == expected_h


# ---------------------------------------------------------------------------
# card_quad_fractions
# ---------------------------------------------------------------------------


class TestCardQuadFractions:
    def test_locates_offset_card(self):
        img = _make_scan(card_w=400, card_h=560, pad_left=60, pad_top=20)
        quad = card_quad_fractions(img)
        assert quad is not None
        (tl, tr, br, bl) = quad
        # Card occupies x 60..460 of 520, y 20..580 of 600.
        assert tl == [pytest.approx(60 / 520, abs=0.01), pytest.approx(20 / 600, abs=0.01)]
        assert tr == [pytest.approx(460 / 520, abs=0.01), pytest.approx(20 / 600, abs=0.01)]
        assert br == [pytest.approx(460 / 520, abs=0.01), pytest.approx(580 / 600, abs=0.01)]
        assert bl == [pytest.approx(60 / 520, abs=0.01), pytest.approx(580 / 600, abs=0.01)]

    def test_corners_track_a_tilted_card(self):
        """A bounding box loses the tilt, and the tilt is what walks a magnified
        line of text off level."""
        img = _make_scan().rotate(-3, resample=Image.BICUBIC, fillcolor=(12, 12, 12))
        quad = card_quad_fractions(img)
        assert quad is not None
        (tl, tr, _, _) = quad
        w, h = img.size
        angle = math.degrees(math.atan2((tr[1] - tl[1]) * h, (tr[0] - tl[0]) * w))
        assert angle == pytest.approx(3, abs=0.6)

    def test_agrees_with_extraction(self):
        """The quad must describe the same card extraction warps, or a crop
        computed from it lands somewhere else than the pipeline's own crops."""
        img = _make_scan()
        quad = card_quad_fractions(img)
        extracted = extract_card_from_scan(img)
        assert quad is not None
        assert extracted.size != img.size
        w, h = img.size
        (tl, tr, br, bl) = ((x * w, y * h) for x, y in quad)
        card_w = (math.dist(tl, tr) + math.dist(bl, br)) / 2
        card_h = (math.dist(tl, bl) + math.dist(tr, br)) / 2
        assert card_w == pytest.approx(extracted.size[0], abs=4)
        assert card_h == pytest.approx(extracted.size[1], abs=4)

    def test_none_when_no_card(self):
        assert card_quad_fractions(_make_pil_image(400, 560)) is None

    def test_falls_back_to_the_detected_border_padding(self):
        """When contour detection finds nothing, the padding around the card is
        still a much better start than "the whole frame is the card" — which is
        where anything registering against the quad has to begin."""
        from app.services.preprocessing import _inset_quad_fractions

        img = _make_scan(card_w=400, card_h=560, pad_left=20, pad_top=20)
        quad = _inset_quad_fractions(img, *img.size)
        assert quad is not None
        (tl, tr, br, bl) = quad
        assert tl[0] == pytest.approx(20 / 440, abs=0.02)
        assert tl[1] == pytest.approx(20 / 600, abs=0.02)
        assert br[0] == pytest.approx(420 / 440, abs=0.02)
        assert br[1] == pytest.approx(580 / 600, abs=0.02)
        # A levelled box, so its two horizontals are exactly horizontal.
        assert tl[1] == tr[1] and bl[1] == br[1]

    def test_no_padding_stays_none(self):
        """Insets of 0 say the same thing the whole-image fallback does, so a
        failed detection must not come back looking like a measurement."""
        from app.services.preprocessing import _inset_quad_fractions

        img = _make_pil_image(400, 560)
        assert _inset_quad_fractions(img, *img.size) is None


# ---------------------------------------------------------------------------
# detect_card_border_insets
# ---------------------------------------------------------------------------


class TestDetectCardBorderInsets:
    def test_uniform_image_no_border(self):
        img = _make_pil_image(400, 560, color=(128, 128, 128))
        top, right, bottom, left = detect_card_border_insets(img)
        # Uniform image should detect no borders (all zeros or very small)
        assert top <= 0.08
        assert right <= 0.08
        assert bottom <= 0.08
        assert left <= 0.08


# ---------------------------------------------------------------------------
# preprocess_for_ocr
# ---------------------------------------------------------------------------


class TestPreprocessForOcr:
    def test_scales_image(self):
        img = _make_pil_image(100, 50)
        result = preprocess_for_ocr(img, scale=3.0)
        assert result.size == (300, 150)

    def test_returns_grayscale(self):
        img = _make_pil_image(100, 50)
        result = preprocess_for_ocr(img, scale=2.0)
        # Result should be a grayscale (L mode or binary) image
        assert result.mode in ("L", "1")


# ---------------------------------------------------------------------------
# scan_image_prep: preview from an already-decoded image
# ---------------------------------------------------------------------------


class TestSaveEnhancedPreviewFromImage:
    def test_same_bytes_as_path_variant(self, tmp_path):
        from PIL import Image as PILImage

        from app.services.scan_image_prep import save_enhanced_preview, save_enhanced_preview_from_image

        src = tmp_path / "scan.png"
        img = PILImage.new("RGB", (60, 80))
        for x in range(60):
            for y in range(80):
                img.putpixel((x, y), (x * 4 % 256, y * 3 % 256, (x + y) % 256))
        img.save(src)

        dest_path_variant = tmp_path / "via_path.png"
        dest_img_variant = tmp_path / "via_image.png"
        save_enhanced_preview(src, dest_path_variant)
        save_enhanced_preview_from_image(PILImage.open(src).convert("RGB"), src, dest_img_variant)

        assert dest_path_variant.read_bytes() == dest_img_variant.read_bytes()
        # Stored as JPEG under the scan's .png name; the raw scan stays lossless.
        assert PILImage.open(dest_img_variant).format == "JPEG"

    def test_falls_back_to_unenhanced_pixels_on_enhance_failure(self, tmp_path, monkeypatch):
        from PIL import Image as PILImage

        import app.services.scan_image_prep as prep

        src = tmp_path / "scan.png"
        PILImage.new("RGB", (10, 10), "white").save(src)

        def boom(img):
            raise ValueError("enhance failed")

        monkeypatch.setattr(prep, "normalize_scan", boom)
        dest = tmp_path / "out.png"
        prep.save_enhanced_preview_from_image(PILImage.open(src).convert("RGB"), src, dest)
        with PILImage.open(dest) as out:
            assert out.format == "JPEG"
            assert out.size == (10, 10)
            assert out.getpixel((5, 5)) == (255, 255, 255)

    def test_undecodable_source_writes_nothing(self, tmp_path):
        import app.services.scan_image_prep as prep

        src = tmp_path / "scan.png"
        src.write_bytes(b"<html><script>alert(1)</script></html>")
        dest = tmp_path / "out.png"
        assert prep.save_enhanced_preview(src, dest) is False
        assert not dest.exists()
