"""eBay Trading API — ReviseItem and the Inventory API revise fallback.

``revise_listing`` is the high-level entry point; it tries the Trading API
(``ReviseItem``) and falls back to the Inventory API for listings eBay won't
let the Trading API modify.  Also hosts the shared error-classification helpers
used across the trading modules.
"""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import quote

import httpx

from app.services.ebay_auth import get_user_token
from app.services.ebay_trading_cache_sync import _update_cache_item
from app.services.ebay_trading_xml import (
    EBAY_XML_NS,
    parse_ack,
    trading_post,
    xml_escape,
)
from app.services.grading import _TITLE_GRADER_RE
from app.services.retry import request_with_retries

logger = logging.getLogger(__name__)


def build_revise_item_xml(
    item_id: str,
    *,
    title: str | None = None,
    price: float | None = None,
    quantity: int | None = None,
    item_specifics: dict[str, str] | None = None,
    picture_urls: list[str] | None = None,
    dispatch_time_max: int | None = None,
) -> str:
    """Build XML for ReviseItem. Only includes fields that are provided."""
    fields = f"<ItemID>{item_id}</ItemID>"
    if title is not None:
        fields += f"<Title>{xml_escape(title)}</Title>"
    if quantity is not None:
        fields += f"<Quantity>{quantity}</Quantity>"
    if price is not None:
        fields += f'<StartPrice currencyID="USD">{price:.2f}</StartPrice>'
    if dispatch_time_max is not None:
        fields += f"<DispatchTimeMax>{dispatch_time_max}</DispatchTimeMax>"
    if picture_urls is not None:
        pics = "".join(f"<PictureURL>{xml_escape(url)}</PictureURL>" for url in picture_urls[:12])
        fields += f"<PictureDetails>{pics}</PictureDetails>"
    if item_specifics:
        nvl = ""
        for name, value in item_specifics.items():
            nvl += f"<NameValueList><Name>{xml_escape(name)}</Name><Value>{xml_escape(value)}</Value></NameValueList>"
        fields += f"<ItemSpecifics>{nvl}</ItemSpecifics>"
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<ReviseItemRequest xmlns="{EBAY_XML_NS}">'
        "<ErrorLanguage>en_US</ErrorLanguage>"
        "<WarningLevel>High</WarningLevel>"
        f"<Item>{fields}</Item>"
        "</ReviseItemRequest>"
    )


async def revise_item(
    client: httpx.AsyncClient,
    token: str,
    item_id: str,
    **kwargs: any,
) -> dict:
    """Execute a single ReviseItem call. Returns {item_id, status, error?}."""
    xml_body = build_revise_item_xml(item_id, **kwargs)
    try:
        resp = await trading_post(client, token, "ReviseItem", xml_body, attempts=3, retry_exceptions=(Exception,))
    except Exception as e:
        return {"item_id": item_id, "status": "error", "error": str(e)}

    if resp.status_code != 200:
        return {"item_id": item_id, "status": "error", "error": f"HTTP {resp.status_code}"}

    ok, err = parse_ack(resp.text)
    if ok:
        # A ReviseItem call touches the listing (eBay re-crawls it) even when the
        # field value is unchanged, so a soft reindex via this path is real work.
        return {"item_id": item_id, "status": "revised", "changed": True}
    return {"item_id": item_id, "status": "error", "error": err}


