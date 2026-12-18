"""
eBay Inventory API bulk operations: batch publish, update existing listings.

Single-listing primitives (SKU generation, offer building, image upload)
live in ebay_inventory_primitives.py.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from app.models.card import EbayExportSettings, EbayListingItem
from app.services.condition_resolution import is_managed_sku
from app.services.ebay_auth import get_user_token
from app.services.ebay_constants import (
    base_url as _base_url,
)
from app.services.ebay_constants import (
    headers as _headers,
)
from app.services.ebay_export import _effective_language
from app.services.ebay_inventory_primitives import (
    _build_inventory_item_payload,
    _build_offer_payload,
    _create_offer,
    _generate_sku,
    _publish_offer,
    _put_inventory_item,
    _resolve_listing_title,
    compute_offer_price,
    stock_back_ref,
    upload_item_images,
)
from app.services.ebay_listing_dedup import (
    build_existing_titles_from_cache,
    card_key_from_card,
    fetch_existing_titles_parallel,
)
from app.services.retry import acall_with_retries

logger = logging.getLogger(__name__)


def _cached_image_url(item_id: str) -> str:
    """Picture eBay already hosts for a live listing, or "" if unknown."""
    from app.services.ebay_inventory_cache import load_cache

    if not item_id:
        return ""
    cached = load_cache()
    for it in (cached or {}).get("items", []):
        if it.get("item_id") == item_id:
            return it.get("image_url", "") or ""
    return ""


BATCH_SIZE = 25
BATCH_DELAY_SECONDS = 0.5

_RATE_LIMIT_MARKERS = (
    "call usage limit has been reached",
    "daily call limit reached",
)


def _is_rate_limit_result(result: dict | None) -> bool:
    """True when eBay has exhausted the API quota for the current window."""
    if not result or result.get("status") != "error":
        return False
    error = str(result.get("error") or "").lower()
    return any(marker in error for marker in _RATE_LIMIT_MARKERS)


async def _rollback_inventory_row(row_id: int | None) -> None:
    """Remove a row inserted for an eBay update that did not succeed."""
    if row_id is None:
        return

    from app.db.inventory_db import get_inventory_db

    def _delete() -> None:
        with get_inventory_db() as conn:
            conn.execute("DELETE FROM inventory WHERE id = ? AND status = 'available'", (row_id,))

    await asyncio.to_thread(_delete)


async def _bulk_create_offers(
    client: httpx.AsyncClient,
    token: str,
    prepared: list[tuple[str, EbayListingItem]],
    export_settings: EbayExportSettings,
    errors: dict[str, str] | None = None,
) -> dict[str, str]:
    """Create up to 20 offers in one API call. Returns {sku: offer_id}.

    Populates ``errors`` (if given) with the real eBay failure text per SKU so
    the caller can surface it instead of a generic message.
    """
    requests_payload = []
    for sku, item in prepared:
        requests_payload.append(_build_offer_payload(sku, item, export_settings))

    resp: httpx.Response | None = None
    try:
        resp = await client.post(
            f"{_base_url()}/sell/inventory/v1/bulk_create_offer",
            headers=_headers(token),
            json={"requests": requests_payload},
            timeout=60.0,
        )
    except httpx.HTTPError as e:
        logger.warning("Bulk create offers errored (%s), falling back to individual", e)

    offer_map: dict[str, str] = {}
    fallback_items: list[tuple[str, EbayListingItem]] = []

    if resp is not None and resp.status_code in (200, 207):
        data = resp.json()
        responses = data.get("responses", [])
        sku_to_item = dict(prepared)
        for r in responses:
            sku = r.get("sku", "")
            offer_id = r.get("offerId")
            status = r.get("statusCode", 0)
            if status in (200, 201) and offer_id:
                offer_map[sku] = offer_id
            else:
                errors = r.get("errors", [])
                existing_offer_id = next(
                    (p["value"] for e in errors for p in e.get("parameters", []) if p.get("name") == "offerId"),
                    None,
                )
                if existing_offer_id:
                    offer_map[sku] = existing_offer_id
                elif sku in sku_to_item:
                    fallback_items.append((sku, sku_to_item[sku]))
    else:
        if resp is not None:
            logger.warning("Bulk create offers failed (%s), falling back to individual", resp.status_code)
        fallback_items = list(prepared)

    for sku, item in fallback_items:
        try:
            offer_map[sku] = await acall_with_retries(
                lambda sku=sku, item=item: _create_offer(client, token, sku, item, export_settings),
                retry_exceptions=(httpx.HTTPError, RuntimeError),
                label=f"Offer creation for {sku}",
            )
        except (httpx.HTTPError, RuntimeError) as e:
            logger.error("Individual offer creation failed after 3 attempts for %s: %s", sku, e)
            if errors is not None:
                errors[sku] = f"Offer creation failed: {e}"

    return offer_map


async def _trim_offers_to_budget(offer_map: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Cut a publish batch down to the listing credits still available this cycle.

    Returns ``(allowed_offers, skipped_by_sku)`` where each skipped SKU carries a
    user-facing reason. Publishing is what spends the credit — the offers we drop
    here stay created and unpublished, so they can be published next cycle with no
    rework.
    """
    from app.services.listing_credits.recorder import trim_to_budget

    if not offer_map:
        return offer_map, {}

    allowed = await trim_to_budget(len(offer_map), purpose="bulk_publish")
    if allowed >= len(offer_map):
        return offer_map, {}

    skus = list(offer_map)
    kept = {sku: offer_map[sku] for sku in skus[:allowed]}
    reason = f"eBay listing credit cap reached for this month ({allowed} of {len(skus)} published)"
    dropped = {sku: reason for sku in skus[allowed:]}
    logger.warning("bulk_publish: credit budget allowed %d of %d offers", allowed, len(skus))
    return kept, dropped


