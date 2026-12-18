"""The dead-stock relist guard — shared rule enforced on every relist path.

Relisting ends + relists a listing into a NEW item_id, wiping its sales history
and Best Match boost. So a relist is only allowed for genuine dead stock
(no sales, traffic at/below the gates); anything still earning is kept, with the
reason surfaced. ``refresh_listings`` enforces this authoritatively (it's the one
chokepoint every relist path goes through) and ``classify_stale`` shares the same
predicate for the auto job's hard tier.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import ebay_listing_refresher as refresher
from app.services.ebay_listing_refresher import relist_eligible


@pytest.fixture(autouse=True)
def _unlimited_credit_budget():
    """Keep the live listing-credit ledger out of these tests.

    ``refresh_listings`` trims every batch to this month's credit headroom, read
    from the real settings and ledger. Once the month's budget is spent, every
    relist here came back "budget exhausted" before reaching the guard under test.
    The budget has its own tests in test_credit_enforcement.py.
    """

    async def keep_all(item_ids, cache_map):
        return item_ids, []

    with patch.object(refresher, "_apply_credit_budget", keep_all):
        yield


# --- predicate -------------------------------------------------------------


def test_watchers_block():
    ok, reason = relist_eligible(quantity_sold=0, views=0, watchers=9, skip_views_over=50, skip_watchers_over=3)
    assert ok is False
    assert "watchers" in reason


def test_none_gates_disable_traffic_checks():
    # With gates off, only the sales rule remains.
    ok, _ = relist_eligible(quantity_sold=0, views=10_000, watchers=999, skip_views_over=None, skip_watchers_over=None)
    assert ok is True
    ok, reason = relist_eligible(quantity_sold=1, views=0, watchers=0, skip_views_over=None, skip_watchers_over=None)
    assert ok is False and "sales" in reason


# --- enforcement in refresh_listings ---------------------------------------


async def test_refresh_listings_blocks_non_dead_stock():
    # A = dead stock (relists); B = has sales (blocked); C = too many views (blocked).
    cache = {
        "items": [
            {"item_id": "A", "quantity_sold": 0},
            {"item_id": "B", "quantity_sold": 3},
            {"item_id": "C", "quantity_sold": 0},
        ]
    }
    metrics = {"A": {"views": 5, "watchers": 0}, "C": {"views": 500, "watchers": 0}}

    async def _fake_single(item_id, cached_item=None):
        return {"item_id": item_id, "status": "refreshed", "new_item_id": f"N{item_id}", "rows_migrated": 1}

    single = AsyncMock(side_effect=_fake_single)
    record = Mock()

    with (
        patch.object(refresher, "load_cache", return_value=cache),
        patch.object(refresher, "refresh_single_listing", single),
        patch.object(refresher, "fetch_orders_and_sync", AsyncMock()),
        patch("app.db.inventory_db.available_counts_by_listing", return_value={}),
        patch("app.db.metrics_db.get_latest_per_item", return_value=metrics),
        patch("app.db.metrics_db.record_actions", record),
        patch("app.db.settings_db.get_setting", return_value=None),  # default gates 50 / 3
    ):
        result = await refresher.refresh_listings(["A", "B", "C"])

    assert result["refreshed"] == 1
    assert result["skipped"] == 2
    by_id = {r["item_id"]: r for r in result["results"]}
    assert by_id["A"]["status"] == "refreshed"
    assert by_id["B"]["status"] == "skipped" and "sales" in by_id["B"]["error"]
    assert by_id["C"]["status"] == "skipped" and "views" in by_id["C"]["error"]

    # Only the eligible listing was actually ended/relisted...
    single.assert_awaited_once()
    assert single.await_args.args[0] == "A"
    # ...and only its NEW id is logged for cooldown/attribution.
    record.assert_called_once_with(["NA"], "refresh")


async def test_refresh_listings_forces_the_order_sync():
    """The pre-relist order import must bypass the orders cache.

    ``fetch_orders_and_sync()`` short-circuits on a sub-5-minute-old cache and
    skips the sync entirely, so without ``force=True`` the "fresh sold state"
    the dead-stock guard reads is whatever was true before the last sale — and
    a listing that just sold out gets relisted out from under its buyer.
    """
    sync = AsyncMock()

    async def _fake_single(item_id, cached_item=None):
        return {"item_id": item_id, "status": "refreshed", "new_item_id": "NA"}

    with (
        patch.object(refresher, "load_cache", return_value={"items": [{"item_id": "A", "quantity_sold": 0}]}),
        patch.object(refresher, "refresh_single_listing", AsyncMock(side_effect=_fake_single)),
        patch.object(refresher, "fetch_orders_and_sync", sync),
        patch("app.db.inventory_db.available_counts_by_listing", return_value={}),
        patch("app.db.metrics_db.get_latest_per_item", return_value={}),
        patch("app.db.metrics_db.record_actions", Mock()),
        patch("app.db.settings_db.get_setting", return_value=None),
    ):
        await refresher.refresh_listings(["A"])

    sync.assert_awaited_once_with(force=True)


async def test_refresh_listings_uses_settings_gates():
    # A listing with 20 watchers passes the default gate (3) only if the saved
    # settings raise it — proves the guard reads the same settings the auto job does.
    cache = {"items": [{"item_id": "A", "quantity_sold": 0}]}
    metrics = {"A": {"views": 0, "watchers": 20}}

    async def _fake_single(item_id, cached_item=None):
        return {"item_id": item_id, "status": "refreshed", "new_item_id": "NA"}

    with (
        patch.object(refresher, "load_cache", return_value=cache),
        patch.object(refresher, "refresh_single_listing", AsyncMock(side_effect=_fake_single)),
        patch.object(refresher, "fetch_orders_and_sync", AsyncMock()),
        patch("app.db.inventory_db.available_counts_by_listing", return_value={}),
        patch("app.db.metrics_db.get_latest_per_item", return_value=metrics),
        patch("app.db.metrics_db.record_actions", Mock()),
        patch("app.db.settings_db.get_setting", return_value='{"skip_watchers_over": 50}'),
    ):
        result = await refresher.refresh_listings(["A"])

    assert result["refreshed"] == 1  # 20 watchers <= raised gate of 50


async def test_refresh_listings_aborts_when_order_sync_fails():
    # Relist migrates rows to a NEW item_id; if a just-sold copy hasn't been
    # imported yet, its order references the OLD id and sold-attribution falls
    # into the fragile SKU-fallback path. Stale sold data must block the batch.
    cache = {"items": [{"item_id": "A", "quantity_sold": 0}]}
    single = AsyncMock()

    with (
        patch.object(refresher, "load_cache", return_value=cache),
        patch.object(refresher, "refresh_single_listing", single),
        patch.object(refresher, "fetch_orders_and_sync", AsyncMock(side_effect=RuntimeError("Not connected"))),
        patch("app.db.metrics_db.get_latest_per_item", return_value={}),
        patch("app.db.metrics_db.record_actions", Mock()),
        patch("app.db.settings_db.get_setting", return_value=None),
    ):
        result = await refresher.refresh_listings(["A"])

    assert result["refreshed"] == 0
    assert result["errors"] == 1
    assert "order sync" in result["results"][0]["error"]
    single.assert_not_awaited()  # nothing touched eBay


async def test_refresh_listings_skips_locally_sold_out_listing():
    # The freshly-synced local DB is the authoritative sold signal: a listing
    # whose every tracked copy is sold/shipped must not be relisted even when
    # the (older) eBay cache still shows stock.
    cache = {"items": [{"item_id": "A", "quantity": 1, "quantity_sold": 0}]}
    single = AsyncMock()

    with (
        patch.object(refresher, "load_cache", return_value=cache),
        patch.object(refresher, "refresh_single_listing", single),
        patch.object(refresher, "fetch_orders_and_sync", AsyncMock()),
        patch("app.db.inventory_db.available_counts_by_listing", return_value={"A": 0}),
        patch("app.db.metrics_db.get_latest_per_item", return_value={}),
        patch("app.db.metrics_db.record_actions", Mock()),
        patch("app.db.settings_db.get_setting", return_value=None),
    ):
        result = await refresher.refresh_listings(["A"])

    assert result["skipped"] == 1
    assert "sold" in result["results"][0]["error"]
    single.assert_not_awaited()
