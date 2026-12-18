"""Tests for the daily auto price update job (selection rules + gating)."""

import asyncio
import json
from unittest.mock import patch

from app.services.price_audit.auto_update import (
    maybe_run_auto_price_update,
    run_auto_price_update,
    select_auto_updates,
)


def _item(direction="underpriced", ebay=10.0, target=12.0, diff=None, **extra):
    if diff is None and target is not None:
        diff = round(ebay - target, 2)
    return {
        "item_id": extra.pop("item_id", "1"),
        "title": "Card",
        "ebay_price": ebay,
        "target_price": target,
        "difference": diff,
        "direction": direction,
        **extra,
    }


DEFAULTS = {
    "auto_update_enabled": True,
    "update_underpriced": True,
    "update_overpriced": True,
    "change_unit": "$",
    "min_change": None,
    "max_change": None,
}


class TestSelectAutoUpdates:
    def test_open_bounds_take_both_directions(self):
        items = [
            _item("underpriced", ebay=5, target=8, item_id="a"),
            _item("overpriced", ebay=10, target=7, item_id="b"),
            _item("correct", ebay=5, target=5, diff=0.0, item_id="c"),
            _item("unknown", target=None, diff=None, item_id="d"),
        ]
        picked = {i["item_id"] for i in select_auto_updates(items, DEFAULTS)}
        assert picked == {"a", "b"}

    def test_direction_toggles(self):
        items = [
            _item("underpriced", item_id="under"),
            _item("overpriced", ebay=10, target=7, item_id="over"),
        ]
        only_up = {**DEFAULTS, "update_overpriced": False}
        assert [i["item_id"] for i in select_auto_updates(items, only_up)] == ["under"]
        only_down = {**DEFAULTS, "update_underpriced": False}
        assert [i["item_id"] for i in select_auto_updates(items, only_down)] == ["over"]

    def test_dollar_window(self):
        items = [
            _item(ebay=10.0, target=10.20, item_id="tiny"),  # move 0.20
            _item(ebay=10.0, target=12.0, item_id="mid"),  # move 2.00
            _item(ebay=10.0, target=40.0, item_id="huge"),  # move 30.00
        ]
        settings = {**DEFAULTS, "min_change": 0.5, "max_change": 10.0}
        assert [i["item_id"] for i in select_auto_updates(items, settings)] == ["mid"]

    def test_percent_window_relative_to_ebay_price(self):
        items = [
            _item(ebay=100.0, target=102.0, item_id="two-pct"),
            _item(ebay=10.0, target=12.0, item_id="twenty-pct"),
        ]
        settings = {**DEFAULTS, "change_unit": "%", "min_change": 10}
        assert [i["item_id"] for i in select_auto_updates(items, settings)] == ["twenty-pct"]

    def test_null_difference_never_qualifies(self):
        items = [_item(diff=0, target=None), {"direction": "underpriced", "difference": None, "target_price": 5.0}]
        items[0]["target_price"] = None
        assert select_auto_updates(items, DEFAULTS) == []

    def test_zero_ebay_price_percent_is_zero_magnitude(self):
        item = _item(ebay=0.0, target=5.0, diff=-5.0)
        settings = {**DEFAULTS, "change_unit": "%", "min_change": 1}
        assert select_auto_updates([item], settings) == []

    def test_graded_slabs_never_selected(self):
        """Even a fully priced graded slab (fresh cached comp) must not be
        auto-repriced — its eBay-floor anchor is too noisy to push unattended."""
        slab = _item("overpriced", ebay=500, target=432, item_id="slab", is_graded=True)
        raw = _item("overpriced", ebay=10, target=7, item_id="raw", is_graded=False)
        assert [i["item_id"] for i in select_auto_updates([slab, raw], DEFAULTS)] == ["raw"]


