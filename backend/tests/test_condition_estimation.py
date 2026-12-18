"""Tests for app.services.condition_estimation — CV card-condition estimator.

Pure PIL/numpy/cv2, no DB (the one DB-touching function, ``estimation_enabled``,
is exercised by monkeypatching ``get_setting``).  Synthetic card backs model
REAL Pokemon backs: a solid dark-blue BORDER ring around a bright chroma-neutral
swirl interior, rounded corners, composited over a LIGHT scan bed.  Wear is
injected as edge strips, corner discs, and a thin streak crossing the border.
"""

import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Import inventory_db before settings_db: the two form a circular import that
# only resolves cleanly when inventory_db initializes first (the order the app
# uses).  Touching settings_db first — as the estimation_enabled tests do —
# would otherwise raise a partial-init ImportError.
import app.db.inventory_db  # noqa: F401
import app.db.settings_db as settings_db
import app.services.condition_estimation as condition_estimation
from app.services.condition_estimation import (
    DEFAULT_THRESHOLDS,
    _back_wear_prob,
    _condition_from_score,
    estimate_condition,
    estimation_enabled,
)

NAVY = (25, 45, 120)  # solid blue border (LAB b well under 120)
YELLOW = (235, 200, 60)  # card-front border color (LAB b > 128)
SWIRL_BASE = (205, 208, 212)  # bright neutral interior base
SWIRL_DARK = (160, 168, 182)  # darker swirl patch
SWIRL_LIGHT = (238, 240, 242)  # near-white swirl highlight
WHITE = (235, 235, 230)  # abraded paper core
BED = (215, 218, 222)  # light scan bed

_BORDER_W_FRAC = 0.06  # drawn border width, fraction of card width
_CORNER_R_FRAC = 0.05  # drawn rounded-corner radius, fraction of card width

_CONDITION_ORDER = ["NM", "LP", "MP", "HP", "DMG"]


