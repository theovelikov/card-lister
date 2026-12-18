"""Business logic for local inventory management.

Extracted from routers/inventory.py to keep endpoints thin.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import defaultdict

from app.db.database import get_connection as get_cards_connection
from app.db.inventory_db import (
    DuplicateSlotError,
    add_location,
    available_counts_by_listing,
    backfill_image_urls,
    get_inventory_db,
    get_locations_by_orders_batch,
    get_locations_for_item,
    identity_by_listing,
    listings_with_rows_created_since,
    location_exists,
    reassign_listing_rows,
    reconcile_with_cache,
    storage_stock_status,
    update_item_id,
)
from app.services import scan_preview_index
from app.services.combine_hidden import get_hidden_combine_ids
from app.services.condition_resolution import is_managed_sku
from app.services.ebay_cache_analysis import (
    _collector_number,
    _normalize_exact_title,
    find_duplicate_titles,
    find_fuzzy_duplicates,
    find_orphan_reassignments,
)
from app.services.ebay_inventory_cache import load_cache, sellable_items
from app.services.ebay_inventory_cache.active_set import load_active_ids
from app.services.ebay_orders import get_sold_item_ids
from app.services.ebay_trading_api import (
    _is_already_ended_error,
    _remove_cache_item,
    _update_cache_item,
    combine_listings,
    end_listing,
    get_item,
    get_items_batch,
    revise_listing,
)
from app.services.title_parsing import extract_language, normalize_language, parse_condition_finish

logger = logging.getLogger(__name__)


def enrich_listings_with_cache(listings: list[dict], *, include_scans: bool = True) -> list[dict]:
    """Enrich inventory listings with eBay cache data (title, price, image)."""
    cached = load_cache()
    cache_map: dict[str, dict] = {}
    if cached:
        for it in cached.get("items", []):
            if it.get("item_id"):
                cache_map[it["item_id"]] = it

    img_map = {iid: it.get("image_url", "") for iid, it in cache_map.items() if it.get("image_url")}
    backfill_image_urls(img_map)

    # Only listings the cache is missing need a fallback price, and normally
    # there are none — so scope the metrics lookup to them instead of ranking
    # every listing's history (373k rows: 1.4s per page load versus 4ms).
    uncached_ids = [iid for listing in listings if (iid := listing.get("ebay_item_id")) and iid not in cache_map]

    oli_price_map: dict[str, float] = {}
    metrics_price_map: dict[str, float] = {}
    with get_inventory_db() as conn:
        oli_rows = conn.execute("SELECT ebay_item_id, price FROM order_line_items WHERE price > 0").fetchall()
        for orow in oli_rows:
            oli_price_map[orow["ebay_item_id"]] = orow["price"]
        # Last price the daily metrics sync saw. That sync enumerates listings via
        # a different API than the cache, so it still holds a real price for the
        # listings the seller-list fetch dropped — showing "—" for a listing that
        # is live at $1.99 reads as a broken listing and hides real drift.
        # SQLite's bare-column rule: alongside MAX(), the other columns come from
        # the row that produced the maximum.
        for chunk in (uncached_ids[i : i + 500] for i in range(0, len(uncached_ids), 500)):
            placeholders = ",".join("?" * len(chunk))
            metrics_rows = conn.execute(
                "SELECT item_id, price, MAX(date) FROM listing_metrics_daily "
                f"WHERE price IS NOT NULL AND item_id IN ({placeholders}) GROUP BY item_id",
                chunk,
            ).fetchall()
            for mrow in metrics_rows:
                metrics_price_map[mrow["item_id"]] = mrow["price"]

    # The oracle distinguishes "this listing is gone" from "our cache lost it".
    # Both used to render identically, so a sync gap looked like a dead listing.
    active_ids = load_active_ids() if uncached_ids else None

    for listing in listings:
        item_id = listing.get("ebay_item_id")
        cache_item = cache_map.get(item_id or "") if item_id else None
        if cache_item:
            listing["title"] = cache_item.get("title", "") or listing.get("title", "")
            listing["price"] = cache_item.get("price")
            listing["image_url"] = cache_item.get("image_url", "") or listing.get("image_url", "")
            listing["sku"] = cache_item.get("sku", "")
            listing["active"] = True
            rc = cache_item.get("resolved_condition")
            if rc:
                listing["condition"] = rc
            if not listing.get("card_name"):
                aspects = cache_item.get("aspects", {})
                listing["card_name"] = aspects.get("Card Name", "")
                listing["set_name"] = aspects.get("Set", "")
        else:
            last_known = metrics_price_map.get(item_id or "") or oli_price_map.get(item_id or "")
            if last_known is not None:
                listing["price"] = last_known
                listing["price_is_last_known"] = True
            else:
                listing.setdefault("price", None)
            listing.setdefault("image_url", listing.get("image_url", ""))
            listing.setdefault("sku", "")
            listing["active"] = False
            # True only when eBay itself vouches for the listing: the cache is
            # what's wrong, not the listing.
            listing["sync_gap"] = bool(item_id and active_ids is not None and item_id in active_ids)

    cards_conn = get_cards_connection()
    try:
        st_rows = cards_conn.execute(
            "SELECT set_name, number, supertype FROM cards WHERE supertype IS NOT NULL"
        ).fetchall()
    finally:
        cards_conn.close()

    supertype_map: dict[tuple[str, str], str] = {}
    for row in st_rows:
        key = (row["set_name"], row["number"])
        if key not in supertype_map:
            supertype_map[key] = row["supertype"]

    for listing in listings:
        key = (listing.get("set_name", ""), listing.get("card_number", ""))
        listing["supertype"] = supertype_map.get(key)

    if include_scans:
        # Building this index can take several seconds on a cold process because
        # session_store.db contains inline image data. Callers serving an initial
        # page may opt out and load scan availability separately.
        try:
            scan_index = scan_preview_index.get_index()
        except Exception:
            scan_index = {}
        for listing in listings:
            for loc in listing.get("locations", []):
                loc["has_scan"] = loc.get("storage_location") in scan_index

    return listings


def _dedup_by_item_id(items: list[dict]) -> list[dict]:
    """Collapse entries that share an item_id — they're the same eBay listing.

    The cache can hold more than one row per item_id (a pagination artifact that
    duplicates a listing, or a multi-variation listing split per variant). Two
    rows with the same item_id must never become a combinable pair: combining
    would try to end the listing against itself. Keep the first row per item_id.
    """
    seen: set[str] = set()
    deduped: list[dict] = []
    for it in items:
        iid = it.get("item_id")
        if iid in seen:
            continue
        seen.add(iid)
        deduped.append(it)
    return deduped


_combinable_memo: tuple[dict, tuple, dict] | None = None


def build_combinable_groups(cached: dict) -> dict:
    """Find exact and fuzzy duplicate listing groups that can be combined."""
    global _combinable_memo
    sellable = sellable_items(cached)
    hidden_ids = get_hidden_combine_ids()
    sold_ids = get_sold_item_ids()
    identity = identity_by_listing()
    inputs = ([it.get("item_id") for it in sellable], hidden_ids, sold_ids, identity)
    memo = _combinable_memo
    if memo is not None and memo[0] is cached and memo[1] == inputs:
        return memo[2]
    result = _combinable_groups({**cached, "items": sellable}, hidden_ids, sold_ids, identity)
    _combinable_memo = (cached, inputs, result)
    return result


def _combinable_groups(cached: dict, hidden_ids: set, sold_ids: set, identity: dict[str, dict]) -> dict:
    sold_dropped: set[str] = set()

    def _keep(it: dict) -> bool:
        iid = it.get("item_id")
        if iid in hidden_ids:
            return False
        if str(iid) in sold_ids:
            sold_dropped.add(str(iid))
            return False
        return True

    cached = {**cached, "items": _dedup_by_item_id([it for it in cached["items"] if _keep(it)])}
    fuzzy_raw = find_fuzzy_duplicates(cached, identity, include_same_titles=True)
    groups = []
    claimed: set[str] = set()

    # Confident matches claim their item_ids first so a listing never appears
    # in both a solid group and a weaker speculative one.
    _conf_rank = {"high": 0, "medium": 1}
    _type_rank = {"internal": 0, "aspects": 1, "title_fuzzy": 2}
    fuzzy_raw.sort(
        key=lambda fg: (
            _conf_rank.get(fg.get("confidence", "medium"), 1),
            _type_rank.get(fg.get("match_type"), 2),
            -fg.get("count", 0),
        )
    )

    fuzzy_groups: list[dict] = []
    for fg in fuzzy_raw:
        items = [it for it in fg["items"] if it["item_id"] not in claimed and _keep(it)]
        items = _dedup_by_item_id(items)
        if len(items) < 2:
            continue
        claimed.update(it["item_id"] for it in items)
        # The survivor's title/aspects are the only description left after the
        # combine, so a group that named a better-described member takes it over
        # the plain highest-price pick. Falls back to price when absent (tier 2).
        preferred = fg.get("preferred_primary")
        sorted_items = sorted(
            items,
            key=lambda x: (
                x.get("item_id") != preferred,
                -(x.get("price") or 0),
                x.get("item_id", ""),
            ),
        )
        primary = sorted_items[0]
        dups = sorted_items[1:]
        # Recompute titles from the surviving items only. fg["titles"] was built
        # from the raw match set in find_fuzzy_duplicates, before hidden/sold/exact
        # /pagination items were filtered out above — using it verbatim would surface
        # titles for listings that aren't part of this combine (more titles than rows).
        titles = sorted({(it.get("title") or "").strip() for it in items if (it.get("title") or "").strip()})
        fuzzy_groups.append(
            {
                "match_type": fg["match_type"],
                "confidence": fg.get("confidence", "medium"),
                "titles": titles,
                "total_quantity": sum(it.get("quantity", 1) for it in items),
                "primary": primary,
                "duplicates": dups,
            }
        )

    # Identity matching gets every compatible member before exact-title
    # fallback claims anything. Keep the existing API's exact/fuzzy sections.
    for group in fuzzy_groups[:]:
        items = [group["primary"], *group["duplicates"]]
        if group["confidence"] == "high" and len({_normalize_exact_title(it["title"]) for it in items}) == 1:
            groups.append(
                {
                    "title": items[0]["title"],
                    "total_quantity": group["total_quantity"],
                    "primary": group["primary"],
                    "duplicates": group["duplicates"],
                }
            )
            fuzzy_groups.remove(group)
    remaining = {**cached, "items": [it for it in cached["items"] if it["item_id"] not in claimed]}
    for group in find_duplicate_titles(remaining, identity):
        items = _dedup_by_item_id([it for it in group["items"] if it["item_id"] not in claimed and _keep(it)])
        if len(items) < 2:
            continue
        items.sort(key=lambda it: (-(it.get("price") or 0), it["item_id"]))
        claimed.update(it["item_id"] for it in items)
        groups.append(
            {
                "title": group["title"],
                "total_quantity": sum(it.get("quantity", 1) for it in items),
                "primary": items[0],
                "duplicates": items[1:],
            }
        )

    return {
        "total_groups": len(groups),
        "groups": groups,
        "total_fuzzy_groups": len(fuzzy_groups),
        "fuzzy_groups": fuzzy_groups,
        "hidden_count": len(hidden_ids),
        "sold_excluded": len(sold_dropped),
    }


async def combine_listings_flow(
    primary_item_id: str,
    duplicate_item_ids: list[str],
    cached: dict,
) -> dict:
    """Combine duplicate listings: call eBay APIs, then update local inventory."""
    cache_map = {it["item_id"]: it for it in cached.get("items", []) if it.get("item_id")}

    # A listing that has already sold can't be revised/ended on eBay — keep those out of
    # the eBay calls so one stale-but-sold listing can't break the whole combine. They're
    # still reassigned locally below so inventory points at the surviving listing.
    sold_ids = get_sold_item_ids()
    original_ids = [primary_item_id, *duplicate_item_ids]
    active_ids = [i for i in original_ids if str(i) not in sold_ids]
    already_sold = [i for i in original_ids if str(i) in sold_ids]

    if not active_ids:
        return {"error": "All listings already sold — re-sync inventory from eBay."}

    # Keep the requested primary if it's still active, otherwise promote the first active one.
    if str(primary_item_id) in sold_ids:
        primary_item_id = active_ids[0]

    primary = cache_map.get(primary_item_id)
    if not primary:
        return {"error": f"Primary listing {primary_item_id} not found in cache"}

    active_dups = [i for i in active_ids if i != primary_item_id]

    new_quantity = sum(
        cache_map.get(iid, {}).get("quantity", 1) for iid in [primary_item_id, *active_dups] if iid in cache_map
    )

    result = await combine_listings(
        primary_item_id,
        active_dups,
        new_quantity,
    )

    if result.get("revised", 0) == 0:
        return result

    for item_id in [primary_item_id, *active_dups]:
        item = cache_map.get(item_id)
        if not item:
            continue
        sku = item.get("sku", "").strip()
        storage = sku if sku and not is_managed_sku(sku) else "Missing SKU"
        if not location_exists(item_id, storage):
            aspects = item.get("aspects", {})
            title = item.get("title", "")
            condition, finish = parse_condition_finish(title)
            # Slot already tracked under another listing during combine —
            # skip the duplicate; the physical card is accounted for.
            with contextlib.suppress(DuplicateSlotError):
                add_location(
                    ebay_item_id=item_id,
                    storage_location=storage,
                    title=title,
                    card_name=aspects.get("Card Name", ""),
                    set_name=aspects.get("Set", ""),
                    card_number=aspects.get("Card Number", ""),
                    condition=condition,
                    finish=finish,
                    image_url=item.get("image_url", ""),
                    language=normalize_language(extract_language(title)),
                )

    for dup_id in original_ids:
        if dup_id != primary_item_id:
            update_item_id(dup_id, primary_item_id)

    locations = get_locations_for_item(primary_item_id)

    return {
        **result,
        "primary": primary_item_id,
        "new_quantity": new_quantity,
        "already_sold": already_sold,
        "locations_tracked": len(locations),
    }


def _orphan_meta_from_row(row) -> dict:
    """Build the matcher's orphan metadata from a grouped inventory row.

    ``locs``/``row_ids`` are comma-joined available rows (GROUP_CONCAT skips the
    NULLs produced for non-available rows). Storage locations never contain commas.
    """
    locs = [s for s in (row["locs"] or "").split(",") if s]
    db_row_ids = [int(x) for x in (row["row_ids"] or "").split(",") if x]
    return {
        "storage_locations": locs,
        "db_row_ids": db_row_ids,
        "card_number": row["card_number"] or "",
        "set_name": row["set_name"] or "",
        "finish": row["finish"] or "",
    }


def find_orphans(cached: dict) -> tuple[list[dict], list[dict], dict[str, dict]]:
    """Find orphaned inventory rows and their proposed reassignment targets.

    Only considers rows with status='available'.
    Returns ``(reassignments, unmatched, cache_map)``.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT ebay_item_id, MAX(title) AS title, "
            "  SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) AS avail, "
            "  GROUP_CONCAT(CASE WHEN status = 'available' THEN storage_location END) AS locs, "
            "  GROUP_CONCAT(CASE WHEN status = 'available' THEN id END) AS row_ids, "
            "  MAX(card_number) AS card_number, MAX(set_name) AS set_name, MAX(finish) AS finish "
            "FROM inventory "
            "WHERE ebay_item_id IS NOT NULL AND ebay_item_id != '' "
            "GROUP BY ebay_item_id "
            "HAVING avail > 0"
        ).fetchall()

    local_titles = {row["ebay_item_id"]: row["title"] or "" for row in rows}
    local_avail = {row["ebay_item_id"]: row["avail"] for row in rows}
    orphan_meta = {row["ebay_item_id"]: _orphan_meta_from_row(row) for row in rows}

    reassignments, unmatched = find_orphan_reassignments(cached, local_titles, orphan_meta)

    cache_map = {it["item_id"]: it for it in cached.get("items", []) if it.get("item_id")}
    for r in reassignments:
        r["available_rows"] = local_avail.get(r["old_item_id"], 0)
        target = cache_map.get(r["new_item_id"], {})
        r["target_ebay_qty"] = target.get("quantity", 0)
        r["target_title"] = target.get("title", r["new_title"])

    for u in unmatched:
        u["available_rows"] = local_avail.get(u["ebay_item_id"], 0)

    return reassignments, unmatched, cache_map


