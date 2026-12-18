from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from app.services import store_closing
from app.services.ebay_marketing import markdown_body

CLOSE_AT = datetime(2027, 1, 1, 4, tzinfo=UTC)


def _cache(*items: tuple[str, str]) -> dict:
    return {
        "metadata": {"fetched_at": CLOSE_AT.timestamp()},
        "items": [{"item_id": iid, "end_time": end} for iid, end in items],
    }


async def test_nothing_ends_before_close_time(inventory_db_path):
    store_closing.save_state({"close_at": CLOSE_AT.isoformat()})
    end = AsyncMock()
    with patch("app.services.ebay_trading_listings.end_listing", end):
        assert await store_closing.run_store_closing(datetime(2026, 12, 31, 12, tzinfo=UTC)) is None
    end.assert_not_awaited()


async def test_ends_soonest_renewal_first_and_stops_at_the_call_limit(inventory_db_path):
    store_closing.save_state({"close_at": CLOSE_AT.isoformat()})
    cache = _cache(
        ("unknown", ""),
        ("late", "2027-01-20T00:00:00.000Z"),
        ("soon", "2027-01-01T06:00:00.000Z"),
        ("mid", "2027-01-09"),
    )
    calls: list[str] = []

    async def fake_end(item_id: str, *, mark_ended: bool) -> dict:
        assert mark_ended is False
        calls.append(item_id)
        if item_id == "late":
            return {"status": "error", "error": "Call usage limit has been reached."}
        return {"status": "ended"}

    with (
        patch("app.services.ebay_inventory_cache.load_cache", return_value=cache),
        patch("app.services.ebay_trading_listings.end_listing", fake_end),
        patch.object(store_closing, "send_alert", AsyncMock()),
    ):
        tick = await store_closing.run_store_closing(CLOSE_AT)

    assert calls == ["soon", "mid", "late"]
    assert "unknown" not in calls
    assert tick["ended"] == 2
    assert tick["call_limited"] is True
    assert "finished_at" not in store_closing.load_state()


async def test_ends_what_ebay_still_lists_then_finishes_when_ebay_lists_nothing(inventory_db_path):
    store_closing.save_state({"close_at": CLOSE_AT.isoformat(), "last_tick": {}, "ended_total": 5})
    active_ids = AsyncMock(side_effect=[{"missed"}, set()])
    end = AsyncMock(return_value={"status": "ended"})
    alert = AsyncMock()
    with (
        patch("app.services.ebay_inventory_cache.load_cache", return_value=_cache()),
        patch("app.services.ebay_inventory_cache.active_set.refresh_active_ids", active_ids),
        patch("app.services.ebay_trading_listings.end_listing", end),
        patch.object(store_closing, "send_alert", alert),
    ):
        await store_closing.run_store_closing(CLOSE_AT)
        assert "finished_at" not in store_closing.load_state()
        await store_closing.run_store_closing(CLOSE_AT)
        assert await store_closing.run_store_closing(CLOSE_AT) is None

    end.assert_awaited_once_with("missed", mark_ended=False)
    state = store_closing.load_state()
    assert state["finished_at"] == CLOSE_AT.isoformat()
    assert state["ended_total"] == 6
    assert alert.await_args.args[0] == "store-closed"


def test_markdown_carries_the_description_and_banner_ebay_requires():
    body = markdown_body("Sale", CLOSE_AT, CLOSE_AT, ["1", "2"], 75, "https://i.ebayimg.com/x.jpg")
    assert body["description"] == "Sale"
    assert body["promotionImageUrl"] == "https://i.ebayimg.com/x.jpg"
    assert body["selectedInventoryDiscounts"] == [
        {
            "discountBenefit": {"percentageOffItem": "75"},
            "inventoryCriterion": {"inventoryCriterionType": "INVENTORY_BY_VALUE", "listingIds": ["1", "2"]},
        }
    ]


