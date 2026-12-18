"""Tests for app.services.identification.ocr_reranking."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from PIL import Image

from app.models.card import Card
from app.services.identification.hashing import StrategyResult
from app.services.identification.ocr_number_matching import (
    SET_RERANK_MAX_DISTANCE_GAP,
    SET_RERANK_MAX_DISTANCE_GAP_DEFINITIVE,
    SET_RERANK_MAX_DISTANCE_GAP_STRONG,
    SET_RERANK_MAX_PROMOTED_DISTANCE,
    _ocr_number_fuzzy_match,
    _single_digit_difference,
    get_set_verification_for_card,
    normalize_card_number,
    ocr_number_padded_match,
)
from app.services.identification.ocr_reranking import (
    ocr_only_identification,
    ocr_verify_and_rerank,
    set_number_lookup,
    verify_and_rerank_by_set,
)

# ---------- normalize_card_number ----------


def test_normalize_strips_leading_zeros():
    assert normalize_card_number("095") == "95"


def test_normalize_all_zeros():
    assert normalize_card_number("000") == "0"


def test_set_verification_recovers_slashless_number_and_total_stream():
    card = Card(
        id="fan-rotom", name="Fan Rotom", number="171", set_id="asc", set_name="Ascended Heroes", set_printed_total=217
    )
    result = get_set_verification_for_card("8171721748", None, card)
    assert result.number_matches is True
    assert result.total_matches is True
    assert result.verified is True


def test_set_verification_slashless_stream_requires_number_before_total():
    card = Card(
        id="fan-rotom", name="Fan Rotom", number="171", set_id="asc", set_name="Ascended Heroes", set_printed_total=217
    )
    result = get_set_verification_for_card("2179991718", None, card)
    assert result.verified is False


# ---------- _single_digit_difference ----------


def test_single_digit_diff_two_chars():
    assert _single_digit_difference("999", "119") is False


def test_single_digit_diff_different_lengths():
    assert _single_digit_difference("19", "119") is False


def test_single_digit_diff_single_char():
    assert _single_digit_difference("9", "1") is False


def test_single_digit_diff_two_digit_ocr_confusion():
    # 1↔7 IS a known OCR confusion — should still match for 2-digit numbers
    assert _single_digit_difference("17", "11") is True
    assert _single_digit_difference("43", "48") is True  # 3↔8
    assert _single_digit_difference("15", "16") is True  # 5↔6


def test_single_digit_diff_two_digit_no_false_positive():
    # "90" vs "60" must NOT match — this was the Grimsley's Move / Croagunk bug
    assert _single_digit_difference("90", "60") is False


# ---------- _ocr_number_fuzzy_match ----------


def test_fuzzy_suffix_match():
    assert _ocr_number_fuzzy_match("25", "125") is True


def test_fuzzy_phantom_trailing_digit_no_false_positive_short_expected():
    """'171' should NOT match '17' — 3-digit number is not '17' with a phantom trailing digit.

    Gift Energy (171/196) was falsely matching Scyther (#17) via this path.
    """
    assert _ocr_number_fuzzy_match("171", "17") is False


def test_fuzzy_phantom_trailing_digit_no_false_positive_251_vs_25():
    """'251' should NOT match '25' — same class of false positive as 171/17."""
    assert _ocr_number_fuzzy_match("251", "25") is False


def test_fuzzy_no_false_positive_short_tail_diff():
    """'91' should NOT match '197' — 2-digit tail with single-digit-diff is too permissive."""
    assert _ocr_number_fuzzy_match("91", "197") is False


def test_fuzzy_empty_inputs():
    assert _ocr_number_fuzzy_match("", "164") is False
    assert _ocr_number_fuzzy_match("164", "") is False


def test_verification_radiant_collection_dedenne():
    """Dedenne RC10/RC32: OCR reads 'RC10' and 'RC32', card is RC10 in set of 83."""
    card = _stub_card(number="RC10", set_printed_total=83)
    result = get_set_verification_for_card("RC10", "RC32", card)
    assert result.number_matches is True
    assert result.verified is True


def test_verification_radiant_collection_wrong_card():
    """OCR reads 'RC13' but candidate card is #21 (wrong card)."""
    card = _stub_card(number="21", set_printed_total=None)
    result = get_set_verification_for_card("RC13", "RC32", card)
    assert result.number_matches is False


# ---------- get_set_verification_for_card ----------


def _stub_card(number="25", set_printed_total=102) -> Card:
    return Card(
        id="test-card",
        name="Pikachu",
        number=number,
        set_id="base1",
        set_name="Base Set",
        set_printed_total=set_printed_total,
    )


def test_verification_exact_match():
    card = _stub_card(number="25", set_printed_total=102)
    result = get_set_verification_for_card("25", "102", card)
    assert result.verified is True
    assert result.number_matches is True
    assert result.total_matches is True


def test_verification_number_with_leading_zeros():
    card = _stub_card(number="95", set_printed_total=102)
    result = get_set_verification_for_card("095", "102", card)
    assert result.verified is True
    assert result.number_matches is True


def test_verification_mismatch():
    card = _stub_card(number="25", set_printed_total=102)
    result = get_set_verification_for_card("99", "102", card)
    assert result.number_matches is False
    assert result.verified is True  # total still matches


def test_verification_both_mismatch():
    card = _stub_card(number="25", set_printed_total=102)
    result = get_set_verification_for_card("99", "200", card)
    assert result.number_matches is False
    assert result.total_matches is False
    assert result.verified is False


def test_verification_no_ocr_number():
    card = _stub_card(number="25", set_printed_total=102)
    result = get_set_verification_for_card(None, "102", card)
    assert result.number_matches is None  # untestable — no OCR number
    assert result.total_matches is True
    assert result.verified is True  # total matched


def test_verification_no_ocr_data():
    card = _stub_card(number="25", set_printed_total=102)
    result = get_set_verification_for_card(None, None, card)
    # Both default to True when untestable, but verified should be False
    # because no field was actually checked and matched.
    assert result.verified is False


def test_verification_suffix_match():
    """OCR might read partial number that ends with the card number."""
    card = _stub_card(number="25", set_printed_total=102)
    result = get_set_verification_for_card("125", None, card)
    # "25" ends with "25" — suffix match
    assert result.number_matches is True


def test_verification_single_digit_ocr_error():
    """OCR reads '919' instead of '119' -- single digit substitution should match."""
    card = _stub_card(number="119", set_printed_total=132)
    result = get_set_verification_for_card("919", "132", card)
    assert result.number_matches is True
    assert result.total_matches is True
    assert result.verified is True


def test_verification_single_digit_ocr_no_false_positive():
    """'919' should NOT match '192' -- differs in all 3 positions."""
    card = _stub_card(number="192", set_printed_total=217)
    result = get_set_verification_for_card("919", "217", card)
    assert result.number_matches is False
    assert result.total_matches is True
    assert result.verified is True


def test_verification_phantom_leading_digit_future_booster():
    """Real failure: Future Booster Energy Capsule, OCR '3764/782', expected 164/182."""
    card = _stub_card(number="164", set_printed_total=182)
    result = get_set_verification_for_card("3764", "782", card)
    assert result.number_matches is True
    assert result.total_matches is True
    assert result.verified is True


def test_verification_phantom_digits_earthen_vessel():
    """Real failure: Earthen Vessel, OCR '9706/1314', expected 106/131."""
    card = _stub_card(number="106", set_printed_total=131)
    result = get_set_verification_for_card("9706", "1314", card)
    assert result.number_matches is True
    assert result.total_matches is True
    assert result.verified is True


def test_verification_garbage_ocr_buddy_poffin():
    """Real failure: Buddy-Buddy Poffin, OCR '5/8', expected 101/131.

    This is pure garbage OCR — '5' should NOT match '101' (too short,
    no fuzzy relationship).  The fix for this case is improving OCR
    quality, not loosening matching.
    """
    card = _stub_card(number="101", set_printed_total=131)
    result = get_set_verification_for_card("5", "8", card)
    assert result.number_matches is False
    assert result.total_matches is False
    assert result.verified is False


def test_verification_double_ocr_confusion_ultra_ball():
    """Real failure: Ultra Ball, OCR '737/132', expected 131/132.

    Both 1s read as 7s (common Tesseract 1↔7 confusion on metallic).
    Should verify because two known confusion pairs = score 1.0 (≤ threshold).
    """
    card = _stub_card(number="131", set_printed_total=132)
    result = get_set_verification_for_card("737", "132", card)
    assert result.number_matches is True
    assert result.total_matches is True
    assert result.verified is True


# ---------- verify_and_rerank_by_set ----------


def _make_sr(card_id: str, combined_distance: float) -> StrategyResult:
    return StrategyResult(
        card_id=card_id,
        combined_distance=combined_distance,
        main_distance=int(combined_distance),
        query_hashes={},
    )


def test_rerank_no_set_number_returns_unchanged():
    """When OCR finds no set number, no reranking should happen."""
    scored = [_make_sr("card-a", 2.0), _make_sr("card-b", 3.0)]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Pikachu", "set_number": None, "hp": "60"}

    result_scored, verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is False
    assert result_scored[0].card_id == "card-a"
    assert verifications["card-a"] is None


def test_rerank_top_match_verified_no_rerank():
    """When the top match's set number is verified, no reranking should happen."""
    scored = [_make_sr("card-a", 2.0), _make_sr("card-b", 3.0)]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Pikachu", "set_number": "25/102", "hp": "60"}

    # Mock DB to return card-a with number=25, total=102 (matches)
    # and card-b with number=30, total=102 (doesn't match)
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-a", "number": "25", "set_printed_total": 102},
        {"id": "card-b", "number": "30", "set_printed_total": 102},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is False
    assert result_scored[0].card_id == "card-a"
    assert verifications["card-a"].verified is True


def test_rerank_promotes_verified_alternative():
    """When top match is not verified but a close alternative is, rerank."""
    scored = [
        _make_sr("card-wrong", 2.0),
        _make_sr("card-right", 3.0),  # within SET_RERANK_MAX_DISTANCE_GAP
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Pikachu", "set_number": "25/102", "hp": "60"}

    # card-wrong: number 50 (mismatch), total 200 (mismatch) -> verified=False
    # card-right: number 25, total 102 -> verified=True
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-wrong", "number": "50", "set_printed_total": 200},
        {"id": "card-right", "number": "25", "set_printed_total": 102},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is True
    assert result_scored[0].card_id == "card-right"
    assert result_scored[1].card_id == "card-wrong"


def test_rerank_does_not_promote_zero_confidence_exact_candidate():
    """Exact-looking OCR must not turn a visually unrelated card into the winner."""
    scored = [_make_sr("visual-top", 18.0), _make_sr("ocr-garbage", 22.0)]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "", "set_number": "25/102", "hp": None}
    rows = [
        {"id": "visual-top", "number": "26", "set_printed_total": 102},
        {"id": "ocr-garbage", "number": "25", "set_printed_total": 102},
    ]
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = rows

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is False
    assert result_scored[0].card_id == "visual-top"


def test_rerank_total_only_match_does_not_promote():
    """A total-only match (without number match) should NOT promote.

    Many sets share the same printed total (e.g. 162 for both BREAKthrough
    and Temporal Forces), so a total-only match is too weak to override
    the phash ranking.
    """
    scored = [
        _make_sr("card-wrong", 2.0),
        _make_sr("card-total-only", 3.0),  # within distance gap
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Pikachu", "set_number": "25/162", "hp": "60"}

    # card-wrong: number 50 (mismatch), total 200 (mismatch) -> verified=False
    # card-total-only: number 99 (mismatch), total 162 (matches!) -> verified=True
    #   but number_matches=False — should NOT be promoted
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-wrong", "number": "50", "set_printed_total": 200},
        {"id": "card-total-only", "number": "99", "set_printed_total": 162},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is False
    assert result_scored[0].card_id == "card-wrong"
    # The alternative IS verified (total matches) but should not be promoted
    assert verifications["card-total-only"].verified is True
    assert verifications["card-total-only"].number_matches is False


def test_rerank_does_not_promote_distant_alternative():
    """An alternative beyond the strong gap should NOT be promoted even with full match."""
    scored = [
        _make_sr("card-wrong", 2.0),
        _make_sr("card-right", 2.0 + SET_RERANK_MAX_DISTANCE_GAP_STRONG + 1.0),
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Pikachu", "set_number": "25/102", "hp": "60"}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-wrong", "number": "50", "set_printed_total": 200},
        {"id": "card-right", "number": "25", "set_printed_total": 102},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is False
    assert result_scored[0].card_id == "card-wrong"


def test_rerank_strong_evidence_promotes_beyond_default_gap():
    """When both number AND total match, allow promotion beyond the default 4.0 gap."""
    gap = SET_RERANK_MAX_DISTANCE_GAP + 2.0  # e.g. 6.0 — beyond default, within strong
    scored = [
        _make_sr("card-wrong", 2.0),
        _make_sr("card-right", 2.0 + gap),
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Crispin", "set_number": "95/131", "hp": None}

    # card-wrong: number 133 (mismatch), total 162 (mismatch) -> verified=False
    # card-right: number 95, total 131 -> both match (strong evidence)
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-wrong", "number": "133", "set_printed_total": 162},
        {"id": "card-right", "number": "95", "set_printed_total": 131},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is True
    assert result_scored[0].card_id == "card-right"


def test_rerank_number_only_match_does_not_promote_beyond_default_gap():
    """Number-only match (no total) should NOT promote beyond the default 4.0 gap."""
    gap = SET_RERANK_MAX_DISTANCE_GAP + 2.0  # e.g. 6.0 — beyond default
    scored = [
        _make_sr("card-wrong", 2.0),
        _make_sr("card-num-only", 2.0 + gap),
    ]
    img = Image.new("RGB", (100, 100))
    # OCR reads only number, no total (no "/" in set number)
    text_info = {"name": "Pikachu", "set_number": "25", "hp": "60"}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-wrong", "number": "50", "set_printed_total": 200},
        {"id": "card-num-only", "number": "25", "set_printed_total": 102},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is False
    assert result_scored[0].card_id == "card-wrong"


def test_rerank_promotes_alternative_with_single_digit_ocr_error():
    """OCR reads '919/132' for card 119/132 (Mega Evolution).

    Top phash match is Ascended Heroes (192/217) — wrong set.
    Close alternative is Mega Evolution (119/132) — correct set.
    '919' differs from '119' by 1 digit -> number_matches=True.
    '919' differs from '192' by 3 digits -> number_matches=False.
    Reranking should promote the Mega Evolution card.
    """
    scored = [
        _make_sr("card-asc", 2.0),
        _make_sr("card-meg", 3.5),
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Lillie's Determination", "set_number": "919/132", "hp": None}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-asc", "number": "192", "set_printed_total": 217},
        {"id": "card-meg", "number": "119", "set_printed_total": 132},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is True
    assert result_scored[0].card_id == "card-meg"
    assert result_scored[1].card_id == "card-asc"
    assert verifications["card-meg"].number_matches is True
    assert verifications["card-meg"].total_matches is True
    assert verifications["card-asc"].number_matches is False


def test_rerank_promotes_over_partially_verified_top():
    """Professor's Research: top match (promo set) has number match but no
    set_printed_total. Alternative (sv1) has both number AND total match.
    Alternative should be promoted despite top being partially verified.
    """
    scored = [
        _make_sr("card-promo", 12.0),
        _make_sr("card-sv1", 14.0),
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Professor's Research", "set_number": "790/198", "hp": None}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-promo", "number": "190", "set_printed_total": None},
        {"id": "card-sv1", "number": "190", "set_printed_total": 198},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is True
    assert result_scored[0].card_id == "card-sv1"
    assert result_scored[1].card_id == "card-promo"
    assert verifications["card-sv1"].number_matches is True
    assert verifications["card-sv1"].total_matches is True
    assert verifications["card-promo"].number_matches is True
    assert verifications["card-promo"].total_matches is None


def test_rerank_definitive_gap_promotes_when_top_has_no_total():
    """Mimikyu: top match (ttbb23, no set_printed_total) has number match only.
    Alternative (sv2, set_printed_total=193) matches both number AND total.
    Should promote even when gap exceeds SET_RERANK_MAX_DISTANCE_GAP_STRONG
    because the top match's total is untestable (promo/reprint set signal).
    """
    gap = SET_RERANK_MAX_DISTANCE_GAP_STRONG + 3.0
    scored = [
        _make_sr("ttbb23-97", 5.0),
        _make_sr("sv2-97", 5.0 + gap),
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Mimikyu", "set_number": "097/193", "hp": "70"}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "ttbb23-97", "number": "97", "set_printed_total": None},
        {"id": "sv2-97", "number": "97", "set_printed_total": 193},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is True
    assert result_scored[0].card_id == "sv2-97"
    assert result_scored[1].card_id == "ttbb23-97"


def test_rerank_definitive_gap_does_not_exceed_max():
    """Even with untestable top total, gap beyond SET_RERANK_MAX_DISTANCE_GAP_DEFINITIVE
    should NOT promote."""
    gap = SET_RERANK_MAX_DISTANCE_GAP_DEFINITIVE + 1.0
    scored = [
        _make_sr("ttbb23-97", 5.0),
        _make_sr("sv2-97", 5.0 + gap),
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Mimikyu", "set_number": "097/193", "hp": "70"}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "ttbb23-97", "number": "97", "set_printed_total": None},
        {"id": "sv2-97", "number": "97", "set_printed_total": 193},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is False
    assert result_scored[0].card_id == "ttbb23-97"


def test_rerank_implausible_read_does_not_promote_grotle_over_oinkologne():
    """Oinkologne #184/197 scan: OCR garbage '7104/1' fuzzy-matches Grotle #164
    (drop phantom leading '7' → '104', then 0↔6 confusion → '164'), which would
    otherwise promote a 4.9% Grotle over the correct Oinkologne.

    The total '1' is structurally impossible (shorter than the 4-digit number),
    so the read must not drive reranking. Verifications still render for the
    mismatch banner.
    """
    scored = [
        _make_sr("oinkologne-pf-72", 18.0),  # better phash, unverified
        _make_sr("grotle-tef-164", 21.0),  # garbage match that fuzzy-hits "164"
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Oinkologne", "set_number": "7104/1", "hp": "130"}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "oinkologne-pf-72", "number": "72", "set_printed_total": 72},
        {"id": "grotle-tef-164", "number": "164", "set_printed_total": 162},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is False
    assert result_scored[0].card_id == "oinkologne-pf-72"
    # Per-card verification still computed so the UI mismatch banner renders.
    assert verifications["grotle-tef-164"] is not None


def test_rerank_distance_floor_blocks_garbage_phash_promotion():
    """Even with a plausible, exactly-matching set number, an alternative whose
    own combined distance is past SET_RERANK_MAX_PROMOTED_DISTANCE must not be
    promoted — phash has failed for everyone, so there is no genuine tie.
    """
    scored = [
        _make_sr("card-top", 17.0),  # unverified garbage at top
        _make_sr("card-far", 18.0),  # exact set match but distance > floor
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Grotle", "set_number": "164/162", "hp": None}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-top", "number": "50", "set_printed_total": 200},
        {"id": "card-far", "number": "164", "set_printed_total": 162},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is False
    assert result_scored[0].card_id == "card-top"


def test_rerank_distance_floor_boundary_still_promotes():
    """An alternative at exactly SET_RERANK_MAX_PROMOTED_DISTANCE is still a
    credible match and must remain promotable (guards against over-tightening).
    """
    scored = [
        _make_sr("card-top", SET_RERANK_MAX_PROMOTED_DISTANCE - 1.0),  # unverified
        _make_sr("card-right", SET_RERANK_MAX_PROMOTED_DISTANCE),  # exact match at the floor
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Grotle", "set_number": "164/162", "hp": None}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-top", "number": "50", "set_printed_total": 200},
        {"id": "card-right", "number": "164", "set_printed_total": 162},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is True
    assert result_scored[0].card_id == "card-right"


# ---------- ocr_verify_and_rerank: DB search gap ----------


def _make_sr_with_hashes(card_id: str, combined_distance: float) -> StrategyResult:
    return StrategyResult(
        card_id=card_id,
        combined_distance=combined_distance,
        main_distance=int(combined_distance),
        query_hashes={"phash": 0},
    )


def test_ocr_rerank_promotes_db_match_beyond_default_gap():
    """Gift Energy bug: OCR reads 'Gift Energy', no phash candidate matches,
    DB search finds the correct card but it's beyond the old 4.0 gap.
    With the strong gap (8.0), it should be promoted.
    """
    scored = [
        _make_sr_with_hashes("scyther-17", 11.0),
        _make_sr_with_hashes("pupitar-38", 12.0),
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Gift Energy", "set_number": "171/196", "hp": None}

    mock_conn = MagicMock()
    name_rows = [
        {"id": "scyther-17", "name": "Scyther"},
        {"id": "pupitar-38", "name": "Pupitar"},
    ]
    search_rows = [
        {"id": "swsh11-171", "phash": "00" * 8},
    ]
    all_name_rows = [
        {"id": "scyther-17", "name": "Scyther"},
        {"id": "pupitar-38", "name": "Pupitar"},
        {"id": "swsh11-171", "name": "Gift Energy"},
    ]
    nm_number_rows = [
        {"id": "swsh11-171", "name": "Gift Energy", "number": "171", "set_printed_total": 196},
    ]
    mock_conn.execute.return_value.fetchall.side_effect = [
        name_rows,
        search_rows,
        nm_number_rows,
        all_name_rows,
    ]

    # _hamming returns distance within the strong gap (8.0) of the top match (11.0)
    with (
        patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn),
        patch("app.services.identification.ocr_reranking._hamming", return_value=17),
    ):
        result = ocr_verify_and_rerank(
            img,
            scored,
            card_hashes={},
            text_info=text_info,
            top_confidence=45.0,
        )

    assert result is not None
    reranked, set_matched = result
    assert reranked[0].card_id == "swsh11-171"
    assert set_matched is True


def test_ocr_rerank_does_not_promote_db_match_beyond_strong_gap():
    """DB search match beyond SET_RERANK_MAX_DISTANCE_GAP_STRONG should not be promoted
    when confidence is moderate (not low)."""
    scored = [
        _make_sr_with_hashes("card-a", 5.0),
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Gift Energy", "set_number": "171/196", "hp": None}

    mock_conn = MagicMock()
    name_rows = [{"id": "card-a", "name": "Scyther"}]
    search_rows = [
        {"id": "swsh11-171", "phash": "00" * 8},
    ]
    all_name_rows = [
        {"id": "card-a", "name": "Scyther"},
        {"id": "swsh11-171", "name": "Gift Energy"},
    ]
    nm_number_rows = [
        {"id": "swsh11-171", "name": "Gift Energy", "number": "999", "set_printed_total": 999},
    ]
    mock_conn.execute.return_value.fetchall.side_effect = [
        name_rows,
        search_rows,
        nm_number_rows,
        all_name_rows,
    ]

    # _hamming returns distance beyond the strong gap: 5.0 + 8.0 + 2 = 15
    with (
        patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn),
        patch("app.services.identification.ocr_reranking._hamming", return_value=15),
    ):
        result = ocr_verify_and_rerank(
            img,
            scored,
            card_hashes={},
            text_info=text_info,
            top_confidence=45.0,
        )

    assert result is None


def test_ocr_rerank_total_corroborated_top_blocks_contradicted_challenger():
    """Charmeleon PGO 009/078 bug: OCR grabbed "Charmander" from the
    evolves-from line and misread the number as "109". PAF Charmander #109
    (total 091) must not displace the incumbent whose printed total the OCR
    total "078" corroborates exactly."""
    scored = [_make_sr_with_hashes("pgo-9", 8.8)]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Charmander", "set_number": "109/078", "hp": None}

    mock_conn = MagicMock()
    name_rows = [{"id": "pgo-9", "name": "Charmeleon"}]
    search_rows = [{"id": "sv4pt5-109", "phash": "00" * 8}]
    nm_number_rows = [
        {"id": "sv4pt5-109", "name": "Charmander", "number": "109", "set_printed_total": 91},
        {"id": "pgo-9", "name": "Charmeleon", "number": "9", "set_printed_total": 78},
    ]
    all_name_rows = [
        {"id": "pgo-9", "name": "Charmeleon"},
        {"id": "sv4pt5-109", "name": "Charmander"},
    ]
    mock_conn.execute.return_value.fetchall.side_effect = [
        name_rows,
        search_rows,
        nm_number_rows,
        all_name_rows,
    ]

    # Shiny Charmander sits close enough (dist 11) that both the exact-number
    # promotion (allowance 64) and the name-only gap (top + 8) would fire
    # without the corroborated-total guard.
    with (
        patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn),
        patch("app.services.identification.ocr_reranking._hamming", return_value=11),
    ):
        result = ocr_verify_and_rerank(
            img,
            scored,
            card_hashes={},
            text_info=text_info,
            top_confidence=45.0,
        )

    assert result is None


# ---------- Trainer card fuzzy-match false positive regression tests ----------
# These test the bug where Trainer cards with nearby collector numbers
# (e.g. 169≈167, 170≈171) were fuzzy-verified as correct matches,
# preventing the actual correct card from being promoted.


def test_rerank_fuzzy_verified_top_displaced_by_exact_alt():
    """Judge → Training Court bug: top fuzzy-matches (169≈167, 192≈182)
    but a lower-distance alternative has an exact match (167/182).

    After OCR name-reranking, Training Court sits at position 0 with
    higher distance.  Judge (Destined Rivals) sits behind it with lower
    distance and exact set match.  Set verification must promote Judge.
    """
    scored = [
        _make_sr("training-court-169", 10.0),  # wrong card at top (OCR put it here)
        _make_sr("judge-dr-167", 5.0),  # correct card, lower distance
        _make_sr("judge-po-76", 6.0),  # wrong printing
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Judge", "set_number": "167/182", "hp": None}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "training-court-169", "number": "169", "set_printed_total": 192},
        {"id": "judge-dr-167", "number": "167", "set_printed_total": 182},
        {"id": "judge-po-76", "number": "76", "set_printed_total": 91},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is True
    assert result_scored[0].card_id == "judge-dr-167"
    assert verifications["judge-dr-167"].number_matches is True
    assert verifications["judge-dr-167"].total_matches is True


def test_rerank_vengeful_punch_not_flannery():
    """Vengeful Punch → Flannery bug: Flannery #191 fuzzy-matches OCR 197
    (7↔1 is an OCR confusion pair).  Vengeful Punch #197 has exact match
    and lower distance — must be promoted.
    """
    scored = [
        _make_sr("flannery-191", 12.0),  # wrong card at top
        _make_sr("vengeful-punch-197", 8.0),  # correct card, lower distance
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Vengeful Punch", "set_number": "197/197", "hp": None}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "flannery-191", "number": "191", "set_printed_total": 198},
        {"id": "vengeful-punch-197", "number": "197", "set_printed_total": 197},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is True
    assert result_scored[0].card_id == "vengeful-punch-197"


def test_rerank_artazon_not_turffield():
    """Artazon → Turffield Stadium bug: Turffield #170/192 fuzzy-matches
    OCR 171/193.  Artazon #171/193 has exact match and lower distance.
    """
    scored = [
        _make_sr("turffield-170", 11.0),  # wrong card at top
        _make_sr("artazon-171", 9.0),  # correct card, lower distance
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Artazon", "set_number": "171/193", "hp": None}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "turffield-170", "number": "170", "set_printed_total": 192},
        {"id": "artazon-171", "number": "171", "set_printed_total": 193},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is True
    assert result_scored[0].card_id == "artazon-171"


def test_rerank_mystery_garden_not_defiance_vest():
    """Mystery Garden → Defiance Vest bug: Defiance Vest #162/182
    fuzzy-matches OCR 122/132.  Mystery Garden #122/132 has exact match.
    """
    scored = [
        _make_sr("defiance-vest-162", 11.0),  # wrong card at top
        _make_sr("mystery-garden-122", 9.5),  # correct card, lower distance
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Mystery Garden", "set_number": "122/132", "hp": None}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "defiance-vest-162", "number": "162", "set_printed_total": 182},
        {"id": "mystery-garden-122", "number": "122", "set_printed_total": 132},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is True
    assert result_scored[0].card_id == "mystery-garden-122"


def test_rerank_exact_match_preferred_over_fuzzy_in_loop():
    """In the main reranking loop, when both a fuzzy and exact alternative
    exist within the gap, the exact match should be preferred even if
    the fuzzy match has lower distance.
    """
    scored = [
        _make_sr("card-top", 2.0),  # top, unverified
        _make_sr("card-fuzzy", 3.0),  # fuzzy match (closer)
        _make_sr("card-exact", 4.0),  # exact match (further but still in gap)
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Test", "set_number": "167/182", "hp": None}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-top", "number": "50", "set_printed_total": 200},
        {"id": "card-fuzzy", "number": "169", "set_printed_total": 192},
        {"id": "card-exact", "number": "167", "set_printed_total": 182},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is True
    assert result_scored[0].card_id == "card-exact"


def test_rerank_fuzzy_top_not_displaced_when_no_exact_alt():
    """When the top fuzzy-matches but no alternative has an exact match,
    the top should stay (preserve existing behavior).
    """
    scored = [
        _make_sr("card-fuzzy-top", 10.0),
        _make_sr("card-no-match", 5.0),
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Pikachu", "set_number": "167/182", "hp": None}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-fuzzy-top", "number": "169", "set_printed_total": 192},
        {"id": "card-no-match", "number": "50", "set_printed_total": 200},
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result_scored, _verifications, was_reranked = verify_and_rerank_by_set(img, scored, text_info)

    assert was_reranked is False
    assert result_scored[0].card_id == "card-fuzzy-top"


# ---------- generic-only OCR name guard (Numel -> Basic Darkness Energy) ----------


def test_ocr_rerank_rejects_generic_only_name():
    """The "BASIC" stage pill on a Pokémon gets OCR'd as the card name. A name made
    only of generic stage/supertype words must not anchor a DB name-search, so
    ocr_verify_and_rerank returns None without ever touching the database.
    """
    scored = [
        _make_sr_with_hashes("numel-asc-27", 8.0),
        _make_sr_with_hashes("basic-darkness-energy-sve-7", 30.0),
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Basic", "set_number": "027/217", "hp": None}

    mock_conn = MagicMock()
    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_verify_and_rerank(
            img,
            scored,
            card_hashes={},
            text_info=text_info,
            top_confidence=50.0,
        )

    assert result is None
    mock_conn.execute.assert_not_called()


def test_ocr_rerank_rejects_generic_only_multiword_name():
    """'Basic Energy' (two generic words, no type word) also carries no identity."""
    scored = [_make_sr_with_hashes("numel-asc-27", 8.0)]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Basic Energy", "set_number": "027/217", "hp": None}

    mock_conn = MagicMock()
    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_verify_and_rerank(
            img,
            scored,
            card_hashes={},
            text_info=text_info,
            top_confidence=50.0,
        )

    assert result is None
    mock_conn.execute.assert_not_called()


def test_ocr_rerank_allows_real_energy_name_past_guard():
    """A real energy name keeps its discriminating type word (Darkness), so the
    generic-only guard does NOT block it — the correct card is still promoted.
    """
    scored = [
        _make_sr_with_hashes("scyther-17", 11.0),
        _make_sr_with_hashes("pupitar-38", 12.0),
    ]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Basic Darkness Energy", "set_number": "7/198", "hp": None}

    mock_conn = MagicMock()
    name_rows = [
        {"id": "scyther-17", "name": "Scyther"},
        {"id": "pupitar-38", "name": "Pupitar"},
    ]
    search_rows = [
        {"id": "sve-7", "phash": "00" * 8},
    ]
    all_name_rows = [
        {"id": "scyther-17", "name": "Scyther"},
        {"id": "pupitar-38", "name": "Pupitar"},
        {"id": "sve-7", "name": "Basic Darkness Energy"},
    ]
    nm_number_rows = [
        {"id": "sve-7", "name": "Basic Darkness Energy", "number": "7", "set_printed_total": 198},
    ]
    mock_conn.execute.return_value.fetchall.side_effect = [
        name_rows,
        search_rows,
        nm_number_rows,
        all_name_rows,
    ]

    with (
        patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn),
        patch("app.services.identification.ocr_reranking._hamming", return_value=17),
    ):
        result = ocr_verify_and_rerank(
            img,
            scored,
            card_hashes={},
            text_info=text_info,
            top_confidence=45.0,
        )

    assert result is not None
    reranked, set_matched = result
    assert reranked[0].card_id == "sve-7"
    assert set_matched is True


# ---------- ocr_only_identification method tagging ----------


_ME4_ROWS = [
    {
        "id": "me4-97",
        "name": "Watchog",
        "number": "97",
        "set_id": "me4",
        "set_name": "Chaos Rising",
        "set_printed_total": 86,
        "language": "en",
    },
    {
        "id": "me4-9",
        "name": "Ninetales",
        "number": "9",
        "set_id": "me4",
        "set_name": "Chaos Rising",
        "set_printed_total": 86,
        "language": "en",
    },
]


def test_ocr_only_number_fallback_tagged_ocr_only_number():
    """A match found from set-number digits alone is tagged ocr_only_number.

    Regression for the Ninetales 009/086 scan OCR'd as "0097/086": the blind
    number fallback exact-matched Watchog #97 and overrode a set-verified
    phash top match. The tag lets the identifier suppress that override.
    """
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "", "set_number": "0097/086"}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = _ME4_ROWS

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_only_identification(img, text_info=text_info)

    assert result.top_match.card.id == "me4-97"
    assert result.top_match.method == "ocr_only_number"


def test_ocr_only_name_prefers_visual_same_name_printing():
    """Name OCR identifies the character; phash identifies the printing.

    Regression for a Vivid Voltage Beldum #116 scan where the arbitrary first
    Beldum DB row (Black Star Promo #22) displaced the correct visual candidate.
    """
    img = Image.new("RGB", (100, 100))
    rows = [
        {
            "id": "np-22",
            "name": "Beldum",
            "number": "22",
            "set_id": "np",
            "set_name": "Nintendo Black Star Promos",
            "set_printed_total": None,
            "language": "en",
        },
        {
            "id": "swsh4-116",
            "name": "Beldum",
            "number": "116",
            "set_id": "swsh4",
            "set_name": "Vivid Voltage",
            "set_printed_total": 185,
            "language": "en",
        },
    ]
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = rows

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_only_identification(
            img,
            text_info={"name": "Beldum", "set_number": ""},
            visual_candidate_ids={"swsh4-116"},
        )

    assert result.top_match.card.id == "swsh4-116"
    assert result.top_match.method == "ocr_only"


def test_ocr_only_rejoins_short_leading_name_fragment():
    """Regression: reverse-holo Pincurchin's name OCR split as ``Pi ncure``.

    Rejoining only pairs where both pieces were short missed this common split,
    leaving the unsafe number-only fallback to read 077/202 as Potion 177/202.
    """
    img = Image.new("RGB", (100, 100))
    row = {
        "id": "swsh1-77",
        "name": "Pincurchin",
        "number": "77",
        "set_id": "swsh1",
        "set_name": "Sword & Shield",
        "set_printed_total": 202,
        "language": "en",
    }
    mock_conn = MagicMock()

    def search_rows(_sql, params):
        result = MagicMock()
        result.fetchall.return_value = [row] if "%Pincure%" in params else []
        return result

    mock_conn.execute.side_effect = search_rows

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_only_identification(
            img,
            text_info={"name": "Basic Pi ncure ne", "set_number": "177/202"},
        )

    assert result.top_match.card.id == "swsh1-77"
    assert result.top_match.method == "ocr_only"
    assert any("%Pincure%" in call.args[1] for call in mock_conn.execute.call_args_list)


def test_ocr_only_name_survives_garbled_reverse_holo_total():
    """A clean name prefix outranks a structurally bad set-number crop."""
    img = Image.new("RGB", (100, 100))
    row = {
        "id": "swsh1-77",
        "name": "Pincurchin",
        "number": "77",
        "set_id": "swsh1",
        "set_name": "Sword & Shield",
        "set_printed_total": 202,
        "language": "en",
    }
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [row]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_only_identification(
            img,
            text_info={"name": "Pincurchina 7 a", "set_number": "0/0220"},
        )

    assert result.top_match.card.id == "swsh1-77"
    assert result.top_match.method == "ocr_only"


# Two sets that share the same printed total (/159), each with a card #104 —
# the Tangela 004/159 Crown Zenith scan OCR'd as "104/159" hit exactly this.
_SHARED_TOTAL_ROWS = [
    {
        "id": "jtg-104",
        "name": "N's Klang",
        "number": "104",
        "set_id": "jtg",
        "set_name": "Journey Together",
        "set_printed_total": 159,
        "language": "en",
    },
    {
        "id": "crz-104",
        "name": "Zacian",
        "number": "104",
        "set_id": "crz",
        "set_name": "Crown Zenith",
        "set_printed_total": 159,
        "language": "en",
    },
]


def test_ocr_only_number_ambiguous_sets_low_confidence():
    """When several sets share the printed total and the card number, a blind
    number-only pick is a guess and must not carry normal confidence.
    """
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "", "set_number": "104/159"}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = _SHARED_TOTAL_ROWS

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_only_identification(img, text_info=text_info)

    assert result.top_match.method == "ocr_only_number"
    assert result.top_match.confidence <= 30.0
    assert result.needs_review is True


def test_ocr_only_number_ambiguous_sets_prefers_visual_candidate():
    """Among equally-matching cards from different sets, the one the phash
    stage already surfaced wins — the digits corroborate it.
    """
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "", "set_number": "104/159"}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = _SHARED_TOTAL_ROWS

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_only_identification(img, text_info=text_info, visual_candidate_ids={"crz-104"})

    assert result.top_match.card.id == "crz-104"
    assert result.top_match.method == "ocr_only_number"
    assert result.top_match.confidence == 45.0


def test_ocr_only_number_visual_padded_match_beats_uncorroborated_exact():
    """Regression: Tangela 004/159 Crown Zenith OCR'd as "104/159". The exact
    digit match (N's Klang #104, Journey Together — also /159) has no visual
    support, while Tangela #4 padded-matches ("104" = misread leading zero)
    AND was surfaced by phash. Corroboration wins over digit exactness.
    """
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "", "set_number": "104/159"}
    tangela = {
        "id": "crz-4",
        "name": "Tangela",
        "number": "4",
        "set_id": "crz",
        "set_name": "Crown Zenith",
        "set_printed_total": 159,
        "language": "en",
    }

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [_SHARED_TOTAL_ROWS[0], tangela]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_only_identification(img, text_info=text_info, visual_candidate_ids={"crz-4"})

    assert result.top_match.card.id == "crz-4"
    assert result.top_match.method == "ocr_only_number"
    assert result.needs_review is True


def test_ocr_only_number_single_set_keeps_normal_confidence():
    """No cross-set ambiguity: the exact-number match keeps its usual 45%."""
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "", "set_number": "104/159"}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        dict(_SHARED_TOTAL_ROWS[0], id="jtg-104b"),
        _SHARED_TOTAL_ROWS[0],
    ]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_only_identification(img, text_info=text_info)

    assert result.top_match.method == "ocr_only_number"
    assert result.top_match.confidence == 45.0


def test_ocr_only_name_match_keeps_ocr_only_method():
    """A match anchored by the OCR'd name keeps the plain ocr_only tag."""
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Ninetales", "set_number": ""}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [_ME4_ROWS[1]]

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_only_identification(img, text_info=text_info)

    assert result.top_match.card.id == "me4-9"
    assert result.top_match.method == "ocr_only"


def test_ocr_only_rejects_generic_pokemon_stage_label():
    """Regression: an Oddish scan whose name crop read only "Basic Pokemon"
    must not run a broad `%Pokemon%` name query and pick Pokemon Breeder.
    """
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Basic Pokémon", "set_number": ""}

    mock_conn = MagicMock()
    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_only_identification(img, text_info=text_info)

    assert result.top_match.card.id == "unknown"
    assert result.top_match.method == "none"
    mock_conn.assert_not_called()


def test_ocr_only_rejects_unaccented_generic_pokemon_label():
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Pokemon", "set_number": ""}

    mock_conn = MagicMock()
    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        result = ocr_only_identification(img, text_info=text_info)

    assert result.top_match.card.id == "unknown"
    mock_conn.assert_not_called()


# ---------- ocr_number_padded_match ----------


def test_padded_match_phantom_digit_in_padding():
    assert ocr_number_padded_match("094", "4", 159) is True


def test_padded_match_rejects_wrong_significant_digits():
    assert ocr_number_padded_match("105", "4", 159) is False


def test_padded_match_rejects_two_padding_misreads():
    assert ocr_number_padded_match("554", "4", 159) is False


def test_padded_match_rejects_wrong_width():
    # OCR must be exactly as wide as the printed total
    assert ocr_number_padded_match("04", "4", 159) is False
    assert ocr_number_padded_match("1044", "4", 159) is False


def test_padded_match_rejects_number_wider_than_total():
    # Gem Pack style: card "0210" in a /14 set never enters the padded path
    assert ocr_number_padded_match("0210", "210", 14) is False


def test_padded_match_requires_total():
    assert ocr_number_padded_match("104", "4", None) is False


def test_padded_match_width_from_padded_ocr_total():
    """Pokémon GO prints "009/078" but the DB stores total 78 — the OCR total
    "078" carries the true printed width, so "109" (misread pad zero) matches #9."""
    assert ocr_number_padded_match("109", "9", 78, ocr_total="078") is True
    # Without the corroborating total the DB width (2) rejects the 3-digit read.
    assert ocr_number_padded_match("109", "9", 78) is False
    # A total read that denotes a different value must not widen the window.
    assert ocr_number_padded_match("109", "9", 78, ocr_total="091") is False


def test_set_verification_padded_total_charmeleon():
    """Charmeleon PGO 009/078 OCR'd as "109/078": number must count as a match
    so set reranking can recover from an OCR-name promotion of PAF #109."""
    card = Card(id="pgo-9", name="Charmeleon", number="9", set_id="pgo", set_name="Pokémon GO", set_printed_total=78)
    v = get_set_verification_for_card("109", "078", card)
    assert v.number_matches is True
    assert v.total_matches is True
    assert v.verified is True


def test_set_verification_padded_number_counts_as_match():
    """A misread padded leading zero still yields number_matches=True, so set
    reranking can promote the true card at the visual stage."""
    card = Card(id="crz-4", name="Tangela", number="4", set_id="crz", set_name="Crown Zenith", set_printed_total=159)
    v = get_set_verification_for_card("104", "159", card)
    assert v.number_matches is True
    assert v.total_matches is True
    assert v.verified is True


def test_rerank_promotes_padded_number_match_over_garbage_top():
    """Foil scan: phash top is an unrelated card, true card sits close behind.
    OCR "104/159" padded-matches the alternative's #4 and the total matches —
    strong evidence, promote."""
    scored = [_make_sr("garbage-top", 5.0), _make_sr("crz-4", 6.0)]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "", "set_number": "104/159", "hp": None}

    reranked, verifications, was_reranked = verify_and_rerank_by_set(
        img,
        scored,
        text_info,
        card_numbers={"garbage-top": "357", "crz-4": "4"},
        card_printed_totals={"garbage-top": 281, "crz-4": 159},
    )

    assert was_reranked is True
    assert reranked[0].card_id == "crz-4"
    assert verifications["crz-4"].verified is True


# ---------- verify_and_rerank_by_set: in-memory dict path ----------


def test_rerank_dict_path_skips_db_and_matches_db_path():
    """With card_numbers/card_printed_totals provided, no connection is opened
    and the result is identical to the DB path."""
    scored = [_make_sr("card-wrong", 2.0), _make_sr("card-right", 3.0)]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Pikachu", "set_number": "25/102", "hp": "60"}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-wrong", "number": "50", "set_printed_total": 200},
        {"id": "card-right", "number": "25", "set_printed_total": 102},
    ]
    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        db_scored, db_verifications, db_reranked = verify_and_rerank_by_set(img, scored, text_info)

    with patch(
        "app.services.identification.ocr_reranking.get_connection",
        side_effect=AssertionError("dict path must not open a connection"),
    ):
        mem_scored, mem_verifications, mem_reranked = verify_and_rerank_by_set(
            img,
            scored,
            text_info,
            card_numbers={"card-wrong": "50", "card-right": "25"},
            card_printed_totals={"card-wrong": 200, "card-right": 102},
        )

    assert mem_reranked is db_reranked is True
    assert [s.card_id for s in mem_scored] == [s.card_id for s in db_scored]
    for cid in ("card-wrong", "card-right"):
        db_v, mem_v = db_verifications[cid], mem_verifications[cid]
        assert (db_v is None) == (mem_v is None)
        if db_v is not None:
            assert mem_v.verified == db_v.verified
            assert mem_v.number_matches == db_v.number_matches
            assert mem_v.total_matches == db_v.total_matches


def test_rerank_dict_path_null_total_slash_number_split():
    """The db_total-None + '/'-in-number split must behave identically on the
    dict path (catch-all sets store '25/102' in number with NULL total)."""
    scored = [_make_sr("card-a", 2.0)]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Pikachu", "set_number": "25/102", "hp": "60"}

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-a", "number": "25/102", "set_printed_total": None},
    ]
    with patch("app.services.identification.ocr_reranking.get_connection", return_value=mock_conn):
        _, db_verifications, _ = verify_and_rerank_by_set(img, scored, text_info)

    _, mem_verifications, _ = verify_and_rerank_by_set(
        img,
        scored,
        text_info,
        card_numbers={"card-a": "25/102"},
        card_printed_totals={"card-a": None},
    )

    db_v, mem_v = db_verifications["card-a"], mem_verifications["card-a"]
    assert db_v is not None and mem_v is not None
    assert mem_v.verified == db_v.verified is True
    assert mem_v.number_matches == db_v.number_matches
    assert mem_v.total_matches == db_v.total_matches


def test_rerank_dict_path_missing_id_yields_none_verification():
    """An id absent from the dicts behaves like a missing DB row."""
    scored = [_make_sr("card-known", 2.0), _make_sr("card-unknown", 3.0)]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Pikachu", "set_number": "25/102", "hp": "60"}

    _, verifications, _ = verify_and_rerank_by_set(
        img,
        scored,
        text_info,
        card_numbers={"card-known": "25"},
        card_printed_totals={"card-known": 102},
    )

    assert verifications["card-known"] is not None
    assert verifications["card-unknown"] is None


def test_ocr_verify_dict_names_skip_connection_on_early_return():
    """With card_names_raw provided and a top-match name hit, ocr_verify_and_rerank
    must resolve without ever opening a DB connection."""
    scored = [_make_sr("card-a", 2.0), _make_sr("card-b", 3.0)]
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "Pikachu", "set_number": None, "hp": "60"}

    with patch(
        "app.services.identification.ocr_reranking.get_connection",
        side_effect=AssertionError("must not open a connection"),
    ):
        result = ocr_verify_and_rerank(
            img,
            scored,
            card_hashes={},
            text_info=text_info,
            card_names_raw={"card-a": "Pikachu", "card-b": "Bulbasaur"},
        )

    # Top match already carries the OCR name -> early return None, no DB.
    assert result is None


