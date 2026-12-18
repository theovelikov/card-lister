"""
In-app shipping labels via eBay's Sell Logistics API.

Buys a USPS/eBay-negotiated label for one order — or one *combined* label for
several orders from the same buyer — through ``createShippingQuote`` +
``createFromShippingQuote``.

The Logistics API is a **white-list-only Limited Release**: holding the
``sell.logistics`` OAuth scope is necessary but not sufficient, and a
not-approved app gets a 403 on every call. So every entry point here degrades
gracefully — :func:`check_logistics_access` is a best-effort probe that never
raises for the not-approved case, and :func:`create_label_for_orders` raises the
typed :class:`LogisticsAccessError` (which the router turns into an HTTP 409)
rather than a bare 500.

Docs: https://developer.ebay.com/api-docs/sell/logistics
"""

from __future__ import annotations

import base64
import contextlib
import logging

import httpx

from app.services.ebay_auth import get_user_token
from app.services.ebay_constants import (
    base_url as _base_url,
)
from app.services.ebay_constants import (
    headers as _headers,
)

logger = logging.getLogger(__name__)

_LOGISTICS_API_PATH = "/sell/logistics/v1_beta"

# A syntactically-plausible but non-existent shipment id used to probe access
# without side effects. A white-listed app answers 404 (not found); an app that
# isn't in the Limited Release answers 401/403 (no access) before it ever looks
# the id up.
_PROBE_SHIPMENT_ID = "0000000000"

# Defaults for a typical raw single / few-card shipment (padded envelope). eBay
# needs *some* package spec to rate a quote; these are conservative and can be
# refined once we actually carry per-order weights/dimensions.
_DEFAULT_PACKAGE = {
    "dimensions": {"height": "1", "length": "9", "width": "6", "unit": "INCH"},
    "packageType": "PACKAGE_THICK_ENVELOPE",
    "weight": {"unit": "OUNCE", "value": "3"},
}


class LogisticsAccessError(RuntimeError):
    """The Logistics API refused the call for a permission/white-list reason.

    Carries a stable ``reason`` string the router surfaces to the client so the
    UI can explain that in-app labels require eBay Limited-Release approval,
    rather than showing a generic error.
    """

    def __init__(self, reason: str = "logistics_access_required", detail: str = ""):
        self.reason = reason
        self.detail = detail or LOGISTICS_UNAVAILABLE
        super().__init__(self.detail)


LOGISTICS_UNAVAILABLE = (
    "In-app shipping labels aren't available for this eBay sign-in. They need eBay to approve your developer key "
    "for shipping labels and a fresh eBay sign-in in Developer mode. Until then, buy the label on eBay."
)


def _access_denied(step: str, resp: httpx.Response) -> LogisticsAccessError:
    logger.info("eBay %s refused label access (%s): %s", step, resp.status_code, resp.text[:300])
    return LogisticsAccessError()


def _shipping_quote_url() -> str:
    return f"{_base_url()}{_LOGISTICS_API_PATH}/shipping_quote"


def _create_shipment_url() -> str:
    return f"{_base_url()}{_LOGISTICS_API_PATH}/shipment/create_from_shipping_quote"


def _shipment_url(shipment_id: str) -> str:
    return f"{_base_url()}{_LOGISTICS_API_PATH}/shipment/{shipment_id}"


def _download_label_url(shipment_id: str) -> str:
    return f"{_base_url()}{_LOGISTICS_API_PATH}/shipment/{shipment_id}/download_label_file"


async def check_logistics_access() -> tuple[bool, str]:
    """Best-effort probe of whether this app can use the Logistics API.

    Returns ``(available, reason)``. Never raises for the not-white-listed case:
    - not connected to eBay -> ``(False, "not_connected")``
    - 401/403 (scope missing or not in the Limited Release) ->
      ``(False, "logistics_access_required")``
    - a network/unexpected failure -> ``(False, "logistics_probe_failed")``
    - anything else (404 for the probe id, etc.) -> ``(True, "")`` — the API is
      reachable, so a real label call can proceed.
    """
    token = await get_user_token()
    if not token:
        return False, "not_connected"

    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                _shipment_url(_PROBE_SHIPMENT_ID),
                headers=_headers(token),
                timeout=15.0,
            )
    except httpx.HTTPError as exc:
        logger.warning("Logistics access probe failed: %s", exc)
        return False, "logistics_probe_failed"

    if resp.status_code in (401, 403):
        logger.info("Logistics API not available (%s)", resp.status_code)
        return False, "logistics_access_required"

    return True, ""


def _ship_to_from_order(order: dict) -> dict:
    """Build a Logistics ``Contact`` (shipTo) from a persisted order row."""
    contact_address: dict = {
        "addressLine1": order.get("ship_to_address1", "") or "",
        "city": order.get("ship_to_city", "") or "",
        "stateOrProvince": order.get("ship_to_state", "") or "",
        "postalCode": order.get("ship_to_postal_code", "") or "",
        "countryCode": order.get("ship_to_country", "") or "US",
    }
    address2 = order.get("ship_to_address2", "") or ""
    if address2:
        contact_address["addressLine2"] = address2

    contact: dict = {
        "fullName": order.get("ship_to_name", "") or "",
        "contactAddress": contact_address,
    }
    phone = order.get("buyer_phone", "") or ""
    if phone:
        contact["primaryPhone"] = {"phoneNumber": phone}
    return contact