async def _bulk_publish_offers(
    client: httpx.AsyncClient,
    token: str,
    offer_map: dict[str, str],
    errors: dict[str, str] | None = None,
) -> dict[str, str]:
    """Publish up to 20 offers in one API call. Returns {sku: listing_id}.

    Populates ``errors`` (if given) with eBay's real publish failure text per
    SKU (e.g. missing item specifics) so the caller can surface it.

    Each successful publish spends a listing credit and is recorded in the ledger.
    Only the *bulk* successes are recorded here — offers that fall back to
    ``_publish_offer`` are recorded by that function, so recording them again
    would double-count (the dedupe key makes it harmless, but the split keeps the
    ``source`` attribution honest).
    """
    sku_by_offer = {v: k for k, v in offer_map.items()}
    requests_payload = [{"offerId": oid} for oid in offer_map.values()]

    # bulkPublishOffer processes offers serially on eBay's side and can
    # legitimately exceed 30s for a full 25-offer chunk.
    resp: httpx.Response | None = None
    try:
        resp = await client.post(
            f"{_base_url()}/sell/inventory/v1/bulk_publish_offer",
            headers=_headers(token),
            json={"requests": requests_payload},
            timeout=120.0,
        )
    except httpx.HTTPError as e:
        logger.warning("Bulk publish offers errored (%s), falling back to individual", e)

    listing_map: dict[str, str] = {}
    fallback_offer_ids: list[str] = []
    bulk_published: list[tuple[str, str]] = []

    if resp is not None and resp.status_code in (200, 207):
        data = resp.json()
        for r in data.get("responses", []):
            offer_id = r.get("offerId", "")
            listing_id = r.get("listingId")
            status = r.get("statusCode", 0)
            sku = sku_by_offer.get(offer_id, offer_id)
            if status in (200, 201) and listing_id:
                listing_map[sku] = listing_id
                bulk_published.append((listing_id, sku))
            else:
                fallback_offer_ids.append(offer_id)
    else:
        if resp is not None:
            logger.warning("Bulk publish offers failed (%s), falling back to individual", resp.status_code)
        fallback_offer_ids = list(offer_map.values())

    for offer_id in fallback_offer_ids:
        sku = sku_by_offer.get(offer_id, offer_id)

        async def _publish(offer_id: str = offer_id, sku: str = sku) -> str:
            listing_id = await _publish_offer(client, token, offer_id, sku=sku, credit_source="bulk_publish")
            if not listing_id:
                raise RuntimeError("publish returned no listing id")
            return listing_id

        try:
            listing_map[sku] = await acall_with_retries(
                _publish,
                retry_exceptions=(httpx.HTTPError, RuntimeError),
                label=f"Publish for {sku}",
            )
        except (httpx.HTTPError, RuntimeError) as e:
            logger.error("Individual publish failed after 3 attempts for %s: %s", sku, e)
            if errors is not None:
                errors[sku] = f"Publish failed: {e}"

    if bulk_published:
        from app.services.listing_credits.recorder import record_publishes

        await record_publishes(bulk_published, source="bulk_publish")

    return listing_map


