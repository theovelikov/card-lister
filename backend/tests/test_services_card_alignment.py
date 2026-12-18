"""Tests for the scan/catalog card alignment.

The fit itself is measured against the corpus by
``scripts/measure_strip_alignment.py``; what is worth pinning here is that a
correct pair comes back near-identity, and that each guard actually turns a bad
fit into None — the caller's fallback is "don't correct", so a rejected fit is
always safe and an accepted wrong one is not.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from PIL import Image

from app.services.card_alignment import (
    _MAX_ROTATION_DEG,
    _accept,
    align_scan_to_catalog,
)


def _catalog_card(seed: int = 0) -> Image.Image:
    """A card-shaped image with enough structure for registration to bite."""
    rng = np.random.default_rng(seed)
    blocks = rng.integers(0, 255, (35, 25, 3), dtype=np.uint8)
    return Image.fromarray(blocks).resize((500, 700), Image.NEAREST)


def _scan_of(card: Image.Image, tilt: float = -1.4) -> Image.Image:
    """That card photographed: smaller, tilted, and offset in a dark frame."""
    frame = Image.new("RGB", (700, 900), (14, 14, 16))
    tilted = card.resize((420, 588)).rotate(tilt, expand=True, resample=Image.BICUBIC)
    frame.paste(tilted, (130, 140))
    return frame


def _warp(scale: float = 1.0, rotation_deg: float = 0.0) -> np.ndarray:
    rad = math.radians(rotation_deg)
    return np.array(
        [
            [scale * math.cos(rad), -scale * math.sin(rad), 0.0],
            [scale * math.sin(rad), scale * math.cos(rad), 0.0],
        ]
    )


class TestAlignScanToCatalog:
    def test_matching_pair_is_near_identity(self):
        card = _catalog_card()
        alignment = align_scan_to_catalog(_scan_of(card), card)
        assert alignment is not None
        assert alignment.confidence > 0.7
        assert alignment.a == pytest.approx(1.0, abs=0.05)
        assert alignment.d == pytest.approx(1.0, abs=0.05)
        assert abs(alignment.tx) < 0.05
        assert abs(alignment.ty) < 0.05

    def test_mismatched_pair_is_rejected(self):
        assert align_scan_to_catalog(_scan_of(_catalog_card(1)), _catalog_card(2)) is None

    def test_non_card_shaped_catalog_is_rejected(self):
        card = _catalog_card()
        assert align_scan_to_catalog(_scan_of(card), card.resize((500, 500))) is None


class TestGuards:
    """Each guard, on the decision it exists to make."""

    def test_accepts_a_good_fit(self):
        assert _accept(_warp(), np.array([0.01, 0.01]), 0.9)

    def test_rejects_low_confidence(self):
        assert not _accept(_warp(), np.array([0.0, 0.0]), 0.45)

    def test_rejects_a_scale_it_should_not_have_found(self):
        assert not _accept(_warp(scale=1.2), np.array([0.0, 0.0]), 0.9)
        assert not _accept(_warp(scale=0.85), np.array([0.0, 0.0]), 0.9)

    def test_rejects_rotation_beyond_the_levelled_quad(self):
        assert not _accept(_warp(rotation_deg=_MAX_ROTATION_DEG + 1), np.array([0.0, 0.0]), 0.9)

    def test_rejects_a_translation_that_would_crop_elsewhere(self):
        assert not _accept(_warp(), np.array([0.0, 0.09]), 0.9)

    def test_rejects_a_degenerate_matrix(self):
        assert not _accept(np.array([[np.nan, 0.0, 0.0], [0.0, 1.0, 0.0]]), np.array([0.0, 0.0]), 0.9)
