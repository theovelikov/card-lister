"""What Card Kingdom would pay for the Magic cards we already have listed on eBay.

The Review-side buylist flow (``CardkingdomPreflightModal``) prices cards coming
out of a scan session. This prices the other direction: every Magic card sitting
in ``inventory`` against a live eBay listing, so a standing shelf can be swept
for the cards Card Kingdom happens to be paying well on today.

The verdict is benchmarked on TCGplayer market price, not on the eBay ask -- a
buylist offer is a percentage of a card's real value, and that percentage is the
number that decides whether the sale is worth making. The eBay price, listing
age and view count ride along as context.

Buy rate, the store-credit bonus and the cutoff thresholds are all display math
over these numbers, so they stay on the client; this module reports raw dollars.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import UTC, datetime
from typing import Any

from app.db import cardkingdom_queue_db, inventory_db, metrics_db
from app.db.database import get_connection as get_card_connection
from app.models.card import Card, EbayListingItem, StorageAssignment, select_priced_variant
from app.services import scan_preview_index
from app.services.cache_store import JsonCacheFile
from app.services.cardkingdom_buylist import validate as validate_buylist
from app.services.cardkingdom_conditions import cash_offer
from app.services.ebay_inventory_cache import load_cache, sellable_items
from app.services.price_enrichment import enrich_cards

logger = logging.getLogger(__name__)


def _cache_file() -> JsonCacheFile:
    """Where the last scan lives.

    Under pytest this is a separate file. A scan test writing its two-card
    fixture over the real cache leaves the buylist page showing those two cards
    as if they were the shelf -- the same hazard the eBay inventory cache guards
    against in ebay_inventory_cache.store. Same path for reads and writes, so
    save-then-load tests still work.
    """
    name = "cardkingdom_offers_cache"
    suffix = ".pytest.json" if "PYTEST_CURRENT_TEST" in os.environ else ".json"
    return JsonCacheFile(f"{name}{suffix}")


# Card Kingdom's buylist and its CSV importer are English-Magic only.
_LANGUAGE = "en"

# SQLite caps a compound query's variables; 400 triples = 1200 bindings.
_TRIPLE_BATCH = 400
_ID_BATCH = 500


# ---------------------------------------------------------------------------
# Resolving inventory rows to Magic printings
# ---------------------------------------------------------------------------


def _bare_number(card_number: str | None) -> str:
    """The collector number alone -- imported rows can carry "123/198"."""
    return (card_number or "").split("/")[0].strip()


def _cards_by_id(conn, card_ids: list[str]) -> dict[str, Card]:
    found: dict[str, Card] = {}
    for start in range(0, len(card_ids), _ID_BATCH):
        batch = card_ids[start : start + _ID_BATCH]
        placeholders = ",".join("?" for _ in batch)
        for row in conn.execute(f"SELECT * FROM cards WHERE id IN ({placeholders})", batch):
            found[row["id"]] = Card.from_row(dict(row))
    return found


def _mtg_cards_by_identity(conn, triples: list[tuple[str, str, str]]) -> dict[tuple[str, str, str], Card]:
    """Batch-resolve ``(number, set_name, language)`` triples to Magic printings.

    Restricted to ``game='mtg'``, which is what makes this the game filter as
    well as the lookup: a Pokemon row's identity simply finds nothing. Keys come
    back set-name-casefolded, mirroring the ``COLLATE NOCASE`` that
    ``inventory_card_resolution._match_by_identity`` uses.
    """
    found: dict[tuple[str, str, str], Card] = {}
    for start in range(0, len(triples), _TRIPLE_BATCH):
        batch = triples[start : start + _TRIPLE_BATCH]
        values = ",".join("(?,?,?)" for _ in batch)
        rows = conn.execute(
            f"""SELECT * FROM cards
                WHERE game = 'mtg' AND (number, set_name, language) IN ({values})""",
            [value for triple in batch for value in triple],
        ).fetchall()
        for row in rows:
            key = (row["number"], (row["set_name"] or "").casefold(), row["language"] or _LANGUAGE)
            # Reprints can tie on number+set; keep the cheapest, as the
            # single-row resolver does.
            existing = found.get(key)
            if existing is None or (row["tcgplayer_price_market"] or 0.0) < (existing.tcgplayer_price_market or 0.0):
                found[key] = Card.from_row(dict(row))
    return found


def resolve_mtg_rows(rows: list[dict]) -> list[tuple[dict, Card]]:
    """Pair each Magic inventory row with its printing, batched.

    The per-row ``inventory_card_resolution.resolve_card_for_row`` opens two
    connections per call, which costs ~110 s across a full shelf. This does the
    same two lookups -- the scan's chosen card id first, the denormalized
    identity as fallback -- in a handful of batched queries instead.
    """
    scan_index = scan_preview_index.get_index()

    scan_ids: dict[str, str] = {}
    triples: set[tuple[str, str, str]] = set()
    for row in rows:
        number = _bare_number(row.get("card_number"))
        storage = row.get("storage_location")
        entry = scan_index.get(storage) if storage else None
        if entry:
            scan_ids[storage] = entry[1]
        if number and row.get("set_name"):
            triples.add((number, row["set_name"], row.get("language") or _LANGUAGE))

    conn = get_card_connection()
    try:
        by_id = _cards_by_id(conn, sorted(set(scan_ids.values())))
        by_identity = _mtg_cards_by_identity(conn, sorted(triples))
    finally:
        conn.close()

    resolved: list[tuple[dict, Card]] = []
    for row in rows:
        number = _bare_number(row.get("card_number"))
        card = by_id.get(scan_ids.get(row.get("storage_location") or "", ""))
        # A scan id that disagrees with the row's own number belongs to a since-
        # corrected match; fall back to the identity rather than trust it.
        if card is not None and (card.game != "mtg" or (number and card.number != number)):
            card = None
        if card is None:
            card = by_identity.get((number, (row.get("set_name") or "").casefold(), row.get("language") or _LANGUAGE))
        if card is not None and card.game == "mtg":
            resolved.append((row, card))
    return resolved


def _storage_assignment(storage_location: str) -> StorageAssignment | None:
    """Split "MTG1-2-9" back into its label and slot number.

    Round-trips ``ebay_export``'s ``f"{locationLabel}-{position}"``. Getting this
    right is what makes a card queued from here share a ``queue_key`` with the
    same card queued from Review, instead of landing on the queue twice.
    """
    label, _, position = (storage_location or "").rpartition("-")
    if not label or not position.isdigit():
        return None
    return StorageAssignment(locationLabel=label, position=int(position))


def listing_item_for_row(row: dict, card: Card) -> EbayListingItem:
    """One physical copy, shaped the way the buylist and CSV exporters expect."""
    storage_location = row.get("storage_location") or ""
    return EbayListingItem(
        card=card,
        finish=row.get("finish") or "Non-Foil",
        condition=row.get("condition") or "NM",
        quantity=1,
        custom_label=storage_location,
        storage=_storage_assignment(storage_location),
        language=row.get("language") or _LANGUAGE,
    )


def sellable_mtg_rows() -> list[tuple[dict, Card]]:
    """Every English Magic copy currently live on eBay, with its printing."""
    candidates = [
        row
        for row in inventory_db.get_all_locations(status="available")
        if row.get("ebay_item_id") and (row.get("language") or _LANGUAGE) == _LANGUAGE
    ]
    return resolve_mtg_rows(candidates)


# ---------------------------------------------------------------------------
# Listing context (price, age, demand)
# ---------------------------------------------------------------------------


def _listing_context() -> dict[str, dict[str, Any]]:
    """Per-listing eBay price, age and traffic, keyed by eBay item id."""
    context: dict[str, dict[str, Any]] = {}

    cached = load_cache()
    if cached:
        now = datetime.now(UTC)
        for entry in sellable_items(cached):
            item_id = entry.get("item_id")
            if not item_id:
                continue
            days_listed = None
            start_time = entry.get("start_time")
            if start_time:
                try:
                    started = datetime.fromisoformat(str(start_time).replace("Z", "+00:00"))
                    days_listed = (now - started).days
                except ValueError:
                    pass
            context[item_id] = {
                "ebay_price": entry.get("price"),
                "ebay_title": entry.get("title"),
                "days_listed": days_listed,
                "views": None,
                "watchers": None,
            }

    try:
        for item_id, metrics in metrics_db.get_latest_per_item().items():
            entry = context.get(item_id)
            if entry is not None:
                entry["views"] = metrics.get("win_views")
                entry["watchers"] = metrics.get("win_watchers")
    except Exception:
        logger.warning("Could not read listing metrics for the buylist scan", exc_info=True)

    return context


# ---------------------------------------------------------------------------
# The scan
# ---------------------------------------------------------------------------


def cash_offer_for(item: EbayListingItem, verdict: dict[str, Any]) -> float | None:
    """What Card Kingdom pays for one copy, given their verdict on it.

    Shared with the sell flow so the number quoted on an order is the same one
    the scan showed -- the condition schedule keys off the finish and the
    edition, which both live on opposite sides of that pairing.
    """
    nm_buy_price = verdict.get("buy_price")
    if not nm_buy_price or not verdict.get("accepted_quantity"):
        return None
    return cash_offer(
        nm_buy_price,
        item.condition,
        foil=item.finish.strip().lower() in {"foil", "etched"},
        edition=verdict.get("cardkingdom_edition") or "",
    )


def _market_price(card: Card, finish: str) -> float | None:
    variant = select_priced_variant(card.tcgplayer_prices, finish)
    if variant is not None and variant.market is not None:
        return variant.market
    return card.tcgplayer_price_market


def run_cardkingdom_offer_scan(force_enrich: bool = False) -> dict:
    """Price every eBay-listed Magic card against Card Kingdom's live buylist.

    ``force_enrich`` re-pulls TCGplayer prices instead of honouring the 24 h
    per-set freshness window. That fans out one TCGCSV fetch per Magic set, so
    it is off by default and belongs behind an explicit user action.
    """
    started = time.time()
    pairs = sellable_mtg_rows()
    if not pairs:
        return _empty_result()

    enrich_cards(list({card.id for _, card in pairs}), force=force_enrich)

    # Re-read the freshly enriched prices; the Card objects predate the refresh.
    conn = get_card_connection()
    try:
        priced = _cards_by_id(conn, sorted({card.id for _, card in pairs}))
    finally:
        conn.close()
    pairs = [(row, priced.get(card.id, card)) for row, card in pairs]

    items = [listing_item_for_row(row, card) for row, card in pairs]
    validation = validate_buylist(items)
    context = _listing_context()
    queued_keys = {row["queue_key"] for row in cardkingdom_queue_db.list_items()}

    results = []
    for (row, card), item, verdict in zip(pairs, items, validation["results"], strict=True):
        ck_cash = cash_offer_for(item, verdict)
        listing = context.get(row.get("ebay_item_id") or "", {})
        results.append(
            {
                "storage_location": row.get("storage_location"),
                "item_id": row.get("ebay_item_id"),
                "card_id": card.id,
                "card_name": card.display_name,
                "set_name": card.display_set_name,
                "card_number": card.display_number,
                "finish": item.finish,
                "condition": item.condition,
                "image_url": card.image_url_small or row.get("image_url"),
                "ck_status": verdict.get("status"),
                "ck_match_method": verdict.get("match_method"),
                "ck_nm_buy_price": verdict.get("buy_price"),
                "ck_cash": ck_cash,
                "ck_variation": verdict.get("variation") or "",
                "ck_product_url": _product_url(verdict.get("product_url")),
                "ck_edition": verdict.get("cardkingdom_edition"),
                "market_price": _market_price(card, item.finish),
                "tcgplayer_url": card.tcgplayer_url,
                "ebay_price": listing.get("ebay_price"),
                "days_listed": listing.get("days_listed"),
                "views": listing.get("views"),
                "watchers": listing.get("watchers"),
                "queued": cardkingdom_queue_db.queue_key(item.model_dump()) in queued_keys,
            }
        )

    result = {
        **_totals(results),
        "catalog_created_at": validation.get("catalog_created_at"),
        "scan_duration_seconds": round(time.time() - started, 1),
        "scanned_at": time.time(),
        "scanned_at_iso": datetime.now(UTC).isoformat(),
        "items": results,
    }
    _cache_file().save(result)
    return result


def _product_url(path: str | None) -> str | None:
    """Card Kingdom returns product paths relative to its own base URL."""
    if not path:
        return None
    return path if path.startswith("http") else f"https://www.cardkingdom.com/{path.lstrip('/')}"


def _totals(items: list[dict]) -> dict:
    buying = [item for item in items if item.get("ck_cash")]
    return {
        "total_scanned": len(items),
        "total_buying": len(buying),
        "total_unmatched": sum(1 for item in items if item.get("ck_status") in {"unmatched", "ambiguous"}),
        "total_queued": sum(1 for item in items if item.get("queued")),
        "ck_cash_total": round(sum(item["ck_cash"] for item in buying), 2),
        "market_total": round(sum(item.get("market_price") or 0.0 for item in buying), 2),
    }


def _empty_result() -> dict:
    return {
        "total_scanned": 0,
        "total_buying": 0,
        "total_unmatched": 0,
        "total_queued": 0,
        "ck_cash_total": 0.0,
        "market_total": 0.0,
        "catalog_created_at": None,
        "scan_duration_seconds": 0.0,
        "scanned_at": time.time(),
        "scanned_at_iso": datetime.now(UTC).isoformat(),
        "items": [],
    }


# ---------------------------------------------------------------------------
# Cached result
# ---------------------------------------------------------------------------


def load_cached_offers() -> dict | None:
    """The last scan, with copies that have since sold or been queued refreshed.

    A cached scan is shown on page mount without re-running, so a card sold in
    the meantime would otherwise linger. Rather than re-scan, drop rows whose
    slot is no longer available and restamp ``queued`` from the live queue.
    """
    cached = _cache_file().load()
    if cached is None:
        return None

    available = {
        row["storage_location"] for row in inventory_db.get_all_locations(status="available") if row.get("ebay_item_id")
    }
    queued_slots = {row["storage_label"] for row in cardkingdom_queue_db.list_items() if row.get("storage_label")}

    remaining = []
    for item in cached.get("items", []):
        slot = item.get("storage_location")
        if slot not in available:
            continue
        label, _, position = (slot or "").rpartition("-")
        item["queued"] = f"{label} #{position}" in queued_slots
        remaining.append(item)

    cached["items"] = remaining
    cached.update(_totals(remaining))
    return cached


def invalidate_cached_offers() -> None:
    _cache_file().delete()
