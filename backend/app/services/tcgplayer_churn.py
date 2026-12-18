"""TCGplayer section churn analytics.

Ranks physical storage *sections* (``tcg{box}-{section}``) by how eligible they
are to be dumped wholesale to free shelf space. Each section gets an explainable
0-100 churn score (higher = better dump candidate) built from four weighted
components: how cheap its cards are, their average value, how stale (unsold) it
is, and its sell-through rate.

Prices are not stored on inventory rows; they are joined live from the bundled
TCGplayer SKU catalog CSVs (English first, then Japanese) via
``tcgplayer_export._get_sku_db`` / ``_parse_sku_price``. Cards with no catalog
price are *excluded* from every value calculation — never treated as $0, which
would inflate churn scores and risk dumping valuable cards with catalog gaps —
and are reported separately as ``unpriced_count``.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable
from datetime import UTC, datetime

from app.db.tcgplayer_db import get_all_locations
from app.services.tcgplayer_export import _get_sku_db, _parse_sku_price

# Component weights for the churn score (must sum to 1.0).
SCORE_WEIGHTS = {"cheap": 0.40, "value": 0.25, "stale": 0.20, "sell_through": 0.15}
# Reference price for the "value" component: a section whose average card is
# worth this much or more scores 0 on value.
VALUE_REF_PRICE = 1.00
# Staleness is capped so a section that has sat unsold for a quarter already
# scores the maximum on the stale component.
STALE_CAP_DAYS = 90

_SOLD_STATUSES = ("sold", "shipped")
_MARKET_PRICE_COLUMN = "TCG Market Price"


# ---------------------------------------------------------------------------
# Price lookup (default: bundled SKU catalog CSVs, memoized per run)
# ---------------------------------------------------------------------------


def _lookup_market_price(sku_id: str) -> float | None:
    """Market price for a SKU — English catalog first, Japanese fallback.

    Inventory rows carry no language column, so both catalogs are consulted.
    Returns ``None`` when the SKU is absent from both or has no parseable price.
    """
    if not sku_id:
        return None
    for language in ("en", "ja"):
        row = _get_sku_db(language).by_id.get(sku_id)
        if row is None:
            continue
        price = _parse_sku_price(row.get(_MARKET_PRICE_COLUMN))
        if price is not None:
            return price
    return None


def _make_default_price_lookup() -> Callable[[str], float | None]:
    """Build a memoized market-price lookup — one cache per compute run."""
    cache: dict[str, float | None] = {}

    def lookup(sku_id: str) -> float | None:
        if sku_id not in cache:
            cache[sku_id] = _lookup_market_price(sku_id)
        return cache[sku_id]

    return lookup


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _parse_timestamp(value: str | None) -> datetime | None:
    """Parse an inventory timestamp, treating naive values as UTC.

    ``created_at`` is a naive ``YYYY-MM-DD HH:MM:SS`` string (SQLite
    ``CURRENT_TIMESTAMP``); ``sold_at`` is an aware ISO string. Blank or
    unparseable values return ``None``.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


def _days_between(earlier: datetime, later: datetime) -> float:
    return (later - earlier).total_seconds() / 86400


def _round_days(value: float | None) -> float | None:
    if value is None:
        return None
    return round(value, 1)


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------


def _new_bucket() -> dict:
    return {
        "total_cards": 0,
        "available": 0,
        "sold": 0,
        "pending": 0,
        "priced_prices": [],
        "unpriced_count": 0,
        "created_ts": [],
        "last_sold_ts": None,
    }


def _accumulate(bucket: dict, row: dict, price_lookup: Callable[[str], float | None]) -> None:
    """Fold a single inventory row into its section bucket."""
    bucket["total_cards"] += 1
    status = (row.get("status") or "").strip()

    created = _parse_timestamp(row.get("created_at"))
    if created is not None:
        bucket["created_ts"].append(created)

    if status == "available":
        bucket["available"] += 1
        price = price_lookup(row.get("tcgplayer_sku_id") or "")
        if price is None:
            bucket["unpriced_count"] += 1
        else:
            bucket["priced_prices"].append(price)
        return

    if status in _SOLD_STATUSES:
        bucket["sold"] += 1
        sold_ts = _parse_timestamp(row.get("sold_at"))
        if sold_ts is not None and (bucket["last_sold_ts"] is None or sold_ts > bucket["last_sold_ts"]):
            bucket["last_sold_ts"] = sold_ts
        return

    if status == "pending_move":
        bucket["pending"] += 1


def _score_components(
    *,
    available: int,
    priced_available: int,
    cheap_count: int,
    raw_avg: float,
    days_since_last_sale: float | None,
    age_days: float | None,
    sold: int,
    total_cards: int,
) -> dict:
    """The four 0-100 churn components. An empty (all-sold) section scores 0
    across the board, which drives the section's churn score to 0."""
    if available == 0:
        return {"cheap": 0.0, "value": 0.0, "stale": 0.0, "sell_through": 0.0}

    cheap = 0.0
    value = 0.0
    if priced_available:
        cheap = cheap_count / priced_available * 100
        value = _clamp(1 - raw_avg / VALUE_REF_PRICE, 0.0, 1.0) * 100

    # Staleness: prefer days since the last sale; never-sold sections fall back
    # to how long the oldest card has sat on the shelf.
    stale_days = 0.0
    if days_since_last_sale is not None:
        stale_days = days_since_last_sale
    elif age_days is not None:
        stale_days = age_days
    stale_days = max(0.0, stale_days)
    stale = min(stale_days, STALE_CAP_DAYS) / STALE_CAP_DAYS * 100

    sell_through = 0.0
    if total_cards:
        sell_through = (1 - sold / total_cards) * 100

    return {"cheap": cheap, "value": value, "stale": stale, "sell_through": sell_through}


