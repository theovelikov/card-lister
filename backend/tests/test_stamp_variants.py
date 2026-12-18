"""Tests for stamped/unstamped promo disambiguation.

A commemorative stamp moves the artwork phash by 2-4 bits — less than the noise
of a real scan — so the stamped print and the plain one can only be told apart by
looking at the stamp itself. stamp_variants locates it by diffing the pair's own
catalogue references and then asks the scan which of the two it resembles.

What is guarded here is mostly the abstaining: the check must stay off every card
that has no stamped twin, and off pairs whose two references are differently
sourced renders that disagree all over the face rather than at one mark.
"""

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.identification import stamp_variants
from app.services.identification.hashing import StrategyResult

PAIR = ("swshp-SWSH167", "swshp-SWSH167-stamped")
VARIANTS = {
    "swshp-SWSH167": None,
    "swshp-SWSH167-stamped": "stamped",
    "sv3-85": None,
    "orphan-stamped": "stamped",
}


@pytest.fixture(autouse=True)
def clean_caches():
    stamp_variants.reset_caches()
    yield
    stamp_variants.reset_caches()


def _blank() -> np.ndarray:
    """A plausible card face: smooth background, so a graft stands out."""
    rng = np.random.default_rng(7)
    grid = np.linspace(40, 210, stamp_variants._REF_W, dtype=np.float32)
    face = np.tile(grid, (stamp_variants._REF_H, 1))
    return np.clip(face + rng.normal(0, 3, face.shape), 0, 255).astype(np.uint8)


# A stamp-sized, stamp-shaped mark: ~1600px on the 400x557 grid, the size the
# real 25th-anniversary logo occupies. Textured rather than flat, because a
# constant patch has no variance for normalised correlation to work with.
_MARK_BOX = (305, 230, 350, 266)