# ---------- set_number_lookup ----------


def _number_row(card_id: str, number: str, set_id: str, name: str = "Some Card") -> dict:
    return {
        "id": card_id,
        "name": name,
        "number": number,
        "set_id": set_id,
        "set_name": set_id.upper(),
        "set_printed_total": 165,
    }


class _NumberLookupConn:
    """Fake catalog: ``rows`` answer the number queries, ``count`` the uniqueness probe."""

    def __init__(self, rows: list[dict], count: int):
        self.rows = rows
        self.count = count

    def execute(self, sql: str, params):
        cur = MagicMock()
        if sql.lstrip().upper().startswith("SELECT COUNT"):
            cur.fetchone.return_value = (self.count,)
        else:
            cur.fetchall.return_value = self.rows
        return cur

    def close(self):
        pass


def test_bare_number_does_not_resolve_when_shared_across_sets():
    """OCR that reads only "6" off a collector line must not pick whichever set
    the catalog scan returns first — that outranked real visual matches at 65%."""
    conn = _NumberLookupConn([_number_row("sv3pt5-6", "6", "sv3pt5", "Charizard ex")], count=171)

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=conn):
        assert set_number_lookup("6", "en") is None


def test_bare_number_resolves_when_unique_catalog_wide():
    conn = _NumberLookupConn([_number_row("bwp-BW50", "BW50", "bwp", "Tropical Beach")], count=1)

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=conn):
        result = set_number_lookup("BW50", "en")

    assert result is not None
    assert result.top_match.card.id == "bwp-BW50"