def _finalize_section(name: str, bucket: dict, threshold: float, now: datetime) -> dict:
    total_cards = bucket["total_cards"]
    available = bucket["available"]
    sold = bucket["sold"]
    pending = bucket["pending"]
    prices = bucket["priced_prices"]
    priced_available = len(prices)
    unpriced_count = bucket["unpriced_count"]

    # Value math over priced available cards only.
    total_value = round(sum(prices), 2)
    avg_price = None
    median_price = None
    cheap_pct = None
    raw_avg = 0.0
    cheap_count = 0
    if priced_available:
        raw_avg = sum(prices) / priced_available
        avg_price = round(raw_avg, 2)
        median_price = round(statistics.median(prices), 2)
        cheap_count = sum(1 for p in prices if p <= threshold)
        cheap_pct = round(cheap_count / priced_available * 100, 1)

    created_ts = bucket["created_ts"]
    oldest = min(created_ts) if created_ts else None
    newest = max(created_ts) if created_ts else None
    last_sold = bucket["last_sold_ts"]

    age_days = None
    if oldest is not None:
        age_days = _days_between(oldest, now)
    days_since_last_sale = None
    if last_sold is not None:
        days_since_last_sale = _days_between(last_sold, now)

    sell_through_pct = 0.0
    if total_cards:
        sell_through_pct = round(sold / total_cards * 100, 1)

    components = _score_components(
        available=available,
        priced_available=priced_available,
        cheap_count=cheap_count,
        raw_avg=raw_avg,
        days_since_last_sale=days_since_last_sale,
        age_days=age_days,
        sold=sold,
        total_cards=total_cards,
    )
    churn_score = round(sum(components[key] * SCORE_WEIGHTS[key] for key in SCORE_WEIGHTS))

    return {
        "section": name,
        "total_cards": total_cards,
        "available": available,
        "sold": sold,
        "pending": pending,
        "sell_through_pct": sell_through_pct,
        "total_value": total_value,
        "avg_price": avg_price,
        "median_price": median_price,
        "cheap_count": cheap_count,
        "cheap_pct": cheap_pct,
        "unpriced_count": unpriced_count,
        "oldest_created_at": oldest.isoformat() if oldest else None,
        "newest_created_at": newest.isoformat() if newest else None,
        "age_days": _round_days(age_days),
        "last_sold_at": last_sold.isoformat() if last_sold else None,
        "days_since_last_sale": _round_days(days_since_last_sale),
        "churn_score": churn_score,
        "score_components": {key: round(components[key], 1) for key in ("cheap", "value", "stale", "sell_through")},
    }


def _build_summary(sections: list[dict]) -> dict:
    return {
        "section_count": len(sections),
        "total_available": sum(s["available"] for s in sections),
        "total_value": round(sum(s["total_value"] for s in sections), 2),
        "cheap_available": sum(s["cheap_count"] for s in sections),
        "unpriced_available": sum(s["unpriced_count"] for s in sections),
    }


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def compute_section_stats(
    threshold: float = 0.25,
    now: datetime | None = None,
    price_lookup: Callable[[str], float | None] | None = None,
) -> dict:
    """Aggregate every storage section and rank them by churn eligibility.

    Args:
        threshold: A card is "cheap" when its market price is <= this value.
        now: Reference time for staleness/age math (injectable for tests).
        price_lookup: SKU-id -> market price, or ``None`` for missing.
            Defaults to a memoized lookup against the bundled catalog CSVs.

    Returns a dict with ``threshold``, ``generated_at`` (ISO), ``weights``, a
    ``summary`` block, and ``sections`` sorted by churn score descending then
    section name ascending.
    """
    if now is None:
        now = datetime.now(UTC)
    if price_lookup is None:
        price_lookup = _make_default_price_lookup()

    buckets: dict[str, dict] = {}
    for row in get_all_locations():
        location = row.get("storage_location") or ""
        parts = location.split("-")
        # Skip rows with fewer than two dashes — mirrors get_location_sections'
        # '%-%-%' filter so section grouping matches the Inventory tab.
        if len(parts) < 3:
            continue
        section = "-".join(parts[:2])
        bucket = buckets.setdefault(section, _new_bucket())
        _accumulate(bucket, row, price_lookup)

    sections = [_finalize_section(name, bucket, threshold, now) for name, bucket in buckets.items()]
    sections.sort(key=lambda s: (-s["churn_score"], s["section"]))

    return {
        "threshold": threshold,
        "generated_at": now.isoformat(),
        "weights": dict(SCORE_WEIGHTS),
        "summary": _build_summary(sections),
        "sections": sections,
    }
