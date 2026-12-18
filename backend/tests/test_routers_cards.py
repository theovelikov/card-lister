"""Tests for app.routers.cards (GET /api/cards/search, GET /api/cards/sets)."""

from __future__ import annotations

import sqlite3
import unicodedata
from contextlib import contextmanager
from unittest.mock import patch

import pytest

from app.db.database import _init_card_search_index


@pytest.fixture
def cards_db():
    """In-memory SQLite that allows cross-thread usage (for async endpoints)."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.create_function(
        "strip_accents",
        1,
        lambda text: (
            ""
            if not text
            else "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")
        ),
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS cards (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            number TEXT NOT NULL,
            set_id TEXT NOT NULL,
            set_name TEXT NOT NULL,
            set_series TEXT,
            set_printed_total INTEGER,
            set_total INTEGER,
            rarity TEXT,
            supertype TEXT,
            subtypes TEXT,
            hp TEXT,
            types TEXT,
            artist TEXT,
            flavor_text TEXT,
            evolves_from TEXT,
            image_url_small TEXT,
            image_url_large TEXT,
            phash TEXT,
            phash_r TEXT,
            phash_g TEXT,
            phash_b TEXT,
            set_symbol_phash TEXT,
            tcgplayer_url TEXT,
            tcgplayer_price_market REAL,
            tcgplayer_price_low REAL,
            tcgplayer_price_mid REAL,
            tcgplayer_price_high REAL,
            tcgplayer_prices_json TEXT,
            tcgplayer_updated_at TEXT,
            national_pokedex_numbers TEXT,
            legalities TEXT,
            rules TEXT,
            attacks_json TEXT,
            weaknesses_json TEXT,
            resistances_json TEXT,
            retreat_cost INTEGER,
            set_release_date TEXT,
            dhash TEXT,
            dhash_r TEXT,
            dhash_g TEXT,
            dhash_b TEXT,
            set_ptcgo_code TEXT,
            language TEXT DEFAULT 'en',
            set_symbol_url TEXT,
            name_en TEXT,
            variant TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_name ON cards(name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_set_id ON cards(set_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_language ON cards(language)")
    _init_card_search_index(conn)
    conn.commit()
    yield conn
    conn.close()


def _insert_card(
    conn,
    card_id,
    name,
    number,
    set_id,
    set_name,
    language="en",
    set_series=None,
    set_release_date=None,
    set_symbol_url=None,
    name_en=None,
    hp=None,
    types=None,
    artist=None,
    rarity=None,
    supertype=None,
    subtypes=None,
    evolves_from=None,
    attacks_json=None,
    weaknesses_json=None,
    resistances_json=None,
    retreat_cost=None,
    national_pokedex_numbers=None,
    variant=None,
):
    """Helper to insert a card row into the in-memory database."""
    conn.execute(
        "INSERT INTO cards (id, name, number, set_id, set_name, language, "
        "set_series, set_release_date, set_symbol_url, name_en, "
        "hp, types, artist, rarity, supertype, subtypes, evolves_from, "
        "attacks_json, weaknesses_json, resistances_json, retreat_cost, "
        "national_pokedex_numbers, variant) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            card_id,
            name,
            number,
            set_id,
            set_name,
            language,
            set_series,
            set_release_date,
            set_symbol_url,
            name_en,
            hp,
            types,
            artist,
            rarity,
            supertype,
            subtypes,
            evolves_from,
            attacks_json,
            weaknesses_json,
            resistances_json,
            retreat_cost,
            national_pokedex_numbers,
            variant,
        ),
    )
    conn.commit()


def _mock_get_db(conn):
    @contextmanager
    def _inner():
        yield conn

    return _inner


# ---------- /api/cards/search ----------


def test_search_multi_token(app_client, cards_db):
    _insert_card(cards_db, "sv4pt5-100", "Slaking", "100", "sv4pt5", "Paldean Fates")
    _insert_card(cards_db, "base1-25", "Pikachu", "25", "base1", "Base Set")

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/search", params={"q": "Slaking Pal"})

    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["name"] == "Slaking"
    assert data[0]["set_name"] == "Paldean Fates"


def test_search_by_name_and_number(app_client, cards_db):
    """A digit-bearing token matches the card number, so 'Togekiss 085/197'
    surfaces the same-number blister reprint instead of just base printings."""
    _insert_card(cards_db, "sv3-85", "Togekiss", "85", "sv3", "Obsidian Flames")
    _insert_card(cards_db, "ble-p552783", "Togekiss", "085/197", "ble", "Blister Exclusives")
    _insert_card(cards_db, "sv8-72", "Togekiss", "72", "sv8", "Surging Sparks")

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/search", params={"q": "Togekiss 085/197"})

    assert resp.status_code == 200
    data = resp.json()
    ids = [c["id"] for c in data]
    assert ids == ["ble-p552783"]


def test_search_number_token_matches_normalized(app_client, cards_db):
    """'Togekiss 85' matches both the base #85 and the 085/197 reprint."""
    _insert_card(cards_db, "sv3-85", "Togekiss", "85", "sv3", "Obsidian Flames")
    _insert_card(cards_db, "ble-p552783", "Togekiss", "085/197", "ble", "Blister Exclusives")
    _insert_card(cards_db, "sv8-72", "Togekiss", "72", "sv8", "Surging Sparks")

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/search", params={"q": "Togekiss 85"})

    assert resp.status_code == 200
    ids = {c["id"] for c in resp.json()}
    assert "ble-p552783" in ids
    assert "sv3-85" in ids
    assert "sv8-72" not in ids


