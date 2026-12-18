"""
Duplicate listing detection and title variation for eBay.

Queries the seller's existing inventory to detect duplicate cards,
then generates varied titles using combinatorial suffixes built from
card attributes (type, subtype, artist, Pokedex number).

Supports two strategies for loading existing titles:
1. **Cache-first** (fast): reads the local inventory cache file written by
   ``ebay_inventory_cache.fetch_and_cache_inventory()``.
2. **Parallel API fallback**: when the cache is missing or stale, fetches
   pages from the eBay Inventory API concurrently instead of sequentially.
"""

from __future__ import annotations

import asyncio
import logging
import re
from itertools import combinations

import httpx

from app.models.card import Card
from app.services.ebay_constants import base_url as _base_url
from app.services.ebay_constants import headers as _headers
from app.services.ebay_export import _get_suffix_candidates, generate_title, sanitize_ebay_title
from app.services.retry import request_with_retries

logger = logging.getLogger(__name__)


def _card_key(card_name: str, set_name: str, card_number: str) -> str:
    """Normalize card identity for duplicate lookup."""
    return f"{card_name.lower().strip()}|{set_name.lower().strip()}|{card_number.strip()}"


def card_key_from_card(card: Card) -> str:
    return _card_key(card.display_name, card.display_set_name, card.number)


async def fetch_existing_titles(
    client: httpx.AsyncClient,
    token: str,
) -> dict[str, list[str]]:
    """Fetch all inventory items from the seller's eBay account.

    Returns a dict mapping card identity keys to lists of existing titles.
    """
    titles: dict[str, list[str]] = {}
    offset = 0
    limit = 100

    while True:
        resp = await client.get(
            f"{_base_url()}/sell/inventory/v1/inventory_item",
            headers=_headers(token),
            params={"limit": str(limit), "offset": str(offset)},
            timeout=15.0,
        )
        if resp.status_code != 200:
            logger.warning(
                "Failed to fetch inventory items (status %s), skipping dedup",
                resp.status_code,
            )
            return titles

        data = resp.json()
        items = data.get("inventoryItems", [])

        for item in items:
            product = item.get("product", {})
            title = product.get("title", "")
            aspects = product.get("aspects", {})

            name = aspects.get("Card Name", [""])[0]
            set_name = aspects.get("Set", [""])[0]
            number = aspects.get("Card Number", [""])[0]

            if not name:
                continue

            key = _card_key(name, set_name, number)
            titles.setdefault(key, []).append(title)

        total = data.get("total", 0)
        offset += limit
        if offset >= total or not items:
            break

    logger.info("Fetched %d existing inventory items for dedup", sum(len(v) for v in titles.values()))
    return titles


# ---------------------------------------------------------------------------
# Parallel API fallback — fetches pages concurrently when cache is unavailable
# ---------------------------------------------------------------------------

_PARALLEL_PAGE_LIMIT = 200
_PARALLEL_CONCURRENCY = 8


async def _fetch_page(
    client: httpx.AsyncClient,
    token: str,
    offset: int,
    sem: asyncio.Semaphore,
) -> list[dict]:
    """Fetch a single page of inventory items under a concurrency semaphore."""
    async with sem:
        try:
            resp = await request_with_retries(
                lambda: client.get(
                    f"{_base_url()}/sell/inventory/v1/inventory_item",
                    headers=_headers(token),
                    params={"limit": str(_PARALLEL_PAGE_LIMIT), "offset": str(offset)},
                    timeout=30.0,
                ),
                retry_exceptions=(httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError),
                label=f"Parallel fetch page offset={offset}",
            )
        except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError):
            return []
        if resp.status_code == 200:
            return resp.json().get("inventoryItems", [])
        logger.warning("Parallel fetch page offset=%d failed (status %s)", offset, resp.status_code)
        return []


async def fetch_existing_titles_parallel(
    client: httpx.AsyncClient,
    token: str,
) -> dict[str, list[str]]:
    """Like ``fetch_existing_titles`` but fetches pages concurrently.

    1. Fetches page 0 to learn ``total``.
    2. Fires remaining pages in parallel (up to ``_PARALLEL_CONCURRENCY``).
    """
    # First page — also gives us the total count (retry on transient errors)
    try:
        resp = await request_with_retries(
            lambda: client.get(
                f"{_base_url()}/sell/inventory/v1/inventory_item",
                headers=_headers(token),
                params={"limit": str(_PARALLEL_PAGE_LIMIT), "offset": "0"},
                timeout=30.0,
            ),
            retry_exceptions=(httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError),
            label="Parallel fetch first page",
        )
    except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError):
        logger.warning("Parallel fetch first page failed after 3 attempts, skipping dedup")
        return {}
    if resp.status_code != 200:
        logger.warning("Parallel fetch first page failed (status %s), skipping dedup", resp.status_code)
        return {}

    data = resp.json()
    first_items = data.get("inventoryItems", [])
    total = data.get("total", 0)

    # Fire remaining pages concurrently
    sem = asyncio.Semaphore(_PARALLEL_CONCURRENCY)
    remaining_offsets = list(range(_PARALLEL_PAGE_LIMIT, total, _PARALLEL_PAGE_LIMIT))

    page_results = await asyncio.gather(
        *[_fetch_page(client, token, off, sem) for off in remaining_offsets],
    )

    all_items = first_items
    for page_items in page_results:
        all_items.extend(page_items)

    # Build the same card_key -> [titles] dict as the sequential version
    titles: dict[str, list[str]] = {}
    for item in all_items:
        product = item.get("product", {})
        title = product.get("title", "")
        aspects = product.get("aspects", {})
        name = aspects.get("Card Name", [""])[0]
        set_name = aspects.get("Set", [""])[0]
        number = aspects.get("Card Number", [""])[0]
        if not name:
            continue
        key = _card_key(name, set_name, number)
        titles.setdefault(key, []).append(title)

    logger.info(
        "Parallel-fetched %d inventory items (%d pages) for dedup",
        len(all_items),
        1 + len(remaining_offsets),
    )
    return titles


