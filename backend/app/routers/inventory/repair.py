"""Repair endpoints: combinable, combine, orphan-preview, orphan-repair, mark-ended, ended-listings, relist-repair."""

from __future__ import annotations

import asyncio
import contextlib

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.db.inventory_db import update_row_title, update_rows_item_id
from app.services.ebay_inventory_cache import load_cache
from app.services.ebay_inventory_cache.active_set import load_active_ids
from app.services.ebay_trading_api import fetch_ended_listings, relist_item, revise_listing
from app.services.inventory_service import (
    build_combinable_groups,
    combine_listings_flow,
    find_all_discrepancies,
    repair_orphans_flow,
)
from app.services.order_sync import fetch_orders_and_sync

router = APIRouter()


@router.get("/combinable")
async def get_combinable_groups():
    """Find duplicate listing groups that can be combined."""
    cached = await asyncio.to_thread(load_cache)
    if cached is None:
        raise HTTPException(404, "No eBay cache. Sync from eBay first.")

    return await asyncio.to_thread(build_combinable_groups, cached)


class HideCombineItem(BaseModel):
    item_id: str
    title: str = ""


class HideCombineItemsRequest(BaseModel):
    items: list[HideCombineItem]


class UnhideCombineItemsRequest(BaseModel):
    item_ids: list[str]


@router.post("/combinable/hide")
async def hide_combine_items_endpoint(body: HideCombineItemsRequest):
    """Hide items from duplicate detection."""
    from app.services.combine_hidden import hide_combine_items

    count = await asyncio.to_thread(hide_combine_items, [item.model_dump() for item in body.items])
    return {"hidden": count}


@router.post("/combinable/unhide")
async def unhide_combine_items_endpoint(body: UnhideCombineItemsRequest):
    """Unhide items so they appear in duplicate detection again."""
    from app.services.combine_hidden import unhide_combine_items

    count = await asyncio.to_thread(unhide_combine_items, body.item_ids)
    return {"unhidden": count}


@router.get("/combinable/hidden")
async def get_hidden_combine_items_endpoint():
    """Get all items hidden from duplicate detection."""
    from app.services.combine_hidden import get_hidden_combine_items

    items = await asyncio.to_thread(get_hidden_combine_items)
    return {"items": items, "total": len(items)}


class CombineRequest(BaseModel):
    primary_item_id: str
    duplicate_item_ids: list[str]


@router.post("/combine")
async def combine_duplicate_listings(body: CombineRequest):
    """Combine duplicate listings into one on eBay."""
    if not body.duplicate_item_ids:
        raise HTTPException(400, "No duplicates to combine")

    cached = load_cache()
    if cached is None:
        raise HTTPException(404, "No eBay cache. Sync from eBay first.")

    try:
        result = await combine_listings_flow(
            body.primary_item_id,
            body.duplicate_item_ids,
            cached,
        )
    except RuntimeError as e:
        raise HTTPException(502, str(e))

    if "error" in result:
        raise HTTPException(404, result["error"])

    return result


@router.get("/repair-orphans/preview")
async def preview_orphan_repairs(fresh: bool = Query(False)):
    """Return the persisted nightly preview, or explicitly run a fresh scan."""
    from datetime import UTC, datetime

    from app.services.integrity_audit import (
        build_repair_preview,
        compute_repair_counts,
        load_repair_preview,
        save_repair_alert,
        save_repair_preview,
    )

    if not fresh:
        preview = await asyncio.to_thread(load_repair_preview)
        if preview is not None:
            return preview

        # Existing installs have an alert from last night but no full preview
        # artifact yet. Build it from local/cache state once, without thousands
        # of GetItem calls, then use it until the next nightly audit replaces it.
        cached = await asyncio.to_thread(load_cache)
        if cached is None:
            raise HTTPException(404, "No eBay cache. Sync from eBay first.")
        disc = await asyncio.to_thread(find_all_discrepancies, cached, load_active_ids())
        preview = build_repair_preview(
            disc,
            generated_at=datetime.now(UTC).isoformat(),
            source="cache_snapshot",
        )
        await asyncio.to_thread(save_repair_preview, preview)
        return preview

    # A manual refresh uses eBay's paginated ActiveList, roughly one request per
    # 200 listings. Never fan this out into one GetItem request per orphan.
    from app.routers.inventory.orders import _schedule_refresh
    from app.services.ebay_inventory_cache.active_set import refresh_active_ids
    from app.services.ebay_orders import peek_orders_cache

    _, orders_fresh = await asyncio.to_thread(peek_orders_cache)
    if not orders_fresh:
        _schedule_refresh(30)

    # Use the cached eBay listings as-is. A full GetSellerList refetch (thousands
    # of listings) would keep the modal from opening for minutes; the execute
    # path live-verifies every listing before it writes, so a slightly stale
    # preview can't cause a bad eBay change. Only fetch when there is no cache.
    cached = await asyncio.to_thread(load_cache)
    if cached is None:
        from app.services.ebay_inventory_cache import fetch_and_cache_inventory

        try:
            cached = await fetch_and_cache_inventory()
        except RuntimeError as e:
            raise HTTPException(502, str(e))

    try:
        active_ids = await refresh_active_ids()
    except Exception as e:
        raise HTTPException(502, f"Could not refresh eBay's active listing set: {e}") from e
    disc = await asyncio.to_thread(find_all_discrepancies, cached, active_ids)

    # Refresh the repair alert and cached modal so later opens are instant. Reuse
    # the disc we already computed (no recompute); errors=0 because the preview
    # only inspects, it doesn't execute repairs. save_repair_alert preserves the
    # existing dismissed_run_at.
    generated_at = datetime.now(UTC).isoformat()
    counts = compute_repair_counts(disc, errors=0)
    preview = build_repair_preview(disc, generated_at=generated_at, source="manual")
    await asyncio.to_thread(save_repair_preview, preview)
    await asyncio.to_thread(save_repair_alert, counts, generated_at)
    return preview


