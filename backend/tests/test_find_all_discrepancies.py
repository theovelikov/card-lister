"""Tests for find_all_discrepancies in inventory_service."""

import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.inventory_service import find_all_discrepancies


def _make_cache(*items):
    return {"items": list(items)}


def _cache_item(item_id, title="", quantity=1, quantity_sold=0, sku="", category_id="183454"):
    return {
        "item_id": item_id,
        "title": title,
        "sku": sku,
        "quantity": quantity,
        "quantity_sold": quantity_sold,
        "price": 1.0,
        "image_url": "",
        "category_id": category_id,
    }


def _setup_db(conn, rows):
    """Insert inventory rows into an in-memory DB.

    Each row: (ebay_item_id, title, status).
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ebay_item_id TEXT,
            title TEXT DEFAULT '',
            card_name TEXT,
            set_name TEXT,
            card_number TEXT,
            condition TEXT,
            finish TEXT,
            storage_location TEXT NOT NULL DEFAULT 'test',
            status TEXT DEFAULT 'available',
            sold_at TEXT,
            order_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            image_url TEXT
        )
    """)
    for item_id, title, status in rows:
        conn.execute(
            "INSERT INTO inventory (ebay_item_id, title, status, storage_location) VALUES (?, ?, ?, ?)",
            (item_id, title, status, f"loc-{conn.execute('SELECT COUNT(*) FROM inventory').fetchone()[0]}"),
        )
    conn.commit()


class _InMemoryDB:
    """Context manager that patches get_inventory_db to use in-memory SQLite."""

    def __init__(self, rows):
        self.rows = rows
        self.conn = None

    def __enter__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        _setup_db(self.conn, self.rows)
        self._patcher = patch("app.services.inventory_service.get_inventory_db", return_value=self)
        self._patcher.start()
        return self

    def __exit__(self, *args):
        self._patcher.stop()
        self.conn.close()

    # Make it work as a context manager returned by get_inventory_db()
    def __enter__2(self):
        return self.conn

    def __exit__2(self, *args):
        pass


from contextlib import contextmanager


@contextmanager
def mock_inventory_db(rows):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    _setup_db(conn, rows)

    @contextmanager
    def fake_get_db():
        yield conn

    with patch("app.services.inventory_service.get_inventory_db", fake_get_db):
        yield conn

    conn.close()


