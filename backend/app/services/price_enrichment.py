"""
On-demand, cache-aware price enrichment for identified cards.

Fetches TCGPlayer prices from TCGCSV (tcgcsv.com) in set-level batches and
caches them in the local SQLite database.

Strategy:
  - Prices are considered fresh if the set was fetched within price_cache_hours.
  - set_price_cache table tracks the last fetch time per set_id.
  - When a set is stale, ALL cards in that set are re-priced in one TCGCSV
    request pair (products + prices) -- no per-card API calls.
  - 500 identified cards across 10 sets = 20 TCGCSV requests max (10x products
    + 10x prices), regardless of how many cards each set contains.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from typing import TypedDict

from app.config import settings
from app.db.database import get_connection
from app.models.card import Card, EbayExportSettings, select_priced_variant
from app.services.tcgcsv_api import (
    MTG_CATEGORY_ID,
    POKEMON_JP_CATEGORY_ID,
    SetPriceIndex,
    fetch_set_price_index,
    find_group_id,
    find_jp_group_id,
    find_mtg_group_id,
    find_secondary_group_ids,
    product_id_from_url,
)

logger = logging.getLogger(__name__)

# Multiple UI surfaces can ask for enrichment at the same time (for example the
# identification batcher and the Review page mount). Serialize the stale check,
# fetch, and cache write so the follower observes the first request's fresh cache
# instead of launching an identical TCGCSV fan-out.
_enrichment_lock = threading.Lock()

# Catch-all / productId-keyed sets: many genuinely distinct products share a
# normalized number, so per-(set, number) SKU finish backfill would inject a
# sibling product's price (e.g. a foreign "Cosmos Holofoil" leaking onto a plain
# Cosmos Holo card). For these sets each card already pins one TCGCSV product, so
# we skip the backfill entirely. Mirrors
# scripts.cardbuild.set_metadata.PRODUCTID_KEYED_SET_IDS (kept in sync by a test).
PRODUCTID_KEYED_SET_IDS = frozenset({"ble", "dke", "mcap", "ppsc", "tcgc"})

# Subtype prefixes whose pinned product must NOT collapse the card to a
# single-product view — see _resolve_price_entry for why each is listed.
_AGGREGATE_PINNED_PREFIXES = ("Prerelease", "Peelable Ditto")


class PriceData(TypedDict, total=False):
    market: float | None
    low: float | None
    mid: float | None
    high: float | None
    url: str | None
    prices: dict | None
    updated_at: str | None


def _is_set_fresh(set_id: str, conn) -> bool:
    """Return True if this set's prices were fetched within the staleness window."""
    row = conn.execute("SELECT updated_at FROM set_price_cache WHERE set_id = ?", (set_id,)).fetchone()
    if not row:
        return False
    try:
        ts = datetime.fromisoformat(row["updated_at"])
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        return datetime.now(UTC) - ts < timedelta(hours=settings.price_cache_hours)
    except (ValueError, TypeError):
        return False


def _mark_set_updated(set_id: str, conn):
    """Record that this set's prices were just refreshed."""
    now = datetime.now(UTC).isoformat()
    conn.execute(
        "INSERT OR REPLACE INTO set_price_cache (set_id, updated_at) VALUES (?, ?)",
        (set_id, now),
    )


def _update_db_prices(card_id: str, price: PriceData, conn):
    """Write price data for one card to the database."""
    now = datetime.now(UTC).isoformat()
    conn.execute(
        """UPDATE cards SET
            tcgplayer_url = ?,
            tcgplayer_price_market = ?,
            tcgplayer_price_low = ?,
            tcgplayer_price_mid = ?,
            tcgplayer_price_high = ?,
            tcgplayer_prices_json = ?,
            tcgplayer_updated_at = ?
        WHERE id = ?""",
        (
            price.get("url"),
            price.get("market"),
            price.get("low"),
            price.get("mid"),
            price.get("high"),
            json.dumps(price["prices"]) if price.get("prices") else None,
            price.get("updated_at") or now,
            card_id,
        ),
    )