def _make_card_back(
    w=620,
    h=860,
    edge_white=None,
    corner_white=None,
    border_streak=False,
    border_color=NAVY,
    brightness=1.0,
):
    """Build a synthetic REAL-style card back with optional injected wear.

    Structure: light scan bed; rounded-corner card; solid ``border_color``
    border ring (~6% of card width); bright neutral noisy swirl interior.

    Args:
        edge_white: {"top"|"right"|"bottom"|"left": depth_frac} — white strip
            of the given depth (fraction of the perpendicular card dimension),
            spanning the full edge.
        corner_white: {"tl"|"tr"|"br"|"bl": radius_frac} — quarter-disc white
            blob at the corner tip, radius = frac * min(card_w, card_h).
        border_streak: draw a thin (~6px) white streak crossing the top border
            radially at mid-edge (crease signature).
        border_color: NAVY for backs; YELLOW simulates a card front.
        brightness: final RGB multiplier (for the invariance test).
    """
    rng = np.random.default_rng(20240714)
    edge_white = edge_white or {}
    corner_white = corner_white or {}

    canvas = np.array(BED, dtype=np.float32) * np.ones((h, w, 3), dtype=np.float32)
    mx, my = int(0.07 * w), int(0.07 * h)
    cw, ch = w - 2 * mx, h - 2 * my

    # Border base + mild noise (so the ring MAD is non-zero).
    card = np.array(border_color, dtype=np.float32) * np.ones((ch, cw, 3), dtype=np.float32)
    card += rng.normal(0.0, 5.0, card.shape)
    card = np.clip(card, 0, 255).astype(np.uint8)

    # Bright neutral swirl interior inside the border ring.
    bw = int(_BORDER_W_FRAC * cw)
    interior = np.array(SWIRL_BASE, dtype=np.float32) * np.ones((ch - 2 * bw, cw - 2 * bw, 3), dtype=np.float32)
    interior += rng.normal(0.0, 8.0, interior.shape)
    interior = np.clip(interior, 0, 255).astype(np.uint8)
    ih, iw = interior.shape[:2]
    cv2.ellipse(interior, (int(iw * 0.5), int(ih * 0.5)), (int(iw * 0.35), int(ih * 0.25)), 25, 0, 360, SWIRL_DARK, -1)
    cv2.ellipse(interior, (int(iw * 0.5), int(ih * 0.5)), (int(iw * 0.22), int(ih * 0.15)), 25, 0, 360, SWIRL_LIGHT, -1)
    card[bw : ch - bw, bw : cw - bw] = interior

    # Injected edge whitening — PATCHY (middle 50% of the edge), matching how
    # real wear presents; the estimator's edge metric is deliberately local
    # (whole-side uniform shortfall reads as print centering and is ignored).
    x0, x1 = int(0.25 * cw), int(0.75 * cw)
    y0, y1 = int(0.25 * ch), int(0.75 * ch)
    for edge, depth in edge_white.items():
        if edge == "top":
            card[0 : int(depth * ch), x0:x1] = WHITE
        elif edge == "bottom":
            card[ch - int(depth * ch) : ch, x0:x1] = WHITE
        elif edge == "left":
            card[y0:y1, 0 : int(depth * cw)] = WHITE
        elif edge == "right":
            card[y0:y1, cw - int(depth * cw) : cw] = WHITE

    # Injected corner discs (only the on-card quarter shows after the arc cut).
    corner_centers = {"tl": (0, 0), "tr": (cw, 0), "br": (cw, ch), "bl": (0, ch)}
    for corner, rfrac in corner_white.items():
        radius = int(rfrac * min(cw, ch))
        cv2.circle(card, corner_centers[corner], radius, WHITE, -1)

    # Thin white streak crossing the top border radially (crease signature).
    if border_streak:
        card[0 : int(0.07 * ch), cw // 2 - 3 : cw // 2 + 3] = WHITE

    # Rounded-corner card mask, composited over the bed.
    r = int(_CORNER_R_FRAC * cw)
    mask = np.zeros((ch, cw), dtype=np.uint8)
    cv2.rectangle(mask, (r, 0), (cw - 1 - r, ch - 1), 255, -1)
    cv2.rectangle(mask, (0, r), (cw - 1, ch - 1 - r), 255, -1)
    for ccx, ccy in ((r, r), (cw - 1 - r, r), (r, ch - 1 - r), (cw - 1 - r, ch - 1 - r)):
        cv2.circle(mask, (ccx, ccy), r, 255, -1)
    region = canvas[my : my + ch, mx : mx + cw]
    canvas[my : my + ch, mx : mx + cw] = np.where(mask[:, :, None] > 0, card, region)

    canvas = np.clip(canvas * brightness, 0, 255).astype(np.uint8)
    return Image.fromarray(canvas, "RGB")


def _worse_or_equal(condition: str, floor: str) -> bool:
    return _CONDITION_ORDER.index(condition) >= _CONDITION_ORDER.index(floor)


# ---------------------------------------------------------------------------
# Clean card
# ---------------------------------------------------------------------------


class TestCleanBack:
    def test_clean_back_is_nm(self):
        est = estimate_condition(_make_card_back())
        assert est is not None
        assert est.condition == "NM"
        assert est.score < DEFAULT_THRESHOLDS.cutoff_lp
        assert est.metrics.corners_worn == 0
        assert est.metrics.crease_score is None


# ---------------------------------------------------------------------------
# Edge whitening
# ---------------------------------------------------------------------------


class TestEdgeWhitening:
    def test_top_edge_ratio_matches_injection(self):
        # Edge wear semantics: eroded fraction of the border's expected depth.
        # A 2%-of-height strip eats roughly a third to two-thirds of the ~5%
        # nominal border on the synthetic card.
        est = estimate_condition(_make_card_back(edge_white={"top": 0.02}))
        assert est is not None
        measured = est.metrics.edge_whitening["top"]
        assert 0.2 < measured < 0.7
        # Top should dominate the other edges.
        assert measured > est.metrics.edge_whitening["bottom"]
        assert measured > est.metrics.edge_whitening["left"]
        assert measured > est.metrics.edge_whitening["right"]
        assert _worse_or_equal(est.condition, "LP")

    def test_increasing_edge_whitening_increases_score(self):
        scores = [estimate_condition(_make_card_back(edge_white={"top": d})).score for d in (0.01, 0.02, 0.03)]
        assert scores[0] < scores[1] < scores[2]


# ---------------------------------------------------------------------------
# Corner whitening
# ---------------------------------------------------------------------------


class TestCornerWhitening:
    def test_single_worn_corner(self):
        est = estimate_condition(_make_card_back(corner_white={"tl": 0.10}))
        assert est is not None
        cw = est.metrics.corner_whitening
        assert cw["tl"] > cw["tr"]
        assert cw["tl"] > cw["br"]
        assert cw["tl"] > cw["bl"]
        assert est.metrics.corners_worn == 1


# ---------------------------------------------------------------------------
# Crease detection (border-crossing streak)
# ---------------------------------------------------------------------------


class TestCrease:
    def test_border_crossing_streak_flags_crease(self):
        est = estimate_condition(_make_card_back(border_streak=True))
        assert est is not None
        assert "possible_crease" in est.flags
        assert est.metrics.crease_score is not None
        assert est.metrics.crease_score > 0

    def test_broad_edge_wear_does_not_flag_crease(self):
        est = estimate_condition(_make_card_back(edge_white={"top": 0.02}))
        assert est is not None
        assert "possible_crease" not in est.flags
        assert est.metrics.crease_score is None


# ---------------------------------------------------------------------------
# Guards / failure modes
# ---------------------------------------------------------------------------


class TestGuards:
    def test_garbage_image_returns_none(self):
        garbage = Image.new("RGB", (620, 860), (30, 30, 30))
        assert estimate_condition(garbage) is None

    def test_card_front_returns_none(self):
        front = _make_card_back(border_color=YELLOW)
        assert estimate_condition(front) is None

    def test_non_pokemon_game_returns_none(self):
        # The physical back of a double-faced Magic card is another card front,
        # and a blue frame clears the blue-border gate — a mint card graded DMG.
        # Nothing in this estimator generalizes past the Pokemon back.
        back = _make_card_back()
        assert estimate_condition(back) is not None
        assert estimate_condition(back, game="mtg") is None

    def test_all_edges_white_flags_sleeve(self):
        est = estimate_condition(_make_card_back(edge_white={"top": 0.04, "bottom": 0.04, "left": 0.04, "right": 0.04}))
        assert est is not None
        assert "sleeve_suspected" in est.flags


# ---------------------------------------------------------------------------
# Brightness invariance
# ---------------------------------------------------------------------------


class TestBrightnessInvariance:
    def test_edge_ratio_stable_across_brightness(self):
        dim = estimate_condition(_make_card_back(edge_white={"top": 0.02}, brightness=0.8))
        bright = estimate_condition(_make_card_back(edge_white={"top": 0.02}, brightness=1.2))
        assert dim is not None and bright is not None
        r_dim = dim.metrics.edge_whitening["top"]
        r_bright = bright.metrics.edge_whitening["top"]
        assert r_dim > 0 and r_bright > 0
        assert abs(r_dim - r_bright) <= 0.30 * max(r_dim, r_bright)


# ---------------------------------------------------------------------------
# Real-scan regression
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# estimation_enabled
# ---------------------------------------------------------------------------


class TestEstimationEnabled:
    def test_missing_defaults_true(self, monkeypatch):
        monkeypatch.setattr(settings_db, "get_setting", lambda k: None)
        assert estimation_enabled() is True

    def test_disabled_flag(self, monkeypatch):
        monkeypatch.setattr(settings_db, "get_setting", lambda k: '{"enabled": false}')
        assert estimation_enabled() is False

    def test_malformed_defaults_true(self, monkeypatch):
        monkeypatch.setattr(settings_db, "get_setting", lambda k: "garbage")
        assert estimation_enabled() is True


# ---------------------------------------------------------------------------
# score -> condition mapping
# ---------------------------------------------------------------------------


class TestConditionFromScore:
    def test_cutoff_ladder(self):
        th = DEFAULT_THRESHOLDS
        assert _condition_from_score(0.0) == "NM"
        assert _condition_from_score(th.cutoff_lp - 0.01) == "NM"
        assert _condition_from_score(th.cutoff_lp) == "LP"  # cutoff is exclusive on the low side
        assert _condition_from_score(th.cutoff_mp - 0.01) == "LP"
        assert _condition_from_score(th.cutoff_mp) == "MP"
        assert _condition_from_score(th.cutoff_hp - 0.01) == "MP"
        assert _condition_from_score(th.cutoff_hp) == "HP"
        assert _condition_from_score(th.cutoff_dmg - 0.01) == "HP"
        assert _condition_from_score(th.cutoff_dmg) == "DMG"
        assert _condition_from_score(th.cutoff_dmg + 10) == "DMG"


# ---------------------------------------------------------------------------
# learned back-wear model
# ---------------------------------------------------------------------------


class TestBackWearModel:
    def test_prob_none_when_model_absent(self, monkeypatch):
        # No model file -> suggest-only signal degrades to the geometric ladder.
        monkeypatch.setattr(condition_estimation, "_load_back_wear_model", lambda: None)
        assert _back_wear_prob(8.0, 0.03) is None
