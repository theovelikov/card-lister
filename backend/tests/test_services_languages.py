"""Tests for app.services.languages.catalog_language."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from unittest.mock import patch

import pytest

from app.services import languages


@pytest.fixture
def catalog():
    """cards.db stand-in holding the language mix each game really publishes."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.execute("CREATE TABLE cards (id TEXT PRIMARY KEY, game TEXT, language TEXT)")
    conn.executemany(
        "INSERT INTO cards (id, game, language) VALUES (?, ?, ?)",
        [
            ("p-en", "pokemon", "en"),
            ("p-ja", "pokemon", "ja"),
            ("p-ch", "pokemon", "ch"),
            ("m-en", "mtg", "en"),
            ("m-fr", "mtg", "fr"),
            ("m-zhs", "mtg", "zhs"),
        ],
    )

    @contextmanager
    def _get_db():
        yield conn

    languages._catalog_has_language.cache_clear()
    with patch("app.db.database.get_db", _get_db):
        yield
    languages._catalog_has_language.cache_clear()
    conn.close()


@pytest.mark.usefixtures("catalog")
def test_stocked_language_passes_through():
    assert languages.catalog_language("ja", "pokemon") == "ja"
    assert languages.catalog_language("fr", "mtg") == "fr"


@pytest.mark.usefixtures("catalog")
def test_unstocked_language_falls_back_to_english():
    # A French Pokemon card is only catalogued as its English printing.
    assert languages.catalog_language("fr", "pokemon") == "en"
    assert languages.catalog_language(None, "pokemon") == "en"


@pytest.mark.usefixtures("catalog")
def test_chinese_resolves_across_the_scryfall_split():
    assert languages.catalog_language("ch", "mtg") == "zhs"
    assert languages.catalog_language("zhs", "pokemon") == "ch"
