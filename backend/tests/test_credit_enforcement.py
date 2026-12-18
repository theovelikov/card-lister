"""The spend gate: what it blocks, what it trims, and what it must never charge for.

Enforcement lives in the four functions that actually call eBay's publish APIs
rather than in the routers, so it covers the scripts that import the services
directly too. These tests exercise that layer with the HTTP calls patched out.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import credits_db
from app.services.listing_credits import settings as credit_settings
from app.services.listing_credits.recorder import (
    CreditCapExceeded,
    credit_override,
    refresher_headroom,
    spend_gate,
    trim_to_budget,
)


@pytest.fixture
def credits_env(tmp_path, monkeypatch):
    """Throwaway DB plus a known settings blob."""
    import app.db.inventory_db.connection as connection

    monkeypatch.setattr(connection, "INVENTORY_DB_PATH", tmp_path / "inventory.db")
    connection.init_inventory_db()
    return connection


def _fill(n: int, *, kind: str = "publish", source: str = "test") -> None:
    """Burn ``n`` credits in the current cycle."""
    from app.services.listing_credits.cycle import cycle_of, local_date, utc_iso

    now = datetime.now(UTC)
    cycle = cycle_of(now)
    credits_db.record_credits(
        [
            {
                "cycle": cycle,
                "occurred_at": utc_iso(now),
                "occurred_date_pt": local_date(now),
                "kind": kind,
                "item_id": f"x{i}",
                "source": source,
                "credits": 1,
                "dedupe_key": f"{kind}:{source}:{i}",
            }
            for i in range(n)
        ]
    )


class TestSpendGate:
    @pytest.mark.asyncio
    async def test_blocks_a_spend_that_would_breach_the_cap(self, credits_env):
        credit_settings.save_settings({"cap": 100, "hard_margin": 0})
        _fill(98)
        with pytest.raises(CreditCapExceeded) as exc:
            await spend_gate(5, purpose="test")
        assert exc.value.headroom == 2

    @pytest.mark.asyncio
    async def test_hard_margin_stops_short_of_the_cap(self, credits_env):
        """The margin exists so a small forecast error doesn't tip into $0.25 fees."""
        credit_settings.save_settings({"cap": 100, "hard_margin": 25})
        _fill(75)
        with pytest.raises(CreditCapExceeded):
            await spend_gate(1, purpose="test")

    @pytest.mark.asyncio
    async def test_overage_allowance_buys_headroom_deliberately(self, credits_env):
        credit_settings.save_settings({"cap": 100, "hard_margin": 0, "overage_allowance": 50})
        _fill(100)
        await spend_gate(10, purpose="test")  # does not raise

    @pytest.mark.asyncio
    async def test_disabled_enforcement_never_blocks(self, credits_env):
        credit_settings.save_settings({"cap": 100, "hard_margin": 0, "enforcement_enabled": False})
        _fill(500)
        await spend_gate(50, purpose="test")

    @pytest.mark.asyncio
    async def test_explicit_override_bypasses_the_gate(self, credits_env):
        credit_settings.save_settings({"cap": 100, "hard_margin": 0})
        _fill(100)
        with credit_override():
            await spend_gate(10, purpose="forced")
        with pytest.raises(CreditCapExceeded):
            await spend_gate(10, purpose="not forced")

    @pytest.mark.asyncio
    async def test_a_reconcile_anchor_drives_the_gate(self, credits_env):
        """Seller Hub's number, not ours, is what the cap is measured against."""
        credit_settings.save_settings({"cap": 100, "hard_margin": 0})
        credits_db.set_reconcile_anchor(_cycle(), 99)
        with pytest.raises(CreditCapExceeded):
            await spend_gate(5, purpose="test")

    @pytest.mark.asyncio
    async def test_relist_is_blocked_before_calling_ebay(self, credits_env):
        from app.services import ebay_trading_listings

        credit_settings.save_settings({"cap": 100, "hard_margin": 0})
        _fill(100)
        with (
            patch.object(ebay_trading_listings, "get_user_token", AsyncMock()) as get_token,
            pytest.raises(CreditCapExceeded),
        ):
            await ebay_trading_listings.relist_item("ended-1")
        get_token.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_inventory_publish_is_blocked_before_calling_ebay(self, credits_env):
        from app.services import ebay_inventory_primitives

        credit_settings.save_settings({"cap": 100, "hard_margin": 0})
        _fill(100)
        client = MagicMock()
        client.post = AsyncMock()

        with pytest.raises(CreditCapExceeded):
            await ebay_inventory_primitives._publish_offer(client, "token", "offer-1")

        client.post.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_trading_create_is_blocked_before_listing_call(self, credits_env):
        from app.services import ebay_trading_listings

        credit_settings.save_settings({"cap": 100, "hard_margin": 0})
        _fill(100)
        with (
            patch.object(ebay_trading_listings, "get_user_token", AsyncMock(return_value="token")),
            patch.object(ebay_trading_listings, "trading_post", AsyncMock()) as trading_post,
            pytest.raises(CreditCapExceeded),
        ):
            await ebay_trading_listings.add_fixed_price_item("<request />")

        trading_post.assert_not_awaited()


