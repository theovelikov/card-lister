"""
eBay pricing lookup via the Browse API (active listings) and
Marketplace Insights API (completed/sold listings).

Requires ebay_client_id at minimum. When credentials are missing,
returns only pre-built search URLs for manual lookup.
"""

from __future__ import annotations

import logging
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote_plus

import httpx

logger = logging.getLogger(__name__)

import contextlib

from app.config import settings, stored_ebay_keys
from app.models.card import EbayListing
from app.services.ebay_constants import EBAY_CATEGORY_CCG_SINGLES

BROWSE_SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
INSIGHTS_SEARCH_URL = "https://api.ebay.com/buy/marketplace_insights/v1_beta/item_sales/search"
TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"

_token_cache: dict[str, tuple[str, float]] = {}


def _build_search_url(q: str, sold: bool = False) -> str:
    """Build an eBay web search URL for manual lookup."""
    encoded = quote_plus(q)
    base = f"https://www.ebay.com/sch/i.html?_nkw={encoded}&_sacat={EBAY_CATEGORY_CCG_SINGLES}"
    if sold:
        base += "&LH_Sold=1&LH_Complete=1"
    return base


def _production_keys() -> tuple[str, str]:
    stored = stored_ebay_keys()
    return (
        settings.ebay_client_id or stored.get("client_id", ""),
        settings.ebay_client_secret or stored.get("client_secret", ""),
    )


async def _get_cached_token(client: httpx.AsyncClient, scope: str, cache_key: str) -> str | None:
    """Get a cached OAuth2 client credentials token, refreshing if expired."""
    client_id, client_secret = _production_keys()
    if not client_id or not client_secret:
        return None

    if cache_key in _token_cache:
        token, expires_at = _token_cache[cache_key]
        if time.time() < expires_at - 60:
            return token

    resp = await client.post(
        TOKEN_URL,
        data={"grant_type": "client_credentials", "scope": scope},
        auth=(client_id, client_secret),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )

    if resp.status_code != 200:
        return None

    data = resp.json()
    token = data["access_token"]
    expires_in = data.get("expires_in", 7200)
    _token_cache[cache_key] = (token, time.time() + expires_in)
    return token


async def _get_oauth_token(client: httpx.AsyncClient) -> str | None:
    token = await _get_cached_token(client, "https://api.ebay.com/oauth/api_scope", f"{_production_keys()[0]}:browse")
    if token:
        return token
    from app.services.ebay_auth import get_user_token

    return await get_user_token()


async def _get_insights_token(client: httpx.AsyncClient) -> str | None:
    return await _get_cached_token(
        client, "https://api.ebay.com/oauth/api_scope/buy.marketplace.insights", f"{_production_keys()[0]}:insights"
    )


def _extract_prices(items: list[dict], price_key: str) -> list[float]:
    prices = []
    for item in items:
        val = item.get(price_key, {}).get("value")
        if val:
            with contextlib.suppress(ValueError, TypeError):
                prices.append(float(val))
    return prices


def _low_percentile(prices: list[float], pct: float = 0.20) -> float | None:
    """Outlier-resistant low-end estimate: the value at `pct` through the
    ascending price list. Tracks the realistic asking floor without chasing the
    single cheapest (often a mis-grade/typo) listing. Returns None for an empty
    list; collapses to the minimum for tiny samples."""
    if not prices:
        return None
    ordered = sorted(prices)
    idx = round(pct * (len(ordered) - 1))
    return round(ordered[idx], 2)


@dataclass
class EbayPriceResult:
    q: str
    active_listings: int = 0
    active_low: float | None = None
    active_median: float | None = None
    active_high: float | None = None
    active_floor: float | None = None
    sold_count: int = 0
    sold_low: float | None = None
    sold_median: float | None = None
    sold_avg: float | None = None
    search_url: str = ""
    sold_url: str = ""
    api_available: bool = False


