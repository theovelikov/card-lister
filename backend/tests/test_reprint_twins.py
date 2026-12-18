"""Tests for blister/misc reprint-twin surfacing in identification.

A cosmos-holo blister exclusive is a pixel-twin of its base card, so it is kept
out of the phash index.  find_reprint_twins re-surfaces it as a selectable
alternative whenever the base card is matched, keyed on name + printed number.
"""

import sqlite3
import sys
import unicodedata
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models.card import Card
from app.services.identification import _twin_number_key, find_reprint_twins


def _strip_accents(text):
    if not text:
        return ""
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


@pytest.fixture
def twin_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.create_function("strip_accents", 1, _strip_accents)
    conn.execute(
        """CREATE TABLE cards (
            id TEXT PRIMARY KEY, name TEXT, number TEXT, set_id TEXT,
            set_name TEXT, language TEXT DEFAULT 'en', variant TEXT,
            phash TEXT, image_url_small TEXT, image_url_large TEXT,
            tcgplayer_url TEXT, set_release_date TEXT
        )"""
    )
    rows = [
        # base card (Obsidian Flames Togekiss #85)
        ("sv3-85", "Togekiss", "85", "sv3", "Obsidian Flames", "0000000000000000"),
        # the cosmos-holo blister twin — same name + same printed number
        ("ble-p552783", "Togekiss", "085/197", "ble", "Blister Exclusives", "0000000000000001"),
        # a misc Togekiss with a DIFFERENT number — must NOT be surfaced
        ("mcap-p1", "Togekiss", "072/191", "mcap", "Miscellaneous Cards & Products", "ffffffffffffffff"),
        # different card, same number — must NOT be surfaced
        ("ble-p999", "Baxcalibur", "85", "ble", "Blister Exclusives", "0000000000000002"),
        # Deck Exclusives are search-only: never auto-surfaced as a match twin
        (
            "dke-p552999",
            "Togekiss - 85/197 (SV Obsidian Flames)",
            "085/197",
            "dke",
            "Deck Exclusives",
            "0000000000000003",
        ),
    ]
    for r in rows:
        conn.execute(
            "INSERT INTO cards (id,name,number,set_id,set_name,phash) VALUES (?,?,?,?,?,?)",
            r,
        )
    conn.commit()
    with patch("app.services.identification.identifier.get_connection", return_value=conn):
        yield conn


class TestTwinNumberKey:
    def test_none(self):
        assert _twin_number_key(None) == ""


class TestFindReprintTwins:
    def _top(self):
        return Card(id="sv3-85", name="Togekiss", number="85", set_id="sv3", set_name="Obsidian Flames")

    def test_excludes_different_number_and_name(self, twin_db):
        twins = find_reprint_twins(self._top(), query_phash=0, existing_ids={"sv3-85"}, language="en")
        ids = [t.card.id for t in twins]
        assert "mcap-p1" not in ids  # different number
        assert "ble-p999" not in ids  # different name

    def test_no_twins_when_top_is_already_reprint(self, twin_db):
        top = Card(id="ble-p552783", name="Togekiss", number="085/197", set_id="ble", set_name="Blister Exclusives")
        assert find_reprint_twins(top, query_phash=0, existing_ids=set(), language="en") == []

    def test_ranks_by_phash_distance(self, twin_db):
        # query phash equal to the blister twin's -> distance 0 -> top of list
        twins = find_reprint_twins(self._top(), query_phash=1, existing_ids={"sv3-85"}, language="en")
        assert twins[0].card.id == "ble-p552783"
        assert twins[0].phash_distance == 0

    def test_ranks_store_exclusive_below_normal(self, twin_db):
        # Two mcap twins share name + printed number at equal phash distance; the
        # retail store-exclusive must rank below the normal promo.
        twin_db.execute(
            "INSERT INTO cards (id,name,number,set_id,set_name,phash,tcgplayer_url) VALUES (?,?,?,?,?,?,?)",
            (
                "mcap-p558552",
                "Lapras",
                "024/167",
                "mcap",
                "Miscellaneous Cards & Products",
                "0000000000000000",
                "x/lapras-cosmos-holo-gamestop-exclusive",
            ),
        )
        twin_db.execute(
            "INSERT INTO cards (id,name,number,set_id,set_name,phash,tcgplayer_url) VALUES (?,?,?,?,?,?,?)",
            (
                "mcap-p599649",
                "Lapras",
                "024/167",
                "mcap",
                "Miscellaneous Cards & Products",
                "0000000000000000",
                "x/lapras-cosmos-holo",
            ),
        )
        twin_db.commit()
        top = Card(id="sv6-24", name="Lapras", number="24", set_id="sv6", set_name="Twilight Masquerade")
        twins = find_reprint_twins(top, query_phash=0, existing_ids={"sv6-24"}, language="en")
        ids = [t.card.id for t in twins]
        assert ids[:2] == ["mcap-p599649", "mcap-p558552"]

    def test_excludes_deck_exclusives(self, twin_db):
        # Deck Exclusives (non-holo theme-deck printings) are DB-only, reachable
        # via manual card search — they must never be auto-surfaced as a twin.
        twins = find_reprint_twins(self._top(), query_phash=0, existing_ids={"sv3-85"}, language="en")
        assert not [t for t in twins if t.card.set_id == "dke"]

    def test_release_date_breaks_phash_ties(self, twin_db):
        # Two non-exclusive twins share name + number + identical phash. The sort
        # must fall through to release date so the earliest print surfaces first,
        # deterministically — not in arbitrary DB order.
        twin_db.execute(
            "INSERT INTO cards (id,name,number,set_id,set_name,phash,set_release_date) VALUES (?,?,?,?,?,?,?)",
            (
                "mcap-newer",
                "Snorlax",
                "030/191",
                "mcap",
                "Miscellaneous Cards & Products",
                "0000000000000000",
                "2025/06/01",
            ),
        )
        twin_db.execute(
            "INSERT INTO cards (id,name,number,set_id,set_name,phash,set_release_date) VALUES (?,?,?,?,?,?,?)",
            (
                "mcap-older",
                "Snorlax",
                "030/191",
                "mcap",
                "Miscellaneous Cards & Products",
                "0000000000000000",
                "2023/03/31",
            ),
        )
        twin_db.commit()
        top = Card(id="sv1-30", name="Snorlax", number="30", set_id="sv1", set_name="Scarlet & Violet")
        twins = find_reprint_twins(top, query_phash=0, existing_ids={"sv1-30"}, language="en")
        ids = [t.card.id for t in twins]
        assert ids[:2] == ["mcap-older", "mcap-newer"]
