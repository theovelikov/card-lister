from __future__ import annotations

import contextlib
import json
import sqlite3
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from typing import Any

from app.config import DATA_DIR
from app.db import base
from app.db.database import get_connection
from app.models.card import CardPrices

_SQLITE_DIR = DATA_DIR
_SQLITE_PATH = _SQLITE_DIR / "session_store.db"
_sqlite_initialized = False

# Session lifecycle. Stored in the ``status`` column only -- never in the data
# blob -- so a client save (which knows nothing about ingest) cannot clobber it.
# Reads inject it back into the blob; a NULL column means the session predates
# background ingest and is therefore finished.
SESSION_IDENTIFYING = "identifying"
SESSION_READY = "ready"
SESSION_FAILED = "failed"


def _count_errored(session: dict) -> int:
    return sum(1 for c in session.get("cards", []) if c.get("status") == "error")


def _carry_ingest_markers(incoming: dict, prior: dict) -> dict:
    """Keep a card's scan indices when the writer doesn't know about them.

    ``update_card`` replaces a card wholesale, and its callers rebuild the card
    from the client's model -- which has no ``ingestFront``/``ingestBack``. Losing
    them severs the card from its uploaded scans, so the ingest job can no longer
    re-identify it and ``swap-sides`` skips it.
    """
    for marker in ("ingestFront", "ingestBack"):
        if not isinstance(incoming.get(marker), int) and isinstance(prior.get(marker), int):
            incoming[marker] = prior[marker]
    return incoming


def _progress_from_row(row: Any) -> dict[str, Any]:
    d = dict(row)
    total = d.get("card_count") or 0
    identified = d.get("identified_count") or 0
    errored = d.get("errored_count") or 0
    updated_at = d.get("updated_at")
    if isinstance(updated_at, datetime):
        updated_at = updated_at.isoformat()
    return {
        "status": d.get("status") or SESSION_READY,
        "total": total,
        "identified": identified,
        "errored": errored,
        "pending": max(0, total - identified - errored),
        "updatedAt": updated_at,
    }


def _identifying_row(row: Any) -> dict[str, Any]:
    d = dict(row)
    created_at = d.get("created_at")
    if isinstance(created_at, datetime):
        created_at = created_at.isoformat()
    return {
        "id": d["id"],
        "userId": d["user_id"],
        "name": d["name"],
        "createdAt": created_at,
        **_progress_from_row(row),
    }


def _build_summary(session: dict) -> dict:
    cards = session.get("cards", [])
    preview_cards: list[dict] = []
    for c in cards:
        if c.get("status") != "identified":
            continue
        result = c.get("result") or {}
        top_match = result.get("top_match") or {}
        card = top_match.get("card") or {}
        image_url = card.get("image_url_small", "")
        market_price = card.get("tcgplayer_price_market", 0) or 0
        if image_url:
            preview_cards.append(
                {
                    "id": c["id"],
                    "imageUrl": image_url,
                    "marketPrice": market_price,
                }
            )
    preview_cards.sort(key=lambda x: x["marketPrice"], reverse=True)
    preview_cards = preview_cards[:5]

    return {
        "name": session.get("name", ""),
        "cardCount": session.get("cardCount", 0),
        "identifiedCount": session.get("identifiedCount", 0),
        "listedPlatforms": session.get("listedPlatforms"),
        "lastPublishedScheduledTime": session.get("lastPublishedScheduledTime"),
        "sessionFullyPublishedAt": session.get("sessionFullyPublishedAt"),
        "previewCards": preview_cards,
    }


