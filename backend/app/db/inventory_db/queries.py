"""Read-side queries for the inventory database."""

from __future__ import annotations

import sqlite3

from .connection import get_inventory_db


def get_locations_for_item(ebay_item_id: str) -> list[dict]:
    """Get all storage locations for an eBay listing."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT * FROM inventory WHERE ebay_item_id = ? ORDER BY id",
            (ebay_item_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_available_location(ebay_item_id: str) -> dict | None:
    """Get the first available location for an eBay listing (FIFO)."""
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT * FROM inventory WHERE ebay_item_id = ? AND status = 'available' ORDER BY id LIMIT 1",
            (ebay_item_id,),
        ).fetchone()
        return dict(row) if row else None


def get_unclaimed_ended_location(ebay_item_id: str) -> dict | None:
    """Get an 'ended' row for a listing that no order has claimed (FIFO).

    A listing that sells out is ended by eBay, and the publish path confirms that
    and calls ``mark_listing_ended`` — which flips the copies the buyer just paid
    for to 'ended' when the order hasn't been imported yet. Those rows are still
    physical cards sitting in a box, owed to that order, so order sync falls back
    here when no 'available' copy is left. The ``order_id`` guard keeps it from
    re-claiming a card that already went out on an earlier order.
    """
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT * FROM inventory WHERE ebay_item_id = ? AND status = 'ended' "
            "AND (order_id IS NULL OR order_id = '') ORDER BY id LIMIT 1",
            (ebay_item_id,),
        ).fetchone()
        return dict(row) if row else None


def get_available_location_by_storage(storage_location: str) -> dict | None:
    """Get an available location by storage location (SKU fallback).

    Used when the eBay item_id has changed (e.g. listing was combined)
    but the physical card's storage location is still valid.
    """
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT * FROM inventory WHERE storage_location = ? AND status = 'available' ORDER BY id LIMIT 1",
            (storage_location,),
        ).fetchone()
        return dict(row) if row else None


def storage_stock_status(storage_locations: list[str]) -> dict[str, bool]:
    """Map each *tracked* storage_location -> whether a stockable row sits there.

    "Stockable" means 'available' or an unclaimed 'ended' row — i.e. a card you
    could actually walk over and pull. Slots absent from the result aren't
    tracked at all. Used to stop the order pull sheet from presenting a
    listing's SKU as a pull location once that physical slot has shipped.
    """
    if not storage_locations:
        return {}
    locs = sorted({s for s in storage_locations if s})
    if not locs:
        return {}
    placeholders = ",".join("?" for _ in locs)
    with get_inventory_db() as conn:
        rows = conn.execute(
            f"SELECT storage_location, "
            f"MAX(CASE WHEN status = 'available' "
            f"OR (status = 'ended' AND (order_id IS NULL OR order_id = '')) THEN 1 ELSE 0 END) AS in_stock "
            f"FROM inventory WHERE storage_location IN ({placeholders}) GROUP BY storage_location",
            locs,
        ).fetchall()
    return {r["storage_location"]: bool(r["in_stock"]) for r in rows}


def get_location_by_id(location_id: int) -> dict | None:
    with get_inventory_db() as conn:
        row = conn.execute("SELECT * FROM inventory WHERE id = ?", (location_id,)).fetchone()
        return dict(row) if row else None


def set_names_by_item() -> dict[str, str]:
    """Map ``ebay_item_id`` -> non-empty ``set_name`` from the inventory table.

    Inventory rows are never deleted (only status-updated), so this resolves the
    set for sold/ended listings that have dropped out of the active eBay cache.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT ebay_item_id, MAX(NULLIF(set_name, '')) AS set_name "
            "FROM inventory WHERE ebay_item_id != '' GROUP BY ebay_item_id"
        ).fetchall()
        return {r["ebay_item_id"]: r["set_name"] for r in rows if r["set_name"]}


def count_available_for_listing(ebay_item_id: str) -> int:
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM inventory WHERE ebay_item_id = ? AND status = 'available'",
            (ebay_item_id,),
        ).fetchone()
        return row["cnt"] if row else 0