def find_oversold_orders() -> list[dict]:
    """Orders that couldn't be backed by a physical copy — the oversell signature.

    A sale is oversold when it's paid and owed to the buyer
    (``AWAITING_SHIPMENT``) yet the listing has **no reserved copy** for that
    order *and* **no available copy left** to fill it — order_sync found nothing
    to reserve when the sale came in because stock was exhausted. This is the
    exact shape the inventory-vs-cache reconcile in
    :func:`find_all_discrepancies` cannot see, because that reconcile never
    looks at the orders table (it compares local available counts to the eBay
    listing cache, and explicitly skips listings with zero local stock).

    Scoped to ``AWAITING_SHIPMENT`` on purpose: pending/never-paid orders aren't
    owed yet, and a listing with available stock left is a reservation-matching
    issue, not an unfulfillable sale. Detection only — this surfaces the sale so
    the user can refund or source the card; it never cancels or de-lists.

    Also scoped to listings this app actually tracks. A listing created directly
    on eBay never gets an inventory row (``order_sync._ensure_inventory_entry``
    bails when the line item has no SKU), and with zero rows both "no reserved
    copy" and "no available copy" are vacuously true — untracked reads exactly
    like sold-out. Same "missing is not a count of 0" rule that
    :func:`available_counts_by_listing` documents and
    :func:`has_available_stock` honors.
    """
    with get_inventory_db() as conn:
        # The orders tables live in the same DB but may be absent in isolated
        # setup/test contexts; treat that as "no oversells to report".
        has_orders = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('orders', 'order_line_items')"
        ).fetchall()
        if len(has_orders) < 2:
            return []
        rows = conn.execute(
            """
            SELECT o.ebay_order_id, o.status, o.creation_date, o.buyer_name,
                   o.ship_to_name, o.ship_to_city, o.ship_to_state,
                   oli.ebay_item_id, oli.title, oli.sku, oli.quantity
            FROM orders o
            JOIN order_line_items oli ON oli.order_id = o.ebay_order_id
            WHERE o.status = 'AWAITING_SHIPMENT'
              -- The app must track this listing at all; see the docstring.
              -- Without this, every sale on an eBay-native listing is reported
              -- oversold forever — nothing ever backfills the missing row.
              AND EXISTS (
                    SELECT 1 FROM inventory i
                    WHERE i.ebay_item_id = oli.ebay_item_id
              )
              AND NOT EXISTS (
                    SELECT 1 FROM inventory i
                    WHERE i.order_id = o.ebay_order_id
                      AND (
                            i.ebay_item_id = oli.ebay_item_id
                            -- order_sync also reserves by storage slot when the
                            -- listing's item id changed after a combine, so the
                            -- reserved row can carry a different ebay_item_id.
                            -- 'Missing SKU' is a shared sentinel, never a slot.
                         OR (oli.sku IS NOT NULL AND oli.sku != ''
                             AND oli.sku != 'Missing SKU'
                             AND i.storage_location = oli.sku)
                      )
              )
              AND NOT EXISTS (
                    SELECT 1 FROM inventory i
                    WHERE i.ebay_item_id = oli.ebay_item_id
                      AND i.status = 'available'
              )
            ORDER BY o.creation_date DESC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def _normalized_finish(finish: str) -> str:
    """Finish reduced to the variant it actually prices as.

    Reuses the pricing normalizer so the cosmetic spellings never read as a real
    difference: "Holo"/"Holofoil" are the same card, and a leaked card number
    ("38 Normal") or a doubled word ("Cosmos Holo Holo") is noise, not a variant.
    Poké Ball vs plain Reverse Holo survives it — those really are two cards.
    """
    from app.models.card import finish_to_variant_key

    return finish_to_variant_key((finish or "").strip()) if finish else ""


def find_mixed_identity_listings() -> list[dict]:
    """Listings whose available slots hold physically different cards.

    One eBay listing must sell one card. These sell two: the eBay item specifics
    per slot disagree on finish or on collector number, so whichever copy ships
    is a coin flip. Verified 2026-08-12 across 45 listings — Poké Ball vs plain
    Reverse Holo, Cosmos vs Holo, and worse, Chespin 7/8/9 and Clefairy 38/39
    sharing a single listing.

    Nothing surfaced this before: ``identity_by_listing`` collapses a
    disagreement to ``""`` and the discrepancy scan aggregates with ``MAX()``, so
    the conflict was averaged away at every layer. The per-slot eBay aspects are
    the evidence — ``inventory.finish`` agreed on both Noctowl rows even though
    the aspects (and the titles) did not, which is how they merged in the first
    place.

    Detection only. Splitting one off means a new eBay listing, so it stays a
    user action.
    """
    from app.services.ebay_inventory_cache.enrich import _load_aspects_cache

    aspects_by_slot = _load_aspects_cache()
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT id, ebay_item_id, storage_location, title, card_name, set_name, card_number, finish "
            "FROM inventory WHERE status = 'available' AND ebay_item_id IS NOT NULL AND ebay_item_id != '' "
            "  AND storage_location NOT IN ('Missing SKU', '') "
            "ORDER BY ebay_item_id, id"
        ).fetchall()

    by_listing: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_listing[r["ebay_item_id"]].append(dict(r))

    mixed: list[dict] = []
    for item_id, members in by_listing.items():
        if len(members) < 2:
            continue
        variants: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for m in members:
            slot_aspects = aspects_by_slot.get(m["storage_location"]) or {}
            # Prefer the per-slot eBay aspects: they are what the listing actually
            # advertises, and the DB columns are the ones that went stale.
            finish = _normalized_finish(slot_aspects.get("Finish") or m["finish"] or "")
            number = _collector_number(slot_aspects.get("Card Number") or m["card_number"] or "")
            if not finish and not number:
                continue
            variants[(finish, number)].append(m)
        if len(variants) < 2:
            continue
        mixed.append(
            {
                "ebay_item_id": item_id,
                "title": members[0]["title"] or "",
                "variants": [
                    {
                        "finish": finish,
                        "card_number": number,
                        "rows": [
                            {"id": m["id"], "storage_location": m["storage_location"], "title": m["title"] or ""}
                            for m in group
                        ],
                    }
                    for (finish, number), group in sorted(variants.items(), key=lambda kv: -len(kv[1]))
                ],
            }
        )
    return sorted(mixed, key=lambda m: m["ebay_item_id"])


def find_all_discrepancies(cached: dict, active_ids: set[str] | None = None) -> dict:
    """Compare local inventory against eBay cache for all discrepancy types.

    Detects orphans (not in cache), available-qty mismatches, sold-qty
    mismatches, and oversold orders (sales with no physical copy to fill them).
    Returns a structured result with all categories.

    ``active_ids`` is the ``GetMyeBaySelling``/``ActiveList`` oracle
    (:mod:`app.services.ebay_inventory_cache.active_set`). "Orphan" used to mean
    nothing more than "absent from the cache" — but the seller-list fetch drops
    live listings by the hundred, so the cache's own losses came back as orphans
    and the repair offered to relink rows off listings that were still selling.
    An id the oracle reports Active is never an orphan; it is a sync gap, and is
    reported separately under ``sync_gaps``. ``None`` means the oracle is
    unavailable and nothing can be ruled out — callers must fail closed.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT ebay_item_id, MAX(title) AS title, "
            "  SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) AS avail, "
            "  SUM(CASE WHEN status IN ('sold', 'shipped') THEN 1 ELSE 0 END) AS sold_shipped, "
            "  SUM(CASE WHEN status = 'ended' THEN 1 ELSE 0 END) AS ended, "
            "  GROUP_CONCAT(CASE WHEN status = 'available' THEN storage_location END) AS locs, "
            "  GROUP_CONCAT(CASE WHEN status = 'available' THEN id END) AS row_ids, "
            "  MAX(card_number) AS card_number, MAX(set_name) AS set_name, MAX(finish) AS finish "
            "FROM inventory "
            "WHERE ebay_item_id IS NOT NULL AND ebay_item_id != '' "
            "GROUP BY ebay_item_id"
        ).fetchall()

        # Duplicate-slot warning: one physical slot must hold one card, so two
        # available rows at the same storage_location (necessarily on different
        # listings — the UNIQUE index blocks same-listing dups) means a stray
        # duplicate or a stale label. add_location now blocks new ones; this
        # surfaces any that predate the guard so the user can resolve them.
        dup_slot_rows = conn.execute(
            "SELECT id, ebay_item_id, storage_location, title, card_name, set_name, card_number, finish "
            "FROM inventory WHERE status = 'available' AND storage_location IS NOT NULL "
            "  AND storage_location NOT IN ('Missing SKU', '') "
            "  AND storage_location IN ("
            "    SELECT storage_location FROM inventory "
            "    WHERE status = 'available' AND storage_location IS NOT NULL "
            "      AND storage_location NOT IN ('Missing SKU', '') "
            "    GROUP BY storage_location HAVING COUNT(*) > 1) "
            "ORDER BY storage_location, id"
        ).fetchall()

    local_data: dict[str, dict] = {}
    orphan_meta: dict[str, dict] = {}
    for row in rows:
        local_data[row["ebay_item_id"]] = {
            "title": row["title"] or "",
            "avail": row["avail"],
            "sold_shipped": row["sold_shipped"],
            "ended": row["ended"],
            # Available storage slots (GROUP_CONCAT skips NULLs from non-available
            # rows). Used to predict the deduped post-relink qty for reassignments.
            "locs": [s for s in (row["locs"] or "").split(",") if s],
        }
        orphan_meta[row["ebay_item_id"]] = _orphan_meta_from_row(row)

    cache_map: dict[str, dict] = {}
    for it in cached.get("items", []):
        iid = it.get("item_id", "")
        if not iid:
            continue
        if iid in cache_map:
            cache_map[iid]["quantity"] = cache_map[iid].get("quantity", 0) + it.get("quantity", 0)
            cache_map[iid]["quantity_sold"] = cache_map[iid].get("quantity_sold", 0) + it.get("quantity_sold", 0)
        else:
            cache_map[iid] = {**it}

    uncached = {iid: d for iid, d in local_data.items() if iid not in cache_map and d["avail"] > 0}
    live_but_uncached = {iid for iid in uncached if active_ids is not None and iid in active_ids}
    sync_gaps = [
        {
            "ebay_item_id": iid,
            "title": uncached[iid]["title"],
            "available_rows": uncached[iid]["avail"],
        }
        for iid in sorted(live_but_uncached)
    ]
    if sync_gaps:
        logger.warning(
            "%d listing(s) are missing from the cache but Active on eBay — sync gap, not orphans",
            len(sync_gaps),
        )

    orphan_titles = {iid: d["title"] for iid, d in uncached.items() if iid not in live_but_uncached}
    reassignments, unmatched_raw = find_orphan_reassignments(cached, orphan_titles, orphan_meta)
    for r in reassignments:
        r["available_rows"] = local_data.get(r["old_item_id"], {}).get("avail", 0)
        # Predict the eBay qty AFTER the relink, mirroring reassign_listing_rows'
        # skip rule: a shared slot is already counted on the target, so only the
        # orphan's non-duplicate (or Missing SKU) rows actually move on top of the
        # target's current available count. This is what the preview must show so
        # it can't drift from execution.
        target_locs = set(local_data.get(r["new_item_id"], {}).get("locs", []))
        orphan_locs = local_data.get(r["old_item_id"], {}).get("locs", [])
        moved = sum(1 for loc in orphan_locs if loc == "Missing SKU" or loc not in target_locs)
        r["predicted_ebay_qty"] = local_data.get(r["new_item_id"], {}).get("avail", 0) + moved
        target = cache_map.get(r["new_item_id"], {})
        r["target_ebay_qty"] = target.get("quantity", 0)
        r["target_title"] = target.get("title", r.get("new_title", ""))
    for u in unmatched_raw:
        u["available_rows"] = local_data.get(u["ebay_item_id"], {}).get("avail", 0)

    available_mismatches: list[dict] = []
    matched = 0

    for iid, ld in local_data.items():
        if iid not in cache_map:
            continue
        ci = cache_map[iid]
        ebay_avail = ci.get("quantity", 0)
        local_avail = ld["avail"]

        if ebay_avail == local_avail:
            matched += 1
            continue

        direction = "ebay_over" if ebay_avail > local_avail else "ebay_under"
        mismatch = {
            "ebay_item_id": iid,
            "title": ci.get("title", ld["title"]),
            "sku": ci.get("sku", ""),
            "ebay_available": ebay_avail,
            "local_available": local_avail,
            "direction": direction,
            "gap": abs(ebay_avail - local_avail),
        }
        if direction == "ebay_over":
            # eBay advertising MORE than local stock splits into two cases:
            #  - oversell: no available copy remains locally (all sold/shipped)
            #    yet eBay still advertises the listing, so every advertised unit
            #    is phantom — revise eBay down to local stock (to 0, which stops
            #    the listing selling a card we don't have). local_available == 0
            #    is unambiguous: we track this listing (it has rows), so there's
            #    no untracked card to protect. This is what lets a copy oversell.
            #    A positive local stock that eBay's quantity_sold under-counts is
            #    an oversell too.
            #  - under_recorded: eBay lists more than our *positive* tracked
            #    stock and its sold count agrees, so a real card may exist
            #    unrecorded — flag for manual review rather than de-listing it.
            local_sold = ld["sold_shipped"]
            ebay_sold = ci.get("quantity_sold", 0)
            if local_avail == 0 or local_sold > ebay_sold:
                mismatch["subtype"] = "oversell"
            else:
                mismatch["subtype"] = "under_recorded"
        available_mismatches.append(mismatch)

    available_mismatches.sort(key=lambda x: -x["gap"])

    false_ended: list[dict] = []
    for iid, ld in local_data.items():
        if ld["ended"] > 0 and iid in cache_map:
            ci = cache_map[iid]
            false_ended.append(
                {
                    "ebay_item_id": iid,
                    "title": ci.get("title", ld["title"]),
                    "ended_rows": ld["ended"],
                }
            )

    dup_by_slot: dict[str, list[dict]] = defaultdict(list)
    for r in dup_slot_rows:
        dup_by_slot[r["storage_location"]].append(
            {
                "id": r["id"],
                "ebay_item_id": r["ebay_item_id"],
                "title": r["title"] or "",
                "card_name": r["card_name"] or "",
                "set_name": r["set_name"] or "",
                "card_number": r["card_number"] or "",
                "finish": r["finish"] or "",
            }
        )
    duplicate_slots = [{"storage_location": loc, "rows": rws} for loc, rws in dup_by_slot.items()]

    oversold_orders = find_oversold_orders()
    mixed_identity = find_mixed_identity_listings()

    orphan_count = len(reassignments) + len(unmatched_raw)
    return {
        "orphans": {
            "reassignments": reassignments,
            "unmatched": unmatched_raw,
        },
        "available_mismatches": available_mismatches,
        "false_ended": false_ended,
        "duplicate_slots": duplicate_slots,
        "oversold_orders": oversold_orders,
        "sync_gaps": sync_gaps,
        "mixed_identity": mixed_identity,
        "summary": {
            "total_checked": len(local_data),
            "orphan_count": orphan_count,
            "available_mismatch_count": len(available_mismatches),
            "false_ended_count": len(false_ended),
            "duplicate_slot_count": len(duplicate_slots),
            "oversold_order_count": len(oversold_orders),
            "sync_gap_count": len(sync_gaps),
            "mixed_identity_count": len(mixed_identity),
            "matched_count": matched,
        },
    }


