"""Upload sessions data access layer.

Abstracts SQLite (local_dev) and Postgres (production) storage behind
a unified async interface. The router delegates all data operations here.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.config import DATA_DIR, settings
from app.db import base

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------


def _json_dumps(v: Any) -> str | None:
    if v is None:
        return None
    return json.dumps(v)


def _json_loads(v: str | None) -> Any:
    if v is None:
        return None
    try:
        return json.loads(v)
    except (json.JSONDecodeError, TypeError):
        return None


# ---------------------------------------------------------------------------
# SQLite backend (local_dev)
# ---------------------------------------------------------------------------

_SQLITE_DIR = DATA_DIR
_SQLITE_PATH = _SQLITE_DIR / "upload_sessions.db"
_sqlite_initialized = False


def _get_sqlite_conn() -> sqlite3.Connection:
    return base.connect(_SQLITE_PATH)


def _init_sqlite() -> None:
    global _sqlite_initialized
    if _sqlite_initialized:
        return
    conn = _get_sqlite_conn()
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS upload_sessions (
                id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                language TEXT DEFAULT 'en',
                mode TEXT DEFAULT 'front-back',
                card_count INTEGER DEFAULT 0,
                identified_count INTEGER DEFAULT 0,
                duration_ms INTEGER,
                settings_json TEXT,
                export_history_json TEXT,
                listed_platforms TEXT,
                last_published_scheduled_time TEXT,
                fully_published_at TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (id, user_id)
            );

            CREATE TABLE IF NOT EXISTS cards (
                id TEXT NOT NULL,
                upload_session_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                preview_url TEXT,
                back_preview_url TEXT,
                result_json TEXT,
                listing_json TEXT,
                storage_json TEXT,
                sort_order INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (id, user_id)
            );

            CREATE INDEX IF NOT EXISTS idx_upload_sessions_user
                ON upload_sessions(user_id, updated_at DESC);

            CREATE INDEX IF NOT EXISTS idx_cards_upload_session
                ON cards(upload_session_id, user_id);
        """)
        conn.commit()
    finally:
        conn.close()
    _sqlite_initialized = True