def _cycle() -> str:
    from app.services.listing_credits.cycle import cycle_of

    return cycle_of(datetime.now(UTC))


class TestTrimToBudget:
    """Batches trim rather than fail — listing 300 of 500 beats listing none."""

    @pytest.mark.asyncio
    async def test_returns_zero_rather_than_negative_when_over(self, credits_env):
        credit_settings.save_settings({"cap": 100, "hard_margin": 0})
        _fill(120)
        assert await trim_to_budget(20, purpose="test") == 0


class TestRefresherSubBudget:
    @pytest.mark.asyncio
    async def test_refresher_pool_is_capped_independently(self, credits_env):
        credit_settings.save_settings({"cap": 10000, "hard_margin": 0, "refresher_credit_budget": 300})
        _fill(250, kind="relist", source="refresher")
        assert await refresher_headroom() == 50

    @pytest.mark.asyncio
    async def test_other_spenders_do_not_drain_the_refresher_pool(self, credits_env):
        credit_settings.save_settings({"cap": 10000, "hard_margin": 0, "refresher_credit_budget": 300})
        _fill(900, kind="publish", source="bulk_publish")
        assert await refresher_headroom() == 300

    @pytest.mark.asyncio
    async def test_refresher_pool_cannot_exceed_the_general_headroom(self, credits_env):
        """Near the cap, the sub-budget is clamped by the real one."""
        credit_settings.save_settings({"cap": 1000, "hard_margin": 0, "refresher_credit_budget": 300})
        _fill(980, kind="publish", source="bulk_publish")
        assert await refresher_headroom() == 20


class TestOwnerCapsNeedDeveloperMode:
    @pytest.fixture
    def dev_mode_off(self, monkeypatch):
        from app.services import dev_mode

        monkeypatch.setattr(dev_mode, "_persisted", False)

    @pytest.mark.asyncio
    async def test_spend_gate_does_not_block_without_developer_mode(self, credits_env, dev_mode_off):
        _fill(11_000)
        await spend_gate(5, purpose="test")

    @pytest.mark.asyncio
    async def test_bulk_publish_is_not_trimmed_without_developer_mode(self, credits_env, dev_mode_off):
        _fill(11_000)
        assert await trim_to_budget(40, purpose="test") == 40

    @pytest.mark.asyncio
    async def test_manual_refresh_is_not_capped_at_300_without_developer_mode(self, credits_env, dev_mode_off):
        from app.services.ebay_listing_refresher import _apply_credit_budget

        _fill(300, kind="relist", source="refresher")
        ids = [f"item{i}" for i in range(5)]
        kept, skipped = await _apply_credit_budget(ids, {})
        assert kept == ids
        assert skipped == []

    @pytest.mark.asyncio
    async def test_manual_refresh_stays_capped_in_developer_mode(self, credits_env):
        from app.services.ebay_listing_refresher import _apply_credit_budget

        _fill(300, kind="relist", source="refresher")
        kept, skipped = await _apply_credit_budget(["a", "b"], {})
        assert kept == []
        assert len(skipped) == 2

    @pytest.mark.asyncio
    async def test_auto_refresh_is_not_boundary_restricted_without_developer_mode(self, credits_env, dev_mode_off):
        from app.services.ebay_listing_refresher import _boundary_only_hard_tier

        kept, skipped = await _boundary_only_hard_tier(["a", "b"], [{"item_id": "a"}, {"item_id": "b"}])
        assert kept == ["a", "b"]
        assert skipped == 0


