"""Performance analytics endpoints — traffic, funnel, segments, diagnoses, actions.

Mounted under ``/api/inventory`` (see ``routers/inventory/__init__.py``).
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

router = APIRouter()


# ---------------------------------------------------------------------------
# Auth / sync
# ---------------------------------------------------------------------------


@router.get("/analytics/auth-check")
async def analytics_auth_check():
    """Probe the Analytics API to detect whether a scope re-consent is needed."""
    from datetime import UTC, datetime, timedelta

    from app.services.ebay_analytics import AnalyticsAuthError, fetch_traffic_by_day
    from app.services.ebay_auth import get_auth_status

    status = await asyncio.to_thread(get_auth_status)
    if not status.get("connected"):
        return {"connected": False, "needs_reconsent": False}

    end = datetime.now(UTC).date() - timedelta(days=2)
    try:
        await fetch_traffic_by_day(end, end)
        return {"connected": True, "needs_reconsent": False}
    except AnalyticsAuthError:
        return {"connected": True, "needs_reconsent": True}
    except Exception as e:
        # Connected and scoped, but the probe failed for another reason
        # (e.g. transient rate limit) — don't force a re-consent prompt.
        return {"connected": True, "needs_reconsent": False, "warning": str(e)}


class SyncRequest(BaseModel):
    backfill: bool = False


@router.post("/analytics/sync")
async def analytics_sync(body: SyncRequest | None = None):
    """Pull eBay traffic + watchers into the daily metrics table."""
    from app.services.ebay_analytics import AnalyticsAuthError
    from app.services.metrics_sync import sync_metrics

    backfill = bool(body and body.backfill)
    try:
        return await sync_metrics(backfill=backfill)
    except AnalyticsAuthError as e:
        raise HTTPException(403, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))


@router.get("/sync/status")
def sync_status():
    """Live progress for the in-flight eBay sync (inventory cache + analytics).

    Shared, single-flight state — polled by the frontend while a sync runs.
    """
    from app.services.sync_progress import get_progress

    return get_progress()


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


@router.get("/analytics")
async def analytics_dashboard(days: int = Query(90, ge=7, le=365)):
    """Compute and return the full Performance dashboard payload."""
    from app.services.portfolio_analytics import build_performance_dashboard

    return await asyncio.to_thread(build_performance_dashboard, days, True)


@router.get("/analytics/cached")
async def analytics_dashboard_cached():
    """Return the last computed dashboard payload, or an empty shell.

    Also kicks off a background recompute when the payload is older than a
    day, so the tab self-heals without a manual refresh (the stale data is
    still returned immediately; the next load gets the fresh build).
    """
    from app.services.portfolio_analytics import load_cached_dashboard, rebuild_dashboard_async

    cached = await asyncio.to_thread(load_cached_dashboard)
    if cached:
        await asyncio.to_thread(rebuild_dashboard_async, 24)
        return cached
    return {"computed_at": None, "windows": {}, "diagnoses": []}


# ---------------------------------------------------------------------------
# Set coverage (listed-vs-total per set, default reverse-holo scope)
# ---------------------------------------------------------------------------


@router.get("/set-coverage")
async def set_coverage(
    scope: str = Query("reverse_holo", pattern="^(reverse_holo|holo|normal|all)$"),
    language: str = Query("en"),
):
    """Per-set audit of distinct cards listed live on eBay vs total in the set."""
    from app.services.set_coverage import build_set_coverage

    return await asyncio.to_thread(build_set_coverage, scope, language)


@router.get("/set-coverage/cached")
async def set_coverage_cached(
    scope: str = Query("reverse_holo", pattern="^(reverse_holo|holo|normal|all)$"),
    language: str = Query("en"),
):
    """Return the last computed coverage payload, kicking off a stale rebuild.

    Falls back to a fresh build (which warms the cache) when nothing is cached.
    """
    from app.services.set_coverage import build_set_coverage, load_cached_set_coverage, rebuild_set_coverage_async

    cached = await asyncio.to_thread(load_cached_set_coverage, scope, language)
    if cached:
        await asyncio.to_thread(rebuild_set_coverage_async, scope, language, 24)
        return cached
    return await asyncio.to_thread(build_set_coverage, scope, language)


@router.get("/set-coverage/{set_id}")
async def set_coverage_detail(
    set_id: str,
    scope: str = Query("reverse_holo", pattern="^(reverse_holo|holo|normal|all)$"),
    language: str = Query("en"),
):
    """Every in-scope card in one set with its image and live-eBay listed status."""
    from app.services.set_coverage import build_set_detail

    detail = await asyncio.to_thread(build_set_detail, set_id, scope, language)
    if detail is None:
        raise HTTPException(404, f"No cards found for set '{set_id}' ({language})")
    return detail


class FinancesSyncRequest(BaseModel):
    days: int = 90


@router.post("/analytics/finances/sync")
async def analytics_finances_sync(body: FinancesSyncRequest | None = None):
    """Pull Finances API transactions → per-order fees/labels/refunds/net."""
    from app.services.ebay_finances import FinancesAuthError, FinancesError, sync_finances

    try:
        return await sync_finances(days=body.days if body else 90)
    except FinancesAuthError as e:
        raise HTTPException(403, str(e))
    except FinancesError as e:
        raise HTTPException(502, str(e))


@router.get("/analytics/finances/auth-check")
async def analytics_finances_auth_check():
    """Probe the Finances API to detect whether a scope re-consent is needed."""
    from datetime import UTC, datetime, timedelta

    from app.services.ebay_auth import get_auth_status
    from app.services.ebay_finances import FinancesAuthError, fetch_transactions

    status = await asyncio.to_thread(get_auth_status)
    if not status.get("connected"):
        return {"connected": False, "needs_reconsent": False}
    end = datetime.now(UTC)
    try:
        await fetch_transactions(end - timedelta(days=1), end)
        return {"connected": True, "needs_reconsent": False}
    except FinancesAuthError:
        return {"connected": True, "needs_reconsent": True}
    except Exception as e:
        return {"connected": True, "needs_reconsent": False, "warning": str(e)}


@router.post("/analytics/market-backfill")
async def analytics_market_backfill():
    """One-time backfill: stamp historical sold line items with a market-price
    proxy (today's market) so sold-vs-market covers old sales. New sales get
    exact snapshots at order-sync time."""
    from app.services.market_snapshot import backfill_market_proxy

    return await asyncio.to_thread(backfill_market_proxy)


@router.get("/analytics/listing/{item_id}/trend")
async def analytics_listing_trend(item_id: str, days: int = Query(90, ge=7, le=180)):
    """Per-listing daily traffic/watcher series for the sparkline."""
    from app.services.portfolio_analytics import listing_trend

    series = await asyncio.to_thread(listing_trend, item_id, days)
    return {"item_id": item_id, "series": series}


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


class PriceDrop(BaseModel):
    item_id: str
    new_price: float


class PriceDropRequest(BaseModel):
    drops: list[PriceDrop]


@router.post("/analytics/price-drop")
async def analytics_price_drop(body: PriceDropRequest):
    """Lower the price on selected listings (conversion-problem action)."""
    from app.services.listing_health import apply_price_drops

    if not body.drops:
        raise HTTPException(400, "No price drops provided")
    drops = [{"item_id": d.item_id, "new_price": d.new_price} for d in body.drops]
    return await apply_price_drops(drops)


class SendOfferRequest(BaseModel):
    item_ids: list[str]
    discount_pct: int = 10
    message: str = ""


@router.post("/analytics/send-offer")
async def analytics_send_offer(body: SendOfferRequest):
    """Send offers to watchers/interested buyers for selected listings."""
    from app.services.ebay_negotiation import send_offer_to_watchers

    if not body.item_ids:
        raise HTTPException(400, "No listings selected")
    if not 1 <= body.discount_pct <= 80:
        raise HTTPException(400, "discount_pct must be between 1 and 80")
    try:
        return await send_offer_to_watchers(body.item_ids, body.discount_pct, body.message)
    except RuntimeError as e:
        raise HTTPException(502, str(e))


@router.get("/analytics/eligible-offers")
async def analytics_eligible_offers():
    """Listing IDs eligible for Send Offer (eBay's own eligibility check)."""
    from app.services.ebay_negotiation import find_eligible_listings

    try:
        ids = await find_eligible_listings()
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    return {"eligible_item_ids": ids, "total": len(ids)}