def _row_to_session(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    for key in ("settings_json", "export_history_json", "listed_platforms"):
        d[key] = _json_loads(d.get(key))
    return d


def _row_to_card(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    for key in ("result_json", "listing_json", "storage_json"):
        d[key] = _json_loads(d.get(key))
    return d


# ---------------------------------------------------------------------------
# Postgres helpers
# ---------------------------------------------------------------------------


def _pg_row_to_dict(row) -> dict[str, Any]:
    """Convert an asyncpg Record to a plain dict, serialising datetimes."""
    d = dict(row)
    for k, v in d.items():
        if isinstance(v, datetime):
            d[k] = v.isoformat()
    return d


# ---------------------------------------------------------------------------
# Repository functions
# ---------------------------------------------------------------------------


async def list_sessions(user_id: str, offset: int = 0, limit: int = 20) -> dict[str, Any]:
    """List upload sessions with preview cards."""
    if settings.local_dev:
        _init_sqlite()
        conn = _get_sqlite_conn()
        try:
            rows = conn.execute(
                """
                SELECT * FROM upload_sessions
                WHERE user_id = ?
                ORDER BY updated_at DESC
                LIMIT ? OFFSET ?
                """,
                (user_id, limit + 1, offset),
            ).fetchall()
            has_more = len(rows) > limit
            sessions = [_row_to_session(r) for r in rows[:limit]]

            for s in sessions:
                card_rows = conn.execute(
                    """
                    SELECT * FROM cards
                    WHERE upload_session_id = ? AND user_id = ?
                    AND status != 'pending'
                    ORDER BY sort_order
                    LIMIT 5
                    """,
                    (s["id"], user_id),
                ).fetchall()
                previews = []
                for cr in card_rows:
                    cd = _row_to_card(cr)
                    rj = cd.get("result_json") or {}
                    previews.append(
                        {
                            "image_url": rj.get("image_url"),
                            "market_price": rj.get("market_price"),
                        }
                    )
                s["preview_cards"] = previews

            return {"sessions": sessions, "has_more": has_more}
        finally:
            conn.close()

    # --- Postgres ---
    from app.db.user_db import get_pool

    pool = await get_pool()
    rows = await pool.fetch(
        """
        SELECT * FROM upload_sessions
        WHERE user_id = $1
        ORDER BY updated_at DESC
        LIMIT $2 OFFSET $3
        """,
        user_id,
        limit + 1,
        offset,
    )
    has_more = len(rows) > limit
    sessions = [_pg_row_to_dict(r) for r in rows[:limit]]

    for s in sessions:
        card_rows = await pool.fetch(
            """
            SELECT * FROM cards
            WHERE upload_session_id = $1 AND user_id = $2
            AND status != 'pending'
            ORDER BY sort_order
            LIMIT 5
            """,
            s["id"],
            user_id,
        )
        previews = []
        for cr in card_rows:
            cd = _pg_row_to_dict(cr)
            rj = cd.get("result_json") or {}
            previews.append(
                {
                    "image_url": rj.get("image_url"),
                    "market_price": rj.get("market_price"),
                }
            )
        s["preview_cards"] = previews

    return {"sessions": sessions, "has_more": has_more}


async def get_session(session_id: str, user_id: str) -> dict[str, Any] | None:
    """Get a full session with all its cards. Returns None if not found."""
    if settings.local_dev:
        _init_sqlite()
        conn = _get_sqlite_conn()
        try:
            row = conn.execute(
                "SELECT * FROM upload_sessions WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            ).fetchone()
            if not row:
                return None
            session = _row_to_session(row)

            card_rows = conn.execute(
                """
                SELECT * FROM cards
                WHERE upload_session_id = ? AND user_id = ?
                ORDER BY sort_order
                """,
                (session_id, user_id),
            ).fetchall()
            session["cards"] = [_row_to_card(cr) for cr in card_rows]
            return session
        finally:
            conn.close()

    # --- Postgres ---
    from app.db.user_db import get_pool

    pool = await get_pool()
    row = await pool.fetchrow(
        "SELECT * FROM upload_sessions WHERE id = $1 AND user_id = $2",
        session_id,
        user_id,
    )
    if not row:
        return None
    session = _pg_row_to_dict(row)

    card_rows = await pool.fetch(
        """
        SELECT * FROM cards
        WHERE upload_session_id = $1 AND user_id = $2
        ORDER BY sort_order
        """,
        session_id,
        user_id,
    )
    session["cards"] = [_pg_row_to_dict(cr) for cr in card_rows]
    return session


async def create_session(
    user_id: str,
    *,
    id: str,
    name: str,
    language: str,
    mode: str,
    settings_json: dict | None = None,
    duration_ms: int | None = None,
) -> dict[str, Any]:
    """Create a new upload session. Returns the created session dict."""
    now = datetime.now(UTC).isoformat()

    if settings.local_dev:
        _init_sqlite()
        conn = _get_sqlite_conn()
        try:
            conn.execute(
                """
                INSERT INTO upload_sessions
                    (id, user_id, name, language, mode, settings_json, duration_ms, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (id, user_id, name, language, mode, _json_dumps(settings_json), duration_ms, now, now),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM upload_sessions WHERE id = ? AND user_id = ?",
                (id, user_id),
            ).fetchone()
            return _row_to_session(row)
        finally:
            conn.close()

    # --- Postgres ---
    from app.db.user_db import get_pool

    pool = await get_pool()
    await pool.execute(
        """
        INSERT INTO upload_sessions
            (id, user_id, name, language, mode, settings_json, duration_ms, created_at, updated_at)
        VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, now(), now())
        """,
        id,
        user_id,
        name,
        language,
        mode,
        _json_dumps(settings_json),
        duration_ms,
    )
    row = await pool.fetchrow(
        "SELECT * FROM upload_sessions WHERE id = $1 AND user_id = $2",
        id,
        user_id,
    )
    return _pg_row_to_dict(row)


async def update_session(session_id: str, user_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    """Partially update a session. Returns updated session or None if not found."""
    # Serialize JSON fields
    for key in ("settings_json", "export_history_json", "listed_platforms"):
        if key in updates:
            updates[key] = _json_dumps(updates[key])

    if settings.local_dev:
        _init_sqlite()
        conn = _get_sqlite_conn()
        try:
            set_parts = [f"{k} = ?" for k in updates]
            set_parts.append("updated_at = ?")
            values = list(updates.values())
            values.append(datetime.now(UTC).isoformat())
            values.extend([session_id, user_id])

            sql = f"UPDATE upload_sessions SET {', '.join(set_parts)} WHERE id = ? AND user_id = ?"
            cur = conn.execute(sql, values)
            conn.commit()
            if cur.rowcount == 0:
                return None

            row = conn.execute(
                "SELECT * FROM upload_sessions WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            ).fetchone()
            return _row_to_session(row)
        finally:
            conn.close()

    # --- Postgres ---
    from app.db.user_db import get_pool

    pool = await get_pool()
    set_parts_pg: list[str] = []
    values_pg: list[Any] = []
    idx = 1
    for k, v in updates.items():
        if k in ("settings_json", "export_history_json", "listed_platforms"):
            set_parts_pg.append(f"{k} = ${idx}::jsonb")
        else:
            set_parts_pg.append(f"{k} = ${idx}")
        values_pg.append(v)
        idx += 1
    set_parts_pg.append("updated_at = now()")
    values_pg.extend([session_id, user_id])

    sql = f"UPDATE upload_sessions SET {', '.join(set_parts_pg)} WHERE id = ${idx} AND user_id = ${idx + 1}"
    result = await pool.execute(sql, *values_pg)
    if result == "UPDATE 0":
        return None

    row = await pool.fetchrow(
        "SELECT * FROM upload_sessions WHERE id = $1 AND user_id = $2",
        session_id,
        user_id,
    )
    return _pg_row_to_dict(row)


async def delete_session(session_id: str, user_id: str) -> bool:
    """Delete a session and its cards. Returns True if found and deleted."""
    if settings.local_dev:
        _init_sqlite()
        conn = _get_sqlite_conn()
        try:
            conn.execute(
                "DELETE FROM cards WHERE upload_session_id = ? AND user_id = ?",
                (session_id, user_id),
            )
            cur = conn.execute(
                "DELETE FROM upload_sessions WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    # --- Postgres ---
    from app.db.user_db import get_pool

    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM cards WHERE upload_session_id = $1 AND user_id = $2",
            session_id,
            user_id,
        )
        result = await conn.execute(
            "DELETE FROM upload_sessions WHERE id = $1 AND user_id = $2",
            session_id,
            user_id,
        )
    return result != "DELETE 0"


async def add_cards(session_id: str, user_id: str, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Batch-add cards to a session. Raises ValueError if session not found."""
    if settings.local_dev:
        _init_sqlite()
        conn = _get_sqlite_conn()
        try:
            sess = conn.execute(
                "SELECT id FROM upload_sessions WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            ).fetchone()
            if not sess:
                raise ValueError("Session not found")

            now = datetime.now(UTC).isoformat()
            for card in cards:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO cards
                        (id, upload_session_id, user_id, status,
                         preview_url, back_preview_url, result_json,
                         listing_json, storage_json, sort_order, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        card["id"],
                        session_id,
                        user_id,
                        card.get("status", "pending"),
                        card.get("preview_url"),
                        card.get("back_preview_url"),
                        _json_dumps(card.get("result_json")),
                        _json_dumps(card.get("listing_json")),
                        _json_dumps(card.get("storage_json")),
                        card.get("sort_order", 0),
                        now,
                    ),
                )
            conn.commit()

            placeholders = ",".join("?" for _ in cards)
            card_ids = [c["id"] for c in cards]
            rows = conn.execute(
                f"""
                SELECT * FROM cards
                WHERE id IN ({placeholders}) AND user_id = ?
                ORDER BY sort_order
                """,
                [*card_ids, user_id],
            ).fetchall()
            return [_row_to_card(r) for r in rows]
        finally:
            conn.close()

    # --- Postgres ---
    from app.db.user_db import get_pool

    pool = await get_pool()
    sess = await pool.fetchrow(
        "SELECT id FROM upload_sessions WHERE id = $1 AND user_id = $2",
        session_id,
        user_id,
    )
    if not sess:
        raise ValueError("Session not found")

    async with pool.acquire() as conn:
        for card in cards:
            await conn.execute(
                """
                INSERT INTO cards
                    (id, upload_session_id, user_id, status,
                     preview_url, back_preview_url, result_json,
                     listing_json, storage_json, sort_order, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8::jsonb, $9::jsonb, $10, now())
                ON CONFLICT (id, user_id) DO UPDATE
                    SET status = EXCLUDED.status,
                        preview_url = EXCLUDED.preview_url,
                        back_preview_url = EXCLUDED.back_preview_url,
                        result_json = EXCLUDED.result_json,
                        listing_json = EXCLUDED.listing_json,
                        storage_json = EXCLUDED.storage_json,
                        sort_order = EXCLUDED.sort_order
                """,
                card["id"],
                session_id,
                user_id,
                card.get("status", "pending"),
                card.get("preview_url"),
                card.get("back_preview_url"),
                _json_dumps(card.get("result_json")),
                _json_dumps(card.get("listing_json")),
                _json_dumps(card.get("storage_json")),
                card.get("sort_order", 0),
            )

    card_ids = [c["id"] for c in cards]
    rows = await pool.fetch(
        """
        SELECT * FROM cards
        WHERE upload_session_id = $1 AND user_id = $2
        AND id = ANY($3::text[])
        ORDER BY sort_order
        """,
        session_id,
        user_id,
        card_ids,
    )
    return [_pg_row_to_dict(r) for r in rows]


async def update_card(session_id: str, card_id: str, user_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    """Update a single card. Returns updated card or None if not found."""
    for key in ("result_json", "listing_json", "storage_json"):
        if key in updates:
            updates[key] = _json_dumps(updates[key])

    if settings.local_dev:
        _init_sqlite()
        conn = _get_sqlite_conn()
        try:
            set_parts = [f"{k} = ?" for k in updates]
            values = list(updates.values())
            values.extend([card_id, user_id, session_id])

            sql = f"UPDATE cards SET {', '.join(set_parts)} WHERE id = ? AND user_id = ? AND upload_session_id = ?"
            cur = conn.execute(sql, values)
            conn.commit()
            if cur.rowcount == 0:
                return None

            row = conn.execute(
                "SELECT * FROM cards WHERE id = ? AND user_id = ?",
                (card_id, user_id),
            ).fetchone()
            return _row_to_card(row)
        finally:
            conn.close()

    # --- Postgres ---
    from app.db.user_db import get_pool

    pool = await get_pool()
    set_parts_pg: list[str] = []
    values_pg: list[Any] = []
    idx = 1
    for k, v in updates.items():
        if k in ("result_json", "listing_json", "storage_json"):
            set_parts_pg.append(f"{k} = ${idx}::jsonb")
        else:
            set_parts_pg.append(f"{k} = ${idx}")
        values_pg.append(v)
        idx += 1
    values_pg.extend([card_id, user_id, session_id])

    sql = (
        f"UPDATE cards SET {', '.join(set_parts_pg)} "
        f"WHERE id = ${idx} AND user_id = ${idx + 1} AND upload_session_id = ${idx + 2}"
    )
    result = await pool.execute(sql, *values_pg)
    if result == "UPDATE 0":
        return None

    row = await pool.fetchrow(
        "SELECT * FROM cards WHERE id = $1 AND user_id = $2",
        card_id,
        user_id,
    )
    return _pg_row_to_dict(row)


async def bulk_update_cards(
    session_id: str, card_ids: list[str], user_id: str, updates: dict[str, Any]
) -> list[dict[str, Any]]:
    """Bulk update multiple cards. Returns updated cards."""
    for key in ("result_json", "listing_json", "storage_json"):
        if key in updates:
            updates[key] = _json_dumps(updates[key])

    if settings.local_dev:
        _init_sqlite()
        conn = _get_sqlite_conn()
        try:
            set_parts = [f"{k} = ?" for k in updates]
            placeholders = ",".join("?" for _ in card_ids)
            values = list(updates.values())
            values.extend(card_ids)
            values.extend([user_id, session_id])

            sql = (
                f"UPDATE cards SET {', '.join(set_parts)} "
                f"WHERE id IN ({placeholders}) AND user_id = ? AND upload_session_id = ?"
            )
            conn.execute(sql, values)
            conn.commit()

            rows = conn.execute(
                f"""
                SELECT * FROM cards
                WHERE id IN ({placeholders}) AND user_id = ?
                ORDER BY sort_order
                """,
                [*card_ids, user_id],
            ).fetchall()
            return [_row_to_card(r) for r in rows]
        finally:
            conn.close()

    # --- Postgres ---
    from app.db.user_db import get_pool

    pool = await get_pool()
    set_parts_pg: list[str] = []
    values_pg: list[Any] = []
    idx = 1
    for k, v in updates.items():
        if k in ("result_json", "listing_json", "storage_json"):
            set_parts_pg.append(f"{k} = ${idx}::jsonb")
        else:
            set_parts_pg.append(f"{k} = ${idx}")
        values_pg.append(v)
        idx += 1
    values_pg.extend([card_ids, user_id, session_id])

    sql = (
        f"UPDATE cards SET {', '.join(set_parts_pg)} "
        f"WHERE id = ANY(${idx}::text[]) AND user_id = ${idx + 1} AND upload_session_id = ${idx + 2}"
    )
    await pool.execute(sql, *values_pg)

    rows = await pool.fetch(
        """
        SELECT * FROM cards
        WHERE id = ANY($1::text[]) AND user_id = $2
        ORDER BY sort_order
        """,
        card_ids,
        user_id,
    )
    return [_pg_row_to_dict(r) for r in rows]


async def delete_card(session_id: str, card_id: str, user_id: str) -> bool:
    """Delete a single card. Returns True if found and deleted."""
    if settings.local_dev:
        _init_sqlite()
        conn = _get_sqlite_conn()
        try:
            cur = conn.execute(
                "DELETE FROM cards WHERE id = ? AND user_id = ? AND upload_session_id = ?",
                (card_id, user_id, session_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    # --- Postgres ---
    from app.db.user_db import get_pool

    pool = await get_pool()
    result = await pool.execute(
        "DELETE FROM cards WHERE id = $1 AND user_id = $2 AND upload_session_id = $3",
        card_id,
        user_id,
        session_id,
    )
    return result != "DELETE 0"
