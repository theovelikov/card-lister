"""Listing health audit: scan cached listings, score them, and cache the result."""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime

from app.db import metrics_db
from app.db.database import get_connection
from app.models.card import Card
from app.services.cache_store import JsonCacheFile
from app.services.card_matching import (
    _build_inventory_lookup,
    _build_ptcgo_lookup,
    _build_set_name_list,
    match_listing_to_card,
)
from app.services.ebay_inventory_cache import load_cache, sellable_items
from app.services.listing_health.scoring import (
    _is_graded_listing,
    benchmarks_for,
    compute_health_score,
    compute_performance_score,
)

logger = logging.getLogger(__name__)

_CACHE_FILE = JsonCacheFile("listing_health_cache.json")

# Bump when the cached item shape changes so stale caches (e.g. pre-diagnosis)
# are ignored rather than served with missing fields.
HEALTH_CACHE_VERSION = 3


def _load_card(card_id: str, conn) -> Card | None:
    row = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    return Card(
        id=d["id"],
        name=d["name"],
        name_en=d.get("name_en") or d["name"],
        number=d["number"],
        set_name=d["set_name"],
        set_id=d["set_id"],
        set_ptcgo_code=d.get("set_ptcgo_code") or "",
        set_series=d.get("set_series") or "",
        set_printed_total=d.get("set_printed_total"),
        rarity=d.get("rarity") or "",
        hp=d.get("hp") or "",
        types=json.loads(d["types"]) if d.get("types") else [],
        subtypes=json.loads(d["subtypes"]) if d.get("subtypes") else [],
        supertype=d.get("supertype") or "",
        artist=d.get("artist") or "",
        language=d.get("language") or "en",
        set_release_date=d.get("set_release_date"),
    )


def _load_price_audit_map() -> dict[str, dict]:
    """``item_id -> {target_price, market_price, difference, direction}`` from the
    cached price audit. Skips unmatched rows (no reliable target). Returns ``{}``
    when no audit has been run — callers must treat price info as optional."""
    try:
        from app.services.price_audit import load_cached_audit

        audit = load_cached_audit()
    except Exception as e:  # price audit is optional context — never block the audit
        logger.warning("Could not load price audit for health audit: %s", e)
        return {}
    if not audit:
        return {}
    out: dict[str, dict] = {}
    for it in audit.get("items", []):
        iid = it.get("item_id")
        if not iid or it.get("direction") == "unknown" or it.get("target_price") is None:
            continue
        out[iid] = {
            "target_price": it.get("target_price"),
            "market_price": it.get("market_price"),
            "difference": it.get("difference"),
            "direction": it.get("direction"),
        }
    return out


