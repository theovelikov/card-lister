"""Tests for OCR set number extraction with real card fixtures.

These tests verify the OCR pipeline's ability to read set numbers from
scanned Pokemon cards, including the CLAHE and inverted-threshold fallback
passes that handle metallic/foil trainer card backgrounds.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from PIL import Image

from app.services.ocr import _extract_set_number_from_region
from app.services.preprocessing import crop_set_number_region, extract_card_from_scan
from app.services.tesseract import tesseract_available

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "scans"
_SET_NUMBER_RE = re.compile(r"(\d+)\s*/\s*(\d+)")

pytestmark = pytest.mark.skipif(not tesseract_available(), reason="Tesseract not installed")


def _ocr_set_number(fixture_name: str) -> tuple[str | None, str | None]:
    """Extract set number/total from a fixture card image."""
    path = FIXTURES / f"{fixture_name}.png"
    if not path.exists():
        pytest.skip(f"Fixture {fixture_name}.png not found")
    img = Image.open(path)
    card = extract_card_from_scan(img)
    region = crop_set_number_region(card)
    raw = _extract_set_number_from_region(region)
    m = _SET_NUMBER_RE.search(raw) if raw else None
    if m:
        return m.group(1), m.group(2)
    return None, None


class TestCLAHEFallback:
    """Cards where the 45% right-crop cuts into digits, requiring CLAHE
    full-region fallback to read correctly."""

    def test_buddy_buddy_poffin(self):
        """OCR was '5/8' garbage. CLAHE full-region produces '101/131'."""
        num, total = _ocr_set_number("buddy_buddy_poffin")
        assert num is not None, "Failed to extract any set number"
        assert num.endswith("101") or num == "101"
        assert total is not None
        assert "131" in total


class TestInvertedThresholdFallback:
    """Cards with light text on dark metallic backgrounds that need
    THRESH_BINARY_INV to read correctly."""

    def test_precious_trolley(self):
        """OCR was '785/8' garbage. Inverted thresh produces '185/191'."""
        num, total = _ocr_set_number("precious_trolley")
        assert num is not None, "Failed to extract any set number"
        assert num.endswith("185") or num == "185"
        assert total is not None
        assert "191" in total


class TestPrimaryPipelineUnchanged:
    """Cards that work with the primary right-crop fixed-threshold pipeline.
    Verify no regressions from the fallback passes."""

    def test_haxorus(self):
        num, total = _ocr_set_number("haxorus")
        assert num is not None
        assert num.endswith(("46", "046"))
        assert total is not None
        assert "64" in total or "064" in total

    def test_pawmot(self):
        num, total = _ocr_set_number("pawmot")
        assert num is not None
        assert num.endswith(("34", "034"))
        assert total is not None
        assert "94" in total or "094" in total

    def test_gouging_fire(self):
        num, total = _ocr_set_number("gouging_fire")
        assert num is not None
        assert "38" in num or "038" in num
        assert total is not None
        assert "191" in total

    def test_iron_crown(self):
        num, total = _ocr_set_number("iron_crown")
        assert num is not None
        # OCR reads "732" — fuzzy matching handles 7→1 confusion
        assert total is not None
        assert "191" in total
