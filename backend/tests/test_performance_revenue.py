"""Regression tests for line-total revenue handling, order-count dedup, and
markdown attribution windows on the Performance tab.

``order_line_items.price`` stores the eBay *line total* (unit × quantity), so
revenue sums must NOT multiply by quantity again — doing so quadratically
inflates any multi-quantity sale (the bug this guards against).
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import action_effectiveness, performance_insights, portfolio_analytics


def _patched_db(inventory_db_path):
    return patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path)


def _insert_order(conn, order_id, created, status="SHIPPED"):
    conn.execute(
        "INSERT OR IGNORE INTO orders (ebay_order_id, status, total, creation_date) VALUES (?, ?, ?, ?)",
        (order_id, status, 0.0, created.isoformat()),
    )


def _insert_line(conn, order_id, item_id, line_total, qty):
    """Insert one line item whose stored ``price`` is the eBay line total."""
    conn.execute(
        "INSERT INTO order_line_items (order_id, ebay_item_id, title, quantity, price) VALUES (?, ?, ?, ?, ?)",
        (order_id, item_id, f"Card {item_id}", qty, line_total),
    )


class TestLineTotalRevenue:
    def test_multi_quantity_line_not_double_counted(self, inventory_db_path):
        # A qty=3 line whose stored price is the $30 line total must contribute
        # $30 revenue (and 3 units), never $90.
        with _patched_db(inventory_db_path), patch.object(portfolio_analytics, "load_cache", return_value=None):
            from app.db.inventory_db import get_inventory_db

            now = datetime.now(UTC)
            with get_inventory_db() as conn:
                _insert_order(conn, "o1", now - timedelta(days=2))
                _insert_line(conn, "o1", "i1", 30.0, 3)
            kpis = portfolio_analytics.portfolio_kpis(30)
            series = portfolio_analytics.sales_over_time(30)
            seg = portfolio_analytics.segment_breakdown("price_band", 30)

        assert kpis["revenue"] == 30.0
        assert kpis["total_sales"] == 3
        assert sum(b["revenue"] for b in series) == 30.0
        assert sum(b["units"] for b in series) == 3
        assert sum(r["revenue"] for r in seg["rows"]) == 30.0


class TestOrderCountDedup:
    def test_multi_item_order_counts_once(self, inventory_db_path):
        with _patched_db(inventory_db_path), patch.object(portfolio_analytics, "load_cache", return_value=None):
            from app.db.inventory_db import get_inventory_db

            day = datetime.now(UTC) - timedelta(days=2)
            key = day.date().isoformat()
            with get_inventory_db() as conn:
                _insert_order(conn, "o1", day)
                _insert_line(conn, "o1", "i1", 10.0, 1)
                _insert_line(conn, "o1", "i2", 20.0, 1)
                _insert_line(conn, "o1", "i3", 5.0, 1)
            series = portfolio_analytics.sales_over_time(60)

        bucket = next(b for b in series if b["date"] == key)
        assert bucket["orders"] == 1  # one order, three line items
        assert bucket["units"] == 3
        assert bucket["revenue"] == 35.0

    def test_two_same_second_orders_count_twice(self, inventory_db_path):
        with _patched_db(inventory_db_path), patch.object(portfolio_analytics, "load_cache", return_value=None):
            from app.db.inventory_db import get_inventory_db

            ts = datetime.now(UTC) - timedelta(days=2)
            key = ts.date().isoformat()
            with get_inventory_db() as conn:
                # Same item, same timestamp, two genuinely distinct orders.
                _insert_order(conn, "o1", ts)
                _insert_line(conn, "o1", "i1", 10.0, 1)
                _insert_order(conn, "o2", ts)
                _insert_line(conn, "o2", "i1", 10.0, 1)
            series = portfolio_analytics.sales_over_time(60)

        bucket = next(b for b in series if b["date"] == key)
        assert bucket["orders"] == 2  # the old (item+timestamp) key collapsed these to 1


class TestMarkdownAttribution:
    def test_scheduled_window_credits_late_sale(self, inventory_db_path):
        # A markdown logged with its real start/end attributes a sale that lands
        # inside the live window (and surfaces the scheduled discount depth).
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            now = datetime.now(UTC)
            start, end = now - timedelta(days=6), now - timedelta(days=2)
            with get_inventory_db() as conn:
                _insert_order(conn, "anchor", now - timedelta(days=60))
                _insert_line(conn, "anchor", "z", 1.0, 1)
                _insert_order(conn, "o1", now - timedelta(days=3))  # sold mid-markdown
                _insert_line(conn, "o1", "won", 15.0, 1)
                conn.execute(
                    "INSERT INTO listing_action_log (item_id, action, created_at, window_end, detail) "
                    "VALUES ('won', 'markdown', ?, ?, ?)",
                    (start.isoformat(), end.isoformat(), 15.0),
                )
            with patch.object(action_effectiveness, "_baseline_daily_rate", return_value=0.001):
                out = action_effectiveness.action_effectiveness()

        md = next(a for a in out["actions"] if a["action"] == "markdown")
        assert md["wins"] == 1
        assert md["avg_discount_pct"] == 15.0

    def test_legacy_markdown_misses_late_sale(self, inventory_db_path):
        # The pre-fix behaviour: no window_end → the 2-day default closes before
        # a day-3 sale, so the lever undercounts. Guards the contrast.
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            now = datetime.now(UTC)
            with get_inventory_db() as conn:
                _insert_order(conn, "anchor", now - timedelta(days=60))
                _insert_line(conn, "anchor", "z", 1.0, 1)
                _insert_order(conn, "o1", now - timedelta(days=3))
                _insert_line(conn, "o1", "won", 15.0, 1)
                conn.execute(
                    "INSERT INTO listing_action_log (item_id, action, created_at) VALUES ('won', 'markdown', ?)",
                    ((now - timedelta(days=6)).isoformat(),),
                )
            with patch.object(action_effectiveness, "_baseline_daily_rate", return_value=0.001):
                out = action_effectiveness.action_effectiveness()

        md = next(a for a in out["actions"] if a["action"] == "markdown")
        assert md["wins"] == 0


class TestSellThroughWindowComparable:
    def test_normalized_rate_is_window_comparable(self, inventory_db_path):
        # Monthly normalization means a steady ~3-sales/month velocity reads the
        # same at 30d and 365d — not the ~9x the raw rate produced (active count
        # is a present-day snapshot with no window).
        cache = {"items": [{"item_id": f"a{i}"} for i in range(100)]}
        with _patched_db(inventory_db_path), patch.object(portfolio_analytics, "load_cache", return_value=cache):
            from app.db.inventory_db import get_inventory_db

            now = datetime.now(UTC)
            with get_inventory_db() as conn:
                for i in range(1, 37):  # one sale every 10 days over ~360 days
                    _insert_order(conn, f"o{i}", now - timedelta(days=i * 10))
                    _insert_line(conn, f"o{i}", f"s{i}", 5.0, 1)
            r30 = portfolio_analytics.sell_through(30)["sell_through_rate"]
            r365 = portfolio_analytics.sell_through(365)["sell_through_rate"]

        assert r30 > 0 and r365 > 0
        assert 0.5 < r365 / r30 < 2.0


def _insert_sold_inventory(conn, item_id, created, sold_at):
    conn.execute(
        "INSERT INTO inventory (ebay_item_id, storage_location, status, created_at, sold_at) "
        "VALUES (?, ?, 'sold', ?, ?)",
        (item_id, f"loc-{item_id}", created.isoformat(), sold_at.isoformat()),
    )


class TestDaysToSellWindow:
    def test_window_restricts_sample(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            now = datetime.now(UTC)
            with get_inventory_db() as conn:
                _insert_sold_inventory(conn, "r1", now - timedelta(days=10), now - timedelta(days=5))
                _insert_sold_inventory(conn, "r2", now - timedelta(days=120), now - timedelta(days=100))

            d30 = portfolio_analytics.days_to_sell_distribution(30)
            d365 = portfolio_analytics.days_to_sell_distribution(365)
            d_all = portfolio_analytics.days_to_sell_distribution()

        assert d30["sample"] == 1  # only the recent sale falls in the 30d window
        assert d365["sample"] == 2
        assert d_all["sample"] == 2
        assert d30["mean"] == 5.0  # no metric history → anchors to created_at (10d ago)

    def test_empty_returns_null_not_zero(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            out = portfolio_analytics.days_to_sell_distribution(30)
        assert out["sample"] == 0
        assert out["mean"] is None
        assert out["median"] is None


class TestAdListingRoi:
    def test_latest_snapshot_excludes_account_and_flags_losers(self, inventory_db_path):
        from app.db import ads_db

        cache = {
            "items": [
                {"item_id": "i1", "title": "Charizard", "price": 50, "aspects": {"Card Name": "Charizard"}},
                {"item_id": "i2", "title": "Pikachu", "price": 5, "aspects": {"Card Name": "Pikachu"}},
            ]
        }
        with (
            _patched_db(inventory_db_path),
            patch.object(performance_insights.analytics, "load_cache", return_value=cache),
        ):
            ads_db.upsert_ad_metrics(
                [
                    # i1: stale snapshot (must be ignored) + the latest one
                    {"item_id": "i1", "date": "2026-06-01", "ad_fees": 99.0, "sale_amount": 0.0, "impressions": 10},
                    {
                        "item_id": "i1",
                        "date": "2026-06-10",
                        "ad_fees": 2.0,
                        "sale_amount": 50.0,
                        "sales": 1,
                        "impressions": 100,
                    },
                    # i2: spend, zero return → losing, sorts first
                    {"item_id": "i2", "date": "2026-06-10", "ad_fees": 4.0, "sale_amount": 0.0, "impressions": 40},
                    # account sentinel must never appear
                    {"item_id": "__ACCOUNT__", "date": "2026-06-10", "ad_fees": 100.0, "sale_amount": 200.0},
                ]
            )
            out = performance_insights.ad_listing_roi()

        ids = [x["item_id"] for x in out["listings"]]
        assert "__ACCOUNT__" not in ids
        assert ids == ["i2", "i1"]  # worst payback first
        i1 = next(x for x in out["listings"] if x["item_id"] == "i1")
        assert i1["spend"] == 2.0 and i1["roas"] == 25.0  # latest snapshot, not the 99-spend stale row
        i2 = next(x for x in out["listings"] if x["item_id"] == "i2")
        assert i2["roas"] == 0.0  # spend, zero return → 0x (None is reserved for zero spend)
        assert out["as_of"] == "2026-06-10"
