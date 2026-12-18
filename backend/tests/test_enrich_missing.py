"""Tests that enrich_cards re-fetches sets when cards are missing prices,
even if the set cache is marked fresh."""

import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.price_enrichment import enrich_cards
from app.services.tcgcsv_api import SetPriceIndex


def _setup_db(conn):
    """Create minimal cards + set_price_cache tables."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS cards (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            number TEXT NOT NULL,
            set_id TEXT NOT NULL,
            set_name TEXT NOT NULL,
            language TEXT DEFAULT 'en',
            game TEXT NOT NULL DEFAULT 'pokemon',
            tcgplayer_url TEXT,
            tcgplayer_price_market REAL,
            tcgplayer_price_low REAL,
            tcgplayer_price_mid REAL,
            tcgplayer_price_high REAL,
            tcgplayer_prices_json TEXT,
            tcgplayer_updated_at TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS set_price_cache (
            set_id TEXT PRIMARY KEY,
            updated_at TEXT NOT NULL
        )
    """)


def _insert_card(conn, card_id, number, set_id="sv8", set_name="Surging Sparks", market=None, low=None):
    conn.execute(
        """INSERT INTO cards (id, name, number, set_id, set_name, language,
                              tcgplayer_price_market, tcgplayer_price_low)
           VALUES (?, ?, ?, ?, ?, 'en', ?, ?)""",
        (card_id, f"Card {number}", number, set_id, set_name, market, low),
    )


def _mark_set_fresh(conn, set_id):
    now = datetime.now(UTC).isoformat()
    conn.execute(
        "INSERT OR REPLACE INTO set_price_cache (set_id, updated_at) VALUES (?, ?)",
        (set_id, now),
    )


@pytest.fixture
def mock_db():
    """Provide an in-memory SQLite connection and patch get_connection."""
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    _setup_db(conn)
    with patch("app.services.price_enrichment.get_connection", return_value=conn):
        yield conn


@pytest.fixture
def mock_fetch():
    """Patch TCGCSV lookup and fetch to return known prices."""
    prices = {
        "1": {
            "market": 5.0,
            "low": 4.0,
            "mid": 5.0,
            "high": 6.0,
            "url": "https://tcgplayer.com/card-1",
            "subtypes": {"Holofoil": {"market": 5.0, "low": 4.0}},
        },
        "2": {
            "market": 2.0,
            "low": 1.5,
            "mid": 2.0,
            "high": 3.0,
            "url": "https://tcgplayer.com/card-2",
            "subtypes": {},
        },
    }
    index = SetPriceIndex(by_number=prices, by_product={}, collision_numbers=set())
    with (
        patch("app.services.price_enrichment.find_group_id", return_value=12345),
        patch("app.services.price_enrichment.fetch_set_price_index", return_value=index) as mock,
    ):
        yield mock


class TestEnrichMissingPrices:
    def test_fresh_set_with_prices_skips_fetch(self, mock_db, mock_fetch):
        """When all cards already have prices and set is fresh, don't re-fetch."""
        _insert_card(mock_db, "sv8-1", "1", market=5.0, low=4.0)
        _insert_card(mock_db, "sv8-2", "2", market=2.0, low=1.5)
        _mark_set_fresh(mock_db, "sv8")
        mock_db.commit()

        result = enrich_cards(["sv8-1", "sv8-2"])

        mock_fetch.assert_not_called()
        assert result["sv8-1"]["market"] == 5.0
        assert result["sv8-2"]["market"] == 2.0

    def test_fresh_set_with_missing_prices_triggers_fetch(self, mock_db, mock_fetch):
        """When set is fresh but a card is missing prices, re-fetch the set."""
        _insert_card(mock_db, "sv8-1", "1", market=5.0, low=4.0)
        _insert_card(mock_db, "sv8-2", "2")  # no prices
        _mark_set_fresh(mock_db, "sv8")
        mock_db.commit()

        result = enrich_cards(["sv8-1", "sv8-2"])

        mock_fetch.assert_called_once()
        assert result["sv8-2"]["market"] == 2.0
        assert result["sv8-2"]["low"] == 1.5

    def test_stale_set_always_fetches(self, mock_db, mock_fetch):
        """When set cache is missing (stale), always fetch regardless of prices."""
        _insert_card(mock_db, "sv8-1", "1", market=5.0, low=4.0)
        mock_db.commit()
        # No set_price_cache entry -> stale

        enrich_cards(["sv8-1"])

        mock_fetch.assert_called_once()

    def test_card_with_only_market_is_not_missing(self, mock_db, mock_fetch):
        """A card with market price but no low price is considered priced."""
        _insert_card(mock_db, "sv8-1", "1", market=5.0)
        _mark_set_fresh(mock_db, "sv8")
        mock_db.commit()

        enrich_cards(["sv8-1"])

        mock_fetch.assert_not_called()

    def test_card_with_only_low_is_not_missing(self, mock_db, mock_fetch):
        """A card with low price but no market price is considered priced."""
        _insert_card(mock_db, "sv8-1", "1", low=3.0)
        _mark_set_fresh(mock_db, "sv8")
        mock_db.commit()

        enrich_cards(["sv8-1"])

        mock_fetch.assert_not_called()

    def test_mixed_sets_only_fetches_set_with_missing(self, mock_db, mock_fetch):
        """With two sets, only the one with missing prices gets fetched."""
        _insert_card(mock_db, "sv8-1", "1", set_id="sv8", market=5.0, low=4.0)
        _insert_card(mock_db, "sv7-1", "1", set_id="sv7", set_name="Crown Zenith")
        _mark_set_fresh(mock_db, "sv8")
        _mark_set_fresh(mock_db, "sv7")
        mock_db.commit()

        with (
            patch("app.services.price_enrichment.find_group_id", return_value=99999),
            patch(
                "app.services.price_enrichment.fetch_set_price_index",
                return_value=SetPriceIndex(
                    by_number={
                        "1": {
                            "market": 1.0,
                            "low": 0.5,
                            "mid": 1.0,
                            "high": 1.5,
                            "url": "https://tcgplayer.com/sv7-1",
                            "subtypes": {},
                        }
                    },
                    by_product={},
                    collision_numbers=set(),
                ),
            ) as fetch,
        ):
            result = enrich_cards(["sv8-1", "sv7-1"])

        # sv7 was fetched (missing prices), sv8 was not
        fetch.assert_called_once()
        assert result["sv8-1"]["market"] == 5.0  # from cache
        assert result["sv7-1"]["market"] == 1.0  # freshly fetched
