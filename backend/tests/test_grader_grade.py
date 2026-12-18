"""Virtual grader: the PSA grade model on hand-built side analyses."""

import pytest

from app.models.grader import Box, Lines, SideAnalysis, Slab, Surface, WearLocation
from app.services.grader.centering import centering_from_lines
from app.services.grader.grade import estimate_grade, location_pass_prob
from app.services.grader.wear import CORNERS, EDGES, FRONT_SURFACE_NOTE, location_confidence


def _side(left: float, right: float, *, px_per_mm: float = 20.0, wear: dict[str, float] | None = None) -> SideAnalysis:
    """A front with the given left/right border (mm), 3 mm top/bottom, and optional wear scores."""
    w, h = round(63 * px_per_mm), round(88 * px_per_mm)
    b = 3 * px_per_mm
    lines = Lines(
        outer=Box(left=0, top=0, right=w, bottom=h),
        inner=Box(left=left * px_per_mm, top=b, right=w - right * px_per_mm, bottom=h - b),
    )
    conf = location_confidence(px_per_mm, slabbed=False)
    wear = wear or {}

    def loc(name: str) -> WearLocation:
        score = wear.get(name, 0.0)
        kind = "corner" if name in CORNERS else "edge"
        return WearLocation(
            location=name, score=score, pass_prob=location_pass_prob(kind, score, conf), confidence=conf
        )

    return SideAnalysis(
        side="front",
        image_url="/uploads/grader/x/front.jpg",
        source_url=None,
        width=w,
        height=h,
        px_per_mm=px_per_mm,
        slabbed=False,
        lines=lines,
        auto_lines=lines,
        centering=centering_from_lines(lines, confidence=0.95),
        corners=[loc(n) for n in CORNERS],
        edges=[loc(n) for n in EDGES],
        surface=Surface(assessable=False, score=None, pass_prob=None, note=FRONT_SURFACE_NOTE),
    )


def test_off_center_front_caps_at_9():
    g = estimate_grade(_side(3.48, 2.52), None, None)  # 58/42
    assert g.centering_cap == 9
    assert g.p10 < 0.1
    assert g.limiting_factor.startswith("Front L/R 58/42")


def test_borderline_centering_is_a_half_grade():
    g = estimate_grade(_side(3.1, 2.9), None, None)  # ~52/48 at 20 px/mm: clearly fine
    assert g.centering_cap == 10
    g = estimate_grade(_side(3.33, 2.67), None, None)  # ~55.5/44.5: a coin flip for a 10
    assert g.centering_cap == 9.5


def test_clean_centered_high_res_is_likely_gem():
    g = estimate_grade(_side(3.0, 3.0), None, None)
    assert g.centering_cap == 10
    assert g.p10 > 0.5
    assert g.likely_grade == "10"


def test_low_resolution_lowers_p10():
    high = estimate_grade(_side(3.0, 3.0, px_per_mm=20), None, None)
    low = estimate_grade(_side(3.0, 3.0, px_per_mm=9), None, None)
    assert low.p10 < high.p10


def test_whitened_corner_limits_grade():
    g = estimate_grade(_side(3.0, 3.0, wear={"bl": 0.9}), None, None)
    assert g.p10 < 0.05
    assert g.limiting_factor == "Front bottom-left corner whitening"


def test_psa9_regrade_mode_reduces_p10():
    side = _side(3.0, 3.0)
    raw = estimate_grade(side, None, None)
    regrade = estimate_grade(side, None, Slab(slabbed=True, company="PSA", grade="9"))
    assert regrade.regrade_mode and not raw.regrade_mode
    assert regrade.p10 == pytest.approx(raw.p10 * 0.25, abs=1e-3)
    assert any("uncalibrated" in n for n in regrade.notes)


@pytest.mark.parametrize("left", [3.0, 3.48, 4.2, 5.0])
def test_distribution_sums_to_one(left):
    g = estimate_grade(
        _side(left, 6.0 - left, wear={"top": 0.4}), _side(3.0, 3.0).model_copy(update={"side": "back"}), None
    )
    assert sum(g.distribution.values()) == pytest.approx(1.0, abs=1e-6)
    assert g.distribution["10"] == pytest.approx(g.p10, abs=1e-3)
    assert g.likely_grade == max(g.distribution, key=g.distribution.get)


def _unread_back() -> SideAnalysis:
    back = _side(3.0, 3.0).model_copy(update={"side": "back"})
    return back.model_copy(
        update={
            "corners": [loc.model_copy(update={"confidence": 0.0}) for loc in back.corners],
            "edges": [loc.model_copy(update={"confidence": 0.0}) for loc in back.edges],
        }
    )


def test_unread_back_corners_and_edges_show_as_unknown():
    g = estimate_grade(_side(3.0, 3.0), _unread_back(), None)
    back = {s.criterion: s for s in g.subgrades if s.side == "back"}
    assert back["corners"].pass_prob is None and back["edges"].pass_prob is None
    assert back["corners"].detail == "not read (card edge not located)"


def test_unread_back_wear_weighs_like_a_missing_back_photo():
    front = _side(3.0, 3.0)
    unread = estimate_grade(front, _unread_back(), None)
    no_back = estimate_grade(front, None, None)
    clean_back = estimate_grade(front, _side(3.0, 3.0).model_copy(update={"side": "back"}), None)
    eight_unseen_locations = 0.9**8
    assert unread.p10 > clean_back.p10 * eight_unseen_locations * 1.5
    assert unread.p10 == pytest.approx(clean_back.p10 * 0.95 / _clean_wear_p10(clean_back), rel=0.05)
    assert unread.p10 >= no_back.p10 * 0.5


def _clean_wear_p10(g) -> float:
    import math

    back = _side(3.0, 3.0).model_copy(update={"side": "back"})
    return math.prod(loc.pass_prob for loc in [*back.corners, *back.edges])
