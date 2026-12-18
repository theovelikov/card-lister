"""Promoted Listings + markdown sale endpoints (eBay Marketing API).

Mounted under ``/api/inventory`` (see ``routers/inventory/__init__.py``).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter()

# Boosted rates are capped so a slow-day bump can't quietly eat the margin on
# cheap cards (default Promoted Listings General rates run ~2-13%).
MAX_AD_RATE_PCT = 15.0
DEFAULT_BASE_RATE_PCT = 3.0


def _http_error(e: Exception) -> HTTPException:
    from app.services.ebay_marketing import MarketingAuthError, MarketingStoreRequiredError

    if isinstance(e, MarketingStoreRequiredError):
        return HTTPException(409, str(e))
    if isinstance(e, MarketingAuthError):
        return HTTPException(403, str(e))
    return HTTPException(502, str(e))


@router.get("/marketing/campaigns")
async def marketing_campaigns():
    from app.services.ebay_marketing import MarketingError, get_campaigns

    try:
        campaigns = await get_campaigns()
    except MarketingError as e:
        raise _http_error(e)
    return {"campaigns": campaigns, "total": len(campaigns)}


class AdSyncRequest(BaseModel):
    days: int = 30


@router.post("/marketing/sync")
async def marketing_sync(body: AdSyncRequest | None = None):
    """Force a Promoted Listings report pull into ``ad_metrics_daily`` now.

    Shares the actual fetch with the automatic freshness pass
    (``metrics_sync.sync_ad_metrics``), which already refreshes ad metrics on
    the same daily cadence as traffic/watchers — this endpoint just lets the
    user refresh on demand. Reports lag ~1-2 days and poll asynchronously, so
    the call can take a minute.
    """
    from app.services.ebay_marketing import MarketingError
    from app.services.metrics_sync import sync_ad_metrics_tracked

    try:
        return await sync_ad_metrics_tracked(days=body.days if body else 30)
    except MarketingError as e:
        raise _http_error(e)


class AdBoostRequest(BaseModel):
    item_ids: list[str]
    boost_pts: float = 3.0
    campaign_id: str | None = None


@router.post("/marketing/ad-boost")
async def marketing_ad_boost(body: AdBoostRequest):
    """Raise Promoted Listings ad rates on the given listings (slow-day lever).

    Listings already in the campaign get current rate + boost (capped);
    listings not in it are added at base + boost. Old rates are logged for
    one-click revert, and the action feeds the effectiveness card.
    """
    from app.db import ads_db, metrics_db
    from app.services.ebay_marketing import (
        MarketingError,
        bulk_create_ads,
        bulk_update_ad_rates,
        get_campaign_ads,
        get_campaigns,
        usable_campaign,
    )

    if not body.item_ids:
        raise HTTPException(400, "No listings selected")
    if not 0.5 <= body.boost_pts <= 10:
        raise HTTPException(400, "boost_pts must be between 0.5 and 10")

    try:
        if body.campaign_id:
            campaigns = await get_campaigns()
            campaign = next((c for c in campaigns if c["campaign_id"] == body.campaign_id), None)
            if campaign and not campaign["supports_listing_rates"]:
                raise HTTPException(
                    409,
                    "That campaign uses dynamic/smart ad rates — per-listing boosts only work on "
                    "fixed-rate campaigns. Create a fixed-rate Promoted Listings campaign for boosts.",
                )
        else:
            campaign = await usable_campaign()
        if not campaign:
            raise HTTPException(
                409,
                "No running fixed-rate Promoted Listings campaign found. Create one on eBay "
                "(Promoted Listings General, fixed ad rate), then retry.",
            )
        cid = campaign["campaign_id"]

        current = await get_campaign_ads(cid)
        try:
            base = float(campaign.get("bid_percentage") or DEFAULT_BASE_RATE_PCT)
        except (TypeError, ValueError):
            base = DEFAULT_BASE_RATE_PCT

        updates: list[tuple[str, float]] = []
        creates: list[tuple[str, float]] = []
        changes: list[dict] = []
        for iid in dict.fromkeys(body.item_ids):
            old = current.get(iid)
            new = min(MAX_AD_RATE_PCT, (old if old is not None else base) + body.boost_pts)
            (updates if old is not None else creates).append((iid, new))
            changes.append({"item_id": iid, "old_bid_pct": old, "new_bid_pct": new})

        results: dict[str, str] = {}
        if updates:
            results.update(await bulk_update_ad_rates(cid, updates))
        if creates:
            results.update(await bulk_create_ads(cid, creates))
    except MarketingError as e:
        raise _http_error(e)

    boosted = [iid for iid, status in results.items() if status == "ok"]
    applied_changes = [c for c in changes if c["item_id"] in boosted]
    await asyncio.to_thread(ads_db.record_ad_rate_changes, cid, applied_changes)
    if boosted:
        await asyncio.to_thread(metrics_db.record_actions, boosted, "ad_boost")
    errors = {iid: s for iid, s in results.items() if s != "ok"}
    return {"campaign_id": cid, "boosted": len(boosted), "errors": errors}


@router.post("/marketing/ad-boost/revert")
async def marketing_ad_boost_revert():
    """Restore pre-boost ad rates for every un-reverted boost."""
    from app.db import ads_db
    from app.services.ebay_marketing import MarketingError, bulk_update_ad_rates

    open_changes = await asyncio.to_thread(ads_db.open_ad_rate_changes)
    if not open_changes:
        return {"reverted": 0}

    by_campaign: dict[str, list[dict]] = {}
    for c in open_changes:
        by_campaign.setdefault(c["campaign_id"], []).append(c)

    reverted_ids: list[int] = []
    try:
        for cid, changes in by_campaign.items():
            rates = [(c["item_id"], c["old_bid_pct"]) for c in changes if c["old_bid_pct"] is not None]
            if rates:
                results = await bulk_update_ad_rates(cid, rates)
                ok = {iid for iid, s in results.items() if s == "ok"}
                reverted_ids.extend(c["id"] for c in changes if c["item_id"] in ok)
            # Boosts that *created* the ad (old rate None) have nothing to
            # restore — mark them reverted so they don't pile up.
            reverted_ids.extend(c["id"] for c in changes if c["old_bid_pct"] is None)
    except MarketingError as e:
        raise _http_error(e)

    await asyncio.to_thread(ads_db.mark_ad_rates_reverted, reverted_ids)
    return {"reverted": len(reverted_ids)}


class MarkdownRequest(BaseModel):
    item_ids: list[str]
    pct: int = 10
    start_date: str  # ISO date or datetime, seller-local interpreted as-is
    end_date: str
    name: str = ""


def _listing_image(item_ids: list[str]) -> str | None:
    from app.services.ebay_inventory_cache import load_cache

    wanted = set(item_ids)
    for item in (load_cache() or {}).get("items", []):
        if item.get("item_id") in wanted and item.get("image_url"):
            return item["image_url"]
    return None


@router.post("/marketing/markdown")
async def marketing_create_markdown(body: MarkdownRequest):
    """Schedule an eBay-side percentage-off markdown sale."""
    from app.db import metrics_db
    from app.services.ebay_marketing import MarketingError, create_markdown

    if not body.item_ids:
        raise HTTPException(400, "No listings selected")
    if not 5 <= body.pct <= 80:
        raise HTTPException(400, "pct must be between 5 and 80")
    try:
        start = datetime.fromisoformat(body.start_date)
        end = datetime.fromisoformat(body.end_date)
    except ValueError:
        raise HTTPException(400, "Invalid start/end date")
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    if end <= start:
        raise HTTPException(400, "end_date must be after start_date")
    image_url = await asyncio.to_thread(_listing_image, body.item_ids)
    if not image_url:
        raise HTTPException(400, "None of the selected listings has a photo for the sale banner")

    name = body.name or f"Slow-day sale {start.date().isoformat()}"
    try:
        promo_id = await create_markdown(name, start, end, body.item_ids, body.pct, image_url)
    except MarketingError as e:
        raise _http_error(e)

    # Stamp the action at the markdown's start (not now) and record its end +
    # depth so action_effectiveness attributes sales over the live window.
    await asyncio.to_thread(
        metrics_db.record_actions,
        body.item_ids,
        "markdown",
        created_at=start.isoformat(),
        window_end=end.isoformat(),
        detail=float(body.pct),
    )
    return {"promotion_id": promo_id, "name": name, "items": len(body.item_ids), "pct": body.pct}


@router.get("/marketing/markdowns")
async def marketing_list_markdowns():
    from app.services.ebay_marketing import MarketingError, list_markdowns

    try:
        markdowns = await list_markdowns()
    except MarketingError as e:
        raise _http_error(e)
    return {"markdowns": markdowns, "total": len(markdowns)}


@router.delete("/marketing/markdown/{promotion_id:path}")
async def marketing_delete_markdown(promotion_id: str):
    from app.services.ebay_marketing import MarketingError, delete_markdown

    try:
        await delete_markdown(promotion_id)
    except MarketingError as e:
        raise _http_error(e)
    return {"status": "deleted"}