def _read_card_metadata(card_ids: list[str], conn) -> dict[str, dict]:
    """
    Read set_id, number, and current prices for each card from the DB.

    Returns {card_id: {set_id, set_name, number, market, low, mid, high, url}}.
    """
    if not card_ids:
        return {}
    placeholders = ",".join("?" for _ in card_ids)
    rows = conn.execute(
        f"""SELECT id, set_id, set_name, number, language, game,
                   tcgplayer_url, tcgplayer_price_market, tcgplayer_price_low,
                   tcgplayer_price_mid, tcgplayer_price_high, tcgplayer_prices_json
            FROM cards WHERE id IN ({placeholders})""",
        card_ids,
    ).fetchall()

    result = {}
    for row in rows:
        prices_json = None
        # sqlite3.Row: bare `in` scans values, so membership must use keys()
        row_columns = row.keys()
        if row["tcgplayer_prices_json"]:
            with contextlib.suppress(json.JSONDecodeError, TypeError):
                prices_json = json.loads(row["tcgplayer_prices_json"])
        result[row["id"]] = {
            "set_id": row["set_id"],
            "set_name": row["set_name"],
            "number": row["number"],
            "language": row["language"] or "en",
            "game": (row["game"] if "game" in row_columns else None) or "pokemon",
            "market": row["tcgplayer_price_market"],
            "low": row["tcgplayer_price_low"],
            "mid": row["tcgplayer_price_mid"],
            "high": row["tcgplayer_price_high"],
            "url": row["tcgplayer_url"],
            "prices": prices_json,
        }
    return result


def _normalize_card_number(raw: str) -> str:
    """Normalize a DB card number to match TCGCSV price dict keys.

    The DB may store collision numbers like "098/193" (full raw number),
    while TCGCSV keys are always stripped of the /total suffix and leading
    zeros (e.g. "98").  Apply the same normalization here so lookups match.
    """
    # Strip "/total" suffix (e.g. "098/193" → "098", "TG01/TG30" → "TG01")
    num = raw.split("/")[0].strip() if "/" in raw else raw
    # Strip leading zeros for pure-digit numbers ("098" → "98")
    if num.isdigit():
        num = str(int(num))
    return num


def _resolve_price_entry(
    raw_number: str, tcg_url: str | None, index: SetPriceIndex, set_id: str | None = None
) -> dict | None:
    """Pick the right TCGCSV price entry for a DB row, collision-safe.

    A row is matched to its own TCGPlayer product (via the productId embedded
    in its stored url) whenever the card number is shared by more than one
    distinct card, or when the number-keyed entry would otherwise point at a
    *different* product.  This prevents the number-collision contamination that
    mis-assigned URLs/prices across distinct cards in catch-all sets (ble/mcap),
    while preserving the aggregated multi-finish entry for normal sets.
    """
    number = _normalize_card_number(raw_number)
    entry = index.by_number.get(number)
    pid = product_id_from_url(tcg_url)
    if pid and pid in index.by_product:
        # A productId-keyed set is one row per TCGPlayer product by construction,
        # so its own product is always authoritative — never blend in a sibling's
        # finishes. Siblings there are separate cards with separate rows (the EB
        # Games Lechonk was showing the GameStop Lechonk's $9.00 as its headline).
        if set_id in PRODUCTID_KEYED_SET_IDS:
            return index.by_product[pid]
        if number in index.collision_numbers or entry is None:
            return index.by_product[pid]
        # Prerelease-only cards (e.g. svp Togekiss: "(Prerelease)" + "(Prerelease)
        # [Staff]" with no plain base product) have all their finishes folded into
        # the aggregated entry. The stored url pins one sibling, but we still want
        # BOTH finishes selectable, so keep the aggregate for them. Other pinned
        # variants (store exclusives) keep the single-product view below so the
        # pinned product's price stays the headline.
        #
        # "Peelable Ditto" is here for a different reason: those pgo products used
        # to collide onto the base card's Reverse Holofoil key and overwrite its
        # url, so rows can carry a poisoned pin. Keeping the aggregate lets the
        # base card's real finishes come back instead of the row collapsing to
        # the $14 Ditto product alone.
        subtypes = entry.get("subtypes") or {}
        pinned_key = next((k for k, s in subtypes.items() if str(s.get("product_id")) == pid), None)
        if pinned_key and pinned_key.startswith(_AGGREGATE_PINNED_PREFIXES):
            return entry
        entry_pid = product_id_from_url(entry.get("url"))
        if entry_pid is not None and entry_pid != pid:
            return index.by_product[pid]
    return entry


