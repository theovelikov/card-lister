"""The price-audit pipeline: match listings, resolve prices, flag drift."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime

from app.config import settings as config_settings
from app.db.database import get_connection
from app.services.card_matching import (
    _build_inventory_lookup,
    _build_ptcgo_lookup,
    _build_set_name_list,
    match_listing_to_card,
)
from app.services.condition_resolution import _resolve_condition
from app.services.ebay_inventory_cache import load_cache, sellable_items
from app.services.grading import Grading, parse_grading
from app.services.price_audit.graded import (
    GRADED_ACTIVE_SOLD_FACTOR,
    MIN_GRADED_ACTIVE,
    GradedJob,
    _build_graded_query,
    _comp_entry_from_result,
    _gather_graded_comps,
    _graded_cache_key,
    _load_graded_price_cache,
    _save_graded_price_cache,
)
from app.services.price_audit.pricing import (
    _get_variant_market_price,
    _load_pricing_settings,
    _tcgplayer_url_for_product,
    compute_target_price,
    condition_adjusted_price,
)
from app.services.price_audit.store import (
    DIRECTION_GRADED_UNPRICED,
    _save_audit_cache,
    get_hidden_ids,
)
from app.services.price_enrichment import enrich_cards


def run_price_audit(force_enrich: bool = False, skip_graded: bool = False) -> dict:
    """Audit every sellable listing's price against its market anchor.

    ``skip_graded`` is the daily auto-updater's mode: TCG prices are refreshed
    as usual (that's the point of a daily run), but no eBay graded-comp fetches
    happen — graded slabs without a fresh cached comp fall out as
    ``graded_unpriced``. Such a run also doesn't overwrite the UI's cached
    audit, so the last full scan's graded pricing stays intact.
    """
    cached = load_cache()
    if not cached:
        raise RuntimeError("No eBay inventory cache. Sync from eBay first.")

    pricing_settings = _load_pricing_settings()

    # Never price a listing that isn't live AND in stock: a sold/shipped card
    # (available qty 0) has no price to audit. sellable_items applies both the
    # status gate and the stock gate (cache qty + local-DB available counts).
    items = sellable_items(cached)
    if not items:
        return {
            "total_checked": 0,
            "total_flagged": 0,
            "total_overpriced": 0,
            "total_underpriced": 0,
            "total_correct": 0,
            "total_unmatched": 0,
            "total_graded": 0,
            "total_graded_unpriced": 0,
            "total_difference": 0.0,
            "pricing_adjustment": pricing_settings.pricing_adjustment,
            "round_to_99": pricing_settings.round_to_99,
            "items": [],
        }

    inv_lookup = _build_inventory_lookup()

    conn = get_connection()
    try:
        set_names = _build_set_name_list(conn)
        ptcgo_lookup = _build_ptcgo_lookup(conn)

        item_card_map: dict[int, tuple[str, str, str, str]] = {}
        for idx, item in enumerate(items):
            card_id, method, finish = match_listing_to_card(item, conn, set_names, ptcgo_lookup, inv_lookup)
            if card_id:
                condition = _resolve_condition(item, inv_lookup)
                item_card_map[idx] = (card_id, method, finish, condition)

        unique_card_ids = list({cid for cid, _, _, _ in item_card_map.values()})

        if unique_card_ids:
            enrich_cards(unique_card_ids, force=force_enrich)

        card_data: dict[str, dict] = {}
        for batch_start in range(0, len(unique_card_ids), 500):
            batch = unique_card_ids[batch_start : batch_start + 500]
            placeholders = ",".join("?" * len(batch))
            rows = conn.execute(
                f"SELECT id, name, set_name, tcgplayer_url, tcgplayer_price_market, tcgplayer_prices_json "
                f"FROM cards WHERE id IN ({placeholders})",
                batch,
            ).fetchall()
            for row in rows:
                card_data[row["id"]] = {
                    "name": row["name"],
                    "set_name": row["set_name"],
                    "tcgplayer_url": row["tcgplayer_url"],
                    "market": row["tcgplayer_price_market"],
                    "prices_json": row["tcgplayer_prices_json"],
                }

        # --- Resolve graded comps (eBay sold per grade), cache-first --------
        graded_by_idx: dict[int, Grading] = {}
        key_by_idx: dict[int, str] = {}
        comp_by_key: dict[str, dict] = {}
        query_by_key: dict[str, str] = {}
        graded_cache = _load_graded_price_cache()
        now = time.time()
        ttl_seconds = max(0, config_settings.price_cache_hours) * 3600
        pending_keys: list[str] = []

        for idx, item in enumerate(items):
            grading = parse_grading(item)
            if not grading.graded:
                continue
            graded_by_idx[idx] = grading
            card_id = item_card_map[idx][0] if idx in item_card_map else None
            cd = card_data.get(card_id) if card_id else None
            query = _build_graded_query(item, grading, cd)
            key = _graded_cache_key(card_id, grading, query)
            key_by_idx[idx] = key
            query_by_key[key] = query
            if key in comp_by_key:
                continue
            entry = graded_cache.get(key)
            fresh = (
                entry is not None
                and "active_count" in entry  # refresh stale pre-active-pricing entries
                and not force_enrich
                and (now - entry.get("fetched_at", 0)) < ttl_seconds
            )
            if fresh:
                comp_by_key[key] = entry
            elif key not in pending_keys:
                pending_keys.append(key)

        if pending_keys and not skip_graded:
            jobs = [GradedJob(key=k, query=query_by_key[k]) for k in pending_keys]
            fetched = asyncio.run(_gather_graded_comps(jobs))
            for k in pending_keys:
                entry = _comp_entry_from_result(fetched.get(k), query_by_key[k], now)
                comp_by_key[k] = entry
                graded_cache[k] = entry
            _save_graded_price_cache(graded_cache)

        result_items = []
        total_flagged = 0
        total_overpriced = 0
        total_underpriced = 0
        total_correct = 0
        total_unmatched = 0
        total_graded = 0
        total_graded_unpriced = 0
        total_difference = 0.0

        for idx, item in enumerate(items):
            ebay_price = item.get("price", 0.0)

            grading = graded_by_idx.get(idx)
            if grading is not None:
                comp = comp_by_key.get(key_by_idx[idx], {})
                matched = item_card_map.get(idx)
                card_id = matched[0] if matched else None
                match_method = matched[1] if matched else "unmatched"
                finish = (
                    matched[2] if matched else (item.get("finish") or (item.get("aspects") or {}).get("Finish", ""))
                )
                cd = card_data.get(card_id) if card_id else None
                active_floor = comp.get("active_floor")
                active_count = comp.get("active_count") or 0

                if active_floor is not None and active_count >= MIN_GRADED_ACTIVE:
                    market_price = round(active_floor * GRADED_ACTIVE_SOLD_FACTOR, 2)
                    target_price = compute_target_price(market_price, pricing_settings)
                    difference = round(ebay_price - target_price, 2)
                    needs_update = abs(difference) >= 0.01
                    if needs_update and difference < 0:
                        direction = "underpriced"
                        total_underpriced += 1
                        total_flagged += 1
                        total_difference += abs(difference)
                    elif needs_update and difference > 0:
                        direction = "overpriced"
                        total_overpriced += 1
                        total_flagged += 1
                    else:
                        direction = "correct"
                        total_correct += 1
                else:
                    market_price = None
                    target_price = None
                    difference = None
                    needs_update = False
                    direction = DIRECTION_GRADED_UNPRICED
                    total_graded_unpriced += 1

                total_graded += 1
                result_items.append(
                    {
                        "item_id": item.get("item_id", ""),
                        "sku": item.get("sku", ""),
                        "title": item.get("title", ""),
                        "image_url": item.get("image_url", ""),
                        "ebay_price": ebay_price,
                        "market_price": market_price,
                        "target_price": target_price,
                        "difference": difference,
                        "needs_update": needs_update,
                        "direction": direction,
                        "card_id": card_id,
                        "card_name": cd["name"] if cd else None,
                        "set_name": cd["set_name"] if cd else None,
                        "tcgplayer_url": None,
                        "finish": finish,
                        "condition": "Graded",
                        "match_method": match_method,
                        "is_graded": True,
                        "grading": {"company": grading.company, "grade": grading.grade},
                        "price_source": "ebay_graded_active",
                    }
                )
                continue

            if idx in item_card_map:
                card_id, match_method, finish, condition = item_card_map[idx]
                cd = card_data.get(card_id)
                if cd:
                    market_price, product_id = _get_variant_market_price(cd["market"], cd["prices_json"], finish)
                    if market_price is not None:
                        adjusted = condition_adjusted_price(market_price, condition)
                        target_price = compute_target_price(adjusted, pricing_settings)
                        difference = round(ebay_price - target_price, 2)
                        needs_update = abs(difference) >= 0.01

                        if needs_update and difference < 0:
                            direction = "underpriced"
                            total_underpriced += 1
                            total_flagged += 1
                            total_difference += abs(difference)
                        elif needs_update and difference > 0:
                            direction = "overpriced"
                            total_overpriced += 1
                            total_flagged += 1
                        else:
                            direction = "correct"
                            total_correct += 1

                        result_items.append(
                            {
                                "item_id": item.get("item_id", ""),
                                "sku": item.get("sku", ""),
                                "title": item.get("title", ""),
                                "image_url": item.get("image_url", ""),
                                "ebay_price": ebay_price,
                                "market_price": adjusted,
                                "target_price": target_price,
                                "difference": difference,
                                "needs_update": needs_update,
                                "direction": direction,
                                "card_id": card_id,
                                "card_name": cd["name"],
                                "set_name": cd["set_name"],
                                "tcgplayer_url": _tcgplayer_url_for_product(product_id, cd.get("tcgplayer_url")),
                                "finish": finish,
                                "condition": condition,
                                "match_method": match_method,
                                "is_graded": False,
                                "grading": None,
                                "price_source": "tcgplayer",
                            }
                        )
                        continue

            finish = item.get("finish") or (item.get("aspects") or {}).get("Finish", "")
            condition = _resolve_condition(item, inv_lookup)
            total_unmatched += 1
            result_items.append(
                {
                    "item_id": item.get("item_id", ""),
                    "sku": item.get("sku", ""),
                    "title": item.get("title", ""),
                    "image_url": item.get("image_url", ""),
                    "ebay_price": ebay_price,
                    "market_price": None,
                    "target_price": None,
                    "difference": None,
                    "needs_update": False,
                    "direction": "unknown",
                    "card_id": None,
                    "card_name": None,
                    "set_name": None,
                    "tcgplayer_url": None,
                    "finish": finish,
                    "condition": condition,
                    "match_method": "unmatched",
                    "is_graded": False,
                    "grading": None,
                    "price_source": None,
                }
            )

        hidden_ids = get_hidden_ids()
        if hidden_ids:
            result_items = [i for i in result_items if i["item_id"] not in hidden_ids]
            total_flagged = sum(1 for i in result_items if i.get("needs_update"))
            total_overpriced = sum(1 for i in result_items if i.get("direction") == "overpriced")
            total_underpriced = sum(1 for i in result_items if i.get("direction") == "underpriced")
            total_correct = sum(1 for i in result_items if i.get("direction") == "correct")
            total_unmatched = sum(1 for i in result_items if i.get("direction") == "unknown")
            total_graded = sum(1 for i in result_items if i.get("is_graded"))
            total_graded_unpriced = sum(1 for i in result_items if i.get("direction") == DIRECTION_GRADED_UNPRICED)
            total_difference = sum(
                abs(i.get("difference") or 0) for i in result_items if i.get("direction") == "underpriced"
            )

        result = {
            "total_checked": len(result_items),
            "total_flagged": total_flagged,
            "total_overpriced": total_overpriced,
            "total_underpriced": total_underpriced,
            "total_correct": total_correct,
            "total_unmatched": total_unmatched,
            "total_graded": total_graded,
            "total_graded_unpriced": total_graded_unpriced,
            "total_difference": round(total_difference, 2),
            "pricing_adjustment": pricing_settings.pricing_adjustment,
            "round_to_99": pricing_settings.round_to_99,
            "scanned_at": time.time(),
            "scanned_at_iso": datetime.now(UTC).isoformat(),
            "items": result_items,
        }
        if not skip_graded:
            _save_audit_cache(result)
        return result

    finally:
        conn.close()
