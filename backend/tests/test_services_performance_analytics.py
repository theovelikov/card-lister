"""Tests for the performance analytics suite: diagnosis classification,
performance scoring, the daily-metrics DB upsert, and the traffic-report parser.
"""

import asyncio
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import metrics_db
from app.services import card_matching
from app.services.card_matching import resolve_set_from_title
from app.services.ebay_analytics import _normalize_day, _parse_report
from app.services.listing_health import classify_diagnosis, compute_performance_score
from app.services.portfolio_analytics import (
    _conversion_drop_target,
    _parse_dt,
    _pct_vs_market,
    _severity,
    _suggested_drop_price,
    _suggested_offer_pct,
)

# ---------------------------------------------------------------------------
# classify_diagnosis
# ---------------------------------------------------------------------------


class TestClassifyDiagnosis:
    def test_all_zero_is_no_data(self):
        assert classify_diagnosis({"impressions_total": 0, "views": 0, "watchers": 0}) == "NO_DATA"

    def test_watchers_no_buy(self):
        m = {"impressions_total": 500, "ctr": 4.0, "views": 100, "watchers": 3, "quantity_sold": 0}
        assert classify_diagnosis(m) == "WATCHER_NO_BUY"

    def test_low_conversion(self):
        m = {"impressions_total": 500, "ctr": 4.0, "views": 100, "conversion": 0.3, "watchers": 0, "quantity_sold": 0}
        assert classify_diagnosis(m) == "CONVERSION_PROBLEM"

    def test_healthy(self):
        m = {"impressions_total": 500, "ctr": 4.0, "views": 100, "conversion": 8.0, "watchers": 0, "quantity_sold": 5}
        assert classify_diagnosis(m) == "HEALTHY"

    def test_ctr_derived_when_missing(self):
        # ctr not provided -> derived from views/impressions = 1/500 = 0.2% -> click problem
        m = {"impressions_total": 500, "views": 1}
        assert classify_diagnosis(m) == "CLICK_PROBLEM"


class TestEvidenceGates:
    """Minimum-evidence gates: noise/new listings fall through instead of flagging."""

    def test_new_listing_low_impressions_is_no_data(self):
        m = {"impressions_total": 10, "views": 1}
        assert classify_diagnosis(m, age_days=5) == "NO_DATA"

    def test_aged_listing_low_impressions_still_visibility(self):
        m = {"impressions_total": 10, "views": 1}
        assert classify_diagnosis(m, age_days=30) == "VISIBILITY_PROBLEM"

    def test_thin_impressions_skip_ctr_judgment(self):
        # 60 impressions clears the visibility floor but is too thin to judge CTR.
        m = {"impressions_total": 60, "ctr": 0.4, "views": 1, "watchers": 0, "quantity_sold": 0}
        assert classify_diagnosis(m, age_days=30) == "HEALTHY"

    def test_single_watcher_is_not_a_signal(self):
        m = {"impressions_total": 500, "ctr": 4.0, "views": 5, "watchers": 1, "quantity_sold": 0}
        assert classify_diagnosis(m, age_days=30) == "HEALTHY"

    def test_watchers_need_time_to_convert(self):
        m = {"impressions_total": 500, "ctr": 4.0, "views": 100, "watchers": 3, "quantity_sold": 0}
        assert classify_diagnosis(m, age_days=10) == "CONVERSION_PROBLEM"  # falls through to conversion check
        assert classify_diagnosis(m, age_days=30) == "WATCHER_NO_BUY"

    def test_thin_views_skip_conversion_judgment(self):
        m = {"impressions_total": 500, "ctr": 4.0, "views": 5, "watchers": 0, "quantity_sold": 0}
        assert classify_diagnosis(m, age_days=60) == "HEALTHY"


# ---------------------------------------------------------------------------
# compute_performance_score
# ---------------------------------------------------------------------------


class TestComputePerformanceScore:
    def test_no_metrics_returns_none_score(self):
        out = compute_performance_score(None, age_days=10)
        assert out["performance_score"] is None
        assert out["diagnosis"] == "NO_DATA"
        assert out["recommended_action"] == "none"

    def test_strong_listing_scores_high(self):
        m = {"impressions_total": 1000, "ctr": 5.0, "views": 200, "conversion": 6.0, "quantity_sold": 10}
        out = compute_performance_score(m, age_days=20)
        assert out["performance_score"] is not None
        assert out["performance_score"] >= 90

    def test_weak_listing_scores_low(self):
        m = {"impressions_total": 300, "ctr": 0.5, "views": 2, "conversion": 0.0, "quantity_sold": 0}
        out = compute_performance_score(m, age_days=20)
        assert out["performance_score"] < 40
        assert out["diagnosis"] == "CLICK_PROBLEM"
        assert out["recommended_action"] == "optimize"

    def test_signals_passed_through(self):
        m = {"impressions_total": 500, "ctr": 2.0, "views": 50, "conversion": 1.0, "watchers": 4, "quantity_sold": 0}
        out = compute_performance_score(m, age_days=5)
        assert out["perf_signals"]["watchers"] == 4
        assert out["perf_signals"]["impressions"] == 500


