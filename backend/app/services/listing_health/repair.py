"""Listing health repair actions: fix previews, optimizations, re-indexing, price drops."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from app.db import metrics_db
from app.db.database import get_connection
from app.services.card_matching import (
    _build_inventory_lookup,
    _build_ptcgo_lookup,
    _build_set_name_list,
    match_listing_to_card,
)
from app.services.condition_resolution import resolve_condition_trusted
from app.services.ebay_export import _finish_from_rarity, build_aspects
from app.services.ebay_inventory_cache import load_cache
from app.services.ebay_listing_dedup import (
    _normalize_title,
    build_existing_titles_from_cache,
    card_key_from_card,
    generate_varied_title,
)
from app.services.ebay_trading_api import revise_listing
from app.services.listing_health.audit import _CACHE_FILE, _load_card
from app.services.listing_health.scoring import _is_graded_listing, compute_health_score
from app.services.title_parsing import extract_finish

# Reprint sets that reuse older cards' exact artwork (Mega Evolution era). Their
# cards are indistinguishable from the originals by title text alone, so the
# title-based re-matcher here must NOT confidently rewrite a title onto one of
# them — doing so is how the health audit baked wrong sets (e.g. "Ascended
# Heroes") into thousands of titles. The photo-based verify_modern_matches tool
# is the only thing that can safely resolve these.
_REPRINT_AMBIGUOUS_SETS = frozenset({"me2pt5", "me3", "me4"})


def _safe_finish(resolved: str, original_title: str, card) -> tuple[str, str | None]:
    """Pick the finish to assert in a rewritten title — the original is sacred.

    The finish a listing already advertises must never be silently changed, flipped,
    or dropped. Returns ``(finish, note)`` where ``note`` is an optional human-readable
    explanation for the preview UI.

    Priority:
      1. An explicit finish written in the **original title** wins. It is only replaced
         by a strictly *more specific* variant that still contains it (e.g. a stored
         "Poke Ball Holo" upgrading a title's bare "Holo") — never by a different one.
      2. Else the matched/stored finish, when it names something real (not "Normal").
      3. Else "Holo" derived from a holo rarity (safe; ``_finish_from_rarity``).
      4. Else omit ("") — never assert a bare "Normal" that could be wrong.
    """
    orig = extract_finish(original_title)
    if orig:
        if resolved and orig.lower() in resolved.lower() and resolved.lower() != orig.lower():
            return resolved, f"Upgraded finish to {resolved}"
        return orig, f"Kept finish: {orig}"
    if resolved and resolved != "Normal":
        return resolved, None
    if resolved == "Normal":
        return "Normal", None
    derived = _finish_from_rarity(getattr(card, "rarity", "") or "")
    if derived:
        return derived, f"Derived {derived} from rarity"
    return "", None


def _finish_compatible(before_title: str, after_title: str) -> bool:
    """True if the rewrite preserves the original title's finish identity.

    A safety net independent of the matcher: the rewritten title must keep the same
    holo-ness and reverse-ness as the original. Catches a dropped finish (truncation /
    rarity-dedup) or a Holo↔Reverse-Holo flip even if ``_safe_finish`` was bypassed.
    An original with no finish keyword never blocks a rewrite (adding info is fine).
    """
    before = extract_finish(before_title)
    if not before:
        return True
    after = extract_finish(after_title)
    b, a = before.lower(), after.lower()
    return ("reverse" in b) == ("reverse" in a) and ("holo" in b) == ("holo" in a)


def generate_fix_preview(item_ids: list[str]) -> list[dict]:
    """Generate previews of what optimizations would be applied."""
    cached = load_cache()
    if not cached:
        return []

    cache_map: dict[str, dict] = {}
    for it in cached.get("items", []):
        iid = it.get("item_id", "")
        if iid and iid not in cache_map:
            cache_map[iid] = it

    inv_lookup = _build_inventory_lookup()
    conn = get_connection()
    try:
        set_names = _build_set_name_list(conn)
        ptcgo_lookup = _build_ptcgo_lookup(conn)
        existing_titles = build_existing_titles_from_cache()

        previews: list[dict] = []
        for item_id in item_ids:
            item = cache_map.get(item_id)
            if not item:
                continue

            card_id, _method, finish = match_listing_to_card(item, conn, set_names, ptcgo_lookup, inv_lookup)
            if not card_id:
                previews.append(
                    {
                        "item_id": item_id,
                        "title_before": item.get("title", ""),
                        "title_after": None,
                        "specifics_to_add": {},
                        "score_before": 0,
                        "score_after": 0,
                        "error": "Could not match to a single card (lot, sealed, or non-Pokémon listing) — auto-optimize unavailable",
                    }
                )
                continue

            card = _load_card(card_id, conn)
            if not card:
                continue

            listing_aspects = item.get("aspects") or {}
            sku = item.get("sku", "")
            title_before = item.get("title", "")
            notes: list[str] = []

            # The finish a listing already advertises is sacred: protect the original
            # title's finish, never assert a bare "Normal" default. ``finish`` is then
            # used for both the rewritten title and the ideal item specifics.
            finish, finish_note = _safe_finish(finish, title_before, card)
            if finish_note:
                notes.append(finish_note)

            # Generate optimized title (skip for graded cards — keep original)
            is_graded = _is_graded_listing(item)

            # Keep the original title for graded cards, and never auto-rewrite a
            # title onto a reprint-set card: the title-based matcher can't tell
            # these identical-art reprints from their originals, so a confident
            # rewrite here risks baking in the wrong set.
            if is_graded or card.set_id in _REPRINT_AMBIGUOUS_SETS:
                title_after = title_before
            else:
                from app.models.card import EbayExportSettings

                settings = EbayExportSettings()
                # Only assert a condition that came from a real source; an unknown
                # condition is omitted rather than defaulted to a possibly-wrong "NM".
                condition, cond_trusted = resolve_condition_trusted(item, inv_lookup)
                if not cond_trusted:
                    notes.append("Condition unknown — omitted")

                # Exclude this listing's own title from dedup so it doesn't
                # collide with itself and generate a needlessly varied title.
                filtered_titles = existing_titles
                if existing_titles is not None and title_before:
                    key = card_key_from_card(card)
                    if key in existing_titles:
                        norm_before = _normalize_title(title_before)
                        filtered = [t for t in existing_titles[key] if _normalize_title(t) != norm_before]
                        if len(filtered) != len(existing_titles[key]):
                            filtered_titles = {**existing_titles, key: filtered}

                title_after = generate_varied_title(
                    card,
                    finish,
                    settings.title_template,
                    condition,
                    filtered_titles,
                )

                # Belt-and-suspenders: if the rewrite would have changed or dropped the
                # original's finish, reject the title change entirely (specifics still
                # push). Guarantees a finish is never messed up, whatever dedup/length
                # handling did to the string.
                if not _finish_compatible(title_before, title_after):
                    title_after = title_before
                    notes.append("Title kept — rewrite would have altered the finish")

            # Compute missing specifics
            ideal_aspects = build_aspects(card, finish, sku)
            specifics_to_add: dict[str, str] = {}
            for key, values in ideal_aspects.items():
                if key == "Custom Label":
                    continue
                existing_val = listing_aspects.get(key, "")
                ideal_val = values[0] if values else ""
                if ideal_val and not existing_val:
                    specifics_to_add[key] = ideal_val

            # Estimate score improvement
            start_time = item.get("start_time", "")
            age_days = 0
            if start_time:
                try:
                    started = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
                    age_days = (datetime.now(UTC) - started).days
                except (ValueError, TypeError):
                    pass

            score_before = compute_health_score(item, card, age_days)["health_score"]
            mock_item = {**item, "title": title_after}
            mock_aspects = {**listing_aspects, **{k: v for k, v in specifics_to_add.items()}}
            mock_item["aspects"] = mock_aspects
            score_after = compute_health_score(mock_item, card, age_days)["health_score"]

            previews.append(
                {
                    "item_id": item_id,
                    "title_before": title_before,
                    "title_after": title_after if title_after != title_before else None,
                    "specifics_to_add": specifics_to_add,
                    "score_before": score_before,
                    "score_after": score_after,
                    "notes": notes,
                }
            )

        return previews
    finally:
        conn.close()


async def apply_fixes(fixes: list[dict]) -> dict:
    """Apply optimization fixes to listings.

    Each fix: {item_id, title?: str, specifics?: dict[str, str]}
    """
    cached = load_cache()
    cache_map: dict[str, dict] = {}
    if cached:
        for it in cached.get("items", []):
            iid = it.get("item_id", "")
            if iid and iid not in cache_map:
                cache_map[iid] = it

    sem = asyncio.Semaphore(5)

    async def _apply_one(fix: dict) -> dict:
        async with sem:
            item_id = fix["item_id"]
            title = fix.get("title")
            specifics = fix.get("specifics")

            if specifics:
                existing = (cache_map.get(item_id) or {}).get("aspects") or {}
                specifics = {**existing, **specifics}

            try:
                result = await revise_listing(
                    item_id,
                    title=title,
                    item_specifics=specifics,
                )
                if result["status"] == "revised":
                    return {"item_id": item_id, "status": "applied"}
                return {"item_id": item_id, "status": "error", "error": result.get("error", "Unknown")}
            except Exception as e:
                return {"item_id": item_id, "status": "error", "error": str(e)}

    results = list(await asyncio.gather(*[_apply_one(fix) for fix in fixes]))
    applied = sum(1 for r in results if r["status"] == "applied")
    errors = len(results) - applied

    if applied > 0:
        _CACHE_FILE.delete()
        metrics_db.record_actions([r["item_id"] for r in results if r["status"] == "applied"], "optimize")

    return {"total": len(fixes), "applied": applied, "errors": errors, "results": results}


async def reindex_listings(item_ids: list[str]) -> dict:
    """Toggle DispatchTimeMax to trigger eBay re-indexing.

    The DispatchTimeMax nudge is a Trading-API trick. Listings created through
    eBay's Inventory API can't be soft-reindexed this way (there's no equivalent
    crawl trigger, and a Trading ReviseItem is rejected), so those are reported
    as ``skipped`` rather than a fake success — the only real refresh for them is
    a hard relist.
    """
    from app.db import listing_channel

    sem = asyncio.Semaphore(5)

    async def _reindex_one(item_id: str) -> dict:
        async with sem:
            channel = await asyncio.to_thread(listing_channel.get_channel, item_id)
            if channel == listing_channel.INVENTORY:
                return {
                    "item_id": item_id,
                    "status": "skipped",
                    "error": "Inventory-managed listing — can't be soft-reindexed; relist to refresh.",
                }
            try:
                result = await revise_listing(item_id, dispatch_time_max=3)
                # A revise that changed nothing (inventory-API no-op fallback)
                # never touched eBay, so it didn't re-index anything.
                if result["status"] == "revised" and result.get("changed", True):
                    return {"item_id": item_id, "status": "reindexed"}
                if result["status"] == "revised":
                    return {
                        "item_id": item_id,
                        "status": "skipped",
                        "error": "Inventory-managed listing — can't be soft-reindexed; relist to refresh.",
                    }
                return {"item_id": item_id, "status": "error", "error": result.get("error", "Unknown")}
            except Exception as e:
                return {"item_id": item_id, "status": "error", "error": str(e)}

    results = list(await asyncio.gather(*[_reindex_one(iid) for iid in item_ids]))
    reindexed = sum(1 for r in results if r["status"] == "reindexed")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    errors = len(results) - reindexed - skipped
    if reindexed > 0:
        metrics_db.record_actions([r["item_id"] for r in results if r["status"] == "reindexed"], "reindex")
    return {
        "total": len(item_ids),
        "reindexed": reindexed,
        "skipped": skipped,
        "errors": errors,
        "results": results,
    }


async def apply_price_drops(drops: list[dict]) -> dict:
    """Lower the price on listings (conversion-problem action).

    Each drop: ``{item_id, new_price}``.  Invalidates the health cache on
    success so re-scans reflect the new prices.
    """
    sem = asyncio.Semaphore(5)

    async def _drop_one(drop: dict) -> dict:
        async with sem:
            item_id = drop["item_id"]
            new_price = drop.get("new_price")
            if new_price is None or new_price <= 0:
                return {"item_id": item_id, "status": "error", "error": "Invalid price"}
            try:
                result = await revise_listing(item_id, price=float(new_price))
                if result["status"] == "revised":
                    return {"item_id": item_id, "status": "applied", "new_price": new_price}
                return {"item_id": item_id, "status": "error", "error": result.get("error", "Unknown")}
            except Exception as e:
                return {"item_id": item_id, "status": "error", "error": str(e)}

    results = list(await asyncio.gather(*[_drop_one(d) for d in drops]))
    applied = sum(1 for r in results if r["status"] == "applied")
    errors = len(results) - applied
    if applied > 0:
        _CACHE_FILE.delete()
        metrics_db.record_actions([r["item_id"] for r in results if r["status"] == "applied"], "drop_price")
    return {"total": len(drops), "applied": applied, "errors": errors, "results": results}
