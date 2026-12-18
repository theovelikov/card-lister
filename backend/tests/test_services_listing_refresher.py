"""Tests for the listing refresher's stale-listing selection."""

import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app.db.inventory_db import add_location, get_locations_for_item, mark_sold
from app.services import ebay_listing_refresher as refresher
from app.services.ebay_listing_refresher import classify_stale, get_stale_listings


@pytest.fixture(autouse=True)
def _live_listing_has_stock():
    with patch.object(refresher, "get_item", AsyncMock(return_value={"quantity_available": 5})):
        yield


def _iso_days_ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _run(
    items,
    *,
    threshold_days=90,
    skip_with_sales=False,
    available_counts=None,
    metrics=None,
    skip_views_over=None,
    skip_watchers_over=None,
):
    """Call get_stale_listings with the cache + DB layers mocked out."""
    cache = {"items": items}
    counts = available_counts if available_counts is not None else {}
    with (
        patch("app.services.ebay_listing_refresher.load_cache", return_value=cache),
        patch("app.services.card_matching._build_inventory_lookup", return_value={}),
        patch("app.db.inventory_db.available_counts_by_listing", return_value=counts),
        patch("app.db.metrics_db.get_latest_per_item", return_value=metrics or {}),
        patch("app.services.listing_health.resolve_display_condition", return_value=""),
    ):
        listings, _skipped = get_stale_listings(
            threshold_days=threshold_days,
            skip_with_sales=skip_with_sales,
            skip_views_over=skip_views_over,
            skip_watchers_over=skip_watchers_over,
        )
        return listings


def _run_skipped(items, **kw):
    """Like _run but returns the skipped-by-traffic count."""
    cache = {"items": items}
    with (
        patch("app.services.ebay_listing_refresher.load_cache", return_value=cache),
        patch("app.services.card_matching._build_inventory_lookup", return_value={}),
        patch("app.db.inventory_db.available_counts_by_listing", return_value={}),
        patch("app.db.metrics_db.get_latest_per_item", return_value=kw.get("metrics") or {}),
        patch("app.services.listing_health.resolve_display_condition", return_value=""),
    ):
        _listings, skipped = get_stale_listings(
            threshold_days=kw.get("threshold_days", 90),
            skip_with_sales=kw.get("skip_with_sales", False),
            skip_views_over=kw.get("skip_views_over"),
            skip_watchers_over=kw.get("skip_watchers_over"),
        )
        return skipped


def _item(item_id="1", **over):
    base = {
        "item_id": item_id,
        "start_time": _iso_days_ago(120),
        "quantity": 1,
        "quantity_sold": 0,
    }
    base.update(over)
    return base


class TestStaleSelection:
    def test_includes_old_available_listing(self):
        res = _run([_item()])
        assert [r["item_id"] for r in res] == ["1"]

    def test_excludes_fresh_listing(self):
        res = _run([_item(start_time=_iso_days_ago(10))])
        assert res == []

    def test_excludes_listing_without_start_time(self):
        res = _run([_item(start_time="")])
        assert res == []


class TestSoldOutFiltering:
    def test_excludes_when_cache_reports_zero_quantity(self):
        res = _run([_item(quantity=0)])
        assert res == []

    def test_excludes_when_db_has_no_available_rows(self):
        # Cache is stale (still shows stock) but the local DB knows it sold.
        res = _run([_item()], available_counts={"1": 0})
        assert res == []

    def test_includes_when_db_still_has_available_rows(self):
        res = _run([_item()], available_counts={"1": 2})
        assert [r["item_id"] for r in res] == ["1"]

    def test_includes_listing_untracked_by_db(self):
        # Absent from the DB map entirely (e.g. externally created) -> keep it,
        # falling back to the cache quantity.
        res = _run([_item(item_id="99")], available_counts={"other": 0})
        assert [r["item_id"] for r in res] == ["99"]


class TestSkipWithSales:
    def test_skip_with_sales_excludes_partially_sold(self):
        res = _run([_item(quantity=1, quantity_sold=3)], skip_with_sales=True)
        assert res == []

    def test_partially_sold_kept_when_flag_off(self):
        res = _run([_item(quantity=1, quantity_sold=3)], skip_with_sales=False)
        assert [r["item_id"] for r in res] == ["1"]