class TestRunAutoPriceUpdate:
    def _audit(self, items):
        return {
            "total_checked": len(items),
            "total_underpriced": sum(1 for i in items if i["direction"] == "underpriced"),
            "total_overpriced": sum(1 for i in items if i["direction"] == "overpriced"),
            "items": items,
        }

    def test_dry_run_plans_without_revising(self):
        items = [_item(ebay=5, target=8, item_id="a"), _item("overpriced", ebay=10, target=7, item_id="b")]
        with (
            patch("app.services.price_audit.store.load_cached_audit", return_value=None),
            patch("app.services.price_audit.auto_update.run_price_audit", return_value=self._audit(items)) as scan,
            patch("app.services.ebay_trading_api.revise_listing") as revise,
        ):
            result = asyncio.run(run_auto_price_update(DEFAULTS, dry_run=True))
        revise.assert_not_called()
        # The auto job refreshes TCG prices but never fetches graded comps.
        assert scan.call_args.kwargs.get("skip_graded") is True
        assert result["dry_run"] is True
        assert result["planned"] == 2
        assert result["skipped_by_filter"] == 0
        # net = (8-5) + (7-10) = 0
        assert result["net_change"] == 0.0
        assert {i["item_id"] for i in result["items"]} == {"a", "b"}

    def test_dry_run_reuses_cached_audit_without_scanning(self):
        items = [_item(ebay=5, target=8, item_id="a")]
        with (
            patch("app.services.price_audit.store.load_cached_audit", return_value=self._audit(items)),
            patch("app.services.price_audit.auto_update.run_price_audit") as scan,
            patch("app.services.ebay_trading_api.revise_listing") as revise,
        ):
            result = asyncio.run(run_auto_price_update(DEFAULTS, dry_run=True))
        scan.assert_not_called()
        revise.assert_not_called()
        assert result["dry_run"] is True
        assert result["planned"] == 1

    def test_real_run_always_scans_fresh(self):
        items = [_item(ebay=5, target=8, item_id="a")]
        with (
            patch("app.services.price_audit.store.load_cached_audit") as cache,
            patch("app.services.price_audit.auto_update.run_price_audit", return_value=self._audit(items)) as scan,
            patch("app.services.ebay_trading_api.revise_listing", return_value={"status": "revised"}),
            patch("app.services.price_audit.auto_update.remove_items_from_cache"),
        ):
            result = asyncio.run(run_auto_price_update(DEFAULTS))
        cache.assert_not_called()
        assert scan.call_args.kwargs.get("skip_graded") is True
        assert result["updated"] == 1

    def test_real_run_revises_selected_to_target(self):
        items = [
            _item(ebay=5, target=8, item_id="a"),
            _item(ebay=10.0, target=10.10, item_id="tiny"),  # filtered by min_change
        ]
        settings = {**DEFAULTS, "min_change": 0.5}
        revised: list[tuple] = []

        async def fake_revise(item_id, price=None, **kwargs):
            revised.append((item_id, price))
            return {"status": "revised"}

        with (
            patch("app.services.price_audit.auto_update.run_price_audit", return_value=self._audit(items)),
            patch("app.services.ebay_trading_api.revise_listing", side_effect=fake_revise),
            patch("app.services.price_audit.auto_update.remove_items_from_cache") as drop,
        ):
            result = asyncio.run(run_auto_price_update(settings))

        assert revised == [("a", 8)]
        assert result["updated"] == 1
        assert result["errors"] == 0
        assert result["planned"] == 1
        assert result["skipped_by_filter"] == 1
        drop.assert_called_once_with({"a"})


class TestMaybeRunGates:
    def test_noop_when_disabled(self):
        stored = {"price_audit_auto_settings": json.dumps({**DEFAULTS, "auto_update_enabled": False})}
        with (
            patch("app.db.settings_db.get_setting", side_effect=stored.get),
            patch("app.services.price_audit.auto_update.run_auto_price_update") as run,
        ):
            assert asyncio.run(maybe_run_auto_price_update()) is None
        run.assert_not_called()

    def test_noop_when_no_settings_saved(self):
        with (
            patch("app.db.settings_db.get_setting", return_value=None),
            patch("app.services.price_audit.auto_update.run_auto_price_update") as run,
        ):
            assert asyncio.run(maybe_run_auto_price_update()) is None
        run.assert_not_called()

    def test_24h_gate_skips_recent_run(self):
        from datetime import UTC, datetime

        stored = {
            "price_audit_auto_settings": json.dumps(DEFAULTS),
            "price_audit_auto_last_run": json.dumps({"ran_at": datetime.now(UTC).isoformat()}),
        }
        with (
            patch("app.db.settings_db.get_setting", side_effect=stored.get),
            patch("app.services.price_audit.auto_update.run_auto_price_update") as run,
        ):
            assert asyncio.run(maybe_run_auto_price_update()) is None
        run.assert_not_called()

    def test_runs_and_persists_summary_when_due(self):
        from datetime import UTC, datetime, timedelta

        old = (datetime.now(UTC) - timedelta(hours=30)).isoformat()
        stored = {
            "price_audit_auto_settings": json.dumps(DEFAULTS),
            "price_audit_auto_last_run": json.dumps({"ran_at": old}),
        }
        saved: dict = {}

        async def fake_run(settings, dry_run=False):
            return {"checked": 3, "planned": 2, "updated": 2, "errors": 0, "net_change": 4.5}

        with (
            patch("app.db.settings_db.get_setting", side_effect=stored.get),
            patch("app.db.settings_db.save_setting", side_effect=lambda k, v: saved.__setitem__(k, v)),
            patch("app.services.price_audit.auto_update.run_auto_price_update", side_effect=fake_run),
        ):
            summary = asyncio.run(maybe_run_auto_price_update())

        assert summary is not None
        assert summary["updated"] == 2
        assert summary["net_change"] == 4.5
        persisted = json.loads(saved["price_audit_auto_last_run"])
        assert persisted["ran_at"] == summary["ran_at"]