async def _bulk_create_inventory_items(
    client: httpx.AsyncClient,
    token: str,
    entries: list[tuple[str, EbayListingItem, dict]],
) -> tuple[set[str], dict[str, str]]:
    """Create up to 25 inventory items in one API call.

    ``entries`` is [(sku, item, payload)]. Returns (ok_skus, errors_by_sku).
    Per-SKU failures (and a failed bulk call) fall back to individual PUTs
    before being reported as errors.
    """
    # The bulk variant requires locale per entry (the per-item PUT gets it
    # from the Content-Language header instead).
    requests_payload = [{"sku": sku, "locale": "en_US", **payload} for sku, _item, payload in entries]

    ok: set[str] = set()
    fallback: list[tuple[str, dict]] = []
    errors: dict[str, str] = {}

    resp: httpx.Response | None = None
    try:
        resp = await client.post(
            f"{_base_url()}/sell/inventory/v1/bulk_create_or_replace_inventory_item",
            headers=_headers(token),
            json={"requests": requests_payload},
            timeout=30.0,
        )
    except httpx.HTTPError as e:
        logger.warning("Bulk inventory item call errored (%s), falling back to individual", e)

    if resp is not None and resp.status_code in (200, 207):
        payload_by_sku = {sku: payload for sku, _item, payload in entries}
        responded: set[str] = set()
        for r in resp.json().get("responses", []):
            sku = r.get("sku", "")
            responded.add(sku)
            if r.get("statusCode", 0) in (200, 201, 204):
                ok.add(sku)
            elif sku in payload_by_sku:
                fallback.append((sku, payload_by_sku[sku]))
        for sku, _item, payload in entries:
            if sku not in responded:
                fallback.append((sku, payload))
    else:
        if resp is not None:
            logger.warning(
                "Bulk inventory item creation failed (%s), falling back to individual: %s",
                resp.status_code,
                resp.text[:300],
            )
        fallback = [(sku, payload) for sku, _item, payload in entries]

    for sku, payload in fallback:
        try:
            await _put_inventory_item(client, token, sku, payload)
            ok.add(sku)
        except (httpx.HTTPError, RuntimeError) as e:
            errors[sku] = str(e)
            logger.error("Inventory item creation failed for %s: %s", sku, e)

    return ok, errors


async def _listing_liveness(item_id: str) -> str:
    """Classify a listing via a live GetItem before mutating local state.

    Returns ``"ended"`` only when eBay confirms a definitively dead listing
    (``Completed``/``Ended``), ``"active"`` when it is still live, and
    ``"unknown"`` on a transient GetItem failure.  A stale cache or a flaky
    API call must never cause a live listing's rows to be marked ended.
    """
    from app.services.ebay_trading_api import get_item

    live = await get_item(item_id)
    if live.get("status") == "error":
        return "unknown"
    if live.get("listing_status", "") in ("Completed", "Ended"):
        return "ended"
    return "active"


_END_SYNC_THROTTLE_SECONDS = 60.0
_last_end_sync = 0.0


async def _end_listing_rows(item_id: str) -> None:
    """Mark a confirmed-dead listing's rows ended, after importing fresh orders.

    The overwhelmingly common reason a listing we were about to reuse is dead is
    that it *sold out* — so its remaining local rows are the copies the buyer
    just paid for, not leftovers. Ending them first strands the order with no
    locations (the pull sheet then falls back to the listing's stale SKU, sending
    you to a slot that shipped months ago). Syncing orders first records those
    copies as sold, and ``mark_listing_ended`` only touches what's genuinely
    left. Throttled so a bulk publish that hits several dead listings doesn't
    re-fetch orders for each one; a failed sync is not a reason to skip the end.
    """
    global _last_end_sync

    from app.db.inventory_db import mark_listing_ended

    now = time.monotonic()
    if now - _last_end_sync >= _END_SYNC_THROTTLE_SECONDS:
        _last_end_sync = now
        try:
            from app.services.order_sync import fetch_orders_and_sync

            await fetch_orders_and_sync(force=True)
        except Exception as e:
            logger.warning("Order sync before ending %s failed: %s", item_id, e)

    await asyncio.to_thread(mark_listing_ended, item_id)


