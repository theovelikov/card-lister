"""Tests for the Ascended Heroes (me2pt5) reprint session-repair script.

Verifies the conservative, evidence-based decision logic: confident remap only
when OCR corroborates a twin's number+total, leave genuine me2pt5 cards alone,
and flag (defaulting to the earliest print) when OCR can't disambiguate — never a
blind bulk flip.
"""

from __future__ import annotations

import sqlite3
import sys
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.fix_session_ascended_heroes_reprints import (
    KNOWN_TWINS,
    _apply,
    build_twin_map,
    classify,
)


def _strip_accents(text: str | None) -> str:
    if not text:
        return ""
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


@pytest.fixture
def cards_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.create_function("strip_accents", 1, _strip_accents)
    conn.execute(
        """CREATE TABLE cards (
            id TEXT PRIMARY KEY, name TEXT, number TEXT, set_id TEXT, set_name TEXT,
            language TEXT DEFAULT 'en', phash TEXT, dhash TEXT, set_printed_total INTEGER,
            set_release_date TEXT
        )"""
    )
    rows = [
        # Dreepy reprint trio — identical artwork (phash few bits, dhash ~0), distinct numbers/totals.
        (
            "me2pt5-158",
            "Dreepy",
            "158",
            "me2pt5",
            "Ascended Heroes",
            "0000000000000000",
            "0000000000000000",
            217,
            "2026/01/30",
        ),
        (
            "sv6-128",
            "Dreepy",
            "128",
            "sv6",
            "Twilight Masquerade",
            "0000000000000004",
            "0000000000000000",
            167,
            "2024/05/24",
        ),
        (
            "sv8pt5-71",
            "Dreepy",
            "71",
            "sv8pt5",
            "Prismatic Evolutions",
            "0000000000000000",
            "0000000000000001",
            131,
            "2025/01/17",
        ),
        # Munkidori pair.
        (
            "me2pt5-99",
            "Munkidori",
            "99",
            "me2pt5",
            "Ascended Heroes",
            "0000000000000010",
            "0000000000000000",
            217,
            "2026/01/30",
        ),
        (
            "sv6-95",
            "Munkidori",
            "95",
            "sv6",
            "Twilight Masquerade",
            "0000000000000012",
            "0000000000000002",
            167,
            "2024/05/24",
        ),
        # A genuine me2pt5 card with NO identical-art twin — must never be touched.
        (
            "me2pt5-200",
            "Pikachu ex",
            "200",
            "me2pt5",
            "Ascended Heroes",
            "ffffffffffffffff",
            "ffffffffffffffff",
            217,
            "2026/01/30",
        ),
    ]
    for r in rows:
        conn.execute(
            "INSERT INTO cards (id,name,number,set_id,set_name,phash,dhash,set_printed_total,set_release_date) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            r,
        )
    conn.commit()
    yield conn
    conn.close()


def _session_with(card_id: str, sv: dict | None) -> dict:
    return {
        "cards": [
            {
                "id": "c1",
                "result": {
                    "top_match": {"card": {"id": card_id, "name": "card"}, "set_verification": sv},
                    "alternatives": [],
                },
                "listing": {"card": {"id": card_id}},
            }
        ]
    }


# ---------- build_twin_map ----------


def test_twin_map_discovers_identical_art_twins(cards_db):
    tm = build_twin_map(cards_db)
    assert "me2pt5-158" in tm
    twin_ids = {t.target_id for t in tm["me2pt5-158"].twins}
    assert {"sv6-128", "sv8pt5-71"} <= twin_ids
    # A card with no cross-set twin is not in the map.
    assert "me2pt5-200" not in tm


def test_known_pairs_present_in_autodiscovery(cards_db):
    # Sanity anchor: every KNOWN_TWINS pair that exists in this fixture is discovered.
    tm = build_twin_map(cards_db)
    for me_id, expected in KNOWN_TWINS.items():
        if me_id in tm:
            assert expected in {t.target_id for t in tm[me_id].twins}


# ---------- classify ----------


def test_classify_remap_when_ocr_confirms_twin(cards_db):
    tm = build_twin_map(cards_db)
    d = classify(tm["me2pt5-158"], {"ocr_number": "128", "ocr_total": "167"})
    assert d.action == "remap"
    assert d.target_id == "sv6-128"