def _merge_index(into: SetPriceIndex, extra: SetPriceIndex) -> SetPriceIndex:
    """Merge a secondary group's price index into the primary one."""
    into.by_number.update(extra.by_number)
    into.by_product.update(extra.by_product)
    return SetPriceIndex(
        into.by_number,
        into.by_product,
        into.collision_numbers | extra.collision_numbers,
    )


def _empty_price_data() -> PriceData:
    return PriceData(
        market=None,
        low=None,
        mid=None,
        high=None,
        url=None,
        prices=None,
        updated_at=datetime.now(UTC).isoformat(),
    )


def _build_price_data(price_entry: dict) -> PriceData:
    return PriceData(
        market=price_entry.get("market"),
        low=price_entry.get("low"),
        mid=price_entry.get("mid"),
        high=price_entry.get("high"),
        url=price_entry.get("url"),
        prices=price_entry.get("subtypes"),
        updated_at=datetime.now(UTC).isoformat(),
    )


def _build_price_data_with_sku_finishes(entry: dict, set_name: str, number: str, language: str | None) -> PriceData:
    """Build PriceData from a resolved TCGCSV entry, backfilling SKU finishes.

    The TCGCSV price feed can omit reverse-holo / pattern variants for
    freshly-released sets, leaving a card with only "Normal". The bundled SKU
    catalog lists every printing, so we union the missing finishes (with the
    catalog's market price) into the entry's subtypes — additively, never
    overwriting a finish TCGCSV already provided. The input entry is not mutated.
    """
    # Local import avoids a module-load cycle (tcgplayer_export imports this module).
    from app.services.tcgplayer_export import sku_finish_subtypes

    merged = dict(entry.get("subtypes") or {})
    try:
        sku = sku_finish_subtypes(set_name, number, language or "en")
    except Exception:
        logger.debug("SKU finish backfill failed for %r %s", set_name, number, exc_info=True)
        sku = {}
    for key, value in sku.items():
        merged.setdefault(key, value)
    return _build_price_data({**entry, "subtypes": merged})


def _price_data_for_entry(entry: dict, set_id: str, set_name: str, number: str, language: str | None) -> PriceData:
    """PriceData for a resolved TCGCSV entry.

    Normal sets get SKU-catalog finish backfill (TCGCSV omits some printings for
    fresh sets). ProductId-keyed catch-all sets skip it: there many distinct
    products share a number, so per-(set, number) backfill would graft a sibling
    product's finish/price onto this card (see PRODUCTID_KEYED_SET_IDS). Each
    catch-all card already pins its own product, so its entry is authoritative.
    """
    if set_id in PRODUCTID_KEYED_SET_IDS:
        return _build_price_data(entry)
    return _build_price_data_with_sku_finishes(entry, set_name, number, language)


# TCGCSV labels every Magic printing "Normal" or "Foil"; etched foils are a
# separate product whose rows also come back as "Foil". Our stored finish keys
# (and the UI's) are the Scryfall-shaped ones seeded by build_mtg_card_db.py.
_MTG_SUBTYPE_TO_FINISH = {"Normal": "Non-Foil", "Foil": "Foil"}

