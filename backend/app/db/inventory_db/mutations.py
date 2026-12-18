"""Write-side mutations for the inventory database."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from .connection import DuplicateSlotError, get_inventory_db

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


def add_location(
    ebay_item_id: str,
    storage_location: str,
    title: str = "",
    card_name: str = "",
    set_name: str = "",
    card_number: str = "",
    condition: str = "",
    finish: str = "",
    image_url: str = "",
    language: str = "en",
    use_catalog_images: bool = False,
) -> int | None:
    """Insert a new physical card location.

    Returns the new row id, or ``None`` if the exact
    ``(ebay_item_id, storage_location)`` pair already exists
    (idempotent — safe to call on re-publish).

    ``use_catalog_images`` records that this copy was listed with the catalog art
    rather than its own scans, so a later re-list from the row makes the same
    choice instead of falling back to whatever photos happen to be around.
    """
    with get_inventory_db() as conn:
        # Dedup check: skip if this exact pair is already tracked.
        # Both the check and the INSERT share the same connection /
        # transaction, so there is no TOCTOU gap in SQLite's
        # single-writer model.  The partial UNIQUE index on the table
        # acts as a safety net.
        existing = conn.execute(
            "SELECT id FROM inventory WHERE ebay_item_id = ? AND storage_location = ? LIMIT 1",
            (ebay_item_id, storage_location),
        ).fetchone()
        if existing:
            logger.info(
                "Skipped duplicate inventory entry: ebay_item_id=%s storage_location=%s (existing id=%s)",
                ebay_item_id,
                storage_location,
                existing["id"],
            )
            return None

        # Cross-listing guard: a physical slot holds one card, so refuse to create a
        # second available row for it under a DIFFERENT listing. This is what lets a
        # false-ended relist (or a stale-label collision) silently double-count stock.
        # 'Missing SKU' is a shared sentinel, not a real slot, so it's exempt.
        if storage_location and storage_location != "Missing SKU":
            occupied = conn.execute(
                "SELECT id, ebay_item_id FROM inventory "
                "WHERE storage_location = ? AND status = 'available' AND ebay_item_id != ? LIMIT 1",
                (storage_location, ebay_item_id),
            ).fetchone()
            if occupied:
                raise DuplicateSlotError(storage_location, occupied["ebay_item_id"], occupied["id"])

        cur = conn.execute(
            """INSERT INTO inventory
               (ebay_item_id, title, card_name, set_name, card_number,
                condition, finish, storage_location, image_url, language,
                use_catalog_images)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                ebay_item_id,
                title,
                card_name,
                set_name,
                card_number,
                condition,
                finish,
                storage_location,
                image_url,
                language or "en",
                1 if use_catalog_images else 0,
            ),
        )
        return cur.lastrowid  # type: ignore[return-value]


def mark_sold(location_id: int, order_id: str = "") -> None:
    """Mark a location as sold."""
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE inventory SET status = 'sold', sold_at = ?, order_id = ?, updated_at = ? WHERE id = ?",
            (now, order_id, now, location_id),
        )


def mark_available(location_id: int) -> None:
    """Revert a sold location back to available (e.g. cancelled order)."""
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE inventory SET status = 'available', sold_at = NULL, order_id = NULL, updated_at = ? WHERE id = ?",
            (now, location_id),
        )


def mark_shipped_status(location_id: int) -> None:
    """Transition a sold location to shipped, recording the ship time."""
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE inventory SET status = 'shipped', shipped_at = ?, updated_at = ? WHERE id = ? AND status = 'sold'",
            (now, now, location_id),
        )


def mark_rows_ended(row_ids: list[int]) -> int:
    """Mark specific inventory rows as 'ended' by id (only currently-available ones).

    Used when individual physical cards are moved off eBay to TCGplayer — unlike
    ``mark_listing_ended`` which ends every row for a whole listing. An 'ended' row
    drops out of the available count and does not block re-adding that storage slot
    later (the DuplicateSlotError guard only blocks 'available' rows).
    Returns the number of rows updated.
    """
    if not row_ids:
        return 0
    now = datetime.now(UTC).isoformat()
    placeholders = ",".join("?" for _ in row_ids)
    with get_inventory_db() as conn:
        cur = conn.execute(
            f"UPDATE inventory SET status = 'ended', updated_at = ? "
            f"WHERE id IN ({placeholders}) AND status = 'available'",
            [now, *row_ids],
        )
        return cur.rowcount


def mark_listing_ended(ebay_item_id: str) -> int:
    """Mark all available/sold rows for an ended eBay listing so they won't be reused."""
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        cur = conn.execute(
            "UPDATE inventory SET status = 'ended', updated_at = ? "
            "WHERE ebay_item_id = ? AND status IN ('available', 'sold')",
            (now, ebay_item_id),
        )
        return cur.rowcount


