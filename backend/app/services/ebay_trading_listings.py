"""eBay Trading API — listing lifecycle (end, relist, combine, create).

EndItem (+ Inventory API fallback), RelistFixedPriceItem, duplicate combining,
and AddFixedPriceItem creation.
"""

from __future__ import annotations

import logging
from urllib.parse import quote
from xml.etree import ElementTree

import httpx

from app.services.ebay_auth import get_user_token
from app.services.ebay_trading_cache_sync import _remove_cache_item, _update_cache_item
from app.services.ebay_trading_revise import (
    CALL_USAGE_LIMIT_ERROR,
    _is_already_ended_error,
    _revise_via_inventory_api,
    _should_fallback_to_inventory_api,
    revise_item,
)
from app.services.ebay_trading_xml import (
    EBAY_XML_NS,
    parse_ack,
    trading_post,
    xml_escape,
    xml_text,
)
from app.services.listing_location import require_item_location

logger = logging.getLogger(__name__)


def _build_end_item_xml(item_id: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<EndItemRequest xmlns="{EBAY_XML_NS}">'
        f"<ItemID>{item_id}</ItemID>"
        "<EndingReason>NotAvailable</EndingReason>"
        "</EndItemRequest>"
    )


async def end_item(
    client: httpx.AsyncClient,
    token: str,
    item_id: str,
) -> dict:
    """End a single eBay listing. Returns {item_id, status, error?}."""
    try:
        resp = await trading_post(client, token, "EndItem", _build_end_item_xml(item_id))
        if resp.status_code != 200:
            return {"item_id": item_id, "status": "error", "error": f"HTTP {resp.status_code}"}

        ok, err = parse_ack(resp.text)
        if ok:
            return {"item_id": item_id, "status": "ended"}
        return {"item_id": item_id, "status": "error", "error": err}
    except Exception as e:
        return {"item_id": item_id, "status": "error", "error": str(e)}


async def end_listing(item_id: str, *, mark_ended: bool = True) -> dict:
    """End a listing — high-level function with auth.

    Falls back to the Inventory API when the Trading API is blocked.
    """
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    async with httpx.AsyncClient() as client:
        result = await end_item(client, token, item_id)

        if _should_fallback_to_inventory_api(result):
            trading_error = result.get("error", "")
            logger.info("EndItem blocked for %s, trying Inventory API: %s", item_id, trading_error)
            result = await _end_via_inventory_api(client, token, item_id)
            if result["status"] == "error" and CALL_USAGE_LIMIT_ERROR in trading_error.lower():
                result["error"] = trading_error

    if result["status"] == "ended":
        _remove_cache_item(item_id)
        if mark_ended:
            from app.db.inventory_db import mark_listing_ended

            mark_listing_ended(item_id)

    return result


def _resolve_sku_for_item(item_id: str, cached_item: dict | None = None) -> str | None:
    """Resolve the eBay inventory SKU for an item_id: passed cache row → cache
    scan → local inventory DB. Shared by every Inventory-API path so the SKU
    lookup has one source of truth."""
    if cached_item and cached_item.get("sku"):
        return cached_item["sku"]

    from app.services.ebay_inventory_cache import load_cache

    cached = load_cache()
    if cached:
        for item in cached.get("items", []):
            if item.get("item_id") == item_id:
                if item.get("sku"):
                    return item["sku"]
                break

    from app.db.inventory_db import get_available_location

    loc = get_available_location(item_id)
    if loc:
        return loc.get("storage_location")
    return None


async def _offers_for_sku(client: httpx.AsyncClient, token: str, sku: str) -> list[dict]:
    """All inventory offers for a SKU (empty when the SKU has no offer — i.e.
    the listing isn't Inventory-API-managed)."""
    from app.services.ebay_constants import base_url as inv_base_url
    from app.services.ebay_constants import headers as inv_headers

    resp = await client.get(
        f"{inv_base_url()}/sell/inventory/v1/offer?sku={quote(sku, safe='')}",
        headers=inv_headers(token),
        timeout=15.0,
    )
    if resp.status_code != 200:
        return []
    return [o for o in resp.json().get("offers", []) if o.get("offerId")]