def available_counts_by_listing() -> dict[str, int]:
    """Map each ``ebay_item_id`` to its count of ``available`` inventory rows.

    Listings absent from the result have no tracked rows at all (e.g. created
    outside this app); callers should treat "missing" differently from a count
    of 0 (which means every tracked copy has sold/shipped/ended).
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT ebay_item_id, "
            "SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) AS available "
            "FROM inventory WHERE ebay_item_id != '' GROUP BY ebay_item_id",
        ).fetchall()
        return {r["ebay_item_id"]: (r["available"] or 0) for r in rows}


def sold_counts_by_listing() -> dict[str, int]:
    """Map each ``ebay_item_id`` to the units sold on *that exact listing*.

    Read from imported order lines, which are current (written on order import,
    while the eBay cache's ``quantity_sold`` only moves on a full sync) and keyed
    by the item id the buyer actually bought. Sold *inventory rows* are not: a
    relist migrates every row, sold ones included, onto the new item id, so a
    copy sold in June reads as a sale on the listing relisted in July — 62 live
    listings carried a phantom sale that way.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT ebay_item_id, SUM(COALESCE(quantity, 1)) AS sold FROM order_line_items "
            "WHERE ebay_item_id != '' GROUP BY ebay_item_id",
        ).fetchall()
        return {r["ebay_item_id"]: (r["sold"] or 0) for r in rows}


def listings_with_rows_created_since(since_iso: str, limit: int = 500) -> list[str]:
    """Listings that gained an ``available`` inventory row since *since_iso*.

    These are the listings whose eBay quantity was just pushed up by the publish
    path. That revise is fire-and-forget — when eBay drops it (call-limit,
    transient rejection) the copy exists locally and nowhere else, and because
    the publish path also writes the intended quantity into the cache, the
    cache-vs-local scan can't see the gap. The integrity audit live-verifies this
    set so a lost revise surfaces within a day instead of waiting for a full sync
    to overwrite the cache with eBay's real number.

    ``created_at`` is stored both as ISO-8601 and as SQLite's ``CURRENT_TIMESTAMP``
    (``YYYY-MM-DD HH:MM:SS``, also UTC); both compare correctly against an ISO
    prefix for this purpose.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT ebay_item_id FROM inventory "
            "WHERE status = 'available' AND ebay_item_id IS NOT NULL AND ebay_item_id != '' "
            "  AND created_at >= ? "
            "ORDER BY created_at DESC LIMIT ?",
            (since_iso, limit),
        ).fetchall()
    return [r["ebay_item_id"] for r in rows]


def identity_by_listing() -> dict[str, dict]:
    """Map ``ebay_item_id`` -> card identity fields from ``available`` rows.

    Returns ``{card_name, set_name, card_number, language, conditions, finishes}``
    per listing. Identity fields (name/set/number/language) are single values only
    when all available rows agree — a disagreement yields ``""`` so callers treat
    the field as unknown. ``identity_conflicts`` preserves disagreements for
    detection callers. Blank rows cannot establish language. ``conditions``/``finishes`` are sets of the distinct
    non-empty values so callers can apply their own consistency rules.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT ebay_item_id, card_name, set_name, card_number, condition, finish, language "
            "FROM inventory WHERE status = 'available' AND ebay_item_id != ''",
        ).fetchall()

    result: dict[str, dict] = {}
    for r in rows:
        entry = result.setdefault(
            r["ebay_item_id"],
            {
                "card_names": set(),
                "set_names": set(),
                "card_numbers": set(),
                "languages": set(),
                "conditions": set(),
                "finishes": set(),
            },
        )
        for col, key in (
            ("card_name", "card_names"),
            ("set_name", "set_names"),
            ("card_number", "card_numbers"),
            ("language", "languages"),
            ("condition", "conditions"),
            ("finish", "finishes"),
        ):
            val = (r[col] or "").strip()
            if val and (col != "language" or all(r[k] for k in ("card_name", "set_name", "card_number"))):
                entry[key].add(val)

    def _sole(values: set) -> str:
        return next(iter(values)) if len(values) == 1 else ""

    return {
        item_id: {
            "card_name": _sole(e["card_names"]),
            "set_name": _sole(e["set_names"]),
            "card_number": _sole(e["card_numbers"]),
            "language": _sole(e["languages"]),
            "identity_conflicts": {
                field
                for field, values in (
                    ("card_name", e["card_names"]),
                    ("set_name", e["set_names"]),
                    ("card_number", e["card_numbers"]),
                    ("language", e["languages"]),
                )
                if len(values) > 1
            },
            "conditions": e["conditions"],
            "finishes": e["finishes"],
        }
        for item_id, e in result.items()
    }


