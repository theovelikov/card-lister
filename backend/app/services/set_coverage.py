"""Set coverage audit — per-set "how many cards do I have listed vs how many
exist" for a chosen finish scope (default reverse holo).

The denominator for a set is the number of distinct catalog cards in that set
that actually have the scoped finish's printing (e.g. for ``reverse_holo``, the
cards whose TCGplayer data lists a "Reverse Holofoil" subtype). The numerator is
the number of those cards the user currently has live on eBay.

"Live on eBay" = an available inventory row whose ``ebay_item_id`` is present in
the active-listings cache (the same liveness gate the Performance dashboard
uses). Listings that can't be matched back to a catalog set in the chosen scope
(notably English-named Japanese sets under the English catalog) are surfaced as
``unmatched_listings`` rather than silently dropped.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time

from app.db.database import get_connection as get_card_connection
from app.db.inventory_db import get_inventory_db
from app.models.card import CardPrices, finish_to_variant_key
from app.services.cache_store import JsonCacheFile
from app.services.card_matching.set_resolution import _normalize_set_name
from app.services.ebay_inventory_cache import load_cache, sellable_items

logger = logging.getLogger(__name__)

# Which CardPrices field(s) prove a card has a given finish's printing. ``None``
# means "any priced variant" (the "all" scope). Reverse holo intentionally uses
# only the plain mass-printed reverse holofoil — pokeball/masterball/cosmos
# reverse holos are special pulls that exist for a handful of cards and would
# inflate the denominator. Widen the tuple here if that ever changes.
SCOPE_FIELDS: dict[str, tuple[str, ...] | None] = {
    "reverse_holo": ("reverse_holofoil",),
    "holo": ("holofoil",),
    "normal": ("normal",),
    "all": None,
}

# Inventory finish field-key -> audited scope bucket. Only the three plain
# finishes map to a UI scope; special variants ("poke_ball_reverse_holofoil",
# first editions, …) fall through to None and so only count under "all".
_FIELD_TO_SCOPE: dict[str, str] = {
    "reverse_holofoil": "reverse_holo",
    "holofoil": "holo",
    "normal": "normal",
}


def _norm_number(raw: str | None) -> str:
    """Normalize a card number for matching across inventory and catalog.

    Strips any "/total" suffix, leading zeros, and case so "025/102", "025" and
    "25" all collapse to "25"; alpha codes ("TG12") fall back to lowercase.
    """
    if not raw:
        return ""
    num = raw.split("/", 1)[0].strip().lower()
    return num.lstrip("0") or ("0" if num else "")


def _finish_to_scope(finish: str | None) -> str | None:
    """Map an inventory finish string to a UI scope bucket, or None."""
    if not finish:
        return None
    return _FIELD_TO_SCOPE.get(finish_to_variant_key(finish))


def _card_sort_key(number: str) -> list:
    """Numeric-aware sort key so "2" < "10" < "TG12" (not lexical "10" < "2").

    Splits a card number into digit/non-digit runs; digit runs sort as ints.
    """
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", (number or "").lower()) if p]


def _card_in_scope(prices: CardPrices, scope: str) -> bool:
    """Whether a card's TCGplayer prices indicate the scoped finish exists."""
    fields = SCOPE_FIELDS.get(scope)
    if fields is None:  # "all" -> any priced variant present
        return bool(prices.model_dump(exclude_none=True))
    return any(getattr(prices, f, None) is not None for f in fields)


def _catalog_by_set(scope: str, language: str) -> dict[str, dict]:
    """Per-set metadata + the set of normalized card numbers in scope.

    Grouped by ``set_name`` (~1:1 with ``set_id`` in the English catalog, and
    inventory only carries the display name), so the numerator can join on it.
    """
    with get_card_connection() as conn:
        rows = conn.execute(
            "SELECT set_id, set_name, set_series, set_release_date, set_symbol_url, "
            "       number, tcgplayer_prices_json "
            "FROM cards WHERE language = ?",
            (language,),
        ).fetchall()

    by_set: dict[str, dict] = {}
    for row in rows:
        raw_prices = row["tcgplayer_prices_json"]
        if not raw_prices:
            continue
        try:
            prices = CardPrices.from_tcgcsv(json.loads(raw_prices))
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if not _card_in_scope(prices, scope):
            continue
        num = _norm_number(row["number"])
        if not num:
            continue
        entry = by_set.get(row["set_name"])
        if entry is None:
            entry = {
                "set_id": row["set_id"],
                "set_name": row["set_name"],
                "set_series": row["set_series"],
                "release_date": row["set_release_date"],
                "set_symbol_url": row["set_symbol_url"] or None,
                "scope_numbers": set(),
            }
            by_set[row["set_name"]] = entry
        entry["scope_numbers"].add(num)
    return by_set