# Headline precedence, matching the build-time seed (build_mtg_card_db.py).
_MTG_FINISH_PRIORITY = ("Non-Foil", "Foil", "Etched")

# Occupies the language slot of an MTG set's grouping key (see _enrich_cards_locked).
_MTG_SLOT = "\x00mtg"


def _mtg_product_subtypes(product_id, index: SetPriceIndex) -> dict[str, dict]:
    """Price entry for one MTG productId, keyed by our finish names."""
    entry = index.by_product.get(str(product_id or "").strip())
    if not entry:
        return {}
    return {
        _MTG_SUBTYPE_TO_FINISH[subtype]: dict(prices)
        for subtype, prices in (entry.get("subtypes") or {}).items()
        if subtype in _MTG_SUBTYPE_TO_FINISH
    }


def _mtg_headline(subtypes: dict[str, dict]) -> dict:
    """The finish whose price represents the card, or an empty dict."""
    for finish in _MTG_FINISH_PRIORITY:
        if subtypes.get(finish, {}).get("market") is not None:
            return subtypes[finish]
    return next((v for v in subtypes.values() if v.get("market") is not None), {})


def _mtg_price_data(base_product_id, etched_product_id, index: SetPriceIndex) -> PriceData | None:
    """PriceData for an MTG card from its pinned TCGplayer product(s).

    MTG joins on productId (Scryfall's tcgplayer_id), never on card number:
    borderless and extended-art printings are distinct products under their own
    collector numbers, and every language of a printing shares one product.
    Returns None when the group carries no price for this card, so the caller
    leaves the Scryfall seed in place rather than blanking a priced row.
    """
    subtypes = _mtg_product_subtypes(base_product_id, index)

    # Etched foils are their own product; TCGCSV reports them under "Foil", so
    # they must be read before the mapping above collapses them onto plain Foil.
    etched = _mtg_product_subtypes(etched_product_id, index)
    if etched.get("Foil"):
        subtypes["Etched"] = etched["Foil"]

    if not subtypes:
        return None

    headline = _mtg_headline(subtypes)
    product_id = headline.get("product_id") or base_product_id or etched_product_id
    return PriceData(
        market=headline.get("market"),
        low=headline.get("low"),
        mid=headline.get("mid"),
        high=headline.get("high"),
        url=f"https://www.tcgplayer.com/product/{product_id}" if product_id else None,
        prices=subtypes,
        updated_at=datetime.now(UTC).isoformat(),
    )


def _mtg_token_price_data(token_products_json: str, index: SetPriceIndex) -> tuple[PriceData, str] | None:
    """PriceData plus the rewritten token_products JSON for a token face row.

    A token face can be printed on the back of several different physical
    double-sided products, so the row itself cannot pin one product id (see
    mtg_token_pairs.apply_token_pairs). Price every option instead and stash the
    result on the option, so resolve_scanned_token_pair can lift the right one
    once a front+back scan picks a product. The row's own headline uses the
    cheapest priced option — a single-sided scan should show *a* price rather
    than the most expensive guess.
    """
    try:
        options = json.loads(token_products_json)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(options, list):
        return None

    priced: list[dict] = []
    for option in options:
        subtypes = _mtg_product_subtypes(option.get("product_id"), index)
        option["prices"] = subtypes or None
        if subtypes:
            priced.append(subtypes)
    if not priced:
        return None

    cheapest = min(priced, key=lambda s: _mtg_headline(s).get("market") or math.inf)
    headline = _mtg_headline(cheapest)
    return (
        PriceData(
            market=headline.get("market"),
            low=headline.get("low"),
            mid=headline.get("mid"),
            high=headline.get("high"),
            url=None,  # the physical product is unknown until both faces are scanned
            prices=cheapest,
            updated_at=datetime.now(UTC).isoformat(),
        ),
        json.dumps(options),
    )