async def test_guard_closes_the_whole_store_when_free_listings_run_out(inventory_db_path):
    from app.services.listing_credits import guard_job
    from app.services.listing_credits.cycle import cycle_bounds
    from app.services.listing_credits.settings import CreditSettings

    now = datetime(2026, 12, 7, 10, tzinfo=UTC)

    class FixedNow(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    store_closing.save_state({"close_at": CLOSE_AT.isoformat()})
    start, end = cycle_bounds("2026-12")
    status = {
        "cycle": "2026-12",
        "cycle_start": start.isoformat(),
        "cycle_end": end.isoformat(),
        "projected_total": 12000,
        "snapshot_age_hours": 0.5,
        "fee_line_date": "2026-12-08",
    }
    renewing_soon = {
        "item_id": "dead",
        "start_time": "2026-11-07T16:00:00.000Z",
        "end_time": "2026-12-07T16:00:00.000Z",
    }
    end_targets = AsyncMock()
    alert = AsyncMock()
    with (
        patch.object(guard_job, "datetime", FixedNow),
        patch.object(guard_job, "sync_renewal_schedule"),
        patch.object(guard_job, "credit_status", return_value=status),
        patch.object(guard_job.credits_db, "renewals_between", return_value=[renewing_soon]),
        patch.object(guard_job, "attach_engagement"),
        patch.object(guard_job.credits_db, "pending_relists", return_value=[]),
        patch.object(guard_job.credits_db, "guard_ends_since", return_value=0),
        patch.object(guard_job, "_end_targets", end_targets),
        patch.object(guard_job, "send_alert", alert),
    ):
        plan = await guard_job.run_credit_guard(settings=CreditSettings())

    assert plan["status"] == "store_closing"
    end_targets.assert_not_awaited()
    assert store_closing.load_state()["close_at"] == now.isoformat()
    assert alert.await_args.args[0] == "store-closing-early"

    end = AsyncMock(return_value={"status": "ended"})
    with (
        patch("app.services.ebay_inventory_cache.load_cache", return_value=_cache(("a", "2026-12-07T16:00:00.000Z"))),
        patch("app.services.ebay_trading_listings.end_listing", end),
        patch.object(
            store_closing, "_fresh_snapshot", AsyncMock(return_value=_cache(("a", "2026-12-07T16:00:00.000Z")))
        ),
    ):
        tick = await store_closing.run_store_closing(now)
    assert tick["ended"] == 1


async def test_scheduled_closing_does_nothing_with_developer_mode_off(inventory_db_path, monkeypatch):
    from app.services import dev_mode
    from app.services.listing_credits import guard_job, relist_job

    monkeypatch.setattr(dev_mode, "_persisted", False)
    store_closing.save_state({"close_at": CLOSE_AT.isoformat()})
    end = AsyncMock()
    load_settings = AsyncMock()
    with (
        patch("app.services.ebay_trading_listings.end_listing", end),
        patch("app.services.ebay_inventory_cache.load_cache", return_value=_cache(("a", ""))),
        patch.object(guard_job, "load_settings", load_settings),
        patch.object(relist_job, "load_settings", load_settings),
    ):
        assert await store_closing.run_store_closing(CLOSE_AT) is None
        assert store_closing.close_now(CLOSE_AT) is None
        assert await guard_job.maybe_run_credit_guard() is None
        assert await relist_job.maybe_run_credit_relist() is None
    end.assert_not_awaited()
    load_settings.assert_not_called()
    assert store_closing.load_state() == {"close_at": CLOSE_AT.isoformat()}

    monkeypatch.setattr(dev_mode, "_persisted", True)
    with (
        patch("app.services.ebay_trading_listings.end_listing", AsyncMock(return_value={"status": "ended"})) as live,
        patch("app.services.ebay_inventory_cache.load_cache", return_value=_cache(("a", ""))),
        patch.object(store_closing, "send_alert", AsyncMock()),
    ):
        tick = await store_closing.run_store_closing(CLOSE_AT)
    assert tick["ended"] == 1 and live.await_count == 1