@contextmanager
def mock_inventory_db_rows(rows):
    """Like mock_inventory_db but each row is a dict so storage_location (and
    card_number/set_name/finish) can be set — needed to exercise reassignment
    matching (Tier 1 keys off the orphan's storage_location == active SKU)."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    _setup_db(conn, [])  # create the table only
    for r in rows:
        conn.execute(
            "INSERT INTO inventory (ebay_item_id, title, status, storage_location, "
            "card_number, set_name, finish) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                r["ebay_item_id"],
                r.get("title", ""),
                r.get("status", "available"),
                r.get("storage_location", "loc"),
                r.get("card_number"),
                r.get("set_name"),
                r.get("finish"),
            ),
        )
    conn.commit()

    @contextmanager
    def fake_get_db():
        yield conn

    with patch("app.services.inventory_service.get_inventory_db", fake_get_db):
        yield conn

    conn.close()


class TestFindAllDiscrepancies:
    def test_all_matched(self):
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=2, quantity_sold=1),
        )
        rows = [
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "sold"),
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        assert result["summary"]["matched_count"] == 1
        assert result["summary"]["available_mismatch_count"] == 0
        assert result["summary"]["orphan_count"] == 0

    def test_available_mismatch_ebay_under(self):
        """Local has 3 available, eBay shows 1 → ebay_under."""
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=1, quantity_sold=0),
        )
        rows = [
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "available"),
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        assert result["summary"]["available_mismatch_count"] == 1
        mm = result["available_mismatches"][0]
        assert mm["ebay_item_id"] == "A"
        assert mm["ebay_available"] == 1
        assert mm["local_available"] == 3
        assert mm["direction"] == "ebay_under"
        assert mm["gap"] == 2

    def test_available_mismatch_ebay_over(self):
        """eBay shows 5 available, local has 2 → ebay_over."""
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=5, quantity_sold=0),
        )
        rows = [
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "available"),
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        assert result["summary"]["available_mismatch_count"] == 1
        mm = result["available_mismatches"][0]
        assert mm["direction"] == "ebay_over"
        assert mm["gap"] == 3

    def test_ebay_over_oversell_subtype(self):
        """eBay over + local has a sold row eBay's quantity_sold doesn't reflect
        → 'oversell' (a sold copy still advertised; safe to revise down)."""
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=3, quantity_sold=0),
        )
        rows = [
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "sold"),  # local sold (1) > eBay quantity_sold (0)
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        mm = result["available_mismatches"][0]
        assert mm["direction"] == "ebay_over"
        assert mm["subtype"] == "oversell"

    def test_ebay_over_under_recorded_subtype(self):
        """eBay over with no extra local sold rows → 'under_recorded'
        (eBay lists copies never tracked locally; do not auto-touch eBay)."""
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=3, quantity_sold=0),
        )
        rows = [
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "available"),
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        mm = result["available_mismatches"][0]
        assert mm["direction"] == "ebay_over"
        assert mm["subtype"] == "under_recorded"

    def test_ebay_over_sold_out_locally_is_oversell(self):
        """Local stock exhausted (all shipped) but eBay still advertising →
        'oversell' with local_available 0, so the repair flow revises eBay down
        to 0. This is the sold-out-but-live case the reconcile used to skip,
        which let a further copy oversell."""
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=1, quantity_sold=3),
        )
        rows = [
            ("A", "Pikachu", "shipped"),
            ("A", "Pikachu", "shipped"),
            ("A", "Pikachu", "shipped"),
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        assert result["summary"]["available_mismatch_count"] == 1
        mm = result["available_mismatches"][0]
        assert mm["direction"] == "ebay_over"
        assert mm["local_available"] == 0
        assert mm["subtype"] == "oversell"

    def test_ebay_under_has_no_subtype(self):
        """ebay_under mismatches carry no subtype key (only ebay_over splits)."""
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=1, quantity_sold=0),
        )
        rows = [
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "available"),
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        mm = result["available_mismatches"][0]
        assert mm["direction"] == "ebay_under"
        assert "subtype" not in mm

    def test_orphan_detected(self):
        """Row pointing to item_id not in cache → orphan."""
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=1, quantity_sold=0),
        )
        rows = [
            ("A", "Pikachu", "available"),
            ("ended1", "Charizard Holo", "available"),
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        assert result["summary"]["orphan_count"] >= 1
        orphan_ids = {u["ebay_item_id"] for u in result["orphans"]["unmatched"]}
        reassign_ids = {r["old_item_id"] for r in result["orphans"]["reassignments"]}
        assert "ended1" in orphan_ids | reassign_ids

    def test_multiple_discrepancy_types(self):
        """Mix of matched, available mismatch, sold mismatch, and orphan."""
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=1, quantity_sold=1),
            _cache_item("B", "Eevee", quantity=3, quantity_sold=0),
        )
        rows = [
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "sold"),
            ("B", "Eevee", "available"),
            ("C", "Gengar Holo", "available"),
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        assert result["summary"]["matched_count"] == 1  # A matches
        assert result["summary"]["available_mismatch_count"] == 1  # B: ebay 3, local 1
        assert result["summary"]["orphan_count"] >= 1  # C is orphan

    def test_empty_cache(self):
        """All rows are orphans when cache is empty."""
        cache = _make_cache()
        rows = [
            ("A", "Pikachu", "available"),
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        assert result["summary"]["orphan_count"] >= 1
        assert result["summary"]["matched_count"] == 0

    def test_no_local_inventory(self):
        """No local rows → nothing to report."""
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=5),
        )
        with mock_inventory_db([]):
            result = find_all_discrepancies(cache)

        assert result["summary"]["total_checked"] == 0
        assert result["summary"]["matched_count"] == 0
        assert result["summary"]["orphan_count"] == 0

    def test_variation_quantities_aggregated(self):
        """Multiple cache entries with same item_id (variations) get summed."""
        cache = _make_cache(
            _cache_item("A", "Pikachu Holo", quantity=2, quantity_sold=1),
            _cache_item("A", "Pikachu Reverse", quantity=1, quantity_sold=0),
        )
        rows = [
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "sold"),
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        assert result["summary"]["matched_count"] == 1
        assert result["summary"]["available_mismatch_count"] == 0

    def test_reassignment_predicts_qty_no_shared_slots(self):
        """predicted_ebay_qty = target's current avail + the orphan rows that
        actually move (none shared here), so the preview matches execution."""
        # Active relisted target T: eBay qty 2, SKU BOX-T, already has 1 local row.
        cache = _make_cache(_cache_item("T", "Pikachu Base Set", quantity=2, sku="BOX-T"))
        rows = [
            # Orphan OLD (dead on eBay): 2 available rows. storage_location BOX-T
            # matches T's SKU -> deterministic Tier-1 reassign OLD -> T.
            {"ebay_item_id": "OLD", "title": "Pikachu Base Set", "storage_location": "BOX-T"},
            {"ebay_item_id": "OLD", "title": "Pikachu Base Set", "storage_location": "BOX-T-b"},
            # One row already linked to the active target (a different slot).
            {"ebay_item_id": "T", "title": "Pikachu Base Set", "storage_location": "BOX-EXIST"},
        ]
        with mock_inventory_db_rows(rows):
            result = find_all_discrepancies(cache)

        reassigns = result["orphans"]["reassignments"]
        assert len(reassigns) == 1
        r = reassigns[0]
        assert r["old_item_id"] == "OLD"
        assert r["new_item_id"] == "T"
        assert r["available_rows"] == 2
        assert r["target_ebay_qty"] == 2
        # target has 1 row; both orphan slots are new -> 1 + 2 = 3 (a real change).
        assert r["predicted_ebay_qty"] == 3

    def test_reassignment_predicts_qty_with_shared_slot(self):
        """A slot shared by orphan and target must NOT be double-counted — the
        prediction mirrors reassign_listing_rows' skip rule (the Diglett case)."""
        # Active target T: eBay qty 3, SKU == the shared slot, 1 local row there.
        cache = _make_cache(_cache_item("T", "Pikachu Base Set", quantity=3, sku="BOX-SHARED"))
        rows = [
            {"ebay_item_id": "T", "title": "Pikachu Base Set", "storage_location": "BOX-SHARED"},
            # Orphan OLD: 3 rows, one of which is the SAME slot as the target.
            {"ebay_item_id": "OLD", "title": "Pikachu Base Set", "storage_location": "BOX-SHARED"},
            {"ebay_item_id": "OLD", "title": "Pikachu Base Set", "storage_location": "BOX-A"},
            {"ebay_item_id": "OLD", "title": "Pikachu Base Set", "storage_location": "BOX-B"},
        ]
        with mock_inventory_db_rows(rows):
            result = find_all_discrepancies(cache)

        reassigns = result["orphans"]["reassignments"]
        assert len(reassigns) == 1
        r = reassigns[0]
        assert r["available_rows"] == 3
        assert r["target_ebay_qty"] == 3
        # Only BOX-A and BOX-B move (BOX-SHARED is a dup) -> 1 + 2 = 3 == eBay qty,
        # so the preview shows "unchanged" rather than a bogus bump to 4.
        assert r["predicted_ebay_qty"] == 3

    def test_duplicate_slots_detected(self):
        """Two available rows at one storage_location (across listings) are flagged;
        'Missing SKU' collisions are not."""
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=1),
            _cache_item("B", "Pikachu", quantity=1),
        )
        rows = [
            {"ebay_item_id": "A", "title": "Pikachu", "storage_location": "BoxDup"},
            {"ebay_item_id": "B", "title": "Pikachu", "storage_location": "BoxDup"},  # same slot, other listing
            {"ebay_item_id": "A", "title": "Pikachu", "storage_location": "BoxSolo"},
            {"ebay_item_id": "A", "title": "Pikachu", "storage_location": "Missing SKU"},
            {"ebay_item_id": "B", "title": "Pikachu", "storage_location": "Missing SKU"},  # exempt sentinel
        ]
        with mock_inventory_db_rows(rows):
            result = find_all_discrepancies(cache)

        dups = result["duplicate_slots"]
        assert len(dups) == 1
        assert result["summary"]["duplicate_slot_count"] == 1
        assert dups[0]["storage_location"] == "BoxDup"
        assert {r["ebay_item_id"] for r in dups[0]["rows"]} == {"A", "B"}

    def test_mismatches_sorted_by_gap_desc(self):
        cache = _make_cache(
            _cache_item("A", "Pikachu", quantity=1, quantity_sold=0),
            _cache_item("B", "Eevee", quantity=1, quantity_sold=0),
        )
        rows = [
            ("A", "Pikachu", "available"),
            ("A", "Pikachu", "available"),
            ("B", "Eevee", "available"),
            ("B", "Eevee", "available"),
            ("B", "Eevee", "available"),
            ("B", "Eevee", "available"),
        ]
        with mock_inventory_db(rows):
            result = find_all_discrepancies(cache)

        mms = result["available_mismatches"]
        assert len(mms) == 2
        assert mms[0]["gap"] >= mms[1]["gap"]
        assert mms[0]["ebay_item_id"] == "B"