def test_bare_number_resolves_within_an_anchored_set():
    """The CJK path anchors the lookup to a set, which makes the number decisive."""
    conn = _NumberLookupConn([_number_row("sv3pt5-6", "6", "sv3pt5", "Charizard ex")], count=171)

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=conn):
        result = set_number_lookup("6", "en", set_ids=["sv3pt5"])

    assert result is not None
    assert result.top_match.card.id == "sv3pt5-6"


class _ShapedCatalogConn(_NumberLookupConn):
    """Catalog whose numbers are all printed pairs ("0503/14"), like the Chinese
    Gem Pack sets — the COUNT of bare-numbered rows is zero."""

    def execute(self, sql: str, params):
        cur = MagicMock()
        upper = sql.lstrip().upper()
        if upper.startswith("SELECT COUNT"):
            cur.fetchone.return_value = (0,) if "NOT LIKE" in sql else (self.count,)
        else:
            cur.fetchall.return_value = self.rows
        return cur


def test_bare_read_declined_when_the_set_always_prints_a_total():
    """A bare "202" off a card printed 0503/14 is a partial capture, and its
    digits name a different card (0202/14) that then outranked the artwork."""
    conn = _ShapedCatalogConn([_number_row("ch-CBB2C-017", "0202/14", "CBB2C", "Vaporeon")], count=140)

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=conn):
        assert set_number_lookup("202", "ch", set_ids=["CBB2C"]) is None


