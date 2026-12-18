"""eBay Negotiation API — send offers to interested buyers (watchers).

Wraps:
* ``GET  /sell/negotiation/v1/find_eligible_items`` — listings eligible to have
  offers sent (Buy-It-Now, has watchers, no active offer, etc.).
* ``POST /sell/negotiation/v1/send_offer_to_interested_buyers`` — send a
  percentage-discount offer to the watchers of one or more listings.

Requires the ``sell.marketing`` OAuth scope (added alongside the analytics
scope, so a re-consent covers both).  eBay caps offeredItems per call, so
sends are chunked.
"""

from __future__ import annotations

import logging

import httpx

from app.services.ebay_auth import get_user_token
from app.services.ebay_constants import base_url, headers

logger = logging.getLogger(__name__)

_NEG_BASE = "/sell/negotiation/v1"
_OFFER_DURATION_DAYS = 2
_MAX_ITEMS_PER_CALL = 10


async def find_eligible_listings() -> list[str]:
    """All listing IDs currently eligible for Send Offer (paginated)."""
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    eligible: list[str] = []
    limit, offset = 200, 0
    async with httpx.AsyncClient() as client:
        while True:
            resp = await client.get(
                f"{base_url()}{_NEG_BASE}/find_eligible_items",
                headers=headers(token),
                params={"limit": limit, "offset": offset},
                timeout=30.0,
            )
            if resp.status_code in (401, 403):
                raise RuntimeError(
                    f"Negotiation API returned {resp.status_code} — re-consent required for sell.marketing"
                )
            if resp.status_code != 200:
                raise RuntimeError(f"find_eligible_items HTTP {resp.status_code}: {resp.text[:300]}")

            data = resp.json()
            for it in data.get("eligibleItems", []):
                lid = it.get("listingId")
                if lid:
                    eligible.append(lid)

            total = data.get("total", 0)
            offset += limit
            if offset >= total or not data.get("eligibleItems"):
                break

    logger.info("Found %d listings eligible for Send Offer", len(eligible))
    return eligible


def _build_offer_body(item_ids: list[str], discount_pct: int, message: str) -> dict:
    return {
        "offeredItems": [
            {"listingId": iid, "quantity": 1, "discountPercentage": str(discount_pct)} for iid in item_ids
        ],
        "allowCounterOffer": True,
        "message": message[:250],
        "offerDuration": {"unit": "DAY", "value": _OFFER_DURATION_DAYS},
    }


async def send_offer_to_watchers(item_ids: list[str], discount_pct: int, message: str = "") -> dict:
    """Send a percentage-off offer to the watchers of each listing.

    Chunks into batches of ``_MAX_ITEMS_PER_CALL`` and aggregates per-listing
    results: ``{total, sent, errors, results: [{item_id, status, offer_id?, error?}]}``.
    """
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    if not message:
        message = "Thanks for watching — here's a special offer just for you!"

    results: list[dict] = []
    async with httpx.AsyncClient() as client:
        for i in range(0, len(item_ids), _MAX_ITEMS_PER_CALL):
            chunk = item_ids[i : i + _MAX_ITEMS_PER_CALL]
            try:
                resp = await client.post(
                    f"{base_url()}{_NEG_BASE}/send_offer_to_interested_buyers",
                    headers=headers(token),
                    json=_build_offer_body(chunk, discount_pct, message),
                    timeout=30.0,
                )
            except Exception as e:
                results.extend({"item_id": iid, "status": "error", "error": str(e)} for iid in chunk)
                continue

            if resp.status_code in (200, 201):
                data = resp.json() if resp.text else {}
                offered = {o.get("listingId"): o.get("offerId") for o in data.get("offers", [])}
                for iid in chunk:
                    if iid in offered:
                        results.append({"item_id": iid, "status": "sent", "offer_id": offered[iid]})
                    else:
                        results.append({"item_id": iid, "status": "sent"})
            elif resp.status_code in (401, 403):
                err = f"HTTP {resp.status_code} — re-consent required for sell.marketing"
                results.extend({"item_id": iid, "status": "error", "error": err} for iid in chunk)
            else:
                err = _extract_error(resp)
                results.extend({"item_id": iid, "status": "error", "error": err} for iid in chunk)

    sent = sum(1 for r in results if r["status"] == "sent")
    errors = len(results) - sent
    if sent > 0:
        from app.db import metrics_db

        metrics_db.record_actions([r["item_id"] for r in results if r["status"] == "sent"], "send_offer")
    return {"total": len(item_ids), "sent": sent, "errors": errors, "results": results}


def _extract_error(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        errs = data.get("errors") or []
        if errs:
            return errs[0].get("message", f"HTTP {resp.status_code}")
    except Exception:
        pass
    return f"HTTP {resp.status_code}: {resp.text[:200]}"