# ---------------------------------------------------------------------------
# Price-anchored conversion action (Phase A) + offer band (Phase E)
# ---------------------------------------------------------------------------


class TestConversionDropTarget:
    def test_anchors_to_market_target_when_overpriced(self):
        item = {"price": 12.0, "price_target": 9.99}
        price, detail = _conversion_drop_target(item)
        assert price == 9.99
        assert "9.99" in detail
        assert "over market" in detail

    def test_falls_back_to_flat_markdown_when_unmatched(self):
        # No target (unmatched card) -> ~10% markdown to a .99 charm price.
        item = {"price": 10.0, "price_target": None}
        price, detail = _conversion_drop_target(item)
        assert price == _suggested_drop_price(10.0)
        assert "Drop to" in detail

    def test_falls_back_when_already_at_or_under_market(self):
        # Target wouldn't lower the price -> use the flat markdown instead.
        item = {"price": 8.0, "price_target": 9.0}
        price, _detail = _conversion_drop_target(item)
        assert price == _suggested_drop_price(8.0)

    def test_no_price_returns_none(self):
        assert _conversion_drop_target({"price": None, "price_target": None}) == (None, None)


class TestPctVsMarket:
    def test_over_market_positive(self):
        assert _pct_vs_market({"price": 12.0, "price_target": 10.0}) == 20

    def test_under_market_negative(self):
        assert _pct_vs_market({"price": 8.0, "price_target": 10.0}) == -20

    def test_no_target_is_none(self):
        assert _pct_vs_market({"price": 10.0, "price_target": None}) is None


class TestSeverity:
    def test_demand_proven_outranks_no_demand_at_same_price(self):
        watcher = _severity("WATCHER_NO_BUY", 10.0, {"watchers": 2})
        visibility = _severity("VISIBILITY_PROBLEM", 10.0, {"impressions": 12})
        assert watcher > visibility

    def test_missing_price_does_not_zero_out(self):
        assert _severity("VISIBILITY_PROBLEM", None, {}) > 0


class TestSuggestedOfferPct:
    def test_scales_up_when_far_over_market(self):
        assert _suggested_offer_pct({"price": 13.0, "price_target": 10.0}) == 15

    def test_moderate_over_market(self):
        assert _suggested_offer_pct({"price": 11.0, "price_target": 10.0}) == 12

    def test_at_or_under_market_is_gentle(self):
        assert _suggested_offer_pct({"price": 9.0, "price_target": 10.0}) == 8

    def test_no_target_defaults_to_ten(self):
        assert _suggested_offer_pct({"price": 10.0, "price_target": None}) == 10


# ---------------------------------------------------------------------------
# fetch_traffic_by_listing — listing_ids batching (works past eBay's 200 cap)
# ---------------------------------------------------------------------------


def _listing_payload(listing_ids):
    return {
        "header": {"metrics": [{"key": "LISTING_IMPRESSION_TOTAL"}]},
        "records": [{"dimensionValues": [{"value": i}], "metricValues": [{"value": 7}]} for i in listing_ids],
    }


class TestFetchTrafficByListingBatching:
    def test_batches_in_chunks_and_merges(self):
        from app.services import ebay_analytics

        ids = [str(i) for i in range(450)]  # 200 + 200 + 50 -> 3 calls

        async def fake_request(dimension, start, end, listing_ids=None):
            assert dimension == "LISTING"
            assert listing_ids and len(listing_ids) <= 200
            return _listing_payload(listing_ids)

        with patch.object(ebay_analytics, "_request_report", new=AsyncMock(side_effect=fake_request)) as m:
            out = asyncio.run(ebay_analytics.fetch_traffic_by_listing(date(2026, 6, 1), date(2026, 6, 2), item_ids=ids))
        assert m.call_count == 3
        assert len(out) == 450
        assert out["123"]["impressions_total"] == 7

    def test_no_ids_makes_single_unfiltered_call(self):
        from app.services import ebay_analytics

        async def fake_request(dimension, start, end, listing_ids=None):
            assert listing_ids is None  # unfiltered fallback
            return _listing_payload([])

        with patch.object(ebay_analytics, "_request_report", new=AsyncMock(side_effect=fake_request)) as m:
            out = asyncio.run(ebay_analytics.fetch_traffic_by_listing(date(2026, 6, 1), date(2026, 6, 2)))
        assert m.call_count == 1
        assert out == {}

    def test_failed_batch_skipped_not_fatal(self):
        from app.services import ebay_analytics

        async def fake_request(dimension, start, end, listing_ids=None):
            if "boom" in listing_ids:
                raise ebay_analytics.AnalyticsError("rate limited")
            return _listing_payload(listing_ids)

        with patch.object(ebay_analytics, "_request_report", new=AsyncMock(side_effect=fake_request)):
            # 201 ids -> batch1 = first 200 (incl "a"), batch2 = ["boom"] which fails.
            ids = ["a"] + [str(i) for i in range(199)] + ["boom"]
            out = asyncio.run(ebay_analytics.fetch_traffic_by_listing(date(2026, 6, 1), date(2026, 6, 2), item_ids=ids))
        # First batch's ids still present; failed batch is just missing.
        assert "a" in out and "boom" not in out


