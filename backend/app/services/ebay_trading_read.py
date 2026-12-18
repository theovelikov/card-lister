"""eBay Trading API — read operations (GetItem, GetMyeBaySelling).

Live per-listing lookups, recently-ended listings, and bulk watch counts.
"""

from __future__ import annotations

import logging
from datetime import UTC
from xml.etree import ElementTree

import httpx

from app.services.ebay_auth import get_user_token
from app.services.ebay_trading_xml import (
    EBAY_XML_NS,
    parse_ack,
    trading_post,
    xml_text,
)

logger = logging.getLogger(__name__)


def _build_get_item_xml(item_id: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<GetItemRequest xmlns="{EBAY_XML_NS}">'
        f"<ItemID>{item_id}</ItemID>"
        "<OutputSelector>ItemID</OutputSelector>"
        "<OutputSelector>Title</OutputSelector>"
        "<OutputSelector>SKU</OutputSelector>"
        "<OutputSelector>Quantity</OutputSelector>"
        "<OutputSelector>QuantitySold</OutputSelector>"
        "<OutputSelector>SellingStatus</OutputSelector>"
        "<OutputSelector>PictureDetails</OutputSelector>"
        "<OutputSelector>ItemSpecifics</OutputSelector>"
        "</GetItemRequest>"
    )


async def get_item(item_id: str) -> dict:
    """Fetch live quantity data for a single listing via GetItem.

    Returns ``{item_id, title, sku, listing_status, quantity_total,
    quantity_sold, quantity_available}`` or ``{item_id, status: "error", ...}``.
    """
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    xml_body = _build_get_item_xml(item_id)

    async with httpx.AsyncClient() as client:
        try:
            resp = await trading_post(client, token, "GetItem", xml_body, attempts=3, retry_exceptions=(Exception,))
        except Exception as e:
            return {"item_id": item_id, "status": "error", "error": str(e)}

    if resp.status_code != 200:
        return {"item_id": item_id, "status": "error", "error": f"HTTP {resp.status_code}"}

    ok, err = parse_ack(resp.text)
    if not ok:
        return {"item_id": item_id, "status": "error", "error": err}

    try:
        root = ElementTree.fromstring(resp.text)
    except ElementTree.ParseError as e:
        return {"item_id": item_id, "status": "error", "error": str(e)}
    item_el = root.find(f"{{{EBAY_XML_NS}}}Item")
    if item_el is None:
        return {"item_id": item_id, "status": "error", "error": "No Item element in response"}

    qty_total = int(xml_text(item_el, "Quantity") or "0")
    selling = item_el.find(f"{{{EBAY_XML_NS}}}SellingStatus")
    qty_sold = 0
    listing_status = ""
    price = None
    if selling is not None:
        qs_el = selling.find(f"{{{EBAY_XML_NS}}}QuantitySold")
        qty_sold = int(qs_el.text) if qs_el is not None and qs_el.text else 0
        ls_el = selling.find(f"{{{EBAY_XML_NS}}}ListingStatus")
        listing_status = (ls_el.text or "") if ls_el is not None else ""
        price_el = selling.find(f"{{{EBAY_XML_NS}}}CurrentPrice")
        if price_el is not None and price_el.text:
            try:
                price = float(price_el.text)
            except ValueError:
                price = None

    pic_details = item_el.find(f"{{{EBAY_XML_NS}}}PictureDetails")
    picture_urls = []
    if pic_details is not None:
        for pic_url_el in pic_details.findall(f"{{{EBAY_XML_NS}}}PictureURL"):
            if pic_url_el.text:
                picture_urls.append(pic_url_el.text)

    aspects: dict[str, str] = {}
    specifics_el = item_el.find(f"{{{EBAY_XML_NS}}}ItemSpecifics")
    if specifics_el is not None:
        for nv in specifics_el.findall(f"{{{EBAY_XML_NS}}}NameValueList"):
            name = xml_text(nv, "Name")
            value = xml_text(nv, "Value")
            if name and value:
                aspects[name] = value

    return {
        "item_id": item_id,
        "title": xml_text(item_el, "Title"),
        "sku": xml_text(item_el, "SKU"),
        "listing_status": listing_status,
        "quantity_total": qty_total,
        "quantity_sold": qty_sold,
        "quantity_available": qty_total - qty_sold,
        "price": price,
        "picture_urls": picture_urls,
        "aspects": aspects,
    }


async def get_items_batch(item_ids: list[str], concurrency: int = 5) -> dict[str, dict]:
    """Fetch live data for multiple listings with bounded concurrency.

    Ids that fail are omitted rather than raising. Callers use this to decide
    whether a listing is still live, and the batch used to be all-or-nothing:
    one transient GetItem error cancelled the rest, the caller caught the
    exception and fell back to an empty dict, and the repair flow then treated
    *every* listing as unverified — which is precisely when it relinks rows off
    live listings. An absent id means "unknown", never "ended".
    """
    import asyncio

    sem = asyncio.Semaphore(concurrency)
    results: dict[str, dict] = {}

    async def _fetch(iid: str) -> None:
        async with sem:
            try:
                results[iid] = await get_item(iid)
            except Exception as e:
                logger.warning("GetItem failed for %s: %s", iid, e)

    await asyncio.gather(*[_fetch(iid) for iid in item_ids])
    if len(results) < len(item_ids):
        logger.warning("GetItem verified %d of %d listing(s)", len(results), len(item_ids))
    return results


