"""Inventory router package — aggregates sub-routers under /api/inventory."""

import asyncio

from fastapi import APIRouter, Depends, Query, Request

from app.db.inventory_db import get_all_locations, get_inventory_by_listing
from app.routers.etag import etag_json_response
from app.routers.inventory.analytics import router as analytics_router
from app.routers.inventory.claims import router as claims_router
from app.routers.inventory.core import router as core_router
from app.routers.inventory.credits import router as credits_router
from app.routers.inventory.listing_health import router as listing_health_router
from app.routers.inventory.listings import router as listings_router
from app.routers.inventory.locations import router as locations_router
from app.routers.inventory.marketing import router as marketing_router
from app.routers.inventory.orders import router as orders_router
from app.routers.inventory.price_audit import router as price_audit_router
from app.routers.inventory.repair import router as repair_router
from app.routers.inventory.scans import router as scans_router
from app.services.dev_mode import require_dev_mode
from app.services.inventory_service import enrich_listings_with_cache

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


@router.get("")
async def list_inventory(
    request: Request,
    view: str = Query("by_listing", description="'by_listing' or 'flat'"),
    status: str | None = Query(None, description="Filter by status"),
):
    """List local inventory — grouped by eBay listing, enriched with cache data."""
    if view == "by_listing":

        def _do_listing():
            listings = get_inventory_by_listing()
            # scan availability is deliberately loaded by /scan-locations after
            # the table paints; building its cold index takes ~14 seconds.
            enrich_listings_with_cache(listings, include_scans=False)
            return listings

        listings = await asyncio.to_thread(_do_listing)

        if status:
            listings = [l for l in listings if any(loc["status"] == status for loc in l["locations"])]
        else:
            listings = [l for l in listings if l["active"] or l.get("available_count", 0) > 0 or l.get("title")]
        return etag_json_response(request, {"listings": listings, "total": len(listings)})
    locations = await asyncio.to_thread(get_all_locations, status=status)
    return etag_json_response(request, {"locations": locations, "total": len(locations)})


router.include_router(core_router)
router.include_router(locations_router)
router.include_router(listings_router)
router.include_router(repair_router)
router.include_router(scans_router)
router.include_router(orders_router)
router.include_router(price_audit_router)
router.include_router(listing_health_router)
router.include_router(analytics_router)
router.include_router(marketing_router)
router.include_router(claims_router, dependencies=[Depends(require_dev_mode)])
router.include_router(credits_router, dependencies=[Depends(require_dev_mode)])
