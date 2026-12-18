"""Listing health endpoints: stale-listings, refresh, refresher-settings, listing-health, aspect-audit, health-settings."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.db.settings_db import get_setting, save_setting
from app.routers.etag import etag_json_response
from app.services.ebay_inventory_cache import cache_age_seconds, load_cache
from app.services.ebay_listing_refresher import (
    get_stale_listings as find_stale_listings,
)
from app.services.ebay_listing_refresher import (
    refresh_listings as do_refresh_listings,
)

router = APIRouter()


# ---------------------------------------------------------------------------
# Listing Refresher
# ---------------------------------------------------------------------------


@router.get("/stale-listings")
async def get_stale_listings_endpoint(
    threshold_days: int = Query(90, ge=30, le=365),
    skip_with_sales: bool = Query(False),
    skip_views_over: int | None = Query(None, ge=0),
    skip_watchers_over: int | None = Query(None, ge=0),
):
    """Scan for stale eBay listings older than the threshold."""

    def _do_stale():
        listings, skipped = find_stale_listings(threshold_days, skip_with_sales, skip_views_over, skip_watchers_over)
        age = cache_age_seconds()
        cached = load_cache()
        fetched_at = cached.get("metadata", {}).get("fetched_at", 0) if cached else 0
        return listings, skipped, age, fetched_at

    listings, skipped, age, fetched_at = await asyncio.to_thread(_do_stale)
    return {
        "total": len(listings),
        "listings": listings,
        "skipped_by_traffic": skipped,
        "threshold_days": threshold_days,
        "cache_fetched_at": fetched_at,
        "cache_age_seconds": age,
    }


class RefreshListingsRequest(BaseModel):
    item_ids: list[str]


@router.post("/refresh-listings")
async def refresh_listings_endpoint(body: RefreshListingsRequest):
    """End and relist selected eBay listings to reset their age."""
    if not body.item_ids:
        raise HTTPException(400, "No listings to refresh")
    try:
        return await do_refresh_listings(body.item_ids)
    except RuntimeError as e:
        raise HTTPException(502, str(e))


class RefresherSettings(BaseModel):
    threshold_days: int = 90
    skip_with_sales: bool = False
    auto_refresh_enabled: bool = False
    # Skip listings already getting traffic (None disables the gate).
    skip_views_over: int | None = 50
    skip_watchers_over: int | None = 3
    # The daily auto job relists every stale (>= threshold_days), dead-stock-
    # eligible listing — exactly what "Refresh All" does — and soft-reindexes the
    # traffic'd remainder. Cooldown alone paces repeats; no per-run cap.
    # reindex_threshold_days / refresh_threshold_days are retained for back-compat
    # with previously persisted settings but are no longer used by the auto job.
    reindex_threshold_days: int = 45
    refresh_threshold_days: int = 120
    cooldown_days: int = 14


@router.get("/refresher-settings")
async def get_refresher_settings():
    """Load listing refresher settings."""
    import json as _json

    raw = await asyncio.to_thread(get_setting, "refresher_settings")
    if raw:
        try:
            return {"settings": _json.loads(raw)}
        except (ValueError, TypeError):
            pass
    return {"settings": RefresherSettings().model_dump()}


@router.put("/refresher-settings")
async def save_refresher_settings(body: RefresherSettings):
    """Persist listing refresher settings."""
    import json as _json

    await asyncio.to_thread(save_setting, "refresher_settings", _json.dumps(body.model_dump()))
    return {"status": "saved"}


@router.get("/refresher-status")
async def get_refresher_status():
    """Return the last automatic-refresh run summary (counts + timestamp)."""
    import json as _json

    raw = await asyncio.to_thread(get_setting, "refresher_last_run")
    if raw:
        try:
            return {"last_run": _json.loads(raw)}
        except (ValueError, TypeError):
            pass
    return {"last_run": None}


@router.post("/refresher/run-now")
async def run_refresher_now(dry_run: bool = Query(False)):
    """Run the tiered auto re-indexer now (manual trigger).

    ``dry_run=true`` returns the planned soft/hard/skip counts without touching
    eBay — use it to preview before enabling the automatic daily job.
    """
    import contextlib
    import json as _json

    from app.services.ebay_listing_refresher import run_auto_refresh

    raw = await asyncio.to_thread(get_setting, "refresher_settings")
    settings_dict = RefresherSettings().model_dump()
    if raw:
        with contextlib.suppress(ValueError, TypeError):
            settings_dict = {**settings_dict, **_json.loads(raw)}

    try:
        return await run_auto_refresh(settings_dict, dry_run=dry_run)
    except RuntimeError as e:
        raise HTTPException(502, str(e))


@router.get("/listing-metrics")
async def get_listing_metrics_endpoint(request: Request):
    """Latest per-listing traffic snapshot (trailing-window views + watchers).

    Lightweight map for annotating listing tables; views cover the metrics
    sync's trailing listing window, not lifetime hit counts.
    """
    from app.db import metrics_db

    metrics = await asyncio.to_thread(metrics_db.get_latest_views_per_item)
    latest_date = await asyncio.to_thread(metrics_db.latest_metric_date)
    return etag_json_response(request, {"metrics": metrics, "latest_date": latest_date})


class MetricsOverrideRequest(BaseModel):
    views: int | None = None
    watchers: int | None = None


@router.patch("/listing-metrics/{item_id}")
async def override_listing_metrics_endpoint(item_id: str, body: MetricsOverrideRequest):
    """Manually correct views/watchers on a listing's latest metrics snapshot."""
    if body.views is None and body.watchers is None:
        raise HTTPException(400, "Nothing to update")
    from app.db import metrics_db

    await asyncio.to_thread(metrics_db.override_latest_metrics, item_id, body.views, body.watchers)
    return {"status": "updated", "item_id": item_id, "views": body.views, "watchers": body.watchers}