async def _revise_via_inventory_api(
    client: httpx.AsyncClient,
    token: str,
    item_id: str,
    *,
    title: str | None = None,
    price: float | None = None,
    quantity: int | None = None,
    condition: str | None = None,
    picture_urls: list[str] | None = None,
    item_specifics: dict[str, str] | None = None,
) -> dict:
    """Fallback: revise an Inventory-API-managed listing by updating the inventory item."""
    try:
        from app.services.ebay_constants import UNGRADED_CARD_CONDITION_MAP
        from app.services.ebay_constants import base_url as inv_base_url
        from app.services.ebay_constants import headers as inv_headers
        from app.services.ebay_inventory_cache import load_cache

        # Find SKU from cache or inventory DB by item_id
        cached = load_cache()
        sku: str | None = None
        if cached:
            for item in cached.get("items", []):
                if item.get("item_id") == item_id:
                    sku = item.get("sku")
                    break
        if not sku:
            from app.db.inventory_db import get_available_location

            loc = get_available_location(item_id)
            if loc:
                sku = loc.get("storage_location")
        if not sku:
            return {
                "item_id": item_id,
                "status": "error",
                "error": f"This listing can't be modified through the API. Try re-syncing, or edit directly on eBay: https://www.ebay.com/itm/{item_id}",
            }

        # GET current inventory item (retry on transient 500s)
        get_resp = await request_with_retries(
            lambda: client.get(
                f"{inv_base_url()}/sell/inventory/v1/inventory_item/{quote(sku, safe='')}",
                headers=inv_headers(token),
                timeout=15.0,
            ),
            retry_exceptions=(),
            label=f"Inventory API GET {sku}",
        )
        if get_resp.status_code != 200:
            return {
                "item_id": item_id,
                "status": "error",
                "error": f"Inventory API GET failed: {get_resp.status_code} {get_resp.text[:200]}",
            }

        item_data = get_resp.json()

        # Strip fields that eBay rejects on PUT (e.g. zero weight, catalog refs)
        item_data.pop("packageWeightAndSize", None)
        # Remove stale catalog references — eBay auto-populates epid/isbn/upc/ean
        # on GET but if the catalog product was merged or removed, sending it back
        # on PUT causes error 25604 "Product not found".
        product = item_data.get("product")
        if isinstance(product, dict):
            for catalog_field in ("epid", "isbn", "upc", "ean"):
                product.pop(catalog_field, None)

        # Check if the item already has the desired values (avoids needless PUT)
        current_title = item_data.get("product", {}).get("title")
        current_qty = item_data.get("availability", {}).get("shipToLocationAvailability", {}).get("quantity")
        needs_put = False
        if title is not None and title != current_title:
            item_data.setdefault("product", {})["title"] = title
            needs_put = True
        if quantity is not None and quantity != current_qty:
            item_data.setdefault("availability", {}).setdefault("shipToLocationAvailability", {})["quantity"] = quantity
            needs_put = True
        if condition is not None:
            cond_value = UNGRADED_CARD_CONDITION_MAP.get(condition.upper())
            if cond_value:
                item_data["conditionDescriptors"] = [{"name": "40001", "values": [cond_value]}]
                needs_put = True
        if picture_urls is not None:
            item_data.setdefault("product", {})["imageUrls"] = picture_urls
            needs_put = True
        if item_specifics is not None:
            existing_aspects = item_data.get("product", {}).get("aspects", {})
            for name, value in item_specifics.items():
                existing_aspects[name] = [value]
            item_data.setdefault("product", {})["aspects"] = existing_aspects
            needs_put = True

        if needs_put:
            # Retry on transient 500s (e.g. "Product not found" after catalog merges)
            put_resp = await request_with_retries(
                lambda: client.put(
                    f"{inv_base_url()}/sell/inventory/v1/inventory_item/{quote(sku, safe='')}",
                    headers=inv_headers(token),
                    json=item_data,
                    timeout=15.0,
                ),
                retry_exceptions=(),
                label=f"Inventory API PUT {sku}",
            )
            if put_resp.status_code not in (200, 201, 204):
                return {
                    "item_id": item_id,
                    "status": "error",
                    "error": f"Inventory API PUT failed: {put_resp.status_code} {put_resp.text[:200]}",
                }

        # For price or quantity, also update the OFFER.
        # The inventory item's shipToLocationAvailability.quantity is the
        # "warehouse stock" level, but eBay uses the OFFER's availableQuantity
        # (when set) and pricingSummary to determine the buyer-visible listing.
        #
        # Every step here is verified: a silently-skipped lookup or a rejected
        # PUT used to still return status="revised", so a price update that never
        # reached eBay looked successful — the audit cleared the row, the next
        # sync restored eBay's unchanged price, and the card kept getting
        # re-flagged ("the UI is lying"). A failure now surfaces as an error.
        offer_applied = False
        if price is not None or quantity is not None:
            offers_resp = await client.get(
                f"{inv_base_url()}/sell/inventory/v1/offer?sku={quote(sku, safe='')}",
                headers=inv_headers(token),
                timeout=15.0,
            )
            if offers_resp.status_code != 200:
                return {
                    "item_id": item_id,
                    "status": "error",
                    "error": f"Inventory API offer lookup failed: {offers_resp.status_code} {offers_resp.text[:200]}",
                }
            offers = [o for o in offers_resp.json().get("offers", []) if o.get("offerId")]
            if not offers:
                return {
                    "item_id": item_id,
                    "status": "error",
                    "error": "No eBay offer found for this listing's SKU — price/quantity was not updated.",
                }
            for offer in offers:
                offer_id = offer["offerId"]
                # Drop read-only/derived fields eBay rejects on updateOffer (it
                # echoes them on GET but won't accept them back on PUT).
                offer.pop("listing", None)
                offer.pop("status", None)
                if price is not None:
                    offer["pricingSummary"] = {"price": {"value": f"{price:.2f}", "currency": "USD"}}
                if quantity is not None:
                    offer["availableQuantity"] = quantity
                put_offer_resp = await request_with_retries(
                    lambda offer=offer, offer_id=offer_id: client.put(
                        f"{inv_base_url()}/sell/inventory/v1/offer/{offer_id}",
                        headers=inv_headers(token),
                        json=offer,
                        timeout=15.0,
                    ),
                    retry_exceptions=(),
                    label=f"Inventory API offer PUT {offer_id}",
                )
                if put_offer_resp.status_code not in (200, 201, 204):
                    return {
                        "item_id": item_id,
                        "status": "error",
                        "error": f"Inventory API offer update failed: {put_offer_resp.status_code} {put_offer_resp.text[:200]}",
                    }
                offer_applied = True

        # ``changed`` is False when this was a pure no-op (nothing to PUT and no
        # offer update). A soft reindex passes no fields, so on an inventory-managed
        # listing it always no-ops — the caller uses this flag to avoid reporting a
        # re-index that never touched eBay.
        changed = needs_put or offer_applied
        logger.info("Revised item %s via Inventory API (SKU: %s, changed=%s)", item_id, sku, changed)
        return {"item_id": item_id, "status": "revised", "changed": changed}
    except Exception as e:
        logger.error("Inventory API revision failed for %s: %s", item_id, e)
        return {"item_id": item_id, "status": "error", "error": str(e)}