async def _fetch_api_prices(
    client: httpx.AsyncClient,
    q: str,
    *,
    url: str,
    token: str | None,
    sort: str,
    items_key: str,
    price_key: str,
) -> tuple[int, list[float]] | None:
    """Generic eBay API price fetcher. Returns None if auth unavailable."""
    if not token:
        return None

    params = {
        "q": q,
        "category_ids": EBAY_CATEGORY_CCG_SINGLES,
        "limit": "50",
        "sort": sort,
        "filter": "buyingOptions:{FIXED_PRICE}",
    }

    resp = await client.get(
        url,
        params=params,
        headers={"Authorization": f"Bearer {token}"},
        timeout=10.0,
    )

    if resp.status_code != 200:
        return (0, [])

    data = resp.json()
    items = data.get(items_key, [])
    return (data.get("total", len(items)), _extract_prices(items, price_key))


async def _fetch_browse_prices(
    client: httpx.AsyncClient,
    q: str,
) -> tuple[int, list[float]] | None:
    """Fetch active listing prices from eBay Browse API."""
    token = await _get_oauth_token(client)
    return await _fetch_api_prices(
        client,
        q,
        url=BROWSE_SEARCH_URL,
        token=token,
        sort="price",
        items_key="itemSummaries",
        price_key="price",
    )


async def _fetch_insights_sold(
    client: httpx.AsyncClient,
    q: str,
) -> tuple[int, list[float]] | None:
    """Fetch sold prices from eBay Marketplace Insights API.

    Insights is a gated Limited-Release API; when the scope is not granted the
    token is None and this returns None. Graded slabs are now priced from Browse
    API active listings (see lookup_ebay_prices / price_audit), so there is no
    Playwright sold-comp scraping fallback here.
    """
    token = await _get_insights_token(client)
    return await _fetch_api_prices(
        client,
        q,
        url=INSIGHTS_SEARCH_URL,
        token=token,
        sort="newlyListed",
        items_key="itemSales",
        price_key="lastSoldPrice",
    )


async def lookup_ebay_prices(q: str) -> EbayPriceResult:
    """Look up eBay active and sold prices for a card."""
    result = EbayPriceResult(
        q=q,
        search_url=_build_search_url(q, sold=False),
        sold_url=_build_search_url(q, sold=True),
    )

    async with httpx.AsyncClient() as client:
        try:
            browse_result = await _fetch_browse_prices(client, q)
        except Exception:
            logger.warning("Browse API failed for: %s", q, exc_info=True)
            browse_result = None
        if browse_result is not None:
            result.api_available = True
            active_count, active_prices = browse_result
            result.active_listings = active_count

            if active_prices:
                result.active_low = round(min(active_prices), 2)
                result.active_high = round(max(active_prices), 2)
                result.active_median = round(statistics.median(active_prices), 2)
                result.active_floor = _low_percentile(active_prices)

        try:
            insights_result = await _fetch_insights_sold(client, q)
        except Exception:
            logger.warning("Sold price lookup failed for: %s", q, exc_info=True)
            insights_result = None
        if insights_result is not None:
            sold_count, sold_prices = insights_result
            result.sold_count = sold_count

            if sold_prices:
                result.sold_low = round(min(sold_prices), 2)
                result.sold_avg = round(statistics.mean(sold_prices), 2)
                result.sold_median = round(statistics.median(sold_prices), 2)

    return result


async def _fetch_api_listings(
    client: httpx.AsyncClient,
    q: str,
    *,
    url: str,
    token: str | None,
    sort: str,
    max_limit: int,
    items_key: str,
    parse_item: Callable[[dict], EbayListing | None],
    limit: int = 20,
) -> list[EbayListing] | None:
    """Generic eBay API listing fetcher. Returns None if auth unavailable."""
    if not token:
        return None

    params = {
        "q": q,
        "category_ids": EBAY_CATEGORY_CCG_SINGLES,
        "limit": str(min(limit, max_limit)),
        "sort": sort,
        "filter": "buyingOptions:{FIXED_PRICE}",
    }

    resp = await client.get(
        url,
        params=params,
        headers={"Authorization": f"Bearer {token}"},
        timeout=10.0,
    )

    if resp.status_code != 200:
        return []

    data = resp.json()
    listings: list[EbayListing] = []
    for item in data.get(items_key, []):
        parsed = parse_item(item)
        if parsed is not None:
            listings.append(parsed)
    return listings


