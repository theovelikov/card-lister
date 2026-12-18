"""Core inventory endpoints: stats, check-existing, import, update-location, reconcile, export."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.db.inventory_db import (
    count_by_status,
    export_all,
    import_cache_to_inventory,
    search_inventory,
    search_listings_by_card,
    total_count,
    update_storage_location,
)
from app.db.tcgplayer_db import get_latest_export_prices
from app.db.tcgplayer_db import search_locations as search_tcgplayer_locations
from app.services.ebay_inventory_cache import load_cache

router = APIRouter()


@router.get("/search")
async def search_inventory_endpoint(
    q: str = Query(..., min_length=1, description="Free-text query over name, set, number, title, location"),
    limit: int = Query(40, ge=1, le=100),
    available_only: bool = Query(True),
):
    """Free-text card lookup, for the phone's Lookup screen.

    Returns a small, already-narrowed result set enriched with the live eBay
    price and thumbnail. The desktop Local Inventory view answers the same
    question by downloading every listing and filtering client-side; that
    payload is ~7.6 MB, which is the wrong shape for "where is this card".
    """
    rows = await asyncio.to_thread(search_inventory, q, limit, available_only)

    cache = await asyncio.to_thread(load_cache)
    cache_map: dict[str, dict] = {}
    if cache:
        for item in cache.get("items", []):
            if item.get("item_id"):
                cache_map[item["item_id"]] = item

    for row in rows:
        item = cache_map.get(row.get("ebay_item_id") or "")
        if not item:
            row["listed"] = False
            continue
        row["listed"] = True
        row["price"] = item.get("price")
        row["image_url"] = item.get("image_url", "")
        row["title"] = item.get("title") or row.get("title") or ""
        if item.get("resolved_condition"):
            row["condition"] = item["resolved_condition"]

    tcg_rows = await asyncio.to_thread(search_tcgplayer_locations, q, limit, available_only)
    if tcg_rows:
        tcg_prices = await asyncio.to_thread(get_latest_export_prices)
        for row in tcg_rows:
            row.update(
                channel="tcgplayer",
                ebay_item_id="",
                title="",
                listed=True,
                price=tcg_prices.get(row["tcgplayer_sku_id"]),
            )

    results = sorted(rows + tcg_rows, key=lambda r: (r.get("card_name") or r.get("title") or "").lower())[:limit]
    return {"results": results, "total": len(results), "query": q}


@router.get("/stats")
async def inventory_stats():
    """Inventory statistics."""
    by_status, total = await asyncio.gather(
        asyncio.to_thread(count_by_status),
        asyncio.to_thread(total_count),
    )
    return {
        "total": total,
        "available": by_status.get("available", 0),
        "sold": by_status.get("sold", 0),
        "shipped": by_status.get("shipped", 0),
        "ended": by_status.get("ended", 0),
    }


class CheckExistingCard(BaseModel):
    card_name: str
    set_name: str
    card_number: str = ""
    condition: str = "NM"
    finish: str = "Normal"
    language: str = "en"


class CheckExistingRequest(BaseModel):
    cards: list[CheckExistingCard]


@router.post("/check-existing")
async def check_existing_listings(body: CheckExistingRequest):
    """Check if cards already have active eBay listings."""

    def _do_check():
        cache_map: dict[str, list[dict]] = {}
        cached = load_cache()
        if cached:
            for it in cached.get("items", []):
                if it.get("item_id"):
                    cache_map.setdefault(it["item_id"], []).append(it)

        matches: dict[str, dict] = {}
        for card in body.cards:
            key = f"{card.card_name}|{card.set_name}|{card.card_number}|{card.finish}|{card.condition}|{card.language}"
            inv_rows = search_listings_by_card(card.card_name, card.set_name, card.card_number, card.language)
            if not inv_rows:
                continue

            exact_match = None
            related = []
            for row in inv_rows:
                item_id = row["ebay_item_id"]
                cache_items = cache_map.get(item_id, [])
                row_finish = row.get("finish", "").lower()
                cache_item = next(
                    (c for c in cache_items if c.get("finish", "").lower() == row_finish),
                    cache_items[0] if cache_items else None,
                )

                entry = {
                    "ebay_item_id": item_id,
                    "price": cache_item["price"] if cache_item else None,
                    "title": row.get("title") or (cache_item.get("title", "") if cache_item else ""),
                    "quantity": cache_item["quantity"] if cache_item else row.get("location_count", 1),
                    "finish": row.get("finish", ""),
                    "condition": row.get("condition", ""),
                }

                finish_match = (row.get("finish", "").lower() == card.finish.lower()) if row.get("finish") else False
                cond_match = (
                    (row.get("condition", "").upper() == card.condition.upper()) if row.get("condition") else True
                )

                if finish_match and cond_match and exact_match is None:
                    exact_match = entry
                else:
                    related.append(entry)

            if exact_match or related:
                matches[key] = {
                    "exact_match": exact_match,
                    "related": related,
                }

        return {"matches": matches}

    return await asyncio.to_thread(_do_check)


@router.post("/import")
async def import_from_cache():
    """Import eBay cache into local inventory database."""
    cached = await asyncio.to_thread(load_cache)
    if cached is None:
        raise HTTPException(status_code=404, detail="No eBay cache. Sync from eBay first.")

    result = await asyncio.to_thread(import_cache_to_inventory, cached)
    total = await asyncio.to_thread(total_count)
    return {
        "status": "ok",
        **result,
        "total_in_db": total,
    }


class UpdateLocationRequest(BaseModel):
    storage_location: str


@router.put("/{location_id}/location")
async def update_location(location_id: int, body: UpdateLocationRequest):
    """Manually update a storage location label."""
    await asyncio.to_thread(update_storage_location, location_id, body.storage_location)
    return {"status": "ok", "id": location_id}


@router.get("/reconcile")
async def reconcile_inventory():
    """Compare local inventory counts against eBay cache quantities."""
    cached = await asyncio.to_thread(load_cache)
    if cached is None:
        raise HTTPException(404, "No eBay cache. Sync from eBay first.")

    from app.db.inventory_db import reconcile_with_cache

    return await asyncio.to_thread(reconcile_with_cache, cached)


@router.get("/export")
async def export_inventory():
    """Full JSON dump of inventory for backup."""
    locations = await asyncio.to_thread(export_all)
    return {
        "total": len(locations),
        "locations": locations,
    }