async def _try_update_existing(
    item: EbayListingItem,
    client: httpx.AsyncClient,
    token: str,
    export_settings: EbayExportSettings,
    existing_titles: dict[str, list[str]] | None = None,
    language: str = "en",
) -> dict | None:
    """Check if an existing listing matches this card. If so, update it.

    Returns a result dict if updated, or None if no match found.
    """
    new_row_id: int | None = None
    try:
        from app.db.inventory_db import (
            DuplicateSlotError,
            add_location,
            get_locations_for_item,
            search_existing_listing,
        )
        from app.services.ebay_trading_api import revise_item

        card = item.card
        card_name = card.display_name
        set_name = card.display_set_name
        condition = item.condition
        finish = item.finish
        eff_lang = _effective_language(language, card.language, item.language)

        existing_item_id = await asyncio.to_thread(
            search_existing_listing, card_name, set_name, condition, finish, card.number, eff_lang
        )
        if not existing_item_id:
            return None

        from app.services.ebay_inventory_cache import load_cache

        cached = await asyncio.to_thread(load_cache)
        listing_image = ""
        if cached:
            for it in cached.get("items", []):
                if it.get("item_id") == existing_item_id:
                    listing_image = it.get("image_url", "") or ""
                    break
            active_ids = {it["item_id"] for it in cached.get("items", []) if it.get("item_id")}
            if existing_item_id not in active_ids:
                # The cache snapshot can be stale — a freshly created listing
                # isn't indexed yet — so confirm with a live GetItem before
                # marking anything ended.
                liveness = await _listing_liveness(existing_item_id)
                if liveness == "ended":
                    logger.warning("Listing %s confirmed ended on eBay, marking ended", existing_item_id)
                    await _end_listing_rows(existing_item_id)
                    return None
                if liveness == "unknown":
                    logger.warning(
                        "Listing %s missing from cache and GetItem failed; skipping without marking ended",
                        existing_item_id,
                    )
                    return {
                        "sku": _generate_sku(item),
                        "listing_id": existing_item_id,
                        "status": "error",
                        "error": (
                            f"Couldn't verify listing {existing_item_id} on eBay (GetItem failed); "
                            "skipped without marking it ended — retry once eBay is reachable"
                        ),
                    }
                # liveness == "active": the cache was stale; reuse the live listing.
                logger.info(
                    "Listing %s missing from cache but live on eBay; reusing",
                    existing_item_id,
                )

        # Determine storage location from the SKU
        sku = _generate_sku(item)
        storage = sku if sku and not is_managed_sku(sku) else "Missing SKU"

        # Add location to local inventory (idempotent — returns None
        # when the exact (item_id, storage_location) pair already exists,
        # which happens on session re-publish).
        from app.services.ebay_listing_dedup import generate_varied_title

        if item.custom_title:
            listing_title = item.custom_title
        else:
            listing_title = generate_varied_title(
                card,
                finish,
                export_settings.title_template,
                condition,
                existing_titles,
                language=eff_lang,
            )
        new_row_id = await asyncio.to_thread(
            add_location,
            ebay_item_id=existing_item_id,
            storage_location=storage,
            title=listing_title,
            card_name=card_name,
            set_name=set_name,
            card_number=card.number,
            condition=condition,
            finish=finish,
            image_url=listing_image,
            language=eff_lang,
        )

        if new_row_id is None:
            # Already tracked — this is a re-publish, not a new card.
            # Skip the eBay revision to avoid phantom qty bumps.
            return {
                "sku": sku,
                "listing_id": existing_item_id,
                "status": "updated_existing",
                "new_quantity": None,
                "skipped_duplicate": True,
            }

        # Count new available quantity
        locations = await asyncio.to_thread(get_locations_for_item, existing_item_id)
        new_qty = sum(1 for loc in locations if loc["status"] == "available")

        # ReviseItem to increment quantity on eBay
        from app.services.ebay_trading_api import INVENTORY_ITEM_ERROR, _revise_via_inventory_api

        # ReviseItem quantity is the desired AVAILABLE count; eBay adds prior
        # sales internally to the total returned by its read APIs.
        result = await revise_item(client, token, existing_item_id, quantity=new_qty, title=listing_title)

        if result["status"] == "error" and INVENTORY_ITEM_ERROR in result.get("error", "").lower():
            result = await _revise_via_inventory_api(
                client,
                token,
                existing_item_id,
                quantity=new_qty,
                title=listing_title,
            )

        if result["status"] == "revised":
            # Mirror the revise into the local cache. This path talks to the
            # low-level Trading/Inventory calls instead of ``revise_listing``, so
            # nothing else writes the new quantity back — and every audit surface
            # (repair preview, Local Inventory, integrity audit) compares local
            # rows against the *cached* quantity. Skipping this made every copy
            # merged into an existing listing read as a fresh "eBay under local"
            # discrepancy until the next full sync, which is what kept refilling
            # the Repair modal. (A revise eBay silently drops is still caught:
            # the integrity audit live-verifies listings that gained rows.)
            from app.services.ebay_trading_cache_sync import _update_cache_item

            await asyncio.to_thread(
                _update_cache_item,
                existing_item_id,
                quantity=new_qty,
                title=listing_title,
            )
            return {
                "sku": sku,
                "listing_id": existing_item_id,
                "status": "updated_existing",
                "new_quantity": new_qty,
            }

        ENDED_LISTING_ERRORS = (
            "auction ended",
            "it is not possible to revise",
            "this listing has ended",
            "invalid item id",
        )
        err_lower = result.get("error", "").lower()
        if any(phrase in err_lower for phrase in ENDED_LISTING_ERRORS):
            await _rollback_inventory_row(new_row_id)
            new_row_id = None
            # eBay returns these errors for transient reasons too, so confirm
            # the listing is really dead before marking its rows ended.
            liveness = await _listing_liveness(existing_item_id)
            if liveness == "ended":
                logger.warning(
                    "Listing %s confirmed ended on eBay, falling through to new listing: %s",
                    existing_item_id,
                    result.get("error"),
                )
                await _end_listing_rows(existing_item_id)
                return None
            # Still live (or unverifiable): do NOT mark ended.  Surface the
            # failure to the user instead of only logging it.
            verify_note = "eBay still shows it active" if liveness == "active" else "eBay status could not be verified"
            logger.warning(
                "ReviseItem reported an ended-like error for %s but %s; not marking ended: %s",
                existing_item_id,
                verify_note,
                result.get("error"),
            )
            return {
                "sku": sku,
                "listing_id": existing_item_id,
                "status": "error",
                "error": (
                    f"Couldn't update listing {existing_item_id}: "
                    f"{result.get('error', 'ReviseItem failed')} "
                    f"({verify_note}; left untouched, quantity not synced)"
                ),
            }

        await _rollback_inventory_row(new_row_id)
        new_row_id = None
        return {
            "sku": sku,
            "listing_id": existing_item_id,
            "status": "error",
            "error": f"ReviseItem failed: {result.get('error', 'unknown')}",
        }
    except DuplicateSlotError as e:
        # The card's slot already holds an active card on another listing.
        # Surface it (don't create a duplicate, don't fall through to a new
        # listing) so the user can fix the slot.
        return {
            "sku": _generate_sku(item),
            "listing_id": e.existing_item_id,
            "status": "error",
            "error": str(e),
        }
    except Exception as e:
        # Catch broadly: inventory DB may not exist, eBay API may timeout,
        # JSON/XML parsing may fail.  In all cases fall through to normal
        # publish so the card isn't silently dropped.  The idempotent
        # add_location() prevents duplicate rows on retry.
        await _rollback_inventory_row(new_row_id)
        logger.warning("_try_update_existing failed: %s", e)
        return None


