"""
eBay Inventory API primitives: single-listing building blocks.

Provides SKU generation, inventory item creation, offer building,
publishing, image resolution, and single-card publish flow.
Used by ebay_inventory.py for bulk orchestration.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import httpx

from app.config import DATA_DIR
from app.models.card import EbayExportSettings, EbayListingItem
from app.services import listing_images
from app.services.ebay_auth import get_user_token
from app.services.ebay_constants import (
    EBAY_CATEGORY_CCG_SINGLES,
    MARKETPLACE_ID,
    UNGRADED_CARD_CONDITION_MAP,
)
from app.services.ebay_constants import (
    base_url as _base_url,
)
from app.services.ebay_constants import (
    headers as _headers,
)
from app.services.ebay_export import build_aspects, generate_description
from app.services.ebay_images import upload_image
from app.services.ebay_listing_dedup import (
    build_existing_titles_from_cache,
    fetch_existing_titles_parallel,
    generate_varied_title,
)
from app.services.retry import request_with_retries

logger = logging.getLogger(__name__)


def _generate_sku(item: EbayListingItem) -> str:
    if item.custom_label:
        return item.custom_label
    card = item.card
    ts = int(time.time())
    if card.game == "mtg":
        # MTG card ids embed set + collector + lang (e.g. mtg-blb-280-en); encode
        # the whole id so parse_card_id_from_sku round-trips it exactly.
        return f"MTG-{card.id}-{item.condition}-{ts}"
    return f"PKMN-{card.set_id}-{card.number}-{item.condition}-{ts}"


def _build_inventory_item_payload(sku: str, item: EbayListingItem, title: str) -> dict:
    """Build the createOrReplaceInventoryItem request body for a listing item."""
    card = item.card
    # item.language is stamped by bulk_publish; falling back to the DB row keeps
    # single-item callers working. Aspect and description must agree with the title.
    lang = item.language or card.language
    aspects = build_aspects(card, item.finish, sku, language=lang)
    description = generate_description(card, item.finish, lang)

    card_condition_value = UNGRADED_CARD_CONDITION_MAP.get(item.condition, "400010")
    condition_descriptors = [
        {"name": "40001", "values": [card_condition_value]},
    ]

    return {
        "availability": {"shipToLocationAvailability": {"quantity": item.quantity}},
        "condition": "USED_VERY_GOOD",
        "conditionDescriptors": condition_descriptors,
        # Trading-card listings default to a one-ounce letter so eBay Labels
        # opens eligible orders with Standard Envelope at the expected weight.
        # The fulfillment policy still supplies Ground Advantage as a fallback
        # for cards/orders that do not qualify for eSE.
        "packageWeightAndSize": {
            "packageType": "LETTER",
            "weight": {"value": 1, "unit": "OUNCE"},
        },
        "product": {
            "title": title,
            "description": description,
            "aspects": aspects,
            "imageUrls": item.image_urls[:12] if item.image_urls else [],
        },
    }


def _resolve_listing_title(
    item: EbayListingItem,
    export_settings: EbayExportSettings,
    existing_titles: dict[str, list[str]] | None = None,
    language: str = "",
) -> str:
    if item.custom_title:
        return item.custom_title
    return generate_varied_title(
        item.card,
        item.finish,
        export_settings.title_template,
        item.condition,
        existing_titles,
        # The per-card override wins; the batch language is only the fallback.
        language=item.language or language,
    )


async def _put_inventory_item(
    client: httpx.AsyncClient,
    token: str,
    sku: str,
    payload: dict,
) -> None:
    """PUT a single inventory item payload to eBay (with retries)."""
    resp = await request_with_retries(
        lambda: client.put(
            f"{_base_url()}/sell/inventory/v1/inventory_item/{quote(sku, safe='')}",
            headers=_headers(token),
            json=payload,
            timeout=15.0,
        ),
        retry_exceptions=(),
        label=f"Inventory item creation {sku}",
    )
    if resp.status_code not in (200, 201, 204):
        raise RuntimeError(f"Inventory item creation failed: {resp.status_code} {resp.text}")


async def _create_inventory_item(
    client: httpx.AsyncClient,
    token: str,
    sku: str,
    item: EbayListingItem,
    export_settings: EbayExportSettings,
    existing_titles: dict[str, list[str]] | None = None,
    language: str = "",
) -> str:
    """Create an inventory item on eBay. Returns the final title used.

    ``language`` "" means "not specified" — the title then falls back to the
    card's own language, so a Japanese card still gets its [JPN] tag.
    """
    title = _resolve_listing_title(item, export_settings, existing_titles, language=language)
    payload = _build_inventory_item_payload(sku, item, title)
    await _put_inventory_item(client, token, sku, payload)
    return title


def compute_offer_price(
    item: EbayListingItem,
    export_settings: EbayExportSettings,
) -> float:
    """Resolve the price sent to eBay for an offer.

    Source of truth shared by the offer payload and cache injection so the
    listed price and cached price can never drift.
    """
    price = item.price
    if price is None and item.card.tcgplayer_price_market:
        price = item.card.tcgplayer_price_market + export_settings.pricing_adjustment
    if price is None:
        price = export_settings.floor_price
    return price


def _build_offer_payload(
    sku: str,
    item: EbayListingItem,
    export_settings: EbayExportSettings,
) -> dict:
    price = compute_offer_price(item, export_settings)

    payload: dict = {
        "sku": sku,
        "marketplaceId": MARKETPLACE_ID,
        "format": "FIXED_PRICE",
        "categoryId": EBAY_CATEGORY_CCG_SINGLES,
        "pricingSummary": {"price": {"value": f"{price:.2f}", "currency": "USD"}},
        "listingDuration": "GTC",
        "quantityLimitPerBuyer": 0,
    }

    if export_settings.fulfillment_policy_id:
        payload["listingPolicies"] = {
            "fulfillmentPolicyId": export_settings.fulfillment_policy_id,
            "paymentPolicyId": export_settings.payment_policy_id,
            "returnPolicyId": export_settings.return_policy_id,
        }

    if export_settings.merchant_location_key:
        payload["merchantLocationKey"] = export_settings.merchant_location_key

    if item.scheduled_upload_time:
        scheduled_dt = datetime.fromisoformat(item.scheduled_upload_time.replace("Z", "+00:00"))
        min_start = datetime.now(UTC) + timedelta(minutes=2)
        if scheduled_dt < min_start:
            scheduled_dt = min_start
        scheduled = scheduled_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        payload["listingStartDate"] = scheduled

    return payload


async def _create_offer(
    client: httpx.AsyncClient,
    token: str,
    sku: str,
    item: EbayListingItem,
    export_settings: EbayExportSettings,
) -> str:
    payload = _build_offer_payload(sku, item, export_settings)

    def _retryable_offer_error(resp: httpx.Response) -> bool:
        # 25604 ("Product not found") is permanent — retrying can't fix it.
        if resp.status_code < 500:
            return False
        try:
            err_ids = [e.get("errorId") for e in resp.json().get("errors", [])]
        except Exception:
            err_ids = []
        return 25604 not in err_ids

    resp = await request_with_retries(
        lambda: client.post(
            f"{_base_url()}/sell/inventory/v1/offer",
            headers=_headers(token),
            json=payload,
            timeout=15.0,
        ),
        retry_response=_retryable_offer_error,
        retry_exceptions=(),
        label="Offer creation",
    )

    if resp.status_code not in (200, 201):
        data = resp.json()
        errors = data.get("errors", [])
        existing_offer_id = next(
            (p["value"] for e in errors for p in e.get("parameters", []) if p.get("name") == "offerId"),
            None,
        )
        if existing_offer_id:
            update_resp = await client.put(
                f"{_base_url()}/sell/inventory/v1/offer/{existing_offer_id}",
                headers=_headers(token),
                json=payload,
                timeout=15.0,
            )
            if update_resp.status_code not in (200, 204):
                raise RuntimeError(f"Offer update failed: {update_resp.status_code} {update_resp.text}")
            return existing_offer_id
        raise RuntimeError(f"Offer creation failed: {resp.status_code} {resp.text}")

    data = resp.json()
    offer_id = data.get("offerId")
    if not offer_id:
        raise RuntimeError("No offerId returned from eBay")
    return offer_id


async def _publish_offer(
    client: httpx.AsyncClient,
    token: str,
    offer_id: str,
    *,
    sku: str | None = None,
    credit_source: str = "publish_offer",
    credit_preflighted: bool = False,
) -> str | None:
    """Publish an offer, turning it into a live listing.

    This spends one of the store's monthly listing credits, so a successful
    publish is recorded in the credit ledger keyed on the listing id eBay minted
    (see ``services.listing_credits.recorder``). Creating an offer is free; only
    publishing costs.
    """
    if not credit_preflighted:
        from app.services.listing_credits.recorder import spend_gate

        await spend_gate(1, purpose=credit_source)

    resp = await request_with_retries(
        lambda: client.post(
            f"{_base_url()}/sell/inventory/v1/offer/{offer_id}/publish",
            headers=_headers(token),
            timeout=15.0,
        ),
        retry_exceptions=(),
        label=f"Offer publish {offer_id}",
    )

    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Offer publish failed: {resp.status_code} {resp.text}")

    data = resp.json()
    listing_id = data.get("listingId")
    if listing_id:
        from app.services.listing_credits.recorder import record_publish

        await record_publish(listing_id, source=credit_source, sku=sku)
    return listing_id


_UPLOADS_DIR = DATA_DIR / "uploads"

# Pictures shipped with the app rather than scanned by the user (the stock card
# back). DATA_DIR is gitignored, so these live inside the package instead.
_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

# Generic card backs, used when a listing should show catalog art rather than
# the seller's own photos. Every English Pokemon back is the identical print
# (see services/back_diff.py), so one clean scan stands in for all of them.
# A game we ship no back for simply gets no second picture.
_STOCK_BACKS = {"pokemon": "/assets/card_back_pokemon.jpg"}


def stock_back_ref(game: str | None) -> str | None:
    """The generic card-back picture for a game, or None if we ship none."""
    return _STOCK_BACKS.get((game or "pokemon").lower())


# eBay's picture service serves at most ~1600px on the longest side, so
# anything larger just wastes upload time. Small already-encoded JPEGs are
# passed through untouched to avoid a lossy re-encode.
MAX_IMAGE_DIM = 1600
_PASSTHROUGH_MAX_BYTES = 800_000
_JPEG_QUALITY = 85


def _load_image_bytes(data_uri: str) -> bytes:
    if data_uri.startswith("/uploads/"):
        file_path = _UPLOADS_DIR / data_uri[len("/uploads/") :]
        return file_path.read_bytes()
    if data_uri.startswith("/assets/"):
        return (_ASSETS_DIR / data_uri[len("/assets/") :]).read_bytes()
    if "," in data_uri:
        return base64.b64decode(data_uri.split(",", 1)[1])
    return base64.b64decode(data_uri)


def _resolve_image(data_uri: str) -> bytes:
    """Resolve an image reference to JPEG bytes suitable for eBay upload.

    Accepts data URIs, raw base64, or server-relative paths (e.g. /uploads/...).
    Converts non-JPEG formats to JPEG since eBay rejects WebP/PNG uploads,
    bakes in EXIF orientation, and downscales to MAX_IMAGE_DIM. CPU-bound —
    callers must run it off the event loop (asyncio.to_thread).
    """
    from PIL import Image, ImageOps

    raw = _load_image_bytes(data_uri)
    img = Image.open(io.BytesIO(raw))

    exif_orientation = img.getexif().get(0x0112, 1)
    if (
        img.format == "JPEG"
        and img.mode == "RGB"
        and exif_orientation == 1
        and max(img.size) <= MAX_IMAGE_DIM
        and len(raw) <= _PASSTHROUGH_MAX_BYTES
    ):
        return raw

    if img.format == "JPEG":
        # Decode at reduced resolution when we're going to downscale anyway.
        img.draft("RGB", (MAX_IMAGE_DIM, MAX_IMAGE_DIM))
    img = ImageOps.exif_transpose(img)
    if max(img.size) > MAX_IMAGE_DIM:
        img.thumbnail((MAX_IMAGE_DIM, MAX_IMAGE_DIM), Image.Resampling.LANCZOS)
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=_JPEG_QUALITY)
    return buf.getvalue()


def _is_hosted_url(url: str) -> bool:
    return url.startswith(("http://", "https://"))


async def upload_item_images(
    item: EbayListingItem,
    client: httpx.AsyncClient | None = None,
    token: str | None = None,
) -> EbayListingItem:
    """Return a copy of ``item`` whose images are all eBay-hosted URLs.

    The picture order the caller declared is the order eBay gets: the front and
    back base64 scans lead, then ``image_urls`` as given. That matters because
    eBay shows the first picture as the listing's gallery image, and callers mix
    references that need uploading with ones that are already hosted (catalog art
    before a stock card back, real scans before catalog art).

    Local entries — base64 scans, data URIs, server-relative ``/uploads/`` or
    ``/assets/`` paths — run as concurrent resolve→upload pipelines with the
    CPU-bound decode/resize pushed to worker threads, since eBay rejects
    non-absolute image URLs. Already-hosted http(s) URLs pass through untouched.

    Pictures eBay would reject as under-resolution (error 25002, 500px on the
    longest side) are dropped here rather than at publish time; an item left
    with no usable picture raises with the dimensions it found.
    """

    async def _resolve_and_upload(data_uri: str, filename: str) -> str:
        image_bytes = await asyncio.to_thread(_resolve_image, data_uri)
        return await upload_image(image_bytes, filename, client=client, token=token)

    refs: list[tuple[str, str]] = []
    if item.front_image_b64:
        refs.append(("front", item.front_image_b64))
    if item.back_image_b64:
        refs.append(("back", item.back_image_b64))
    refs.extend((f"image {i + 1}", url) for i, url in enumerate(item.image_urls))

    dropped: list[str] = []
    # Measuring a local picture decodes it, so keep that off the event loop;
    # hosted URLs carry their dimensions in the URL and cost nothing to read.
    local_refs = [ref for _, ref in refs if not _is_hosted_url(ref)]
    local_sizes = await asyncio.to_thread(lambda: {ref: listing_images.image_dims(ref) for ref in local_refs})

    def _keep(reference: str) -> bool:
        """Filter out provably-undersized pictures, recording them for the error."""
        dims = local_sizes.get(reference) if not _is_hosted_url(reference) else listing_images.hosted_dims(reference)
        if dims is None or max(dims) >= listing_images.MIN_LONGEST_SIDE:
            return True
        dropped.append(f"{dims[0]}x{dims[1]}")
        return False

    kept = [(label, ref) for label, ref in refs if _keep(ref)]
    uploads = [(slot, label, ref) for slot, (label, ref) in enumerate(kept) if not _is_hosted_url(ref)]

    if not uploads:
        if not kept:
            if not dropped:  # nothing was offered at all — leave the item alone
                return item
            raise RuntimeError(
                f"No usable picture for {item.card.name}: eBay requires "
                f"{listing_images.MIN_LONGEST_SIDE}px on the longest side, found {', '.join(dropped)}. "
                "Rescan the card."
            )
        if dropped:
            logger.warning("Dropped %d undersized picture(s) for %s: %s", len(dropped), item.card.name, dropped)
        return item.model_copy(update={"image_urls": [ref for _, ref in kept]})

    results = await asyncio.gather(
        *(_resolve_and_upload(ref, f"{label.replace(' ', '_')}.jpg") for _, label, ref in uploads),
        return_exceptions=True,
    )

    # Hosted references need no upload, so they seed their own slot; uploads fill
    # theirs in as they resolve. A slot left None was a back scan that failed.
    resolved: list[str | None] = [ref if _is_hosted_url(ref) else None for _, ref in kept]
    for (slot, label, _), result in zip(uploads, results, strict=False):
        if isinstance(result, BaseException):
            if label == "back":
                logger.warning("Back image upload failed for %s: %s", item.card.name, result)
                continue
            raise RuntimeError(f"{label.capitalize()} image upload failed: {result}") from result
        resolved[slot] = result

    urls = [url for url in resolved if url]
    if not urls:
        raise RuntimeError(f"No usable picture for {item.card.name} — every upload failed or was too small.")
    if dropped:
        logger.warning("Dropped %d undersized picture(s) for %s: %s", len(dropped), item.card.name, dropped)
    return item.model_copy(update={"image_urls": urls})


async def publish_card(
    item: EbayListingItem,
    export_settings: EbayExportSettings,
    client: httpx.AsyncClient | None = None,
) -> dict:
    """Publish a single card to eBay using stored OAuth tokens.

    Returns a dict with sku, offer_id, listing_id, and status.
    """
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    item = await upload_item_images(item, client=client, token=token)

    sku = _generate_sku(item)

    async def _do_publish(c: httpx.AsyncClient) -> dict:
        existing_titles = await asyncio.to_thread(build_existing_titles_from_cache)
        if existing_titles is None:
            existing_titles = await fetch_existing_titles_parallel(c, token)
        await _create_inventory_item(c, token, sku, item, export_settings, existing_titles)
        offer_id = await _create_offer(c, token, sku, item, export_settings)
        listing_id = await _publish_offer(c, token, offer_id, sku=sku, credit_source="publish_card")
        return {
            "sku": sku,
            "offer_id": offer_id,
            "listing_id": listing_id,
            "status": "published",
        }

    if client:
        return await _do_publish(client)

    async with httpx.AsyncClient() as c:
        return await _do_publish(c)
