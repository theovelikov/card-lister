"""OCR number matching utilities and set verification for card identification.

Provides fuzzy matching of OCR'd card numbers against expected values,
handling common OCR failure modes on metallic/foil card backgrounds.
"""

from __future__ import annotations

import re

from app.models.card import Card, SetVerification


def normalize_card_number(num: str) -> str:
    """Strip leading zeros for comparison (e.g., '095' -> '95')."""
    return num.lstrip("0") or "0"


_OCR_CONFUSIONS = frozenset(
    {
        ("1", "7"),
        ("7", "1"),
        ("0", "6"),
        ("6", "0"),
        ("3", "8"),
        ("8", "3"),
        ("5", "6"),
        ("6", "5"),
        ("1", "l"),
        ("l", "1"),
    }
)


def _digit_difference_score(a: str, b: str) -> float:
    """Weighted difference score: known OCR confusions count as 0.5, others as 1.0."""
    if len(a) != len(b) or len(a) < 2:
        return float("inf")
    score = 0.0
    for c1, c2 in zip(a, b, strict=False):
        if c1 != c2:
            if (c1, c2) in _OCR_CONFUSIONS:
                score += 0.5
            else:
                score += 1.0
    return score


def _single_digit_difference(a: str, b: str) -> bool:
    """True if *a* and *b* are same length (>=2) and differ in at most 1 position.

    Known OCR confusions (1↔7, 0↔6, 3↔8, 5↔6) count as half a difference,
    allowing up to 2 confused digits or 1 unrelated substitution.

    For 2-digit numbers, only known OCR confusions are allowed (score ≤ 0.5)
    because a single arbitrary substitution changes 50% of the number
    (e.g. "90" vs "60" would be a false match).
    """
    score = _digit_difference_score(a, b)
    if score == float("inf"):
        return False
    if len(a) == 2:
        return score <= 0.5
    return score <= 1.0


def _ocr_number_strong_match(ocr: str, expected: str) -> bool:
    """Like fuzzy match but without single-digit substitution tolerance.

    Allows phantom leading/trailing digits and dropped leading digits
    (common OCR artifacts) but requires the core digits to match exactly.
    Used to distinguish "1167"→"167" (strong) from "1167"→"169" (weak).
    """
    if not ocr or not expected:
        return False
    norm_ocr = normalize_card_number(ocr)
    norm_exp = normalize_card_number(expected)
    if norm_ocr == norm_exp:
        return True
    if len(norm_ocr) >= 2 and norm_exp.endswith(norm_ocr):
        return True
    if len(norm_exp) >= 2 and norm_ocr.endswith(norm_exp):
        return True
    if len(norm_ocr) > len(norm_exp) >= 2 and norm_ocr[-len(norm_exp) :] == norm_exp:
        return True
    if len(norm_ocr) > len(norm_exp) >= 3 and norm_ocr[: len(norm_exp)] == norm_exp:
        return True
    return bool(len(norm_exp) > len(norm_ocr) >= 2 and norm_exp[-len(norm_ocr) :] == norm_ocr)


def _ocr_number_fuzzy_match(ocr: str, expected: str) -> bool:
    """Fuzzy-match an OCR'd number against an expected card number.

    Handles common OCR failure modes on metallic/foil card backgrounds:
    - Phantom leading digits: "3764" should match "164"
    - Phantom trailing digits: "1314" should match "131"
    - Single-digit substitution: "919" should match "119"
    - Dropped leading digits: "64" should match "164"
    """
    if not ocr or not expected:
        return False

    norm_ocr = normalize_card_number(ocr)
    norm_exp = normalize_card_number(expected)

    if norm_ocr == norm_exp:
        return True

    if len(norm_ocr) >= 2 and norm_exp.endswith(norm_ocr):
        return True
    if len(norm_exp) >= 2 and norm_ocr.endswith(norm_exp):
        return True

    if _single_digit_difference(norm_ocr, norm_exp):
        return True

    if len(norm_ocr) > len(norm_exp) >= 2:
        ocr_tail = norm_ocr[-len(norm_exp) :]
        if ocr_tail == norm_exp:
            return True
        if len(norm_exp) >= 3 and _single_digit_difference(ocr_tail, norm_exp):
            return True

    if len(norm_ocr) > len(norm_exp) >= 3:
        ocr_head = norm_ocr[: len(norm_exp)]
        if ocr_head == norm_exp:
            return True
        if _single_digit_difference(ocr_head, norm_exp):
            return True

    if len(norm_exp) > len(norm_ocr) >= 2:
        exp_tail = norm_exp[-len(norm_ocr) :]
        if exp_tail == norm_ocr:
            return True
        if len(norm_ocr) >= 3 and _single_digit_difference(exp_tail, norm_ocr):
            return True

    return False