def _refresh_mtg_set(set_id: str, set_name: str, index: SetPriceIndex, conn) -> int:
    """Re-price every row of one MTG set from a fetched TCGCSV group index.

    Writes across ALL languages of the set. The Pokemon path deliberately filters
    by language (neo1..neo4 share a set_id across EN and JA), but MTG has no such
    collision: TCGplayer sells one product per printing and our foreign rows carry
    no product id of their own, so they resolve through their English sibling on
    (set_id, collector_number_raw) — the same policy build_mtg_card_db.py already
    applies in backfill_foreign_prices.
    """
    rows = conn.execute(
        """SELECT id, language, collector_number_raw, tcgplayer_product_id,
                  tcgplayer_etched_product_id, token_products_json
           FROM cards WHERE set_id = ? AND game = 'mtg'""",
        (set_id,),
    ).fetchall()

    by_number: dict[str, dict] = {}
    for row in rows:
        if (row["language"] or "en") == "en" and row["collector_number_raw"]:
            by_number.setdefault(row["collector_number_raw"], row)

    updated = 0
    for row in rows:
        if row["token_products_json"]:
            token = _mtg_token_price_data(row["token_products_json"], index)
            if token is None:
                continue
            price, options_json = token
            conn.execute(
                "UPDATE cards SET token_products_json = ? WHERE id = ?",
                (options_json, row["id"]),
            )
        else:
            source = row if row["tcgplayer_product_id"] else by_number.get(row["collector_number_raw"] or "", row)
            price = _mtg_price_data(source["tcgplayer_product_id"], source["tcgplayer_etched_product_id"], index)
            if price is None:
                continue
        _update_db_prices(row["id"], price, conn)
        updated += 1

    logger.info("Re-priced %d/%d rows in MTG set %r (%s)", updated, len(rows), set_id, set_name)
    return updated


def enrich_cards(card_ids: list[str], force: bool = False) -> dict[str, PriceData]:
    """Coalesce concurrent process-local enrichment requests."""
    with _enrichment_lock:
        return _enrich_cards_locked(card_ids, force)