async def repair_orphans_flow(
    cached: dict,
    *,
    repair_types: set[str] | None = None,
    verify_recent_hours: float | None = None,
) -> dict:
    """Execute orphan repairs and fix quantity mismatches.

    When *repair_types* is given, only run the specified phases:
    ``"orphans"``, ``"qty"``, ``"false_ended"``.  ``None`` runs all.

    *verify_recent_hours* additionally live-verifies listings that gained a copy
    in that window even when the cache agrees with local — the publish path
    revises eBay and writes the same number into the cache, so a revise eBay
    silently dropped leaves no cache-visible trace. The unattended audit passes
    this; interactive repairs skip it to stay fast.
    """
    run_all = repair_types is None
    active_ids = load_active_ids()
    disc = await asyncio.to_thread(find_all_discrepancies, cached, active_ids)
    reassignments = disc["orphans"]["reassignments"]
    unmatched = disc["orphans"]["unmatched"]
    available_mismatches = disc["available_mismatches"]

    # --- Phase 0: confirm orphan status from one paginated ActiveList scan ---
    # An inventory sync can miss live listings. Before moving any orphan rows,
    # refresh eBay's complete active-ID set in pages of 200 and recompute the
    # discrepancies against it. This replaces the old one-GetItem-per-orphan
    # verification, which turned 2,000 ended listings into 2,000 API calls.
    orphan_ids = [r["old_item_id"] for r in reassignments] + [u["ebay_item_id"] for u in unmatched]
    unverified: set[str] = set()
    handles_orphans = run_all or bool({"orphans", "retire_dead"} & (repair_types or set()))
    if orphan_ids and handles_orphans:
        try:
            # Reuse a very recent oracle, otherwise refresh it. A refresh costs
            # about N/200 calls and writes only after every page succeeds.
            active_ids = load_active_ids(max_age_hours=2.0)
            if active_ids is None:
                from app.services.ebay_inventory_cache.active_set import refresh_active_ids

                active_ids = await refresh_active_ids()
        except Exception as e:
            logger.warning("Could not refresh active listings; leaving %d orphan(s) untouched: %s", len(orphan_ids), e)
            active_ids = None

        if active_ids is None:
            unverified = set(orphan_ids)
            logger.warning(
                "Skipping %d orphan(s) because eBay's active-listing set is unavailable",
                len(unverified),
            )
            reassignments = []
            unmatched = []
        else:
            disc = await asyncio.to_thread(find_all_discrepancies, cached, active_ids)
            reassignments = disc["orphans"]["reassignments"]
            unmatched = disc["orphans"]["unmatched"]
            available_mismatches = disc["available_mismatches"]
        disc["orphans"]["reassignments"] = reassignments
        disc["orphans"]["unmatched"] = unmatched

    # --- Phase 0b: audit listings that just gained copies ---
    # The publish path revises eBay up and mirrors the new number into the cache,
    # so a revise eBay dropped on the floor (daily call limit, transient reject)
    # leaves local and cache agreeing on a quantity eBay never applied. Only a
    # live read finds those, and they are the ones that quietly under-advertise
    # stock for weeks.
    if verify_recent_hours:
        from datetime import UTC, datetime, timedelta

        since = (datetime.now(UTC) - timedelta(hours=verify_recent_hours)).isoformat()
        recent = await asyncio.to_thread(listings_with_rows_created_since, since)
        flagged = {m["ebay_item_id"] for m in available_mismatches}
        recent = [iid for iid in recent if iid not in flagged and iid.isdigit()]
        if recent:
            try:
                recent_live = await get_items_batch(recent)
            except Exception as e:  # best-effort audit; never fail the repair
                logger.warning("Could not live-verify %d recently-stocked listing(s): %s", len(recent), e)
                recent_live = {}
            local_counts = await asyncio.to_thread(available_counts_by_listing)
            for iid in recent:
                lv = recent_live.get(iid) or {}
                if lv.get("listing_status") != "Active" or "quantity_available" not in lv:
                    continue
                live_avail = lv["quantity_available"]
                local_avail = local_counts.get(iid, 0)
                if live_avail == local_avail:
                    continue
                available_mismatches.append(
                    {
                        "ebay_item_id": iid,
                        "title": lv.get("title", ""),
                        "sku": lv.get("sku", ""),
                        "ebay_available": live_avail,
                        "local_available": local_avail,
                        "direction": "ebay_over" if live_avail > local_avail else "ebay_under",
                        "gap": abs(live_avail - local_avail),
                        "recently_stocked": True,
                        **({"subtype": "oversell"} if live_avail > local_avail and local_avail == 0 else {}),
                    }
                )

    cache_map: dict[str, dict] = {}
    for it in cached.get("items", []):
        iid = it.get("item_id", "")
        if iid:
            if iid in cache_map:
                cache_map[iid]["quantity"] = cache_map[iid].get("quantity", 0) + it.get("quantity", 0)
                cache_map[iid]["quantity_sold"] = cache_map[iid].get("quantity_sold", 0) + it.get("quantity_sold", 0)
            else:
                cache_map[iid] = {**it}

    sem = asyncio.Semaphore(3)

    # --- Phase 1: orphan reassignment ---
    details: list[dict] = []
    revised_count = 0

    if reassignments and (run_all or "orphans" in repair_types):
        by_target: dict[str, list[dict]] = defaultdict(list)
        for r in reassignments:
            by_target[r["new_item_id"]].append(r)

        async def _repair_target(target_id: str, group: list[dict]) -> tuple[list[dict], int]:
            async with sem:

                def _do_db():
                    group_details = []
                    for r in group:
                        # Collision-safe: skips slots already on the target (and
                        # retires those phantoms) instead of rolling the whole
                        # migration back on the storage UNIQUE index.
                        count = reassign_listing_rows(r["old_item_id"], r["new_item_id"], retire_phantoms=True)
                        group_details.append({**r, "rows_updated": count})
                    with get_inventory_db() as conn:
                        row = conn.execute(
                            "SELECT COUNT(*) AS cnt FROM inventory WHERE ebay_item_id = ? AND status = 'available'",
                            (target_id,),
                        ).fetchone()
                    local_available = row["cnt"] if row else 0
                    return group_details, local_available

                group_details, local_available = await asyncio.to_thread(_do_db)

                ebay_qty = cache_map.get(target_id, {}).get("quantity", 0)
                ebay_revised = False
                if local_available != ebay_qty:
                    try:
                        result = await revise_listing(target_id, quantity=local_available)
                        if result.get("status") != "error":
                            ebay_revised = True
                    except RuntimeError:
                        pass

                for d in group_details:
                    d["ebay_revised"] = ebay_revised
                    d["ebay_qty_before"] = ebay_qty
                    d["ebay_qty_after"] = local_available if ebay_revised else ebay_qty
                return group_details, 1 if ebay_revised else 0

        target_results = await asyncio.gather(*[_repair_target(tid, grp) for tid, grp in by_target.items()])
        for grp_details, rev in target_results:
            details.extend(grp_details)
            revised_count += rev

    # --- Phase 2: fix available-quantity mismatches ---
    # ebay_under: revise eBay UP to local stock.
    # ebay_over: revise eBay DOWN to local stock — eBay advertises more than we
    #   have. "oversell" is always fixed; when local stock is 0 the listing is
    #   ENDED (EndItem) rather than revised to a zombie 0-quantity listing that
    #   lingers Active under out-of-stock control. "under_recorded" (eBay lists
    #   more than our positive tracked stock and its sold count agrees, so a real
    #   untracked card may exist) stays flagged for manual review rather than
    #   de-listing a possibly-live copy. Every action is live-verified against
    #   GetItem first, and a live-verified no-op reconciles the cache to eBay's
    #   real quantity so a phantom mismatch can't re-surface on the next run.
    available_fixes: list[dict] = []
    if not (run_all or "qty" in repair_types):
        available_mismatches = []

    async def _fix_mismatch(m: dict) -> tuple[dict, int]:
        async with sem:
            iid = m["ebay_item_id"]
            is_over = m["direction"] == "ebay_over"
            eligible = (
                m["direction"] == "ebay_under"
                or (is_over and m.get("subtype") == "oversell")
                or (is_over and m["local_available"] > 0)
            )
            if not eligible:
                return {**m, "status": "flagged", "verified_live": False}, 0

            live = await get_item(iid)
            if live.get("status") == "error":
                return {**m, "status": "error", "error": live.get("error", "GetItem failed"), "verified_live": False}, 0

            live_avail = live["quantity_available"]
            local_avail = m["local_available"]
            # Act only when live eBay still disagrees in the expected direction.
            # This keeps the over-branch from ever pushing eBay UP and the
            # under-branch from ever pushing it DOWN if state shifted since the
            # cache snapshot was taken.
            if m["direction"] == "ebay_under":
                needs_revise = live_avail < local_avail
            else:  # ebay_over (oversell or under_recorded)
                needs_revise = live_avail > local_avail
            if not needs_revise:
                # Phantom mismatch: live eBay already agrees (or has moved past)
                # local, so there's nothing to change. The preview is cache-based
                # (verify_qty=False) — if we don't reconcile the cache to what we
                # just read live, the stale entry re-surfaces this same "mismatch"
                # on every run and the repair never appears to stick. Write live
                # truth back so it self-heals after one pass.
                await asyncio.to_thread(_update_cache_item, iid, quantity=live_avail)
                return {**m, "ebay_available": live_avail, "status": "already_matched", "verified_live": True}, 0

            # Target available of 0 means the last copy is gone (oversell) — a
            # 0-quantity listing lingers as a zombie (out-of-stock control keeps
            # it Active), so END it instead of merely reviving it to 0. Don't
            # touch local rows (mark_ended=False): they're already sold/shipped,
            # and marking them 'ended' would clobber real pending sales.
            if local_avail == 0:
                try:
                    end_res = await end_listing(iid, mark_ended=False)
                except RuntimeError as e:
                    return {**m, "status": "error", "error": str(e), "verified_live": True}, 0
                already_ended = end_res.get("status") == "error" and _is_already_ended_error(end_res.get("error", ""))
                if end_res.get("status") == "ended" or already_ended:
                    # already_ended: eBay closed it out from under us — drop the
                    # cache entry so it stops re-surfacing (end_listing only prunes
                    # the cache on a clean EndItem).
                    if already_ended:
                        await asyncio.to_thread(_remove_cache_item, iid)
                    return {
                        **m,
                        "ebay_available": live_avail,
                        "new_ebay_qty": 0,
                        "status": "ended",
                        "verified_live": True,
                    }, 1
                return {
                    **m,
                    "ebay_available": live_avail,
                    "status": "error",
                    "error": end_res.get("error", "EndItem failed"),
                    "verified_live": True,
                }, 0

            try:
                # ReviseItem expects the desired AVAILABLE count. eBay adds the
                # already-sold count internally to its reported total.
                result = await revise_listing(iid, quantity=local_avail, quantity_sold=live["quantity_sold"])
                if result.get("status") != "error":
                    verified = await get_item(iid)
                    if verified.get("status") == "error":
                        return {
                            **m,
                            "ebay_available": live_avail,
                            "status": "error",
                            "error": f"Revision accepted but verification failed: {verified.get('error', 'GetItem failed')}",
                            "verified_live": False,
                        }, 0
                    verified_available = verified["quantity_available"]
                    if verified_available != local_avail:
                        # Undo the optimistic local cache value written by
                        # revise_listing. The live read is authoritative.
                        await asyncio.to_thread(_update_cache_item, iid, quantity=verified_available)
                        return {
                            **m,
                            "ebay_available": verified_available,
                            "status": "error",
                            "error": f"eBay retained quantity {verified_available}, expected {local_avail}",
                            "verified_live": True,
                        }, 0
                    return {
                        **m,
                        "ebay_available": live_avail,
                        "new_ebay_qty": local_avail,
                        "status": "revised",
                        "verified_live": True,
                    }, 1
                return {
                    **m,
                    "ebay_available": live_avail,
                    "status": "error",
                    "error": result.get("error", "Revise failed"),
                    "verified_live": True,
                }, 0
            except RuntimeError as e:
                return {**m, "status": "error", "error": str(e), "verified_live": True}, 0

    if available_mismatches:
        mismatch_results = await asyncio.gather(*[_fix_mismatch(m) for m in available_mismatches])
        for fix_result, rev in mismatch_results:
            available_fixes.append(fix_result)
            revised_count += rev

    # --- Phase 3: fix false-ended rows (ended in DB but listing still active) ---
    false_ended = disc.get("false_ended", []) if (run_all or "false_ended" in repair_types) else []
    false_ended_fixed = 0
    if false_ended:
        from app.db.inventory_db import unmark_listing_ended

        def _do_false_ended():
            total = 0
            for fe in false_ended:
                total += unmark_listing_ended(fe["ebay_item_id"])
            return total

        false_ended_fixed = await asyncio.to_thread(_do_false_ended)

    # --- Phase 4: retire orphans eBay confirms are gone ---
    # Deliberately NOT part of ``run_all``: the caller must ask for
    # ``"retire_dead"`` by name, so the unattended nightly audit never does this.
    # Every unmatched orphan still holds available stock (that is what makes it
    # an orphan), and marking those rows 'ended' takes real cards out of
    # inventory and out of the relist flow — a decision that belongs to a human,
    # even though eBay has confirmed the listing is gone.
    #
    # Held back regardless when the listing has an unshipped order: those rows
    # are the only record of what to pull off the shelf.
    retired: list[dict] = []
    if unmatched and not run_all and "retire_dead" in repair_types:
        from app.db.inventory_db import mark_listing_ended

        def _retire_dead_orphans() -> list[dict]:
            done = []
            with get_inventory_db() as conn:
                for u in unmatched:
                    iid = u["ebay_item_id"]
                    open_order = conn.execute(
                        "SELECT 1 FROM order_line_items oli "
                        "JOIN orders o ON o.ebay_order_id = oli.ebay_order_id "
                        "WHERE oli.ebay_item_id = ? AND o.status = 'AWAITING_SHIPMENT' LIMIT 1",
                        (iid,),
                    ).fetchone()
                    if open_order:
                        logger.info("Not retiring ended listing %s: it has an unshipped order", iid)
                        continue
                    done.append({**u, "rows_updated": mark_listing_ended(iid)})
            return done

        retired = await asyncio.to_thread(_retire_dead_orphans)
        if retired:
            logger.info("Retired %d listing(s) eBay confirms have ended", len(retired))
        unmatched = [u for u in unmatched if u["ebay_item_id"] not in {r["ebay_item_id"] for r in retired}]
        disc["orphans"]["unmatched"] = unmatched

    reconciliation = await asyncio.to_thread(reconcile_with_cache, load_cache() or cached)

    return {
        "status": "ok",
        "repaired": len(details),
        "rows_updated": sum(d["rows_updated"] for d in details),
        "ebay_revised": revised_count,
        "false_ended_fixed": false_ended_fixed,
        "details": details,
        "unmatched": unmatched,
        # Kept for response compatibility. The active-listing snapshot now
        # excludes live cache gaps before repair instead of healing per item.
        "healed_live_orphans": [],
        # Orphans eBay confirmed are ended; their rows are now 'ended'.
        "retired_dead_orphans": retired,
        # Orphans we could not reach eBay for this run — deliberately untouched.
        "unverified_orphans": sorted(unverified),
        # Locally-stocked listings the cache lost but the ActiveList oracle says
        # are live. Not orphans; the cache is what's wrong.
        "sync_gaps": disc.get("sync_gaps", []),
        "available_fixes": available_fixes,
        "reconciliation": {
            "matched": reconciliation["matched"],
            "ebay_over": reconciliation["ebay_over"],
            "ebay_under": reconciliation["ebay_under"],
            "total_over_gap": reconciliation["total_over_gap"],
            "total_under_gap": reconciliation["total_under_gap"],
        },
        # Detection-only: unfulfillable sales (no physical copy). Never auto-acted
        # on — surfaced so the user can refund or source the card.
        "oversold_orders": disc.get("oversold_orders", []),
        "summary": disc["summary"],
    }