def get_locations_by_order(order_id: str) -> list[dict]:
    """Find all inventory rows linked to a specific order."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT * FROM inventory WHERE order_id = ? ORDER BY id",
            (order_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_locations_by_orders_batch(order_ids: list[str]) -> dict[str, list[dict]]:
    """Batch-fetch inventory rows for multiple orders in a single query."""
    if not order_ids:
        return {}
    result: dict[str, list[dict]] = {oid: [] for oid in order_ids}
    with get_inventory_db() as conn:
        placeholders = ",".join("?" for _ in order_ids)
        rows = conn.execute(
            f"SELECT * FROM inventory WHERE order_id IN ({placeholders}) ORDER BY id",
            order_ids,
        ).fetchall()
        for r in rows:
            d = dict(r)
            oid = d.get("order_id", "")
            if oid in result:
                result[oid].append(d)
    return result


def search_existing_listing(
    card_name: str,
    set_name: str,
    condition: str,
    finish: str,
    card_number: str = "",
    language: str = "en",
) -> str | None:
    """Find an existing eBay item_id for a card match.

    Language-strict: a JA card must never reuse (and quantity-bump) the EN
    listing that shares its name/set/number.

    Returns the ebay_item_id if found, None otherwise.
    """
    with get_inventory_db() as conn:
        if card_number:
            row = conn.execute(
                "SELECT ebay_item_id FROM inventory "
                "WHERE card_name = ? AND set_name = ? "
                "AND condition = ? AND finish = ? "
                "AND card_number = ? "
                "AND language = ? "
                "AND status = 'available' "
                "LIMIT 1",
                (card_name, set_name, condition, finish, card_number, language or "en"),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT ebay_item_id FROM inventory "
                "WHERE card_name = ? AND set_name = ? "
                "AND condition = ? AND finish = ? "
                "AND language = ? "
                "AND status = 'available' "
                "LIMIT 1",
                (card_name, set_name, condition, finish, language or "en"),
            ).fetchone()
        return row["ebay_item_id"] if row else None


def search_listings_by_card(
    card_name: str,
    set_name: str,
    card_number: str = "",
    language: str = "en",
) -> list[dict]:
    """Find all available inventory listings for a card, regardless of condition/finish.

    Language-strict: JA and EN printings share name/set/number, so matches are
    confined to the requested language.

    Returns distinct listings grouped by ebay_item_id with condition, finish, title,
    and location count.
    """
    with get_inventory_db() as conn:
        if card_number:
            rows = conn.execute(
                "SELECT ebay_item_id, condition, finish, title, "
                "  COUNT(*) AS location_count "
                "FROM inventory "
                "WHERE card_name = ? COLLATE NOCASE "
                "AND set_name = ? COLLATE NOCASE "
                "AND card_number = ? "
                "AND language = ? "
                "AND status = 'available' "
                "AND ebay_item_id IS NOT NULL AND ebay_item_id != '' "
                "GROUP BY ebay_item_id, condition, finish",
                (card_name, set_name, card_number, language or "en"),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT ebay_item_id, condition, finish, title, "
                "  COUNT(*) AS location_count "
                "FROM inventory "
                "WHERE card_name = ? COLLATE NOCASE "
                "AND set_name = ? COLLATE NOCASE "
                "AND language = ? "
                "AND status = 'available' "
                "AND ebay_item_id IS NOT NULL AND ebay_item_id != '' "
                "GROUP BY ebay_item_id, condition, finish",
                (card_name, set_name, language or "en"),
            ).fetchall()
        return [dict(r) for r in rows]


def search_inventory(query: str, limit: int = 40, available_only: bool = True) -> list[dict]:
    """Free-text lookup over held cards, grouped one row per listing.

    Built for the phone's Lookup screen. The desktop equivalent downloads the
    whole inventory (~7.6 MB) and filters it in the browser, which is not a
    thing to do over cellular for a one-card question. Every term has to match
    somewhere in the card's name/set/number/title/location, so "char base 4"
    and "box7-22" both narrow the way you'd expect.
    """
    terms = [t for t in query.split() if t]
    if not terms:
        return []

    where = ["ebay_item_id IS NOT NULL", "ebay_item_id != ''"]
    params: list[str] = []
    if available_only:
        where.append("status = 'available'")
    for term in terms[:6]:
        where.append(
            "(card_name LIKE ? COLLATE NOCASE OR set_name LIKE ? COLLATE NOCASE "
            "OR card_number LIKE ? COLLATE NOCASE OR title LIKE ? COLLATE NOCASE "
            "OR storage_location LIKE ? COLLATE NOCASE)"
        )
        params.extend([f"%{term}%"] * 5)

    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT ebay_item_id, "
            "  MAX(title) AS title, MAX(card_name) AS card_name, MAX(set_name) AS set_name, "
            "  MAX(card_number) AS card_number, MAX(condition) AS condition, MAX(finish) AS finish, "
            "  COUNT(*) AS available_count, "
            "  GROUP_CONCAT(storage_location, '|') AS storage_locations "
            "FROM inventory "
            f"WHERE {' AND '.join(where)} "
            "GROUP BY ebay_item_id "
            "ORDER BY card_name COLLATE NOCASE "
            "LIMIT ?",
            (*params, limit),
        ).fetchall()

    results = []
    for r in rows:
        row = dict(r)
        raw = row.pop("storage_locations", "") or ""
        # Distinct, order-preserving — a listing with four copies in one box
        # should read "Box7-22", not "Box7-22, Box7-22, Box7-22, Box7-22".
        seen: dict[str, None] = {}
        for loc in raw.split("|"):
            if loc:
                seen.setdefault(loc, None)
        row["storage_locations"] = list(seen)
        results.append(row)
    return results


def location_exists(ebay_item_id: str, storage_location: str) -> bool:
    """Check if a specific location is already tracked for a listing."""
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT 1 FROM inventory WHERE ebay_item_id = ? AND storage_location = ? LIMIT 1",
            (ebay_item_id, storage_location),
        ).fetchone()
        return row is not None


def slot_holds_live_card(storage_location: str) -> bool:
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT 1 FROM inventory WHERE storage_location = ? AND status IN ('available', 'sold') LIMIT 1",
            (storage_location,),
        ).fetchone()
        return row is not None


def count_live_locations(ebay_item_id: str) -> int:
    """How many physical copies we currently track for a listing.

    'Live' means not yet shipped -- an available copy sitting in a box, or a
    sold one still owed to a buyer. Callers that would otherwise mint a row
    from a listing's eBay SKU use this to ask "do we already know about this
    listing's stock?", which is the safer question: the SKU is only the label
    of whichever copy the listing was first created from, and it goes stale
    the moment a slot is relabelled or the listing absorbs a copy from
    another box.
    """
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM inventory WHERE ebay_item_id = ? AND status IN ('available', 'sold')",
            (ebay_item_id,),
        ).fetchone()
        return row["n"] if row else 0


# ---------------------------------------------------------------------------
# Bulk / reporting
# ---------------------------------------------------------------------------


def get_all_locations(
    status: str | None = None,
) -> list[dict]:
    """Get all inventory rows, optionally filtered by status."""
    with get_inventory_db() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM inventory WHERE status = ? ORDER BY id",
                (status,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM inventory ORDER BY id").fetchall()
        return [dict(r) for r in rows]


def _identity_rank(row: dict) -> tuple:
    """Sort key picking which row's title and identity represent the group.

    Rows on one listing disagree: a slot added later can carry the corrected card
    while the original row keeps a stale title and blank identity. Taking the
    lowest ``id`` meant the stale row won on age alone — listing 206000000105
    showed "Noctowl … Reverse Holo" from an identity-less 2026-06 row while its
    2026-07 sibling correctly said "Poke Ball Holo". Complete identity wins
    first, then recency; ``id`` only breaks a true tie.

    Sorts descending, so the winner is ``max``.
    """
    complete = 1 if (row.get("card_name") and row.get("set_name") and row.get("card_number")) else 0
    return (complete, row.get("updated_at") or "", row["id"])


def get_inventory_by_listing() -> list[dict]:
    """Get inventory grouped by eBay listing.

    Returns a list of listings, each with its storage locations nested.
    """
    with get_inventory_db() as conn:
        rows = conn.execute("SELECT * FROM inventory ORDER BY ebay_item_id, id").fetchall()

    listings: dict[str, dict] = {}
    best_row: dict[str, dict] = {}
    for row in rows:
        r = dict(row)
        item_id = r["ebay_item_id"] or "unlinked"

        if item_id not in listings:
            listings[item_id] = {
                "ebay_item_id": r["ebay_item_id"],
                "locations": [],
                "available_count": 0,
                "sold_count": 0,
                "shipped_count": 0,
                "sold_at": None,
            }
        if item_id not in best_row or _identity_rank(r) > _identity_rank(best_row[item_id]):
            best_row[item_id] = r

        listings[item_id]["locations"].append(
            {
                "id": r["id"],
                "storage_location": r["storage_location"],
                "status": r["status"],
                "sold_at": r["sold_at"],
                "shipped_at": r.get("shipped_at"),
                "order_id": r["order_id"],
            }
        )

        if r["status"] == "available":
            listings[item_id]["available_count"] += 1
        elif r["status"] == "sold":
            listings[item_id]["sold_count"] += 1
        elif r["status"] == "shipped":
            listings[item_id]["shipped_count"] += 1

        # Track most recent sold_at across locations
        loc_sold_at = r["sold_at"]
        if loc_sold_at:
            cur = listings[item_id]["sold_at"]
            if cur is None or loc_sold_at > cur:
                listings[item_id]["sold_at"] = loc_sold_at

    for item_id, listing in listings.items():
        best = best_row[item_id]
        listing.update(
            {
                "title": best["title"] or "",
                "card_name": best["card_name"],
                "set_name": best["set_name"],
                "card_number": best["card_number"],
                "condition": best["condition"],
                "finish": best["finish"],
                "image_url": best.get("image_url", "") or "",
            }
        )

    return list(listings.values())


def count_by_status() -> dict[str, int]:
    """Count inventory rows by status."""
    with get_inventory_db() as conn:
        rows = conn.execute("SELECT status, COUNT(*) as cnt FROM inventory GROUP BY status").fetchall()
        return {r["status"]: r["cnt"] for r in rows}


def total_count() -> int:
    """Total number of inventory rows."""
    with get_inventory_db() as conn:
        row = conn.execute("SELECT COUNT(*) as cnt FROM inventory").fetchone()
        return row["cnt"] if row else 0


def export_all() -> list[dict]:
    """Full dump of inventory table for backup."""
    return get_all_locations()


# ---------------------------------------------------------------------------
# Channel moves (eBay <-> TCGplayer)
# ---------------------------------------------------------------------------

_CHANNEL_MOVE_JSON_FIELDS = (
    "storage_locations",
    "tcg_row_ids",
    "ebay_row_ids",
    "images",
    "card_summary",
)


def _row_to_move(row: sqlite3.Row) -> dict:
    """Deserialize a channel_moves row, decoding its JSON columns."""
    import json

    d = dict(row)
    for field in _CHANNEL_MOVE_JSON_FIELDS:
        raw = d.get(field)
        try:
            d[field] = json.loads(raw) if raw else None
        except (json.JSONDecodeError, TypeError):
            d[field] = None
    return d


def get_channel_move(move_id: int) -> dict | None:
    with get_inventory_db() as conn:
        row = conn.execute("SELECT * FROM channel_moves WHERE id = ?", (move_id,)).fetchone()
        return _row_to_move(row) if row else None


def get_channel_moves(status: str | None = None) -> list[dict]:
    """List channel moves, optionally filtered by status, newest first."""
    with get_inventory_db() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM channel_moves WHERE status = ? ORDER BY id DESC",
                (status,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM channel_moves ORDER BY id DESC").fetchall()
        return [_row_to_move(r) for r in rows]


def storage_locations_in_open_moves() -> set[str]:
    """Return the set of storage_locations currently tied to an open (awaiting) move.

    Used to reject re-initiating a move on a card already mid-move.
    """
    open_moves = get_channel_moves(status="awaiting_confirmation")
    locs: set[str] = set()
    for move in open_moves:
        for loc in move.get("storage_locations") or []:
            locs.add(loc)
    return locs


# ---------------------------------------------------------------------------
# Unified cross-channel listing registry
# ---------------------------------------------------------------------------


def get_listings_for_storage(storage_location: str) -> list[dict]:
    """All unified listing rows for one physical card, across every platform."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT * FROM listings WHERE storage_location = ? ORDER BY platform",
            (storage_location,),
        ).fetchall()
        return [dict(r) for r in rows]