def _enrich_cards_locked(card_ids: list[str], force: bool = False) -> dict[str, PriceData]:
    """
    Ensure the given cards have fresh TCGPlayer prices.

    Returns a dict mapping card_id -> PriceData for all requested IDs.
    Only fetches from TCGCSV for sets whose cache is stale or missing.
    """
    if not card_ids:
        return {}

    unique_ids = list(dict.fromkeys(card_ids))
    conn = get_connection()

    try:
        meta = _read_card_metadata(unique_ids, conn)

        # Group cards by (set_id, language) to determine which sets need
        # refreshing. Keying by set_id alone let an English-set fetch stamp its
        # category-3 index onto same-numbered Japanese rows of a set sharing the
        # exact set_id (neo1..neo4 are shared verbatim across EN and JA), which
        # contaminated JA cards with EN URLs/prices. The language is carried into
        # the fetch (EN vs JP category) and the write (language-filtered SELECT).
        # MTG is the exception: one TCGplayer product serves every language of a
        # printing, so its rows share a single key. That key uses the _MTG_SLOT
        # sentinel rather than "en" so an MTG set code can never collide with a
        # Pokemon set_id and send one game's cards to the other's category.
        sets_to_cards: dict[tuple[str, str], list[str]] = {}
        set_games: dict[tuple[str, str], str] = {}
        for cid in unique_ids:
            if cid not in meta:
                continue
            game = meta[cid].get("game") or "pokemon"
            key = (meta[cid]["set_id"], _MTG_SLOT if game == "mtg" else meta[cid]["language"])
            sets_to_cards.setdefault(key, []).append(cid)
            set_games[key] = game

        # Determine which sets are stale or have cards missing prices.
        stale_sets: set[tuple[str, str]] = set()
        for key, cids in sets_to_cards.items():
            sid, _lang = key
            if (
                force
                or not _is_set_fresh(sid, conn)
                or any(meta[cid].get("market") is None and meta[cid].get("low") is None for cid in cids)
            ):
                stale_sets.add(key)

        logger.info(
            "%d sets requested, %d stale and will be fetched from TCGCSV",
            len(sets_to_cards),
            len(stale_sets),
        )

        # Fetch prices for stale sets in parallel
        def _fetch_set(key: tuple[str, str]) -> tuple[tuple[str, str], SetPriceIndex | None]:
            sid, lang = key
            card_ids_in_set = sets_to_cards[key]
            if not card_ids_in_set:
                return key, None
            set_name = meta[card_ids_in_set[0]]["set_name"]

            if set_games.get(key) == "mtg":
                group_id = find_mtg_group_id(sid, set_name)
                if group_id is None:
                    # No TCGCSV group: keep the Scryfall seed rather than blanking.
                    return key, None
                try:
                    return key, fetch_set_price_index(group_id, MTG_CATEGORY_ID, variant_prefixes=False)
                except (OSError, RuntimeError, ValueError, TimeoutError) as e:
                    logger.exception("Failed to fetch TCGCSV prices for MTG set %r (group %d): %s", sid, group_id, e)
                    return key, None

            if lang == "ja":
                group_id = find_jp_group_id(sid, set_name)
                category_id = POKEMON_JP_CATEGORY_ID
            else:
                group_id = find_group_id(sid, set_name)
                category_id = None  # uses default

            if group_id is None:
                logger.warning("Skipping price fetch for set %r (%s) -- no TCGCSV group found", sid, lang)
                return key, None
            try:
                kwargs = {"category_id": category_id} if category_id else {}
                index = fetch_set_price_index(group_id, **kwargs)

                # Fetch secondary groups (e.g. Radiant Collection embedded in bw11)
                if lang != "ja":
                    for sec_gid in find_secondary_group_ids(sid, set_name):
                        try:
                            index = _merge_index(index, fetch_set_price_index(sec_gid, **kwargs))
                        except (OSError, RuntimeError, ValueError, TimeoutError) as e:
                            logger.warning("Failed to fetch secondary group %d for set %r: %s", sec_gid, sid, e)

                return key, index
            except (OSError, RuntimeError, ValueError, TimeoutError) as e:
                logger.exception("Failed to fetch TCGCSV prices for set %r (group %d): %s", sid, group_id, e)
                return key, None

        # Fetch all stale sets over the network FIRST, then write. Holding the
        # SQLite write lock open across these (slow) network fetches would block
        # every other writer and surface as "database is locked".
        fetched: list[tuple[tuple[str, str], SetPriceIndex]] = []
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = {pool.submit(_fetch_set, key): key for key in stale_sets}
            for future in as_completed(futures):
                key, index = future.result()
                if index is not None:
                    fetched.append((key, index))

        # Now write all fetched prices in a single short transaction.
        refreshed_mtg_ids: list[str] = []
        for (sid, lang), index in fetched:
            if set_games.get((sid, lang)) == "mtg":
                set_name = meta[sets_to_cards[(sid, lang)][0]]["set_name"]
                _refresh_mtg_set(sid, set_name, index, conn)
                _mark_set_updated(sid, conn)
                refreshed_mtg_ids.extend(sets_to_cards[(sid, lang)])
                continue

            # Write prices for ALL cards in this set (not just requested ones)
            # so the set-level cache accurately reflects completeness. The
            # language filter is critical: the fetched index is for one language's
            # TCGCSV group, so it must never touch rows of the other language that
            # share this set_id (see the (set_id, language) grouping above).
            all_set_rows = conn.execute(
                "SELECT id, number, tcgplayer_url, set_name, language FROM cards WHERE set_id = ? AND language = ?",
                (sid, lang),
            ).fetchall()
            for row in all_set_rows:
                db_id = row["id"]
                entry = _resolve_price_entry(row["number"], row["tcgplayer_url"], index, sid)
                if entry is not None:
                    pd = _price_data_for_entry(entry, sid, row["set_name"], row["number"], row["language"])
                    _update_db_prices(db_id, pd, conn)
                    # Update in-memory meta for requested cards
                    if db_id in meta:
                        meta[db_id].update(
                            {
                                "market": pd.get("market"),
                                "low": pd.get("low"),
                                "mid": pd.get("mid"),
                                "high": pd.get("high"),
                                "url": pd.get("url"),
                                "prices": pd.get("prices"),
                            }
                        )

            _mark_set_updated(sid, conn)

        conn.commit()

        # _refresh_mtg_set writes straight to the DB (it re-prices whole sets
        # across every language), so re-read the requested rows to pick its work
        # up into meta.
        if refreshed_mtg_ids:
            meta.update(_read_card_metadata(refreshed_mtg_ids, conn))

        # Build result from (now-updated) meta
        result: dict[str, PriceData] = {}
        for cid in unique_ids:
            if cid not in meta:
                continue
            m = meta[cid]
            result[cid] = PriceData(
                market=m.get("market"),
                low=m.get("low"),
                mid=m.get("mid"),
                high=m.get("high"),
                url=m.get("url"),
                prices=m.get("prices"),
                updated_at=datetime.now(UTC).isoformat(),
            )

        return result

    finally:
        conn.close()