# ---------------------------------------------------------------------------
# metrics_db daily upsert
# ---------------------------------------------------------------------------


class TestMetricsDbUpsert:
    def test_coalesce_merge_does_not_null_existing(self, inventory_db_path):
        with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
            # Backfill row: traffic only, no watchers/price.
            metrics_db.upsert_daily_metrics(
                [{"item_id": "222", "date": "2026-06-01", "impressions_total": 200, "views": 10, "source": "backfill"}]
            )
            # Sync row: same (item, date), watchers/price only, traffic NULL.
            metrics_db.upsert_daily_metrics(
                [{"item_id": "222", "date": "2026-06-01", "watchers": 7, "price": 4.99, "source": "sync"}]
            )
            rows = metrics_db.get_metrics_for_item("222")
            assert len(rows) == 1  # still one row — idempotent on (item, date)
            row = rows[0]
            assert row["impressions_total"] == 200  # preserved by COALESCE
            assert row["views"] == 10
            assert row["watchers"] == 7  # merged in
            assert row["price"] == 4.99

    def test_get_latest_per_item_picks_newest(self, inventory_db_path):
        with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
            metrics_db.upsert_daily_metrics(
                [
                    {"item_id": "333", "date": "2026-06-01", "impressions_total": 50, "watchers": 1},
                    {"item_id": "333", "date": "2026-06-05", "impressions_total": 90, "watchers": 3},
                ]
            )
            latest = metrics_db.get_latest_per_item()
            assert latest["333"]["impressions_total"] == 90
            assert latest["333"]["win_impressions"] == 140  # rolled up across days

    def test_prune_older_than(self, inventory_db_path):
        with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
            metrics_db.upsert_daily_metrics(
                [
                    {"item_id": "444", "date": "2026-01-01", "impressions_total": 10},
                    {"item_id": "444", "date": "2026-06-01", "impressions_total": 20},
                ]
            )
            removed = metrics_db.prune_older_than("2026-03-01")
            assert removed == 1
            assert len(metrics_db.get_metrics_for_item("444")) == 1


# ---------------------------------------------------------------------------
# traffic report parser
# ---------------------------------------------------------------------------


class TestParseTrafficReport:
    def test_parses_listing_records(self):
        payload = {
            "header": {
                "metrics": [
                    {"key": "LISTING_IMPRESSION_TOTAL"},
                    {"key": "LISTING_VIEWS_TOTAL"},
                    {"key": "CLICK_THROUGH_RATE"},
                    {"key": "SALES_CONVERSION_RATE"},
                    {"key": "TRANSACTION"},
                ]
            },
            "records": [
                {
                    "dimensionValues": [{"value": "110123456789"}],
                    "metricValues": [
                        {"value": 1200},
                        {"value": 48},
                        {"value": 4.0},
                        {"value": 6.25},
                        {"value": 3},
                    ],
                }
            ],
        }
        rows = _parse_report(payload)
        assert len(rows) == 1
        r = rows[0]
        assert r["dimension"] == "110123456789"
        assert r["impressions_total"] == 1200
        assert r["views"] == 48
        assert r["ctr"] == 4.0
        assert r["conversion"] == 6.25
        assert r["quantity_sold"] == 3

    def test_skips_null_metric_values(self):
        payload = {
            "header": {"metrics": [{"key": "LISTING_IMPRESSION_TOTAL"}, {"key": "LISTING_VIEWS_TOTAL"}]},
            "records": [{"dimensionValues": [{"value": "X"}], "metricValues": [{"value": None}, {"value": 5}]}],
        }
        rows = _parse_report(payload)
        assert "impressions_total" not in rows[0]
        assert rows[0]["views"] == 5

    def test_empty_payload(self):
        assert _parse_report({}) == []


