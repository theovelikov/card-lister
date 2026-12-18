"""Billing and subscription management endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.auth.dependencies import User, get_current_user
from app.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/billing", tags=["billing"])


class UrlResponse(BaseModel):
    url: str


class BillingStatusResponse(BaseModel):
    status: str
    trial_end: str | None = None
    current_period_end: str | None = None
    stripe_customer_id: str | None = None


@router.post("/create-checkout", response_model=UrlResponse)
async def create_checkout(user: User = Depends(get_current_user)):
    """Create a Stripe Checkout Session and return the URL."""
    if settings.local_dev:
        raise HTTPException(
            status_code=400,
            detail="Stripe billing is not available in local dev mode",
        )

    from app.services.stripe_service import create_checkout_session

    url = await create_checkout_session(user.id, user.email)
    return UrlResponse(url=url)


@router.post("/portal", response_model=UrlResponse)
async def billing_portal(user: User = Depends(get_current_user)):
    """Create a Stripe Customer Portal session and return the URL."""
    if settings.local_dev:
        raise HTTPException(
            status_code=400,
            detail="Stripe billing is not available in local dev mode",
        )

    from app.db.user_db import get_pool

    pool = await get_pool()
    row = await pool.fetchrow(
        "SELECT stripe_customer_id FROM subscriptions WHERE user_id = $1",
        user.id,
    )
    if not row or not row["stripe_customer_id"]:
        raise HTTPException(
            status_code=404,
            detail="No Stripe customer found. Please subscribe first.",
        )

    from app.services.stripe_service import create_portal_session

    url = await create_portal_session(row["stripe_customer_id"])
    return UrlResponse(url=url)


@router.post("/webhook")
async def stripe_webhook(request: Request):
    """Handle incoming Stripe webhook events. No auth required."""
    payload = await request.body()
    sig_header = request.headers.get("Stripe-Signature", "")

    from app.services.stripe_service import handle_webhook_event

    try:
        await handle_webhook_event(payload, sig_header)
    except Exception as exc:
        logger.error("Webhook processing error: %s", exc)
        raise HTTPException(status_code=400, detail="Webhook error")

    return {"status": "ok"}


@router.get("/status", response_model=BillingStatusResponse)
async def billing_status(user: User = Depends(get_current_user)):
    """Return the current subscription status for the user."""
    if settings.local_dev:
        return BillingStatusResponse(status="active")

    from app.db.user_db import get_pool

    pool = await get_pool()
    row = await pool.fetchrow(
        """
        SELECT status, trial_end, current_period_end, stripe_customer_id
        FROM subscriptions
        WHERE user_id = $1
        """,
        user.id,
    )

    if not row:
        return BillingStatusResponse(status="inactive")

    return BillingStatusResponse(
        status=row["status"],
        trial_end=row["trial_end"].isoformat() if row["trial_end"] else None,
        current_period_end=(row["current_period_end"].isoformat() if row["current_period_end"] else None),
        stripe_customer_id=row["stripe_customer_id"],
    )