def _build_quote_request(orders: list[dict]) -> dict:
    """Assemble a ``createShippingQuote`` body for one combined shipment.

    Passing every order in the ``orders`` array is what tells eBay to combine
    them onto a single label; the explicit ``shipTo`` (from the first order — all
    orders share one buyer) makes the quote robust even if order-derivation is
    unavailable. ``shipFrom`` is intentionally omitted so eBay derives it from
    the seller's registered address.
    """
    return {
        "orders": [{"channel": "EBAY", "orderId": o["ebay_order_id"]} for o in orders],
        "shipTo": _ship_to_from_order(orders[0]),
        "packageSpecification": _DEFAULT_PACKAGE,
    }


def _pick_rate(quote: dict) -> dict:
    """Choose the cheapest rate from a shipping quote."""
    rates = quote.get("rates") or []
    if not rates:
        raise RuntimeError("eBay returned no shipping rates for this quote")

    def _cost(rate: dict) -> float:
        with contextlib.suppress(TypeError, ValueError):
            return float(rate.get("baseShippingCost", {}).get("value", "inf"))
        return float("inf")

    return min(rates, key=_cost)


async def _download_label_pdf(client: httpx.AsyncClient, shipment_id: str, token: str) -> str:
    """Fetch the label PDF and return it base64-encoded ("" on failure)."""
    if not shipment_id:
        return ""
    try:
        resp = await client.get(
            _download_label_url(shipment_id),
            headers={**_headers(token), "Accept": "application/pdf"},
            timeout=30.0,
        )
    except httpx.HTTPError as exc:
        logger.warning("Label PDF download failed for shipment %s: %s", shipment_id, exc)
        return ""
    if resp.status_code != 200:
        logger.warning("Label PDF download for shipment %s -> %s", shipment_id, resp.status_code)
        return ""
    return base64.b64encode(resp.content).decode()


async def create_label_for_orders(order_ids: list[str]) -> dict:
    """Buy one shipping label covering the given order(s).

    One order id = a single label; several ids = a single *combined* label for
    one buyer's orders. Returns
    ``{tracking_number, carrier, label_pdf_base64, label_url}``.

    Raises :class:`LogisticsAccessError` on a permission/white-list failure (the
    router maps it to HTTP 409); raises :class:`RuntimeError` for other failures.
    """
    if not order_ids:
        raise ValueError("order_ids must not be empty")

    # Imported lazily to avoid the app.db.inventory_db <-> orders_db import cycle
    # (same pattern as ebay_orders.mark_order_shipped).
    from app.db.orders_db import get_order

    orders: list[dict] = []
    for oid in order_ids:
        row = get_order(oid)
        if not row:
            # A local precondition failure (caller passed an unsynced order),
            # not an eBay-upstream error — ValueError so the router maps it to
            # a 4xx rather than a 502.
            raise ValueError(f"Order {oid} not found locally — sync orders first")
        orders.append(row)

    token = await get_user_token()
    if not token:
        raise ValueError("Not connected to eBay. Please connect in Settings.")

    quote_request = _build_quote_request(orders)

    async with httpx.AsyncClient() as client:
        quote_resp = await client.post(
            _shipping_quote_url(),
            headers=_headers(token),
            json=quote_request,
            timeout=30.0,
        )
        if quote_resp.status_code in (401, 403):
            raise _access_denied("createShippingQuote", quote_resp)
        if quote_resp.status_code not in (200, 201):
            raise RuntimeError(f"eBay createShippingQuote failed: {quote_resp.status_code} {quote_resp.text[:300]}")

        quote = quote_resp.json()
        quote_id = quote.get("shippingQuoteId", "")
        if not quote_id:
            raise RuntimeError("eBay shipping quote response had no shippingQuoteId")
        rate = _pick_rate(quote)

        shipment_request = {"shippingQuoteId": quote_id, "rateId": rate.get("rateId", "")}
        ship_resp = await client.post(
            _create_shipment_url(),
            headers=_headers(token),
            json=shipment_request,
            timeout=30.0,
        )
        if ship_resp.status_code in (401, 403):
            raise _access_denied("createFromShippingQuote", ship_resp)
        if ship_resp.status_code not in (200, 201):
            raise RuntimeError(f"eBay createFromShippingQuote failed: {ship_resp.status_code} {ship_resp.text[:300]}")

        shipment = ship_resp.json()
        shipment_id = shipment.get("shipmentId", "")
        tracking_number = shipment.get("shipmentTrackingNumber") or shipment.get("trackingNumber", "")
        carrier = shipment.get("shippingCarrierCode") or rate.get("shippingCarrierCode", "") or "USPS"
        label_url = shipment.get("labelDownloadUrl", "")
        label_pdf_base64 = await _download_label_pdf(client, shipment_id, token)

    logger.info(
        "Bought Logistics label for %d order(s) — tracking=%s carrier=%s",
        len(orders),
        tracking_number,
        carrier,
    )
    return {
        "tracking_number": tracking_number,
        "carrier": carrier,
        "label_pdf_base64": label_pdf_base64,
        "label_url": label_url,
    }