def enrich_orders_with_locations(orders: list[dict]) -> None:
    """Enrich order line items with storage locations from inventory."""
    all_order_ids = [o.get("order_id", "") for o in orders if o.get("order_id")]
    locations_by_order = get_locations_by_orders_batch(all_order_ids)

    # A listing's SKU is the slot of the copy that seeded it, which may have
    # shipped long ago. It's only a usable pull location while a card is still
    # sitting there, so unresolved line items check stock before offering it.
    sku_stock = storage_stock_status(
        [li.get("sku", "").strip() for o in orders for li in o.get("line_items", []) if li.get("sku")]
    )

    # Inventory rows written before the publish path stored image_url are blank,
    # and the eBay cache is the only other place the picture lives. Without this
    # fallback the pull sheet prints those cards with no thumbnail unless someone
    # happens to open the Inventory page (the sole caller of the backfill) first.
    cached = load_cache()
    cache_images: dict[str, str] = {}
    if cached:
        for it in cached.get("items", []):
            iid, url = it.get("item_id"), it.get("image_url", "")
            if iid and url:
                cache_images[iid] = url
    healed: dict[str, str] = {}

    for order in orders:
        order_id = order.get("order_id", "")
        status = order.get("status", "")

        sold_locs = locations_by_order.get(order_id, [])
        sold_by_item: dict[str, list[dict]] = {}
        sold_by_sku: dict[str, list[dict]] = {}
        for loc in sold_locs:
            sold_by_item.setdefault(loc.get("ebay_item_id", ""), []).append(loc)
            sold_by_sku.setdefault(loc.get("storage_location", ""), []).append(loc)

        for li in order.get("line_items", []):
            item_id = li.get("item_id", "")
            sku = li.get("sku", "").strip()

            assigned = sold_by_item.get(item_id, []) or sold_by_sku.get(sku, [])
            if assigned:
                qty = li.get("quantity", 1)
                taken = assigned[:qty]
                del assigned[:qty]
                li["storage_location"] = taken[0]["storage_location"]
                li["storage_locations"] = [a["storage_location"] for a in taken]
                li["inventory_id"] = taken[0]["id"]
                li["inventory_ids"] = [a["id"] for a in taken]
                row_img = taken[0].get("image_url", "") or ""
                if not row_img and cache_images.get(item_id):
                    row_img = cache_images[item_id]
                    healed[item_id] = row_img
                li["image_url"] = row_img
                li["auto_sold"] = True
                li["card_name"] = taken[0].get("card_name", "") or ""
                li["set_name"] = taken[0].get("set_name", "") or ""
                li["card_number"] = taken[0].get("card_number", "") or ""
                li["condition"] = taken[0].get("condition", "") or ""
                li["finish"] = taken[0].get("finish", "") or ""
                # Always written (never left stale): the cached order objects are
                # re-enriched in place on every Orders fetch.
                li["location_unresolved"] = len(taken) < li.get("quantity", 1)
            elif status in ("AWAITING_SHIPMENT", "SHIPPED"):
                # sku_stock omits untracked slots — those keep the old behaviour
                # (the SKU is the only pointer we have). A tracked slot that's
                # empty is worse than no answer: it sends you to pull a card
                # that already shipped, which is how a qty-3 line ended up
                # showing one long-gone location.
                usable_sku = sku and not is_managed_sku(sku) and sku_stock.get(sku, True)
                if usable_sku:
                    li["storage_location"] = sku
                    li["storage_locations"] = [sku]
                else:
                    li["storage_location"] = None
                    li["storage_locations"] = []
                li["location_unresolved"] = True
                li["inventory_id"] = None
                li["inventory_ids"] = []
                li["image_url"] = cache_images.get(item_id, "")
                li["auto_sold"] = False
                li["card_name"] = ""
                li["set_name"] = ""
                li["card_number"] = ""
                li["condition"] = ""
                li["finish"] = ""
            else:
                loc_val = sku if sku and not is_managed_sku(sku) else None
                li["storage_location"] = loc_val
                li["storage_locations"] = [loc_val] if loc_val else []
                li["location_unresolved"] = False
                li["inventory_id"] = None
                li["inventory_ids"] = []
                li["image_url"] = ""
                li["auto_sold"] = False
                li["card_name"] = ""
                li["set_name"] = ""
                li["card_number"] = ""
                li["condition"] = ""
                li["finish"] = ""

    # Write back what the cache supplied: a sold-out listing leaves the cache
    # once it ends, and after that the picture is gone for good.
    if healed:
        backfill_image_urls(healed)