def test_full_pair_still_resolves_in_a_pair_shaped_set():
    conn = _ShapedCatalogConn([_number_row("ch-CBB2C-060", "0503/14", "CBB2C", "Espeon")], count=140)

    with patch("app.services.identification.ocr_reranking.get_connection", return_value=conn):
        result = set_number_lookup("0503/14", "ch", set_ids=["CBB2C"])

    assert result is not None
    assert result.top_match.card.id == "ch-CBB2C-060"


# ---------- numeric-only reads vs alphanumeric promo numbers ----------

# The Celebrations Xerneas 012/025 scan. Four English sets carry a catalog
# printed_total of 25, so the denominator alone cannot separate Celebrations
# from the HGSS Black Star Promos — whose collector numbers are alphanumeric.
_TOTAL_25_ROWS = [
    {
        "id": "hsp-HGSS12",
        "name": "Cleffa",
        "number": "HGSS12",
        "set_id": "hsp",
        "set_name": "HGSS Black Star Promos",
        "set_printed_total": 25,
        "language": "en",
    },
    {
        "id": "mcd21-12",
        "name": "Chimchar",
        "number": "12",
        "set_id": "mcd21",
        "set_name": "McDonald's Collection 2021",
        "set_printed_total": 25,
        "language": "en",
    },
    {
        "id": "cel25-12",
        "name": "Xerneas",
        "number": "12",
        "set_id": "cel25",
        "set_name": "Celebrations",
        "set_printed_total": 25,
        "language": "en",
    },
]