def active_listings_for_storage(storage_location: str, exclude_platform: str | None = None) -> list[dict]:
    """Live ('listed') unified rows for a physical card, optionally excluding one platform.

    This is what the oversell fan-out queries: "where else is this card still
    advertised?" — pass the platform that just reported the sale as
    ``exclude_platform`` to get the channels that still need a takedown.
    """
    with get_inventory_db() as conn:
        if exclude_platform:
            rows = conn.execute(
                "SELECT * FROM listings WHERE storage_location = ? AND status = 'listed' AND platform != ?",
                (storage_location, exclude_platform),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM listings WHERE storage_location = ? AND status = 'listed'",
                (storage_location,),
            ).fetchall()
        return [dict(r) for r in rows]


def listings_by_platform(platform: str, status: str | None = None) -> list[dict]:
    """All unified listing rows for one platform, optionally filtered by status."""
    with get_inventory_db() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM listings WHERE platform = ? AND status = ? ORDER BY storage_location",
                (platform, status),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM listings WHERE platform = ? ORDER BY storage_location",
                (platform,),
            ).fetchall()
        return [dict(r) for r in rows]


def storage_for_platform_listing(platform: str, platform_listing_id: str) -> str | None:
    """Map a channel's external listing id back to our physical card.

    Used when a marketplace reports a sale by *its* own product/listing id: find
    the live ``listings`` row to learn which storage_location sold, so the oversell
    guard can fan it out. Prefers the most recently updated active row.
    """
    if not platform or not platform_listing_id:
        return None
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT storage_location FROM listings "
            "WHERE platform = ? AND platform_listing_id = ? AND status IN ('listed', 'pending') "
            "ORDER BY updated_at DESC LIMIT 1",
            (platform, str(platform_listing_id)),
        ).fetchone()
        return row["storage_location"] if row else None


def all_listings() -> list[dict]:
    """Every unified listing row, ordered for grouping by physical card."""
    with get_inventory_db() as conn:
        rows = conn.execute("SELECT * FROM listings ORDER BY storage_location, platform").fetchall()
        return [dict(r) for r in rows]


def find_oversell_conflicts() -> list[dict]:
    """Storage locations sold on one platform but still 'listed' on another.

    The reconciliation alarm: a stuck cross-channel takedown means the one
    physical copy is still advertised somewhere after it already sold. Returns
    one entry per offending storage_location with the sold + still-listed sides.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            """SELECT storage_location,
                      GROUP_CONCAT(CASE WHEN status = 'sold' THEN platform END) AS sold_on,
                      GROUP_CONCAT(CASE WHEN status = 'listed' THEN platform END) AS still_listed_on
               FROM listings
               GROUP BY storage_location
               HAVING SUM(CASE WHEN status = 'sold' THEN 1 ELSE 0 END) > 0
                  AND SUM(CASE WHEN status = 'listed' THEN 1 ELSE 0 END) > 0"""
        ).fetchall()
        return [dict(r) for r in rows]