class TestRecordingOnlyOnSuccess:
    """A publish that failed must not be billed; one that succeeded must be."""

    @pytest.mark.asyncio
    async def test_failed_publish_records_nothing(self, credits_env):
        from app.services.ebay_inventory_primitives import _publish_offer

        resp = MagicMock(status_code=500, text="boom")
        client = MagicMock()
        client.post = AsyncMock(return_value=resp)

        with (
            patch("app.services.ebay_inventory_primitives.request_with_retries", AsyncMock(return_value=resp)),
            pytest.raises(RuntimeError),
        ):
            await _publish_offer(client, "tok", "offer-1")

        assert credits_db.credits_in_cycle(_cycle()) == 0

    @pytest.mark.asyncio
    async def test_successful_publish_records_one_credit(self, credits_env):
        from app.services.ebay_inventory_primitives import _publish_offer

        resp = MagicMock(status_code=200)
        resp.json = MagicMock(return_value={"listingId": "L-1"})

        with patch("app.services.ebay_inventory_primitives.request_with_retries", AsyncMock(return_value=resp)):
            listing_id = await _publish_offer(MagicMock(), "tok", "offer-1", sku="SKU-1")

        assert listing_id == "L-1"
        assert credits_db.credits_in_cycle(_cycle()) == 1

    @pytest.mark.asyncio
    async def test_a_republish_returning_the_same_id_is_not_billed_twice(self, credits_env):
        from app.services.ebay_inventory_primitives import _publish_offer

        resp = MagicMock(status_code=200)
        resp.json = MagicMock(return_value={"listingId": "L-1"})

        with patch("app.services.ebay_inventory_primitives.request_with_retries", AsyncMock(return_value=resp)):
            await _publish_offer(MagicMock(), "tok", "offer-1")
            await _publish_offer(MagicMock(), "tok", "offer-1")

        assert credits_db.credits_in_cycle(_cycle()) == 1

    @pytest.mark.asyncio
    async def test_a_publish_with_no_listing_id_is_treated_as_unknown(self, credits_env):
        """Not zero — an uncounted spend is safer than an invented one."""
        from app.services.ebay_inventory_primitives import _publish_offer

        resp = MagicMock(status_code=200)
        resp.json = MagicMock(return_value={})

        with patch("app.services.ebay_inventory_primitives.request_with_retries", AsyncMock(return_value=resp)):
            assert await _publish_offer(MagicMock(), "tok", "offer-1") is None

        assert credits_db.credits_in_cycle(_cycle()) == 0

    @pytest.mark.asyncio
    async def test_verify_only_add_is_free(self, credits_env):
        """VerifyAddFixedPriceItem creates nothing, so it must not be billed."""
        from app.services import ebay_trading_listings as etl

        xml = (
            '<?xml version="1.0"?><AddFixedPriceItemResponse '
            'xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>Success</Ack>'
            "<ItemID>123</ItemID></AddFixedPriceItemResponse>"
        )
        resp = MagicMock(status_code=200, text=xml)

        with (
            patch.object(etl, "get_user_token", AsyncMock(return_value="tok")),
            patch.object(etl, "trading_post", AsyncMock(return_value=resp)),
            patch.object(etl.httpx, "AsyncClient", MagicMock()),
        ):
            result = await etl.add_fixed_price_item("<AddFixedPriceItemRequest/>", verify_only=True)

        assert result["status"] == "verified"
        assert credits_db.credits_in_cycle(_cycle()) == 0


class TestBatchTrimming:
    @pytest.mark.asyncio
    async def test_bulk_publish_trims_the_batch_and_explains_the_rest(self, credits_env):
        from app.services.ebay_inventory import _trim_offers_to_budget

        credit_settings.save_settings({"cap": 100, "hard_margin": 0})
        _fill(98)

        offers = {f"SKU-{i}": f"offer-{i}" for i in range(5)}
        kept, skipped = await _trim_offers_to_budget(offers)

        assert len(kept) == 2
        assert len(skipped) == 3
        assert all("credit cap reached" in reason for reason in skipped.values())
