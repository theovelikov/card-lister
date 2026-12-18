"""Card search API endpoints."""

from __future__ import annotations

import asyncio
import unicodedata

from fastapi import APIRouter, Query

from app.db.database import get_db
from app.models.card import Card
from app.services.identification.hash_index import DEFAULT_EXCLUDED_SET_IDS
from app.services.languages import catalog_language

router = APIRouter(prefix="/api/cards", tags=["cards"])


def _normalize(text: str) -> str:
    """Normalize Unicode to NFKC for consistent Japanese/CJK matching."""
    return unicodedata.normalize("NFKC", text)


def _strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


@router.post("/rebuild-index")
async def rebuild_hash_index():
    """Rebuild the in-memory identification hash index from cards.db.

    Call after inserting new cards (e.g. scripts/pull_new_sets.py) so photo
    identification sees them without a restart. The rebuild is an atomic swap
    (see CardIdentifier.rebuild) and runs off the event loop — index loading
    is seconds of blocking sqlite work.
    """
    from app.services.identification import CardIdentifier

    inst = await asyncio.to_thread(CardIdentifier.rebuild)
    return {"status": "ok", "cards_indexed": len(inst._card_hashes)}


@router.get("/search", response_model=list[Card])
async def search_cards(
    q: str = Query(..., min_length=1, description="Search query (card name and/or set)"),
    limit: int = Query(20, ge=1, le=300, description="Max results"),
    language: str | None = Query(None, description="Filter by language: 'en', 'ja', or 'ch'"),
    game: str | None = Query(None, description="Filter by game: 'pokemon' or 'mtg'"),
):
    """Search cards by name and/or set name.

    Splits the query into tokens and requires each token to appear in
    either the card name, English name, set name, or English set name,
    so "Slaking Pal" matches Slaking from Paldean Fates, and "Pikachu"
    matches Japanese cards with name_en = "Pikachu".

    Results prioritize card-name matches over set-name-only matches,
    mainstream sets over starter/promo/deck sets, and newest sets first.
    """
    return await asyncio.to_thread(_search_cards, q, limit, language, game)


def _search_cards(q: str, limit: int, language: str | None, game: str | None) -> list[Card]:
    """Run the full-table SQLite search outside the asyncio event loop."""
    tokens = _normalize(q).split()
    if not tokens:
        return []

    # A card can be marked a language this game's catalog does not print (a
    # French Pokemon card, a Chinese Magic one). Filtering on it verbatim would
    # return an empty result set, so resolve it to the printing that exists.
    if language:
        language = catalog_language(language, game or "pokemon")

    # Trigram FTS handles the expensive substring matching for normal search
    # terms. One/two-character tokens cannot be represented as trigrams, so
    # retain them as narrow SQL filters after FTS has selected candidates.
    fts_tokens = [token for token in tokens if len(token) >= 3]
    short_tokens = [token for token in tokens if len(token) < 3]
    if fts_tokens:
        return _search_cards_fts(fts_tokens, short_tokens, limit, language, game)

    return _search_cards_legacy(tokens, limit, language, game)


def _search_cards_fts(
    fts_tokens: list[str],
    short_tokens: list[str],
    limit: int,
    language: str | None,
    game: str | None,
) -> list[Card]:
    match_query = " AND ".join(f'"{token.replace(chr(34), chr(34) * 2)}"' for token in fts_tokens)
    filters = ["cards_fts MATCH ?"]
    params: list[str | int] = [match_query]
    for token in short_tokens:
        pattern = f"%{_strip_accents(token)}%"
        filters.append(
            "(strip_accents(c.name) LIKE ? OR strip_accents(c.name_en) LIKE ? "
            "OR strip_accents(c.set_name) LIKE ? OR strip_accents(c.variant) LIKE ? OR c.number LIKE ?)"
        )
        params.extend([pattern, pattern, pattern, pattern, f"%{token}%"])
    if language:
        filters.append("c.language = ?")
        params.append(language)
    if game:
        filters.append("c.game = ?")
        params.append(game)

    first_pattern = f"%{_strip_accents(fts_tokens[0])}%"
    excluded_placeholders = ",".join("?" for _ in DEFAULT_EXCLUDED_SET_IDS)
    params.extend([first_pattern, first_pattern, *DEFAULT_EXCLUDED_SET_IDS, limit])
    with get_db() as conn:
        rows = conn.execute(
            # CROSS JOIN pins FTS as the outer loop. A regular JOIN lets
            # SQLite choose idx_cards_game first and probe FTS 500k+ times.
            "SELECT c.* FROM cards_fts CROSS JOIN cards c ON c.rowid = cards_fts.rowid "
            f"WHERE {' AND '.join(filters)} "
            "ORDER BY CASE WHEN strip_accents(c.name) LIKE ? OR strip_accents(c.name_en) LIKE ? THEN 0 ELSE 1 END, "
            f"CASE WHEN c.set_id IN ({excluded_placeholders}) THEN 1 ELSE 0 END, "
            "c.set_release_date DESC, c.name_en, c.name LIMIT ?",
            params,
        ).fetchall()
    return [Card.from_row(dict(row)) for row in rows]