# ---------------------------------------------------------------------------
# Listing Health
# ---------------------------------------------------------------------------


@router.get("/listing-health")
async def listing_health_endpoint():
    """Run a full listing health scan."""
    from app.services.listing_health import run_health_audit

    result = await asyncio.to_thread(run_health_audit)
    return result


@router.get("/listing-health/cached")
async def listing_health_cached_endpoint():
    """Return cached health scan results."""
    from app.services.listing_health import load_cached_health

    cached = await asyncio.to_thread(load_cached_health)
    if cached:
        return cached
    return {
        "total_checked": 0,
        "avg_score": 0,
        "score_distribution": {},
        "total_fixable": 0,
        "scanned_at": None,
        "items": [],
    }


class HealthPreviewRequest(BaseModel):
    item_ids: list[str]


@router.post("/listing-health/preview")
async def listing_health_preview_endpoint(body: HealthPreviewRequest):
    """Generate fix previews for selected listings."""
    from app.services.listing_health import generate_fix_preview

    previews = await asyncio.to_thread(generate_fix_preview, body.item_ids)
    return {"previews": previews}


class HealthFixItem(BaseModel):
    item_id: str
    title: str | None = None
    specifics: dict[str, str] | None = None


class HealthApplyRequest(BaseModel):
    fixes: list[HealthFixItem]


@router.post("/listing-health/apply")
async def listing_health_apply_endpoint(body: HealthApplyRequest):
    """Apply optimization fixes to listings."""
    from app.services.listing_health import apply_fixes

    fixes = [{"item_id": f.item_id, "title": f.title, "specifics": f.specifics} for f in body.fixes]
    result = await apply_fixes(fixes)
    return result


class HealthReindexRequest(BaseModel):
    item_ids: list[str]


@router.post("/listing-health/reindex")
async def listing_health_reindex_endpoint(body: HealthReindexRequest):
    """Toggle handling time to trigger eBay re-indexing."""
    from app.services.listing_health import reindex_listings

    result = await reindex_listings(body.item_ids)
    return result


