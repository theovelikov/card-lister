"""Graded comp pricing (eBay active-listing comps per grade)."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from app.services.cache_store import JsonCacheFile
from app.services.ebay_pricing import EbayPriceResult, lookup_ebay_prices
from app.services.grading import Grading

logger = logging.getLogger(__name__)

_GRADED_PRICE_CACHE_FILE = JsonCacheFile("graded_price_cache.json")

# Graded slabs are priced from eBay Browse API *active* listings for the exact
# grade (the Marketplace Insights sold API is gated, and scraping sold pages got
# bot-walled). Require a minimum number of active listings before trusting the
# floor enough to flag a reprice; below that we protect the listing (no target,
# no Update button). Active asking prices run above realized sales, so apply a
# conservative haircut to the low-percentile floor — better to slightly
# underprice a slab (it sells) than overprice it (it sits, wrongly flagged).
MIN_GRADED_ACTIVE = 3
GRADED_ACTIVE_SOLD_FACTOR = 0.90
GRADED_COMP_CONCURRENCY = 5


@dataclass
class GradedJob:
    key: str
    query: str


def _load_graded_price_cache() -> dict[str, dict]:
    return _GRADED_PRICE_CACHE_FILE.load({})


def _save_graded_price_cache(cache: dict[str, dict]) -> None:
    _GRADED_PRICE_CACHE_FILE.save(cache)


def _build_graded_query(item: dict, grading: Grading, card_data: dict | None) -> str:
    """eBay sold-comp query for a graded slab.

    Matched cards get a clean "{name} {set} {company} {grade}" query; unmatched
    slabs fall back to the listing title, which already names the card + grade.
    """
    if card_data:
        parts = [
            card_data.get("name") or "",
            card_data.get("set_name") or "",
            grading.company or "",
            grading.grade or "",
        ]
        query = " ".join(p for p in parts if p).strip()
        if query and grading.company and grading.grade:
            return query
    return (item.get("title") or "").strip()


def _graded_cache_key(card_id: str | None, grading: Grading, query: str) -> str:
    company = grading.company or "?"
    grade = grading.grade or "?"
    if card_id:
        return f"{card_id}:{company}:{grade}"
    return f"q:{query}:{company}:{grade}"


def _comp_entry_from_result(result: EbayPriceResult | None, query: str, now: float) -> dict:
    """Normalize an eBay Browse lookup into a graded cache entry (the
    active-listing floor for the slab's grade; empty results cached too)."""
    if result is None:
        return {
            "active_floor": None,
            "active_count": 0,
            "active_median": None,
            "search_url": "",
            "query": query,
            "fetched_at": now,
        }
    return {
        "active_floor": result.active_floor,
        "active_count": result.active_listings,
        "active_median": result.active_median,
        "search_url": result.search_url,
        "query": query,
        "fetched_at": now,
    }


async def _gather_graded_comps(jobs: list[GradedJob]) -> dict[str, EbayPriceResult | None]:
    """Run all graded comp lookups concurrently (semaphore-bounded)."""
    sem = asyncio.Semaphore(GRADED_COMP_CONCURRENCY)

    async def _one(job: GradedJob) -> EbayPriceResult | None:
        async with sem:
            try:
                return await lookup_ebay_prices(job.query)
            except Exception:
                logger.warning("Graded comp lookup failed for: %s", job.query, exc_info=True)
                return None

    results = await asyncio.gather(*(_one(j) for j in jobs))
    return {job.key: res for job, res in zip(jobs, results, strict=True)}
