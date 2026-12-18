"""Card-database enrichment and persistent condition/aspects caches."""

from __future__ import annotations

import json
import logging

from app.db.database import get_connection
from app.models.card import Card
from app.services.cache_store import JsonCacheFile
from app.services.card_matching import (
    _build_inventory_lookup,
    _build_ptcgo_lookup,
    _build_set_name_list,
    match_listing_to_card,
)
from app.services.ebay_export import build_aspects

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Card-database enrichment helper
# ---------------------------------------------------------------------------


def _enrich_from_card_db(items: list[dict]) -> int:
    """Generate aspects from the card database for items with empty aspects.

    Uses the same matching logic as the health audit to find the card, then
    builds the full set of eBay item specifics from card data.  This fills
    aspects for items that neither the Inventory API nor the carry-forward
    step can cover.

    Returns the number of items enriched.
    """
    empty = [it for it in items if not (it.get("aspects") or {})]
    if not empty:
        return 0

    try:
        conn = get_connection()
    except Exception:
        logger.exception("Card-DB enrichment: cannot open DB (non-fatal)")
        return 0

    try:
        inv_lookup = _build_inventory_lookup()
        set_names = _build_set_name_list(conn)
        ptcgo_lookup = _build_ptcgo_lookup(conn)

        enriched = 0
        for item in empty:
            card_id, _method, finish = match_listing_to_card(
                item,
                conn,
                set_names,
                ptcgo_lookup,
                inv_lookup,
            )
            if not card_id:
                continue

            row = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
            if not row:
                continue

            d = dict(row)
            card = Card(
                id=d["id"],
                name=d["name"],
                name_en=d.get("name_en") or d["name"],
                number=d["number"],
                set_name=d["set_name"],
                set_id=d["set_id"],
                set_ptcgo_code=d.get("set_ptcgo_code") or "",
                set_series=d.get("set_series") or "",
                set_printed_total=d.get("set_printed_total"),
                rarity=d.get("rarity") or "",
                hp=d.get("hp") or "",
                types=json.loads(d["types"]) if d.get("types") else [],
                subtypes=json.loads(d["subtypes"]) if d.get("subtypes") else [],
                supertype=d.get("supertype") or "",
                artist=d.get("artist") or "",
                language=d.get("language") or "en",
            )

            finish = finish or "Normal"
            sku = item.get("sku", "")
            ideal = build_aspects(card, finish, sku)
            # build_aspects returns {key: [value]}, flatten to {key: value}
            flat: dict[str, str] = {}
            for k, v in ideal.items():
                if k == "Custom Label":
                    continue
                if v:
                    flat[k] = v[0]
            if flat:
                item["aspects"] = flat
                enriched += 1

        return enriched
    except Exception:
        logger.exception("Card-DB enrichment failed (non-fatal)")
        return 0
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Persistent condition cache
# ---------------------------------------------------------------------------

_CONDITION_CACHE_FILE = JsonCacheFile("condition_cache.json")
_MAX_CONDITION_FETCHES_PER_SYNC = 500

_ASPECTS_CACHE_FILE = JsonCacheFile("inventory_aspects_cache.json")


def _load_condition_cache() -> dict[str, str]:
    return _CONDITION_CACHE_FILE.load({})


def _save_condition_cache(cache: dict[str, str]) -> None:
    _CONDITION_CACHE_FILE.save(cache)


def _load_aspects_cache() -> dict[str, dict[str, str]]:
    return _ASPECTS_CACHE_FILE.load({})


def _save_aspects_cache(cache: dict[str, dict[str, str]]) -> None:
    _ASPECTS_CACHE_FILE.save(cache)


def update_aspects_cache(sku: str, aspects: dict[str, str]) -> None:
    """Persist successful aspect edits in the cache used by full syncs.

    A listing revise updates the main inventory cache immediately, but full
    sync enrichment reads this separate SKU-keyed cache first.  Leaving its old
    values here caused the next sync to resurrect pre-repair item specifics.
    """
    if not sku or not aspects:
        return
    cache = _load_aspects_cache()
    cache[sku] = {**cache.get(sku, {}), **aspects}
    _save_aspects_cache(cache)


def _normalize_card_number(num: str) -> str:
    """Normalize card number for matching: '059/086' and '59' both become '59'."""
    num = num.split("/")[0]
    try:
        return str(int(num))
    except ValueError:
        return num
