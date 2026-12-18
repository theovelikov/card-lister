"""FastAPI dependencies for user authentication and authorization."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request, status

from app.config import settings

logger = logging.getLogger(__name__)


@dataclass
class User:
    id: str
    email: str
    display_name: str | None = None
    avatar_url: str | None = None


_DEV_USER = User(
    id="dev-user",
    email="dev@local",
    display_name="Developer",
    avatar_url=None,
)


async def get_current_user(request: Request) -> User:
    """Extract and validate the current user from the request.

    In local_dev mode, returns a hardcoded developer user.
    In production, decodes a Supabase JWT from the Authorization header.
    """
    if settings.local_dev:
        return _DEV_USER

    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header",
        )

    token = auth_header.removeprefix("Bearer ").strip()

    try:
        payload = jwt.decode(
            token,
            settings.supabase_jwt_secret,
            algorithms=["HS256"],
            options={"verify_aud": False},
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
        )
    except jwt.InvalidTokenError as exc:
        logger.warning("JWT decode failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )

    user_id = payload.get("sub")
    email = payload.get("email")
    if not user_id or not email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing required claims",
        )

    return User(
        id=user_id,
        email=email,
        display_name=payload.get("user_metadata", {}).get("display_name"),
        avatar_url=payload.get("user_metadata", {}).get("avatar_url"),
    )


async def get_optional_user(request: Request) -> User | None:
    """Same as get_current_user but returns None instead of raising 401."""
    try:
        return await get_current_user(request)
    except HTTPException:
        return None


async def require_subscription(
    user: User = Depends(get_current_user),
) -> User:
    """Verify the user has an active subscription.

    In local_dev mode, always passes. In production, queries the
    subscriptions table for an active or trialing status.
    """
    if settings.local_dev:
        return user

    from app.db.user_db import get_pool

    pool = await get_pool()
    row = await pool.fetchrow(
        "SELECT status FROM subscriptions WHERE user_id = $1",
        user.id,
    )

    if not row or row["status"] not in ("active", "trialing"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="subscription_required",
        )

    return user
