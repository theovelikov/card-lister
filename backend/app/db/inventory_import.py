"""Import and reconciliation logic for eBay cache → local inventory."""

from __future__ import annotations

import re

from app.db.inventory_db import (
    DuplicateSlotError,
    add_location,
    count_live_locations,
    get_inventory_db,
    location_exists,
)
from app.services.condition_resolution import is_managed_sku
from app.services.title_parsing import extract_language, normalize_language, parse_condition_finish


def import_cache_to_inventory(cache_data: dict) -> dict:
    """Import cached eBay listings into the local inventory database.

    Only imports CCG Singles (category 183454).
    Skips items already in the database (dedup on ebay_item_id + storage_location).

    Returns {imported: N, skipped: N, filtered: N}.
    """
    items = cache_data.get("items", [])
    imported = 0
    skipped = 0
    filtered = 0

    for item in items:
        category_id = item.get("category_id", "")
        if category_id and category_id != "183454":
            filtered += 1
            continue

        ebay_item_id = item.get("item_id", "")
        sku = item.get("sku", "").strip()

        if sku and not is_managed_sku(sku):
            storage_location = sku
        else:
            storage_location = "Missing SKU"

        # A listing we already track has its copies accounted for. Re-importing
        # by SKU alone would re-add a row whenever the SKU has gone stale --
        # after a slot is relabelled, or once the listing absorbed copies from
        # another box -- silently inflating the count of physical cards.
        if ebay_item_id and (location_exists(ebay_item_id, storage_location) or count_live_locations(ebay_item_id)):
            skipped += 1
            continue

        aspects = item.get("aspects", {})
        card_name = aspects.get("Card Name", "")
        set_name = aspects.get("Set", "")
        card_number = aspects.get("Card Number", "")

        title = item.get("title", "")
        condition, finish = parse_condition_finish(title)
        if item.get("finish"):
            # Prefer the cache's Finish aspect, but strip any trailing number: a
            # stray HP ("Reverse Holo 120") once leaked into finish from an old
            # title parser, and a finish never legitimately ends in digits. This
            # stops a malformed cache value from re-introducing that corruption.
            finish = re.sub(r"\s+\d{2,3}$", "", item["finish"]).strip() or finish
        image_url = item.get("image_url", "")

        try:
            add_location(
                ebay_item_id=ebay_item_id,
                storage_location=storage_location,
                title=title,
                card_name=card_name,
                set_name=set_name,
                card_number=card_number,
                condition=condition,
                finish=finish,
                image_url=image_url,
                language=normalize_language(extract_language(title)),
            )
        except DuplicateSlotError:
            # Slot already held by another listing — skip rather than duplicate.
            skipped += 1
            continue
        imported += 1

    return {"imported": imported, "skipped": skipped, "filtered": filtered}


def reconcile_with_cache(cache_data: dict) -> dict:
    """Compare local inventory row counts against eBay cache quantities.

    Returns a report with mismatches in both directions:
    - ``ebay_over``: eBay has more available than we track locally
    - ``ebay_under``: eBay has fewer available than we track locally
    - ``matched``: counts agree

    Only considers CCG Singles (category 183454).
    """
    items = cache_data.get("items", [])

    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT ebay_item_id, MAX(title) AS title, "
            "  SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) AS available "
            "FROM inventory "
            "WHERE ebay_item_id IS NOT NULL "
            "GROUP BY ebay_item_id"
        ).fetchall()
    local_counts: dict[str, int] = {r["ebay_item_id"]: r["available"] for r in rows}
    local_titles: dict[str, str] = {r["ebay_item_id"]: r["title"] or "" for r in rows}

    cache_ids: set[str] = set()
    matched = 0
    ebay_over: list[dict] = []
    ebay_under: list[dict] = []

    for item in items:
        category_id = item.get("category_id", "")
        if category_id and category_id != "183454":
            continue

        item_id = item.get("item_id", "")
        if not item_id:
            continue

        cache_ids.add(item_id)
        cache_qty = item.get("quantity", 0)
        local_qty = local_counts.get(item_id, 0)

        if cache_qty == local_qty:
            matched += 1
        elif cache_qty > local_qty and local_qty == 0:
            pass
        elif cache_qty > local_qty:
            ebay_over.append(
                {
                    "ebay_item_id": item_id,
                    "title": item.get("title", ""),
                    "sku": item.get("sku", ""),
                    "ebay_qty": cache_qty,
                    "local_qty": local_qty,
                    "gap": cache_qty - local_qty,
                }
            )
        else:
            ebay_under.append(
                {
                    "ebay_item_id": item_id,
                    "title": item.get("title", ""),
                    "sku": item.get("sku", ""),
                    "ebay_qty": cache_qty,
                    "local_qty": local_qty,
                    "gap": local_qty - cache_qty,
                }
            )

    not_in_cache: list[dict] = []
    for item_id, available in local_counts.items():
        if item_id and item_id not in cache_ids and available > 0:
            not_in_cache.append(
                {
                    "ebay_item_id": item_id,
                    "title": local_titles.get(item_id, ""),
                    "local_qty": available,
                }
            )
    not_in_cache.sort(key=lambda x: -x["local_qty"])

    ebay_over.sort(key=lambda x: -x["gap"])
    ebay_under.sort(key=lambda x: -x["gap"])

    return {
        "matched": matched,
        "ebay_over": ebay_over,
        "ebay_under": ebay_under,
        "total_over_gap": sum(e["gap"] for e in ebay_over),
        "total_under_gap": sum(e["gap"] for e in ebay_under),
        "not_in_cache": not_in_cache,
        "total_not_in_cache": len(not_in_cache),
    }
