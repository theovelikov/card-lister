"""Bulk location management endpoints: mark-sold, mark-available, bulk-move, create-listing."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services import listing_images
from app.services.ebay_trading_api import end_listing, revise_listing

router = APIRouter()

logger = logging.getLogger(__name__)


async def _requantify_source_listings(counts: dict[str, int]) -> list[dict]:
    """Revise each source listing down to its remaining available count on eBay,
    ending it outright when nothing is left. Per-listing failures are non-fatal
    and surfaced in the returned dicts."""
    sem = asyncio.Semaphore(5)

    async def _update_source(ebay_item_id: str, new_available: int) -> dict:
        async with sem:
            try:
                if new_available == 0:
                    result = await end_listing(ebay_item_id)
                    return {
                        "item_id": ebay_item_id,
                        "new_quantity": 0,
                        "ebay": "ended" if result.get("status") == "ended" else "error",
                    }
                result = await revise_listing(ebay_item_id, quantity=new_available)
                return {
                    "item_id": ebay_item_id,
                    "new_quantity": new_available,
                    "ebay": "revised" if result.get("status") == "revised" else "error",
                }
            except RuntimeError as e:
                return {"item_id": ebay_item_id, "new_quantity": new_available, "ebay": "error", "error": str(e)}

    return list(await asyncio.gather(*[_update_source(iid, qty) for iid, qty in counts.items()]))


class BulkMarkSoldRequest(BaseModel):
    location_ids: list[int]


@router.post("/locations/bulk-mark-sold")
async def bulk_mark_locations_sold(body: BulkMarkSoldRequest):
    """Mark multiple inventory locations as sold and update eBay listing quantities."""
    from app.db.inventory_db import count_available_for_listing, get_location_by_id, mark_sold

    def _do_db():
        marked = 0
        skipped = 0
        listings_to_update: dict[str, int] = {}
        for loc_id in body.location_ids:
            loc = get_location_by_id(loc_id)
            if not loc or loc["status"] != "available":
                skipped += 1
                continue
            mark_sold(loc_id, order_id="manual")
            marked += 1
            if loc["ebay_item_id"]:
                listings_to_update[loc["ebay_item_id"]] = 0
        for ebay_item_id in listings_to_update:
            listings_to_update[ebay_item_id] = count_available_for_listing(ebay_item_id)
        return marked, skipped, listings_to_update

    marked, skipped, listings_to_update = await asyncio.to_thread(_do_db)

    sem = asyncio.Semaphore(5)

    async def _update_one(ebay_item_id: str, new_available: int) -> dict:
        async with sem:
            try:
                if new_available == 0:
                    result = await end_listing(ebay_item_id)
                    return {"item_id": ebay_item_id, "ebay": "ended" if result.get("status") == "ended" else "error"}
                result = await revise_listing(ebay_item_id, quantity=new_available)
                return {"item_id": ebay_item_id, "ebay": "revised" if result.get("status") == "revised" else "error"}
            except RuntimeError as e:
                return {"item_id": ebay_item_id, "ebay": "error", "error": str(e)}

    ebay_results = await asyncio.gather(*[_update_one(iid, qty) for iid, qty in listings_to_update.items()])
    ebay_errors = [r for r in ebay_results if r.get("ebay") == "error"]

    return {
        "status": "ok",
        "marked": marked,
        "skipped": skipped,
        "ebay_updated": len(ebay_results) - len(ebay_errors),
        "ebay_errors": len(ebay_errors),
    }


class BulkMarkAvailableRequest(BaseModel):
    location_ids: list[int]


@router.post("/locations/bulk-mark-available")
async def bulk_mark_locations_available(body: BulkMarkAvailableRequest):
    """Revert multiple sold locations to available and update eBay listing quantities."""
    from app.db.inventory_db import count_available_for_listing, get_location_by_id, mark_available

    def _do_db():
        reverted = 0
        skipped = 0
        listings_to_update: dict[str, int] = {}
        for loc_id in body.location_ids:
            loc = get_location_by_id(loc_id)
            if not loc or loc["status"] != "sold":
                skipped += 1
                continue
            mark_available(loc_id)
            reverted += 1
            if loc["ebay_item_id"]:
                listings_to_update[loc["ebay_item_id"]] = 0
        for ebay_item_id in listings_to_update:
            listings_to_update[ebay_item_id] = count_available_for_listing(ebay_item_id)
        return reverted, skipped, listings_to_update

    reverted, skipped, listings_to_update = await asyncio.to_thread(_do_db)

    sem = asyncio.Semaphore(5)

    async def _update_one(ebay_item_id: str, new_available: int) -> dict:
        async with sem:
            try:
                result = await revise_listing(ebay_item_id, quantity=new_available)
                return {"item_id": ebay_item_id, "ebay": "revised" if result.get("status") == "revised" else "error"}
            except RuntimeError as e:
                return {"item_id": ebay_item_id, "ebay": "error", "error": str(e)}

    ebay_results = await asyncio.gather(*[_update_one(iid, qty) for iid, qty in listings_to_update.items()])
    ebay_errors = [r for r in ebay_results if r.get("ebay") == "error"]

    return {
        "status": "ok",
        "reverted": reverted,
        "skipped": skipped,
        "ebay_updated": len(ebay_results) - len(ebay_errors),
        "ebay_errors": len(ebay_errors),
    }


class BulkMoveRequest(BaseModel):
    location_ids: list[int]
    target_item_id: str


@router.post("/locations/bulk-move")
async def bulk_move_locations(body: BulkMoveRequest):
    """Move inventory locations to a different eBay listing, updating quantities on both source and target."""
    from app.db.inventory_db import (
        count_available_for_listing,
        get_location_by_id,
        location_exists,
        update_rows_item_id,
    )

    def _do_db():
        moved_ids: list[int] = []
        conflicts: list[dict] = []
        skipped = 0
        source_listings: dict[str, int] = {}
        for loc_id in body.location_ids:
            loc = get_location_by_id(loc_id)
            if not loc or loc["status"] != "available":
                skipped += 1
                continue
            if loc["ebay_item_id"] == body.target_item_id:
                skipped += 1
                continue
            # "Missing SKU" is the no-location sentinel; it is exempt from the
            # (ebay_item_id, storage_location) unique index, so multiple copies
            # may legitimately share it. Don't treat it as a duplicate conflict.
            if loc["storage_location"] != "Missing SKU" and location_exists(
                body.target_item_id, loc["storage_location"]
            ):
                conflicts.append(
                    {"id": loc_id, "storage_location": loc["storage_location"], "reason": "already exists on target"}
                )
                continue
            moved_ids.append(loc_id)
            if loc["ebay_item_id"]:
                source_listings[loc["ebay_item_id"]] = 0
        if moved_ids:
            update_rows_item_id(moved_ids, body.target_item_id)
        for ebay_item_id in source_listings:
            source_listings[ebay_item_id] = count_available_for_listing(ebay_item_id)
        return moved_ids, conflicts, skipped, source_listings

    moved_ids, conflicts, skipped, source_listings = await asyncio.to_thread(_do_db)

    source_updates = await _requantify_source_listings(source_listings)

    target_update: dict = {}
    if moved_ids:
        from app.db.inventory_db import count_available_for_listing

        target_available = await asyncio.to_thread(count_available_for_listing, body.target_item_id)
        try:
            result = await revise_listing(body.target_item_id, quantity=target_available)
            target_update = {
                "item_id": body.target_item_id,
                "new_quantity": target_available,
                "ebay": "revised" if result.get("status") == "revised" else "error",
            }
        except RuntimeError as e:
            target_update = {
                "item_id": body.target_item_id,
                "new_quantity": target_available,
                "ebay": "error",
                "error": str(e),
            }

    return {
        "status": "ok",
        "moved": len(moved_ids),
        "skipped": skipped,
        "conflicts": conflicts,
        "source_updates": source_updates,
        "target_update": target_update,
    }


# ---------------------------------------------------------------------------
# Create a NEW eBay listing out of selected inventory rows
# ---------------------------------------------------------------------------


def _load_and_validate_rows(location_ids: list[int]) -> tuple[list[dict], list[dict]]:
    """Load rows by id, dropping missing/non-available ones. Sync — call via to_thread."""
    from app.db.inventory_db import get_location_by_id

    valid: list[dict] = []
    skipped: list[dict] = []
    for loc_id in location_ids:
        row = get_location_by_id(loc_id)
        if not row:
            skipped.append({"id": loc_id, "reason": "not_found"})
        elif row["status"] != "available":
            skipped.append({"id": loc_id, "reason": "not_available"})
        else:
            valid.append(row)
    return valid, skipped


def _mixed_identity(rows: list[dict]) -> bool:
    """True when the rows are not all the same card+language (a misfile mix)."""
    identities = {(r["card_name"], r["set_name"], r["card_number"], r["language"] or "en") for r in rows}
    return len(identities) > 1


def _load_export_settings():
    from app.db.settings_db import get_ebay_export_settings
    from app.models.card import EbayExportSettings

    return EbayExportSettings(**(get_ebay_export_settings() or {}))


def _listing_images_for_row(row: dict) -> list[str]:
    """The row's existing eBay pictures, upgraded to the large listing variant.

    Prefers the cache's full picture list (front *and* back) over the single
    ``inventory.image_url`` gallery URL, which loses the back of the card.
    """
    from app.services.ebay_inventory_cache import load_cache

    item_id = row.get("ebay_item_id")
    urls: list[str] = []
    if item_id:
        cached = load_cache() or {}
        for it in cached.get("items", []):
            if it.get("item_id") == item_id:
                urls = list(it.get("image_urls") or [])
                break
    if not urls and row.get("image_url"):
        urls = [row["image_url"]]
    return [listing_images.upgrade_variant(u) for u in urls]


def _collect_images(rows: list[dict], card) -> tuple[list[str], str]:
    """Image candidates for the listing, plus where they came from.

    A row pinned to catalog art when it was first listed keeps it, ahead of
    everything else. Otherwise, per row: the scan photos, else the row's existing
    eBay pictures; the catalog image is a whole-listing last resort. Anything
    eBay would reject as too small (error 25002) is skipped — legacy sessions
    kept only a 146x200 thumbnail of the scan, and preferring that over a
    full-res picture is what made publishes fail. Deduped, order preserved.

    The returned source is ``"scan" | "listing" | "catalog" | "catalog_pinned"``,
    best (most specific to the actual card) wins; callers warn when it's
    ``"catalog"``, since stock art doesn't show the copy being sold —
    ``"catalog_pinned"`` is that same art chosen on purpose, so it doesn't warn.
    """
    from app.services import channel_move
    from app.services.ebay_inventory_primitives import stock_back_ref

    if card is not None and card.image_url_large and any(r.get("use_catalog_images") for r in rows):
        back = stock_back_ref(card.game)
        return ([card.image_url_large, back] if back else [card.image_url_large]), "catalog_pinned"

    imgs: list[str] = []
    source = "catalog"
    for r in rows:
        storage = r.get("storage_location")
        slot_imgs = channel_move._scan_images_for_slot(storage) if storage else []
        usable_scans = [u for u in slot_imgs if listing_images.is_publishable(u)]
        if usable_scans:
            imgs.extend(usable_scans)
            source = "scan"
            continue
        if slot_imgs:
            logger.info(
                "Slot %s has only sub-%dpx scan photos (%s) — falling back to the listing picture",
                storage,
                listing_images.MIN_LONGEST_SIDE,
                ", ".join(listing_images.describe(u) for u in slot_imgs),
            )
        row_imgs = [u for u in _listing_images_for_row(r) if listing_images.is_publishable(u)]
        if row_imgs:
            imgs.extend(row_imgs)
            if source != "scan":
                source = "listing"
    if not imgs and card is not None and card.image_url_large:
        imgs.append(card.image_url_large)
        source = "catalog"
    return list(dict.fromkeys(imgs)), source


def _build_new_listing_preview(valid: list[dict], finish_override: str | None, condition_override: str | None) -> dict:
    """Assemble the create-listing preview. Sync — call via to_thread (no eBay calls)."""
    from app.db.inventory_db import search_listings_by_card
    from app.services.ebay_export import generate_title
    from app.services.ebay_inventory_cache import load_cache
    from app.services.finish_estimation import get_available_finishes
    from app.services.inventory_card_resolution import resolve_card_for_row
    from app.services.price_enrichment import compute_listing_price

    rep = valid[0]
    card, resolution_source = resolve_card_for_row(rep)
    settings = _load_export_settings()

    finish = finish_override or rep.get("finish") or "Normal"
    condition = condition_override or rep.get("condition") or "NM"
    language = rep.get("language") or "en"

    warnings: list[str] = []
    title = None
    price = None
    if card is not None:
        title = generate_title(card, finish, settings.title_template, condition, language=language)
        price = compute_listing_price(card, settings, condition, finish)
        if price is None:
            warnings.append("Price could not be computed — enter a price manually.")
    else:
        warnings.append("Could not resolve this card in the catalog — check the row's set and number.")

    image_candidates, image_source = _collect_images(valid, card)
    if not image_candidates:
        warnings.append("No image found for this card — a photo is required to list.")
    elif image_source == "catalog":
        warnings.append(
            "Using catalog stock art — there's no photo of your actual card at "
            f"{listing_images.MIN_LONGEST_SIDE}px or larger. Rescan to show its real condition."
        )

    source_item_ids = {r["ebay_item_id"] for r in valid if r["ebay_item_id"]}
    exact_match = None
    related: list[dict] = []
    if card is not None:
        cache_map: dict[str, list[dict]] = {}
        cached = load_cache()
        if cached:
            for it in cached.get("items", []):
                if it.get("item_id"):
                    cache_map.setdefault(it["item_id"], []).append(it)
        # Search by the row's stored identity (what inventory is keyed on), so the
        # source listing itself is found and can be flagged is_source.
        inv_rows = search_listings_by_card(
            rep.get("card_name") or "", rep.get("set_name") or "", rep.get("card_number") or "", language
        )
        for r in inv_rows:
            item_id = r["ebay_item_id"]
            is_source = item_id in source_item_ids
            cache_items = cache_map.get(item_id, [])
            row_finish = (r.get("finish") or "").lower()
            cache_item = next(
                (c for c in cache_items if (c.get("finish") or "").lower() == row_finish),
                cache_items[0] if cache_items else None,
            )
            entry = {
                "ebay_item_id": item_id,
                "price": cache_item["price"] if cache_item else None,
                "title": r.get("title") or (cache_item.get("title", "") if cache_item else ""),
                "quantity": cache_item["quantity"] if cache_item else r.get("location_count", 1),
                "finish": r.get("finish", ""),
                "condition": r.get("condition", ""),
                "is_source": is_source,
            }
            finish_match = (r.get("finish", "").lower() == finish.lower()) if r.get("finish") else False
            cond_match = (r.get("condition", "").upper() == condition.upper()) if r.get("condition") else True
            if finish_match and cond_match and not is_source and exact_match is None:
                exact_match = entry
            else:
                related.append(entry)
        if exact_match is not None:
            warnings.append("A matching listing already exists — move there instead.")

    return {
        "resolved": card is not None,
        "card_id": card.id if card else None,
        "card": card.model_dump() if card else None,
        "resolution_source": resolution_source,
        "finish": finish,
        "condition": condition,
        "language": language,
        "finish_options": get_available_finishes(card),
        "title": title,
        "price": price,
        "image_candidates": image_candidates,
        "image_source": image_source,
        "existing": {"exact_match": exact_match, "related": related},
        "rows": [
            {
                "id": r["id"],
                "storage_location": r.get("storage_location"),
                "condition": r.get("condition"),
                "finish": r.get("finish"),
            }
            for r in valid
        ],
        "warnings": warnings,
    }


class NewListingPreviewRequest(BaseModel):
    location_ids: list[int]
    finish: str | None = None
    condition: str | None = None


@router.post("/locations/new-listing-preview")
async def new_listing_preview(body: NewListingPreviewRequest):
    """Preview a new eBay listing that would be created from the selected rows."""
    valid, skipped = await asyncio.to_thread(_load_and_validate_rows, body.location_ids)
    if valid and _mixed_identity(valid):
        raise HTTPException(status_code=400, detail="Selected rows are not the same card — resolve the misfile first.")
    if not valid:
        return {
            "resolved": False,
            "card_id": None,
            "card": None,
            "resolution_source": "none",
            "rows": [],
            "skipped": skipped,
            "warnings": ["No available rows selected."],
        }

    preview = await asyncio.to_thread(_build_new_listing_preview, valid, body.finish, body.condition)
    preview["skipped"] = skipped
    return preview


class CreateListingRequest(BaseModel):
    location_ids: list[int]
    finish: str
    condition: str
    price: float
    custom_title: str | None = None


@router.post("/locations/create-listing")
async def create_listing_from_locations(body: CreateListingRequest):
    """Create a brand-new eBay listing for the selected rows and repoint them to it.

    Ordering is safety-critical (see verify_review's disabled flow): the rows are
    detached from their source listing FIRST so bulk_publish can't find them and
    revise the source instead of creating a new listing. Any failure after the
    detach rolls the rows back to available.
    """
    from app.db.inventory_db import (
        attach_rows_to_listing,
        count_available_for_listing,
        mark_rows_ended,
        unend_rows,
    )
    from app.models.card import EbayListingItem
    from app.services.ebay_export import generate_title
    from app.services.ebay_inventory import bulk_publish
    from app.services.inventory_card_resolution import resolve_card_for_row

    # Step 1: re-validate rows (available + uniform identity).
    valid, skipped = await asyncio.to_thread(_load_and_validate_rows, body.location_ids)
    if not valid:
        raise HTTPException(status_code=400, detail="No available rows selected.")
    if _mixed_identity(valid):
        raise HTTPException(status_code=400, detail="Selected rows are not the same card — resolve the misfile first.")

    rep = valid[0]
    ids = [r["id"] for r in valid]
    source_item_ids = {str(r["ebay_item_id"]) for r in valid if r["ebay_item_id"]}
    language = rep.get("language") or "en"

    # Step 2: resolve the catalog card.
    card, _resolution_source = await asyncio.to_thread(resolve_card_for_row, rep)
    if card is None:
        raise HTTPException(status_code=422, detail="Could not resolve this card in the catalog.")

    settings = await asyncio.to_thread(_load_export_settings)

    # Step 3: build the listing images (eBay requires at least one).
    image_urls, image_source = await asyncio.to_thread(_collect_images, valid, card)
    if not image_urls:
        raise HTTPException(status_code=422, detail="No image available for this card — eBay requires at least one.")
    if image_source == "catalog":
        # Auditable after the fact: these listings show stock art, not the card sold.
        logger.warning(
            "Listing %s (%s %s #%s) is being published with catalog stock art — no usable card photo",
            rep.get("storage_location"),
            card.name,
            card.set_name,
            card.number,
        )

    # Step 4: detach the rows from their source FIRST.
    ended = await asyncio.to_thread(mark_rows_ended, ids)
    if ended < len(ids):
        await asyncio.to_thread(unend_rows, ids)
        raise HTTPException(status_code=409, detail="Some rows were no longer available — nothing was listed.")

    # Step 5: publish a genuinely new listing (no dedupe, no duplicate local rows).
    storage = rep.get("storage_location")
    custom_label = None if storage == "Missing SKU" else storage
    item = EbayListingItem(
        card=card,
        condition=body.condition,
        finish=body.finish,
        price=body.price,
        quantity=len(ids),
        custom_label=custom_label,
        custom_title=body.custom_title,
        image_urls=image_urls,
    )
    try:
        publish_result = await bulk_publish([item], settings, language, dedupe_existing=False, record_inventory=False)
    except Exception as e:  # any publish failure (network, API, DB) must roll the detach back
        await asyncio.to_thread(unend_rows, ids)
        raise HTTPException(status_code=502, detail=f"Publishing the new listing failed: {e}") from e

    results = publish_result.get("results") or []
    primary = next((r for r in results if r.get("status") == "published"), results[0] if results else {})
    new_id = primary.get("listing_id")

    # Step 6: guard against a non-publish or a listing id that is actually a source
    # (defense in depth — that would mean bulk_publish revised a source listing).
    if primary.get("status") != "published" or not new_id or str(new_id) in source_item_ids:
        await asyncio.to_thread(unend_rows, ids)
        detail = primary.get("error") or "Publishing the new listing did not return a new listing id."
        raise HTTPException(status_code=502, detail=f"{detail} (rows restored to available)")

    new_title = primary.get("title") or generate_title(
        card, body.finish, settings.title_template, body.condition, language=language
    )

    # Step 7: repoint the (still-ended) rows to the new listing and restore them.
    attached = await asyncio.to_thread(
        attach_rows_to_listing, ids, new_id, title=new_title, condition=body.condition, finish=body.finish
    )
    if attached < len(ids):
        logger.warning("create-listing: attached %d of %d rows to new listing %s", attached, len(ids), new_id)

    # Step 8: requantify the source listings (non-fatal per-listing errors).
    counts = await asyncio.to_thread(lambda: {iid: count_available_for_listing(iid) for iid in source_item_ids})
    source_updates = await _requantify_source_listings(counts)

    return {
        "status": "ok",
        "created": len(ids),
        "new_item_id": new_id,
        "title": new_title,
        "price": body.price,
        "skipped": skipped,
        "conflicts": [],
        "source_updates": source_updates,
        "target_update": {"item_id": new_id, "new_quantity": len(ids), "ebay": "published"},
    }