class TestSkipByTraffic:
    """Listings already getting views/watchers shouldn't be refreshed — an end
    + relist would throw away the traffic they're actively pulling."""

    def test_skips_over_view_threshold(self):
        res = _run([_item()], metrics={"1": {"views": 51}}, skip_views_over=50)
        assert res == []

    def test_keeps_at_view_threshold(self):
        res = _run([_item()], metrics={"1": {"views": 50}}, skip_views_over=50)
        assert [r["item_id"] for r in res] == ["1"]

    def test_skips_over_watcher_threshold(self):
        res = _run([_item()], metrics={"1": {"watchers": 4}}, skip_watchers_over=3)
        assert res == []

    def test_gates_off_when_thresholds_none(self):
        res = _run([_item()], metrics={"1": {"views": 999, "watchers": 99}})
        assert [r["item_id"] for r in res] == ["1"]

    def test_no_metrics_row_is_kept(self):
        res = _run([_item()], metrics={}, skip_views_over=50, skip_watchers_over=3)
        assert [r["item_id"] for r in res] == ["1"]

    def test_attaches_views_and_watchers(self):
        res = _run([_item()], metrics={"1": {"views": 7, "watchers": 2}})
        assert res[0]["views"] == 7
        assert res[0]["watchers"] == 2

    def test_reports_skipped_count(self):
        items = [_item(item_id="1"), _item(item_id="2"), _item(item_id="3")]
        metrics = {"1": {"views": 99}, "2": {"watchers": 5}, "3": {"views": 1}}
        skipped = _run_skipped(items, metrics=metrics, skip_views_over=9, skip_watchers_over=0)
        assert skipped == 2  # items 1 (views) and 2 (watchers); item 3 kept

    def test_skipped_count_zero_when_gates_off(self):
        skipped = _run_skipped([_item()], metrics={"1": {"views": 999, "watchers": 99}})
        assert skipped == 0