def _total_only_conn(rows):
    """Connection whose name searches miss and whose printed-total query hits.

    A blanket MagicMock answers the name LIKE queries with the same rows and so
    never reaches the number-only path these tests are about.
    """
    conn = MagicMock()

    def execute(sql, params=None):
        cursor = MagicMock()
        cursor.fetchall.return_value = list(rows) if "set_printed_total" in sql else []
        return cursor

    conn.execute.side_effect = execute
    return conn


def test_ocr_only_number_ignores_promo_letters_for_a_numeric_read():
    """Regression: Celebrations Xerneas 012/025, whose leading zero OCR'd as a
    one, resolved to HGSS Black Star Promos Cleffa #HGSS12 at 25%.

    Fuzzy matching compares character by character, so "112" scores a single
    substitution against "S12" — the tail of "HGSS12". A scan that produced no
    letters cannot corroborate a number that has them, and the one-character
    name miss ("Kerneas") then separates Xerneas from McDonald's Chimchar.
    """
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "sasic Kerneas", "set_number": "112/025"}

    with patch(
        "app.services.identification.ocr_reranking.get_connection",
        return_value=_total_only_conn(_TOTAL_25_ROWS),
    ):
        result = ocr_only_identification(img, text_info=text_info)

    assert result.top_match.card.id == "cel25-12"
    assert result.top_match.method == "ocr_only_number"
    assert result.needs_review is True


