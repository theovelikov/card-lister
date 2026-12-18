"""Virtual grader: rectification + centering on synthetic photos with known borders."""

import pytest

from app.models.grader import Box, Lines
from app.services.grader.centering import centering_from_lines, is_blue_back, measure_centering
from app.services.grader.rectify import rectify
from tests.grader_helpers import SILVER, YELLOW, card_rgb, photo, synthetic_photo
from tests.test_condition_estimation import _make_card_back

# (left, right) border px on a 630 px (10 px/mm) card, top/bottom fixed at 30.
CASES = {
    "50/50": (25, 25),
    "52/48": (26, 24),
    "58/42": (29, 21),
}


def _measure(image, **kwargs):
    rect = rectify(image)
    lines, confidence, skew = measure_centering(rect.image, **kwargs)
    return rect, centering_from_lines(lines, confidence=confidence, skew_deg=skew)


@pytest.mark.parametrize("name", CASES)
def test_measured_lr_matches_truth(name):
    left, right = CASES[name]
    rect, c = _measure(synthetic_photo(630, (left, right, 30, 30), YELLOW))
    assert rect.image.shape[:2] == (880, 630)
    assert rect.px_per_mm == pytest.approx(10.0)
    assert c.lr[0] == pytest.approx(100 * left / (left + right), abs=1.0)
    assert c.tb[0] == pytest.approx(50.0, abs=1.0)
    assert c.confidence > 0.8


def test_rotated_photo_is_straightened():
    rect, c = _measure(synthetic_photo(630, (29, 21, 34, 26), YELLOW, rotate_deg=2.0))
    assert "card_not_detected" not in rect.flags
    assert c.lr[0] == pytest.approx(58.0, abs=1.0)
    assert c.tb[0] == pytest.approx(100 * 34 / 60, abs=1.0)
    assert abs(c.skew_deg) < 0.5


def test_card_cropped_to_its_cut():
    # eBay-style scan with no background: detection must not settle on the art box.
    card, mask = card_rgb(630, (29, 21, 30, 30))
    rect, c = _measure(photo(card, mask, margin=0))
    assert "card_fills_frame" in rect.flags
    assert rect.image.shape[:2] == (880, 630)
    assert c.lr[0] == pytest.approx(58.0, abs=1.0)


def test_silver_border():
    _rect, c = _measure(synthetic_photo(630, (29, 21, 30, 30), SILVER, rotate_deg=-1.5))
    assert c.lr[0] == pytest.approx(58.0, abs=1.0)
    assert c.confidence > 0.5


def test_blue_back():
    rect, c = _measure(_make_card_back(), blue_back=True)
    assert is_blue_back(rect.image)
    assert c.lr[0] == pytest.approx(50.0, abs=1.0)
    assert c.tb[0] == pytest.approx(50.0, abs=1.0)
    assert c.confidence > 0.8


def test_borderless_card_gets_low_confidence():
    # Artwork runs to the cut: no border colour to model.
    _rect, c = _measure(synthetic_photo(630, (0, 0, 0, 0), YELLOW))
    assert c.confidence < 0.3


def test_centering_from_lines_formula():
    lines = Lines(outer=Box(left=0, top=0, right=100, bottom=140), inner=Box(left=6, top=10, right=96, bottom=130))
    c = centering_from_lines(lines, confidence=0.7)
    assert c.lr == (60.0, 40.0)
    assert c.tb == (50.0, 50.0)
    assert c.worst == 60.0
    assert c.confidence == 0.7