def _search_cards_legacy(tokens: list[str], limit: int, language: str | None, game: str | None) -> list[Card]:
    """Fallback for searches made entirely of terms shorter than 3 characters."""

    conditions = []
    params: list[str | int] = []
    for token in tokens:
        pattern = f"%{_strip_accents(token)}%"
        # The variant field carries the blister/misc finish ("Cosmos Holo",
        # "Cracked Ice Holo"), which is how these reprints are distinguished, so
        # "Applin Cosmos" / "Charizard Cracked Ice" surface the blister version.
        # Tokens containing a digit also match the card number, so "Togekiss 085"
        # or "Togekiss 085/197" finds same-number reprints (blister/misc) that
        # would otherwise be buried past the result limit by the excluded-set sort.
        if any(ch.isdigit() for ch in token):
            conditions.append(
                "(strip_accents(name) LIKE ? OR strip_accents(name_en) LIKE ? "
                "OR strip_accents(set_name) LIKE ? OR strip_accents(variant) LIKE ? OR number LIKE ?)"
            )
            params.extend([pattern, pattern, pattern, pattern, f"%{token}%"])
        else:
            conditions.append(
                "(strip_accents(name) LIKE ? OR strip_accents(name_en) LIKE ? "
                "OR strip_accents(set_name) LIKE ? OR strip_accents(variant) LIKE ?)"
            )
            params.extend([pattern, pattern, pattern, pattern])

    if language:
        conditions.append("language = ?")
        params.append(language)

    if game:
        conditions.append("game = ?")
        params.append(game)

    where_clause = " AND ".join(conditions)

    first_token_pattern = f"%{_strip_accents(tokens[0])}%"
    name_match_params = [first_token_pattern, first_token_pattern]

    excluded_placeholders = ",".join("?" for _ in DEFAULT_EXCLUDED_SET_IDS)
    excluded_params = list(DEFAULT_EXCLUDED_SET_IDS)

    all_params = params + name_match_params + excluded_params + [limit]

    with get_db() as conn:
        rows = conn.execute(
            f"SELECT * FROM cards WHERE {where_clause} "
            "ORDER BY "
            "  CASE WHEN strip_accents(name) LIKE ? OR strip_accents(name_en) LIKE ? THEN 0 ELSE 1 END, "
            f"  CASE WHEN set_id IN ({excluded_placeholders}) THEN 1 ELSE 0 END, "
            "  set_release_date DESC, "
            "  name_en, name "
            "LIMIT ?",
            all_params,
        ).fetchall()

    return [Card.from_row(dict(row)) for row in rows]


@router.get("/sets")
async def list_sets(
    language: str | None = Query(None, description="Filter by language: 'en', 'ja', or 'ch'"),
    game: str | None = Query(None, description="Filter by game: 'pokemon' or 'mtg'"),
):
    """Return all distinct sets in the card database, most recent first."""
    return await asyncio.to_thread(_list_sets, language, game)


def _list_sets(language: str | None, game: str | None) -> list[dict]:
    """Run set aggregation and row materialization outside the event loop."""
    filters: list[str] = []
    params: list[str] = []
    if language:
        filters.append("language = ?")
        params.append(language)
    if game:
        filters.append("game = ?")
        params.append(game)
    where = f"WHERE {' AND '.join(filters)} " if filters else ""
    query = (
        "SELECT DISTINCT set_id, set_name, set_series, "
        "set_release_date, set_symbol_url "
        f"FROM cards {where}ORDER BY set_release_date DESC, set_name"
    )

    with get_db() as conn:
        rows = conn.execute(query, params).fetchall()
    return [
        {
            "set_id": r["set_id"],
            "set_name": r["set_name"],
            "set_series": r["set_series"],
            "release_date": r["set_release_date"],
            "set_symbol_url": r["set_symbol_url"],
        }
        for r in rows
    ]
