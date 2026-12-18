"""Tests for app.services.pattern_estimation — CV finish-pattern detector.

Pure PIL/numpy/cv2, no DB, no real scans.  Synthetic card FRONTS are drawn to
carry ONE motif each so the family/topology/shape reporting can be asserted:

  * a flat type-tinted body with nothing on it            -> ``none``
  * a big pale circle watermark on the body               -> ``giant_watermark`` (shape abstains)
  * a big pale angular "R"-like polygon on the body        -> ``giant_watermark`` (shape abstains)
  * a grid of small pale circles (ball tiles)              -> ``tiled``
  * dense fine bright dots over a dark panel               -> ``speckle``
  * large straight-edged diagonal facets                   -> ``facet``

Foil TOPOLOGY (artwork-only / whole-card / none) is exercised separately by
injecting per-pixel random-hue chroma speckle (the finish estimator's foil
signature) into chosen regions.  ``analyze_pattern`` must never raise: garbage
(a tiny image, a solid-white card) returns ``None``.
"""

import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.pattern_estimation import (
    DEFAULT_THRESHOLDS,
    analyze_pattern,
)

# Card geometry: a light bed with a card-aspect (2.5:3.5) crop inside it.
W, H = 620, 868
MX, MY = int(0.05 * W), int(0.05 * H)
CW, CH = W - 2 * MX, H - 2 * MY
BED = (222.0, 218.0, 215.0)  # BGR light scan bed
TINT = (150.0, 60.0, 135.0)  # BGR saturated purple "type tint" — passes the saturation gate
PALE = (210.0, 150.0, 205.0)  # a ~10-20% lightness lift over TINT (watermark ink)

_BODY = DEFAULT_THRESHOLDS.body_region
_ART = DEFAULT_THRESHOLDS.artwork_region
_BORDER = [
    (0.0, 0.0, 1.0, 0.06),
    (0.0, 0.94, 1.0, 1.0),
    (0.0, 0.0, 0.06, 1.0),
    (0.94, 0.0, 1.0, 1.0),
]


# ---------------------------------------------------------------------------
# fixture builders
# ---------------------------------------------------------------------------


def _base(tint=TINT) -> np.ndarray:
    card = np.empty((CH, CW, 3), np.float32)
    card[:] = tint
    return card


def _to_pil(card: np.ndarray) -> Image.Image:
    canvas = np.empty((H, W, 3), np.float32)
    canvas[:] = BED
    canvas[MY : MY + CH, MX : MX + CW] = np.clip(card, 0, 255)
    bgr = np.clip(canvas, 0, 255).astype(np.uint8)
    return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), "RGB")


def _bx(fx: float) -> int:
    return int(fx * CW)


def _by(fy: float) -> int:
    return int(fy * CH)


def _foil_fill(h: int, w: int, rng: np.random.Generator) -> np.ndarray:
    """Per-pixel random-hue high-saturation speckle — the holofoil signature."""
    hsv = np.zeros((h, w, 3), np.uint8)
    hsv[..., 0] = rng.integers(0, 180, (h, w))
    hsv[..., 1] = rng.integers(150, 256, (h, w))
    hsv[..., 2] = rng.integers(120, 256, (h, w))
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR).astype(np.float32)


def _inject_foil(card: np.ndarray, regions, seed=7) -> None:
    rng = np.random.default_rng(seed)
    for left, top, right, bottom in regions:
        x0, x1 = int(left * CW), int(right * CW)
        y0, y1 = int(top * CH), int(bottom * CH)
        card[y0:y1, x0:x1] = _foil_fill(y1 - y0, x1 - x0, rng)


# -- motif fixtures --


def card_blank() -> Image.Image:
    return _to_pil(_base())


def card_ball_watermark() -> Image.Image:
    """Realistic ball watermark: circle + horizontal band + centre button —
    the band is what distinguishes a ball from a round energy glyph."""
    card = _base()
    cx, cy, r = _bx(0.5), _by(0.75), int(0.20 * CW)
    cv2.circle(card, (cx, cy), r, PALE, -1)
    band_h = max(2, int(0.10 * r))
    darker = tuple(v - 25.0 for v in PALE)
    card[cy - band_h : cy + band_h, cx - r : cx + r] = darker
    cv2.circle(card, (cx, cy), int(0.22 * r), darker, -1)
    return _to_pil(card)


def card_circle_glyph_watermark() -> Image.Image:
    """Band-less big round watermark — a round energy glyph, NOT a ball."""
    card = _base()
    cv2.circle(card, (_bx(0.5), _by(0.75)), int(0.20 * CW), PALE, -1)
    return _to_pil(card)