def _stored_price_data(row) -> PriceData:
    """PriceData straight from a card row's stored columns."""
    prices_json = None
    if row["tcgplayer_prices_json"]:
        with contextlib.suppress(json.JSONDecodeError, TypeError):
            prices_json = json.loads(row["tcgplayer_prices_json"])
    return PriceData(
        market=row["tcgplayer_price_market"],
        low=row["tcgplayer_price_low"],
        mid=row["tcgplayer_price_mid"],
        high=row["tcgplayer_price_high"],
        url=row["tcgplayer_url"],
        prices=prices_json,
        updated_at=datetime.now(UTC).isoformat(),
    )


def _refresh_mtg_card_price(card_id: str, row, conn) -> PriceData:
    """Force-refresh one MTG card by re-pricing its whole TCGCSV group.

    Falls back to the card's stored Scryfall seed — not to an empty price — when
    the set has no TCGCSV group or the fetch fails, so a refresh can never make a
    priced card look unpriced.
    """
    set_id = row["set_id"]
    set_name = row["set_name"]

    group_id = find_mtg_group_id(set_id, set_name)
    if group_id is None:
        logger.warning("Cannot refresh %s -- no TCGCSV group for MTG set %r", card_id, set_id)
        return _stored_price_data(row)

    try:
        index = fetch_set_price_index(group_id, MTG_CATEGORY_ID, variant_prefixes=False)
    except (OSError, RuntimeError, ValueError, TimeoutError) as e:
        logger.warning("Failed to fetch TCGCSV prices for MTG set %r: %s", set_id, e)
        return _stored_price_data(row)

    _refresh_mtg_set(set_id, set_name, index, conn)
    _mark_set_updated(set_id, conn)
    conn.commit()

    refreshed = _read_card_metadata([card_id], conn).get(card_id)
    if refreshed is None:
        return _stored_price_data(row)
    return PriceData(
        market=refreshed.get("market"),
        low=refreshed.get("low"),
        mid=refreshed.get("mid"),
        high=refreshed.get("high"),
        url=refreshed.get("url"),
        prices=refreshed.get("prices"),
        updated_at=datetime.now(UTC).isoformat(),
    )