def _with_mark(face: np.ndarray, box: tuple[int, int, int, int] = _MARK_BOX) -> np.ndarray:
    marked = face.copy()
    x0, y0, x1, y1 = box
    rows = np.arange(y1 - y0)[:, None]
    cols = np.arange(x1 - x0)[None, :]
    marked[y0:y1, x0:x1] = np.where((rows // 4 + cols // 4) % 2 == 0, 20, 245)
    return marked


def _install(base: np.ndarray, stamped: np.ndarray) -> None:
    """Seed the reference cache so no image files are needed."""
    stamp_variants._references[PAIR[0]] = base
    stamp_variants._references[PAIR[1]] = stamped


def _to_image(grid: np.ndarray) -> Image.Image:
    return Image.fromarray(grid).convert("RGB")


def _scored(*ids: str) -> list[StrategyResult]:
    return [
        StrategyResult(card_id=cid, combined_distance=float(2 * i), main_distance=2 * i, query_hashes={})
        for i, cid in enumerate(ids)
    ]


class TestStampPairIds:
    def test_stamped_card_finds_its_base(self):
        assert stamp_variants.stamp_pair_ids("swshp-SWSH167-stamped", VARIANTS) == PAIR

    def test_stamped_row_whose_base_is_missing_is_not_a_pair(self):
        assert stamp_variants.stamp_pair_ids("orphan-stamped", VARIANTS) is None

    def test_suffix_alone_does_not_make_a_pair(self):
        # A card genuinely named "...-stamped" but not flagged as the variant.
        assert stamp_variants.stamp_pair_ids("sv3-85-stamped", {"sv3-85": None, "sv3-85-stamped": None}) is None


class TestStampRegionDetection:
    def test_one_compact_mark_is_found(self):
        face = _blank()
        box = stamp_variants._largest_diff_box(face, _with_mark(face))
        assert box is not None
        x0, y0, x1, y1 = box
        assert x0 == pytest.approx(305 / 400, abs=0.03) and x1 == pytest.approx(350 / 400, abs=0.03)
        assert y0 == pytest.approx(230 / 557, abs=0.03) and y1 == pytest.approx(266 / 557, abs=0.03)

    def test_a_band_across_the_card_is_not_a_stamp(self):
        """Stamp-sized in area, but the wrong shape — a crop seam, not a mark."""
        face = _blank()
        assert stamp_variants._largest_diff_box(face, _with_mark(face, (0, 0, 400, 8))) is None

    def test_references_that_disagree_all_over_are_refused(self):
        """Two differently-sourced renders of the same print: no region means "stamp"."""
        rng = np.random.default_rng(3)
        face = _blank()
        other = np.clip(face.astype(np.int16) + rng.integers(-120, 120, face.shape), 0, 255).astype(np.uint8)
        assert stamp_variants._largest_diff_box(face, other) is None


class TestWhichPrint:
    def test_abstains_when_the_region_resembles_neither(self):
        face = _blank()
        _install(face, _with_mark(face))
        rng = np.random.default_rng(11)
        noise = rng.integers(0, 255, face.shape, dtype=np.int16).astype(np.uint8)
        assert stamp_variants.which_print(*PAIR, _to_image(noise)) is None

    def test_a_later_view_can_decide_what_the_first_could_not(self):
        face = _blank()
        stamped = _with_mark(face)
        _install(face, stamped)
        rng = np.random.default_rng(13)
        unusable = _to_image(rng.integers(0, 255, face.shape, dtype=np.int16).astype(np.uint8))
        assert stamp_variants.which_print(*PAIR, unusable, _to_image(stamped)) is True


class TestRerankByStamp:
    def test_promotes_the_stamped_print_over_the_plain_one(self):
        face = _blank()
        stamped = _with_mark(face)
        _install(face, stamped)
        ranked, verdict = stamp_variants.rerank_by_stamp(
            _scored(PAIR[0], PAIR[1], "sv3-85"), VARIANTS, [_to_image(stamped)]
        )
        assert verdict == (PAIR[1], PAIR[0])
        assert ranked[0].card_id == PAIR[1]
        # The print that lost stays selectable rather than being dropped.
        assert {s.card_id for s in ranked} == {PAIR[0], PAIR[1], "sv3-85"}

    def test_keeps_the_plain_print_when_the_scan_has_no_stamp(self):
        face = _blank()
        _install(face, _with_mark(face))
        ranked, verdict = stamp_variants.rerank_by_stamp(
            _scored(PAIR[1], PAIR[0], "sv3-85"), VARIANTS, [_to_image(face)]
        )
        assert verdict == (PAIR[0], PAIR[1])
        assert ranked[0].card_id == PAIR[0]

    def test_cards_with_no_stamped_print_are_left_alone(self):
        scored = _scored("sv3-85", "sv1-30")
        ranked, verdict = stamp_variants.rerank_by_stamp(scored, VARIANTS, [_to_image(_blank())])
        assert verdict is None
        assert [s.card_id for s in ranked] == ["sv3-85", "sv1-30"]

    def test_does_nothing_when_only_one_half_of_the_pair_is_in_contention(self):
        face = _blank()
        _install(face, _with_mark(face))
        scored = _scored(PAIR[0], "sv3-85")
        ranked, verdict = stamp_variants.rerank_by_stamp(scored, VARIANTS, [_to_image(face)])
        assert verdict is None
        assert [s.card_id for s in ranked] == [PAIR[0], "sv3-85"]

    def test_undecided_evidence_leaves_the_ranking_untouched(self):
        face = _blank()
        _install(face, face.copy())
        scored = _scored(PAIR[0], PAIR[1])
        ranked, verdict = stamp_variants.rerank_by_stamp(scored, VARIANTS, [_to_image(face)])
        assert verdict is None
        assert [s.card_id for s in ranked] == [PAIR[0], PAIR[1]]

    def test_empty_candidates_are_handled(self):
        assert stamp_variants.rerank_by_stamp([], VARIANTS, [None]) == ([], None)
