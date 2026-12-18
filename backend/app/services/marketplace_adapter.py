"""Marketplace adapter layer: one interface, one implementation per channel.

Every sales channel the app syncs implements ``MarketplaceAdapter``. The shared
contract lets channel-agnostic code (the cross-channel oversell guard, future
multi-channel listing/repricing) treat eBay, TCGplayer, and any future channel
uniformly, instead of branching on the marketplace everywhere.

Adapters split into two kinds the interface deliberately hides:

- **API-driven** (``automatic_takedown = True``): can end/decrement a listing
  live via the marketplace's API. eBay is the first.
- **File-driven** (``automatic_takedown = False``): no write API, so a takedown
  is *staged* and a removal CSV is handed back for the user to upload. TCGplayer
  (whose developer API is closed) is the first; the same shape fits any other
  CSV/file-exchange channel.

The safety-critical method today is ``take_down`` — invoked by the oversell guard
when a physical card sells on one channel and must come down everywhere else. It
is intentionally conservative: under-listing (a brief gap) is always safe;
over-listing (advertising a copy that already sold) is the failure we prevent.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.db import inventory_db, tcgplayer_db

logger = logging.getLogger(__name__)


@dataclass
class TakedownResult:
    """Outcome of removing one physical card from one channel.

    ``automatic`` is True when the channel was updated live (API). When False the
    takedown was *staged* and ``removal_csv`` carries the file the user must
    upload to finish it (file-exchange channels with no write API).
    """

    platform: str
    storage_location: str
    ok: bool
    automatic: bool
    detail: str = ""
    removal_csv: str = ""
    # For file-driven channels: the per-platform inventory row that was staged
    # for removal, so the orchestrator can persist a follow-up (CSV upload) task.
    staged_row_id: int | None = None


@runtime_checkable
class MarketplaceAdapter(Protocol):
    platform: str
    automatic_takedown: bool

    async def take_down(self, storage_location: str) -> TakedownResult:
        """Remove the physical card at ``storage_location`` from this channel."""
        ...


# ---------------------------------------------------------------------------
# eBay — API-driven
# ---------------------------------------------------------------------------


class EbayAdapter:
    platform = "ebay"
    automatic_takedown = True

    async def take_down(self, storage_location: str) -> TakedownResult:
        """End/decrement the eBay listing holding this storage_location, live.

        Mirrors the source-side of ``move_ebay_to_tcg``: mark the eBay inventory
        row ended so the available count drops, then revise the listing quantity
        down to the remaining count (or end it outright at zero). Idempotent — a
        slot already gone returns ok with nothing to do.
        """
        row = inventory_db.get_available_location_by_storage(storage_location)
        if row is None:
            inventory_db.set_listing_status(storage_location, self.platform, "ended")
            return TakedownResult(self.platform, storage_location, ok=True, automatic=True, detail="already absent")

        item_id = row.get("ebay_item_id") or ""
        inventory_db.mark_rows_ended([row["id"]])
        inventory_db.set_listing_status(storage_location, self.platform, "ended")

        if not item_id:
            return TakedownResult(
                self.platform, storage_location, ok=True, automatic=True, detail="row ended (no listing id)"
            )

        from app.services.ebay_trading_listings import end_listing
        from app.services.ebay_trading_revise import revise_listing

        remaining = inventory_db.count_available_for_listing(item_id)
        try:
            if remaining <= 0:
                result = await end_listing(item_id)
                detail = f"ended listing {item_id} ({result.get('status')})"
            else:
                result = await revise_listing(item_id, quantity=remaining)
                detail = f"revised {item_id} qty->{remaining} ({result.get('status')})"
            ok = result.get("status") != "error"
        except Exception as e:  # API failure — surface, never crash the fan-out
            logger.warning("eBay take_down failed for %s (%s): %s", storage_location, item_id, e)
            return TakedownResult(self.platform, storage_location, ok=False, automatic=True, detail=str(e))

        return TakedownResult(self.platform, storage_location, ok=ok, automatic=True, detail=detail)


# ---------------------------------------------------------------------------
# TCGplayer — file-driven (no write API; closed developer API)
# ---------------------------------------------------------------------------


class TcgplayerAdapter:
    platform = "tcgplayer"
    automatic_takedown = False

    async def take_down(self, storage_location: str) -> TakedownResult:
        """Stage the TCGplayer copy for removal and hand back a removal CSV.

        TCGplayer has no write API, so we can't end the listing live. We stage the
        row as ``pending_move`` (excluded from sellable counts immediately, so the
        card stops being treated as available) and return a negative-quantity
        correction CSV for the user to upload to the Seller Portal.
        """
        row = tcgplayer_db.get_available_location_by_storage(storage_location)
        if row is None:
            inventory_db.set_listing_status(storage_location, self.platform, "ended")
            return TakedownResult(self.platform, storage_location, ok=True, automatic=False, detail="already absent")

        from app.services.tcgplayer_export import generate_correction_csv

        tcgplayer_db.mark_pending_move([row["id"]])
        inventory_db.set_listing_status(storage_location, self.platform, "pending")

        sku_id = row.get("tcgplayer_sku_id") or ""
        removal_csv = ""
        if sku_id:
            try:
                removal_csv = generate_correction_csv(
                    [{"old_sku_id": sku_id, "quantity": 1}],
                    listing_prices=tcgplayer_db.get_latest_export_prices(),
                )
            except Exception as e:  # CSV build is best-effort; staging already happened
                logger.warning("TCGplayer removal CSV build failed for %s: %s", storage_location, e)

        return TakedownResult(
            self.platform,
            storage_location,
            ok=True,
            automatic=False,
            detail="staged for removal — upload removal CSV to TCGplayer Seller Portal",
            removal_csv=removal_csv,
            staged_row_id=row["id"],
        )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_ADAPTERS: dict[str, MarketplaceAdapter] = {
    EbayAdapter.platform: EbayAdapter(),
    TcgplayerAdapter.platform: TcgplayerAdapter(),
}


def get_adapter(platform: str) -> MarketplaceAdapter | None:
    """Return the adapter for a platform, or None if no integration exists yet."""
    return _ADAPTERS.get(platform)


def registered_platforms() -> list[str]:
    return list(_ADAPTERS)
