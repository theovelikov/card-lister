"""Tests for the Store Insights suite: slow-day analytics, WoW deltas,
inventory aging, pricing rollup, sold-vs-market, and action effectiveness."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import action_effectiveness, performance_insights

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _insert_sale(conn, order_id: str, item_id: str, price: float, qty: int, created: datetime, status: str = "SHIPPED"):
    conn.execute(
        "INSERT OR IGNORE INTO orders (ebay_order_id, status, total, creation_date) VALUES (?, ?, ?, ?)",
        (order_id, status, price * qty, created.isoformat()),
    )
    conn.execute(
        "INSERT INTO order_line_items (order_id, ebay_item_id, title, quantity, price) VALUES (?, ?, ?, ?, ?)",
        (order_id, item_id, f"Card {item_id}", qty, price),
    )


def _patched_db(inventory_db_path):
    return patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path)


# ---------------------------------------------------------------------------
# slow_day_insights
# ---------------------------------------------------------------------------


class TestSlowDayInsights:
    def test_slow_day_detected(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            tz = performance_insights.seller_tz()
            now = datetime.now(tz)
            with get_inventory_db() as conn:
                # Strong sales every Saturday, nothing on weekdays.
                n = 0
                for back in range(1, 60):
                    day = now - timedelta(days=back)
                    if day.weekday() == 5:
                        n += 1
                        _insert_sale(conn, f"o{n}", f"i{n}", 20.0, 1, day.replace(hour=12))
            out = performance_insights.slow_day_insights(60)
        assert out["has_data"]
        sat = next(d for d in out["by_dow"] if d["dow"] == 5)
        assert sat["index"] > 1.0
        # Every weekday is slow relative to Saturday-only revenue.
        assert 0 in out["slow_days"] and 1 in out["slow_days"]
        assert out["weekend_avg"] > out["weekday_avg"]

    def test_timezone_shifts_weekday(self, inventory_db_path):
        # Monday 01:00 UTC is still Sunday evening US/Eastern. Use the most
        # recent such Monday so the sale always falls inside the 30-day window
        # (a hardcoded date silently aged out of it and zeroed the series).
        now = datetime.now(UTC)
        monday = (now - timedelta(days=now.weekday())).replace(hour=1, minute=0, second=0, microsecond=0)
        if monday > now:  # it's Monday before 01:00 UTC
            monday -= timedelta(days=7)
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            with get_inventory_db() as conn:
                _insert_sale(conn, "o1", "i1", 50.0, 1, monday)
            out = performance_insights.slow_day_insights(30)
        sun = next(d for d in out["by_dow"] if d["dow"] == 6)
        mon = next(d for d in out["by_dow"] if d["dow"] == 0)
        assert sun["revenue"] == 50.0
        assert mon["revenue"] == 0.0

    def test_empty_orders(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            out = performance_insights.slow_day_insights(30)
        assert not out["has_data"]
        assert out["slow_days"] == []


# ---------------------------------------------------------------------------
# wow_deltas
# ---------------------------------------------------------------------------


class TestWowDeltas:
    def test_revenue_delta(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            now = datetime.now(UTC)
            with get_inventory_db() as conn:
                _insert_sale(conn, "o1", "i1", 30.0, 1, now - timedelta(days=2))
                _insert_sale(conn, "o2", "i2", 10.0, 1, now - timedelta(days=9))
            out = performance_insights.wow_deltas()
        assert out["current"]["revenue"] == 30.0
        assert out["previous"]["revenue"] == 10.0
        assert out["delta_pct"]["revenue"] == 200.0

    def test_zero_previous_is_null_delta(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            with get_inventory_db() as conn:
                _insert_sale(conn, "o1", "i1", 30.0, 1, datetime.now(UTC) - timedelta(days=1))
            out = performance_insights.wow_deltas()
        assert out["delta_pct"]["revenue"] is None


# ---------------------------------------------------------------------------
# sales_cadence
# ---------------------------------------------------------------------------


class TestSalesCadence:
    def test_same_weekday_vs_last_week(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            tz = performance_insights.seller_tz()
            d = (datetime.now(tz) - timedelta(days=1)).replace(hour=12)  # yesterday, inside the 14d window
            d_prev = d - timedelta(days=7)  # same weekday, a week earlier
            with get_inventory_db() as conn:
                _insert_sale(conn, "a1", "i1", 5.0, 1, d)
                _insert_sale(conn, "a2", "i2", 5.0, 1, d)  # two distinct orders same day
                _insert_sale(conn, "b1", "i3", 5.0, 1, d_prev)  # one order same weekday last week
            out = performance_insights.sales_cadence()
        assert out["has_data"]
        row = next(r for r in out["daily"] if r["date"] == d.date().isoformat())
        assert row["orders"] == 2
        assert row["prev_orders"] == 1
        assert row["delta_pct"] == 100.0
        # Eight weeks, the current one flagged partial.
        assert len(out["weekly"]) == 8
        assert out["weekly"][-1]["partial"] is True

    def test_multi_item_order_counts_once(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            tz = performance_insights.seller_tz()
            day = (datetime.now(tz) - timedelta(days=1)).replace(hour=12)
            with get_inventory_db() as conn:
                _insert_sale(conn, "o1", "i1", 3.0, 1, day)  # order o1, line item 1
                conn.execute(
                    "INSERT INTO order_line_items (order_id, ebay_item_id, title, quantity, price) VALUES (?,?,?,?,?)",
                    ("o1", "i2", "Card i2", 1, 3.0),  # same order, second line item
                )
            out = performance_insights.sales_cadence()
        row = next(r for r in out["daily"] if r["date"] == day.date().isoformat())
        assert row["orders"] == 1
        assert row["revenue"] == 6.0

    def test_empty_orders(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            out = performance_insights.sales_cadence()
        assert not out["has_data"]
        assert len(out["weekly"]) == 8
        assert all(r["orders"] == 0 for r in out["daily"])


# ---------------------------------------------------------------------------
# relist_check
# ---------------------------------------------------------------------------


class TestRelistCheck:
    def test_counts_distinct_reindexed_and_sold(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            with get_inventory_db() as conn:
                for iid in ("a", "b", "c"):
                    conn.execute(
                        "INSERT INTO listing_action_log (item_id, action, created_at) VALUES (?, 'reindex', ?)",
                        (iid, "2026-06-23T12:00:00"),
                    )
                # a second reindex of 'a' must not double-count it
                conn.execute(
                    "INSERT INTO listing_action_log (item_id, action, created_at) VALUES ('a','reindex','2026-06-24T12:00:00')"
                )
                # a non-reindex action must be ignored
                conn.execute(
                    "INSERT INTO listing_action_log (item_id, action, created_at) VALUES ('z','optimize','2026-06-23T12:00:00')"
                )
                # 'b' recorded a sale; 'a' has a metrics row but never sold
                conn.execute(
                    "INSERT INTO listing_metrics_daily (item_id, date, quantity_sold) VALUES ('b','2026-06-20',2)"
                )
                conn.execute(
                    "INSERT INTO listing_metrics_daily (item_id, date, quantity_sold) VALUES ('a','2026-06-20',0)"
                )
            out = performance_insights.relist_check()
        assert out["has_data"]
        assert out["reindexed"] == 3
        assert out["sold"] == 1
        assert out["sold_pct"] == round(1 / 3 * 100, 1)

    def test_empty(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            out = performance_insights.relist_check()
        assert out["has_data"] is False
        assert out["reindexed"] == 0
        assert out["sold"] == 0


# ---------------------------------------------------------------------------
# inventory_aging
# ---------------------------------------------------------------------------


def _cache_item(item_id: str, age_days: int, price: float, qty: int = 1, **extra):
    start = (datetime.now(UTC) - timedelta(days=age_days)).isoformat()
    return {
        "item_id": item_id,
        "title": f"Card {item_id}",
        "price": price,
        "quantity": qty,
        "start_time": start,
        "aspects": {},
        **extra,
    }


class TestInventoryAging:
    def test_buckets_and_dead_stock(self, inventory_db_path):
        items = [
            _cache_item("fresh", 5, 10.0),
            _cache_item("mid", 45, 20.0),
            _cache_item("dead", 120, 30.0),
        ]
        with (
            _patched_db(inventory_db_path),
            patch.object(performance_insights.analytics, "load_cache", return_value={"items": items}),
        ):
            out = performance_insights.inventory_aging()
        labels = {b["label"]: b for b in out["buckets"]}
        assert labels["0–30d"]["count"] == 1
        assert labels["31–60d"]["count"] == 1
        assert labels["90d+"]["count"] == 1
        assert labels["90d+"]["value"] == 30.0
        # 120-day listing with no traffic at all = dead stock.
        assert out["dead_stock_count"] == 1
        dead = out["dead_stock"][0]
        assert dead["item_id"] == "dead"
        # No market target / overpricing signal — dead from invisibility, so the
        # lever is a visibility refresh, not a (possibly no-op) price drop.
        assert dead["recommended_action"] == "reindex"
        assert dead["suggested_price"] is None

    def test_watched_listing_is_not_dead(self, inventory_db_path):
        from app.db import metrics_db

        items = [_cache_item("watched", 120, 30.0)]
        with (
            _patched_db(inventory_db_path),
            patch.object(performance_insights.analytics, "load_cache", return_value={"items": items}),
        ):
            metrics_db.upsert_daily_metrics(
                [{"item_id": "watched", "date": datetime.now(UTC).date().isoformat(), "views": 40, "watchers": 3}]
            )
            out = performance_insights.inventory_aging()
        assert out["dead_stock_count"] == 0

    def test_unknown_start_time_counted_separately(self, inventory_db_path):
        items = [{"item_id": "x", "title": "?", "price": 5.0, "quantity": 1, "aspects": {}}]
        with (
            _patched_db(inventory_db_path),
            patch.object(performance_insights.analytics, "load_cache", return_value={"items": items}),
        ):
            out = performance_insights.inventory_aging()
        assert out["unknown_age_count"] == 1
        assert sum(b["count"] for b in out["buckets"]) == 0


# ---------------------------------------------------------------------------
# pricing_rollup
# ---------------------------------------------------------------------------


class TestPricingRollup:
    def test_aggregates_overpriced(self):
        audit = {
            "scanned_at": datetime.now(UTC).timestamp(),
            "items": [
                {"item_id": "a", "direction": "overpriced", "difference": 4.0, "target_price": 8.0},
                {"item_id": "b", "direction": "overpriced", "difference": 2.0, "target_price": 10.0},
                {"item_id": "c", "direction": "underpriced", "difference": -1.0, "target_price": 5.0},
            ],
        }
        with patch("app.services.price_audit.load_cached_audit", return_value=audit):
            out = performance_insights.pricing_rollup({"a"})
        assert out["available"]
        assert out["overpriced_count"] == 2
        assert out["total_over_market"] == 6.0
        assert out["overlap_with_stale"] == 1
        assert not out["stale"]

    def test_old_audit_flagged_stale(self):
        audit = {"scanned_at": datetime.now(UTC).timestamp() - 3 * 86400, "items": []}
        with patch("app.services.price_audit.load_cached_audit", return_value=audit):
            out = performance_insights.pricing_rollup()
        assert out["stale"]

    def test_no_audit(self):
        with patch("app.services.price_audit.load_cached_audit", return_value=None):
            assert performance_insights.pricing_rollup() == {"available": False}


# ---------------------------------------------------------------------------
# sold_vs_market
# ---------------------------------------------------------------------------


class TestSoldVsMarket:
    def test_premium_segments(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            now = datetime.now(UTC)
            with get_inventory_db() as conn:
                for i in range(3):
                    _insert_sale(conn, f"o{i}", f"i{i}", 11.0, 1, now - timedelta(days=i + 1))
                conn.execute("UPDATE order_line_items SET market_price = 10.0, market_source = 'sale_sync'")
            out = performance_insights.sold_vs_market(30)
        assert out["has_data"]
        assert out["covered"] == 3
        assert out["overall_median_premium_pct"] == 10.0
        raw = next(s for s in out["segments"] if s["dimension"] == "graded" and s["key"] == "Raw")
        assert raw["signal"] == "sells_above_market"
        assert raw["proxy_share"] == 0.0

    def test_penny_cards_excluded_from_premium(self, inventory_db_path):
        # A $0.10-market common selling at the ~$1.25 eBay floor is not a
        # "+1150% premium" — it's floor noise and must not skew the analysis.
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            now = datetime.now(UTC)
            with get_inventory_db() as conn:
                _insert_sale(conn, "o1", "penny", 1.25, 1, now - timedelta(days=1))
                conn.execute(
                    "UPDATE order_line_items SET market_price = 0.10, target_price = 1.30, market_source = 'sale_sync'"
                )
            out = performance_insights.sold_vs_market(30)
        assert out["covered"] == 0
        assert out["floor_excluded"] == 1
        # …but it still counts toward realized-vs-target.
        assert out["median_vs_target_pct"] is not None

    def test_unstamped_rows_excluded(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            with get_inventory_db() as conn:
                _insert_sale(conn, "o1", "i1", 11.0, 1, datetime.now(UTC) - timedelta(days=1))
            out = performance_insights.sold_vs_market(30)
        assert not out["has_data"]


# ---------------------------------------------------------------------------
# finances rollup
# ---------------------------------------------------------------------------


class TestFinancesRollup:
    def _txns(self):
        return [
            {
                "transactionType": "SALE",
                "orderId": "ord1",
                "transactionDate": "2026-06-01T12:00:00.000Z",
                "orderLineItems": [
                    {
                        "lineItemId": "li1",
                        "marketplaceFees": [
                            {"feeType": "FINAL_VALUE_FEE", "amount": {"value": "1.50"}},
                            {"feeType": "FINAL_VALUE_FEE_FIXED_PER_ORDER", "amount": {"value": "0.30"}},
                        ],
                    }
                ],
            },
            {
                "transactionType": "SHIPPING_LABEL",
                "orderId": "ord1",
                "amount": {"value": "1.11"},
                "bookingEntry": "DEBIT",
            },
            {"transactionType": "REFUND", "orderId": "ord1", "amount": {"value": "2.00"}},
        ]

    def test_rollup(self):
        from app.services.ebay_finances import rollup_order_financials

        out = rollup_order_financials(self._txns())
        b = out["ord1"]
        assert b["total_fees"] == 1.8
        assert b["shipping_cost"] == 1.11
        assert b["refund_total"] == 2.0
        assert len(b["fees"]) == 2

    def test_apply_and_summary(self, inventory_db_path):
        from app.db import finances_db
        from app.services.ebay_finances import rollup_order_financials

        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            with get_inventory_db() as conn:
                _insert_sale(conn, "ord1", "i1", 20.0, 1, datetime.now(UTC) - timedelta(days=2))
            rollups = rollup_order_financials(self._txns())
            assert finances_db.apply_order_financials(rollups) == 1
            # Re-apply is idempotent — fee rows replaced, not duplicated.
            assert finances_db.apply_order_financials(rollups) == 1

            summary = finances_db.fees_summary((datetime.now(UTC) - timedelta(days=30)).isoformat())
        assert summary["has_data"]
        assert summary["gross_revenue"] == 20.0
        assert summary["total_fees"] == 1.8
        assert summary["net_proceeds"] == round(20.0 - 1.8 - 1.11 - 2.0, 2)
        assert {b["fee_type"] for b in summary["breakdown"]} == {"FINAL_VALUE_FEE", "FINAL_VALUE_FEE_FIXED_PER_ORDER"}

    def test_unknown_orders_skipped(self, inventory_db_path):
        from app.db import finances_db
        from app.services.ebay_finances import rollup_order_financials

        with _patched_db(inventory_db_path):
            assert finances_db.apply_order_financials(rollup_order_financials(self._txns())) == 0


# ---------------------------------------------------------------------------
# action_effectiveness
# ---------------------------------------------------------------------------


class TestActionEffectiveness:
    def test_win_attribution_and_window(self, inventory_db_path):

        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            now = datetime.now(UTC)
            # Coverage anchor: an old sale so earliest_order predates the actions.
            with get_inventory_db() as conn:
                _insert_sale(conn, "anchor", "z", 1.0, 1, now - timedelta(days=60))
                # Sold 3 days after the drop -> win (window 7d).
                _insert_sale(conn, "o1", "won", 15.0, 1, now - timedelta(days=17))
                # Sold 20 days after the drop -> outside the 7d window.
                _insert_sale(conn, "o2", "lost", 9.0, 1, now - timedelta(days=10))
                conn.execute(
                    "INSERT INTO listing_action_log (item_id, action, created_at) VALUES "
                    "('won', 'drop_price', ?), ('lost', 'drop_price', ?)",
                    ((now - timedelta(days=20)).isoformat(), (now - timedelta(days=30)).isoformat()),
                )
            with patch.object(action_effectiveness, "_baseline_daily_rate", return_value=0.001):
                out = action_effectiveness.action_effectiveness()

        assert out["has_data"]
        drop = next(a for a in out["actions"] if a["action"] == "drop_price")
        assert drop["attempts"] == 2
        assert drop["wins"] == 1
        assert drop["win_rate"] == 0.5
        assert drop["revenue_recovered"] == 15.0
        assert drop["lift"] > 0
        assert drop["small_sample"]

    def test_undetermined_actions_excluded(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            now = datetime.now(UTC)
            with get_inventory_db() as conn:
                _insert_sale(conn, "anchor", "z", 1.0, 1, now - timedelta(days=60))
                # Re-index 3 days ago: its 14-day window hasn't elapsed.
                conn.execute(
                    "INSERT INTO listing_action_log (item_id, action, created_at) VALUES ('a', 'reindex', ?)",
                    ((now - timedelta(days=3)).isoformat(),),
                )
            with patch.object(action_effectiveness, "_baseline_daily_rate", return_value=0.001):
                out = action_effectiveness.action_effectiveness()
        assert all(a["action"] != "reindex" for a in out["actions"])

    def test_cancelled_orders_do_not_win(self, inventory_db_path):
        with _patched_db(inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            now = datetime.now(UTC)
            with get_inventory_db() as conn:
                _insert_sale(conn, "anchor", "z", 1.0, 1, now - timedelta(days=60))
                _insert_sale(conn, "o1", "a", 12.0, 1, now - timedelta(days=18), status="CANCELLED")
                conn.execute(
                    "INSERT INTO listing_action_log (item_id, action, created_at) VALUES ('a', 'drop_price', ?)",
                    ((now - timedelta(days=20)).isoformat(),),
                )
            with patch.object(action_effectiveness, "_baseline_daily_rate", return_value=0.001):
                out = action_effectiveness.action_effectiveness()
        drop = next(a for a in out["actions"] if a["action"] == "drop_price")
        assert drop["wins"] == 0
