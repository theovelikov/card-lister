"""The revise path must learn each listing's channel and skip the doomed
Trading-API ReviseItem for Inventory-API-managed listings."""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import listing_channel
from app.services import ebay_trading_revise as rev


class TestChannelStore:
    def test_round_trip_and_clear(self, inventory_db_path):
        assert listing_channel.get_channel("X") is None
        listing_channel.set_channel("X", listing_channel.INVENTORY)
        assert listing_channel.get_channel("X") == "inventory"
        listing_channel.set_channel("X", listing_channel.TRADING)
        assert listing_channel.get_channel("X") == "trading"
        listing_channel.clear_channel("X")
        assert listing_channel.get_channel("X") is None

    def test_set_ignores_bad_channel(self, inventory_db_path):
        listing_channel.set_channel("X", "garbage")
        assert listing_channel.get_channel("X") is None


def _patches(*, revise, inv):
    return (
        patch("app.services.ebay_trading_revise.get_user_token", AsyncMock(return_value="tok")),
        patch("app.services.ebay_trading_revise.revise_item", revise),
        patch("app.services.ebay_trading_revise._revise_via_inventory_api", inv),
        patch("app.services.ebay_trading_revise._resolve_quantity_sold", return_value=0),
        patch("app.services.ebay_trading_revise._update_cache_item"),
    )


class TestReviseChannelSkip:
    async def test_learns_inventory_on_block_then_skips(self, inventory_db_path):
        # 1st revise: ReviseItem is blocked -> learns "inventory", falls back.
        revise = AsyncMock(return_value={"item_id": "1", "status": "error", "error": "not allowed for inventory items"})
        inv = AsyncMock(return_value={"item_id": "1", "status": "revised"})
        p = _patches(revise=revise, inv=inv)
        with p[0], p[1], p[2], p[3], p[4]:
            r1 = await rev.revise_listing("1", price=9.99)
        assert r1["status"] == "revised"
        assert revise.await_count == 1  # paid the Trading call once
        assert listing_channel.get_channel("1") == "inventory"

        # 2nd revise: channel known -> ReviseItem is skipped entirely.
        revise.reset_mock()
        with p[0], p[1], p[2], p[3], p[4]:
            r2 = await rev.revise_listing("1", price=8.88)
        assert r2["status"] == "revised"
        assert revise.await_count == 0  # skipped the doomed Trading call
        assert inv.await_count == 2

    async def test_learns_trading_on_success(self, inventory_db_path):
        revise = AsyncMock(return_value={"item_id": "2", "status": "revised"})
        inv = AsyncMock(return_value={"item_id": "2", "status": "revised"})
        p = _patches(revise=revise, inv=inv)
        with p[0], p[1], p[2], p[3], p[4]:
            await rev.revise_listing("2", price=5.00)
        assert listing_channel.get_channel("2") == "trading"
        assert inv.await_count == 0  # Trading worked; no fallback

    async def test_quota_error_does_not_learn_inventory(self, inventory_db_path):
        revise = AsyncMock(
            return_value={"item_id": "3", "status": "error", "error": "call usage limit has been reached"}
        )
        inv = AsyncMock(return_value={"item_id": "3", "status": "error", "error": "no sku"})
        p = _patches(revise=revise, inv=inv)
        with p[0], p[1], p[2], p[3], p[4]:
            await rev.revise_listing("3", price=5.00)
        # A transient quota error is not a channel signal.
        assert listing_channel.get_channel("3") is None

    async def test_stale_inventory_hint_self_heals(self, inventory_db_path):
        listing_channel.set_channel("4", listing_channel.INVENTORY)
        revise = AsyncMock(return_value={"item_id": "4", "status": "revised"})
        inv = AsyncMock(return_value={"item_id": "4", "status": "error", "error": "sku gone"})
        p = _patches(revise=revise, inv=inv)
        with p[0], p[1], p[2], p[3], p[4]:
            r = await rev.revise_listing("4", price=5.00)
        assert r["status"] == "error"
        assert revise.await_count == 0  # trusted the (stale) hint, skipped Trading
        assert listing_channel.get_channel("4") is None  # but forgot it for next time

    async def test_compound_edit_fails_when_condition_does_not_apply(self, inventory_db_path):
        revise = AsyncMock(return_value={"item_id": "5", "status": "revised"})
        inv = AsyncMock(return_value={"item_id": "5", "status": "error", "error": "descriptor rejected"})
        p = _patches(revise=revise, inv=inv)
        with p[0], p[1], p[2], p[3], p[4]:
            result = await rev.revise_listing("5", title="Updated title", condition="LP")

        assert result["status"] == "error"
        assert "Condition update failed" in result["error"]