def _parse_browse_item(item: dict) -> EbayListing | None:
    """Parse a single Browse API item summary into an EbayListing."""
    price_val = item.get("price", {}).get("value")
    if not price_val:
        return None
    try:
        price = float(price_val)
    except (ValueError, TypeError):
        return None

    shipping_val = (
        (item.get("shippingOptions", [{}])[0].get("shippingCost", {}).get("value"))
        if item.get("shippingOptions")
        else None
    )
    shipping = float(shipping_val) if shipping_val else None

    image = (
        item.get("thumbnailImages", [{}])[0].get("imageUrl")
        if item.get("thumbnailImages")
        else item.get("image", {}).get("imageUrl")
    )

    return EbayListing(
        title=item.get("title", ""),
        price=price,
        shipping_cost=shipping,
        condition=item.get("condition", ""),
        image_url=image,
        item_url=item.get("itemWebUrl", ""),
        seller_name=item.get("seller", {}).get("username"),
        listing_date=item.get("itemCreationDate"),
    )


def _parse_insights_item(item: dict) -> EbayListing | None:
    """Parse a single Marketplace Insights item sale into an EbayListing."""
    val = item.get("lastSoldPrice", {}).get("value")
    if not val:
        return None
    try:
        price = float(val)
    except (ValueError, TypeError):
        return None

    return EbayListing(
        title=item.get("title", ""),
        price=price,
        condition=item.get("condition", ""),
        image_url=item.get("image", {}).get("imageUrl"),
        item_url="",
        seller_name=item.get("seller", {}).get("username"),
        sold_date=item.get("lastSoldDate"),
    )


async def _fetch_browse_listings(
    client: httpx.AsyncClient,
    q: str,
    limit: int = 20,
) -> list[EbayListing] | None:
    """Fetch active listing details from eBay Browse API."""
    token = await _get_oauth_token(client)
    return await _fetch_api_listings(
        client,
        q,
        url=BROWSE_SEARCH_URL,
        token=token,
        sort="price",
        max_limit=50,
        items_key="itemSummaries",
        parse_item=_parse_browse_item,
        limit=limit,
    )


async def _fetch_insights_sold_listings(
    client: httpx.AsyncClient,
    q: str,
    limit: int = 20,
) -> list[EbayListing] | None:
    """Fetch sold listing details from eBay Marketplace Insights API.

    Insights is a gated Limited-Release API; returns None when the scope is not
    granted. No Playwright scraping fallback (it was bot-walled and unreliable).
    """
    token = await _get_insights_token(client)
    return await _fetch_api_listings(
        client,
        q,
        url=INSIGHTS_SEARCH_URL,
        token=token,
        sort="newlyListed",
        max_limit=200,
        items_key="itemSales",
        parse_item=_parse_insights_item,
        limit=limit,
    )


@dataclass
class EbayListingsResult:
    listings: list[EbayListing]
    api_available: bool = False
    search_url: str = ""


async def search_ebay_listings(
    q: str,
    sold: bool = False,
    limit: int = 20,
) -> EbayListingsResult:
    """Search eBay for individual listings (active or sold)."""
    search_url = _build_search_url(q, sold=sold)

    fetch_fn = _fetch_insights_sold_listings if sold else _fetch_browse_listings

    async with httpx.AsyncClient() as client:
        listings = await fetch_fn(client, q, limit)
        return EbayListingsResult(
            listings=listings or [],
            api_available=listings is not None,
            search_url=search_url,
        )