def unmark_listing_ended(ebay_item_id: str) -> int:
    """Restore falsely-ended rows: sold rows (with order_id) back to 'sold',
    the rest back to 'available'."""
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE inventory SET status = 'sold', updated_at = ? "
            "WHERE ebay_item_id = ? AND status = 'ended' "
            "AND order_id IS NOT NULL AND order_id != ''",
            (now, ebay_item_id),
        )
        cur = conn.execute(
            "UPDATE inventory SET status = 'available', updated_at = ? WHERE ebay_item_id = ? AND status = 'ended'",
            (now, ebay_item_id),
        )
        return cur.rowcount


def update_item_id(old_item_id: str, new_item_id: str) -> int:
    """Reassign all locations from one listing to another.

    Used when combining duplicates. Returns count of rows updated.
    """
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        cur = conn.execute(
            "UPDATE inventory SET ebay_item_id = ?, updated_at = ? WHERE ebay_item_id = ?",
            (new_item_id, now, old_item_id),
        )
        return cur.rowcount


def reassign_listing_rows(
    old_item_id: str, new_item_id: str, *, retire_phantoms: bool = False, status: str | None = None
) -> int:
    """Move rows from one listing to another, tolerating the storage UNIQUE index.

    A plain bulk UPDATE (``update_item_id``) raises when a row's
    ``(new_item_id, storage_location)`` already exists, which rolls the whole
    migration back — the failure mode that orphans local rows during a listing
    refresh. This migrates row-by-row, skipping any storage_location already
    tracked under *new_item_id* (the physical card is accounted for there).

    A skipped row is a confirmed phantom: the same physical slot is already
    tracked on *new_item_id*. With *retire_phantoms* set, such a row is marked
    ``ended`` (used by orphan repair so the phantom stops re-surfacing as an
    orphan forever). Left ``False`` (the refresh default), skipped rows are
    untouched so the caller can surface them as unmigrated for the user to
    resolve. Returns the number of rows actually moved (never counting skips).
    """
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        existing = {
            r["storage_location"]
            for r in conn.execute(
                "SELECT storage_location FROM inventory WHERE ebay_item_id = ?", (new_item_id,)
            ).fetchall()
        }
        moved = 0
        query = "SELECT id, storage_location, status FROM inventory WHERE ebay_item_id = ?"
        params: tuple[str, ...] = (old_item_id,)
        if status is not None:
            query += " AND status = ?"
            params = (old_item_id, status)
        for r in conn.execute(query, params).fetchall():
            loc = r["storage_location"]
            if loc != "Missing SKU" and loc in existing:
                # Duplicate slot already tracked on the target.
                if retire_phantoms and r["status"] in ("available", "sold"):
                    conn.execute(
                        "UPDATE inventory SET status = 'ended', updated_at = ? WHERE id = ?",
                        (now, r["id"]),
                    )
                continue
            conn.execute(
                "UPDATE inventory SET ebay_item_id = ?, updated_at = ? WHERE id = ?",
                (new_item_id, now, r["id"]),
            )
            moved += 1
        return moved


def update_rows_item_id(row_ids: list[int], new_item_id: str) -> int:
    """Reassign specific inventory rows (by DB id) to a new eBay listing."""
    if not row_ids:
        return 0
    now = datetime.now(UTC).isoformat()
    placeholders = ",".join("?" for _ in row_ids)
    with get_inventory_db() as conn:
        cur = conn.execute(
            f"UPDATE inventory SET ebay_item_id = ?, updated_at = ? WHERE id IN ({placeholders})",
            [new_item_id, now, *row_ids],
        )
        return cur.rowcount


def unend_rows(row_ids: list[int]) -> int:
    """Rollback for ``mark_rows_ended``: restore 'ended' rows to 'available'.

    Only touches rows this flow just ended (status still 'ended'), so it can't
    resurrect a row that legitimately sold in the meantime. Returns the number
    of rows restored.
    """
    if not row_ids:
        return 0
    now = datetime.now(UTC).isoformat()
    placeholders = ",".join("?" for _ in row_ids)
    with get_inventory_db() as conn:
        cur = conn.execute(
            f"UPDATE inventory SET status = 'available', updated_at = ? "
            f"WHERE id IN ({placeholders}) AND status = 'ended'",
            [now, *row_ids],
        )
        return cur.rowcount


