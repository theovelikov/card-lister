"""Tests for app.db.inventory_db — physical card inventory tracking.

Covers table creation, idempotent add_location, UNIQUE constraint,
duplicate cleanup migration, and core CRUD operations.
"""

import sqlite3
from unittest.mock import patch

import pytest

from app.db.inventory_db import (
    DuplicateSlotError,
    add_location,
    get_available_location,
    get_locations_for_item,
    init_inventory_db,
    location_exists,
    mark_available,
    mark_sold,
    reassign_listing_rows,
    reconcile_with_cache,
    search_existing_listing,
)

# ---------------------------------------------------------------------------
# Table creation & migrations
# ---------------------------------------------------------------------------


def test_init_creates_inventory_table(inventory_db_path):
    """init_inventory_db creates the inventory table with expected columns."""
    conn = sqlite3.connect(str(inventory_db_path))
    cols = {row[1] for row in conn.execute("PRAGMA table_info(inventory)").fetchall()}
    conn.close()
    assert "ebay_item_id" in cols
    assert "storage_location" in cols
    assert "status" in cols
    assert "title" in cols


def test_init_is_idempotent(inventory_db_path):
    """Calling init_inventory_db twice does not error."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        init_inventory_db()  # second call
    conn = sqlite3.connect(str(inventory_db_path))
    count = conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0]
    conn.close()
    assert count == 0


def test_unique_index_created(inventory_db_path):
    """The partial UNIQUE index on (ebay_item_id, storage_location) exists."""
    conn = sqlite3.connect(str(inventory_db_path))
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_inv_item_storage_uniq'").fetchone()
    conn.close()
    assert row is not None


# ---------------------------------------------------------------------------
# add_location — idempotency
# ---------------------------------------------------------------------------


def test_add_location_returns_row_id(inventory_db_path):
    """First insert returns an integer row id."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        row_id = add_location(
            ebay_item_id="ITEM-1",
            storage_location="Box1 - 1-5",
            card_name="Pikachu",
            set_name="Base Set",
        )
    assert isinstance(row_id, int)
    assert row_id > 0


def test_add_location_idempotent(inventory_db_path):
    """Second call with same (item_id, location) returns None, only 1 row."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        first = add_location(
            ebay_item_id="ITEM-1",
            storage_location="Box1 - 1-5",
            card_name="Pikachu",
            set_name="Base Set",
        )
        second = add_location(
            ebay_item_id="ITEM-1",
            storage_location="Box1 - 1-5",
            card_name="Pikachu",
            set_name="Base Set",
        )
    assert isinstance(first, int)
    assert second is None

    conn = sqlite3.connect(str(inventory_db_path))
    count = conn.execute(
        "SELECT COUNT(*) FROM inventory WHERE ebay_item_id='ITEM-1' AND storage_location='Box1 - 1-5'"
    ).fetchone()[0]
    conn.close()
    assert count == 1


def test_add_location_different_locations(inventory_db_path):
    """Same item_id + different storage locations = separate rows."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        id1 = add_location(ebay_item_id="ITEM-1", storage_location="Box1 - 1-5")
        id2 = add_location(ebay_item_id="ITEM-1", storage_location="Box1 - 1-6")
    assert isinstance(id1, int)
    assert isinstance(id2, int)
    assert id1 != id2


def test_add_location_blocks_duplicate_slot_across_items(inventory_db_path):
    """A second AVAILABLE card in a slot already held by another listing is refused
    (the silent double-count from false-ended relists / stale-label collisions)."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        id1 = add_location(ebay_item_id="ITEM-1", storage_location="Box1 - 1-5")
        assert isinstance(id1, int)
        with pytest.raises(DuplicateSlotError):
            add_location(ebay_item_id="ITEM-2", storage_location="Box1 - 1-5")


def test_add_location_allows_slot_when_existing_not_available(inventory_db_path):
    """If the slot's existing row is no longer available (sold/ended), the slot is
    free, so a different listing may reuse it."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(ebay_item_id="ITEM-1", storage_location="Box1 - 1-5")
        conn = sqlite3.connect(str(inventory_db_path))
        conn.execute("UPDATE inventory SET status='ended' WHERE ebay_item_id='ITEM-1'")
        conn.commit()
        conn.close()
        id2 = add_location(ebay_item_id="ITEM-2", storage_location="Box1 - 1-5")
    assert isinstance(id2, int)


