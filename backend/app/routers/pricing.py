"""Pricing lookup API endpoints (eBay + TCGPlayer)."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.services.ebay_pricing import lookup_ebay_prices, search_ebay_listings
from app.services.price_enrichment import enrich_cards, refresh_card_price

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/pricing", tags=["pricing"])


@router.get("/ebay")
async def get_ebay_prices(
    q: str = Query(..., description="Search query (e.g. listing title)"),
):
    """Look up active and sold eBay prices for a card."""
    try:
        result = await lookup_ebay_prices(q)
    except Exception:
        logger.exception("eBay price lookup failed for: %s", q)
        from app.services.ebay_pricing import EbayPriceResult, _build_search_url

        result = EbayPriceResult(
            q=q,
            search_url=_build_search_url(q, sold=False),
            sold_url=_build_search_url(q, sold=True),
        )
    return {
        "q": result.q,
        "active_listings": result.active_listings,
        "active_low": result.active_low,
        "active_median": result.active_median,
        "active_high": result.active_high,
        "sold_count": result.sold_count,
        "sold_low": result.sold_low,
        "sold_median": result.sold_median,
        "sold_avg": result.sold_avg,
        "search_url": result.search_url,
        "sold_url": result.sold_url,
        "api_available": result.api_available,
    }


@router.get("/ebay/listings")
async def get_ebay_listings(
    q: str = Query(..., description="Search query (e.g. listing title)"),
    sold: bool = Query(False, description="Search sold/completed listings"),
    limit: int = Query(20, ge=1, le=50, description="Max listings to return"),
):
    """Search eBay for individual listings (active or sold)."""
    try:
        result = await search_ebay_listings(q, sold, limit)
    except Exception:
        logger.exception("eBay listings search failed for: %s", q)
        from app.services.ebay_pricing import EbayListingsResult, _build_search_url

        result = EbayListingsResult(
            listings=[],
            search_url=_build_search_url(q, sold=sold),
        )
    return {
        "listings": [listing.model_dump() for listing in result.listings],
        "api_available": result.api_available,
        "search_url": result.search_url,
    }


# --- TCGPlayer pricing via TCGCSV ---


class EnrichRequest(BaseModel):
    card_ids: list[str]
    force: bool = False


@router.post("/tcgplayer/enrich")
async def enrich_tcgplayer_prices(request: EnrichRequest):
    """
    Fetch TCGPlayer prices for a batch of card IDs.

    Returns cached prices for fresh entries and fetches from TCGCSV
    for stale or missing ones. Typically called after card identification.
    """
    if not request.card_ids:
        raise HTTPException(400, "No card IDs provided")
    if len(request.card_ids) > 500:
        raise HTTPException(400, "Maximum 500 card IDs per request")

    try:
        # TCGCSV fetches are sync network IO — keep them off the event loop
        # so price enrichment can't stall every other request.
        prices = await asyncio.to_thread(enrich_cards, request.card_ids, force=request.force)
    except Exception:  # Route-level boundary: map all service failures to 502
        logger.exception("Error enriching TCGPlayer prices")
        raise HTTPException(502, "Failed to fetch prices from TCGCSV")

    return {"prices": prices}


@router.post("/tcgplayer/refresh/{card_id}")
async def refresh_tcgplayer_price(card_id: str):
    """Force-refresh TCGPlayer price for a single card, ignoring cache."""
    try:
        price = await asyncio.to_thread(refresh_card_price, card_id)
    except Exception:  # Route-level boundary: map all service failures to 502
        logger.exception("Error refreshing price for %s", card_id)
        raise HTTPException(502, "Failed to fetch price from TCGCSV")

    return {"card_id": card_id, "price": price}
