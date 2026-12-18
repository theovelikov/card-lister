"""In-app notification and Web Push endpoints."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.services import notifications

router = APIRouter(prefix="/api", tags=["notifications"])


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=1)
    auth: str = Field(min_length=1)


class PushSubscription(BaseModel):
    endpoint: str = Field(min_length=1)
    keys: PushKeys


class PushUnsubscribe(BaseModel):
    endpoint: str = Field(min_length=1)


@router.get("/notifications")
async def get_notifications(limit: int = Query(default=50, ge=1, le=200)):
    return await asyncio.to_thread(notifications.list_notifications, limit)


@router.post("/notifications/read-all")
async def read_all_notifications():
    updated = await asyncio.to_thread(notifications.mark_all_notifications_read)
    return {"status": "read", "updated": updated}


@router.post("/notifications/{notification_id}/read")
async def read_notification(notification_id: int):
    found = await asyncio.to_thread(notifications.mark_notification_read, notification_id)
    if not found:
        raise HTTPException(status_code=404, detail="Notification not found")
    return {"status": "read"}


@router.get("/push/vapid-public-key")
async def vapid_public_key():
    _, public_key = await asyncio.to_thread(notifications.get_vapid_keys)
    return {"public_key": public_key}


@router.post("/push/subscribe")
async def subscribe(body: PushSubscription, request: Request):
    await asyncio.to_thread(
        notifications.upsert_subscription,
        body.endpoint,
        body.keys.p256dh,
        body.keys.auth,
        request.headers.get("user-agent"),
    )
    return {"status": "subscribed"}


@router.post("/push/unsubscribe")
async def unsubscribe(body: PushUnsubscribe):
    removed = await asyncio.to_thread(notifications.delete_subscription, body.endpoint)
    return {"status": "unsubscribed", "removed": removed}


@router.post("/push/test")
async def test_push():
    sent = await notifications.send_alert(
        "push-test",
        "Web Push is working on this device.",
        title="Card Lister test",
        level="info",
        cooldown_hours=0,
    )
    if not sent:
        raise HTTPException(status_code=500, detail="Could not create test notification")
    return {"status": "sent"}