def test_add_location_missing_sku_cross_item_allowed(inventory_db_path):
    """'Missing SKU' is a shared sentinel, not a real slot — never blocked."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        id1 = add_location(ebay_item_id="ITEM-1", storage_location="Missing SKU")
        id2 = add_location(ebay_item_id="ITEM-2", storage_location="Missing SKU")
    assert isinstance(id1, int)
    assert isinstance(id2, int)


def test_missing_sku_exempt_from_unique(inventory_db_path):
    """Multiple 'Missing SKU' rows for the same item_id are allowed."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        id1 = add_location(ebay_item_id="ITEM-1", storage_location="Missing SKU")
        id2 = add_location(ebay_item_id="ITEM-1", storage_location="Missing SKU")
    # Both should succeed — "Missing SKU" is exempt from UNIQUE constraint.
    # However, the application-level dedup check in add_location() will
    # still detect the exact (item_id, "Missing SKU") match and return None
    # for the second call.  This is acceptable because duplicate "Missing SKU"
    # rows are noise anyway.
    assert isinstance(id1, int)
    # The app-level check catches this duplicate:
    assert id2 is None


def test_unique_constraint_raw_insert(inventory_db_path):
    """Raw SQL INSERT of a duplicate raises IntegrityError (DB-level guard)."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(ebay_item_id="ITEM-1", storage_location="Box1 - 1-5")

    conn = sqlite3.connect(str(inventory_db_path))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO inventory (ebay_item_id, storage_location) VALUES ('ITEM-1', 'Box1 - 1-5')")
    conn.close()


# ---------------------------------------------------------------------------
# location_exists
# ---------------------------------------------------------------------------


def test_location_exists_true(inventory_db_path):
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(ebay_item_id="ITEM-1", storage_location="Box1 - 1-5")
        assert location_exists("ITEM-1", "Box1 - 1-5") is True


def test_location_exists_false(inventory_db_path):
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        assert location_exists("ITEM-999", "Box1 - 1-5") is False


# ---------------------------------------------------------------------------
# search_existing_listing
# ---------------------------------------------------------------------------


def test_search_existing_listing_found(inventory_db_path):
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(
            ebay_item_id="ITEM-1",
            storage_location="Box1 - 1-5",
            card_name="Pikachu",
            set_name="Base Set",
            condition="NM",
            finish="Normal",
        )
        result = search_existing_listing("Pikachu", "Base Set", "NM", "Normal")
    assert result == "ITEM-1"


def test_search_existing_listing_not_found(inventory_db_path):
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        result = search_existing_listing("Missing", "Card", "NM", "Normal")
    assert result is None


# ---------------------------------------------------------------------------
# get_locations_for_item
# ---------------------------------------------------------------------------


def test_get_locations_for_item(inventory_db_path):
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(ebay_item_id="ITEM-1", storage_location="Box1 - 1-5")
        add_location(ebay_item_id="ITEM-1", storage_location="Box1 - 1-6")
        locs = get_locations_for_item("ITEM-1")
    assert len(locs) == 2
    assert {l["storage_location"] for l in locs} == {"Box1 - 1-5", "Box1 - 1-6"}


# ---------------------------------------------------------------------------
# get_available_location (FIFO)
# ---------------------------------------------------------------------------


def test_get_available_location_fifo(inventory_db_path):
    """get_available_location returns the first (lowest id) available row."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(ebay_item_id="ITEM-1", storage_location="Box1 - 1-5")
        add_location(ebay_item_id="ITEM-1", storage_location="Box1 - 1-6")
        loc = get_available_location("ITEM-1")
    assert loc is not None
    assert loc["storage_location"] == "Box1 - 1-5"


# ---------------------------------------------------------------------------
# mark_sold / mark_available
# ---------------------------------------------------------------------------


def test_mark_sold_and_available(inventory_db_path):
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        row_id = add_location(ebay_item_id="ITEM-1", storage_location="Box1 - 1-5")
        mark_sold(row_id, order_id="ORDER-1")

        loc = get_available_location("ITEM-1")
        assert loc is None  # no available locations

        mark_available(row_id)
        loc = get_available_location("ITEM-1")
        assert loc is not None
        assert loc["storage_location"] == "Box1 - 1-5"


# ---------------------------------------------------------------------------
# Migration: duplicate cleanup
# ---------------------------------------------------------------------------


