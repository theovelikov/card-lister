"""Async PostgreSQL connection pool for user / SaaS data."""

from __future__ import annotations

import logging

import asyncpg

from app.config import settings

logger = logging.getLogger(__name__)

_pool: asyncpg.Pool | None = None


async def init_pool() -> None:
    """Create the asyncpg connection pool.

    Skips entirely when running in local_dev mode.
    """
    global _pool
    if settings.local_dev:
        logger.info("local_dev=True — skipping Postgres pool init")
        return

    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is required when local_dev is False")

    _pool = await asyncpg.create_pool(
        dsn=settings.database_url,
        min_size=2,
        max_size=10,
    )
    logger.info("Postgres connection pool created")


async def close_pool() -> None:
    """Close the connection pool if it exists."""
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
        logger.info("Postgres connection pool closed")


async def get_pool() -> asyncpg.Pool:
    """Return the pool, raising if not initialized."""
    if _pool is None:
        raise RuntimeError("Postgres pool is not initialized. Did you forget to call init_pool() or is local_dev=True?")
    return _pool


async def init_tables() -> None:
    """Create all user / SaaS tables if they don't exist."""
    if settings.local_dev:
        return

    pool = await get_pool()

    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id UUID PRIMARY KEY,
                email TEXT NOT NULL,
                display_name TEXT,
                avatar_url TEXT,
                created_at TIMESTAMPTZ DEFAULT now(),
                updated_at TIMESTAMPTZ DEFAULT now()
            );

            CREATE TABLE IF NOT EXISTS subscriptions (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id UUID UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                stripe_customer_id TEXT UNIQUE,
                stripe_subscription_id TEXT UNIQUE,
                status TEXT NOT NULL DEFAULT 'inactive',
                trial_end TIMESTAMPTZ,
                current_period_end TIMESTAMPTZ,
                created_at TIMESTAMPTZ DEFAULT now(),
                updated_at TIMESTAMPTZ DEFAULT now()
            );

            CREATE TABLE IF NOT EXISTS ebay_connections (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id UUID UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                access_token TEXT NOT NULL,
                refresh_token TEXT,
                expires_at TIMESTAMPTZ,
                username TEXT,
                use_sandbox BOOLEAN DEFAULT TRUE,
                policies_json JSONB,
                created_at TIMESTAMPTZ DEFAULT now(),
                updated_at TIMESTAMPTZ DEFAULT now()
            );

            CREATE TABLE IF NOT EXISTS user_preferences (
                user_id UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                settings_json JSONB,
                theme TEXT DEFAULT 'system',
                updated_at TIMESTAMPTZ DEFAULT now()
            );

            CREATE TABLE IF NOT EXISTS upload_sessions (
                id TEXT NOT NULL,
                user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                language TEXT DEFAULT 'en',
                mode TEXT DEFAULT 'front-back',
                card_count INTEGER DEFAULT 0,
                identified_count INTEGER DEFAULT 0,
                duration_ms INTEGER,
                settings_json JSONB,
                export_history_json JSONB,
                listed_platforms JSONB,
                last_published_scheduled_time TIMESTAMPTZ,
                fully_published_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ DEFAULT now(),
                updated_at TIMESTAMPTZ DEFAULT now(),
                PRIMARY KEY (id, user_id)
            );

            CREATE TABLE IF NOT EXISTS cards (
                id TEXT NOT NULL,
                upload_session_id TEXT NOT NULL,
                user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                status TEXT NOT NULL DEFAULT 'pending',
                preview_url TEXT,
                back_preview_url TEXT,
                result_json JSONB,
                listing_json JSONB,
                storage_json JSONB,
                sort_order INTEGER DEFAULT 0,
                created_at TIMESTAMPTZ DEFAULT now(),
                PRIMARY KEY (id, user_id)
            );

            CREATE INDEX IF NOT EXISTS idx_upload_sessions_user
                ON upload_sessions(user_id, updated_at DESC);

            CREATE INDEX IF NOT EXISTS idx_cards_upload_session
                ON cards(upload_session_id, user_id);
        """)

    logger.info("User/SaaS database tables initialized")