def _refresh_card_data(session_data: dict) -> dict:
    """Refresh card image URLs and TCGplayer price/link data from the card DB.

    Session data embeds full Card objects at save time. If the card DB's
    image URLs are later corrected (e.g. gap-fill fixes) or prices are
    re-synced, the session keeps the old values. This patches them on load.
    """
    cards = session_data.get("cards")
    if not cards:
        return session_data

    card_ids: set[str] = set()
    for c in cards:
        result = c.get("result")
        if not result:
            continue
        top = result.get("top_match", {}).get("card", {})
        if top.get("id"):
            card_ids.add(top["id"])
        for alt in result.get("alternatives", []):
            alt_card = alt.get("card", {})
            if alt_card.get("id"):
                card_ids.add(alt_card["id"])

    if not card_ids:
        return session_data

    try:
        conn = get_connection()
        try:
            ph = ",".join("?" for _ in card_ids)
            rows = conn.execute(
                f"""SELECT id, image_url_small, image_url_large, tcgplayer_url,
                           tcgplayer_price_market, tcgplayer_price_low,
                           tcgplayer_price_mid, tcgplayer_price_high,
                           tcgplayer_prices_json
                    FROM cards WHERE id IN ({ph})""",
                list(card_ids),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        return session_data

    row_map = {r["id"]: r for r in rows}
    if not row_map:
        return session_data

    prices_cache: dict[str, dict | None] = {}

    def _parsed_prices(row: sqlite3.Row) -> dict | None:
        cid = row["id"]
        if cid not in prices_cache:
            parsed = None
            if row["tcgplayer_prices_json"]:
                try:
                    parsed = CardPrices.from_tcgcsv(json.loads(row["tcgplayer_prices_json"])).model_dump()
                except Exception:
                    parsed = None
            prices_cache[cid] = parsed
        return prices_cache[cid]

    for c in cards:
        result = c.get("result")
        if not result:
            continue
        for match in [result.get("top_match"), *result.get("alternatives", [])]:
            if not match:
                continue
            card = match.get("card")
            if not card or not card.get("id"):
                continue
            row = row_map.get(card["id"])
            if row is None:
                continue
            card["image_url_small"] = row["image_url_small"]
            card["image_url_large"] = row["image_url_large"]
            card["tcgplayer_url"] = row["tcgplayer_url"]
            card["tcgplayer_price_market"] = row["tcgplayer_price_market"]
            card["tcgplayer_price_low"] = row["tcgplayer_price_low"]
            card["tcgplayer_price_mid"] = row["tcgplayer_price_mid"]
            card["tcgplayer_price_high"] = row["tcgplayer_price_high"]
            prices = _parsed_prices(row)
            if prices is not None:
                card["tcgplayer_prices"] = prices

    return session_data


class SessionStoreDB(ABC):
    @abstractmethod
    async def list_session_ids(self, user_id: str, platform: str | None) -> list[str]: ...

    @abstractmethod
    async def list_sessions(
        self,
        user_id: str,
        offset: int,
        limit: int,
        platform: str | None,
    ) -> tuple[list[dict[str, Any]], bool]: ...

    @abstractmethod
    async def get_last_published_time(self, user_id: str) -> str | None: ...

    @abstractmethod
    async def get_session(self, user_id: str, session_id: str) -> dict | None: ...

    @abstractmethod
    async def upsert_session(
        self,
        user_id: str,
        session_data: dict,
        summary: dict,
        status: str | None = None,
    ) -> None:
        """Full upsert. ``status=None`` preserves whatever status is stored --
        client saves never name one and must not demote an in-flight ingest."""
        ...

    @abstractmethod
    async def update_listed_platforms(
        self,
        user_id: str,
        session_id: str,
        platforms: list[str],
        mode: str,
    ) -> list[str] | None:
        """Atomically merge (``mode="add"``) or replace (``mode="set"``) the
        session's listed platforms in both the summary column and the data
        blob. Returns the final list, or None if the session doesn't exist."""
        ...

    @abstractmethod
    async def update_card(self, user_id: str, session_id: str, card_id: str, card: dict) -> bool:
        """Atomically replace one card in a stored session."""
        ...

    @abstractmethod
    async def set_status(self, user_id: str, session_id: str, status: str) -> bool:
        """Move a session between ``identifying``/``ready``/``failed``."""
        ...

    @abstractmethod
    async def get_progress(self, user_id: str, session_id: str) -> dict[str, Any] | None:
        """Cheap ingest progress read -- summary columns only, no blob parse."""
        ...

    @abstractmethod
    async def list_identifying(self, user_id: str | None = None) -> list[dict[str, Any]]:
        """Sessions still being identified. ``user_id=None`` spans all users
        (startup resume, which runs before any request context exists)."""
        ...

    @abstractmethod
    async def delete_session(self, user_id: str, session_id: str) -> bool: ...


# ---------------------------------------------------------------------------
# SQLite implementation
# ---------------------------------------------------------------------------


def _get_conn() -> sqlite3.Connection:
    return base.connect(_SQLITE_PATH, foreign_keys=False)


def _init_sqlite() -> None:
    global _sqlite_initialized
    if _sqlite_initialized:
        return
    conn = _get_conn()
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS session_store (
                id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                card_count INTEGER DEFAULT 0,
                identified_count INTEGER DEFAULT 0,
                listed_platforms TEXT,
                last_published_scheduled_time TEXT,
                fully_published_at TEXT,
                preview_cards TEXT,
                data TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (id, user_id)
            );

            CREATE INDEX IF NOT EXISTS idx_session_store_user_created
                ON session_store(user_id, created_at DESC);
        """)
        # Added after the table shipped; existing databases need the columns
        # grafted on. A session with no status predates background ingest and
        # is therefore already finished -- readers treat NULL as "ready".
        for ddl in (
            "ALTER TABLE session_store ADD COLUMN status TEXT",
            "ALTER TABLE session_store ADD COLUMN errored_count INTEGER DEFAULT 0",
        ):
            with contextlib.suppress(sqlite3.OperationalError):  # column already present
                conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()
    _sqlite_initialized = True


def _row_to_summary(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    return {
        "id": d["id"],
        "name": d["name"],
        "createdAt": d["created_at"],
        "updatedAt": d["updated_at"],
        "cardCount": d["card_count"],
        "identifiedCount": d["identified_count"],
        "listedPlatforms": json.loads(d["listed_platforms"]) if d["listed_platforms"] else None,
        "previewCards": json.loads(d["preview_cards"]) if d["preview_cards"] else [],
        "lastPublishedScheduledTime": d["last_published_scheduled_time"],
        "sessionFullyPublishedAt": d["fully_published_at"],
        "status": d.get("status") or SESSION_READY,
        "erroredCount": d.get("errored_count") or 0,
    }


def _upsert_sqlite(
    conn: sqlite3.Connection,
    user_id: str,
    session_data: dict,
    summary: dict,
    status: str | None = None,
) -> None:
    now = datetime.now(UTC).isoformat()
    conn.execute(
        """
        INSERT INTO session_store
            (id, user_id, name, card_count, identified_count,
             listed_platforms, last_published_scheduled_time,
             fully_published_at, preview_cards, data, created_at, updated_at,
             status, errored_count)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (id, user_id) DO UPDATE SET
            name = excluded.name,
            card_count = excluded.card_count,
            identified_count = excluded.identified_count,
            -- status is owned by the ingest job; a save that doesn't name one
            -- (every client save) must not demote an identifying session.
            status = COALESCE(excluded.status, session_store.status),
            errored_count = excluded.errored_count,
            -- listed_platforms is owned by update_listed_platforms (atomic
            -- marking endpoint); full upserts must not clobber it.
            listed_platforms = session_store.listed_platforms,
            last_published_scheduled_time = excluded.last_published_scheduled_time,
            fully_published_at = excluded.fully_published_at,
            preview_cards = excluded.preview_cards,
            data = json_set(excluded.data, '$.listedPlatforms',
                            CASE WHEN session_store.listed_platforms IS NULL
                                 THEN json('null')
                                 ELSE json(session_store.listed_platforms) END),
            updated_at = excluded.updated_at
        """,
        (
            session_data["id"],
            user_id,
            summary.get("name", ""),
            summary.get("cardCount", 0),
            summary.get("identifiedCount", 0),
            json.dumps(summary["listedPlatforms"]) if summary.get("listedPlatforms") else None,
            summary.get("lastPublishedScheduledTime"),
            summary.get("sessionFullyPublishedAt"),
            json.dumps(summary.get("previewCards", [])),
            json.dumps(session_data),
            session_data.get("createdAt", now),
            session_data.get("updatedAt", now),
            status,
            _count_errored(session_data),
        ),
    )


_SUMMARY_COLS = """id, name, card_count, identified_count, listed_platforms,
                   last_published_scheduled_time, fully_published_at,
                   preview_cards, created_at, updated_at, status, errored_count"""

_PLATFORM_FILTERS_SQLITE = {
    "unpublished": "AND (listed_platforms IS NULL OR listed_platforms = 'null' OR listed_platforms = '[]') AND fully_published_at IS NULL",
    "ebay": "AND (listed_platforms LIKE '%\"ebay\"%' OR fully_published_at IS NOT NULL)",
    "tcgplayer": "AND listed_platforms LIKE '%\"tcgplayer\"%'",
}


class SqliteSessionStore(SessionStoreDB):
    def __init__(self) -> None:
        _init_sqlite()

    async def list_session_ids(self, user_id: str, platform: str | None) -> list[str]:
        filt = _PLATFORM_FILTERS_SQLITE.get(platform, "")
        conn = _get_conn()
        try:
            rows = conn.execute(
                f"SELECT id FROM session_store WHERE user_id = ? {filt} ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
            return [r["id"] for r in rows]
        finally:
            conn.close()

    async def list_sessions(
        self,
        user_id: str,
        offset: int,
        limit: int,
        platform: str | None,
    ) -> tuple[list[dict[str, Any]], bool]:
        filt = _PLATFORM_FILTERS_SQLITE.get(platform, "")
        conn = _get_conn()
        try:
            rows = conn.execute(
                f"SELECT {_SUMMARY_COLS} FROM session_store WHERE user_id = ? {filt} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (user_id, limit + 1, offset),
            ).fetchall()
            has_more = len(rows) > limit
            summaries = [_row_to_summary(r) for r in rows[:limit]]
            return summaries, has_more
        finally:
            conn.close()

    async def get_last_published_time(self, user_id: str) -> str | None:
        conn = _get_conn()
        try:
            row = conn.execute(
                "SELECT MAX(last_published_scheduled_time) as max_time FROM session_store WHERE user_id = ? AND last_published_scheduled_time IS NOT NULL",
                (user_id,),
            ).fetchone()
            return row["max_time"] if row else None
        finally:
            conn.close()

    async def get_session(self, user_id: str, session_id: str) -> dict | None:
        conn = _get_conn()
        try:
            row = conn.execute(
                "SELECT data, status FROM session_store WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            ).fetchone()
            if not row:
                return None
            data = json.loads(row["data"])
            data["status"] = row["status"] or SESSION_READY
            return data
        finally:
            conn.close()

    async def upsert_session(
        self,
        user_id: str,
        session_data: dict,
        summary: dict,
        status: str | None = None,
    ) -> None:
        conn = _get_conn()
        try:
            _upsert_sqlite(conn, user_id, session_data, summary, status)
            conn.commit()
        finally:
            conn.close()

    async def set_status(self, user_id: str, session_id: str, status: str) -> bool:
        conn = _get_conn()
        try:
            cur = conn.execute(
                "UPDATE session_store SET status = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (status, datetime.now(UTC).isoformat(), session_id, user_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    async def get_progress(self, user_id: str, session_id: str) -> dict[str, Any] | None:
        conn = _get_conn()
        try:
            row = conn.execute(
                """SELECT card_count, identified_count, errored_count, status, updated_at
                   FROM session_store WHERE id = ? AND user_id = ?""",
                (session_id, user_id),
            ).fetchone()
            return _progress_from_row(row) if row else None
        finally:
            conn.close()

    async def list_identifying(self, user_id: str | None = None) -> list[dict[str, Any]]:
        conn = _get_conn()
        try:
            cols = """id, user_id, name, card_count, identified_count, errored_count,
                      status, updated_at, created_at"""
            if user_id is None:
                rows = conn.execute(
                    f"SELECT {cols} FROM session_store WHERE status = ? ORDER BY created_at",
                    (SESSION_IDENTIFYING,),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT {cols} FROM session_store WHERE status = ? AND user_id = ? ORDER BY created_at",
                    (SESSION_IDENTIFYING, user_id),
                ).fetchall()
            return [_identifying_row(r) for r in rows]
        finally:
            conn.close()

    async def update_listed_platforms(
        self,
        user_id: str,
        session_id: str,
        platforms: list[str],
        mode: str,
    ) -> list[str] | None:
        now = datetime.now(UTC).isoformat()
        conn = _get_conn()
        try:
            # Take the write lock before reading so the read-merge-write is
            # atomic against concurrent full upserts.
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT listed_platforms FROM session_store WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            ).fetchone()
            if row is None:
                conn.rollback()
                return None
            current = json.loads(row["listed_platforms"]) if row["listed_platforms"] else []
            if mode == "add":
                new = current + [p for p in platforms if p not in current]
            else:
                new = list(platforms)
            conn.execute(
                """
                UPDATE session_store
                SET listed_platforms = ?,
                    data = json_set(data, '$.listedPlatforms', json(?)),
                    updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (json.dumps(new) if new else None, json.dumps(new), now, session_id, user_id),
            )
            conn.commit()
            return new
        finally:
            conn.close()

    async def update_card(self, user_id: str, session_id: str, card_id: str, card: dict) -> bool:
        conn = _get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT data FROM session_store WHERE id = ? AND user_id = ?", (session_id, user_id)
            ).fetchone()
            if row is None:
                conn.rollback()
                return False
            data = json.loads(row["data"])
            cards = data.get("cards", [])
            index = next((i for i, existing in enumerate(cards) if existing.get("id") == card_id), None)
            if index is None:
                conn.rollback()
                return False
            cards[index] = _carry_ingest_markers(card, cards[index])
            data["updatedAt"] = datetime.now(UTC).isoformat()
            data["identifiedCount"] = sum(1 for item in cards if item.get("status") == "identified")
            data["cardCount"] = len(cards)
            _upsert_sqlite(conn, user_id, data, _build_summary(data))
            conn.commit()
            return True
        finally:
            conn.close()

    async def delete_session(self, user_id: str, session_id: str) -> bool:
        conn = _get_conn()
        try:
            cur = conn.execute(
                "DELETE FROM session_store WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Postgres implementation
# ---------------------------------------------------------------------------

_PLATFORM_FILTERS_PG = {
    "unpublished": "AND (listed_platforms IS NULL OR listed_platforms = '[]'::jsonb) AND fully_published_at IS NULL",
    "ebay": "AND (listed_platforms ? 'ebay' OR fully_published_at IS NOT NULL)",
    "tcgplayer": "AND listed_platforms ? 'tcgplayer'",
}


def _pg_row_to_summary(row) -> dict[str, Any]:
    d = dict(row)
    for k, v in d.items():
        if isinstance(v, datetime):
            d[k] = v.isoformat()
    return {
        "id": d["id"],
        "name": d["name"],
        "createdAt": d["created_at"],
        "updatedAt": d["updated_at"],
        "cardCount": d["card_count"],
        "identifiedCount": d["identified_count"],
        "listedPlatforms": d.get("listed_platforms"),
        "previewCards": d.get("preview_cards") or [],
        "lastPublishedScheduledTime": d.get("last_published_scheduled_time"),
        "sessionFullyPublishedAt": d.get("fully_published_at"),
        "status": d.get("status") or SESSION_READY,
        "erroredCount": d.get("errored_count") or 0,
    }


class PostgresSessionStore(SessionStoreDB):
    _columns_ready = False

    async def _get_pool(self):
        from app.db.user_db import get_pool

        pool = await get_pool()
        # The Postgres session_store table is provisioned out-of-band, so the
        # ingest columns are grafted on lazily here (mirrors _init_sqlite).
        if not PostgresSessionStore._columns_ready:
            await pool.execute("ALTER TABLE session_store ADD COLUMN IF NOT EXISTS status TEXT")
            await pool.execute("ALTER TABLE session_store ADD COLUMN IF NOT EXISTS errored_count INTEGER DEFAULT 0")
            PostgresSessionStore._columns_ready = True
        return pool

    async def list_session_ids(self, user_id: str, platform: str | None) -> list[str]:
        filt = _PLATFORM_FILTERS_PG.get(platform, "")
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"SELECT id FROM session_store WHERE user_id = $1 {filt} ORDER BY created_at DESC",
            user_id,
        )
        return [r["id"] for r in rows]

    async def list_sessions(
        self,
        user_id: str,
        offset: int,
        limit: int,
        platform: str | None,
    ) -> tuple[list[dict[str, Any]], bool]:
        filt = _PLATFORM_FILTERS_PG.get(platform, "")
        pool = await self._get_pool()
        rows = await pool.fetch(
            f"SELECT {_SUMMARY_COLS} FROM session_store WHERE user_id = $1 {filt} ORDER BY created_at DESC LIMIT $2 OFFSET $3",
            user_id,
            limit + 1,
            offset,
        )
        has_more = len(rows) > limit
        summaries = [_pg_row_to_summary(r) for r in rows[:limit]]
        return summaries, has_more

    async def get_last_published_time(self, user_id: str) -> str | None:
        pool = await self._get_pool()
        row = await pool.fetchrow(
            "SELECT MAX(last_published_scheduled_time) as max_time FROM session_store WHERE user_id = $1 AND last_published_scheduled_time IS NOT NULL",
            user_id,
        )
        val = row["max_time"] if row else None
        if isinstance(val, datetime):
            val = val.isoformat()
        return val

    async def get_session(self, user_id: str, session_id: str) -> dict | None:
        pool = await self._get_pool()
        row = await pool.fetchrow(
            "SELECT data, status FROM session_store WHERE id = $1 AND user_id = $2",
            session_id,
            user_id,
        )
        if not row:
            return None
        data = row["data"] if isinstance(row["data"], dict) else json.loads(row["data"])
        data["status"] = row["status"] or SESSION_READY
        return data

    async def upsert_session(
        self,
        user_id: str,
        session_data: dict,
        summary: dict,
        status: str | None = None,
    ) -> None:
        pool = await self._get_pool()
        now = datetime.now(UTC).isoformat()
        await pool.execute(
            """
            INSERT INTO session_store
                (id, user_id, name, card_count, identified_count,
                 listed_platforms, last_published_scheduled_time,
                 fully_published_at, preview_cards, data, created_at, updated_at,
                 status, errored_count)
            VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, $8, $9::jsonb, $10::jsonb, $11, now(), $12, $13)
            ON CONFLICT (id, user_id) DO UPDATE SET
                name = EXCLUDED.name,
                card_count = EXCLUDED.card_count,
                identified_count = EXCLUDED.identified_count,
                -- status is owned by the ingest job; a save that doesn't name one
                -- (every client save) must not demote an identifying session.
                status = COALESCE(EXCLUDED.status, session_store.status),
                errored_count = EXCLUDED.errored_count,
                -- listed_platforms is owned by update_listed_platforms (atomic
                -- marking endpoint); full upserts must not clobber it.
                listed_platforms = session_store.listed_platforms,
                last_published_scheduled_time = EXCLUDED.last_published_scheduled_time,
                fully_published_at = EXCLUDED.fully_published_at,
                preview_cards = EXCLUDED.preview_cards,
                data = jsonb_set(EXCLUDED.data, '{listedPlatforms}',
                                 COALESCE(session_store.listed_platforms, 'null'::jsonb)),
                updated_at = now()
            """,
            session_data["id"],
            user_id,
            summary.get("name", ""),
            summary.get("cardCount", 0),
            summary.get("identifiedCount", 0),
            json.dumps(summary["listedPlatforms"]) if summary.get("listedPlatforms") else None,
            summary.get("lastPublishedScheduledTime"),
            summary.get("sessionFullyPublishedAt"),
            json.dumps(summary.get("previewCards", [])),
            json.dumps(session_data),
            session_data.get("createdAt", now),
            status,
            _count_errored(session_data),
        )

    async def update_listed_platforms(
        self,
        user_id: str,
        session_id: str,
        platforms: list[str],
        mode: str,
    ) -> list[str] | None:
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT listed_platforms FROM session_store WHERE id = $1 AND user_id = $2 FOR UPDATE",
                session_id,
                user_id,
            )
            if row is None:
                return None
            raw = row["listed_platforms"]
            current = (json.loads(raw) if isinstance(raw, str) else raw) or []
            if mode == "add":
                new = current + [p for p in platforms if p not in current]
            else:
                new = list(platforms)
            await conn.execute(
                """
                UPDATE session_store
                SET listed_platforms = $1::jsonb,
                    data = jsonb_set(data, '{listedPlatforms}', $2::jsonb),
                    updated_at = now()
                WHERE id = $3 AND user_id = $4
                """,
                json.dumps(new) if new else None,
                json.dumps(new),
                session_id,
                user_id,
            )
            return new

    async def update_card(self, user_id: str, session_id: str, card_id: str, card: dict) -> bool:
        pool = await self._get_pool()
        async with pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT data FROM session_store WHERE id = $1 AND user_id = $2 FOR UPDATE", session_id, user_id
            )
            if row is None:
                return False
            raw = row["data"]
            data = raw if isinstance(raw, dict) else json.loads(raw)
            cards = data.get("cards", [])
            index = next((i for i, existing in enumerate(cards) if existing.get("id") == card_id), None)
            if index is None:
                return False
            cards[index] = _carry_ingest_markers(card, cards[index])
            data["updatedAt"] = datetime.now(UTC).isoformat()
            data["identifiedCount"] = sum(1 for item in cards if item.get("status") == "identified")
            data["cardCount"] = len(cards)
            summary = _build_summary(data)
            await conn.execute(
                """UPDATE session_store SET data = $1::jsonb, card_count = $2,
                   identified_count = $3, preview_cards = $4::jsonb, errored_count = $5,
                   updated_at = now()
                   WHERE id = $6 AND user_id = $7""",
                json.dumps(data),
                len(cards),
                data["identifiedCount"],
                json.dumps(summary.get("previewCards", [])),
                _count_errored(data),
                session_id,
                user_id,
            )
            return True

    async def set_status(self, user_id: str, session_id: str, status: str) -> bool:
        pool = await self._get_pool()
        result = await pool.execute(
            "UPDATE session_store SET status = $1, updated_at = now() WHERE id = $2 AND user_id = $3",
            status,
            session_id,
            user_id,
        )
        return result != "UPDATE 0"

    async def get_progress(self, user_id: str, session_id: str) -> dict[str, Any] | None:
        pool = await self._get_pool()
        row = await pool.fetchrow(
            """SELECT card_count, identified_count, errored_count, status, updated_at
               FROM session_store WHERE id = $1 AND user_id = $2""",
            session_id,
            user_id,
        )
        return _progress_from_row(row) if row else None

    async def list_identifying(self, user_id: str | None = None) -> list[dict[str, Any]]:
        pool = await self._get_pool()
        cols = """id, user_id, name, card_count, identified_count, errored_count,
                  status, updated_at, created_at"""
        if user_id is None:
            rows = await pool.fetch(
                f"SELECT {cols} FROM session_store WHERE status = $1 ORDER BY created_at",
                SESSION_IDENTIFYING,
            )
        else:
            rows = await pool.fetch(
                f"SELECT {cols} FROM session_store WHERE status = $1 AND user_id = $2 ORDER BY created_at",
                SESSION_IDENTIFYING,
                user_id,
            )
        return [_identifying_row(r) for r in rows]

    async def delete_session(self, user_id: str, session_id: str) -> bool:
        pool = await self._get_pool()
        result = await pool.execute(
            "DELETE FROM session_store WHERE id = $1 AND user_id = $2",
            session_id,
            user_id,
        )
        return result != "DELETE 0"


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

_store: SessionStoreDB | None = None


def get_session_store() -> SessionStoreDB:
    global _store
    if _store is None:
        from app.config import settings

        if settings.local_dev:
            _store = SqliteSessionStore()
        else:
            _store = PostgresSessionStore()
    return _store
