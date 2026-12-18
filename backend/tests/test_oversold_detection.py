"""``find_oversold_orders`` must flag only sales we genuinely can't fill.

The detector works by elimination: a paid, unshipped line item with no reserved
copy and no available copy left is an oversell. Both of those checks are
vacuously true when the app holds *no* inventory rows for the listing at all, so
a listing created directly on eBay — no SKU, no row ever created — used to read
exactly like one whose stock ran out. Nothing could ever clear it either, so the
nightly audit re-raised the same false alarm forever.

The reserved-copy check has a second blind spot: order_sync can reserve a copy by
storage slot when a combine changed the listing's item id, leaving the reserved
row under a *different* ebay_item_id than the line item carries.

These tests pin both, plus the true-positive that must keep firing.
"""

import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.inventory_service import find_oversold_orders

ORDER_ID = "12-00000-00001"
ITEM_ID = "206000000108"


@contextmanager
def mock_db(inventory=(), line_item=None, order_status="AWAITING_SHIPMENT"):
    """In-memory stand-in for the inventory DB, seeded with one order.

    ``inventory`` is a list of dicts (ebay_item_id/status/storage_location/
    order_id); ``line_item`` overrides the single line item's fields.
    """
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ebay_item_id TEXT, title TEXT DEFAULT '',
            storage_location TEXT NOT NULL, status TEXT DEFAULT 'available',
            order_id TEXT
        );
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ebay_order_id TEXT UNIQUE NOT NULL, status TEXT NOT NULL,
            buyer_name TEXT, ship_to_name TEXT, ship_to_city TEXT,
            ship_to_state TEXT, creation_date TEXT
        );
        CREATE TABLE order_line_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id TEXT NOT NULL, ebay_item_id TEXT NOT NULL,
            title TEXT, sku TEXT, quantity INTEGER DEFAULT 1
        );
        """
    )
    conn.execute(
        "INSERT INTO orders (ebay_order_id, status, buyer_name, creation_date) VALUES (?, ?, ?, ?)",
        (ORDER_ID, order_status, "Kasten Welsh", "2026-08-09T16:55:23.000Z"),
    )
    li = {"ebay_item_id": ITEM_ID, "title": "Plusle 2006 World Championship", "sku": "B1 - C164"}
    li.update(line_item or {})
    conn.execute(
        "INSERT INTO order_line_items (order_id, ebay_item_id, title, sku) VALUES (?, ?, ?, ?)",
        (ORDER_ID, li["ebay_item_id"], li["title"], li["sku"]),
    )
    for row in inventory:
        conn.execute(
            "INSERT INTO inventory (ebay_item_id, storage_location, status, order_id) VALUES (?, ?, ?, ?)",
            (
                row.get("ebay_item_id", ITEM_ID),
                row.get("storage_location", "B1 - C164"),
                row.get("status", "available"),
                row.get("order_id"),
            ),
        )
    conn.commit()

    @contextmanager
    def fake_get_db():
        yield conn

    with patch("app.services.inventory_service.get_inventory_db", fake_get_db):
        yield conn

    conn.close()


def test_genuine_oversell_is_flagged():
    """Rows exist for the listing, but every copy is gone and none is reserved."""
    with mock_db(inventory=[{"status": "shipped", "order_id": "some-older-order"}]):
        oversold = find_oversold_orders()

    assert [o["ebay_order_id"] for o in oversold] == [ORDER_ID]
    assert oversold[0]["ebay_item_id"] == ITEM_ID


def test_untracked_ebay_native_listing_is_not_oversold():
    """A listing created outside the app has zero rows — nothing to oversell.

    Regression guard: both NOT EXISTS clauses are vacuously true here, which is
    what made these permanent false positives.
    """
    with mock_db(inventory=[], line_item={"sku": ""}):
        assert find_oversold_orders() == []


def test_untracked_listing_not_rescued_by_an_unrelated_listings_rows():
    """The EXISTS guard must key on this line item's own ebay_item_id."""
    with mock_db(inventory=[{"ebay_item_id": "999999999999", "status": "available"}], line_item={"sku": ""}):
        assert find_oversold_orders() == []


def test_copy_reserved_under_a_different_item_id_is_not_oversold():
    """order_sync reserves by storage slot after a combine changes the item id.

    The copy is physically set aside, so this is not an unfulfillable sale.
    """
    with mock_db(
        inventory=[
            # Reserved to our order, but the listing's id moved after a combine.
            {"ebay_item_id": "111111111111", "storage_location": "B1 - C164", "status": "sold", "order_id": ORDER_ID},
            # A sold-out row under the original id keeps the other clauses true.
            {"status": "shipped", "order_id": "older"},
        ]
    ):
        assert find_oversold_orders() == []


def test_missing_sku_sentinel_does_not_clear_an_oversell():
    """'Missing SKU' is a shared bucket, not a slot — it must not match by SKU."""
    with mock_db(
        inventory=[
            # Reserved to a *different* order, parked in the shared sentinel slot.
            {
                "ebay_item_id": "111111111111",
                "storage_location": "Missing SKU",
                "status": "sold",
                "order_id": "another-order",
            },
            {"status": "shipped", "order_id": "older"},
        ],
        line_item={"sku": "Missing SKU"},
    ):
        assert [o["ebay_order_id"] for o in find_oversold_orders()] == [ORDER_ID]


def test_copy_reserved_for_this_order_is_not_oversold():
    with mock_db(inventory=[{"status": "sold", "order_id": ORDER_ID}]):
        assert find_oversold_orders() == []


def test_available_stock_remaining_is_not_oversold():
    with mock_db(inventory=[{"status": "available"}]):
        assert find_oversold_orders() == []


def test_shipped_order_is_not_reported():
    """Only paid-and-owed sales are in scope."""
    with mock_db(inventory=[{"status": "shipped", "order_id": "older"}], order_status="SHIPPED"):
        assert find_oversold_orders() == []


def test_missing_order_tables_report_nothing():
    """Isolated contexts without the orders tables must not raise."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE inventory (id INTEGER PRIMARY KEY, ebay_item_id TEXT, storage_location TEXT)")

    @contextmanager
    def fake_get_db():
        yield conn

    with patch("app.services.inventory_service.get_inventory_db", fake_get_db):
        assert find_oversold_orders() == []
    conn.close()