@router.get("/repair-alert")
async def get_repair_alert():
    """Current repair-alert state for the loud banner.

    Reflects the last nightly integrity audit (or manual preview). Shape:
    ``{has_issues, last_run_at, counts:{unmatched_orphans, oversold_orders,
    duplicate_slots, errors}, dismissed}`` where ``dismissed`` means the current
    ``last_run_at`` was already dismissed by the user.
    """
    from app.services.integrity_audit import repair_alert_response

    return await asyncio.to_thread(repair_alert_response)


@router.post("/repair-alert/dismiss")
async def dismiss_repair_alert_endpoint():
    """Dismiss the banner for the current run (re-surfaces on the next run)."""
    from app.services.integrity_audit import dismiss_repair_alert

    await asyncio.to_thread(dismiss_repair_alert)
    return {"ok": True}


@router.post("/repair-orphans")
async def repair_orphaned_inventory(types: str | None = None):
    """Execute orphan repairs: reassign local rows and revise eBay quantities."""
    # Force-fetch the freshest orders and sync them before mutating any eBay
    # quantity. This marks just-sold copies sold, so a Phase-2 "ebay_under"
    # revise can never bump a copy that already sold back up to advertised.
    try:
        await fetch_orders_and_sync(force=True)
    except RuntimeError as e:
        raise HTTPException(502, f"Could not refresh orders before repair: {e}")

    cached = await asyncio.to_thread(load_cache)
    if cached is None:
        raise HTTPException(404, "No eBay cache. Sync from eBay first.")

    type_set = set(types.split(",")) if types else None
    return await repair_orphans_flow(cached, repair_types=type_set)


class MarkEndedRequest(BaseModel):
    ebay_item_ids: list[str]


@router.post("/mark-ended")
async def mark_listings_ended(body: MarkEndedRequest):
    """Mark inventory rows as ended for listings that no longer exist on eBay."""
    from app.db.inventory_db import mark_listing_ended

    if not body.ebay_item_ids:
        raise HTTPException(400, "No item IDs provided")

    def _do_mark():
        results = []
        total_rows = 0
        for item_id in body.ebay_item_ids:
            count = mark_listing_ended(item_id)
            total_rows += count
            results.append({"ebay_item_id": item_id, "rows_updated": count})
        return results, total_rows

    results, total_rows = await asyncio.to_thread(_do_mark)

    return {
        "status": "ok",
        "total_marked": len(body.ebay_item_ids),
        "total_rows_updated": total_rows,
        "results": results,
    }


# ---------------------------------------------------------------------------
# Relist repair — undo errant combines by relisting ended listings
# ---------------------------------------------------------------------------


class RelistRepairItem(BaseModel):
    db_row_id: int
    ended_item_id: str
    new_title: str | None = None


class RelistRepairRequest(BaseModel):
    items: list[RelistRepairItem]
    source_item_id: str | None = None