def refresh_card_price(card_id: str) -> PriceData:
    """Force-refresh a single card's price by re-fetching its entire set."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT set_id, set_name, number, language, game, tcgplayer_url, tcgplayer_prices_json, "
            "tcgplayer_price_market, tcgplayer_price_low, tcgplayer_price_mid, tcgplayer_price_high "
            "FROM cards WHERE id = ?",
            (card_id,),
        ).fetchall()

        if not rows:
            logger.warning("Card %s not found in DB for price refresh", card_id)
            return _empty_price_data()

        row = rows[0]
        # sqlite3.Row: bare `in` scans values, so membership must use keys()
        if (row["game"] if "game" in row.keys() else "pokemon") == "mtg":  # noqa: SIM118
            return _refresh_mtg_card_price(card_id, row, conn)

        set_id = row["set_id"]
        set_name = row["set_name"]
        lang = row["language"] or "en"
        raw_number = row["number"]

        if lang == "ja":
            group_id = find_jp_group_id(set_id, set_name)
            category_id = POKEMON_JP_CATEGORY_ID
        else:
            group_id = find_group_id(set_id, set_name)
            category_id = None

        if group_id is None:
            logger.warning("Cannot refresh %s -- no TCGCSV group for set %r", card_id, set_id)
            return _empty_price_data()

        kwargs = {"category_id": category_id} if category_id else {}
        index = fetch_set_price_index(group_id, **kwargs)

        # Fetch secondary groups (e.g. Radiant Collection embedded in bw11)
        if lang != "ja":
            for sec_gid in find_secondary_group_ids(set_id, set_name):
                try:
                    index = _merge_index(index, fetch_set_price_index(sec_gid, **kwargs))
                except (OSError, RuntimeError, ValueError, TimeoutError) as e:
                    logger.warning("Failed to fetch secondary group %d for set %r: %s", sec_gid, set_id, e)

        _mark_set_updated(set_id, conn)

        entry = _resolve_price_entry(raw_number, row["tcgplayer_url"], index)
        if entry is not None:
            pd = _price_data_for_entry(entry, set_id, set_name, raw_number, lang)
        else:
            logger.debug("Card number %r not in TCGCSV prices for set %r", raw_number, set_id)
            pd = _empty_price_data()

        _update_db_prices(card_id, pd, conn)
        conn.commit()
        return pd

    finally:
        conn.close()


CONDITION_MULTIPLIERS = {
    "NM": 1.0,
    "LP": 0.85,
    "MP": 0.70,
    "HP": 0.55,
    "DMG": 0.40,
}


def compute_listing_price(
    card: Card,
    settings: EbayExportSettings,
    condition: str = "NM",
    finish: str = "",
) -> float | None:
    """Compute listing price based on card data, pricing rules, condition, and finish.

    Uses finish-specific prices from card.tcgplayer_prices when available,
    falling back to the top-level "best" price fields.
    """
    variant = select_priced_variant(card.tcgplayer_prices, finish) if finish else None

    base_price = None
    rule = settings.pricing_rule

    if rule == "market":
        base_price = (variant.market if variant else None) or card.tcgplayer_price_market
    elif rule == "low":
        base_price = (variant.low if variant else None) or card.tcgplayer_price_low
    elif rule == "mid":
        base_price = (variant.mid if variant else None) or card.tcgplayer_price_mid
    elif rule == "high":
        base_price = (variant.high if variant else None) or card.tcgplayer_price_high
    else:
        base_price = (
            (variant.market if variant else None)
            or card.tcgplayer_price_market
            or (variant.low if variant else None)
            or card.tcgplayer_price_low
            or (variant.mid if variant else None)
            or card.tcgplayer_price_mid
        )

    if base_price is None:
        return None

    multiplier = CONDITION_MULTIPLIERS.get(condition, 1.0)
    return apply_price_rules(base_price * multiplier, settings)


def apply_price_rules(price: float, settings: EbayExportSettings) -> float:
    floor = max(0.01, settings.floor_price)
    result = round(max(floor, price + settings.pricing_adjustment), 2)
    if settings.round_to_99:
        result = round(math.floor(result) + 0.99, 2)
    return result
