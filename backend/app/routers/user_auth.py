"""User authentication sync endpoint."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.auth.dependencies import User, get_current_user
from app.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["user-auth"])


class SyncRequest(BaseModel):
    display_name: str | None = None
    avatar_url: str | None = None


class SyncResponse(BaseModel):
    id: str
    email: str
    display_name: str | None = None
    avatar_url: str | None = None
    subscription_status: str = "inactive"


@router.post("/sync", response_model=SyncResponse)
async def sync_user(
    body: SyncRequest,
    user: User = Depends(get_current_user),
):
    """Upsert the authenticated user into the users table.

    In local_dev mode, returns a synthetic success response.
    """
    display_name = body.display_name or user.display_name
    avatar_url = body.avatar_url or user.avatar_url

    if settings.local_dev:
        return SyncResponse(
            id=user.id,
            email=user.email,
            display_name=display_name,
            avatar_url=avatar_url,
            subscription_status="active",
        )

    from app.db.user_db import get_pool

    pool = await get_pool()

    async with pool.acquire() as conn:
        # Upsert user
        await conn.execute(
            """
            INSERT INTO users (id, email, display_name, avatar_url, updated_at)
            VALUES ($1, $2, $3, $4, now())
            ON CONFLICT (id) DO UPDATE
                SET email = EXCLUDED.email,
                    display_name = EXCLUDED.display_name,
                    avatar_url = EXCLUDED.avatar_url,
                    updated_at = now()
            """,
            user.id,
            user.email,
            display_name,
            avatar_url,
        )

        # Ensure a subscription row exists
        await conn.execute(
            """
            INSERT INTO subscriptions (user_id, status)
            VALUES ($1, 'inactive')
            ON CONFLICT (user_id) DO NOTHING
            """,
            user.id,
        )

        # Fetch subscription status
        row = await conn.fetchrow(
            "SELECT status FROM subscriptions WHERE user_id = $1",
            user.id,
        )
        sub_status = row["status"] if row else "inactive"

    return SyncResponse(
        id=user.id,
        email=user.email,
        display_name=display_name,
        avatar_url=avatar_url,
        subscription_status=sub_status,
    )