async def fetch_ended_listings(days_back: int = 60) -> list[dict]:
    """Fetch recently ended listings from eBay via GetMyeBaySelling.

    Returns list of {item_id, title, sku, end_time, quantity, quantity_sold}.
    ``quantity_sold`` lets callers tell apart listings that ended because they
    sold (not relist candidates) from genuinely unsold ones.
    """
    from datetime import datetime, timedelta

    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    end_to = datetime.now(UTC)
    end_to - timedelta(days=days_back)

    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<GetMyeBaySellingRequest xmlns="{EBAY_XML_NS}">'
        f"<EndedList>"
        f"<Sort>EndTime</Sort>"
        f"<DurationInDays>{days_back}</DurationInDays>"
        f"<Pagination><EntriesPerPage>200</EntriesPerPage></Pagination>"
        f"</EndedList>"
        f"</GetMyeBaySellingRequest>"
    )

    async with httpx.AsyncClient() as client:
        resp = await trading_post(client, token, "GetMyeBaySelling", xml, timeout=30.0)

    if resp.status_code != 200:
        raise RuntimeError(f"GetMyeBaySelling HTTP {resp.status_code}")

    root = ElementTree.fromstring(resp.text)
    ok, err = parse_ack(resp.text)
    if not ok:
        raise RuntimeError(f"GetMyeBaySelling failed: {err}")

    ns = EBAY_XML_NS
    results = []
    for item_el in root.findall(f".//{{{ns}}}EndedList//{{{ns}}}Item"):
        item_id = xml_text(item_el, "ItemID")
        title = xml_text(item_el, "Title")
        sku_el = item_el.find(f"{{{ns}}}SKU")
        sku = (sku_el.text or "") if sku_el is not None else ""
        end_el = item_el.find(f".//{{{ns}}}EndTime")
        end_time = (end_el.text or "") if end_el is not None else ""
        qty_el = item_el.find(f"{{{ns}}}Quantity")
        quantity = int(qty_el.text) if qty_el is not None and qty_el.text else 1
        sold_el = item_el.find(f".//{{{ns}}}SellingStatus/{{{ns}}}QuantitySold")
        quantity_sold = int(sold_el.text) if sold_el is not None and sold_el.text else 0

        results.append(
            {
                "item_id": item_id,
                "title": title,
                "sku": sku,
                "end_time": end_time,
                "quantity": quantity,
                "quantity_sold": quantity_sold,
            }
        )

    logger.info("Fetched %d ended listings from eBay", len(results))
    return results


def _build_active_watch_count_xml(page: int) -> str:
    """GetMyeBaySelling/ActiveList page requesting WatchCount per listing."""
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<GetMyeBaySellingRequest xmlns="{EBAY_XML_NS}">'
        "<ActiveList>"
        "<Include>true</Include>"
        "<IncludeWatchCount>true</IncludeWatchCount>"
        "<Sort>WatchCountDescending</Sort>"
        f"<Pagination><EntriesPerPage>200</EntriesPerPage><PageNumber>{page}</PageNumber></Pagination>"
        "</ActiveList>"
        "</GetMyeBaySellingRequest>"
    )


async def fetch_watch_counts() -> dict[str, int]:
    """Watch count per active listing via GetMyeBaySelling/ActiveList.

    Returns ``{item_id: watch_count}``.  Bulk paginated (200/page) rather than
    per-item GetItem so a few-thousand-listing account costs ~N/200 Trading API
    calls instead of N.  WatchCount may be absent for some listings — treated
    as 0.
    """
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    ns = EBAY_XML_NS
    counts: dict[str, int] = {}

    async with httpx.AsyncClient() as client:
        page = 1
        total_pages = 1
        while page <= total_pages:
            resp = await trading_post(
                client, token, "GetMyeBaySelling", _build_active_watch_count_xml(page), timeout=30.0
            )
            if resp.status_code != 200:
                raise RuntimeError(f"GetMyeBaySelling HTTP {resp.status_code}")
            ok, err = parse_ack(resp.text)
            if not ok:
                raise RuntimeError(f"GetMyeBaySelling failed: {err}")

            root = ElementTree.fromstring(resp.text)
            active = root.find(f".//{{{ns}}}ActiveList")
            if active is None:
                break

            for item_el in active.findall(f".//{{{ns}}}Item"):
                item_id = xml_text(item_el, "ItemID")
                if not item_id:
                    continue
                wc_el = item_el.find(f"{{{ns}}}WatchCount")
                counts[item_id] = int(wc_el.text) if wc_el is not None and wc_el.text else 0

            if page == 1:
                pr = active.find(f"{{{ns}}}PaginationResult")
                if pr is not None:
                    tp_el = pr.find(f"{{{ns}}}TotalNumberOfPages")
                    if tp_el is not None and tp_el.text:
                        total_pages = int(tp_el.text)
            page += 1

    logger.info("Fetched watch counts for %d active listings", len(counts))
    return counts
