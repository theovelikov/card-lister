"""GetSellerList fetch: XML building/parsing and the fetch-and-cache loop."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta

import httpx

from app.config import settings
from app.services import sync_progress
from app.services.ebay_auth import get_user_token
from app.services.ebay_constants import base_url as inv_base_url
from app.services.ebay_constants import headers as inv_headers
from app.services.ebay_inventory_cache.active_set import load_active_ids, refresh_active_ids
from app.services.ebay_inventory_cache.enrich import (
    _MAX_CONDITION_FETCHES_PER_SYNC,
    _enrich_from_card_db,
    _load_aspects_cache,
    _load_condition_cache,
    _normalize_card_number,
    _save_aspects_cache,
    _save_condition_cache,
)
from app.services.ebay_inventory_cache.store import (
    _cache_file,
    load_cache,
    reconcile_snapshot,
    save_cache,
)
from app.services.ebay_trading_xml import (
    COMPAT_LEVEL,
    EBAY_XML_NS,
    trading_url,
    xml_text,
)

logger = logging.getLogger(__name__)

ENTRIES_PER_PAGE = 200


def _is_active_entry(entry: dict) -> bool:
    """Whether a parsed listing is currently live on eBay.

    GetSellerList's EndTime window (now → +120d) can still return listings eBay
    has marked Ended/Completed (e.g. a GTC listing pulled early whose scheduled
    end is in the future). Those must never enter the cache, or every audit tool
    that reads it surfaces dead listings. A missing/empty status is treated as
    active so a parse gap never drops a genuinely live listing.
    """
    return (entry.get("listing_status") or "Active") == "Active"


def has_available_stock(entry: dict, available_counts: dict[str, int] | None = None) -> bool:
    """Whether a listing still has a copy left to sell.

    ``_is_active_entry`` only checks the eBay ``listing_status``; a listing whose
    only copy already sold/shipped can still report "Active" (GTC window /
    reporting lag), so every presentation surface that filters on status alone
    keeps surfacing sold-out cards. This adds the missing stock gate, mirroring
    the dual-guard ``ebay_listing_refresher.get_stale_listings`` already uses:

    1. Cache ``quantity`` == available (total − sold); ``<= 0`` means sold out.
    2. The local inventory DB's per-copy status via ``available_counts`` — fresher
       than the cache (updated on order import), so a freshly-shipped copy is
       caught even while a stale cache still shows ``quantity_sold == 0``. A
       *missing* item_id means the listing isn't tracked locally (e.g. created
       outside this app), so we fall back to the cache quantity rather than drop it.

    Hide if *either* signal says sold out (conservative — matches the refresher).
    A *missing* ``quantity`` is treated as unknown (kept), mirroring
    ``_is_active_entry``'s missing-status rule, so a parse/format gap never drops a
    genuinely live listing — only an explicit ``quantity <= 0`` counts as sold out.
    """
    qty = entry.get("quantity")
    if qty is not None and qty <= 0:
        return False
    iid = entry.get("item_id")
    return not (available_counts is not None and iid in available_counts and available_counts[iid] == 0)


def sellable_items(cached: dict) -> list[dict]:
    """Active **and** in-stock items from a loaded cache dict.

    The one-liner each user-facing listing surface swaps in for the old
    ``[it for it in cached.get("items", []) if _is_active_entry(it)]`` so sold/
    shipped/sold-out listings stop appearing app-wide.
    """
    # Local import: the cache package must not import app.db at module load
    # (would create an import cycle); this matches ebay_listing_refresher.
    from app.db.inventory_db import available_counts_by_listing

    counts = available_counts_by_listing()
    return [it for it in cached.get("items", []) if _is_active_entry(it) and has_available_stock(it, counts)]


# ---------------------------------------------------------------------------
# GetSellerList XML + parsing
# ---------------------------------------------------------------------------


def _get_seller_list_headers(token: str) -> dict[str, str]:
    return {
        "X-EBAY-API-SITEID": "0",
        "X-EBAY-API-COMPATIBILITY-LEVEL": COMPAT_LEVEL,
        "X-EBAY-API-CALL-NAME": "GetSellerList",
        "X-EBAY-API-IAF-TOKEN": token,
        "Content-Type": "text/xml; charset=utf-8",
    }


def _build_get_seller_list_xml(page: int, end_from: str, end_to: str) -> str:
    """Build XML request for GetSellerList with EndTime range."""
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<GetSellerListRequest xmlns="{EBAY_XML_NS}">'
        f"<EndTimeFrom>{end_from}</EndTimeFrom>"
        f"<EndTimeTo>{end_to}</EndTimeTo>"
        "<IncludeWatchCount>false</IncludeWatchCount>"
        "<DetailLevel>ReturnAll</DetailLevel>"
        "<Pagination>"
        f"<EntriesPerPage>{ENTRIES_PER_PAGE}</EntriesPerPage>"
        f"<PageNumber>{page}</PageNumber>"
        "</Pagination>"
        "<OutputSelector>ItemID</OutputSelector>"
        "<OutputSelector>Title</OutputSelector>"
        "<OutputSelector>SKU</OutputSelector>"
        "<OutputSelector>Quantity</OutputSelector>"
        "<OutputSelector>QuantitySold</OutputSelector>"
        "<OutputSelector>SellingStatus</OutputSelector>"
        "<OutputSelector>ListingType</OutputSelector>"
        "<OutputSelector>PaginationResult</OutputSelector>"
        "<OutputSelector>PictureDetails</OutputSelector>"
        "<OutputSelector>StartPrice</OutputSelector>"
        "<OutputSelector>ItemSpecifics</OutputSelector>"
        "<OutputSelector>PrimaryCategory</OutputSelector>"
        "<OutputSelector>Variations</OutputSelector>"
        "<OutputSelector>ListingDetails</OutputSelector>"
        "<OutputSelector>ConditionID</OutputSelector>"
        "<OutputSelector>Location</OutputSelector>"
        "<OutputSelector>PostalCode</OutputSelector>"
        "<OutputSelector>SellerProfiles</OutputSelector>"
        "</GetSellerListRequest>"
    )


def _listing_setup(item_el) -> dict:
    NS = EBAY_XML_NS
    setup: dict = {}
    location = xml_text(item_el, "Location").strip()
    postal_code = xml_text(item_el, "PostalCode").strip()
    if location:
        setup["location"] = location
    if postal_code:
        setup["postal_code"] = postal_code
    profiles_el = item_el.find(f"{{{NS}}}SellerProfiles")
    if profiles_el is not None:
        profiles = {}
        for key, container, tag in (
            ("fulfillment_id", "SellerShippingProfile", "ShippingProfileID"),
            ("payment_id", "SellerPaymentProfile", "PaymentProfileID"),
            ("return_id", "SellerReturnProfile", "ReturnProfileID"),
        ):
            el = profiles_el.find(f"{{{NS}}}{container}/{{{NS}}}{tag}")
            if el is not None and el.text:
                profiles[key] = el.text.strip()
        if profiles:
            setup["seller_profiles"] = profiles
    return setup


def _parse_seller_list_item(item_el) -> list[dict]:
    """Parse an <Item> element from GetSellerList response.

    Returns a list — one entry for non-variation listings, multiple for
    multi-variation listings (one per variation with per-variant price/qty).
    """
    NS = EBAY_XML_NS

    title = xml_text(item_el, "Title")
    item_id = xml_text(item_el, "ItemID")
    sku = xml_text(item_el, "SKU")
    condition_id = int(xml_text(item_el, "ConditionID") or "0") or None

    pic_els = item_el.findall(f"{{{NS}}}PictureDetails/{{{NS}}}PictureURL")
    image_urls = [el.text for el in pic_els if el.text]
    image_url = image_urls[0] if image_urls else ""

    aspects: dict[str, str] = {}
    specifics_el = item_el.find(f"{{{NS}}}ItemSpecifics")
    if specifics_el is not None:
        for nv in specifics_el.findall(f"{{{NS}}}NameValueList"):
            name = xml_text(nv, "Name")
            value = xml_text(nv, "Value")
            if name and value:
                aspects[name] = value

    cat_el = item_el.find(f"{{{NS}}}PrimaryCategory/{{{NS}}}CategoryID")
    category_id = (cat_el.text or "") if cat_el is not None else ""

    # StartTime is the original listing date; EndTime is the *next* scheduled end, which for
    # a GTC listing is its next 30-day auto-renewal — i.e. the moment it spends another
    # listing credit. Both come free with the ListingDetails selector we already request.
    listing_details = item_el.find(f"{{{NS}}}ListingDetails")
    start_time = ""
    end_time = ""
    if listing_details is not None:
        st_el = listing_details.find(f"{{{NS}}}StartTime")
        start_time = (st_el.text or "") if st_el is not None else ""
        et_el = listing_details.find(f"{{{NS}}}EndTime")
        end_time = (et_el.text or "") if et_el is not None else ""

    # ListingStatus lives on the parent Item's SellingStatus (not per-variation),
    # so resolve it once and apply to every entry parsed from this Item.
    item_selling_el = item_el.find(f"{{{NS}}}SellingStatus")
    item_ls_el = item_selling_el.find(f"{{{NS}}}ListingStatus") if item_selling_el is not None else None
    item_listing_status = (item_ls_el.text or "") if item_ls_el is not None else ""
    setup = _listing_setup(item_el)

    # Check for multi-variation listing
    variations_el = item_el.find(f"{{{NS}}}Variations")
    if variations_el is not None:
        entries: list[dict] = []
        for var_el in variations_el.findall(f"{{{NS}}}Variation"):
            var_sku = xml_text(var_el, "SKU") or sku
            var_qty = int(xml_text(var_el, "Quantity") or "0")
            var_selling = var_el.find(f"{{{NS}}}SellingStatus")
            var_sold_el = var_selling.find(f"{{{NS}}}QuantitySold") if var_selling is not None else None
            var_sold = int(var_sold_el.text) if var_sold_el is not None and var_sold_el.text else 0

            var_price_el = var_el.find(f"{{{NS}}}StartPrice")
            if var_price_el is None:
                var_price_el = var_el.find(f"{{{NS}}}SellingStatus/{{{NS}}}CurrentPrice")
            var_price = float(var_price_el.text) if var_price_el is not None and var_price_el.text else 0.0

            # Extract variation-specific properties (e.g. Finish, Condition)
            var_specs: dict[str, str] = {}
            var_specs_el = var_el.find(f"{{{NS}}}VariationSpecifics")
            if var_specs_el is not None:
                for nv in var_specs_el.findall(f"{{{NS}}}NameValueList"):
                    name = xml_text(nv, "Name")
                    value = xml_text(nv, "Value")
                    if name and value:
                        var_specs[name] = value

            finish = var_specs.get("Finish", var_specs.get("Card Finish", ""))

            entry = {
                "item_id": item_id,
                "sku": var_sku,
                "title": title,
                "price": var_price,
                "quantity": var_qty - var_sold,
                "quantity_sold": var_sold,
                "image_url": image_url,
                "image_urls": image_urls,
                "aspects": {**aspects, **var_specs},
                "category_id": category_id,
                "condition_id": condition_id,
                "finish": finish,
                "variation": True,
                "listing_status": item_listing_status,
                "start_time": start_time,
                "end_time": end_time,
                **setup,
            }
            entries.append(entry)
        if entries:
            return entries

    # Non-variation listing — single entry
    quantity = int(xml_text(item_el, "Quantity") or "0")
    selling_el = item_el.find(f"{{{NS}}}SellingStatus")
    qty_sold_el = selling_el.find(f"{{{NS}}}QuantitySold") if selling_el is not None else None
    quantity_sold = int(qty_sold_el.text) if qty_sold_el is not None and qty_sold_el.text else 0

    price_el = item_el.find(f"{{{NS}}}SellingStatus/{{{NS}}}CurrentPrice")
    price = float(price_el.text) if price_el is not None and price_el.text else 0.0

    entry = {
        "item_id": item_id,
        "sku": sku,
        "title": title,
        "price": price,
        "quantity": quantity - quantity_sold,
        "quantity_sold": quantity_sold,
        "image_url": image_url,
        "image_urls": image_urls,
        "aspects": aspects,
        "category_id": category_id,
        "condition_id": condition_id,
        "listing_status": item_listing_status,
        "start_time": start_time,
        "end_time": end_time,
        **setup,
    }
    return [entry]


def _parse_page_items(page_items, seen_item_ids: set[str]) -> list[dict]:
    """Parse a page of <Item> elements, skipping ItemIDs already seen.

    GetSellerList can return the same <Item> on two adjacent pages when its
    EndTime straddles a page boundary (or the listing is revised mid-sync).
    Dedup the whole Item by ItemID so phantom rows never enter the cache — all
    variations of a genuine multi-variation listing are still parsed exactly
    once (on the Item's first appearance). ``seen_item_ids`` is mutated so it
    carries dedup state across pages.
    """
    parsed: list[dict] = []
    for item_el in page_items:
        iid = xml_text(item_el, "ItemID")
        if iid and iid in seen_item_ids:
            continue
        if iid:
            seen_item_ids.add(iid)
        parsed.extend(_parse_seller_list_item(item_el))
    return parsed


# ---------------------------------------------------------------------------
# Inventory API aspects enrichment
# ---------------------------------------------------------------------------


async def _fetch_inventory_api_aspects(token: str) -> dict[str, dict[str, str]]:
    """Fetch all inventory items from the Inventory API and extract aspects.

    Returns {sku: {aspect_name: first_value, ...}}.
    """
    sku_aspects: dict[str, dict[str, str]] = {}
    offset = 0
    limit = 100
    total = None

    async with httpx.AsyncClient() as client:
        while True:
            try:
                resp = await client.get(
                    f"{inv_base_url()}/sell/inventory/v1/inventory_item?limit={limit}&offset={offset}",
                    headers=inv_headers(token),
                    timeout=30.0,
                )
            except Exception as e:
                logger.warning("Inventory API fetch failed at offset %d: %s", offset, e)
                break

            if resp.status_code != 200:
                logger.warning("Inventory API returned %d at offset %d", resp.status_code, offset)
                break

            data = resp.json()
            if total is None:
                total = data.get("total", 0)
                logger.info("Fetching aspects for %d inventory items from Inventory API", total)

            for inv_item in data.get("inventoryItems", []):
                sku = inv_item.get("sku", "")
                if not sku:
                    continue

                product = inv_item.get("product") or {}
                aspects = product.get("aspects") or {}
                if aspects:
                    flat: dict[str, str] = {}
                    for name, values in aspects.items():
                        if values:
                            flat[name] = values[0]
                    if flat:
                        sku_aspects[sku] = flat

            offset += limit
            if total is not None and offset >= total:
                break

    logger.info("Fetched aspects for %d SKUs from Inventory API", len(sku_aspects))
    return sku_aspects


async def _fetch_offer_listing_ids(token: str, skus: list[str]) -> dict[str, str]:
    """Fetch listing IDs for SKUs via the offers endpoint.

    Returns ``{listing_id: sku}`` for SKUs that have published offers.
    """
    from urllib.parse import quote

    listing_to_sku: dict[str, str] = {}
    async with httpx.AsyncClient() as client:
        for sku in skus:
            try:
                resp = await client.get(
                    f"{inv_base_url()}/sell/inventory/v1/offer?sku={quote(sku, safe='')}",
                    headers=inv_headers(token),
                    timeout=10.0,
                )
                if resp.status_code == 200:
                    for offer in resp.json().get("offers", []):
                        lid = offer.get("listing", {}).get("listingId")
                        if lid:
                            listing_to_sku[lid] = sku
            except Exception as e:
                logger.warning("Offer fetch for SKU %s failed: %s", sku, e)
    return listing_to_sku


# ---------------------------------------------------------------------------
# Browse API condition descriptor enrichment
# ---------------------------------------------------------------------------


async def _fetch_condition_descriptors(token: str, item_ids: list[str]) -> dict[str, str]:
    """Fetch condition descriptors via Trading API GetItem for a list of item IDs.

    Returns {item_id: condition_code} e.g. {"206000000103": "NM"}.
    """
    import asyncio
    from xml.etree import ElementTree

    from app.services.ebay_constants import CONDITION_DESCRIPTOR_TO_CODE

    results: dict[str, str] = {}
    headers = _get_seller_list_headers(token)
    headers["X-EBAY-API-CALL-NAME"] = "GetItem"
    NS = EBAY_XML_NS
    sem = asyncio.Semaphore(10)

    async def fetch_one(client: httpx.AsyncClient, item_id: str) -> None:
        async with sem:
            xml_body = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<GetItemRequest xmlns="urn:ebay:apis:eBLBaseComponents">'
                f"<ItemID>{item_id}</ItemID>"
                "<OutputSelector>ConditionDescriptors</OutputSelector>"
                "</GetItemRequest>"
            )
            try:
                resp = await client.post(trading_url(), headers=headers, content=xml_body, timeout=15.0)
                root = ElementTree.fromstring(resp.text)
                if root.findtext(f"{{{NS}}}Ack") not in ("Success", "Warning"):
                    return
                item = root.find(f"{{{NS}}}Item")
                if item is None:
                    return
                for desc_el in item.findall(f".//{{{NS}}}ConditionDescriptor"):
                    if desc_el.findtext(f"{{{NS}}}Name") == "40001":
                        val = desc_el.findtext(f"{{{NS}}}Value")
                        code = CONDITION_DESCRIPTOR_TO_CODE.get(val or "", "")
                        if code:
                            results[item_id] = code
                        return
            except Exception:
                pass

    async with httpx.AsyncClient() as client:
        for i in range(0, len(item_ids), 200):
            batch = item_ids[i : i + 200]
            await asyncio.gather(*(fetch_one(client, iid) for iid in batch))
            if i > 0 and i % 1000 == 0:
                logger.info("Condition fetch progress: %d/%d done, %d resolved", i, len(item_ids), len(results))

    return results


# ---------------------------------------------------------------------------
# Fetch + cache
# ---------------------------------------------------------------------------


# Bound on per-sync GetItem verifications of vanished listings. Normal syncs
# drop a handful (sold-out/ended); a mass-relist night can drop ~100+. Anything
# beyond the cap is dropped unverified (next sync gets another chance).
_MAX_DROP_VERIFICATIONS = 250


async def _carry_forward_dropped_active(old_cache: dict | None, items: list[dict]) -> list[dict]:
    """Return *items* plus any previously-cached listings the fetch dropped but
    eBay still reports Active (pagination drift). Genuinely ended listings fail
    the live check and stay dropped."""
    if not old_cache:
        return items
    from app.services.ebay_trading_read import get_items_batch

    new_ids = {it.get("item_id") for it in items}
    dropped = [it for it in old_cache.get("items", []) if it.get("item_id") and it["item_id"] not in new_ids]
    if not dropped:
        return items
    if len(dropped) > _MAX_DROP_VERIFICATIONS:
        # Verify the listings we still hold stock for first: those are the ones
        # whose loss strands inventory rows as false orphans and takes them out
        # of the quantity reconcile entirely. Truncating in fetch order used to
        # sacrifice them at random.
        from app.db.inventory_db import available_counts_by_listing

        try:
            avail = await asyncio.to_thread(available_counts_by_listing)
        except Exception:
            avail = {}
        dropped.sort(key=lambda it: -avail.get(it["item_id"], 0))
        logger.warning(
            "Fetch lost %d previously-cached listings; live-verifying only the first %d (locally-stocked first)",
            len(dropped),
            _MAX_DROP_VERIFICATIONS,
        )
        dropped = dropped[:_MAX_DROP_VERIFICATIONS]

    try:
        live = await get_items_batch([it["item_id"] for it in dropped])
    except Exception as e:  # verification is best-effort; never fail the sync
        logger.warning("Could not live-verify %d dropped listings: %s", len(dropped), e)
        return items

    carried = []
    for it in dropped:
        lv = live.get(it["item_id"]) or {}
        if lv.get("listing_status") != "Active":
            continue
        entry = {**it}
        if "quantity_available" in lv:
            entry["quantity"] = lv["quantity_available"]
        if "quantity_sold" in lv:
            entry["quantity_sold"] = lv["quantity_sold"]
        carried.append(entry)
    if carried:
        logger.warning(
            "Carried forward %d live listing(s) the seller-list fetch dropped (pagination drift): %s",
            len(carried),
            ", ".join(e["item_id"] for e in carried[:10]),
        )
        items = items + carried
    return items


# Bound on per-sync rescue verifications. Sized to cover a whole bad fetch (the
# worst observed shortfall was ~1135 of 9932) rather than to ration calls: a cap
# below the real shortfall guarantees a permanent residue of live listings that
# every audit reads as orphans. It stays as a runaway guard only.
_MAX_DB_RESCUE = 1500

# Share of the cap reserved for rotating through candidates the stock-first sort
# would otherwise skip forever. Truncating a stably-ordered list at a fixed cap
# meant ids past the cut were never verified once, on any run.
_ROTATING_RESCUE_SHARE = 0.2


# Bound on per-sync stale-quantity verifications. Disagreements are normally a
# few dozen; the cap keeps a mass local-DB divergence from turning the sync
# into thousands of GetItem calls.
_MAX_QTY_VERIFICATIONS = 300


async def _verify_disagreeing_quantities(items: list[dict]) -> list[dict]:
    """Replace stale GetSellerList quantities with live GetItem truth.

    GetSellerList's Quantity field goes stale — for weeks — on listings whose
    quantity was changed through the Inventory API (and sometimes the reverse):
    eBay's Trading and Sell data stores don't reliably propagate quantity edits
    to each other, while GetItem always reflects the live listing. Verified
    2026-07-28: 29 listings where GetSellerList reported one under the live
    (and locally-tracked) quantity, some for over a month.

    Left uncorrected, every full sync re-imports those stale numbers, the
    repair modal and nightly audit flag them as drift, the repair no-ops
    (live already matches local) and heals the cache — and the next sync
    resurrects the same phantom mismatches forever.

    Only listings whose fetched quantity disagrees with the local inventory DB
    are re-checked (those are the only ones the discrepancy scan can flag), so
    the cost is a handful of GetItem calls per sync. GetItem's answer wins in
    both directions: a phantom mismatch dies here, a real one stays visible.
    """
    from app.db.inventory_db import available_counts_by_listing
    from app.services.ebay_trading_read import get_items_batch

    try:
        local_counts = await asyncio.to_thread(available_counts_by_listing)
    except Exception as e:  # best-effort; never fail the sync
        logger.warning("Quantity verification skipped (local counts unavailable): %s", e)
        return items

    by_id: dict[str, list[dict]] = {}
    for it in items:
        iid = it.get("item_id", "")
        if iid:
            by_id.setdefault(iid, []).append(it)

    candidates = []
    for iid, entries in by_id.items():
        # Multi-variation listings sum per-variant quantities; GetItem only
        # reports the listing total, so they can't be corrected per-entry.
        if not iid.isdigit() or iid not in local_counts or any(e.get("variation") for e in entries):
            continue
        fetched = sum(e.get("quantity", 0) for e in entries)
        if fetched != local_counts[iid]:
            candidates.append(iid)

    if not candidates:
        return items
    if len(candidates) > _MAX_QTY_VERIFICATIONS:
        logger.warning(
            "%d listings disagree with local stock; live-verifying only the first %d",
            len(candidates),
            _MAX_QTY_VERIFICATIONS,
        )
        candidates = candidates[:_MAX_QTY_VERIFICATIONS]

    try:
        live = await get_items_batch(candidates)
    except Exception as e:  # best-effort; never fail the sync
        logger.warning("Could not live-verify %d disagreeing quantities: %s", len(candidates), e)
        return items

    corrected = 0
    for iid in candidates:
        lv = live.get(iid) or {}
        if lv.get("status") == "error" or "quantity_available" not in lv:
            continue
        entry = by_id[iid][0]
        if entry.get("quantity") != lv["quantity_available"] or entry.get("quantity_sold") != lv.get(
            "quantity_sold", entry.get("quantity_sold")
        ):
            entry["quantity"] = lv["quantity_available"]
            entry["quantity_sold"] = lv.get("quantity_sold", entry.get("quantity_sold", 0))
            corrected += 1
    if corrected:
        logger.info(
            "Corrected %d stale GetSellerList quantit(ies) from live GetItem (of %d checked)",
            corrected,
            len(candidates),
        )
    return items


def _build_rescued_entry(item_id: str, live: dict, identity: dict) -> dict:
    """Build a cache entry for a live listing the fetch dropped, from GetItem
    data plus local inventory identity — shaped like ``_parse_seller_list_item``
    output so every downstream surface treats it identically."""
    finishes = identity.get("finishes") or set()
    finish = next(iter(finishes)) if len(finishes) == 1 else ""
    aspects: dict[str, str] = {}
    if identity.get("card_name"):
        aspects["Card Name"] = identity["card_name"]
    if identity.get("set_name"):
        aspects["Set"] = identity["set_name"]
    if identity.get("card_number"):
        aspects["Card Number"] = identity["card_number"]
    conditions = identity.get("conditions") or set()
    pics = live.get("picture_urls") or []
    entry = {
        "item_id": item_id,
        "sku": live.get("sku", ""),
        "title": live.get("title", ""),
        "price": live.get("price"),
        "quantity": live.get("quantity_available", 0),
        "quantity_sold": live.get("quantity_sold", 0),
        "image_url": pics[0] if pics else "",
        "image_urls": pics,
        "aspects": aspects,
        "category_id": "",
        "condition_id": None,
        "finish": finish,
        "listing_status": "Active",
        "start_time": "",
        "end_time": "",
        "rescued_from_db": True,
    }
    if len(conditions) == 1:
        entry["resolved_condition"] = next(iter(conditions))
    return entry


def _prioritized_rescue_candidates(candidates: list[str], avail: dict[str, int]) -> list[str]:
    """Order rescue candidates by local stock, and bound them without stranding any.

    Listings we hold stock for come first: losing those is what strands inventory
    rows as false orphans. But the cap used to be applied to a stably-ordered
    list, so the same head was retried every run and everything past the cut was
    never verified once. A slice of the budget rotates through the tail so every
    candidate is reached within a few runs.
    """
    ordered = sorted(candidates, key=lambda iid: (-avail.get(iid, 0), iid))
    if len(ordered) <= _MAX_DB_RESCUE:
        return ordered

    rotating = int(_MAX_DB_RESCUE * _ROTATING_RESCUE_SHARE)
    head, tail = ordered[: _MAX_DB_RESCUE - rotating], ordered[_MAX_DB_RESCUE - rotating :]
    offset = int(time.time()) % len(tail)
    rotated = (tail + tail)[offset : offset + rotating]
    logger.warning(
        "Rescue candidates (%d) exceed the per-sync cap of %d; verifying the %d most-stocked "
        "plus a rotating window of %d (offset %d) so the tail is not stranded",
        len(ordered),
        _MAX_DB_RESCUE,
        len(head),
        len(rotated),
        offset,
    )
    return head + rotated


async def _rescue_missing_active_listings(items: list[dict], active_ids: set[str] | None) -> list[dict]:
    """Re-admit listings eBay reports as Active that this fetch never returned.

    A 50-page GetSellerList fetch consistently drops live GTC listings — a whole
    2026-08-12 run parsed 8797 of 9932. Without this those listings never enter
    the cache, so every audit (and the review "already listed" badge) misses them,
    their eBay quantity is never reconciled again, and the repair flow reads their
    inventory rows as orphans pointing at a dead listing.

    Candidates come from the ``GetMyeBaySelling``/``ActiveList`` oracle
    (:mod:`.active_set`) — the complete, window-free active set. When that oracle
    is unavailable this falls back to the old local-DB cross-check, which can only
    ever see listings with local ``available`` stock: 257 of the 1492 that were
    missing on 2026-08-12. The fallback is a floor, not an equivalent.

    Runs after ``_carry_forward_dropped_active`` and covers whatever that step
    didn't, previously-cached or not (anything it rescued is already in ``items``
    and filtered out here). Live-verifies every candidate and keeps only the ones
    eBay reports Active, so genuinely-ended rows are never resurrected.
    """
    from app.db.inventory_db import available_counts_by_listing, identity_by_listing
    from app.services.ebay_trading_read import get_items_batch

    have = {it.get("item_id") for it in items if it.get("item_id")}
    avail = available_counts_by_listing()
    if active_ids is None:
        # Only numeric eBay item IDs (skip placeholder rows like "LID-OF-0").
        candidates = [iid for iid, n in avail.items() if n > 0 and iid and iid.isdigit() and iid not in have]
        source = "local DB cross-check (active-listing oracle unavailable)"
    else:
        candidates = [iid for iid in active_ids if iid and iid not in have]
        source = "active-listing oracle"
    if not candidates:
        return items

    logger.warning("%d listing(s) missing from this fetch per %s", len(candidates), source)
    candidates = _prioritized_rescue_candidates(candidates, avail)

    try:
        live = await get_items_batch(candidates)
    except Exception as e:  # best-effort; never fail the sync on the rescue step
        logger.warning("Rescue live-verify failed for %d listings: %s", len(candidates), e)
        return items

    identity = identity_by_listing()
    rescued = [
        _build_rescued_entry(iid, live[iid], identity.get(iid, {}))
        for iid in candidates
        if (live.get(iid) or {}).get("listing_status") == "Active"
    ]
    if rescued:
        logger.warning(
            "Rescued %d live listing(s) the seller-list fetch dropped (%s): %s",
            len(rescued),
            source,
            ", ".join(e["item_id"] for e in rescued[:10]),
        )
        items = items + rescued
    return items


# Serializes full syncs. Four call sites can start one (the sync button, the
# metrics staleness check, repair, export) and each takes ~12 minutes, so two
# could overlap: they double the GetSellerList call rate against the same account
# — making throttled, item-less pages far likelier — and then the loser's
# complete snapshot is silently overwritten by the winner's degraded one.
_fetch_lock = asyncio.Lock()
#: Hard ceiling on one full sync (a healthy one takes ~12 min at 11.7k listings). A hung eBay socket inside the lock used to stall
#: every later sync behind it indefinitely — and with them the credit guard, which
#: refuses to end listings on a stale snapshot.
FULL_SYNC_TIMEOUT_SECONDS = 45 * 60
#: The active-listing oracle is advisory (the sync falls back to the saved set), so
#: it gets a shorter leash than the sync as a whole (healthy: ~5 min).
ACTIVE_SET_TIMEOUT_SECONDS = 15 * 60


async def fetch_and_cache_inventory() -> dict:
    """Fetch ALL active listings via Trading API and write to cache file.

    Brackets the work with sync-progress begin/finish so the UI can poll live
    status; the fetch logic lives in ``_fetch_and_cache_inventory``.
    """
    if _fetch_lock.locked():
        logger.info("A full sync is already running; waiting for it rather than starting a second")
    async with _fetch_lock:
        sync_progress.begin("Fetching seller list…")
        try:
            return await asyncio.wait_for(_fetch_and_cache_inventory(), FULL_SYNC_TIMEOUT_SECONDS)
        except TimeoutError as e:
            raise RuntimeError(f"Full eBay sync timed out after {FULL_SYNC_TIMEOUT_SECONDS // 60} min") from e
        finally:
            sync_progress.finish()


async def _fetch_and_cache_inventory() -> dict:
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    now_utc = datetime.now(UTC)
    end_from = now_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    end_to = (now_utc + timedelta(days=120)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    items: list[dict] = []
    seen_item_ids: set[str] = set()
    empty_pages: list[int] = []
    page = 1
    total_pages = 1
    total_entries = 0
    start_clock = time.time()

    async with httpx.AsyncClient() as client:
        while page <= total_pages:
            logger.info("Fetching seller list page %d/%d", page, total_pages)
            page_label = (
                f"Fetching seller list page {page}/{total_pages}" if total_pages > 1 else "Fetching seller list…"
            )
            sync_progress.set_progress("seller_list", page_label, page, total_pages)
            xml_body = _build_get_seller_list_xml(page, end_from, end_to)

            resp = await client.post(
                trading_url(),
                headers=_get_seller_list_headers(token),
                content=xml_body,
                timeout=30.0,
            )

            if resp.status_code != 200:
                raise RuntimeError(f"eBay Trading API error on page {page}: {resp.status_code} {resp.text[:500]}")

            from xml.etree import ElementTree

            root = ElementTree.fromstring(resp.text)
            ack = xml_text(root, "Ack")
            if ack not in ("Success", "Warning"):
                err_msg = (
                    root.findtext(f".//{{{EBAY_XML_NS}}}ShortMessage")
                    or root.findtext(f".//{{{EBAY_XML_NS}}}LongMessage")
                    or resp.text[:500]
                )
                raise RuntimeError(f"eBay GetSellerList failed: {err_msg}")

            pag = root.find(f"{{{EBAY_XML_NS}}}PaginationResult")
            if pag is not None:
                # Pin the page count from page 1 only. eBay recomputes it live,
                # so a listing ending during the ~12-minute fetch can shrink it
                # from 50 to 49 while we sit on page 50 — ending the loop early
                # and silently discarding up to 200 live listings.
                if page == 1:
                    total_pages = int(xml_text(pag, "TotalNumberOfPages") or "1")
                total_entries = int(xml_text(pag, "TotalNumberOfEntries") or "0")

            item_array = root.find(f"{{{EBAY_XML_NS}}}ItemArray")
            page_items = item_array.findall(f"{{{EBAY_XML_NS}}}Item") if item_array is not None else []
            if page_items:
                xml_specs_count = sum(1 for el in page_items if el.find(f"{{{EBAY_XML_NS}}}ItemSpecifics") is not None)
                if page == 1:
                    logger.info(
                        "GetSellerList page 1: %d items, %d have ItemSpecifics in XML",
                        len(page_items),
                        xml_specs_count,
                    )
                    if page_items and xml_specs_count == 0:
                        sample = page_items[0]
                        children = [child.tag.split("}")[-1] for child in sample]
                        logger.info("Sample item XML children: %s", children)
                items.extend(_parse_page_items(page_items, seen_item_ids))
            else:
                # A throttled or degraded page can answer Ack=Success with no
                # ItemArray at all. Silently skipping it is how whole 200-listing
                # blocks used to vanish with no trace anywhere.
                empty_pages.append(page)
                logger.warning("GetSellerList page %d/%d returned no items", page, total_pages)

            page += 1

    # Drop listings eBay no longer reports as Active (ended/completed) before any
    # enrichment runs, so dead listings never enter the cache that every audit
    # tool reads — and so we don't waste enrichment work on them.
    active_items = [it for it in items if _is_active_entry(it)]
    dropped = len(items) - len(active_items)
    if dropped:
        logger.info("Dropped %d non-active (ended/completed) listings from cache", dropped)
    parsed_count = len(items)
    items = active_items

    # The shortfall nobody was measuring. ``total_entries`` counts the <Item>
    # elements eBay says matched the window; anything we parsed fewer of was lost
    # in pagination, not filtered out (the ended/completed filter above is
    # accounted for separately). This is the number that silently reached ~1135
    # and turned into a wave of false orphans.
    # Refresh the active-listing oracle from a second, independent API surface.
    # Everything downstream needs to tell "this fetch missed it" apart from "eBay
    # no longer has it", and the cache alone cannot answer that.
    sync_progress.set_progress("active_set", "Reading eBay's active listing set…")
    try:
        active_ids: set[str] | None = await asyncio.wait_for(refresh_active_ids(), ACTIVE_SET_TIMEOUT_SECONDS)
    except Exception as e:  # never fail the sync on the oracle
        logger.warning("Could not refresh the active-listing oracle: %s", e)
        active_ids = load_active_ids()

    shortfall = total_entries - parsed_count
    if shortfall > 0:
        logger.warning(
            "GetSellerList shortfall: parsed %d of %d entries (%d lost in pagination, "
            "%d filtered as ended/completed, %d empty page(s): %s)",
            parsed_count,
            total_entries,
            shortfall,
            dropped,
            len(empty_pages),
            ", ".join(str(p) for p in empty_pages[:10]) or "none",
        )

    # Enrichment step 1: Inventory API aspects.
    # GetSellerList does not return ItemSpecifics at all; aspects must come
    # from other sources.  The Inventory API covers items created through it.
    # Persisted between syncs so we don't re-fetch all 6000+ items every time.
    sync_progress.set_progress("enrich", "Enriching item details…")
    aspects_map = _load_aspects_cache()
    if not aspects_map:
        aspects_map = await _fetch_inventory_api_aspects(token)
        if aspects_map:
            _save_aspects_cache(aspects_map)
    if aspects_map:
        enriched = 0
        for item in items:
            sku = item.get("sku")
            if sku and sku in aspects_map:
                inv_aspects = aspects_map[sku]
                existing = item.get("aspects") or {}
                merged = {**inv_aspects, **existing}
                if len(merged) > len(existing):
                    item["aspects"] = merged
                    enriched += 1
        logger.info("Enriched %d items with Inventory API aspects", enriched)

    # Enrichment step 2: carry forward SKUs and aspects from the previous cache.
    # GetSellerList doesn't always return SKUs for externally-created items,
    # and aspects only come from Inventory API or prior fixes.  Carry both
    # forward so expensive offer lookups (step 2b) only run for truly new items.
    old_cache = load_cache()
    if old_cache:
        old_aspects: dict[str, dict] = {}
        old_skus: dict[str, str] = {}
        for old_item in old_cache.get("items", []):
            oid = old_item.get("item_id", "")
            oa = old_item.get("aspects") or {}
            os = old_item.get("sku") or ""
            if oid and oa:
                old_aspects[oid] = oa
            if oid and os:
                old_skus[oid] = os
        if old_skus:
            sku_carried = 0
            for item in items:
                if not item.get("sku"):
                    iid = item.get("item_id", "")
                    if iid in old_skus:
                        item["sku"] = old_skus[iid]
                        sku_carried += 1
            if sku_carried:
                logger.info("Carried forward SKUs from previous cache for %d items", sku_carried)
        if old_aspects:
            carried = 0
            for item in items:
                if not (item.get("aspects") or {}):
                    iid = item.get("item_id", "")
                    if iid in old_aspects:
                        item["aspects"] = old_aspects[iid]
                        carried += 1
            if carried:
                logger.info("Carried forward aspects from previous cache for %d items", carried)

    # Enrichment step 2b: backfill missing SKUs via offer lookup.
    # Narrows candidates by matching Card Name + Card Number from cache aspects
    # against inventory item aspects, so we only fetch offers for likely matches
    # instead of all 6000+ inventory items.
    missing_sku_items = [item for item in items if item.get("item_id") and not item.get("sku")]
    if missing_sku_items and aspects_map:
        known_skus = {item["sku"] for item in items if item.get("sku")}
        inv_aspects_by_key: dict[tuple[str, str], list[str]] = {}
        for inv_sku, inv_asp in aspects_map.items():
            if inv_sku in known_skus:
                continue
            key = (inv_asp.get("Card Name", ""), _normalize_card_number(inv_asp.get("Card Number", "")))
            if key[0]:
                inv_aspects_by_key.setdefault(key, []).append(inv_sku)

        candidate_skus: set[str] = set()
        for item in missing_sku_items:
            asp = item.get("aspects") or {}
            key = (asp.get("Card Name", ""), _normalize_card_number(asp.get("Card Number", "")))
            if key[0] and key in inv_aspects_by_key:
                candidate_skus.update(inv_aspects_by_key[key])

        _MAX_SKU_LOOKUPS = 50
        if candidate_skus:
            if len(candidate_skus) > _MAX_SKU_LOOKUPS:
                logger.info("Capping SKU offer lookups from %d to %d", len(candidate_skus), _MAX_SKU_LOOKUPS)
                candidate_skus = set(list(candidate_skus)[:_MAX_SKU_LOOKUPS])
            logger.info(
                "Looking up offers for %d candidate SKUs to backfill %d items",
                len(candidate_skus),
                len(missing_sku_items),
            )
            sync_progress.set_progress("backfill", "Backfilling SKUs…")
            listing_to_sku = await _fetch_offer_listing_ids(token, list(candidate_skus))
            backfilled = 0
            for item in missing_sku_items:
                iid = item["item_id"]
                if iid in listing_to_sku:
                    item["sku"] = listing_to_sku[iid]
                    if item["sku"] in aspects_map:
                        existing = item.get("aspects") or {}
                        item["aspects"] = {**aspects_map[item["sku"]], **existing}
                    backfilled += 1
            if backfilled:
                logger.info("Backfilled SKUs for %d items via offer lookup", backfilled)

    # Enrichment step 3: generate aspects from the card database.
    # For items still missing aspects after the Inventory API and carry-forward
    # steps, match them to cards via SKU/title parsing and build aspects from
    # the card data.  This breaks the chicken-and-egg cycle where aspects were
    # always empty because GetSellerList never returns ItemSpecifics.
    still_empty = sum(1 for it in items if not (it.get("aspects") or {}))
    if still_empty > 0:
        logger.info("Attempting card-DB enrichment for %d items with empty aspects", still_empty)
        sync_progress.set_progress("card_db", "Matching to card database…")
        db_enriched = _enrich_from_card_db(items)
        if db_enriched:
            logger.info("Enriched %d items with card-DB aspects", db_enriched)

    # Enrichment step 4: condition descriptors via persistent condition cache.
    # GetSellerList doesn't return condition descriptors. We use Trading API
    # GetItem to fetch them, stored in a separate persistent file so they
    # survive cache rebuilds. Capped at _MAX_CONDITION_FETCHES_PER_SYNC to
    # avoid rate limits — accumulates over multiple syncs.
    cond_cache = _load_condition_cache()
    fetched_item_ids = {item["item_id"] for item in items if item.get("item_id")}
    stale_ids = set(cond_cache.keys()) - fetched_item_ids
    if stale_ids:
        for sid in stale_ids:
            del cond_cache[sid]

    applied = 0
    for item in items:
        iid = item.get("item_id", "")
        if iid in cond_cache:
            item["resolved_condition"] = cond_cache[iid]
            applied += 1
    if applied:
        logger.info("Applied %d conditions from persistent condition cache", applied)

    missing_cond_ids = [iid for iid in fetched_item_ids if iid not in cond_cache]
    if missing_cond_ids:
        fetch_ids = missing_cond_ids[:_MAX_CONDITION_FETCHES_PER_SYNC]
        logger.info(
            "Fetching conditions for %d/%d uncached items (cap %d)",
            len(fetch_ids),
            len(missing_cond_ids),
            _MAX_CONDITION_FETCHES_PER_SYNC,
        )
        sync_progress.set_progress("conditions", "Fetching item conditions…")
        new_conds = await _fetch_condition_descriptors(token, fetch_ids)
        if new_conds:
            cond_cache.update(new_conds)
            for item in items:
                iid = item.get("item_id", "")
                if iid in new_conds:
                    item["resolved_condition"] = new_conds[iid]
            logger.info("Fetched %d new conditions", len(new_conds))
    else:
        logger.info("All %d items have cached conditions", len(fetched_item_ids))

    _save_condition_cache(cond_cache)

    # Safety net against pagination drift: a 38-page GetSellerList fetch takes
    # minutes, and listings that shift pages mid-fetch (GTC renewals, relists,
    # eBay-side reordering) are silently skipped — the fetch can return fewer
    # unique items than eBay's own TotalNumberOfEntries. A live listing dropped
    # here would strand its inventory rows as false orphans, so live-verify
    # everything that vanished versus the previous cache and carry forward the
    # ones eBay says are still Active.
    sync_progress.set_progress("verify", "Verifying dropped listings…")
    items = await _carry_forward_dropped_active(old_cache, items)
    # Second net: ask eBay which listings are actually active and re-admit every
    # one this fetch missed. The prior-cache carry-forward above structurally
    # can't see a listing that was never cached, and the local DB can only vouch
    # for listings we still hold stock for — only the oracle covers both.
    items = await _rescue_missing_active_listings(items, active_ids)
    # Third net: GetSellerList serves stale quantities for some listings
    # (Inventory-API quantity edits don't propagate to its view); re-read every
    # local-vs-fetched disagreement via GetItem so phantom "drift" never enters
    # the cache in the first place.
    items = await _verify_disagreeing_quantities(items)

    sync_progress.set_progress("save", "Saving inventory…")

    elapsed = time.time() - start_clock
    now = time.time()

    cache_data = {
        "metadata": {
            "fetched_at": now,
            "fetched_at_iso": datetime.fromtimestamp(now, tz=UTC).isoformat(),
            "total_items": len(items),
            "total_from_api": total_entries,
            "total_pages": total_pages,
            # What eBay's ActiveList said, and what we ended up holding. These
            # two disagreeing is the signal that the cache is lying by omission.
            "total_active_per_ebay": len(active_ids) if active_ids is not None else None,
            "missing_vs_active": (
                len(active_ids - {it["item_id"] for it in items if it.get("item_id")})
                if active_ids is not None
                else None
            ),
            "environment": "sandbox" if settings.ebay_use_sandbox else "production",
            "fetch_duration_seconds": round(elapsed, 1),
        },
        "items": items,
    }

    # Re-apply cache mutations (ended/relisted listings) that landed while this
    # multi-minute fetch was in flight — saving the snapshot verbatim would
    # resurrect listings the refresher ended mid-fetch.
    reconcile_snapshot(cache_data, start_clock)

    path = _cache_file()
    save_cache(cache_data)

    health_cache = path.parent / "listing_health_cache.json"
    if health_cache.exists():
        health_cache.unlink()

    logger.info("Cached %d active listings in %.1fs to %s", len(items), elapsed, path.name)
    return cache_data
