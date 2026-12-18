"""Tests for the Japanese name_en backfill: the phash Pokedex-agreement guard
and the curated Japanese->English name dictionary.

Regression cover for the bug where a fuzzy perceptual-hash match assigned a
*different species'* English name (e.g. オーダイル/Feraligatr -> "Regidrago",
or an Energy card -> "Scraggy").
"""

import json

from scripts.backfill_ja_name_en import resolve_known_name
from scripts.build_card_db import backfill_name_en_phash


def _insert(conn, card_id, name, phash, language="en", pdex=None, name_en=None):
    conn.execute(
        "INSERT INTO cards (id, name, number, set_id, set_name, language, phash, "
        "national_pokedex_numbers, name_en) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            card_id,
            name,
            "1",
            "TST",
            "Test Set",
            language,
            phash,
            json.dumps([pdex]) if pdex is not None else None,
            name_en,
        ),
    )


def _name_en(conn, card_id):
    return conn.execute("SELECT name_en FROM cards WHERE id = ?", (card_id,)).fetchone()["name_en"]


def test_phash_guard_accepts_same_species_rejects_other(mem_db):
    # EN candidates: Regidrago (#894) and Feraligatr (#160).
    _insert(mem_db, "en-R", "Regidrago", "0000000000000fff", pdex=894)
    _insert(mem_db, "en-F", "Feraligatr", "0000000000000003", pdex=160)
    # ja-1 is closest to Feraligatr (dist 2, same Pokedex) but also within range of
    # Regidrago (dist 8, different Pokedex) -> must take Feraligatr.
    _insert(mem_db, "ja-1", "オーダイル", "000000000000000f", language="ja", pdex=160)
    # ja-2 is within range of Regidrago only (dist 8, different Pokedex); Feraligatr
    # is out of range (dist 14) -> must stay unresolved, NOT adopt Regidrago.
    _insert(mem_db, "ja-2", "オーダイル", "000000000000fff0", language="ja", pdex=160)
    mem_db.commit()

    backfill_name_en_phash(mem_db)

    assert _name_en(mem_db, "ja-1") == "Feraligatr"
    assert _name_en(mem_db, "ja-2") is None


def test_phash_no_pokedex_uses_tight_threshold(mem_db):
    # Scraggy (#538) sits at distance 10; Water Energy (no Pokedex) at distance 1.
    _insert(mem_db, "en-S", "Scraggy", "00000000000003ff", pdex=538)
    _insert(mem_db, "en-W", "Water Energy", "0000000000000004")
    _insert(mem_db, "ja-E", "基本水エネルギー", "0000000000000000", language="ja")
    mem_db.commit()

    backfill_name_en_phash(mem_db)

    # Without a Pokedex cross-check the looser threshold (12) is not used: the
    # distance-10 Scraggy is rejected, the distance-1 Water Energy is taken.
    assert _name_en(mem_db, "ja-E") == "Water Energy"


def test_phash_no_pokedex_rejects_distant_only_candidate(mem_db):
    # Only a far (dist 10) wrong candidate exists -> Energy card must stay unresolved
    # rather than be mislabeled "Scraggy".
    _insert(mem_db, "en-S", "Scraggy", "00000000000003ff", pdex=538)
    _insert(mem_db, "ja-E", "基本水エネルギー", "0000000000000000", language="ja")
    mem_db.commit()

    backfill_name_en_phash(mem_db)

    assert _name_en(mem_db, "ja-E") is None


def test_known_names_corrected_mappings():
    # The reported card and the previously-wrong dictionary entries.
    assert resolve_known_name("オーダイル") == "Feraligatr"
    assert resolve_known_name("ズピカ") == "Tadbulb"
    assert resolve_known_name("ハラバリー") == "Bellibolt"
    assert resolve_known_name("カイデン") == "Wattrel"
    assert resolve_known_name("タイカイデン") == "Kilowattrel"
    assert resolve_known_name("ペパー") == "Arven"
    assert resolve_known_name("基本水エネルギー") == "Water Energy"