async def _end_via_inventory_api(
    client: httpx.AsyncClient,
    token: str,
    item_id: str,
) -> dict:
    """Fallback: end an Inventory-API-managed listing by withdrawing offer + deleting item."""
    from app.services.ebay_constants import base_url as inv_base_url
    from app.services.ebay_constants import headers as inv_headers

    sku = _resolve_sku_for_item(item_id)
    if not sku:
        return {"item_id": item_id, "status": "error", "error": "SKU not found in cache for Inventory API fallback"}

    # Find and withdraw the offer
    offers_resp = await client.get(
        f"{inv_base_url()}/sell/inventory/v1/offer?sku={quote(sku, safe='')}",
        headers=inv_headers(token),
        timeout=15.0,
    )
    if offers_resp.status_code == 200:
        for offer in offers_resp.json().get("offers", []):
            offer_id = offer.get("offerId")
            if offer_id:
                await client.post(
                    f"{inv_base_url()}/sell/inventory/v1/offer/{offer_id}/withdraw",
                    headers=inv_headers(token),
                    timeout=15.0,
                )

    # Delete the inventory item
    del_resp = await client.delete(
        f"{inv_base_url()}/sell/inventory/v1/inventory_item/{quote(sku, safe='')}",
        headers=inv_headers(token),
        timeout=15.0,
    )
    if del_resp.status_code in (200, 204):
        logger.info("Ended item %s via Inventory API (SKU: %s)", item_id, sku)
        return {"item_id": item_id, "status": "ended"}

    return {
        "item_id": item_id,
        "status": "error",
        "error": f"Inventory API delete failed: {del_resp.status_code} {del_resp.text[:200]}",
    }


async def combine_listings(
    primary_item_id: str,
    duplicate_item_ids: list[str],
    new_quantity: int,
) -> dict:
    """Combine duplicate listings into one.

    1. ReviseItem on primary → set new quantity
    2. EndItem on each duplicate
    Falls back to Inventory API when Trading API is blocked.
    Returns {primary, revised, ended, errors, results}.
    """
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    results: list[dict] = []

    async with httpx.AsyncClient() as client:
        # Step 1: update quantity on primary
        revise_result = await revise_item(
            client,
            token,
            primary_item_id,
            quantity=new_quantity,
        )

        if _should_fallback_to_inventory_api(revise_result):
            logger.info(
                "ReviseItem blocked for %s, trying Inventory API: %s", primary_item_id, revise_result.get("error")
            )
            revise_result = await _revise_via_inventory_api(
                client,
                token,
                primary_item_id,
                quantity=new_quantity,
            )

        results.append(revise_result)

        if revise_result["status"] != "revised":
            return {
                "primary": primary_item_id,
                "revised": 0,
                "ended": 0,
                "errors": 1,
                "results": results,
                "error": f"Failed to revise primary: {revise_result.get('error')}",
            }

        _update_cache_item(primary_item_id, quantity=new_quantity)

        # Step 2: end each duplicate
        for dup_id in duplicate_item_ids:
            end_result = await end_item(client, token, dup_id)

            if _should_fallback_to_inventory_api(end_result):
                logger.info("EndItem blocked for %s, trying Inventory API: %s", dup_id, end_result.get("error"))
                end_result = await _end_via_inventory_api(client, token, dup_id)

            # An already-sold listing is the outcome we wanted — treat it as ended, not a failure.
            if end_result["status"] == "error" and _is_already_ended_error(end_result.get("error", "")):
                logger.info("EndItem: %s already ended on eBay, treating as success", dup_id)
                end_result = {"item_id": dup_id, "status": "ended", "already_ended": True}

            results.append(end_result)
            if end_result["status"] == "ended":
                _remove_cache_item(dup_id)

    ended = sum(1 for r in results if r.get("status") == "ended")
    errors = sum(1 for r in results if r.get("status") == "error")

    return {
        "primary": primary_item_id,
        "revised": 1 if revise_result["status"] == "revised" else 0,
        "ended": ended,
        "errors": errors,
        "results": results,
    }