def _cand(item_id="1", age_days=60, quantity_sold=0, views=0, watchers=0, renews_in_hours=1):
    """A stale candidate. ``renews_in_hours`` places its next GTC renewal, which
    the auto job's boundary rule reads — inside the 24h window the relist reuses a
    credit eBay was about to spend anyway; outside it, the relist costs extra."""
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    return {
        "item_id": item_id,
        "age_days": age_days,
        "quantity_sold": quantity_sold,
        "views": views,
        "watchers": watchers,
        "start_time": (now - timedelta(days=age_days)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "end_time": (now + timedelta(hours=renews_in_hours)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
    }


def _classify(candidates, **over):
    kw = {
        "reindex_threshold_days": 45,
        "refresh_threshold_days": 120,
        "skip_views_over": 50,
        "skip_watchers_over": 3,
    }
    kw.update(over)
    return classify_stale(candidates, **kw)


class TestClassifyStale:
    """Tiering: soft reindex for moderately stale, hard end+relist only for very
    old dead stock that isn't getting traffic and has never sold."""

    def test_moderately_stale_is_soft(self):
        plan = _classify([_cand(age_days=60)])
        assert plan["soft"] == ["1"]
        assert plan["hard"] == []

    def test_very_old_dead_stock_is_hard(self):
        plan = _classify([_cand(age_days=200)])
        assert plan["hard"] == ["1"]
        assert plan["soft"] == []

    def test_very_old_with_sales_stays_soft(self):
        # A listing that has sold keeps its ItemID/history — never hard-relisted.
        plan = _classify([_cand(age_days=200, quantity_sold=2)])
        assert plan["soft"] == ["1"]
        assert plan["hard"] == []

    def test_very_old_with_traffic_stays_soft(self):
        plan = _classify([_cand(age_days=200, views=99)])
        assert plan["soft"] == ["1"]
        assert plan["hard"] == []

    def test_below_reindex_floor_is_dropped(self):
        plan = _classify([_cand(age_days=30)])
        assert plan["soft"] == []
        assert plan["hard"] == []

    def test_cooldown_ids_skipped_and_counted(self):
        plan = _classify([_cand(item_id="1"), _cand(item_id="2", age_days=200)], on_cooldown={"1", "2"})
        assert plan["soft"] == []
        assert plan["hard"] == []
        assert plan["skipped_cooldown"] == 2

    def test_no_cap_returns_all_eligible_oldest_first(self):
        # No per-run cap: every eligible listing is returned, oldest first.
        cands = [
            _cand(item_id="mid", age_days=60),
            _cand(item_id="oldest", age_days=300, quantity_sold=1),
            _cand(item_id="older", age_days=100),
        ]
        plan = _classify(cands)
        # All three are soft (oldest has sales so it's not hard-relisted), and
        # the order is oldest -> newest.
        assert plan["soft"] == ["oldest", "older", "mid"]
        assert plan["hard"] == []


class TestCooldownEndToEnd:
    """The cooldown store is what stops us re-doing the same listings run after
    run now that there's no per-run cap. record_actions -> actioned_within ->
    classify_stale must drop the just-touched listings."""

    def test_just_actioned_listings_are_skipped_next_run(self, inventory_db_path):
        from app.db import metrics_db

        # Simulate a prior run having reindexed/relisted listings 1 and 2.
        metrics_db.record_actions(["1"], "reindex")
        metrics_db.record_actions(["2"], "refresh")

        on_cooldown = metrics_db.actioned_within(14)
        cands = [
            _cand(item_id="1", age_days=60),
            _cand(item_id="2", age_days=200),
            _cand(item_id="3", age_days=60),
        ]
        plan = _classify(cands, on_cooldown=on_cooldown)

        # Only the untouched listing 3 is eligible; 1 and 2 rest on cooldown.
        assert plan["soft"] == ["3"]
        assert plan["hard"] == []
        assert plan["skipped_cooldown"] == 2


class TestRefreshSingleListing:
    """refresh_single_listing must migrate local rows and never silently orphan them."""

    def _patches(self, *, relist, unsold=5):
        # Trading path: the inventory probe returns not_inventory so we fall back
        # to end_listing + relist_item.
        return (
            patch.object(
                refresher,
                "relist_inventory_listing",
                AsyncMock(return_value={"status": "skipped", "not_inventory": True}),
            ),
            patch.object(refresher, "end_listing", AsyncMock(return_value={"status": "ended"})),
            patch.object(refresher, "relist_item", relist),
            patch.object(refresher, "_remove_cache_item"),
            patch.object(refresher, "get_item", AsyncMock(return_value={"quantity_available": unsold})),
        )

    async def test_migrates_rows_to_new_item_id(self, inventory_db_path):
        add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Pikachu", set_name="Base")
        add_location(ebay_item_id="OLD", storage_location="Box-2", card_name="Pikachu", set_name="Base")

        relist = AsyncMock(return_value={"status": "relisted", "new_item_id": "NEW"})
        p = self._patches(relist=relist)
        with p[0], p[1], p[2], p[3], p[4]:
            res = await refresher.refresh_single_listing("OLD")

        assert res["status"] == "refreshed"
        assert res["new_item_id"] == "NEW"
        assert res["rows_migrated"] == 2
        assert "unmigrated_rows" not in res
        assert len(get_locations_for_item("OLD")) == 0
        assert len(get_locations_for_item("NEW")) == 2

    async def test_sold_copies_stay_on_the_listing_they_sold_from(self, inventory_db_path):
        add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Glaceon", set_name="Fates")
        sold = add_location(ebay_item_id="OLD", storage_location="Box-2", card_name="Glaceon", set_name="Fates")
        mark_sold(sold, "ORDER-1")

        relist = AsyncMock(return_value={"status": "relisted", "new_item_id": "NEW"})
        p = self._patches(relist=relist, unsold=2)
        with p[0], p[1], p[2], p[3], p[4]:
            res = await refresher.refresh_single_listing("OLD")

        assert res["rows_migrated"] == 1
        assert relist.await_args.kwargs["quantity"] == 1
        assert [r["id"] for r in get_locations_for_item("OLD")] == [sold]
        assert [r["status"] for r in get_locations_for_item("NEW")] == ["available"]

    async def test_listing_whose_copies_all_sold_is_left_alone(self, inventory_db_path):
        sold = add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Eevee", set_name="Promo")
        mark_sold(sold, "ORDER-1")

        relist = AsyncMock(return_value={"status": "relisted", "new_item_id": "NEW"})
        p = self._patches(relist=relist)
        with p[0], p[1] as end, p[2], p[3], p[4]:
            res = await refresher.refresh_single_listing("OLD")

        assert res["sold_out"] is True
        end.assert_not_awaited()
        relist.assert_not_awaited()

    async def test_sale_that_lands_during_the_refresh_is_not_relisted(self, inventory_db_path):
        add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Eevee", set_name="Promo")

        relist = AsyncMock(return_value={"status": "relisted", "new_item_id": "NEW"})
        p = self._patches(relist=relist, unsold=0)
        with p[0], p[1], p[2], p[3], p[4]:
            res = await refresher.refresh_single_listing("OLD")

        assert res["sold_out"] is True
        relist.assert_not_awaited()
        assert len(get_locations_for_item("OLD")) == 1

    async def test_untracked_listing_is_not_ended_when_ebay_stock_is_unknown(self, inventory_db_path):
        relist = AsyncMock(return_value={"status": "relisted", "new_item_id": "NEW"})
        p = self._patches(relist=relist)
        unknown = patch.object(refresher, "get_item", AsyncMock(return_value={"status": "error", "error": "timeout"}))
        with p[0], p[1] as end, p[2], p[3], unknown:
            res = await refresher.refresh_single_listing("OLD")

        assert res["status"] == "error"
        end.assert_not_awaited()
        relist.assert_not_awaited()

    async def test_surfaces_unmigrated_rows_on_collision(self, inventory_db_path):
        add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Pikachu", set_name="Base")
        # The new listing already tracks Box-1, so the OLD row can't move there.
        # Raw insert: add_location now (correctly) refuses this cross-listing dup,
        # but we need the pre-existing collision to exercise the refresher.
        conn = sqlite3.connect(str(inventory_db_path))
        conn.execute(
            "INSERT INTO inventory (ebay_item_id, storage_location, card_name, set_name) VALUES "
            "('NEW', 'Box-1', 'Pikachu', 'Base')"
        )
        conn.commit()
        conn.close()

        relist = AsyncMock(return_value={"status": "relisted", "new_item_id": "NEW"})
        p = self._patches(relist=relist)
        with p[0], p[1], p[2], p[3], p[4]:
            res = await refresher.refresh_single_listing("OLD")

        assert res["status"] == "refreshed"
        assert res["rows_migrated"] == 0
        assert res["unmigrated_rows"] == 1
        assert len(get_locations_for_item("OLD")) == 1  # surfaced, not lost

    async def test_retries_then_reports_relist_failure(self, inventory_db_path):
        add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Pikachu", set_name="Base")

        relist = AsyncMock(return_value={"status": "error", "error": "boom"})
        with (
            patch.object(
                refresher,
                "relist_inventory_listing",
                AsyncMock(return_value={"status": "skipped", "not_inventory": True}),
            ),
            patch.object(refresher, "end_listing", AsyncMock(return_value={"status": "ended"})),
            patch.object(refresher, "relist_item", relist),
            patch.object(refresher, "_remove_cache_item") as remove_cache,
        ):
            res = await refresher.refresh_single_listing("OLD")

        assert res["status"] == "error"
        assert res["ended_but_not_relisted"] is True
        assert relist.await_count == 2  # retried once
        remove_cache.assert_not_called()
        assert len(get_locations_for_item("OLD")) == 1  # untouched, available for recovery

    async def test_already_ended_ghost_skips_and_cleans_cache(self, inventory_db_path):
        # A stale cache entry for a listing that eBay already ended (e.g. a
        # resurrected ghost of an earlier refresh). Relisting it would mint a
        # duplicate of the live replacement — skip and drop the dead entry.
        add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Pikachu", set_name="Base")

        relist = AsyncMock()
        with (
            patch.object(
                refresher,
                "relist_inventory_listing",
                AsyncMock(return_value={"status": "skipped", "not_inventory": True}),
            ),
            patch.object(
                refresher,
                "end_listing",
                AsyncMock(return_value={"status": "error", "error": "The auction has been closed."}),
            ),
            patch.object(refresher, "relist_item", relist),
            patch.object(refresher, "_remove_cache_item") as remove_cache,
        ):
            res = await refresher.refresh_single_listing("OLD")

        assert res["status"] == "skipped"
        assert res["already_ended"] is True
        relist.assert_not_awaited()  # never relist a ghost — the live twin already exists
        remove_cache.assert_called_once_with("OLD")
        assert len(get_locations_for_item("OLD")) == 1  # rows untouched

    async def test_already_refreshed_ghost_from_inventory_probe(self, inventory_db_path):
        # The inventory probe found the SKU's offer backing a DIFFERENT live
        # listing: this entry is a ghost of an already-refreshed listing.
        add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Pikachu", set_name="Base")

        end = AsyncMock()
        relist = AsyncMock()
        with (
            patch.object(
                refresher,
                "relist_inventory_listing",
                AsyncMock(return_value={"status": "skipped", "already_refreshed": True, "old_item_id": "OLD"}),
            ),
            patch.object(refresher, "end_listing", end),
            patch.object(refresher, "relist_item", relist),
            patch.object(refresher, "_remove_cache_item") as remove_cache,
        ):
            res = await refresher.refresh_single_listing("OLD")

        assert res["status"] == "skipped"
        assert res["already_refreshed"] is True
        end.assert_not_awaited()  # never falls through to the Trading end path
        relist.assert_not_awaited()
        remove_cache.assert_called_once_with("OLD")
        assert len(get_locations_for_item("OLD")) == 1  # rows untouched


class TestInventoryRelist:
    """Inventory-managed listings relist via the non-destructive Inventory-API
    republish path — never the Trading end+relist that used to orphan them
    (end deletes the item, then RelistFixedPriceItem is rejected)."""

    async def test_inventory_managed_uses_republish(self, inventory_db_path):
        add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Pikachu", set_name="Base")
        add_location(ebay_item_id="OLD", storage_location="Box-2", card_name="Pikachu", set_name="Base")

        inv = AsyncMock(return_value={"status": "relisted", "new_item_id": "NEW", "old_item_id": "OLD"})
        end = AsyncMock(return_value={"status": "ended"})
        relist = AsyncMock(return_value={"status": "relisted", "new_item_id": "UNUSED"})
        with (
            patch.object(refresher, "relist_inventory_listing", inv),
            patch.object(refresher, "end_listing", end),
            patch.object(refresher, "relist_item", relist),
            patch.object(refresher, "_remove_cache_item"),
            patch.object(refresher, "set_channel") as set_channel,
            patch.object(refresher, "clear_channel") as clear_channel,
        ):
            res = await refresher.refresh_single_listing("OLD")

        assert res["status"] == "refreshed"
        assert res["new_item_id"] == "NEW"
        assert res["rows_migrated"] == 2
        # Never touched the destructive Trading end/relist path.
        end.assert_not_awaited()
        relist.assert_not_awaited()
        # The new listing is recorded as inventory-managed for the next cycle.
        set_channel.assert_called_once_with("NEW", refresher.INVENTORY)
        clear_channel.assert_called_once_with("OLD")
        assert len(get_locations_for_item("OLD")) == 0
        assert len(get_locations_for_item("NEW")) == 2

    async def test_republish_failure_is_recoverable(self, inventory_db_path):
        add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Pikachu", set_name="Base")

        inv = AsyncMock(
            return_value={
                "status": "error",
                "error": "publish failed",
                "ended_but_not_relisted": True,
                "old_item_id": "OLD",
            }
        )
        end = AsyncMock(return_value={"status": "ended"})
        with (
            patch.object(refresher, "relist_inventory_listing", inv),
            patch.object(refresher, "end_listing", end),
            patch.object(refresher, "relist_item", AsyncMock()),
            patch.object(refresher, "_remove_cache_item") as remove_cache,
        ):
            res = await refresher.refresh_single_listing("OLD")

        assert res["status"] == "error"
        assert res["phase"] == "relist"
        assert res["ended_but_not_relisted"] is True
        end.assert_not_awaited()  # inventory path never falls back to Trading end
        remove_cache.assert_not_called()
        assert len(get_locations_for_item("OLD")) == 1  # rows stay put for recovery

    async def test_withdraw_failure_reports_not_ended(self, inventory_db_path):
        add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Pikachu", set_name="Base")

        inv = AsyncMock(
            return_value={
                "status": "error",
                "error": "withdraw 400",
                "ended_but_not_relisted": False,
                "old_item_id": "OLD",
            }
        )
        end = AsyncMock()
        with (
            patch.object(refresher, "relist_inventory_listing", inv),
            patch.object(refresher, "end_listing", end),
            patch.object(refresher, "relist_item", AsyncMock()),
            patch.object(refresher, "_remove_cache_item"),
        ):
            res = await refresher.refresh_single_listing("OLD")

        assert res["status"] == "error"
        assert res["ended_but_not_relisted"] is False
        end.assert_not_awaited()
        assert len(get_locations_for_item("OLD")) == 1

    async def test_trading_path_still_ends_and_relists(self, inventory_db_path):
        add_location(ebay_item_id="OLD", storage_location="Box-1", card_name="Pikachu", set_name="Base")

        inv = AsyncMock(return_value={"status": "skipped", "not_inventory": True})
        end = AsyncMock(return_value={"status": "ended"})
        relist = AsyncMock(return_value={"status": "relisted", "new_item_id": "NEW"})
        with (
            patch.object(refresher, "relist_inventory_listing", inv),
            patch.object(refresher, "end_listing", end),
            patch.object(refresher, "relist_item", relist),
            patch.object(refresher, "_remove_cache_item"),
        ):
            res = await refresher.refresh_single_listing("OLD")

        assert res["status"] == "refreshed"
        assert res["new_item_id"] == "NEW"
        end.assert_awaited_once()
        relist.assert_awaited_once()
        assert len(get_locations_for_item("NEW")) == 1


class TestRunAutoRefresh:
    """The daily auto job = "Refresh All": relist every stale, dead-stock-eligible
    listing at the stale threshold (not a separate 120d gate), and soft-reindex
    the traffic'd remainder."""

    async def test_relists_all_eligible_stale_not_gated_at_120d(self, inventory_db_path):
        # Both stale at 60d — well under the old 120d relist gate.
        candidates = [
            _cand(item_id="dead", age_days=60),
            _cand(item_id="busy", age_days=60, views=999),
        ]
        settings = {"threshold_days": 60, "cooldown_days": 14, "skip_views_over": 50, "skip_watchers_over": 3}

        soft = AsyncMock(return_value={"reindexed": 1, "errors": 0})
        hard = AsyncMock(return_value={"refreshed": 1, "errors": 0})
        with (
            patch.object(refresher, "get_stale_listings", return_value=(candidates, 0)),
            patch("app.db.metrics_db.actioned_within", return_value=set()),
            patch("app.services.listing_health.reindex_listings", soft),
            patch.object(refresher, "refresh_listings", hard),
        ):
            res = await refresher.run_auto_refresh(settings)

        # The 60d dead-stock listing is relisted despite being < 120d; the
        # traffic'd one gets a gentle soft reindex instead.
        hard.assert_awaited_once_with(["dead"])
        soft.assert_awaited_once_with(["busy"])
        assert res["hard_refreshed"] == 1
        assert res["soft_reindexed"] == 1

    async def test_unattended_relists_only_at_the_renewal_boundary(self, inventory_db_path):
        """The auto job spends a credit only where eBay was about to spend one.

        A relist away from the boundary buys a Best Match reset with a credit that
        didn't have to be spent; at ~1,750 relists a month that is a sixth of the
        store's allotment.
        """
        candidates = [
            _cand(item_id="due", age_days=60, renews_in_hours=2),
            _cand(item_id="not-due", age_days=60, renews_in_hours=14 * 24),
        ]
        settings = {"threshold_days": 60, "cooldown_days": 14, "skip_views_over": 50, "skip_watchers_over": 3}

        hard = AsyncMock(return_value={"refreshed": 1, "errors": 0})
        with (
            patch.object(refresher, "get_stale_listings", return_value=(candidates, 0)),
            patch("app.db.metrics_db.actioned_within", return_value=set()),
            patch(
                "app.services.listing_health.reindex_listings", AsyncMock(return_value={"reindexed": 0, "errors": 0})
            ),
            patch.object(refresher, "refresh_listings", hard),
        ):
            res = await refresher.run_auto_refresh(settings)

        hard.assert_awaited_once_with(["due"])
        assert res["skipped_off_boundary"] == 1

    async def test_boundary_rule_can_be_switched_off(self, inventory_db_path):
        from app.services.listing_credits.settings import save_settings

        save_settings({"only_relist_at_boundary": False})
        candidates = [_cand(item_id="not-due", age_days=60, renews_in_hours=14 * 24)]
        settings = {"threshold_days": 60, "cooldown_days": 14, "skip_views_over": 50, "skip_watchers_over": 3}

        hard = AsyncMock(return_value={"refreshed": 1, "errors": 0})
        with (
            patch.object(refresher, "get_stale_listings", return_value=(candidates, 0)),
            patch("app.db.metrics_db.actioned_within", return_value=set()),
            patch(
                "app.services.listing_health.reindex_listings", AsyncMock(return_value={"reindexed": 0, "errors": 0})
            ),
            patch.object(refresher, "refresh_listings", hard),
        ):
            res = await refresher.run_auto_refresh(settings)

        hard.assert_awaited_once_with(["not-due"])
        assert res["skipped_off_boundary"] == 0
