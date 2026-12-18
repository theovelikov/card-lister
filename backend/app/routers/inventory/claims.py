"""Shipping-insurance claim endpoints.

Surfaces refunded orders still inside their filing window, prepares a proof-of-
value packet, and tracks the reason (loss/damage) and outcome the user records.
Filing itself is a manual portal action — no endpoint submits a claim.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.db import claims_db
from app.services import shipcover_claims

logger = logging.getLogger(__name__)
router = APIRouter()

_ALLOWED_STATUSES = claims_db.USER_STATUSES | {"eligible"}


@router.get("/claims/shipcover")
async def get_shipcover_claims():
    """List all tracked ShipCover claims, deadline-ascending, with urgency flags."""
    return await asyncio.to_thread(shipcover_claims.list_claims)


@router.post("/claims/shipcover/sync")
async def sync_shipcover_claims(days: int = 120):
    """Rebuild claim candidates from synced orders + eBay tracking."""
    try:
        result = await shipcover_claims.sync_claims(days=days)
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    return result


@router.get("/claims/shipcover/{order_id}/packet")
async def get_shipcover_packet(order_id: str):
    """Proof-of-value packet for one claim (copy-paste into the ShipCover form)."""
    packet = await asyncio.to_thread(shipcover_claims.build_packet, order_id)
    if packet is None:
        raise HTTPException(404, f"No claim/order found for {order_id}")
    return packet


class ClaimStatusRequest(BaseModel):
    status: str
    payout_amount: float | None = None
    notes: str | None = None


@router.post("/claims/shipcover/{order_id}/status")
async def set_shipcover_status(order_id: str, body: ClaimStatusRequest):
    """Record a user outcome on a claim: filed / paid / denied / dismissed."""
    if body.status not in _ALLOWED_STATUSES:
        raise HTTPException(400, f"status must be one of {sorted(_ALLOWED_STATUSES)}")
    ok = await asyncio.to_thread(
        claims_db.set_claim_status,
        order_id,
        body.status,
        payout_amount=body.payout_amount,
        notes=body.notes,
    )
    if not ok:
        raise HTTPException(404, f"No claim found for {order_id}")
    return {"status": "ok"}


class ClaimReasonRequest(BaseModel):
    reason: str


@router.put("/claims/shipcover/{order_id}/reason")
async def set_shipcover_reason(order_id: str, body: ClaimReasonRequest):
    """Set what went wrong (loss/damage); re-derives the claim's filing window."""
    if body.reason not in shipcover_claims.REASONS:
        raise HTTPException(400, f"reason must be one of {sorted(shipcover_claims.REASONS)}")
    ok = await asyncio.to_thread(shipcover_claims.set_reason, order_id, body.reason)
    if not ok:
        raise HTTPException(404, f"No claim found for {order_id}")
    return {"status": "ok"}


# --- Claimant info (name + PayPal email used by the claim forms) ---


class ClaimantRequest(BaseModel):
    first_name: str = ""
    last_name: str = ""
    paypal_email: str = ""
    ebay_username: str = ""


@router.get("/claims/claimant")
async def get_claimant():
    return await asyncio.to_thread(shipcover_claims.get_claimant)


@router.put("/claims/claimant")
async def put_claimant(body: ClaimantRequest):
    return await asyncio.to_thread(shipcover_claims.save_claimant, body.model_dump())


# --- Browser-extension autofill bridge ---


@router.post("/claims/shipcover/{order_id}/arm-autofill")
async def arm_autofill(order_id: str):
    """Mark this claim as the one the browser extension should autofill next."""
    ok = await asyncio.to_thread(shipcover_claims.arm_autofill, order_id)
    if not ok:
        raise HTTPException(404, f"No claim found for {order_id}")
    return {"status": "ok"}


@router.get("/claims/autofill/active")
async def active_autofill():
    """Field map for the armed claim — polled by the Chrome extension on the portal.

    Returns ``{"armed": false}`` when nothing is queued so the extension can no-op.
    """
    data = await asyncio.to_thread(shipcover_claims.get_active_autofill)
    if data is None:
        return {"armed": False}
    return {"armed": True, **data}