def card_r_watermark() -> Image.Image:
    card = _base()
    cx, cy = _bx(0.5), _by(0.75)
    hw, hh = int(0.30 * CW), int(0.185 * CW)  # ~0.60cw wide x 0.37cw tall -> aspect ~1.6, angular
    pts = np.array(
        [
            [cx - hw, cy - hh],
            [cx + hw, cy - hh],
            [cx + hw, cy],
            [cx - hw // 2, cy],
            [cx + hw, cy + hh],
            [cx - hw, cy + hh],
        ],
        np.int32,
    )
    cv2.fillPoly(card, [pts], PALE)
    return _to_pil(card)


def card_tiled() -> Image.Image:
    card = _base()
    pitch, r = int(0.12 * CW), int(0.035 * CW)
    for gy in range(_by(0.58), CH, pitch):
        for gx in range(_bx(0.10), _bx(0.92), pitch):
            cv2.circle(card, (gx, gy), r, (235.0, 235.0, 235.0), -1)
    return _to_pil(card)


def card_speckle() -> Image.Image:
    card = _base((90.0, 55.0, 70.0))  # a darker panel — cosmos speckle pops over dark ink
    rng = np.random.default_rng(3)
    xs = rng.integers(0, CW, 5000)
    ys = rng.integers(0, CH, 5000)
    card[ys, xs] = (245.0, 245.0, 245.0)
    return _to_pil(card)


def card_facet() -> Image.Image:
    card = _base((120.0, 90.0, 110.0))
    rng = np.random.default_rng(5)
    for _ in range(26):
        x1 = int(rng.integers(_bx(0.12), _bx(0.88)))
        y1 = int(rng.integers(_by(0.12), _by(0.88)))
        ang = float(rng.uniform(20, 70)) * (np.pi / 180.0) * float(rng.choice([-1, 1]))
        length = int(0.35 * CW)
        x2, y2 = int(x1 + length * np.cos(ang)), int(y1 + length * np.sin(ang))
        cv2.line(card, (x1, y1), (x2, y2), (230.0, 230.0, 230.0), 2)
    return _to_pil(card)


# -- topology fixtures (flat tint base + injected foil) --


def card_topology(regions) -> Image.Image:
    card = _base()
    _inject_foil(card, regions)
    return _to_pil(card)


# ---------------------------------------------------------------------------
# family
# ---------------------------------------------------------------------------


class TestFamily:
    def test_blank_is_none(self):
        res = analyze_pattern(card_blank())
        assert res is not None
        assert res.family == "none"
        assert res.watermark_shape is None

    def test_round_glyph_watermark_detected_shape_abstains_without_model(self, monkeypatch):
        # Round watermarks (ball or round glyph) are geometrically inseparable
        # at preview res — family fires; WITHOUT the trained model, shape
        # abstains (hermetic: the model file may or may not exist on disk).
        import app.services.pattern_estimation as pe

        monkeypatch.setattr(pe, "_load_shape_model", lambda: None)
        res = analyze_pattern(card_circle_glyph_watermark())
        assert res is not None
        assert res.family == "giant_watermark"
        assert res.watermark_shape is None
        assert "watermark_shape_undecided" in res.flags

    def test_watermark_shape_named_with_stub_model(self, monkeypatch):
        # With a model present, the shape comes from nearest-centroid + flag.

        import app.services.pattern_estimation as pe

        def stub_classify(body_bgr, thresholds):
            return "ball", 0.5

        monkeypatch.setattr(pe, "_classify_shape_learned", stub_classify)
        res = analyze_pattern(card_ball_watermark())
        assert res is not None
        assert res.family == "giant_watermark"
        assert res.watermark_shape == "ball"
        assert "watermark_shape_model" in res.flags

    def test_angular_r_is_giant_watermark_shape_abstains(self):
        # Shape naming is fully delegated to the learned classifier; the
        # module reports the family and abstains on shape for ALL watermarks.
        res = analyze_pattern(card_r_watermark())
        assert res is not None
        assert res.family == "giant_watermark"
        assert res.watermark_shape is None
        assert "watermark_shape_undecided" in res.flags

    def test_tiled_circles_is_tiled(self):
        res = analyze_pattern(card_tiled())
        assert res is not None
        assert res.family == "tiled"

    def test_dense_dots_is_speckle(self):
        res = analyze_pattern(card_speckle())
        assert res is not None
        assert res.family == "speckle"

    def test_diagonal_facets_is_facet(self):
        res = analyze_pattern(card_facet())
        assert res is not None
        assert res.family == "facet"


# ---------------------------------------------------------------------------
# topology
# ---------------------------------------------------------------------------


class TestTopology:
    def test_no_foil_is_none(self):
        res = analyze_pattern(card_topology([]))
        assert res is not None
        assert res.topology == "none"

    def test_artwork_foil_is_artwork_only(self):
        res = analyze_pattern(card_topology([_ART]))
        assert res is not None
        assert res.topology == "artwork_only"

    def test_body_and_border_foil_is_whole_card(self):
        res = analyze_pattern(card_topology([_BODY, *_BORDER]))
        assert res is not None
        assert res.topology == "whole_card"


# ---------------------------------------------------------------------------
# robustness — never raises, abstains on garbage
# ---------------------------------------------------------------------------


class TestRobustness:
    def test_solid_white_returns_none(self):
        # Card-shaped but no colourful illustration -> nothing to measure.
        assert analyze_pattern(Image.new("RGB", (W, H), (255, 255, 255))) is None

    def test_one_pixel_returns_none(self):
        assert analyze_pattern(Image.new("RGB", (1, 1), (128, 64, 200))) is None
