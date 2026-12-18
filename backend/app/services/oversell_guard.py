"""Cross-channel oversell guard.

The one catastrophic failure for single-copy raw singles listed on many
marketplaces is **overselling**: the same physical card selling twice because it
was still advertised elsewhere after the first sale. This module is the defense.

When a card sells on one channel, ``fan_out_takedowns`` looks up every OTHER
channel still listing that ``storage_location`` and takes it down there too —
live where the channel has a write API (eBay), or staged + removal-CSV where it
doesn't (TCGplayer). It is deliberately conservative: a brief under-listing gap
is safe; advertising a sold copy is not.

``oversell_audit_loop`` is the backstop: it periodically rebuilds the unified
registry from the per-platform tables and alarms on any card left "sold on one
channel, still listed on another" — a stuck takedown that needs attention.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable

from app.db import inventory_db, tcgplayer_db
from app.services.marketplace_adapter import TakedownResult, get_adapter

logger = logging.getLogger(__name__)


async def fan_out_takedowns(platform_sold: str, storage_locations: Iterable[str]) -> list[TakedownResult]:
    """A card sold on ``platform_sold`` — take it down on every other channel.

    For each storage_location: reflect the sale in the registry, then take the
    card down on every OTHER platform where it's still 'listed'. Returns the
    per-channel takedown results; non-automatic ones (file channels) are also
    persisted as Pending-Moves removal tasks so the user can finish them.
    """
    # Reconcile the registry from the authoritative per-platform tables first, so
    # the takedown decision is correct even for cards listed this session that
    # never got an incremental registry write (the projection is cheap to rebuild).
    from app.services.listing_registry import rebuild_listings_projection

    # Reading + reconciling the full projection is synchronous DB work — keep it
    # off the event loop.
    await asyncio.to_thread(rebuild_listings_projection)

    results: list[TakedownResult] = []
    seen: set[str] = set()
    for loc in storage_locations:
        if not loc or loc == "Missing SKU" or loc in seen:
            continue
        seen.add(loc)
        # Idempotent — order sync usually set this already; harmless to repeat.
        await asyncio.to_thread(inventory_db.set_listing_status, loc, platform_sold, "sold")

        listings = await asyncio.to_thread(
            inventory_db.active_listings_for_storage, loc, exclude_platform=platform_sold
        )
        for listing in listings:
            target = listing["platform"]
            adapter = get_adapter(target)
            if adapter is None:
                logger.error(
                    "OVERSELL RISK: %s sold on %s but no adapter for %s — cannot take it down",
                    loc,
                    platform_sold,
                    target,
                )
                continue
            try:
                res = await adapter.take_down(loc)
            except Exception as e:  # never let one channel's failure abort the rest
                logger.exception("Takedown crashed for %s on %s", loc, target)
                results.append(
                    TakedownResult(target, loc, ok=False, automatic=adapter.automatic_takedown, detail=str(e))
                )
                continue
            results.append(res)
            if not res.ok:
                logger.error(
                    "OVERSELL RISK: %s still live on %s after sale on %s: %s",
                    loc,
                    target,
                    platform_sold,
                    res.detail,
                )

    await asyncio.to_thread(_persist_pending_takedowns, results)
    return results


def _persist_pending_takedowns(results: list[TakedownResult]) -> None:
    """Record file-channel removals (e.g. TCGplayer) as Pending-Moves tasks.

    A non-automatic takedown already staged the card out of sellable counts, but
    the marketplace still shows it until the user uploads the removal CSV. An
    'oversell_removal' channel_move surfaces that CSV in the Pending Moves panel.
    """
    for res in results:
        if res.automatic or not res.ok or res.staged_row_id is None:
            continue
        summary: list[dict] = []
        tcg_row_ids: list[int] = []
        if res.platform == "tcgplayer":
            tcg_row_ids = [res.staged_row_id]
            row = tcgplayer_db.get_location_by_id(res.staged_row_id)
            if row:
                summary = [
                    {
                        "storage_location": row.get("storage_location"),
                        "card_name": row.get("card_name"),
                        "set_name": row.get("set_name"),
                        "card_number": row.get("card_number"),
                        "condition": row.get("condition"),
                        "finish": row.get("finish"),
                        "tcgplayer_sku_id": row.get("tcgplayer_sku_id"),
                    }
                ]
        inventory_db.insert_channel_move(
            direction="oversell_removal",
            status="awaiting_confirmation",
            storage_locations=[res.storage_location],
            tcg_row_ids=tcg_row_ids,
            removal_csv=res.removal_csv,
            card_summary=summary,
        )


async def run_oversell_audit() -> list[dict]:
    """Reconcile the registry from the per-platform tables and report conflicts.

    Returns the list of storage_locations sold on one channel but still listed on
    another (each a stuck cross-channel takedown). Logs every conflict loudly.
    """
    from app.services.listing_registry import rebuild_listings_projection

    await asyncio.to_thread(rebuild_listings_projection)
    conflicts = await asyncio.to_thread(inventory_db.find_oversell_conflicts)
    for c in conflicts:
        logger.error(
            "OVERSELL CONFLICT: %s sold on [%s] but still listed on [%s]",
            c.get("storage_location"),
            c.get("sold_on"),
            c.get("still_listed_on"),
        )
    return conflicts


async def oversell_audit_loop(check_interval_hours: float = 6.0) -> None:
    """Gated ticker: periodically reconcile the registry and alarm on conflicts."""
    await asyncio.sleep(240)  # let boot + first syncs settle
    while True:
        try:
            await run_oversell_audit()
        except Exception:
            logger.exception("Oversell audit tick failed")
        await asyncio.sleep(check_interval_hours * 3600)