# ---------------------------------------------------------------------------
# Aspect Audit
# ---------------------------------------------------------------------------


@router.get("/aspect-audit")
async def aspect_audit_endpoint():
    """Run aspect mismatch audit."""
    from app.services.aspect_audit import run_aspect_audit

    return await asyncio.to_thread(run_aspect_audit)


@router.get("/aspect-audit/cached")
async def aspect_audit_cached_endpoint():
    """Return cached aspect audit results."""
    from app.services.aspect_audit import load_cached_audit

    cached = await asyncio.to_thread(load_cached_audit)
    if cached:
        return cached
    return {"total_checked": 0, "total_mismatched": 0, "scanned_at": None, "items": []}


class AspectFixItem(BaseModel):
    item_id: str
    specifics: dict[str, str] | None = None
    condition: str | None = None
    title: str | None = None


class AspectApplyRequest(BaseModel):
    fixes: list[AspectFixItem]


@router.post("/aspect-audit/apply")
async def aspect_audit_apply_endpoint(body: AspectApplyRequest):
    """Apply aspect corrections to listings."""
    from app.services.ebay_trading_api import revise_listing

    sem = asyncio.Semaphore(5)

    async def _apply_one(fix: AspectFixItem) -> dict:
        async with sem:
            try:
                result = await revise_listing(
                    fix.item_id,
                    item_specifics=fix.specifics if fix.specifics else None,
                    condition=fix.condition,
                    title=fix.title,
                )
                if result["status"] == "revised":
                    # ReviseItem/Inventory PUT acknowledgements only mean the
                    # request was accepted. Read the listing back before the UI
                    # clears it; otherwise a rejected/ignored field reappears on
                    # the next sync and looks like a rollback.
                    from app.services.ebay_trading_api import get_item

                    live = await get_item(fix.item_id)
                    if live.get("status") == "error":
                        return {
                            "item_id": fix.item_id,
                            "status": "error",
                            "error": f"Applied but verification failed: {live.get('error', 'GetItem failed')}",
                        }
                    mismatched = []
                    if fix.title is not None and live.get("title") != fix.title:
                        mismatched.append("Title")
                    live_aspects = live.get("aspects") or {}
                    for name, value in (fix.specifics or {}).items():
                        if live_aspects.get(name) != value:
                            mismatched.append(name)
                    if mismatched:
                        return {
                            "item_id": fix.item_id,
                            "status": "error",
                            "error": "eBay did not retain: " + ", ".join(mismatched[:5]),
                        }
                    return {"item_id": fix.item_id, "status": "applied"}
                return {"item_id": fix.item_id, "status": "error", "error": result.get("error", "Unknown")}
            except Exception as e:
                return {"item_id": fix.item_id, "status": "error", "error": str(e)}

    results = await asyncio.gather(*[_apply_one(fix) for fix in body.fixes])
    applied = sum(1 for r in results if r["status"] == "applied")
    errors = sum(1 for r in results if r["status"] == "error")
    return {"total": len(body.fixes), "applied": applied, "errors": errors, "results": list(results)}


# ---------------------------------------------------------------------------
# Health Settings
# ---------------------------------------------------------------------------


@router.get("/health-settings")
async def get_health_settings():
    """Load listing health dashboard settings."""
    raw = await asyncio.to_thread(get_setting, "listing_health_settings")
    if raw:
        import json

        return {"settings": json.loads(raw)}
    return {"settings": None}


class HealthSettings(BaseModel):
    optimize_threshold_days: int = 30
    reindex_threshold_days: int = 60
    refresh_threshold_days: int = 90
    min_score_threshold: int = 70


@router.put("/health-settings")
async def save_health_settings(body: HealthSettings):
    """Save listing health dashboard settings."""
    import json

    await asyncio.to_thread(save_setting, "listing_health_settings", json.dumps(body.model_dump()))
    return {"status": "saved"}
