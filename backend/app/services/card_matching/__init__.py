"""
Card matching: map eBay listing titles/SKUs/aspects to card database IDs.

Provides a multi-strategy matching pipeline used by price audit,
listing health, and aspect audit services.
"""

from __future__ import annotations

import re
import sqlite3

# refactor-shim: re-export every name the old single-module card_matching
# exposed (including underscore-prefixed helpers) so existing imports and
# unittest.mock patch targets keep working unchanged.
from app.services.card_matching.lookups import (  # noqa: F401
    _JAPANESE_RE,
    _build_inventory_lookup,
    _build_ptcgo_lookup,
    _build_set_name_list,
    _match_card_from_aspects,
    _match_card_from_inventory,
    _pick_card_for_language,
    parse_card_id_from_sku,
)
from app.services.card_matching.set_resolution import (  # noqa: F401
    _HS_PREFIX_RE,
    _MCDONALDS_RE,
    _NON_SET_CODES,
    _SET_FROM_TITLE_ALIASES,
    _SET_NAME_ALIASES,
    _SET_PREFIX_RE,
    _SET_SUFFIX_RE,
    _normalize_set_name,
    _resolve_set_candidates,
    _set_resolution_tables,
    resolve_set_from_title,
)
from app.services.card_matching.title_strategies import (  # noqa: F401
    _ALPHA_NUM_RE,
    _DASH_TITLE_RE,
    _DOUBLE_DASH_RE,
    _FINISH_STRIP_RE,
    _NAME_SPLIT_RE,
    _NO_SET_DASH_RE,
    _NUM_RE,
    _PSA_TITLE_RE,
    _RARITY_SUFFIX_RE,
    _RARITY_WORD_RE,
    _SET_CODE_TRAIL_RE,
    _TITLE_SET_ALIASES,
    _TYPO_MAP,
    _YEAR_PREFIX_RE,
    _clean_candidate,
    _detect_finish_from_title,
    _fallback_by_set_id,
    _match_card_by_letter_number,
    _match_card_by_promo_number,
    _match_card_fallback,
    _match_card_from_title,
    _match_card_from_title_alias,
    _match_card_from_title_name_set,
    _name_variants,
    _pick_card_by_variant,
    _strip_accents,
    _try_number_in_set,
)

_FAN_ART_RE = re.compile(r"Fan Art|Gold Foil Fan|Custom Card|Proxy Card", re.IGNORECASE)


def match_listing_to_card(
    item: dict,
    conn: sqlite3.Connection,
    set_names: list[str],
    ptcgo_lookup: dict[str, list[str]],
    inv_lookup: dict[str, dict],
) -> tuple[str | None, str, str]:
    """Match an eBay listing to a card in the DB.

    Returns (card_id, match_method, finish).
    Reusable by other services that need card matching.
    """
    if _FAN_ART_RE.search(item.get("title", "")):
        return None, "", ""

    sku = item.get("sku", "")
    card_id = parse_card_id_from_sku(sku)
    method = "sku"
    finish = item.get("finish") or (item.get("aspects") or {}).get("Finish", "")

    if card_id is None:
        aspects = item.get("aspects", {})
        card_id = _match_card_from_aspects(aspects, conn)
        method = "aspects"

    if card_id is None:
        card_id, inv_finish = _match_card_from_inventory(
            item.get("item_id", ""), item.get("title", ""), inv_lookup, conn
        )
        if card_id:
            method = "inventory"
            if not finish and inv_finish:
                finish = inv_finish

    if card_id is None:
        title = item.get("title", "")
        card_id, title_finish = _match_card_from_title_name_set(title, conn, ptcgo_lookup)
        if card_id:
            method = "title_name_set"
            if not finish and title_finish:
                finish = title_finish

    if card_id is None:
        title = item.get("title", "")
        card_id, title_finish = _match_card_from_title(title, set_names, conn)
        if card_id:
            method = "title"
            if not finish and title_finish:
                finish = title_finish

    if card_id is None:
        title = item.get("title", "")
        card_id, title_finish = _match_card_from_title_alias(title, conn)
        if card_id:
            method = "title_alias"
            if not finish and title_finish:
                finish = title_finish

    if card_id is None:
        title = item.get("title", "")
        card_id, title_finish = _match_card_fallback(title, conn)
        if card_id:
            method = "fallback"
            if not finish and title_finish:
                finish = title_finish

    if card_id is None:
        title = item.get("title", "")
        card_id, title_finish = _match_card_by_promo_number(title, conn)
        if card_id:
            method = "promo_number"
            if not finish and title_finish:
                finish = title_finish

    if card_id is None:
        title = item.get("title", "")
        card_id, title_finish = _match_card_by_letter_number(title, conn)
        if card_id:
            method = "letter_number"
            if not finish and title_finish:
                finish = title_finish

    _GENERIC_FINISHES = {"Holo", "Holofoil", "Reverse Holo"}
    if card_id:
        title_finish = _detect_finish_from_title(item.get("title", ""))
        # A specific finish written in the title is the most reliable signal and
        # overrides a missing, generic, or conflicting stored finish — the eBay
        # "Finish" item-specific is frequently stale/wrong (e.g. a Master Ball
        # Holo card tagged "Poke Ball Holo"). Only keep the stored finish when
        # the title yields nothing more specific.
        if (title_finish and title_finish not in _GENERIC_FINISHES) or not finish:
            finish = title_finish

    return card_id, method if card_id else "", finish
