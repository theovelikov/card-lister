"""
eBay order management via the Fulfillment API.

Fetches recent orders and caches them locally as JSON.
Matches orders to local inventory for storage location lookup.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import UTC

import httpx

from app.config import settings
from app.services.cache_store import JsonCacheFile
from app.services.ebay_auth import get_user_token
from app.services.ebay_constants import (
    base_url as _base_url,
)
from app.services.ebay_constants import (
    headers as _headers,
)

logger = logging.getLogger(__name__)

ORDERS_CACHE_SECONDS = 300  # 5 minutes


def _orders_cache_file() -> JsonCacheFile:
    env = "sandbox" if settings.ebay_use_sandbox else "production"
    return JsonCacheFile(f"ebay_orders_cache_{env}.json", indent=2)


def peek_orders_cache() -> tuple[list[dict] | None, bool]:
    """Read cached orders regardless of age, plus whether they're still fresh.

    Returns ``(orders, is_fresh)``. ``orders`` is ``None`` only when no cache
    file exists; stale orders are still returned (with ``is_fresh=False``) so
    callers can serve them immediately and revalidate in the background.
    """
    data = _orders_cache_file().load()
    if data is None:
        return None, False
    age = time.time() - data.get("fetched_at", 0)
    return data.get("orders", []), age <= ORDERS_CACHE_SECONDS


def get_sold_item_ids() -> set[str]:
    """item_ids that have a recent sale, read straight from the orders cache file.

    Bypasses the 300s freshness window in ``peek_orders_cache`` — this is a pure local
    read used to keep sold listings out of the combine queue, never an API call. Empty
    set if no cache.
    """
    data = _orders_cache_file().load()
    if data is None:
        return set()
    ids: set[str] = set()
    for order in data.get("orders", []):
        for li in order.get("line_items", []):
            iid = li.get("item_id")
            if iid:
                ids.add(str(iid))
    return ids


def _save_orders_cache(orders: list[dict]) -> None:
    _orders_cache_file().save({"fetched_at": time.time(), "orders": orders})


def _parse_order(order: dict) -> dict:
    """Flatten one eBay Fulfillment order into the shape the app stores/serves."""
    line_items = []
    for li in order.get("lineItems", []):
        line_items.append(
            {
                "item_id": li.get("legacyItemId", ""),
                "line_item_id": li.get("lineItemId", ""),
                "title": li.get("title", ""),
                "sku": li.get("sku", ""),
                "quantity": li.get("quantity", 1),
                "price": float(li.get("total", {}).get("value", 0)),
            }
        )

    buyer = order.get("buyer", {})
    fulfillment = order.get("fulfillmentStartInstructions", [{}])
    ship_to = {}
    if fulfillment:
        ship_to = fulfillment[0].get("shippingStep", {}).get("shipTo", {})
    contact_address = ship_to.get("contactAddress", {})
    primary_phone = ship_to.get("primaryPhone", {})

    cancel_status = order.get("cancelStatus", {})
    cancel_state = cancel_status.get("cancelState", "NONE_REQUESTED")

    fulfillment_status = order.get("orderFulfillmentStatus", "")
    payment_status = order.get("orderPaymentStatus", "")

    # Derive a human-friendly combined status
    if cancel_state in ("CANCEL_REQUESTED", "CANCEL_PENDING", "CANCEL_CLOSED"):
        display_status = "CANCELLED"
    elif fulfillment_status == "FULFILLED":
        display_status = "SHIPPED"
    elif payment_status in ("PAID", "PARTIALLY_REFUNDED") and fulfillment_status == "NOT_STARTED":
        # Partial refunds (e.g. refunding only shipping) leave the item still owed
        # to the buyer, so the order stays ready-to-ship. FULLY_REFUNDED does not.
        display_status = "AWAITING_SHIPMENT"
    elif payment_status == "PENDING":
        display_status = "PAYMENT_PENDING"
    else:
        display_status = fulfillment_status or "UNKNOWN"

    return {
        "order_id": order.get("orderId", ""),
        "status": display_status,
        "fulfillment_status": fulfillment_status,
        "payment_status": payment_status,
        "cancel_state": cancel_state,
        "creation_date": order.get("creationDate", ""),
        "buyer_name": buyer.get("username", ""),
        "total": float(order.get("pricingSummary", {}).get("total", {}).get("value", 0)),
        "ship_to_name": ship_to.get("fullName", ""),
        "ship_to_address1": contact_address.get("addressLine1", ""),
        "ship_to_address2": contact_address.get("addressLine2", ""),
        "ship_to_city": contact_address.get("city", ""),
        "ship_to_state": contact_address.get("stateOrProvince", ""),
        "ship_to_postal_code": contact_address.get("postalCode", ""),
        "ship_to_country": contact_address.get("countryCode", ""),
        "buyer_phone": primary_phone.get("phoneNumber", ""),
        "line_items": line_items,
    }


async def fetch_recent_orders(days: int = 30, force: bool = False) -> tuple[list[dict], bool]:
    """Fetch recent orders from eBay Fulfillment API.

    Returns (orders, from_cache). Cached data returned if fresh (< 5 min old).
    Pass force=True to bypass.
    """
    if not force:
        cached, is_fresh = peek_orders_cache()
        if cached is not None and is_fresh:
            logger.info("Returning %d cached orders", len(cached))
            return cached, True

    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    from datetime import datetime, timedelta

    since = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    limit = 200  # Fulfillment getOrders allows up to 1000; 200 keeps pages small.

    async with httpx.AsyncClient() as client:

        async def _get_page(offset: int) -> dict:
            resp = await client.get(
                f"{_base_url()}/sell/fulfillment/v1/order",
                headers=_headers(token),
                params={
                    "filter": f"creationdate:[{since}..]",
                    "limit": str(limit),
                    "offset": str(offset),
                },
                timeout=15.0,
            )
            if resp.status_code != 200:
                raise RuntimeError(f"eBay Fulfillment API error: {resp.status_code} {resp.text[:300]}")
            return resp.json()

        # Fetch page 1 to learn the total, then pull the rest concurrently
        # rather than walking offsets one blocking request at a time.
        first = await _get_page(0)
        pages = [first]
        total = first.get("total", 0)
        if total > limit:
            rest = await asyncio.gather(*(_get_page(o) for o in range(limit, total, limit)))
            pages.extend(rest)

    orders = [_parse_order(o) for page in pages for o in page.get("orders", [])]

    logger.info("Fetched %d orders from eBay", len(orders))
    _save_orders_cache(orders)
    return orders, False


async def mark_order_shipped(
    order_id: str,
    tracking_number: str = "",
    carrier: str = "USPS",
) -> dict:
    """Mark an order as shipped on eBay via the Fulfillment API.

    Optionally includes tracking information. After success, updates
    local order and inventory status.
    """
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    from app.db.inventory_db import (
        get_locations_by_order,
        get_order_line_items,
        mark_shipped_status,
        update_order_status,
    )

    # Build line items payload from stored order data
    stored_line_items = get_order_line_items(order_id)
    ebay_line_items = []
    for li in stored_line_items:
        lid = li.get("line_item_id", "")
        if lid:
            ebay_line_items.append(
                {
                    "lineItemId": lid,
                    "quantity": li.get("quantity", 1),
                }
            )

    if not ebay_line_items:
        raise RuntimeError("No line items with eBay lineItemId found for this order")

    from datetime import datetime as dt

    shipped_date = dt.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    payload: dict = {
        "lineItems": ebay_line_items,
        "shippedDate": shipped_date,
    }
    if tracking_number:
        payload["shippingCarrierCode"] = carrier
        payload["trackingNumber"] = tracking_number

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{_base_url()}/sell/fulfillment/v1/order/{order_id}/shipping_fulfillment",
            headers=_headers(token),
            json=payload,
            timeout=15.0,
        )

    if resp.status_code not in (200, 201):
        raise RuntimeError(f"eBay shipping fulfillment failed: {resp.status_code} {resp.text[:300]}")

    # Update local state
    update_order_status(order_id, "SHIPPED")
    for loc in get_locations_by_order(order_id):
        if loc["status"] == "sold":
            mark_shipped_status(loc["id"])

    # Invalidate orders cache so next fetch reflects the change
    path = _orders_cache_file()
    if path.exists():
        path.unlink()

    fulfillment_id = ""
    with contextlib.suppress(Exception):
        fulfillment_id = resp.json().get("fulfillmentId", "")

    logger.info("Marked order %s as shipped (fulfillment_id: %s)", order_id, fulfillment_id)
    return {"status": "ok", "fulfillment_id": fulfillment_id}


async def fetch_order_tracking(order_id: str) -> dict | None:
    """Tracking summary for an order via the Fulfillment API's shipping fulfillments.

    Returns ``{tracking_number, carrier, shipped_date}`` from the first fulfillment
    that carries a tracking number, or ``None`` when the order has no fulfillment
    on record (i.e. it was never actually shipped). ``shipped_date`` is the eBay
    ship/coverage date that drives the ShipCover 90-day filing deadline.

    Note: eBay's Fulfillment API does not expose carrier delivery scans, so this
    intentionally does not return a delivered/not-delivered status.
    """
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{_base_url()}/sell/fulfillment/v1/order/{order_id}/shipping_fulfillment",
            headers=_headers(token),
            timeout=15.0,
        )
    if resp.status_code != 200:
        logger.warning("getShippingFulfillments %s -> %s", order_id, resp.status_code)
        return None

    fulfillments = resp.json().get("fulfillments") or []
    for f in fulfillments:
        tracking = f.get("shipmentTrackingNumber") or ""
        if tracking:
            return {
                "tracking_number": tracking,
                "carrier": f.get("shippingCarrierCode") or "USPS",
                "shipped_date": (f.get("shippedDate") or "")[:10],
            }
    # Shipped without a tracking number recorded — still return the ship date.
    if fulfillments:
        return {
            "tracking_number": "",
            "carrier": fulfillments[0].get("shippingCarrierCode") or "USPS",
            "shipped_date": (fulfillments[0].get("shippedDate") or "")[:10],
        }
    return None