def strip_rarity_glyph_digit(ocr_number: str | None, ocr_total: str | None) -> str | None:
    """Drop the rarity glyph Tesseract read as a trailing digit on the denominator.

    Modern cards print the rarity symbol immediately after the collector line
    (Chaos Rising's "072/086 " reads as number "072", total "0860"), and the
    stray digit makes the total mismatch every candidate — which downgrades the
    set evidence to number-only and lets a foil-wrecked phash keep a wrong card.

    Sets that zero-pad print both groups at the same width ("072/086"), so a
    denominator one digit wider than the numerator is carrying the glyph. The
    padding zero has to have survived the read for that comparison to mean
    anything: a numerator whose leading zero was dropped ("25/162") says nothing
    about the printed widths, and trimming there would eat a real digit.
    Returns the trimmed total, or None when nothing should be trimmed.
    """
    if not ocr_number or not ocr_total:
        return None
    num_digits = re.sub(r"[^0-9]", "", ocr_number)
    total_digits = re.sub(r"[^0-9]", "", ocr_total)
    if not num_digits.startswith("0") or len(total_digits) != len(num_digits) + 1:
        return None
    return total_digits[:-1]


def ocr_total_prefix_match(ocr_total: str | None, expected_total: str | int | None) -> bool:
    """True when a *truncated* OCR read of the set total is a strict prefix of the expected one.

    The bottom-strip crop occasionally clips the collector line's leading character, which
    costs the total its last digit too ("106/217" reads as "06/21"). Such a read still
    discriminates: "21" prefixes 217 but neither 132, 167 nor 131, so it can tell an
    Ascended Heroes reprint from the original print whose artwork it reuses.

    Deliberately kept out of ``_ocr_number_fuzzy_match``: prefix matching is far too loose
    for general candidate scoring and must never mark a card verified. Only
    ``pipeline._resolve_cluster_by_partial_total`` consumes it, and only when it fingers
    exactly one member of an identical-artwork cluster.
    """
    ocr = re.sub(r"[^0-9]", "", ocr_total or "")
    expected = re.sub(r"[^0-9]", "", str(expected_total) if expected_total is not None else "")
    # Two digits is the floor for a discriminating read; three for the expected total, so a
    # prefix is strictly shorter and still carries a digit the candidates can differ on.
    if len(ocr) < 2 or len(expected) < 3 or len(ocr) >= len(expected):
        return False
    return expected.startswith(ocr)


def ocr_number_padded_match(
    ocr: str | None, expected: str, printed_total: int | str | None, ocr_total: str | None = None
) -> bool:
    """Match an OCR digit string against the zero-padded printed form of a number.

    Cards in padded sets print leading zeros ("004/159") that the DB drops
    ("4"), and normalize_card_number() strips them too — so a misread leading
    zero (OCR "104") can never fuzzy-match a low-numbered card: every suffix
    rule in _ocr_number_fuzzy_match requires >= 2 significant digits.

    The padded comparison is tightly constrained to stay safe: the OCR read
    must be exactly as wide as the set's printed total, its significant-digit
    tail must match the card number exactly, and at most one padding-zero
    position may be misread. Numbers with >= as many digits as the total
    (e.g. Gem Pack "0210/14") never enter this path.

    Some sets zero-pad the total itself (Pokémon GO prints "009/078" while the
    DB stores 78), so the DB total understates the printed width. When the OCR
    read of the total is wider than the DB total but denotes the same value,
    it is the printed form — use its width.
    """
    if not ocr or not expected or printed_total is None:
        return False
    digits = re.sub(r"[^0-9]", "", ocr)
    width = len(re.sub(r"[^0-9]", "", str(printed_total)))
    if ocr_total:
        total_digits = re.sub(r"[^0-9]", "", ocr_total)
        if len(total_digits) > width and normalize_card_number(total_digits) == normalize_card_number(
            str(printed_total)
        ):
            width = len(total_digits)
    norm_exp = normalize_card_number(expected)
    if not norm_exp.isdigit() or len(norm_exp) >= width or len(digits) != width:
        return False
    if not digits.endswith(norm_exp):
        return False
    pad_width = width - len(norm_exp)
    mismatches = sum(1 for c in digits[:pad_width] if c != "0")
    return mismatches <= 1