def attach_rows_to_listing(
    row_ids: list[int],
    new_item_id: str,
    *,
    title: str | None = None,
    condition: str | None = None,
    finish: str | None = None,
) -> int:
    """Repoint just-ended rows to a brand-new listing and restore them available.

    Used when a new eBay listing is created out of selected inventory rows: the
    rows were ``mark_rows_ended`` to detach them from their source listing, so
    this both moves them to ``new_item_id`` and flips them back to 'available',
    refreshing the denormalized title/condition/finish that the new listing used.
    The target listing id is freshly minted, so the (ebay_item_id,
    storage_location) unique index can't collide. Returns the number of rows
    updated.
    """
    if not row_ids:
        return 0
    now = datetime.now(UTC).isoformat()
    sets = ["ebay_item_id = ?", "status = 'available'"]
    params: list = [new_item_id]
    if title is not None:
        sets.append("title = ?")
        params.append(title)
    if condition is not None:
        sets.append("condition = ?")
        params.append(condition)
    if finish is not None:
        sets.append("finish = ?")
        params.append(finish)
    sets.append("updated_at = ?")
    params.append(now)
    placeholders = ",".join("?" for _ in row_ids)
    params.extend(row_ids)
    with get_inventory_db() as conn:
        cur = conn.execute(
            f"UPDATE inventory SET {', '.join(sets)} WHERE id IN ({placeholders}) AND status = 'ended'",
            params,
        )
        return cur.rowcount


def update_row_title(row_id: int, new_title: str) -> None:
    """Update the title on a specific inventory row."""
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE inventory SET title = ?, updated_at = ? WHERE id = ?",
            (new_title, now, row_id),
        )


def update_row_match(
    row_id: int,
    *,
    card_name: str,
    set_name: str,
    card_number: str,
    finish: str | None = None,
    title: str | None = None,
    image_url: str | None = None,
) -> None:
    """Correct the denormalized card match on a specific inventory row.

    ``update_row_title`` only rewrites the title, which leaves stale
    ``set_name``/``card_number`` behind to re-poison every matcher that reads the
    inventory (the listing-health matcher, set-coverage, etc.). When a card was
    matched to the wrong set, the whole denormalized identity must move together.

    ``finish``/``title``/``image_url`` are updated only when provided (None leaves
    the existing column untouched — e.g. to fix the match fields while preserving a
    hand-edited title).
    """
    now = datetime.now(UTC).isoformat()
    sets = ["card_name = ?", "set_name = ?", "card_number = ?"]
    params: list = [card_name, set_name, card_number]
    if finish is not None:
        sets.append("finish = ?")
        params.append(finish)
    if title is not None:
        sets.append("title = ?")
        params.append(title)
    if image_url is not None:
        sets.append("image_url = ?")
        params.append(image_url)
    sets.append("updated_at = ?")
    params.append(now)
    params.append(row_id)
    with get_inventory_db() as conn:
        conn.execute(f"UPDATE inventory SET {', '.join(sets)} WHERE id = ?", params)


def backfill_image_urls(image_map: dict[str, str]) -> int:
    """Batch-update image_url for inventory rows by ebay_item_id.

    ``image_map`` is ``{ebay_item_id: image_url}``.
    Only updates rows where image_url is empty.  Returns count updated.
    """
    if not image_map:
        return 0
    now = datetime.now(UTC).isoformat()
    updated = 0
    with get_inventory_db() as conn:
        for item_id, url in image_map.items():
            if not url:
                continue
            cur = conn.execute(
                "UPDATE inventory SET image_url = ?, updated_at = ? "
                "WHERE ebay_item_id = ? AND (image_url IS NULL OR image_url = '')",
                (url, now, item_id),
            )
            updated += cur.rowcount
    return updated


def update_storage_location(location_id: int, new_location: str) -> None:
    """Manually update a storage location label."""
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE inventory SET storage_location = ?, updated_at = ? WHERE id = ?",
            (new_location, now, location_id),
        )


# ---------------------------------------------------------------------------
# Channel moves (eBay <-> TCGplayer)
# ---------------------------------------------------------------------------