async def relist_item(
    item_id: str,
    *,
    credit_source: str = "relist_item",
    credit_preflighted: bool = False,
    quantity: int | None = None,
) -> dict:
    """Relist an ended eBay listing. Returns {old_item_id, new_item_id, status, error?}.

    Uses RelistFixedPriceItem which creates a new listing from the ended one
    and returns the new item_id.

    This spends a listing credit — the same as letting the listing auto-renew —
    so a success is recorded in the credit ledger. The dedupe key is the *old*
    item id, which can only be relisted successfully once, so the retry at
    ``ebay_listing_refresher`` and the known double-relist race can't double-count.
    """
    if not credit_preflighted:
        from app.services.listing_credits.recorder import spend_gate

        await spend_gate(1, purpose=credit_source)

    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    quantity_xml = "" if quantity is None else f"<Quantity>{quantity}</Quantity>"
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<RelistFixedPriceItemRequest xmlns="{EBAY_XML_NS}">'
        f"<Item><ItemID>{item_id}</ItemID>{quantity_xml}</Item>"
        "</RelistFixedPriceItemRequest>"
    )

    async with httpx.AsyncClient() as client:
        try:
            resp = await trading_post(client, token, "RelistFixedPriceItem", xml, timeout=20.0)
            if resp.status_code != 200:
                return {"old_item_id": item_id, "status": "error", "error": f"HTTP {resp.status_code}"}

            root = ElementTree.fromstring(resp.text)
            ok, err = parse_ack(resp.text)
            if not ok:
                return {"old_item_id": item_id, "status": "error", "error": err}

            new_id_el = root.find(f".//{{{EBAY_XML_NS}}}ItemID")
            new_item_id = new_id_el.text if new_id_el is not None else item_id

            logger.info("Relisted %s → %s", item_id, new_item_id)
            from app.services.listing_credits.recorder import record_relist

            await record_relist(item_id, new_item_id, source=credit_source)
            return {
                "old_item_id": item_id,
                "new_item_id": new_item_id,
                "status": "relisted",
            }
        except Exception as e:
            return {"old_item_id": item_id, "status": "error", "error": str(e)}


async def relist_inventory_listing(item_id: str, cached_item: dict | None = None) -> dict:
    """Relist an Inventory-API-managed listing by withdrawing its offer + re-publishing.

    Trading ``RelistFixedPriceItem`` is rejected for inventory-managed listings,
    and ``end_listing``'s inventory fallback *deletes* the inventory item — so
    the old refresh path ended these destructively and then failed to relist,
    orphaning them. This path is non-destructive: it withdraws the offer only
    (the inventory item and its stock survive), then re-publishes the same offer,
    which mints a fresh listingId (the new item_id).

    Detection is probe-based — the ``listing_channel`` table is learned-only and
    misses never-revised listings. If the SKU has no inventory offer the listing
    isn't inventory-managed, so we return ``not_inventory`` and the caller falls
    back to the Trading end+relist path.

    The offer must be the one backing *item_id*: when the SKU's offers all back a
    DIFFERENT listing, this item_id was already relisted and the entry being
    refreshed is a stale ghost — withdrawing ``offers[0]`` there would end the
    live replacement (the 2026-07-12 double-relist incident), so we return
    ``already_refreshed`` instead of touching anything. An offer with no
    listingId is safe to take: there is no live listing to kill, and publishing
    it is the recovery for a prior withdraw-then-failed-republish.

    Returns one of:
      ``{old_item_id, new_item_id, status: "relisted"}``
      ``{old_item_id, status: "error", error, ended_but_not_relisted: bool}``
      ``{old_item_id, status: "skipped", not_inventory: True}``
      ``{old_item_id, status: "skipped", already_refreshed: True}``
    """
    from app.services.ebay_constants import base_url as inv_base_url
    from app.services.ebay_constants import headers as inv_headers
    from app.services.ebay_inventory_primitives import _publish_offer
    from app.services.listing_credits.recorder import spend_gate

    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    sku = _resolve_sku_for_item(item_id, cached_item)
    if not sku:
        return {"old_item_id": item_id, "status": "skipped", "not_inventory": True}

    async with httpx.AsyncClient() as client:
        offers = await _offers_for_sku(client, token, sku)
        if not offers:
            # No inventory offer for this SKU → not inventory-managed.
            return {"old_item_id": item_id, "status": "skipped", "not_inventory": True}

        offer_id = None
        for offer in offers:
            if (offer.get("listing") or {}).get("listingId") == item_id:
                offer_id = offer["offerId"]
                break
        if not offer_id:
            dangling = [o for o in offers if not (o.get("listing") or {}).get("listingId")]
            if dangling:
                offer_id = dangling[0]["offerId"]
            elif all((o.get("listing") or {}).get("listingStatus") == "ENDED" for o in offers):
                return {"old_item_id": item_id, "status": "skipped", "not_inventory": True}
            else:
                logger.info(
                    "Inventory relist %s: SKU %s offers back other listing(s) — ghost of an already-refreshed listing",
                    item_id,
                    sku,
                )
                return {"old_item_id": item_id, "status": "skipped", "already_refreshed": True}

        # Check the credit budget before withdrawing the live offer. Letting the
        # publish call discover a full budget would leave an otherwise healthy
        # listing ended with nothing in its place.
        await spend_gate(1, purpose="refresher")

        # Withdraw the offer ONLY (no DELETE) — ends the live listing while
        # keeping the offer + stock so we can re-publish it for a fresh item_id.
        wd = await client.post(
            f"{inv_base_url()}/sell/inventory/v1/offer/{offer_id}/withdraw",
            headers=inv_headers(token),
            timeout=15.0,
        )
        # A non-2xx here is usually "already withdrawn/ended" (e.g. a prior run
        # withdrew but failed to publish). Publish is the operation that matters
        # and is itself verified, so proceed regardless.
        if wd.status_code not in (200, 204):
            logger.info(
                "Withdraw for %s (offer %s) returned %s; attempting publish anyway",
                item_id,
                offer_id,
                wd.status_code,
            )

        try:
            new_item_id = await _publish_offer(
                client,
                token,
                offer_id,
                sku=sku,
                credit_source="refresher",
                credit_preflighted=True,
            )
        except Exception:
            try:
                new_item_id = await _publish_offer(
                    client,
                    token,
                    offer_id,
                    sku=sku,
                    credit_source="refresher",
                    credit_preflighted=True,
                )  # retry once
            except Exception as e:
                logger.warning("Inventory relist %s: withdrew but republish failed: %s", item_id, e)
                return {
                    "old_item_id": item_id,
                    "status": "error",
                    "error": f"Republish failed: {e}",
                    "ended_but_not_relisted": True,
                }
        if not new_item_id:
            return {
                "old_item_id": item_id,
                "status": "error",
                "error": "Republish returned no listingId",
                "ended_but_not_relisted": True,
            }

        logger.info("Relisted inventory-managed %s → %s (offer %s)", item_id, new_item_id, offer_id)
        return {"old_item_id": item_id, "new_item_id": new_item_id, "status": "relisted"}


