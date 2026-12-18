"""Resolve the catalog ``Card`` behind an inventory row.

Used when creating a fresh eBay listing out of selected inventory rows: the row
carries a denormalized identity (name/set/number/language) but not a catalog id,
and reprints share number+set so the identity alone can be ambiguous. The scan
that produced the row usually already picked a specific card, so that id is
preferred; the denormalized identity is only a fallback.
"""

from __future__ import annotations

import logging

from app.db.database import get_connection as get_card_connection
from app.models.card import Card
from app.services import scan_preview_index
from app.services.store_exclusive import is_store_exclusive_url

logger = logging.getLogger(__name__)


def _stripped_number(card_number: str | None) -> str:
    """The bare collector number — import can store "123/198"; keep just "123"."""
    return (card_number or "").split("/")[0].strip()


def _card_by_id(card_id: str) -> Card | None:
    conn = get_card_connection()  # sets row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
    finally:
        conn.close()
    return Card.from_row(dict(row)) if row else None


def _match_by_identity(number: str, set_name: str, language: str, card_name: str | None) -> Card | None:
    """Resolve a Card from cards.db by number + set, with a hard language filter.

    Several products can tie on number+set (a normal promo and its store-exclusive
    twin). Store exclusives are demoted below normal variants and the cheapest of
    the remaining candidates wins, mirroring ``_match_card_from_aspects``.
    """
    if not number or not set_name:
        return None
    conn = get_card_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM cards WHERE number = ? AND set_name = ? COLLATE NOCASE",
            (number, set_name),
        ).fetchall()
    finally:
        conn.close()

    want = language or "en"
    rows = [dict(r) for r in rows if (r["language"] or "en") == want]
    if not rows:
        return None
    if len(rows) == 1:
        return Card.from_row(rows[0])

    # Optional name tie-break: keep candidates whose name matches the row, if any.
    if card_name:
        named = [r for r in rows if (r.get("name") or "").casefold() == card_name.casefold()]
        if named:
            rows = named

    non_excl = [r for r in rows if not is_store_exclusive_url(r.get("tcgplayer_url"))]
    candidates = non_excl or rows
    candidates.sort(key=lambda r: (r.get("tcgplayer_price_market") is None, r.get("tcgplayer_price_market") or 0.0))
    return Card.from_row(candidates[0])


def resolve_card_for_row(row: dict) -> tuple[Card | None, str]:
    """Resolve the catalog ``Card`` for one inventory row.

    Returns ``(card, source)`` where source is ``'scan'`` (the scan's chosen id),
    ``'identity'`` (number+set fallback), or ``'none'``.
    """
    number = _stripped_number(row.get("card_number"))
    storage = row.get("storage_location")

    if storage:
        card_id = scan_preview_index.get_listing_card_id(storage)
        if card_id:
            card = _card_by_id(card_id)
            if card is not None:
                # Guard against a scan id that belongs to a different card than the
                # row's denormalized number (e.g. a since-corrected match).
                if not number or card.number == number:
                    return card, "scan"
                logger.warning(
                    "Scan card %s (number %s) disagrees with row number %s; using identity fallback",
                    card_id,
                    card.number,
                    number,
                )

    card = _match_by_identity(number, row.get("set_name") or "", row.get("language") or "en", row.get("card_name"))
    if card is not None:
        return card, "identity"
    return None, "none"
