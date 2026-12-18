"""Join scanned card photos to inventory storage slots.

Scanned photos live in sessions (``session_store.db``), inventory rows live in
``inventory.db``.  They are linked for free by the SKU/storage-location
convention: a slot's ``storage_location`` is built as
``f"{locationLabel}-{position}"`` (see ``ebay_export.py`` /
``tcgplayer_inventory.py``), which is exactly the key a session card carries in
``storage.locationLabel`` + ``storage.position``.

This module builds a cheap ``storage_location -> (session_id, card_id)`` index so
the inventory list can flag which slots have a scan, and a per-slot preview
lookup so the photo can be served lazily.

``session_store.db`` is large (hundreds of MB — base64 previews are inlined), so
every query here uses SQLite's ``json_each``/``json_extract`` to project only the
tiny fields it needs; the multi-megabyte preview blobs never reach Python during
indexing, and only the one requested preview is pulled at serve time.
"""

from __future__ import annotations

import sqlite3
import threading

from app.config import DATA_DIR

_DB_PATH = DATA_DIR / "session_store.db"

_lock = threading.Lock()
_cache: dict[str, object] = {"mtime": None, "index": {}}


def _connect() -> sqlite3.Connection:
    # Read-only; URI mode so a missing file raises cleanly rather than creating one.
    return sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True)


def _db_mtime() -> float | None:
    try:
        return _DB_PATH.stat().st_mtime
    except OSError:
        return None


def get_index() -> dict[str, tuple[str, str]]:
    """Return a cached ``storage_location -> (session_id, card_id)`` map.

    Rebuilt only when ``session_store.db``'s mtime changes.  ``user_id`` is
    ignored (single-user app); on key collisions last writer wins, which is fine
    because any matching scan is acceptable for verification.
    """
    mtime = _db_mtime()
    if mtime is None:
        return {}
    if _cache["mtime"] == mtime:
        return _cache["index"]  # type: ignore[return-value]

    with _lock:
        # Re-check inside the lock: another thread may have rebuilt it.
        if _cache["mtime"] == mtime:
            return _cache["index"]  # type: ignore[return-value]

        index: dict[str, tuple[str, str]] = {}
        try:
            with _connect() as conn:
                rows = conn.execute(
                    """
                    SELECT s.id,
                           json_extract(c.value, '$.id'),
                           json_extract(c.value, '$.storage.locationLabel'),
                           json_extract(c.value, '$.storage.position')
                    FROM session_store s, json_each(s.data, '$.cards') c
                    WHERE json_extract(c.value, '$.storage.locationLabel') IS NOT NULL
                      AND json_extract(c.value, '$.storage.position') IS NOT NULL
                    """
                ).fetchall()
        except sqlite3.Error:
            # Corrupt/locked db: serve an empty index rather than break inventory.
            return _cache.get("index", {})  # type: ignore[return-value]

        for session_id, card_id, label, position in rows:
            if card_id is None:
                continue
            key = f"{label}-{position}"
            index[key] = (session_id, card_id)

        _cache["mtime"] = mtime
        _cache["index"] = index
        return index


def has_scan(storage_location: str) -> bool:
    """True when a scanned photo exists for the given slot."""
    return storage_location in get_index()


def lookup(storage_location: str) -> tuple[str, str] | None:
    """Return ``(session_id, card_id)`` for a slot, or None."""
    return get_index().get(storage_location)


def get_listing_card_id(storage_location: str) -> str | None:
    """Return the catalog card id the scan for this slot resolved to, or None.

    Prefers the id from the chosen listing (``$.listing.card.id``); falls back to
    the identification result (``$.result.top_match.card.id``). Only the one
    matching card row is read from ``session_store.db``.
    """
    ref = lookup(storage_location)
    if ref is None:
        return None
    session_id, card_id = ref
    try:
        with _connect() as conn:
            row = conn.execute(
                """
                SELECT json_extract(c.value, '$.listing.card.id'),
                       json_extract(c.value, '$.result.top_match.card.id')
                FROM session_store s, json_each(s.data, '$.cards') c
                WHERE s.id = ? AND json_extract(c.value, '$.id') = ?
                LIMIT 1
                """,
                (session_id, card_id),
            ).fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    return row[0] or row[1] or None


def get_preview(storage_location: str, side: str = "front") -> str | None:
    """Return the raw preview value for a slot (a ``/uploads/...`` URL or a
    ``data:`` URI), or None if there's no scan / no such side.

    Only the one requested card's preview is read from the db.
    """
    ref = lookup(storage_location)
    if ref is None:
        return None
    session_id, card_id = ref
    field = "$.backPreview" if side == "back" else "$.preview"
    try:
        with _connect() as conn:
            row = conn.execute(
                """
                SELECT json_extract(c.value, ?)
                FROM session_store s, json_each(s.data, '$.cards') c
                WHERE s.id = ? AND json_extract(c.value, '$.id') = ?
                LIMIT 1
                """,
                (field, session_id, card_id),
            ).fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    value = row[0]
    return value or None