def _active_item_ids() -> set[str]:
    cached = load_cache()
    if not cached:
        return set()
    # Coverage counts a card as "listed" only if it has a live, in-stock listing —
    # a sold/shipped copy no longer covers the set. sellable_items adds the stock
    # gate (cache qty + local-DB available counts) to the Active-status gate.
    return {it.get("item_id") for it in sellable_items(cached) if it.get("item_id")}


def build_set_coverage(scope: str = "reverse_holo", language: str = "en") -> dict:
    """Compute per-set listed-vs-total coverage for the given finish scope."""
    if scope not in SCOPE_FIELDS:
        scope = "reverse_holo"

    catalog = _catalog_by_set(scope, language)
    active_ids = _active_item_ids()
    scope_filtered = scope != "all"

    listed_numbers: dict[str, set[str]] = {}
    physical_copies: dict[str, int] = {}
    unmatched_ids: set[str] = set()

    with get_inventory_db() as conn:
        inv_rows = conn.execute(
            "SELECT ebay_item_id, set_name, card_number, finish "
            "FROM inventory WHERE ebay_item_id != '' AND status = 'available'"
        ).fetchall()

    for row in inv_rows:
        item_id = row["ebay_item_id"]
        if item_id not in active_ids:
            continue  # not actually live on eBay
        if scope_filtered and _finish_to_scope(row["finish"]) != scope:
            continue  # a different finish than the one being audited

        raw_set = row["set_name"] or ""
        entry = catalog.get(raw_set) or catalog.get(_normalize_set_name(raw_set))
        if entry is None:
            unmatched_ids.add(item_id)
            continue

        # Key by the catalog's set name (not the inventory's) so sets matched
        # via _normalize_set_name still line up with the assembly loop below.
        key = entry["set_name"]
        num = _norm_number(row["card_number"])
        if num and num in entry["scope_numbers"]:
            listed_numbers.setdefault(key, set()).add(num)
            physical_copies[key] = physical_copies.get(key, 0) + 1
        else:
            unmatched_ids.add(item_id)

    sets: list[dict] = []
    for name, entry in catalog.items():
        total = len(entry["scope_numbers"])
        if total == 0:
            continue
        listed = len(listed_numbers.get(name, ()))
        sets.append(
            {
                "set_id": entry["set_id"],
                "set_name": entry["set_name"],
                "set_series": entry["set_series"],
                "release_date": entry["release_date"],
                "set_symbol_url": entry["set_symbol_url"],
                "listed_count": listed,
                "total_in_set": total,
                "missing_count": max(total - listed, 0),
                "completion_pct": round(listed / total * 100, 1) if total else 0.0,
                "physical_copies": physical_copies.get(name, 0),
            }
        )

    listed_cards = sum(s["listed_count"] for s in sets)
    total_cards = sum(s["total_in_set"] for s in sets)
    result = {
        "computed_at": int(time.time()),
        "scope": scope,
        "language": language,
        "summary": {
            "sets_total": len(sets),
            "sets_started": sum(1 for s in sets if s["listed_count"] > 0),
            "listed_cards": listed_cards,
            "total_cards": total_cards,
            "completion_pct": round(listed_cards / total_cards * 100, 1) if total_cards else 0.0,
            "unmatched_listings": len(unmatched_ids),
        },
        "sets": sets,
    }
    _cache_file(scope, language).save(result)
    return result


# ---------------------------------------------------------------------------
# Per-set detail (every in-scope card + listed status, for the drill-in grid)
# ---------------------------------------------------------------------------