def test_ocr_only_number_keeps_lettered_numbers_when_nothing_else_matches():
    """Trainer Gallery prints its letters ("TG12/TG30"). If OCR drops them the
    lettered rows are all there is, so they stay eligible.
    """
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "", "set_number": "012/030"}
    rows = [
        {
            "id": "swsh9tg-TG12",
            "name": "Lucario",
            "number": "TG12",
            "set_id": "swsh9tg",
            "set_name": "Brilliant Stars Trainer Gallery",
            "set_printed_total": 30,
            "language": "en",
        }
    ]

    with patch(
        "app.services.identification.ocr_reranking.get_connection",
        return_value=_total_only_conn(rows),
    ):
        result = ocr_only_identification(img, text_info=text_info)

    assert result.top_match.card.id == "swsh9tg-TG12"


def test_ocr_only_number_without_a_name_still_skips_the_promo():
    """With no name to arbitrate, the pick stays the old low-confidence guess —
    but the lettered promo number is out of the running either way.
    """
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "", "set_number": "112/025"}

    with patch(
        "app.services.identification.ocr_reranking.get_connection",
        return_value=_total_only_conn(_TOTAL_25_ROWS),
    ):
        result = ocr_only_identification(img, text_info=text_info)

    assert result.top_match.card.id in {"mcd21-12", "cel25-12"}
    assert result.top_match.method == "ocr_only_number"


def test_ocr_only_number_exact_read_still_picks_across_sets():
    """An exact number read shared by several sets keeps the old blind pick —
    only the set is uncertain, not the digits.
    """
    img = Image.new("RGB", (100, 100))
    text_info = {"name": "", "set_number": "012/025"}

    with patch(
        "app.services.identification.ocr_reranking.get_connection",
        return_value=_total_only_conn(_TOTAL_25_ROWS),
    ):
        result = ocr_only_identification(img, text_info=text_info)

    assert result.top_match.card.id in {"mcd21-12", "cel25-12"}
    assert result.top_match.confidence <= 30.0