def get_set_verification_for_card(ocr_number: str | None, ocr_total: str | None, card: Card) -> SetVerification:
    """Compare OCR'd set number/total against a candidate card's known values.

    Fields default to None (unknown) rather than True so that noisy/absent OCR
    data doesn't accidentally mark every candidate as "verified".  A card is
    verified only when at least one field was actually checked and matched.
    """
    number_matches: bool | None = None
    total_matches: bool | None = None

    if ocr_number:
        number_matches = _ocr_number_fuzzy_match(ocr_number, card.number) or ocr_number_padded_match(
            ocr_number, card.number, card.set_printed_total, ocr_total
        )

    if ocr_total and card.set_printed_total:
        total_matches = _ocr_number_fuzzy_match(ocr_total, str(card.set_printed_total))

    # Holo noise often erases the slash and inserts stray digits, while leaving
    # both groups intact (Fan Rotom 171/217 -> "8171721748"). Recover only when
    # a multi-digit number and total both occur, in order and without overlap.
    compact_pair_match = False
    if ocr_number and not ocr_total and card.set_printed_total:
        raw_digits = re.sub(r"[^0-9]", "", ocr_number)
        expected_number = re.sub(r"[^0-9]", "", card.number).lstrip("0") or "0"
        expected_total = re.sub(r"[^0-9]", "", str(card.set_printed_total)).lstrip("0") or "0"
        if len(expected_number) >= 2 and len(expected_total) >= 2:
            number_pos = raw_digits.find(expected_number)
            total_pos = raw_digits.find(expected_total, number_pos + len(expected_number)) if number_pos >= 0 else -1
            compact_pair_match = number_pos >= 0 and total_pos >= 0
            if compact_pair_match:
                number_matches = True
                total_matches = True

    verified_number = (
        (
            _ocr_number_strong_match(ocr_number, card.number)
            or _digit_difference_score(normalize_card_number(ocr_number), normalize_card_number(card.number)) <= 0.5
        )
        if ocr_number
        else False
    )
    verified_total = (
        (
            _ocr_number_strong_match(ocr_total, str(card.set_printed_total))
            or _digit_difference_score(
                normalize_card_number(ocr_total), normalize_card_number(str(card.set_printed_total))
            )
            <= 0.5
        )
        if ocr_total and card.set_printed_total
        else False
    )
    verified = verified_number or verified_total or compact_pair_match

    return SetVerification(
        ocr_number=ocr_number,
        ocr_total=ocr_total,
        expected_number=card.number,
        expected_total=card.set_printed_total,
        number_matches=number_matches,
        total_matches=total_matches,
        verified=verified,
    )


# Max combined-distance gap between the top match and an alternative for set
# reranking to promote the alternative.
SET_RERANK_MAX_DISTANCE_GAP = 4.0

# When both card number AND set total match OCR, high-confidence.
SET_RERANK_MAX_DISTANCE_GAP_STRONG = 8.0

# When top match has no set_printed_total but OCR reads a total AND an
# alternative matches both number and total, the evidence is definitive.
SET_RERANK_MAX_DISTANCE_GAP_DEFINITIVE = 14.0

# An alternative whose own combined distance is worse than this is not a
# credible phash match — set-rerank must not promote it (it would amplify
# OCR noise instead of breaking a genuine same-artwork-reprint tie).
SET_RERANK_MAX_PROMOTED_DISTANCE = 16.0

# Max combined-distance gap within which two same-name, different-set candidates
# are treated as a single identical-artwork reprint cluster (e.g. the same card
# reprinted across Twilight Masquerade / Ascended Heroes / Prismatic Evolutions).
# Tight by design: pixel-identical reprints sit within photo noise of each other,
# so a small gap avoids pulling genuinely-different cards into the cluster.
IDENTICAL_ART_MAX_GAP = SET_RERANK_MAX_DISTANCE_GAP

# Two same-name candidates only form an *unresolvable* identical-art pair when
# their stored reference images also hash near-identically. True art reuses
# (e.g. Ascended Heroes) sit 0-8 apart; visibly-marked variants — Celebrations
# Classic Collection's gold 25th-anniversary stamp hashes ~14 from its original
# — stay distinguishable by phash and must not be collapsed into a cluster.
IDENTICAL_ART_MAX_REF_DISTANCE = 10
