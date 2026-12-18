"""Stripe integration for subscription billing."""

from __future__ import annotations

import asyncio
import logging

import stripe

from app.config import settings

logger = logging.getLogger(__name__)


def _configure_stripe() -> None:
    stripe.api_key = settings.stripe_secret_key


async def create_checkout_session(user_id: str, email: str) -> str:
    """Create a Stripe Checkout Session with a 7-day trial and return the URL."""
    return await asyncio.to_thread(_create_checkout_session, user_id, email)


def _create_checkout_session(user_id: str, email: str) -> str:
    _configure_stripe()

    frontend_url = settings.cors_origins[0] if settings.cors_origins else "http://localhost:5173"

    session = stripe.checkout.Session.create(
        mode="subscription",
        customer_email=email,
        line_items=[{"price": settings.stripe_price_id, "quantity": 1}],
        subscription_data={
            "trial_period_days": 7,
            "metadata": {"user_id": user_id},
        },
        metadata={"user_id": user_id},
        success_url=f"{frontend_url}/settings?checkout=success",
        cancel_url=f"{frontend_url}/settings?checkout=cancel",
    )

    return session.url


async def create_portal_session(stripe_customer_id: str) -> str:
    """Create a Stripe Customer Portal session and return the URL."""
    return await asyncio.to_thread(_create_portal_session, stripe_customer_id)


def _create_portal_session(stripe_customer_id: str) -> str:
    _configure_stripe()

    frontend_url = settings.cors_origins[0] if settings.cors_origins else "http://localhost:5173"

    session = stripe.billing_portal.Session.create(
        customer=stripe_customer_id,
        return_url=f"{frontend_url}/settings",
    )

    return session.url


async def handle_webhook_event(payload: bytes, sig_header: str) -> None:
    """Verify and process a Stripe webhook event."""
    _configure_stripe()

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, settings.stripe_webhook_secret)
    except stripe.error.SignatureVerificationError:
        logger.warning("Stripe webhook signature verification failed")
        raise
    except Exception as exc:
        logger.error("Stripe webhook error: %s", exc)
        raise

    event_type = event["type"]
    data_obj = event["data"]["object"]

    logger.info("Processing Stripe event: %s", event_type)

    from app.db.user_db import get_pool

    pool = await get_pool()

    if event_type == "checkout.session.completed":
        user_id = data_obj.get("metadata", {}).get("user_id")
        customer_id = data_obj.get("customer")
        subscription_id = data_obj.get("subscription")

        if user_id and customer_id:
            await pool.execute(
                """
                UPDATE subscriptions
                SET stripe_customer_id = $1,
                    stripe_subscription_id = $2,
                    status = 'trialing',
                    updated_at = now()
                WHERE user_id = $3
                """,
                customer_id,
                subscription_id,
                user_id,
            )
            logger.info(
                "Checkout completed for user %s, customer %s",
                user_id,
                customer_id,
            )

    elif event_type == "customer.subscription.updated":
        subscription_id = data_obj.get("id")
        sub_status = data_obj.get("status", "active")
        trial_end = data_obj.get("trial_end")
        current_period_end = data_obj.get("current_period_end")

        # Convert Unix timestamps to SQL-friendly format
        trial_end_sql = f"to_timestamp({trial_end})" if trial_end else "NULL"
        period_end_sql = f"to_timestamp({current_period_end})" if current_period_end else "NULL"

        await pool.execute(
            f"""
            UPDATE subscriptions
            SET status = $1,
                trial_end = {trial_end_sql},
                current_period_end = {period_end_sql},
                updated_at = now()
            WHERE stripe_subscription_id = $2
            """,
            sub_status,
            subscription_id,
        )
        logger.info(
            "Subscription %s updated to status=%s",
            subscription_id,
            sub_status,
        )

    elif event_type == "customer.subscription.deleted":
        subscription_id = data_obj.get("id")
        await pool.execute(
            """
            UPDATE subscriptions
            SET status = 'canceled', updated_at = now()
            WHERE stripe_subscription_id = $1
            """,
            subscription_id,
        )
        logger.info("Subscription %s canceled", subscription_id)

    elif event_type == "invoice.paid":
        subscription_id = data_obj.get("subscription")
        if subscription_id:
            await pool.execute(
                """
                UPDATE subscriptions
                SET status = 'active', updated_at = now()
                WHERE stripe_subscription_id = $1
                """,
                subscription_id,
            )
            logger.info("Invoice paid for subscription %s", subscription_id)

    elif event_type == "invoice.payment_failed":
        subscription_id = data_obj.get("subscription")
        if subscription_id:
            await pool.execute(
                """
                UPDATE subscriptions
                SET status = 'past_due', updated_at = now()
                WHERE stripe_subscription_id = $1
                """,
                subscription_id,
            )
            logger.warning("Payment failed for subscription %s", subscription_id)

    else:
        logger.debug("Unhandled Stripe event type: %s", event_type)