def test_search_by_variant_finish(app_client, cards_db):
    """The blister finish ("Cosmos Holo") lives in the variant field, so
    "Applin Cosmos" surfaces the cosmos-holo blister exclusive."""
    _insert_card(cards_db, "swsh2-20", "Applin", "20", "swsh2", "Rebel Clash")
    _insert_card(cards_db, "ble-p245146", "Applin", "020/192", "ble", "Blister Exclusives", variant="Cosmos Holo")

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/search", params={"q": "Applin Cosmos"})

    assert resp.status_code == 200
    ids = [c["id"] for c in resp.json()]
    assert ids == ["ble-p245146"]


def test_search_variant_with_number_token(app_client, cards_db):
    """A digit-bearing token still matches alongside the variant field, so
    "Charizard Cracked Ice 020" finds the cracked-ice blister reprint."""
    _insert_card(
        cards_db, "ble-p282145", "Chandelure", "020/099", "ble", "Blister Exclusives", variant="Cracked Ice Holo"
    )
    _insert_card(cards_db, "base1-25", "Pikachu", "25", "base1", "Base Set")

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/search", params={"q": "Chandelure Cracked Ice"})

    assert resp.status_code == 200
    ids = [c["id"] for c in resp.json()]
    assert ids == ["ble-p282145"]


def test_search_limit_respected(app_client, cards_db):
    for i in range(10):
        _insert_card(cards_db, f"base1-{i}", f"Pikachu{i}", str(i), "base1", "Base Set")

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/search", params={"q": "Pikachu", "limit": 3})

    assert resp.status_code == 200
    assert len(resp.json()) == 3


def test_search_limit_validation(app_client, cards_db):
    """limit must be between 1 and 300."""
    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/search", params={"q": "Pikachu", "limit": 0})
    assert resp.status_code == 422

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/search", params={"q": "Pikachu", "limit": 301})
    assert resp.status_code == 422


def test_search_language_filter(app_client, cards_db):
    _insert_card(cards_db, "base1-25-en", "Pikachu", "25", "base1", "Base Set", language="en")
    _insert_card(cards_db, "base1-25-ja", "ピカチュウ", "25", "base1", "ベースセット", language="ja")

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/search", params={"q": "Pikachu", "language": "en"})

    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["language"] == "en"


def test_search_case_insensitive(app_client, cards_db):
    _insert_card(cards_db, "base1-25", "Pikachu", "25", "base1", "Base Set")

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/search", params={"q": "pikachu"})

    assert resp.status_code == 200
    assert len(resp.json()) == 1


def _insert_garchomp_sm10a(cards_db):
    """Insert the Japanese Garchomp from SM10a (GG End) 024/054 with full metadata."""
    _insert_card(
        cards_db,
        "ja-SM10a-24",
        "ガブリアス",
        "24",
        "SM10a",
        "GG End",
        language="ja",
        name_en="Garchomp",
        set_series="Sun & Moon",
        set_release_date="2019-04-05",
        hp="150",
        types='["Fighting"]',
        rarity="Rare",
        supertype="Pokémon",
        subtypes='["Stage 2"]',
        evolves_from="ガバイト",
        artist="Akira Komayama",
        attacks_json='[{"cost": ["Fighting", "Colorless"], "name": "オーバーエッジ", "damage": "80+", "effect": "のぞむなら、このポケモンについているエネルギーを、1個トラッシュする。その場合、40ダメージ追加。"}]',
        weaknesses_json='[{"type": "Grass", "value": "×2"}]',
        resistances_json="[]",
        retreat_cost=0,
        national_pokedex_numbers="[445]",
    )