def _with_catalog_images(item: EbayListingItem) -> EbayListingItem:
    """Swap an item's own scans for the matched card's catalog art + a stock back.

    Returned unchanged when the match has no catalog image, so that one card
    still publishes from its scans instead of failing the batch — callers count
    the identity returns to report how many fell back.
    """
    catalog = item.card.image_url_large
    if not catalog:
        return item
    back = stock_back_ref(item.card.game)
    return item.model_copy(
        update={
            "front_image_b64": None,
            "back_image_b64": None,
            "image_urls": [catalog, back] if back else [catalog],
        }
    )


def _apply_catalog_images(items: list[EbayListingItem], batch: bool) -> tuple[list[EbayListingItem], int]:
    """Swap in catalog art wherever it was asked for; count the ones that couldn't.

    ``batch`` turns every card catalog (the header checkbox);
    ``item.use_catalog_images`` opts a single row in (the match panel toggle), so
    one session can mix its own scans with catalog art. The count is of cards
    that *asked* and had no catalog image — they publish from their scans.
    """
    swapped: list[EbayListingItem] = []
    fallbacks = 0
    for item in items:
        if not (batch or item.use_catalog_images):
            swapped.append(item)
            continue
        with_catalog = _with_catalog_images(item)
        if with_catalog is item:
            fallbacks += 1
        swapped.append(with_catalog)
    return swapped, fallbacks