def build_add_fixed_price_item_xml(
    *,
    title: str,
    category_id: str,
    condition_id: int,
    condition_description: str = "",
    description_html: str,
    variations: list[dict],
    variation_name: str,
    picture_urls: list[str],
    item_specifics: dict[str, str] | None = None,
    seller_profiles: dict[str, str] | None = None,
    listing_duration: str = "GTC",
    country: str = "US",
    currency: str = "USD",
    dispatch_time_max: int = 2,
    location: str | None = None,
    postal_code: str | None = None,
    weight_lbs: int = 0,
    weight_oz: int = 0,
    package_type: str = "PackageThickEnvelope",
) -> str:
    """Build XML for AddFixedPriceItem with multi-variation support.

    Each variation dict: {label, price, quantity, sku}.
    seller_profiles dict: {fulfillment_id, payment_id, return_id}.
    """
    fields = f"<Title>{xml_escape(title)}</Title>"
    fields += f"<PrimaryCategory><CategoryID>{category_id}</CategoryID></PrimaryCategory>"
    fields += f"<ConditionID>{condition_id}</ConditionID>"
    if condition_description:
        fields += f"<ConditionDescription>{xml_escape(condition_description)}</ConditionDescription>"
    fields += f"<Description><![CDATA[{description_html}]]></Description>"
    fields += f"<ListingDuration>{listing_duration}</ListingDuration>"
    fields += "<ListingType>FixedPriceItem</ListingType>"
    fields += f"<Country>{country}</Country>"
    fields += f"<Currency>{currency}</Currency>"
    fields += f"<DispatchTimeMax>{dispatch_time_max}</DispatchTimeMax>"
    location, postal_code = require_item_location(location, postal_code)
    if location:
        fields += f"<Location>{xml_escape(location)}</Location>"
    if postal_code:
        fields += f"<PostalCode>{xml_escape(postal_code)}</PostalCode>"
    if weight_lbs or weight_oz:
        fields += (
            "<ShippingPackageDetails>"
            f"<ShippingPackage>{package_type}</ShippingPackage>"
            f'<WeightMajor unit="lbs">{weight_lbs}</WeightMajor>'
            f'<WeightMinor unit="oz">{weight_oz}</WeightMinor>'
            "</ShippingPackageDetails>"
        )

    if picture_urls:
        pics = "".join(f"<PictureURL>{xml_escape(url)}</PictureURL>" for url in picture_urls[:12])
        fields += f"<PictureDetails>{pics}</PictureDetails>"

    if item_specifics:
        nvl = ""
        for name, value in item_specifics.items():
            nvl += f"<NameValueList><Name>{xml_escape(name)}</Name><Value>{xml_escape(value)}</Value></NameValueList>"
        fields += f"<ItemSpecifics>{nvl}</ItemSpecifics>"

    # Variations container
    values_xml = "".join(f"<Value>{xml_escape(v['label'])}</Value>" for v in variations)
    var_set = (
        "<VariationSpecificsSet>"
        "<NameValueList>"
        f"<Name>{xml_escape(variation_name)}</Name>"
        f"{values_xml}"
        "</NameValueList>"
        "</VariationSpecificsSet>"
    )

    var_items = ""
    for v in variations:
        var_items += (
            "<Variation>"
            f"<SKU>{xml_escape(v['sku'])}</SKU>"
            f'<StartPrice currencyID="{currency}">{v["price"]:.2f}</StartPrice>'
            f"<Quantity>{v['quantity']}</Quantity>"
            "<VariationSpecifics>"
            "<NameValueList>"
            f"<Name>{xml_escape(variation_name)}</Name>"
            f"<Value>{xml_escape(v['label'])}</Value>"
            "</NameValueList>"
            "</VariationSpecifics>"
            "</Variation>"
        )

    fields += f"<Variations>{var_set}{var_items}</Variations>"

    if seller_profiles:
        sp = ""
        if seller_profiles.get("fulfillment_id"):
            sp += f"<SellerShippingProfile><ShippingProfileID>{seller_profiles['fulfillment_id']}</ShippingProfileID></SellerShippingProfile>"
        if seller_profiles.get("return_id"):
            sp += f"<SellerReturnProfile><ReturnProfileID>{seller_profiles['return_id']}</ReturnProfileID></SellerReturnProfile>"
        if seller_profiles.get("payment_id"):
            sp += f"<SellerPaymentProfile><PaymentProfileID>{seller_profiles['payment_id']}</PaymentProfileID></SellerPaymentProfile>"
        fields += f"<SellerProfiles>{sp}</SellerProfiles>"

    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<AddFixedPriceItemRequest xmlns="{EBAY_XML_NS}">'
        "<ErrorLanguage>en_US</ErrorLanguage>"
        "<WarningLevel>High</WarningLevel>"
        f"<Item>{fields}</Item>"
        "</AddFixedPriceItemRequest>"
    )