@router.get("/ended-listings")
async def get_ended_listings(days: int = Query(60, ge=1, le=120)):
    """Fetch recently ended eBay listings worth relisting for the relist-repair flow.

    Filters out the noise the user doesn't want to see: listings that ended
    because they *sold out* (not relist candidates) and listings that have
    *already been relisted* (their SKU is live again in the active cache).
    """
    try:
        listings = await fetch_ended_listings(days_back=days)
    except RuntimeError as e:
        raise HTTPException(502, str(e))

    cached = await asyncio.to_thread(load_cache)
    active_skus = {it["sku"] for it in (cached.get("items", []) if cached else []) if it.get("sku")}

    recoverable = [
        listing
        for listing in listings
        if listing.get("quantity_sold", 0) < listing.get("quantity", 1)
        and not (listing.get("sku") and listing["sku"] in active_skus)
    ]

    return {"total": len(recoverable), "listings": recoverable}


@router.post("/relist-repair")
async def relist_and_repair(body: RelistRepairRequest):
    """Relist ended eBay listings and reassign local inventory rows."""
    from collections import defaultdict

    from app.db.inventory_db import get_inventory_db

    by_ended: dict[str, list[RelistRepairItem]] = defaultdict(list)
    for item in body.items:
        by_ended[item.ended_item_id].append(item)

    sem = asyncio.Semaphore(3)

    async def _relist_one(ended_id: str, rows: list[RelistRepairItem]) -> dict:
        async with sem:
            relist_result = await relist_item(ended_id)
            if relist_result["status"] != "relisted":
                return {
                    "ended_item_id": ended_id,
                    "status": "error",
                    "error": relist_result.get("error", "Relist failed"),
                    "db_row_ids": [r.db_row_id for r in rows],
                }

            new_item_id = relist_result["new_item_id"]
            row_ids = [r.db_row_id for r in rows]

            def _do_db():
                updated = update_rows_item_id(row_ids, new_item_id)
                for r in rows:
                    if r.new_title:
                        update_row_title(r.db_row_id, r.new_title)
                return updated

            updated = await asyncio.to_thread(_do_db)

            title_override = next((r.new_title for r in rows if r.new_title), None)
            if title_override:
                with contextlib.suppress(RuntimeError):
                    await revise_listing(new_item_id, title=title_override)

            # Make the new listing visible to the rest of the app immediately:
            # without a cache entry it reads as "not listed" (and its rows as
            # orphans) until the next full sync, hours away.
            with contextlib.suppress(Exception):
                from app.services.ebay_inventory_cache import inject_published_items
                from app.services.ebay_trading_read import get_item

                live = await get_item(new_item_id)
                if live.get("listing_status") == "Active":
                    from datetime import UTC, datetime

                    inject_published_items(
                        [
                            {
                                "item_id": new_item_id,
                                "title": live.get("title", ""),
                                "sku": live.get("sku", ""),
                                "quantity": live.get("quantity_available", 0),
                                "quantity_sold": live.get("quantity_sold", 0),
                                "price": live.get("price"),
                                "image_url": (live.get("picture_urls") or [""])[0],
                                "image_urls": live.get("picture_urls") or [],
                                "listing_status": "Active",
                                "start_time": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                                "aspects": {},
                            }
                        ]
                    )

            return {
                "ended_item_id": ended_id,
                "new_item_id": new_item_id,
                "status": "relisted",
                "rows_updated": updated,
                "db_row_ids": row_ids,
            }

    results = await asyncio.gather(*[_relist_one(eid, rows) for eid, rows in by_ended.items()])

    # Cooldown/attribution parity with the refresher's relists: log the new ids
    # so a just-relisted listing doesn't immediately resurface in Needs Attention.
    new_ids = [r["new_item_id"] for r in results if r.get("status") == "relisted" and r.get("new_item_id")]
    if new_ids:
        from app.db import metrics_db

        await asyncio.to_thread(metrics_db.record_actions, new_ids, "refresh")

    source_revised = None
    if body.source_item_id:

        def _get_source_qty():
            with get_inventory_db() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM inventory WHERE ebay_item_id = ? AND status = 'available'",
                    (body.source_item_id,),
                ).fetchone()
            return row["cnt"] if row else 0

        new_qty = await asyncio.to_thread(_get_source_qty)
        try:
            rev = await revise_listing(body.source_item_id, quantity=new_qty)
            source_revised = {
                "item_id": body.source_item_id,
                "new_quantity": new_qty,
                "status": rev.get("status", "unknown"),
            }
        except RuntimeError as e:
            source_revised = {
                "item_id": body.source_item_id,
                "status": "error",
                "error": str(e),
            }

    return {
        "status": "ok",
        "results": list(results),
        "source": source_revised,
    }