async def bulk_publish(
    items: list[EbayListingItem],
    export_settings: EbayExportSettings,
    language: str = "en",
    *,
    dedupe_existing: bool = True,
    record_inventory: bool = True,
    use_catalog_images: bool = False,
) -> dict:
    """Publish multiple cards to eBay using bulk API endpoints.

    For each item, first checks if an existing listing matches (same card,
    condition, finish). If so, updates the existing listing's quantity
    instead of creating a new one. Otherwise creates a new listing.

    ``dedupe_existing=False`` forces a genuinely new listing: the Step-1
    existing-listing check (which revises a matching live listing instead of
    creating one) is skipped entirely. ``record_inventory=False`` skips the
    local ``add_location`` bookkeeping so no duplicate inventory rows are created
    — used by callers that manage the rows themselves (create-listing-from-rows).
    ``use_catalog_images=True`` lists the matched card's catalog art plus a
    generic card back instead of the seller's scans; it only affects genuinely
    new listings, since a revised existing listing keeps its own pictures. The
    same swap happens per card for any item carrying ``use_catalog_images``.
    """
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    # Resolve every card's language once, here: the per-card override set in
    # Review beats the batch language, which beats the matched DB row. Everything
    # downstream then reads item.language rather than re-deriving the precedence,
    # so the title, the eBay aspect and the inventory row can't disagree.
    items = [
        item.model_copy(update={"language": _effective_language(language, item.card.language, item.language)})
        for item in items
    ]

    # Swap pictures before the dedup grouping so every downstream phase — the
    # upload, the inventory-row thumbnail, the cache entry — sees one picture set.
    items, scan_fallbacks = _apply_catalog_images(items, use_catalog_images)
    if scan_fallbacks:
        logger.info("%d card(s) have no catalog image — publishing those from their scans", scan_fallbacks)

    semaphore = asyncio.Semaphore(8)

    async with httpx.AsyncClient() as client:
        # Fetch existing titles once for the entire bulk operation.
        # Fast path: use the local inventory cache (instant).
        # Fallback: parallel API fetch (much faster than sequential).
        phase_start = time.perf_counter()
        existing_titles = await asyncio.to_thread(build_existing_titles_from_cache)
        if existing_titles is None:
            logger.info("No usable cache for dedup — falling back to parallel API fetch")
            try:
                existing_titles = await fetch_existing_titles_parallel(client, token)
            except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError) as e:
                logger.warning("Dedup fetch failed due to network error, proceeding without dedup: %s", e)
                existing_titles = {}
        logger.info("bulk_publish: dedup titles ready in %.2fs", time.perf_counter() - phase_start)

        results: list[dict] = []

        # Step 0: merge within-batch duplicates FIRST (same card, condition, finish)
        # so they become a single item with quantity > 1 before checking existing listings.
        grouped: dict[str, list[EbayListingItem]] = {}
        for item in items:
            item_lang = item.language
            key = (
                f"{item.card.display_name}|{item.card.display_set_name}|{item.card.number}"
                f"|{item.condition}|{item.finish}|{item_lang}"
            )
            grouped.setdefault(key, []).append(item)

        merged_items: list[EbayListingItem] = []
        extras_map: dict[str, list[EbayListingItem]] = {}
        for group in grouped.values():
            primary = group[0]
            if len(group) > 1:
                primary = primary.model_copy(update={"quantity": len(group)})
            merged_items.append(primary)
            if len(group) > 1:
                primary_sku = _generate_sku(primary)
                extras_map[primary_sku] = group[1:]

        # Step 1: check each merged item against existing listings.
        # When dedupe_existing is False the caller wants a genuinely new listing,
        # so skip the check that would revise a matching live listing instead and
        # send every merged item straight to the new-listing path.
        phase_start = time.perf_counter()
        new_items: list[EbayListingItem] = []
        rate_limited = False
        deferred = 0
        stop_reason: str | None = None
        for item_index, item in enumerate(merged_items if dedupe_existing else []):
            update_result = await _try_update_existing(
                item, client, token, export_settings, existing_titles, language=language
            )
            if _is_rate_limit_result(update_result):
                stop_reason = "eBay's API call limit is exhausted. Publishing stopped so the remaining cards can retry."
                results.append(
                    {
                        "sku": _generate_sku(item),
                        "status": "rate_limited",
                        "error": stop_reason,
                    }
                )
                remaining = merged_items[item_index:]
                deferred = sum(1 + len(extras_map.get(_generate_sku(pending), [])) for pending in remaining)
                rate_limited = True
                logger.warning("bulk_publish stopped at the first quota error; %d card(s) deferred", deferred)
                break
            if update_result:
                results.append(update_result)
                # Also record extras for successfully updated items
                sku = _generate_sku(item)
                if sku in extras_map:
                    conflicted_skus: set[str] = set()
                    if update_result.get("listing_id"):
                        try:
                            from app.db.inventory_db import (
                                DuplicateSlotError,
                                add_location,
                                get_locations_for_item,
                            )
                            from app.services.ebay_export import generate_title
                            from app.services.ebay_trading_revise import revise_listing

                            listing_id = update_result["listing_id"]
                            # Merged onto a listing that already exists, so its
                            # picture comes from the cache rather than an upload.
                            listing_image = await asyncio.to_thread(_cached_image_url, listing_id)
                            extras_inserted = 0
                            for extra in extras_map[sku]:
                                card = extra.card
                                extra_sku = _generate_sku(extra)
                                storage = extra_sku if extra_sku and not is_managed_sku(extra_sku) else "Missing SKU"
                                extra_lang = _effective_language(language, card.language, extra.language)
                                inv_title = generate_title(
                                    card,
                                    extra.finish,
                                    export_settings.title_template,
                                    extra.condition,
                                    language=extra_lang,
                                )
                                try:
                                    extra_row_id = await asyncio.to_thread(
                                        add_location,
                                        ebay_item_id=listing_id,
                                        storage_location=storage,
                                        title=inv_title,
                                        card_name=card.display_name,
                                        set_name=card.display_set_name,
                                        card_number=card.number,
                                        condition=extra.condition,
                                        finish=extra.finish,
                                        image_url=listing_image,
                                        language=extra_lang,
                                    )
                                except DuplicateSlotError as e:
                                    conflicted_skus.add(extra_sku)
                                    results.append({"sku": extra_sku, "status": "error", "error": str(e)})
                                    continue
                                if extra_row_id is not None:
                                    extras_inserted += 1

                            # _try_update_existing revised eBay using the available
                            # count taken BEFORE these extras were inserted, so the
                            # listing is short by the extras.  Re-revise once to the
                            # final available count.  Skip when no extra row was
                            # actually inserted (full re-publish of tracked rows) to
                            # avoid a phantom quantity bump.
                            if extras_inserted:
                                listing_locations = await asyncio.to_thread(get_locations_for_item, listing_id)
                                final_qty = sum(1 for loc in listing_locations if loc["status"] == "available")
                                revise_result = await revise_listing(listing_id, quantity=final_qty)
                                if revise_result.get("status") != "error":
                                    update_result["new_quantity"] = final_qty
                        except (ImportError, OSError, RuntimeError, ValueError):
                            pass  # Optional inventory tracking — non-critical
                    # Emit results for each merged extra so the frontend
                    # can mark every card as published, not just the primary.
                    # Skip ones that already got a duplicate-slot error result.
                    for extra in extras_map[sku]:
                        extra_sku = _generate_sku(extra)
                        if extra_sku in conflicted_skus:
                            continue
                        results.append(
                            {
                                "sku": extra_sku,
                                "listing_id": update_result.get("listing_id"),
                                "status": update_result["status"],
                                "skipped_duplicate": update_result.get("skipped_duplicate"),
                            }
                        )
            else:
                new_items.append(item)

        if rate_limited:
            updated = sum(1 for result in results if result.get("status") == "updated_existing")
            errors = sum(1 for result in results if result.get("status") == "error")
            return {
                "total": len(items),
                "published": 0,
                "updated_existing": updated,
                "errors": errors,
                "results": results,
                "scan_fallbacks": scan_fallbacks,
                "rate_limited": True,
                "deferred": deferred,
                "stop_reason": stop_reason,
            }

        if not dedupe_existing:
            new_items = merged_items

        logger.info(
            "bulk_publish: existing-listing check for %d items in %.2fs (%d new)",
            len(merged_items),
            time.perf_counter() - phase_start,
            len(new_items),
        )

        # Process remaining items that need new listings
        async def _throttled_upload(item: EbayListingItem) -> EbayListingItem:
            async with semaphore:
                return await upload_item_images(item, client=client, token=token)

        # Accumulators for cache injection after all batches
        prepared_all: list[tuple[str, EbayListingItem]] = []
        listing_map_all: dict[str, str] = {}
        title_map: dict[str, str] = {}

        for batch_start in range(0, len(new_items), BATCH_SIZE):
            batch = new_items[batch_start : batch_start + BATCH_SIZE]

            # Phase A: upload images in parallel (bounded by the semaphore).
            phase_start = time.perf_counter()
            upload_results = await asyncio.gather(*(_throttled_upload(item) for item in batch), return_exceptions=True)

            uploaded: list[EbayListingItem] = []
            for i, result in enumerate(upload_results):
                if isinstance(result, BaseException):
                    results.append(
                        {
                            "sku": _generate_sku(batch[i]),
                            "status": "error",
                            "error": str(result),
                        }
                    )
                else:
                    uploaded.append(result)
            images_elapsed = time.perf_counter() - phase_start

            if not uploaded:
                continue

            # Phase B: SKUs, titles, and payloads built serially so each title
            # lands in existing_titles before the next same-card item varies off it.
            entries: list[tuple[str, EbayListingItem, dict]] = []
            titles_by_sku: dict[str, str] = {}
            for item in uploaded:
                sku = _generate_sku(item)
                title = _resolve_listing_title(item, export_settings, existing_titles, language=language)
                existing_titles.setdefault(card_key_from_card(item.card), []).append(title)
                titles_by_sku[sku] = title
                entries.append((sku, item, _build_inventory_item_payload(sku, item, title)))

            # Phase C: one bulk inventory-item call for the whole chunk.
            phase_start = time.perf_counter()
            ok_skus, inv_errors = await _bulk_create_inventory_items(client, token, entries)
            inventory_elapsed = time.perf_counter() - phase_start

            prepared: list[tuple[str, EbayListingItem, str]] = []
            for sku, item, _payload in entries:
                if sku in ok_skus:
                    prepared.append((sku, item, titles_by_sku[sku]))
                else:
                    results.append(
                        {
                            "sku": sku,
                            "status": "error",
                            "error": inv_errors.get(sku, "Inventory item creation failed"),
                        }
                    )

            if not prepared:
                continue

            # Phase D: bulk create offers (pass without title)
            phase_start = time.perf_counter()
            prepared_no_title = [(sku, item) for sku, item, _title in prepared]
            offer_errors: dict[str, str] = {}
            publish_errors: dict[str, str] = {}
            offer_map = await _bulk_create_offers(
                client, token, prepared_no_title, export_settings, errors=offer_errors
            )

            # Phase E: bulk publish offers — but only as many as the month's
            # listing-credit budget still allows. Trimming beats failing the whole
            # request: a 500-card session that lists 300 and says why is far more
            # useful than one that lists nothing.
            offer_map, credit_skipped = await _trim_offers_to_budget(offer_map)
            for skipped_sku, reason in credit_skipped.items():
                publish_errors.setdefault(skipped_sku, reason)

            listing_map = await _bulk_publish_offers(client, token, offer_map, errors=publish_errors)
            offers_elapsed = time.perf_counter() - phase_start

            logger.info(
                "bulk_publish chunk %d-%d: images %.2fs, inventory %.2fs, offers+publish %.2fs",
                batch_start,
                batch_start + len(batch),
                images_elapsed,
                inventory_elapsed,
                offers_elapsed,
            )

            # Track for cache injection
            for sku, item, title in prepared:
                prepared_all.append((sku, item))
                title_map[sku] = title
                lid = listing_map.get(sku)
                if lid:
                    listing_map_all[sku] = lid

            # Collect results + record in local inventory
            for sku, item, title in prepared:
                offer_id = offer_map.get(sku)
                listing_id = listing_map.get(sku)
                if offer_id and listing_id:
                    results.append(
                        {
                            "sku": sku,
                            "offer_id": offer_id,
                            "listing_id": listing_id,
                            "status": "published",
                            "title": title,
                        }
                    )
                    # Emit results for each merged extra so the frontend
                    # can mark every card as published, not just the primary.
                    for extra in extras_map.get(sku, []):
                        extra_sku = _generate_sku(extra)
                        results.append(
                            {
                                "sku": extra_sku,
                                "listing_id": listing_id,
                                "status": "published",
                            }
                        )
                    if not record_inventory:
                        continue
                    # Record in local inventory (primary + any merged extras)
                    try:
                        from app.db.inventory_db import DuplicateSlotError, add_location
                        from app.services.ebay_export import generate_title

                        all_items_for_listing = [item, *extras_map.get(sku, [])]
                        # Every row on this listing shows the listing's picture
                        # (already EPS-hosted by the upload phase). Storing it
                        # here is what keeps the pull sheet's thumbnails filled —
                        # the only other source is a cache backfill that runs on
                        # an Inventory page load, which a sale need never wait for.
                        listing_image = item.image_urls[0] if item.image_urls else ""
                        for inv_item in all_items_for_listing:
                            card = inv_item.card
                            inv_sku = _generate_sku(inv_item)
                            storage = inv_sku if inv_sku and not is_managed_sku(inv_sku) else "Missing SKU"
                            inv_lang = _effective_language(language, card.language, inv_item.language)
                            inv_title = generate_title(
                                card,
                                inv_item.finish,
                                export_settings.title_template,
                                inv_item.condition,
                                language=inv_lang,
                            )
                            try:
                                await asyncio.to_thread(
                                    add_location,
                                    ebay_item_id=listing_id,
                                    storage_location=storage,
                                    title=inv_title,
                                    card_name=card.display_name,
                                    set_name=card.display_set_name,
                                    card_number=card.number,
                                    condition=inv_item.condition,
                                    finish=inv_item.finish,
                                    image_url=listing_image,
                                    language=inv_lang,
                                    # Same condition _with_catalog_images swapped
                                    # on, so the row records what was actually
                                    # published — a card with no catalog art went
                                    # out on its scans and must not be pinned.
                                    use_catalog_images=bool(
                                        (inv_item.use_catalog_images or use_catalog_images) and card.image_url_large
                                    ),
                                )
                            except DuplicateSlotError as e:
                                results.append(
                                    {"sku": inv_sku, "listing_id": listing_id, "status": "error", "error": str(e)}
                                )
                    except (ImportError, OSError, RuntimeError, ValueError):
                        pass  # Optional inventory tracking — non-critical
                else:
                    # Surface eBay's real reason (bad aspects, price, policy, an
                    # existing broken offer, …) rather than a generic message.
                    reason = publish_errors.get(sku) or offer_errors.get(sku) or "Failed to create offer or publish"
                    results.append(
                        {
                            "sku": sku,
                            "offer_id": offer_id,
                            "status": "error",
                            "error": reason,
                        }
                    )
                    # Emit error results for merged extras too
                    for extra in extras_map.get(sku, []):
                        extra_sku = _generate_sku(extra)
                        results.append(
                            {
                                "sku": extra_sku,
                                "status": "error",
                                "error": reason,
                            }
                        )

            if batch_start + BATCH_SIZE < len(new_items):
                await asyncio.sleep(BATCH_DELAY_SECONDS)

    published = sum(1 for r in results if r.get("status") == "published")
    updated = sum(1 for r in results if r.get("status") == "updated_existing")
    errors = sum(1 for r in results if r.get("status") == "error")

    # Inject newly published items into the eBay cache so they show
    # images/prices immediately without a full cache refresh.
    if published > 0:
        from app.services.ebay_export import build_aspects
        from app.services.ebay_inventory_cache import inject_published_items

        cache_entries = []
        for sku, item in prepared_all:
            listing_id = listing_map_all.get(sku)
            title = title_map.get(sku, "")
            if not listing_id:
                continue
            card = item.card
            image_url = item.image_urls[0] if item.image_urls else ""
            cache_entries.append(
                {
                    "item_id": listing_id,
                    "sku": sku,
                    "title": title,
                    "price": compute_offer_price(item, export_settings),
                    "quantity": item.quantity,
                    "quantity_sold": 0,
                    "image_url": image_url,
                    "aspects": {
                        k: v[0] if isinstance(v, list) and v else v
                        for k, v in build_aspects(card, item.finish, sku, language=item.language).items()
                    },
                    "category_id": "183454",
                }
            )
        await asyncio.to_thread(inject_published_items, cache_entries)

    return {
        "total": len(results),
        "published": published,
        "updated_existing": updated,
        "errors": errors,
        "results": results,
        "scan_fallbacks": scan_fallbacks,
    }