def test_migration_cleans_duplicates(tmp_path):
    """Re-running init_inventory_db cleans up pre-existing duplicate rows."""
    db_path = tmp_path / "inventory_dupes.db"

    # Create the DB without the UNIQUE index first
    conn = sqlite3.connect(str(db_path))
    conn.execute("""
        CREATE TABLE inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ebay_item_id TEXT,
            title TEXT DEFAULT '',
            card_name TEXT,
            set_name TEXT,
            card_number TEXT,
            condition TEXT,
            finish TEXT,
            storage_location TEXT NOT NULL,
            status TEXT DEFAULT 'available',
            sold_at TEXT,
            order_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # Insert duplicates
    conn.execute("INSERT INTO inventory (ebay_item_id, storage_location) VALUES ('A', 'loc1')")
    conn.execute("INSERT INTO inventory (ebay_item_id, storage_location) VALUES ('A', 'loc1')")
    conn.execute("INSERT INTO inventory (ebay_item_id, storage_location) VALUES ('A', 'loc2')")
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0] == 3
    conn.close()

    # Run migration
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", db_path):
        init_inventory_db()

    conn = sqlite3.connect(str(db_path))
    rows = conn.execute("SELECT storage_location FROM inventory WHERE ebay_item_id='A' ORDER BY id").fetchall()
    conn.close()
    # Should be 2 unique rows: loc1 (kept lowest id) and loc2
    assert len(rows) == 2
    assert [r[0] for r in rows] == ["loc1", "loc2"]


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


def test_reconcile_matched(inventory_db_path):
    """Listings that match show up in matched count."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(ebay_item_id="ITEM-1", storage_location="Box1-1")
        add_location(ebay_item_id="ITEM-1", storage_location="Box1-2")

        cache = {
            "items": [
                {"item_id": "ITEM-1", "quantity": 2, "category_id": "183454", "title": "Test", "sku": "Box1-1"},
            ]
        }
        result = reconcile_with_cache(cache)

    assert result["matched"] == 1
    assert len(result["ebay_over"]) == 0
    assert len(result["ebay_under"]) == 0


def test_reconcile_ebay_over(inventory_db_path):
    """eBay has more than local DB tracks."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(ebay_item_id="ITEM-1", storage_location="Box1-1")

        cache = {
            "items": [
                {"item_id": "ITEM-1", "quantity": 3, "category_id": "183454", "title": "Test Card", "sku": "Box1-1"},
            ]
        }
        result = reconcile_with_cache(cache)

    assert result["matched"] == 0
    assert len(result["ebay_over"]) == 1
    assert result["ebay_over"][0]["gap"] == 2
    assert result["total_over_gap"] == 2


def test_reconcile_ebay_under(inventory_db_path):
    """Local DB has more than eBay."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(ebay_item_id="ITEM-1", storage_location="Box1-1")
        add_location(ebay_item_id="ITEM-1", storage_location="Box1-2")
        add_location(ebay_item_id="ITEM-1", storage_location="Box1-3")

        cache = {
            "items": [
                {"item_id": "ITEM-1", "quantity": 1, "category_id": "183454", "title": "Test Card", "sku": "Box1-1"},
            ]
        }
        result = reconcile_with_cache(cache)

    assert result["matched"] == 0
    assert len(result["ebay_under"]) == 1
    assert result["ebay_under"][0]["gap"] == 2
    assert result["total_under_gap"] == 2


def test_reconcile_ignores_non_ccg(inventory_db_path):
    """Non-CCG Singles listings are excluded."""
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        add_location(ebay_item_id="ITEM-1", storage_location="Box1-1")

        cache = {
            "items": [
                {"item_id": "ITEM-1", "quantity": 5, "category_id": "999999", "title": "Not a card", "sku": "Box1-1"},
            ]
        }
        result = reconcile_with_cache(cache)

    assert result["matched"] == 0
    assert len(result["ebay_over"]) == 0


# ---------------------------------------------------------------------------
# reassign_listing_rows — collision-safe migration
# ---------------------------------------------------------------------------


def _raw_insert(db_path, item_id, storage, status="available"):
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO inventory (ebay_item_id, storage_location, status) VALUES (?, ?, ?)",
        (item_id, storage, status),
    )
    conn.commit()
    conn.close()


def test_reassign_listing_rows_moves_and_retires_shared_slot(inventory_db_path):
    """Non-shared slots migrate to the target; a slot already on the target is
    skipped AND the phantom is marked ended so it stops re-orphaning."""
    # Raw inserts: add_location would (correctly) block the shared-slot setup.
    _raw_insert(inventory_db_path, "NEW", "SHARED")
    _raw_insert(inventory_db_path, "OLD", "SHARED")
    _raw_insert(inventory_db_path, "OLD", "A")
    _raw_insert(inventory_db_path, "OLD", "B")

    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
        moved = reassign_listing_rows("OLD", "NEW", retire_phantoms=True)
        new_rows = get_locations_for_item("NEW")
        old_rows = get_locations_for_item("OLD")

    assert moved == 2  # A and B moved; SHARED skipped
    new_avail = {r["storage_location"] for r in new_rows if r["status"] == "available"}
    assert new_avail == {"SHARED", "A", "B"}
    # The skipped phantom on the dead listing is retired, not left available.
    old_shared = [r for r in old_rows if r["storage_location"] == "SHARED"]
    assert old_shared and old_shared[0]["status"] == "ended"
