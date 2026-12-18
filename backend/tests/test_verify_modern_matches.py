"""Regression tests for the modern-match verification OCR resolver.

The safety-critical invariant: an OCR-evidence remap may ONLY target an
identical-art twin (rel="twin"), never an arbitrary alternative candidate. A bare
card-number coincidence against a different-Pokemon "alt" (e.g. "22" suffix-matching
"SM222") must never remap Snover -> Mismagius.
"""

from __future__ import annotations

from scripts.verify_modern_matches.ocr_resolve import resolve


def _suspect(current, candidates, sv):
    return {
        "session_id": "s",
        "card_index": 0,
        "band": "HOT",
        "current_match": current,
        "candidates": candidates,
        "sv": sv,
    }


def test_twin_full_match_remaps_strong():
    """OCR number+total match exactly one twin and not the current -> remap_strong."""
    s = _suspect(
        {
            "id": "sv1-166",
            "set_id": "sv1",
            "set_name": "Scarlet & Violet",
            "number": "166",
            "set_printed_total": 198,
            "name": "Arven",
        },
        [
            {"id": "sv1-166", "number": "166", "set_printed_total": 198, "rel": "self"},
            {"id": "sv3-186", "number": "186", "set_printed_total": 197, "rel": "twin"},
        ],
        {"ocr_number": "186", "ocr_total": "197"},
    )
    v = resolve(s)
    assert v["action"] == "remap_strong"
    assert v["to_card_id"] == "sv3-186"


def test_alt_number_coincidence_never_remaps():
    """A different-Pokemon 'alt' whose number suffix-matches the OCR must NOT remap."""
    s = _suspect(
        {
            "id": "swsh11-42",
            "set_id": "swsh11",
            "set_name": "Lost Origin",
            "number": "42",
            "set_printed_total": 196,
            "name": "Snover",
        },
        [
            {"id": "swsh11-42", "number": "42", "set_printed_total": 196, "rel": "self"},
            # Mismagius promo — different Pokemon, only reachable via a loose number match.
            {"id": "smp-SM222", "number": "SM222", "set_printed_total": None, "rel": "alt"},
        ],
        {"ocr_number": "22", "ocr_total": None},
    )
    v = resolve(s)
    assert v["action"] != "remap_strong"
    assert v["action"] != "remap_medium"
    assert v["to_card_id"] != "smp-SM222"


def test_twin_number_only_remaps_medium():
    """Total unreadable but number strong-matches exactly one twin -> remap_medium."""
    s = _suspect(
        {
            "id": "me2pt5-112",
            "set_id": "me2pt5",
            "set_name": "Ascended Heroes",
            "number": "112",
            "set_printed_total": 217,
            "name": "Riolu",
        },
        [
            {"id": "me2pt5-112", "number": "112", "set_printed_total": 217, "rel": "self"},
            {"id": "me1-76", "number": "76", "set_printed_total": 132, "rel": "twin"},
        ],
        {"ocr_number": "76", "ocr_total": None},
    )
    v = resolve(s)
    assert v["action"] == "remap_medium"
    assert v["to_card_id"] == "me1-76"


def test_ocr_confirms_current_match():
    """OCR backs the current match and no twin beats it -> confirm."""
    s = _suspect(
        {
            "id": "me2pt5-150",
            "set_id": "me2pt5",
            "set_name": "Ascended Heroes",
            "number": "150",
            "set_printed_total": 217,
            "name": "Dratini",
        },
        [{"id": "me2pt5-150", "number": "150", "set_printed_total": 217, "rel": "self"}],
        {"ocr_number": "150", "ocr_total": "217"},
    )
    v = resolve(s)
    assert v["action"] == "confirm"
    assert v["to_card_id"] == "me2pt5-150"


def test_absent_ocr_is_ambiguous():
    """No OCR evidence -> ambiguous (defer to vision/manual)."""
    s = _suspect(
        {
            "id": "me2pt5-7",
            "set_id": "me2pt5",
            "set_name": "Ascended Heroes",
            "number": "7",
            "set_printed_total": 217,
            "name": "Erika's Tangela",
        },
        [
            {"id": "me2pt5-7", "number": "7", "set_printed_total": 217, "rel": "self"},
            {"id": "sv1-1", "number": "1", "set_printed_total": 198, "rel": "twin"},
        ],
        {"ocr_number": None, "ocr_total": None},
    )
    v = resolve(s)
    assert v["action"] == "ambiguous"
    assert v["to_card_id"] is None