# ---------------------------------------------------------------------------
# listing action log — Needs-Attention cooldown
# ---------------------------------------------------------------------------


class TestActionCooldown:
    def test_record_and_query_dedupes(self, inventory_db_path):
        with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
            assert metrics_db.record_actions(["a", "b", "a", ""], "reindex") == 2
            assert metrics_db.actioned_within(14) == {"a", "b"}

    def test_empty_ids_noop(self, inventory_db_path):
        with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
            assert metrics_db.record_actions([], "reindex") == 0
            assert metrics_db.actioned_within(14) == set()

    def test_actions_outside_window_excluded(self, inventory_db_path):
        with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", inventory_db_path):
            from app.db.inventory_db import get_inventory_db

            old = (datetime.now(UTC) - timedelta(days=20)).isoformat()
            with get_inventory_db() as conn:
                conn.execute(
                    "INSERT INTO listing_action_log (item_id, action, created_at) VALUES (?, ?, ?)",
                    ("stale", "reindex", old),
                )
            metrics_db.record_actions(["fresh"], "reindex")
            assert metrics_db.actioned_within(14) == {"fresh"}


# ---------------------------------------------------------------------------
# _parse_dt — datetime normalization
# ---------------------------------------------------------------------------


class TestParseDt:
    def test_none_and_empty(self):
        assert _parse_dt(None) is None
        assert _parse_dt("") is None

    def test_garbage_returns_none(self):
        assert _parse_dt("not-a-date") is None

    def test_naive_is_made_aware_utc(self):
        # Stored timestamps without an offset must come back tz-aware (UTC).
        dt = _parse_dt("2026-06-03T12:00:00")
        assert dt is not None and dt.tzinfo is not None

    def test_naive_and_aware_are_comparable(self):
        # Regression: days_to_sell_distribution compared a naive created_at to an
        # aware sold_at and raised "can't compare offset-naive and offset-aware".
        created = _parse_dt("2026-06-01T00:00:00")  # naive in DB
        sold = _parse_dt("2026-06-03T00:00:00Z")  # aware in DB
        assert sold >= created
        assert (sold - created).days == 2


# ---------------------------------------------------------------------------
# _normalize_day — eBay DAY-dimension date coercion
# ---------------------------------------------------------------------------


class TestNormalizeDay:
    def test_compact_yyyymmdd_becomes_iso(self):
        # Regression: account traffic rows were stored as "20260603" and never
        # matched the ISO date filter, emptying the funnel/CTR/conversion.
        assert _normalize_day("20260603") == "2026-06-03"

    def test_iso_with_time_suffix_truncated(self):
        assert _normalize_day("2026-06-03T00:00:00.000Z") == "2026-06-03"


# ---------------------------------------------------------------------------
# resolve_set_from_title — recover set for sold/ended listings
# ---------------------------------------------------------------------------


_FAKE_TABLES = (
    # (canonical, lowercased) set names, longest-first
    (
        ("Ascended Heroes", "ascended heroes"),
        ("Flashfire", "flashfire"),
        ("151", "151"),
    ),
    # PTCGO code -> canonical set name
    {"ASC": "Ascended Heroes", "PAF": "Paldean Fates", "NM": "Should Be Ignored"},
)


class TestResolveSetFromTitle:
    def _patch(self):
        return patch.object(card_matching.set_resolution, "_set_resolution_tables", lambda: _FAKE_TABLES)

    def test_set_name_substring(self):
        with self._patch():
            assert resolve_set_from_title("Espurr - Flashfire (LP) Reverse Holo 60") == "Flashfire"

    def test_set_code_token(self):
        with self._patch():
            assert resolve_set_from_title("Heliolisk - ASC 64/217 (NM) Reverse Holo") == "Ascended Heroes"

    def test_pokemon_go_alias(self):
        # Alias is independent of the DB tables (accent normalization).
        with self._patch():
            assert resolve_set_from_title("Pikachu - Pokemon GO (NM) Holo") == "Pokémon GO"

    def test_condition_token_not_treated_as_code(self):
        # "NM" is a condition; must not resolve even if present in the code map.
        with self._patch():
            assert resolve_set_from_title("Garchomp (NM) Holo") is None

    def test_non_card_returns_none(self):
        with self._patch():
            assert resolve_set_from_title("Pokemon Mini Tins Empty Lot Of 6 - Mew, Clefairy") is None

    def test_empty_returns_none(self):
        with self._patch():
            assert resolve_set_from_title(None) is None
            assert resolve_set_from_title("") is None