INVENTORY_ITEM_ERROR = "not allowed for inventory items"


CALL_USAGE_LIMIT_ERROR = "call usage limit has been reached"


CANNOT_MODIFY_ERROR = "cannot be listed or modified"


ALREADY_ENDED_MARKERS = (
    "already been ended",
    "already closed",
    "has ended",
    "auction has been closed",
    "listing has ended",
    "ended or is no longer available",
)


def _is_already_ended_error(err: str) -> bool:
    """True when an EndItem error means the listing was already sold/ended on eBay."""
    low = err.lower()
    return any(marker in low for marker in ALREADY_ENDED_MARKERS)


def _should_fallback_to_inventory_api(result: dict) -> bool:
    if result.get("status") != "error":
        return False
    err = result.get("error", "").lower()
    return INVENTORY_ITEM_ERROR in err or CALL_USAGE_LIMIT_ERROR in err or CANNOT_MODIFY_ERROR in err


def _resolve_quantity_sold(item_id: str) -> int:
    """Current cached QuantitySold, retained for compatibility/read callers."""
    from app.services.ebay_inventory_cache import load_cache

    cached = load_cache()
    if not cached:
        return 0
    return sum(it.get("quantity_sold", 0) for it in cached.get("items", []) if it.get("item_id") == item_id)