def build_set_detail(set_id: str, scope: str = "reverse_holo", language: str = "en") -> dict | None:
    """Every in-scope card in one set with its image and live-eBay listed status.

    Returns ``None`` (→ 404) when the set has no cards in the catalog. The
    numerator mirrors ``build_set_coverage`` exactly so the modal's listed/total
    counts agree with the row the user clicked.
    """
    if scope not in SCOPE_FIELDS:
        scope = "reverse_holo"

    with get_card_connection() as conn:
        rows = conn.execute(
            "SELECT number, name, rarity, image_url_small, image_url_large, tcgplayer_prices_json, "
            "       set_name, set_series, set_release_date, set_symbol_url "
            "FROM cards WHERE set_id = ? AND language = ?",
            (set_id, language),
        ).fetchall()
    if not rows:
        return None

    set_name = rows[0]["set_name"]
    set_series = rows[0]["set_series"]
    release_date = rows[0]["set_release_date"]
    set_symbol_url = rows[0]["set_symbol_url"] or None

    cards: list[dict] = []
    scope_numbers: set[str] = set()
    for row in rows:
        raw_prices = row["tcgplayer_prices_json"]
        if not raw_prices:
            continue
        try:
            prices = CardPrices.from_tcgcsv(json.loads(raw_prices))
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if not _card_in_scope(prices, scope):
            continue
        num = _norm_number(row["number"])
        if not num:
            continue
        scope_numbers.add(num)
        cards.append(
            {
                "number": row["number"],
                "norm_number": num,
                "name": row["name"],
                "rarity": row["rarity"],
                "image_url_small": row["image_url_small"],
                "image_url_large": row["image_url_large"],
            }
        )

    # Per-card live listings, scoped + matched the same way as the coverage count.
    active_ids = _active_item_ids()
    scope_filtered = scope != "all"
    listings_by_num: dict[str, list[str]] = {}
    with get_inventory_db() as conn:
        inv_rows = conn.execute(
            "SELECT ebay_item_id, set_name, card_number, finish "
            "FROM inventory WHERE ebay_item_id != '' AND status = 'available'"
        ).fetchall()
    for row in inv_rows:
        item_id = row["ebay_item_id"]
        if item_id not in active_ids:
            continue
        if scope_filtered and _finish_to_scope(row["finish"]) != scope:
            continue
        raw_set = row["set_name"] or ""
        if raw_set != set_name and _normalize_set_name(raw_set) != set_name:
            continue
        num = _norm_number(row["card_number"])
        if num in scope_numbers:
            listings_by_num.setdefault(num, []).append(item_id)

    listed_count = 0
    out_cards: list[dict] = []
    for card in sorted(cards, key=lambda c: _card_sort_key(c["number"])):
        ids = listings_by_num.get(card["norm_number"], [])
        if ids:
            listed_count += 1
        out_cards.append(
            {
                "number": card["number"],
                "name": card["name"],
                "rarity": card["rarity"],
                "image_url_small": card["image_url_small"],
                "image_url_large": card["image_url_large"],
                "listed": bool(ids),
                "ebay_item_id": ids[0] if ids else None,
                "listing_count": len(ids),
            }
        )

    total = len(out_cards)
    return {
        "set_id": set_id,
        "set_name": set_name,
        "set_series": set_series,
        "release_date": release_date,
        "set_symbol_url": set_symbol_url,
        "scope": scope,
        "language": language,
        "summary": {
            "listed_count": listed_count,
            "total_in_set": total,
            "missing_count": max(total - listed_count, 0),
            "completion_pct": round(listed_count / total * 100, 1) if total else 0.0,
        },
        "cards": out_cards,
    }


# ---------------------------------------------------------------------------
# Cache (mirrors portfolio_analytics: per-scope JSON file + single-flight thread)
# ---------------------------------------------------------------------------


def _cache_file(scope: str, language: str) -> JsonCacheFile:
    return JsonCacheFile(f"set_coverage_{scope}_{language}.json")


def load_cached_set_coverage(scope: str = "reverse_holo", language: str = "en") -> dict | None:
    return _cache_file(scope, language).load()


_rebuild_lock = threading.Lock()


def rebuild_set_coverage_async(
    scope: str = "reverse_holo", language: str = "en", max_age_hours: float | None = None
) -> bool:
    """Rebuild the cached coverage payload on a background daemon thread.

    Single-flight; also skipped while the cache is newer than ``max_age_hours``.
    Returns True if a rebuild actually started.
    """
    if max_age_hours is not None:
        cached = load_cached_set_coverage(scope, language)
        computed_at = (cached or {}).get("computed_at")
        if computed_at and (time.time() - computed_at) / 3600 < max_age_hours:
            return False
    if not _rebuild_lock.acquire(blocking=False):
        return False

    def _run() -> None:
        try:
            build_set_coverage(scope, language)  # writes its own cache file
            logger.info("Background set-coverage rebuild complete (%s/%s)", scope, language)
        except Exception as e:
            logger.warning("Background set-coverage rebuild failed: %s", e)
        finally:
            _rebuild_lock.release()

    threading.Thread(target=_run, daemon=True, name="set-coverage-rebuild").start()
    return True