def test_search_japanese_garchomp_by_japanese_name(app_client, cards_db):
    """Searching by Japanese name ガブリアス should find Garchomp SM10a."""
    _insert_garchomp_sm10a(cards_db)

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/search", params={"q": "ガブリアス"})

    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["name"] == "ガブリアス"
    assert data[0]["name_en"] == "Garchomp"
    assert data[0]["hp"] == "150"


def test_search_japanese_garchomp_by_english_name(app_client, cards_db):
    """Searching by English name Garchomp with language=ja should find the card."""
    _insert_garchomp_sm10a(cards_db)

    with (
        patch("app.routers.cards.get_db", _mock_get_db(cards_db)),
        patch("app.services.languages._catalog_has_language", lambda game, language: True),
    ):
        resp = app_client.get("/api/cards/search", params={"q": "Garchomp", "language": "ja"})

    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["id"] == "ja-SM10a-24"
    assert data[0]["name_en"] == "Garchomp"


def test_search_japanese_garchomp_by_set_name(app_client, cards_db):
    """Searching by English set name GG End with language=ja should find the card."""
    _insert_garchomp_sm10a(cards_db)

    with (
        patch("app.routers.cards.get_db", _mock_get_db(cards_db)),
        patch("app.services.languages._catalog_has_language", lambda game, language: True),
    ):
        resp = app_client.get("/api/cards/search", params={"q": "GG End", "language": "ja"})

    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["set_name"] == "GG End"


# ---------- /api/cards/sets ----------


def test_list_sets_returns_distinct(app_client, cards_db):
    _insert_card(
        cards_db, "base1-25", "Pikachu", "25", "base1", "Base Set", set_release_date="1999-01-09", set_series="Base"
    )
    _insert_card(
        cards_db, "base1-4", "Charizard", "4", "base1", "Base Set", set_release_date="1999-01-09", set_series="Base"
    )
    _insert_card(cards_db, "xy1-1", "Venusaur-EX", "1", "xy1", "XY", set_release_date="2014-02-05", set_series="XY")

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/sets")

    assert resp.status_code == 200
    data = resp.json()
    set_ids = [s["set_id"] for s in data]
    # Should have exactly 2 distinct sets
    assert len(set_ids) == 2


def test_list_sets_ordered_by_release_date(app_client, cards_db):
    _insert_card(cards_db, "base1-25", "Pikachu", "25", "base1", "Base Set", set_release_date="1999-01-09")
    _insert_card(cards_db, "xy1-1", "Venusaur-EX", "1", "xy1", "XY", set_release_date="2014-02-05")
    _insert_card(cards_db, "sv1-1", "Sprigatito", "1", "sv1", "Scarlet & Violet", set_release_date="2023-03-31")

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/sets")

    assert resp.status_code == 200
    data = resp.json()
    # Most recent first
    assert data[0]["set_id"] == "sv1"
    assert data[-1]["set_id"] == "base1"


def test_list_sets_language_filter(app_client, cards_db):
    _insert_card(
        cards_db, "base1-25-en", "Pikachu", "25", "base1", "Base Set", language="en", set_release_date="1999-01-09"
    )
    _insert_card(
        cards_db, "sv1ja-1", "ピカチュウ", "1", "sv1ja", "Scarlet", language="ja", set_release_date="2023-01-20"
    )

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/sets", params={"language": "ja"})

    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["set_id"] == "sv1ja"


def test_list_sets_returns_english_set_name(app_client, cards_db):
    _insert_card(
        cards_db, "sv1ja-1", "ピカチュウ", "1", "sv1ja", "Scarlet", language="ja", set_release_date="2023-01-20"
    )

    with patch("app.routers.cards.get_db", _mock_get_db(cards_db)):
        resp = app_client.get("/api/cards/sets")

    assert resp.status_code == 200
    data = resp.json()
    assert data[0]["set_name"] == "Scarlet"