async def revise_listing(
    item_id: str,
    *,
    title: str | None = None,
    price: float | None = None,
    quantity: int | None = None,
    condition: str | None = None,
    picture_urls: list[str] | None = None,
    item_specifics: dict[str, str] | None = None,
    dispatch_time_max: int | None = None,
    quantity_sold: int | None = None,
) -> dict:
    """Revise a single eBay listing. High-level function that handles auth.

    ``quantity`` is the desired *available* quantity. Tries the Trading API
    first; falls back to the Inventory API when the listing was created through
    eBay's Inventory API.

    For revise calls, both Trading ``Item.Quantity`` and Inventory API
    ``availableQuantity`` take the desired number still available. eBay adds
    QuantitySold internally to the total returned by GetItem/GetSellerList.
    ``quantity_sold`` remains accepted for backward compatibility but must not
    be added to the requested available quantity.
    """
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    # Note: condition (NM/LP/MP/HP/DMG) is a conditionDescriptor, not a
    # ConditionID. Trading API doesn't support updating conditionDescriptors,
    # so condition changes always go through the Inventory API fallback.

    # eBay blocks grader names (PSA/BGS/CGC) in titles unless the listing
    # has matching Professional Grader + Grade item specifics.
    if title:
        m = _TITLE_GRADER_RE.search(title)
        if m:
            from app.services.ebay_inventory_cache import load_cache

            cached = load_cache()
            cached_aspects: dict[str, str] = {}
            if cached:
                for ci in cached.get("items", []):
                    if ci.get("item_id") == item_id:
                        cached_aspects = dict(ci.get("aspects") or {})
                        break
            cached_aspects["Professional Grader"] = m.group(1).upper()
            cached_aspects["Grade"] = m.group(2)
            cached_aspects["Graded"] = "Yes"
            if item_specifics:
                cached_aspects.update(item_specifics)
            item_specifics = cached_aspects

    from app.db import listing_channel

    # Listings created through eBay's Inventory API reject ReviseItem outright,
    # so once we've learned a listing is inventory-managed we skip the doomed
    # Trading call (it burns a daily-quota call for nothing) and revise directly.
    channel = await asyncio.to_thread(listing_channel.get_channel, item_id)

    async with httpx.AsyncClient() as client:
        if channel == listing_channel.INVENTORY:
            result = await _revise_via_inventory_api(
                client,
                token,
                item_id,
                title=title,
                price=price,
                quantity=quantity,
                condition=condition,
                picture_urls=picture_urls,
                item_specifics=item_specifics,
            )
            # A stale hint (listing no longer inventory-managed, SKU gone) should
            # forget itself so the next revise re-learns through Trading.
            if result["status"] == "error":
                await asyncio.to_thread(listing_channel.clear_channel, item_id)
        else:
            result = await revise_item(
                client,
                token,
                item_id,
                title=title,
                price=price,
                quantity=quantity,
                picture_urls=picture_urls,
                item_specifics=item_specifics,
                dispatch_time_max=dispatch_time_max,
            )

            if _should_fallback_to_inventory_api(result):
                original_error = result.get("error", "")
                logger.info("ReviseItem blocked for %s, trying Inventory API: %s", item_id, original_error)
                # Only the "not allowed for inventory items" rejection is a stable
                # channel signal — quota/cannot-modify errors are transient.
                if INVENTORY_ITEM_ERROR in original_error.lower():
                    await asyncio.to_thread(listing_channel.set_channel, item_id, listing_channel.INVENTORY)
                result = await _revise_via_inventory_api(
                    client,
                    token,
                    item_id,
                    title=title,
                    price=price,
                    quantity=quantity,
                    condition=condition,
                    picture_urls=picture_urls,
                    item_specifics=item_specifics,
                )
                if result["status"] == "error" and CALL_USAGE_LIMIT_ERROR in original_error.lower():
                    result["error"] = "eBay Trading API daily call limit reached. Resets at midnight Pacific Time."
            elif result["status"] == "revised":
                # Trading API accepted it -> remember it's Trading-managed.
                await asyncio.to_thread(listing_channel.set_channel, item_id, listing_channel.TRADING)
                if condition:
                    # Trading API succeeded for title/price/qty but condition
                    # requires the Inventory API (conditionDescriptors).
                    cond_result = await _revise_via_inventory_api(
                        client,
                        token,
                        item_id,
                        condition=condition,
                    )
                    if cond_result["status"] != "revised":
                        logger.warning("Condition update failed for %s: %s", item_id, cond_result.get("error"))
                        # Do not report the compound edit as successful when a
                        # requested field failed. Every repair UI relies on this
                        # status to decide whether it is safe to clear the row.
                        result = {
                            "item_id": item_id,
                            "status": "error",
                            "error": f"Condition update failed: {cond_result.get('error', 'unknown error')}",
                        }

    if result["status"] == "revised":
        _update_cache_item(
            item_id,
            title=title,
            price=price,
            quantity=quantity,
            picture_urls=picture_urls,
            item_specifics=item_specifics,
        )

    return result


async def revise_titles(fixes: list[dict]) -> dict:
    """Batch-revise titles. Each fix: {item_id, new_title}."""
    from app.db import listing_channel

    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    sem = asyncio.Semaphore(5)

    async def _revise_one(fix: dict, client: httpx.AsyncClient) -> dict:
        async with sem:
            item_id = fix["item_id"]
            title = fix.get("new_title")
            channel = await asyncio.to_thread(listing_channel.get_channel, item_id)
            if channel == listing_channel.INVENTORY:
                # Known inventory-managed: skip the doomed ReviseItem.
                r = await _revise_via_inventory_api(client, token, item_id, title=title)
                if r["status"] == "error":
                    await asyncio.to_thread(listing_channel.clear_channel, item_id)
            else:
                r = await revise_item(client, token, item_id, title=title)
                if _should_fallback_to_inventory_api(r):
                    if INVENTORY_ITEM_ERROR in r.get("error", "").lower():
                        await asyncio.to_thread(listing_channel.set_channel, item_id, listing_channel.INVENTORY)
                    r = await _revise_via_inventory_api(client, token, item_id, title=title)
                elif r["status"] == "revised":
                    await asyncio.to_thread(listing_channel.set_channel, item_id, listing_channel.TRADING)
            if r["status"] == "revised":
                _update_cache_item(item_id, title=title)
            return r

    async with httpx.AsyncClient() as client:
        results = list(await asyncio.gather(*[_revise_one(fix, client) for fix in fixes]))

    revised = sum(1 for r in results if r["status"] == "revised")
    errors = sum(1 for r in results if r["status"] == "error")
    logger.info("Revised %d titles, %d errors", revised, errors)
    return {"revised": revised, "errors": errors, "results": results}