# ---------------------------------------------------------------------------
# Cache-based dedup — avoids eBay API calls entirely
# ---------------------------------------------------------------------------

# For dedup purposes, a cache up to 24 hours old is acceptable.  The only risk
# is missing titles from listings created since the last cache refresh, and
# within-batch dedup already covers the current session.
_DEDUP_CACHE_MAX_AGE_SECONDS = 24 * 3600


def build_existing_titles_from_cache() -> dict[str, list[str]] | None:
    """Build a ``card_key -> [titles]`` dict from the local inventory cache.

    Returns ``None`` when no usable cache exists (caller should fall back to
    API-based fetching).  Uses a generous staleness threshold (24 h) since
    missing a very recent title only risks a duplicate title, not data loss.
    """
    from app.services.ebay_inventory_cache import cache_age_seconds, load_cache

    cached = load_cache()
    if not cached:
        return None
    age = cache_age_seconds()
    if age is not None and age > _DEDUP_CACHE_MAX_AGE_SECONDS:
        logger.info("Inventory cache too old for dedup (%.0fs), falling back to API", age)
        return None

    titles: dict[str, list[str]] = {}
    for item in cached.get("items", []):
        title = (item.get("title") or "").strip()
        if not title:
            continue

        aspects = item.get("aspects", {})
        name = aspects.get("Card Name", "")
        set_name = aspects.get("Set", "")
        number = aspects.get("Card Number", "")

        if name:
            # Ideal path: full card-key-based dedup
            key = _card_key(name, set_name, number)
            titles.setdefault(key, []).append(title)
        else:
            # Fallback: store under a sentinel key so we can still
            # check title uniqueness via _title_exists in generate_varied_title.
            # The "__all_titles__" key is never generated by card_key_from_card,
            # so it won't collide with real card keys.
            titles.setdefault("__all_titles__", []).append(title)

    logger.info(
        "Built dedup dict from cache: %d keyed titles, %d unkeyed titles",
        sum(len(v) for k, v in titles.items() if k != "__all_titles__"),
        len(titles.get("__all_titles__", [])),
    )
    return titles


def _normalize_title(title: str) -> str:
    """Normalize a title for duplicate comparison."""
    return re.sub(r"[^a-z0-9]", "", title.lower())


def _title_exists(title: str, existing: list[str]) -> bool:
    """Check if a normalized version of title already exists."""
    norm = _normalize_title(title)
    return any(_normalize_title(t) == norm for t in existing)


def _fit_suffix(base_title: str, suffix: str, max_len: int = 80) -> str:
    """Append suffix to title, truncating the base if needed to fit."""
    candidate = f"{base_title} {suffix}"
    if len(candidate) <= max_len:
        return candidate
    # Truncate base to make room: base + space + suffix
    available = max_len - len(suffix) - 1
    if available < 20:
        # Suffix too long relative to title, just truncate everything
        return candidate[:max_len]
    truncated = base_title[:available].rsplit(" ", 1)[0]
    return f"{truncated} {suffix}"


def generate_varied_title(
    card: Card,
    finish: str,
    template: str,
    condition: str,
    existing_titles: dict[str, list[str]] | None,
    language: str = "",
) -> str:
    """Generate a title, varying it if the card already has listings.

    Uses combinatorial suffixes from card attributes to create unique titles.
    With N available attributes, this produces up to 2^N - 1 unique variations
    before falling back to numeric disambiguation.
    """
    base_title = generate_title(card, finish, template, condition, language=language)

    if not existing_titles:
        return base_title

    key = card_key_from_card(card)
    existing = existing_titles.get(key, [])
    # Also check unkeyed titles from cache entries that lacked aspects
    all_titles = existing_titles.get("__all_titles__", [])

    if not _title_exists(base_title, existing) and not _title_exists(base_title, all_titles):
        return base_title

    # Try combinatorial suffixes: singles, then pairs, then triples, etc.
    candidates = _get_suffix_candidates(card)
    # Filter out candidates whose text is already in the base title
    candidates = [c for c in candidates if c.lower() not in base_title.lower()]

    # Try combinations of increasing length
    for r in range(1, len(candidates) + 1):
        for combo in combinations(candidates, r):
            suffix = " ".join(combo)
            varied = _fit_suffix(base_title, suffix)
            varied = sanitize_ebay_title(varied)
            if not _title_exists(varied, existing) and not _title_exists(varied, all_titles):
                return varied

    # All combinations exhausted — use numeric fallback
    counter = 2
    while True:
        suffix = f"({counter})"
        varied = _fit_suffix(base_title, suffix)
        varied = sanitize_ebay_title(varied)
        if not _title_exists(varied, existing) and not _title_exists(varied, all_titles):
            return varied
        counter += 1
        if counter > 999:
            # Safety valve
            return varied
