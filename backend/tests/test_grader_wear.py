"""Virtual grader: corner/edge whitening on synthetic photos (20 px/mm)."""

import cv2
import numpy as np
import pytest

from app.models.grader import Rect
from app.services.grader.centering import measure_centering
from app.services.grader.rectify import rectify
from app.services.grader.wear import analyze_wear
from tests.grader_helpers import SILVER, WHITE, card_rgb, photo

MM = 20
CARD_W = 63 * MM
NAVY = (22, 38, 110)  # RGB Pokemon back border


def _wear(card, mask):
    rect = rectify(photo(card, mask, rotate_deg=1.0))
    lines, _conf, _skew = measure_centering(rect.image)
    corners, edges, surface, flags = analyze_wear(rect.image, "front", lines, rect.px_per_mm, False)
    return {loc.location: loc for loc in corners + edges}, surface, flags


def _overlaps(box: Rect, x0: float, y0: float, x1: float, y1: float) -> bool:
    return box.x < x1 and box.x + box.w > x0 and box.y < y1 and box.y + box.h > y0


@pytest.fixture(scope="module")
def clean_card():
    return card_rgb(CARD_W, (3 * MM, 3 * MM, 3 * MM, 3 * MM))


def test_clean_card_reads_clean(clean_card):
    locs, surface, _flags = _wear(*clean_card)
    assert all(loc.score < 0.05 for loc in locs.values())
    assert all(loc.confidence == 1.0 and loc.pass_prob > 0.95 for loc in locs.values())
    assert surface.assessable is False and surface.pass_prob is None


def test_nicks_flag_only_their_locations(clean_card):
    card, mask = clean_card
    card = card.copy()
    h = card.shape[0]
    # Right-edge nick: 0.4 mm deep, 1.5 mm long, at 40% height.
    nick_y = int(0.4 * h)
    card[nick_y : nick_y + int(1.5 * MM), CARD_W - int(0.4 * MM) :] = WHITE
    # Bottom-left corner ding centred on the rounded corner's arc.
    r = 3 * MM
    ding = (int(r - r * 0.7071), int(h - 1 - r + r * 0.7071))
    cv2.circle(card, ding, MM, WHITE, -1)

    locs, _surface, _flags = _wear(card, mask)
    assert locs["right"].score > 0.5 and locs["right"].pass_prob < 0.2
    assert locs["bl"].score > 0.5 and locs["bl"].pass_prob < 0.2
    # The rectified image matches card px to within the 1° re-straightening.
    assert any(
        _overlaps(b, CARD_W - 30, nick_y - 20, CARD_W, nick_y + 1.5 * MM + 20) for b in locs["right"].defect_boxes
    )
    assert any(_overlaps(b, 0, h - r - 20, r + 20, h) for b in locs["bl"].defect_boxes)
    for name in ("tl", "tr", "br", "top", "bottom", "left"):
        assert locs[name].score < 0.05, name


def test_glare_is_not_whitening(clean_card):
    card, mask = clean_card
    card = card.copy()
    h = card.shape[0]
    glare = (253, 253, 253)
    cv2.circle(card, (CARD_W // 2, h // 2), 8 * MM, glare, -1)  # interior
    cv2.circle(card, (2 * MM, int(0.6 * h)), 4 * MM, glare, -1)  # over the left border + cut
    locs, _surface, flags = _wear(card, mask)
    assert all(loc.score < 0.05 for loc in locs.values())
    assert "glare_left" in flags


def test_low_resolution_is_not_clean():
    card, mask = card_rgb(630, (30, 30, 30, 30))  # 10 px/mm
    rect = rectify(photo(card, mask))
    lines, _c, _s = measure_centering(rect.image)
    corners, edges, _surface, _flags = analyze_wear(rect.image, "front", lines, rect.px_per_mm, False)
    for loc in corners + edges:
        assert loc.confidence < 0.5
        assert loc.pass_prob < 0.95
        assert loc.note is not None


def test_silver_border_caps_confidence():
    card, mask = card_rgb(CARD_W, (3 * MM, 3 * MM, 3 * MM, 3 * MM), SILVER)
    rect = rectify(photo(card, mask))
    lines, _c, _s = measure_centering(rect.image)
    corners, _edges, _surface, flags = analyze_wear(rect.image, "front", lines, rect.px_per_mm, False)
    assert "low_chroma_border" in flags
    assert all(loc.confidence <= 0.5 for loc in corners)
    assert np.mean([loc.score for loc in corners]) < 0.05


def test_uniform_rim_line_is_not_whitening(clean_card):
    """A bright line along a whole edge (the cut face catching light, a slab well) is geometry, not wear."""
    card, mask = clean_card
    card = card.copy()
    card[:, CARD_W - int(0.3 * MM) :] = (225, 225, 225)
    locs, _surface, _flags = _wear(card, mask)
    assert locs["right"].score < 0.05
    assert not locs["right"].defect_boxes


def test_white_chip_at_the_cut_stands_out_of_a_uniform_rim():
    """A tiny chip of paper on a dark cut is wear even though a whole-edge bright rim is not.

    Regression: a PSA 9's back corners each had a ~0.2 mm white fleck on the
    navy cut (PSA's own 30 px/mm cert scan) and read clean at confidence 0.3."""
    card, mask = card_rgb(CARD_W, (3 * MM, 3 * MM, 3 * MM, 3 * MM), NAVY)
    card = card.copy()
    h = card.shape[0]
    card[:, CARD_W - int(0.3 * MM) :] = (225, 225, 225)  # cut face lit along the whole right edge
    r = 3 * MM
    chip = (round(r - (r - 3) * 0.7071), round(h - 1 - r + (r - 3) * 0.7071))  # 3 px inside the bl arc
    cv2.circle(card, chip, 3, WHITE, -1)  # ~0.3 mm across
    rect = rectify(photo(card, mask, bg=(8, 8, 10)))
    lines, _conf, _skew = measure_centering(rect.image)
    corners, edges, _surface, _flags = analyze_wear(rect.image, "back", lines, rect.px_per_mm, True)
    locs = {loc.location: loc for loc in corners + edges}
    assert locs["bl"].score > 0.5 and locs["bl"].pass_prob < 0.2  # seen through a slab still counts
    assert any(_overlaps(b, 0, h - r, r, h) for b in locs["bl"].defect_boxes)
    assert locs["right"].score < 0.05
    for name in ("tl", "tr", "br", "top", "bottom", "left"):
        assert locs[name].score < 0.05, name