async def add_fixed_price_item(
    xml_body: str,
    *,
    verify_only: bool = False,
) -> dict:
    """Execute AddFixedPriceItem (or VerifyAddFixedPriceItem).

    Returns {item_id, status, fees?, error?}.

    A real add spends a listing credit and is recorded in the ledger; a verify
    costs nothing and is not.
    """

    call_name = "VerifyAddFixedPriceItem" if verify_only else "AddFixedPriceItem"
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    if verify_only:
        xml_body = xml_body.replace("AddFixedPriceItemRequest", "VerifyAddFixedPriceItemRequest")
    else:
        from app.services.listing_credits.recorder import spend_gate

        await spend_gate(1, purpose="add_fixed_price_item")

    # AddFixedPriceItem is NOT idempotent: a timeout on a request eBay actually
    # processed leaves a live listing behind, so retrying creates a duplicate —
    # burning a second credit we'd never see, and returning only the last ItemID.
    # Verify has no side effects, so it keeps the retries.
    attempts = 3 if verify_only else 1
    retry_on: tuple[type[BaseException], ...] = (Exception,) if verify_only else ()

    async with httpx.AsyncClient() as client:
        try:
            resp = await trading_post(
                client, token, call_name, xml_body, timeout=30.0, attempts=attempts, retry_exceptions=retry_on
            )
        except Exception as e:
            return {"status": "error", "error": str(e)}

    if resp.status_code != 200:
        return {"status": "error", "error": f"HTTP {resp.status_code}: {resp.text[:300]}"}

    ok, err = parse_ack(resp.text)
    try:
        root = ElementTree.fromstring(resp.text)
    except ElementTree.ParseError as e:
        return {"status": "error", "error": str(e)}

    fees_el = root.find(f".//{{{EBAY_XML_NS}}}Fees")
    fees = {}
    if fees_el is not None:
        for fee in fees_el.findall(f"{{{EBAY_XML_NS}}}Fee"):
            fee_name = xml_text(fee, "Name")
            fee_val = xml_text(fee, "Fee")
            if fee_name and fee_val:
                fees[fee_name] = fee_val

    if not ok:
        return {"status": "error", "error": err, "fees": fees, "raw": resp.text[:500]}

    item_id_el = root.find(f".//{{{EBAY_XML_NS}}}ItemID")
    item_id = item_id_el.text if item_id_el is not None else None

    result = {"status": "verified" if verify_only else "created", "fees": fees}
    if item_id:
        result["item_id"] = item_id
        if not verify_only:
            from app.services.listing_credits.recorder import record_create

            await record_create(item_id, source="add_fixed_price_item")
    return result
