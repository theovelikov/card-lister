"""Shared infrastructure for modern-era match verification.

Loads the card catalog into memory once, defines the "modern era" set universe,
and builds an identical-artwork twin index — the same illustration reprinted
across sets, where the printed set number/total is the only thing that tells the
twins apart (phash distance ~0). This is the generalized form of
``build_twin_map`` from ``fix_session_ascended_heroes_reprints.py``, extended from
me2pt5 alone to every modern set.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from app.config import DATA_DIR

# Modern-era scope. A match is "modern" iff its set is in this universe.
MODERN_SERIES = ("Scarlet & Violet", "Sword & Shield", "Mega Evolution")
# Sword & Shield launched 2020; promo/energy sets sometimes carry a sparse
# set_series, so a release-date floor backstops the series filter.
MODERN_RELEASE_FLOOR = "2020/01/01"
# The 2026 Mega Evolution reprint sets that reuse older artwork verbatim — the
# root failure mode. Always in scope regardless of series/date edge cases.
REPRINT_SET_IDS = frozenset({"me2pt5", "me3", "me4"})

# "Identical artwork" criterion (mirrors fix_session_ascended_heroes_reprints):
# same illustration, phash within a few bits (set symbol/border differ) and
# dhash ~0, so only the printed number/total distinguishes the twins.
IDENTICAL_PHASH_MAX = 6
IDENTICAL_DHASH_MAX = 4

OUT_DIR = DATA_DIR / "verify_modern_matches"
SUSPECTS_PATH = OUT_DIR / "tier1_suspects.jsonl"
VERDICTS_PATH = OUT_DIR / "verdicts.jsonl"
PACKETS_DIR = OUT_DIR / "packets"
REPORT_MD_PATH = OUT_DIR / "verification_report.md"
REPORT_JSON_PATH = OUT_DIR / "verification_report.json"


def strip_accents(text: str | None) -> str:
    """Identical to app.db.database._strip_accents so Python-side name grouping
    matches the SQL ``strip_accents`` used elsewhere."""
    if not text:
        return ""
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def norm_name(name: str | None) -> str:
    return strip_accents(name).lower().strip()


def hamming(a: str | None, b: str | None) -> int:
    """Bit distance between two hex hash strings; 999 if either is missing."""
    if not a or not b:
        return 999
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except (ValueError, TypeError):
        return 999


def release_key(date_str: str | None) -> str:
    """Earliest-print sort key; undated sets sort last."""
    return date_str or "9999"


@dataclass(slots=True)
class CardLite:
    id: str
    name: str
    number: str
    set_id: str
    set_name: str
    set_series: str | None
    set_printed_total: int | None
    set_release_date: str | None
    phash: str | None
    dhash: str | None
    image_url_large: str | None
    name_norm: str = field(init=False, default="")

    def __post_init__(self) -> None:
        self.name_norm = norm_name(self.name)


@dataclass(slots=True)
class Twin:
    id: str
    set_id: str
    set_name: str
    number: str
    set_printed_total: int | None
    set_release_date: str | None
    name: str
    phash_dist: int
    dhash_dist: int


@dataclass
class Catalog:
    """In-memory catalog: cards by id, the modern-set universe, and the indices
    needed to find identical-art twins and OCR-number candidates fast."""

    cards: dict[str, CardLite]
    modern_set_ids: set[str]
    _by_name: dict[str, list[str]] = field(default_factory=dict)
    _twin_cache: dict[str, list[Twin]] = field(default_factory=dict)

    def is_modern(self, set_id: str | None) -> bool:
        return bool(set_id) and set_id in self.modern_set_ids

    def twins_of(self, card_id: str) -> list[Twin]:
        """Cross-set identical-artwork twins of ``card_id`` (cached).

        Same normalized name, different set_id, phash<=IDENTICAL_PHASH_MAX AND
        dhash<=IDENTICAL_DHASH_MAX. Sorted earliest-print first, then nearest.
        """
        cached = self._twin_cache.get(card_id)
        if cached is not None:
            return cached
        twins: list[Twin] = []
        me = self.cards.get(card_id)
        if me is not None and me.phash:
            for cid in self._by_name.get(me.name_norm, ()):
                if cid == card_id:
                    continue
                c = self.cards[cid]
                if c.set_id == me.set_id:
                    continue
                pd = hamming(me.phash, c.phash)
                dd = hamming(me.dhash, c.dhash)
                if pd <= IDENTICAL_PHASH_MAX and dd <= IDENTICAL_DHASH_MAX:
                    twins.append(
                        Twin(
                            id=c.id,
                            set_id=c.set_id,
                            set_name=c.set_name,
                            number=c.number,
                            set_printed_total=c.set_printed_total,
                            set_release_date=c.set_release_date,
                            name=c.name,
                            phash_dist=pd,
                            dhash_dist=dd,
                        )
                    )
            twins.sort(key=lambda t: (release_key(t.set_release_date), t.phash_dist, t.dhash_dist))
        self._twin_cache[card_id] = twins
        return twins


def _load_cards(cards_conn: sqlite3.Connection) -> dict[str, CardLite]:
    rows = cards_conn.execute(
        "SELECT id, name, number, set_id, set_name, set_series, set_printed_total, "
        "set_release_date, phash, dhash, image_url_large "
        "FROM cards WHERE language='en'"
    ).fetchall()
    out: dict[str, CardLite] = {}
    for r in rows:
        out[r["id"]] = CardLite(
            id=r["id"],
            name=r["name"],
            number=r["number"],
            set_id=r["set_id"],
            set_name=r["set_name"],
            set_series=r["set_series"],
            set_printed_total=r["set_printed_total"],
            set_release_date=r["set_release_date"],
            phash=r["phash"],
            dhash=r["dhash"],
            image_url_large=r["image_url_large"],
        )
    return out


def _modern_set_ids(cards: dict[str, CardLite]) -> set[str]:
    ids: set[str] = set(REPRINT_SET_IDS)
    for c in cards.values():
        if (c.set_series in MODERN_SERIES) or (c.set_release_date and c.set_release_date >= MODERN_RELEASE_FLOOR):
            ids.add(c.set_id)
    return ids


def load_catalog(cards_conn: sqlite3.Connection) -> Catalog:
    cards = _load_cards(cards_conn)
    by_name: dict[str, list[str]] = {}
    for cid, c in cards.items():
        if c.phash:
            by_name.setdefault(c.name_norm, []).append(cid)
    cat = Catalog(cards=cards, modern_set_ids=_modern_set_ids(cards), _by_name=by_name)
    return cat


def ensure_out_dir() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)


def card_brief(c: CardLite) -> dict:
    """Compact card dict for manifest/report records."""
    return {
        "id": c.id,
        "set_id": c.set_id,
        "set_name": c.set_name,
        "number": c.number,
        "set_printed_total": c.set_printed_total,
        "name": c.name,
        "set_release_date": c.set_release_date,
    }


# Re-exported for callers that need the project DB connection (with strip_accents
# registered) without importing app.db directly.
def cards_connection() -> sqlite3.Connection:
    from app.db.database import get_connection

    return get_connection()


def session_store_path() -> Path:
    from app.db.database import DB_DIR

    return DB_DIR / "session_store.db"