def test_classify_leave_when_ocr_confirms_me2pt5(cards_db):
    tm = build_twin_map(cards_db)
    d = classify(tm["me2pt5-99"], {"ocr_number": "99", "ocr_total": "217"})
    assert d.action == "leave"
    assert d.target_id is None


def test_classify_flag_defaults_to_earliest_when_ocr_absent(cards_db):
    tm = build_twin_map(cards_db)
    d = classify(tm["me2pt5-158"], None)
    assert d.action == "flag"
    assert d.target_id == "sv6-128"  # Twilight Masquerade is the earliest print


def test_classify_flag_in_place_when_number_only_no_total(cards_db):
    # Number matches a twin but no total to corroborate -> too weak to swap (the total
    # is the real set fingerprint) -> flag in place, don't relabel to an older set.
    tm = build_twin_map(cards_db)
    d = classify(tm["me2pt5-158"], {"ocr_number": "128", "ocr_total": None})
    assert d.action == "flag"
    assert d.target_id is None


def test_classify_leave_when_number_matches_me2pt5_own_number(cards_db):
    # OCR read me2pt5's own number ("99") with the total cut off — genuine me2pt5,
    # must not be flipped just because the total is missing.
    tm = build_twin_map(cards_db)
    d = classify(tm["me2pt5-99"], {"ocr_number": "99", "ocr_total": None})
    assert d.action == "leave"


def test_classify_leave_when_garbled_total_still_resembles_217(cards_db):
    # OCR total "277" is a misread of 217 -> the total still fingerprints me2pt5,
    # so a misread number must not flip a genuine Ascended Heroes card to an older set.
    tm = build_twin_map(cards_db)
    d = classify(tm["me2pt5-158"], {"ocr_number": "164", "ocr_total": "277"})
    assert d.action == "leave"


# ---------- _apply ----------


def test_apply_remap_swaps_top_and_listing(cards_db):
    tm = build_twin_map(cards_db)
    session = _session_with("me2pt5-158", {"ocr_number": "128", "ocr_total": "167"})
    remapped, flagged, left, errors, counts = _apply(session, tm, cards_db)
    assert (remapped, flagged, left) == (1, 0, 0)
    assert counts["A"] == 1
    assert not errors
    result = session["cards"][0]["result"]
    assert result["top_match"]["card"]["id"] == "sv6-128"
    assert result["top_match"]["set_verification"] is None
    assert result["needs_review"] is False
    assert session["cards"][0]["listing"]["card"]["id"] == "sv6-128"
    assert "me2pt5-158" in {a["card"]["id"] for a in result["alternatives"]}


def test_apply_flag_defaults_and_marks_set_mismatch(cards_db):
    tm = build_twin_map(cards_db)
    session = _session_with("me2pt5-158", None)
    remapped, flagged, left, _errors, counts = _apply(session, tm, cards_db)
    assert (remapped, flagged, left) == (0, 1, 0)
    assert counts["C"] == 1
    result = session["cards"][0]["result"]
    assert result["top_match"]["card"]["id"] == "sv6-128"
    # verified=False so it surfaces in the frontend "Set Mismatch" filter.
    assert result["top_match"]["set_verification"]["verified"] is False
    assert result["needs_review"] is True


def test_apply_leaves_genuine_me2pt5_untouched(cards_db):
    tm = build_twin_map(cards_db)
    session = _session_with("me2pt5-99", {"ocr_number": "99", "ocr_total": "217"})
    remapped, flagged, left, _errors, _counts = _apply(session, tm, cards_db)
    assert (remapped, flagged, left) == (0, 0, 1)
    assert session["cards"][0]["result"]["top_match"]["card"]["id"] == "me2pt5-99"


def test_apply_is_idempotent(cards_db):
    tm = build_twin_map(cards_db)
    session = _session_with("me2pt5-158", {"ocr_number": "128", "ocr_total": "167"})
    _apply(session, tm, cards_db)
    remapped, flagged, _left, _errors, _counts = _apply(session, tm, cards_db)
    assert (remapped, flagged) == (0, 0)  # already sv6-128, no longer an me2pt5 id
