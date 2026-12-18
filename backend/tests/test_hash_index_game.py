"""Tests for (game, language) partitioning of the identification hash index."""

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.identification import hash_index as hi
from app.services.identification.hash_index import HashIndex, tree_key


def test_tree_key_pokemon_is_bare_language():
    # Pokemon keeps the bare language key so existing behavior is byte-identical.
    assert tree_key("pokemon", "en") == "en"
    assert tree_key("pokemon", "ja") == "ja"
    assert tree_key("pokemon", "") == "en"


def test_tree_key_other_games_namespaced():
    assert tree_key("mtg", "en") == "mtg:en"
    assert tree_key("mtg", "ja") == "mtg:ja"


def _seed_conn() -> sqlite3.Connection:
    """In-memory cards table with one Pokemon and one MTG English card."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE cards (
            id TEXT PRIMARY KEY, set_id TEXT, language TEXT, game TEXT,
            name TEXT, name_en TEXT, number TEXT, variant TEXT, supertype TEXT,
            set_release_date TEXT, set_printed_total TEXT, layout TEXT,
            phash TEXT, phash_r TEXT, phash_g TEXT, phash_b TEXT,
            dhash TEXT, dhash_r TEXT, dhash_g TEXT, dhash_b TEXT, hue_phash TEXT
        )
        """
    )
    conn.execute(
        "INSERT INTO cards (id, set_id, language, game, name, number, phash) VALUES "
        "('base1-25', 'base1', 'en', 'pokemon', 'Pikachu', '25', '0000000000000000')"
    )
    conn.execute(
        "INSERT INTO cards (id, set_id, language, game, name, number, phash) VALUES "
        "('mtg-zen-21-en', 'zen', 'en', 'mtg', 'Kor Outfitter', '21', 'ffffffffffffffff')"
    )
    conn.commit()
    return conn


def _index(monkeypatch) -> HashIndex:
    conn = _seed_conn()
    monkeypatch.setattr(hi, "get_connection", lambda: conn)
    idx = HashIndex()
    idx.load_from_db(excluded_set_ids=frozenset())
    return idx


def test_load_partitions_into_separate_trees(monkeypatch):
    idx = _index(monkeypatch)
    assert set(idx.bk_trees.keys()) == {"en", "mtg:en"}
    assert idx.bk_trees["en"].size == 1
    assert idx.bk_trees["mtg:en"].size == 1
    assert idx.card_games["base1-25"] == "pokemon"
    assert idx.card_games["mtg-zen-21-en"] == "mtg"


def test_search_is_scoped_to_game(monkeypatch):
    idx = _index(monkeypatch)
    # Query hash identical to the MTG card's stored phash.
    query = {"phash": int("ffffffffffffffff", 16), "dhash": None}

    mtg_hits = idx.search(query, language="en", game="mtg")
    assert mtg_hits
    assert mtg_hits[0].card_id == "mtg-zen-21-en"
    # The Pokemon card must never appear in an MTG search.
    assert all(h.card_id != "base1-25" for h in mtg_hits)

    pkmn_hits = idx.search(query, language="en", game="pokemon")
    assert all(h.card_id != "mtg-zen-21-en" for h in pkmn_hits)
