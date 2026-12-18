"""Tests for the Mega-Evolution-era collector strip rescue.

Heavy reverse-holo foil on 2026 English cards wrecks the artwork hash while the
printed strip at the bottom left — "J | CRI EN  072/086 " — stays legible.
Two failures came out of that: the rarity glyph read as a trailing digit on the
denominator, and the set code itself never being read at all.
"""

from __future__ import annotations

from unittest.mock import patch

from PIL import Image

from app.services.identification.collector_strip import (
    StripReading,
    _codes_in,
    _resolve,
    _total_corroborates,
)
from app.services.identification.hashing import StrategyResult
from app.services.identification.identifier import CardIdentifier
from app.services.identification.ocr_number_matching import strip_rarity_glyph_digit
from app.services.identification.ocr_reranking import verify_and_rerank_by_set

CODE_INDEX = {
    "CRI": ("me4", 86),
    "ASC": ("me2pt5", 217),
    "PAF": ("sv4pt5", 167),
    # Pitch Black shipped without a printed total in the catalog.
    "PBL": ("me5", None),
}
NO_CANDIDATES: frozenset[tuple[str, str]] = frozenset()


def _sr(card_id: str, distance: float) -> StrategyResult:
    return StrategyResult(card_id=card_id, main_distance=int(distance), combined_distance=distance, query_hashes={})


# ---------- rarity glyph on the denominator ----------


def test_glyph_digit_trimmed_when_padding_survived():
    """Chaos Rising prints "072/086 "; the filled circle reads as a fourth digit."""
    assert strip_rarity_glyph_digit("072", "0860") == "086"


def test_glyph_trim_declines_when_numerator_lost_its_padding():
    """ "25/162" is an ordinary read: without the padding zero the widths prove nothing."""
    assert strip_rarity_glyph_digit("25", "162") is None


def test_glyph_trim_declines_on_equal_widths():
    assert strip_rarity_glyph_digit("176", "217") is None


def test_glyph_laden_total_still_verifies_the_right_reprint():
    """The Minccino scan: "072/0860" must verify me4-72, not contradict it."""
    scored = [_sr("xyp-XY150", 14.0), _sr("me4-72", 20.0)]
    rows = [
        {"id": "xyp-XY150", "number": "XY150", "set_printed_total": 211},
        {"id": "me4-72", "number": "72", "set_printed_total": 86},
    ]

    class _Conn:
        def execute(self, *_args):
            return self

        def fetchall(self):
            return rows

        def close(self):
            pass

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=_Conn()):
        _, verifications, _ = verify_and_rerank_by_set(
            Image.new("RGB", (100, 100)), scored, {"name": None, "set_number": "072/0860", "hp": None}
        )

    assert verifications["me4-72"].total_matches is True
    assert verifications["me4-72"].verified is True
    assert verifications["xyp-XY150"].verified is False
    # The banner should quote the printed denominator, not the glyph.
    assert verifications["me4-72"].ocr_total == "086"


# ---------- reading the set code ----------


def test_code_found_inside_a_merged_run():
    """The box prints "CRI" flush against "EN", so Tesseract returns one run."""
    assert "CRI" in _codes_in("fle ASRUENTO727 086 CRiex", CODE_INDEX)


def test_code_tolerates_the_i_l_confusion():
    assert "CRI" in _codes_in("y{CRi en} 0727 086", CODE_INDEX)


def test_no_code_on_a_strip_that_prints_none():
    assert _codes_in("Illus. Ken Sugimori 4/102", CODE_INDEX) == []


def test_denominator_corroborates_by_equality_and_by_prefix():
    assert _total_corroborates("086", 86) is True
    # The band's right edge clips the last digit often enough to matter.
    assert _total_corroborates("21", 217) is True
    assert _total_corroborates("162", 86) is False


def test_resolve_needs_the_denominator_to_back_the_code():
    """A code read out of foil noise resolves nothing unless the total agrees."""
    assert _resolve({"PAF": 3}, [("072", "086")], CODE_INDEX, NO_CANDIDATES) is None


def test_resolve_returns_the_set_the_two_groups_agree_on():
    reading = _resolve({"CRI": 2, "PAF": 1}, [("072", "086")], CODE_INDEX, NO_CANDIDATES)
    assert reading == StripReading(set_code="CRI", set_id="me4", printed_total=86, number="072")


def test_resolve_prefers_the_longest_numerator_on_a_tie():
    """The band clips leading digits far more often than it invents them."""
    reading = _resolve({"ASC": 2}, [("76", "217"), ("176", "217")], CODE_INDEX, NO_CANDIDATES)
    assert reading is not None
    assert reading.number == "176"


def test_missing_printed_total_falls_back_to_the_visual_candidates():
    """Pitch Black carries no printed total, so the hash's shortlist stands in for it."""
    assert _resolve({"PBL": 3}, [("072", "084")], CODE_INDEX, NO_CANDIDATES) is None

    reading = _resolve({"PBL": 3}, [("072", "084")], CODE_INDEX, frozenset({("me5", "72")}))
    assert reading == StripReading(set_code="PBL", set_id="me5", printed_total=None, number="072")


# ---------- promoting the candidate from the named set ----------


def _identifier_with(set_ids: dict[str, str], numbers: dict[str, str]) -> CardIdentifier:
    identifier = CardIdentifier.__new__(CardIdentifier)
    identifier._index = type("Index", (), {"card_set_ids": set_ids, "card_numbers": numbers})()
    return identifier


def test_strip_promotes_the_only_candidate_from_the_named_set():
    """The Drampa scan: the hash ranked the right card third, the code names its set."""
    identifier = _identifier_with(
        {"xy6-106": "xy6", "me2pt5-176": "me2pt5", "swsh1-82": "swsh1"},
        {"xy6-106": "106", "me2pt5-176": "176", "swsh1-82": "82"},
    )
    scored = [_sr("xy6-106", 22.0), _sr("me2pt5-176", 20.0), _sr("swsh1-82", 16.0)]
    strip = StripReading(set_code="ASC", set_id="me2pt5", printed_total=217, number="176")

    promoted = identifier._promote_strip_set(strip, scored)

    assert promoted is not None
    assert promoted[0].card_id == "me2pt5-176"
    assert {s.card_id for s in promoted} == {s.card_id for s in scored}


def test_strip_declines_when_no_candidate_belongs_to_the_named_set():
    identifier = _identifier_with({"xy6-106": "xy6"}, {"xy6-106": "106"})
    strip = StripReading(set_code="ASC", set_id="me2pt5", printed_total=217, number="176")

    assert identifier._promote_strip_set(strip, [_sr("xy6-106", 22.0)]) is None


def test_strip_verification_stays_unverified_when_the_numerator_was_clipped():
    """A promotion driven by the set code alone must keep the card in review."""
    identifier = _identifier_with({"me2pt5-176": "me2pt5"}, {"me2pt5-176": "176"})
    clipped = StripReading(set_code="ASC", set_id="me2pt5", printed_total=217, number="76")

    verification = identifier._strip_verification(clipped, "me2pt5-176")

    assert verification is not None
    assert verification.verified is False
    assert verification.total_matches is True