def run_health_audit() -> dict:
    """Scan all cached listings and compute health scores."""
    cached = load_cache()
    if not cached:
        raise RuntimeError("No eBay inventory cache. Sync from eBay first.")

    # Only score listings that are live AND in stock: a sold/shipped listing
    # has nothing left to optimize. sellable_items adds the stock gate (cache
    # qty + local-DB available counts) on top of the Active-status gate.
    items = sellable_items(cached)
    if not items:
        return {
            "total_checked": 0,
            "avg_score": 0,
            "score_distribution": {"excellent": 0, "good": 0, "fair": 0, "poor": 0},
            "total_fixable": 0,
            "scanned_at": int(time.time()),
            "items": [],
        }

    inv_lookup = _build_inventory_lookup()
    now = datetime.now(UTC)
    conn = get_connection()

    # Latest traffic snapshot per listing (empty dict if metrics never synced).
    try:
        latest_metrics = metrics_db.get_latest_per_item()
    except Exception as e:  # metrics are additive — never block the quality audit
        logger.warning("Could not load listing metrics for health audit: %s", e)
        latest_metrics = {}

    # Per-listing refresh disposition: Inventory-API-managed listings can't be
    # soft-reindexed, and a relist is only allowed for dead stock (the shared
    # guard). Surfacing both lets the UI show Re-index / Relist / "can't refresh"
    # with the reason, instead of a dead-end action.
    from app.db import listing_channel
    from app.services.ebay_listing_refresher import relist_eligible, relist_guard_gates

    try:
        inv_managed_ids = listing_channel.inventory_managed_ids()
    except Exception as e:
        logger.warning("Could not load inventory-managed channel set: %s", e)
        inv_managed_ids = set()
    relist_gate_views, relist_gate_watchers = relist_guard_gates()

    # Market price target per listing from the cached price audit (condition-
    # adjusted TCG market, respects the user's pricing settings). Optional — when
    # absent, price alignment stays neutral and drops fall back to a flat markdown.
    price_map = _load_price_audit_map()

    try:
        set_names = _build_set_name_list(conn)
        ptcgo_lookup = _build_ptcgo_lookup(conn)

        seen_ids: set[str] = set()
        results: list[dict] = []

        for item in items:
            item_id = item.get("item_id", "")
            if not item_id or item_id in seen_ids:
                continue
            seen_ids.add(item_id)

            start_time = item.get("start_time", "")
            known_age: int | None = None
            if start_time:
                try:
                    started = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
                    known_age = (now - started).days
                except (ValueError, TypeError):
                    known_age = None
            age_days = known_age or 0

            card_id, method, finish = match_listing_to_card(item, conn, set_names, ptcgo_lookup, inv_lookup)
            card = _load_card(card_id, conn) if card_id else None

            pinfo = price_map.get(item_id)
            health = compute_health_score(item, card, age_days, inv_lookup, pinfo)
            benchmarks = benchmarks_for(is_graded=_is_graded_listing(item), price=item.get("price"))
            # Age gates need the real age; None (unknown start time) skips them
            # rather than treating the listing as brand new.
            perf = compute_performance_score(latest_metrics.get(item_id), known_age, benchmarks)

            # Missing item specifics suppress search visibility (Cassini). When a
            # listing is invisible *and* under-specified, the real fix is to fill
            # specifics, not just re-index — reroute the action so the matched
            # card's specifics get applied via the optimize path.
            expected = health.get("aspects_expected") or 0
            filled = health.get("aspects_filled", 0)
            specifics_ratio = (filled / expected) if expected else 1.0
            # Only meaningful for listings matched to a single card; lots / sealed
            # products / graded slabs fall back to a generic 15-aspect template,
            # so the "N missing" count is noise (and Optimize can't fill them).
            missing_specifics = max(0, expected - filled) if card is not None else None
            action = perf.get("recommended_action")
            if perf.get("diagnosis") == "VISIBILITY_PROBLEM" and specifics_ratio < 0.8 and card is not None:
                action = "optimize"
            # Optimize regenerates title/specifics from the matched card — without
            # a match (lots, sealed, non-Pokémon) it can never produce changes.
            if action == "optimize" and card is None:
                action = "none"

            m = latest_metrics.get(item_id) or {}
            inv_managed = item_id in inv_managed_ids
            can_relist, relist_reason = relist_eligible(
                quantity_sold=item.get("quantity_sold"),
                views=m.get("views"),
                watchers=m.get("watchers"),
                skip_views_over=relist_gate_views,
                skip_watchers_over=relist_gate_watchers,
            )

            aspects = item.get("aspects") or {}
            results.append(
                {
                    "item_id": item_id,
                    "inventory_managed": inv_managed,
                    "relist_eligible": can_relist,
                    "relist_block_reason": relist_reason,
                    "sku": item.get("sku", ""),
                    "title": item.get("title", ""),
                    "price": item.get("price"),
                    "quantity": item.get("quantity", 0),
                    "image_url": item.get("image_url"),
                    "start_time": start_time,
                    "age_days": age_days,
                    "card_id": card_id,
                    "card_name": (card.display_name if card else None) or aspects.get("Card Name"),
                    "set_name": aspects.get("Set") or (card.display_set_name if card else None),
                    "match_method": method,
                    "finish": finish,
                    "price_target": (pinfo or {}).get("target_price"),
                    "price_direction": (pinfo or {}).get("direction"),
                    "price_difference": (pinfo or {}).get("difference"),
                    "missing_specifics": missing_specifics,
                    **health,
                    "quality_score": health["health_score"],
                    **perf,
                    "recommended_action": action,
                }
            )

        results.sort(key=lambda x: x["health_score"])

        total_score = sum(r["health_score"] for r in results)
        dist = {"excellent": 0, "good": 0, "fair": 0, "poor": 0}
        diag_breakdown: dict[str, int] = {}
        for r in results:
            s = r["health_score"]
            if s >= 80:
                dist["excellent"] += 1
            elif s >= 60:
                dist["good"] += 1
            elif s >= 40:
                dist["fair"] += 1
            else:
                dist["poor"] += 1
            d = r.get("diagnosis", "NO_DATA")
            diag_breakdown[d] = diag_breakdown.get(d, 0) + 1

        result = {
            "version": HEALTH_CACHE_VERSION,
            "total_checked": len(results),
            "avg_score": round(total_score / len(results)) if results else 0,
            "score_distribution": dist,
            "diagnosis_breakdown": diag_breakdown,
            "total_fixable": sum(1 for r in results if r["has_fix_available"]),
            "scanned_at": int(time.time()),
            "items": results,
        }

        _save_health_cache(result)
        return result

    finally:
        conn.close()


def _save_health_cache(result: dict) -> None:
    _CACHE_FILE.save(result)


def load_cached_health() -> dict | None:
    cached = _CACHE_FILE.load()
    if cached is None:
        return None
    # Ignore caches written before the diagnosis fields existed.
    if cached.get("version") != HEALTH_CACHE_VERSION:
        return None
    return cached