def insert_channel_move(
    *,
    direction: str,
    status: str,
    storage_locations: list[str] | None = None,
    tcg_row_ids: list[int] | None = None,
    ebay_row_ids: list[int] | None = None,
    add_csv: str = "",
    removal_csv: str = "",
    images: dict | None = None,
    card_summary: list | None = None,
    language: str = "en",
) -> int:
    """Create a channel_moves row. Returns the new row id."""
    import json

    with get_inventory_db() as conn:
        cur = conn.execute(
            """INSERT INTO channel_moves
               (direction, status, storage_locations, tcg_row_ids, ebay_row_ids,
                add_csv, removal_csv, images, card_summary, language)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                direction,
                status,
                json.dumps(storage_locations or []),
                json.dumps(tcg_row_ids or []),
                json.dumps(ebay_row_ids or []),
                add_csv,
                removal_csv,
                json.dumps(images or {}),
                json.dumps(card_summary or []),
                language,
            ),
        )
        return cur.lastrowid  # type: ignore[return-value]


def update_channel_move_status(move_id: int, status: str, *, error: str = "") -> None:
    """Update a move's status (and confirmed_at when terminal-completing)."""
    now = datetime.now(UTC).isoformat()
    confirmed_at = now if status == "completed" else None
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE channel_moves SET status = ?, error = ?, updated_at = ?, "
            "confirmed_at = COALESCE(?, confirmed_at) WHERE id = ?",
            (status, error, now, confirmed_at, move_id),
        )


# ---------------------------------------------------------------------------
# Unified cross-channel listing registry
# ---------------------------------------------------------------------------

# Marketplaces tracked in the unified `listings` table.
LISTING_PLATFORMS = ("ebay", "tcgplayer", "shopify")

# Only a 'listed' row is a live, advertised slot the oversell guard cares about.
LISTING_ACTIVE_STATUS = "listed"


def upsert_listing(
    storage_location: str,
    platform: str,
    *,
    platform_listing_id: str = "",
    status: str = "listed",
    price: float | None = None,
) -> None:
    """Insert or update the unified listing row for (storage_location, platform).

    Preserves the original ``listed_at`` on update and always bumps ``updated_at``.
    A NULL ``price`` on update leaves the stored price untouched (so a status-only
    refresh never wipes a known price). No-op for the shared 'Missing SKU'
    sentinel — it isn't a uniquely identifiable physical card, so it can't take
    part in cross-channel sync.
    """
    if not storage_location or storage_location == "Missing SKU" or not platform:
        return
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            """INSERT INTO listings
                 (storage_location, platform, platform_listing_id, status, price, listed_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(storage_location, platform) DO UPDATE SET
                 platform_listing_id = excluded.platform_listing_id,
                 status = excluded.status,
                 price = COALESCE(excluded.price, listings.price),
                 updated_at = excluded.updated_at""",
            (storage_location, platform, platform_listing_id, status, price, now, now),
        )


def reconcile_platform_listings(platform: str, desired: dict[str, tuple[str, str]]) -> int:
    """Make the ``listings`` rows for one platform match ``desired`` in ONE transaction.

    ``desired`` maps storage_location -> (platform_listing_id, status). Upserts
    every desired row and prunes any existing row for this platform whose
    storage_location is no longer present. Returns the number of upserts.

    This is the batched form of a per-row ``upsert_listing`` / ``remove_listing``
    loop. The per-row form opens a fresh connection + commit (fsync) per card, so
    reconciling the full projection was O(inventory) fsyncs — tens of thousands of
    transactions that made pull-sheet imports crawl. Here every write shares a
    single connection and commit.
    """
    if not platform:
        return 0
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        existing = {
            r["storage_location"]
            for r in conn.execute("SELECT storage_location FROM listings WHERE platform = ?", (platform,)).fetchall()
        }
        upserts = [
            (loc, platform, listing_id, status, now, now)
            for loc, (listing_id, status) in desired.items()
            if loc and loc != "Missing SKU"
        ]
        if upserts:
            conn.executemany(
                """INSERT INTO listings
                     (storage_location, platform, platform_listing_id, status, listed_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(storage_location, platform) DO UPDATE SET
                     platform_listing_id = excluded.platform_listing_id,
                     status = excluded.status,
                     updated_at = excluded.updated_at""",
                upserts,
            )
        stale = existing - desired.keys()
        if stale:
            conn.executemany(
                "DELETE FROM listings WHERE storage_location = ? AND platform = ?",
                [(loc, platform) for loc in stale],
            )
    return len(desired)


def set_listing_status(storage_location: str, platform: str, status: str) -> int:
    """Update just the status of a unified listing row (e.g. 'listed' -> 'sold').

    Returns the number of rows changed (0 if the card wasn't tracked on that
    platform).
    """
    if not storage_location or not platform:
        return 0
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        cur = conn.execute(
            "UPDATE listings SET status = ?, updated_at = ? WHERE storage_location = ? AND platform = ?",
            (status, now, storage_location, platform),
        )
        return cur.rowcount


def remove_listing(storage_location: str, platform: str) -> None:
    """Delete a unified listing row (the channel fully removed the card)."""
    if not storage_location or not platform:
        return
    with get_inventory_db() as conn:
        conn.execute(
            "DELETE FROM listings WHERE storage_location = ? AND platform = ?",
            (storage_location, platform),
        )
