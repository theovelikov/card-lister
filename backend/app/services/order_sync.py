"""
Order sync service: automatically reconciles local inventory with eBay orders.

- AWAITING_SHIPMENT / SHIPPED orders → mark matching cards as sold
- CANCELLED orders → revert cards back to available
- Idempotent: safe to call repeatedly on the same order data.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from app.db.inventory_db import (
    DuplicateSlotError,
    add_location,
    backfill_image_urls,
    count_live_locations,
    get_available_location,
    get_available_location_by_storage,
    get_inventory_db,
    get_locations_by_order,
    get_unclaimed_ended_location,
    location_exists,
    mark_available,
    mark_shipped_status,
    mark_sold,
    set_listing_status,
    slot_holds_live_card,
    upsert_listing,
    upsert_order,
    upsert_order_line_items,
)
from app.services.condition_resolution import is_managed_sku
from app.services.ebay_inventory_cache import load_cache
from app.services.title_parsing import extract_language, normalize_language, parse_condition_finish

logger = logging.getLogger(__name__)


@dataclass
class SyncResult:
    auto_sold: int = 0
    reverted: int = 0
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)
    # eBay listing ids whose local available count dropped this sync (a copy
    # was marked sold). Used to push eBay quantity down to match, so eBay never
    # keeps advertising a copy that already sold.
    sold_item_ids: set[str] = field(default_factory=set)
    # storage_locations (physical cards) that sold this sync. The cross-channel
    # oversell guard fans these out: a card sold here must come down on every
    # OTHER marketplace still listing the same storage_location.
    sold_storage_locations: set[str] = field(default_factory=set)


def sync_orders(orders: list[dict], platform: str = "ebay") -> SyncResult:
    """Sync a marketplace's orders with local inventory.

    For each order:
    - Persist order + line items locally
    - AWAITING_SHIPMENT / SHIPPED: auto-mark inventory as sold
    - CANCELLED: revert sold cards back to available

    ``platform`` is the marketplace the orders came from; it tags the unified
    listing-registry status updates so the oversell guard knows which channel
    sold the card. Defaults to 'ebay' (the only API order source today).
    """
    result = SyncResult()

    for order in orders:
        order_id = order.get("order_id", "")
        status = order.get("status", "")
        if not order_id:
            continue

        # Persist order locally
        _is_new, old_status = upsert_order(order)
        upsert_order_line_items(order_id, order.get("line_items", []))

        if status in ("AWAITING_SHIPMENT", "SHIPPED"):
            _sync_sold(order, result, platform)
            # For shipped orders, also transition inventory sold → shipped
            if status == "SHIPPED":
                for loc in get_locations_by_order(order_id):
                    if loc["status"] == "sold":
                        mark_shipped_status(loc["id"])
        elif status == "CANCELLED":
            _sync_cancelled(order, old_status, result, platform)
        else:
            result.skipped += 1

    if result.auto_sold or result.reverted:
        logger.info(
            "Order sync: %d auto-sold, %d reverted, %d skipped",
            result.auto_sold,
            result.reverted,
            result.skipped,
        )

    # Stamp market-price-at-sale on the freshly persisted line items while the
    # sold listings are still in the price-audit cache. Best-effort analytics
    # context — must never block the sync itself.
    try:
        from app.services.market_snapshot import snapshot_market_for_new_sales

        stamped = snapshot_market_for_new_sales()
        if stamped:
            logger.info("Market snapshot: stamped %d sold line items", stamped)
    except Exception as e:
        logger.warning("Market snapshot after order sync failed: %s", e)

    return result


async def fetch_orders_and_sync(
    days: int = 30,
    force: bool = False,
    *,
    reconcile_ebay: bool = True,
) -> tuple[list[dict], SyncResult, bool]:
    """Fetch recent eBay orders and sync them into local inventory.

    Returns ``(orders, sync_result, from_cache)``. When orders come from a fresh
    cache (``from_cache=True``) no sync runs and an empty ``SyncResult`` is
    returned. The sync — which marks just-sold copies ``available`` -> ``sold`` —
    is awaited, so on return local inventory reflects every sale in the fetched
    orders. Callers that mutate eBay quantities (e.g. repair-orphans) must call
    this first so they never bump a just-sold copy back up.

    The post-sale write-back (:func:`reconcile_sold_quantities`) runs here, for
    every caller. A sale is only reported in ``sold_item_ids`` by the sync that
    first records it, so when the integrity audit / repair / refresher force-synced
    orders before the Orders tab did — which is the normal case — the write-back
    never ran: eBay kept advertising the sold copy and the cached quantity stayed
    one too high, surfacing as a phantom "eBay over local" mismatch on every
    subsequent repair run. ``reconcile_ebay=False`` is for the Orders tab, which
    schedules the same write-back in the background to keep the tab responsive.
    """
    from app.services.ebay_orders import fetch_recent_orders

    orders, from_cache = await fetch_recent_orders(days, force=force)
    sync_result = SyncResult()
    if not from_cache:
        sync_result = await asyncio.to_thread(sync_orders, orders)
        if reconcile_ebay and sync_result.sold_item_ids:
            try:
                revised = await reconcile_sold_quantities(sync_result.sold_item_ids)
                if revised:
                    logger.info("Reconciled %d eBay listing quantities post-sale", revised)
            except Exception:
                logger.exception("Post-sale eBay reconcile failed")
    return orders, sync_result, from_cache


def _ensure_inventory_entry(item_id: str, sku: str, title: str = "") -> bool:
    """Create an inventory entry from cache if not already tracked. Returns True if created.

    Falls back to order line-item metadata (title, sku) when the eBay
    listing has already ended and is no longer in the active cache.
    """
    if not item_id or not sku:
        return False

    storage = sku if not is_managed_sku(sku) else ""
    if not storage:
        return False

    if location_exists(item_id, storage):
        return False

    # The SKU is only the label of whichever copy the listing was first built
    # from: it stays put when a slot is relabelled, and it points at another box
    # entirely once the listing absorbs copies from other scans. So a listing we
    # already track has its stock accounted for, and minting a second row from
    # its SKU would invent a copy that does not exist.
    if count_live_locations(item_id):
        return False

    if slot_holds_live_card(storage):
        return False

    # Pull card metadata from eBay cache
    cached = load_cache()
    cache_item = None
    if cached:
        for it in cached.get("items", []):
            if it.get("item_id") == item_id:
                cache_item = it
                break

    if cache_item:
        aspects = cache_item.get("aspects", {})
        entry_title = cache_item.get("title", "")
        card_name = aspects.get("Card Name", "")
        set_name = aspects.get("Set", "")
        card_number = aspects.get("Card Number", "")
        image_url = cache_item.get("image_url", "")
    elif title:
        # Item not in active cache (already sold/ended) — fall back to
        # order line-item data so we can still track the sold card.
        entry_title = title
        card_name = ""
        set_name = ""
        card_number = ""
        image_url = ""
    else:
        return False

    # Parse condition/finish from title
    condition, finish = parse_condition_finish(entry_title)

    try:
        add_location(
            ebay_item_id=item_id,
            storage_location=storage,
            title=entry_title,
            card_name=card_name,
            set_name=set_name,
            card_number=card_number,
            condition=condition,
            finish=finish,
            image_url=image_url,
            language=normalize_language(extract_language(entry_title)),
        )
    except DuplicateSlotError:
        # Slot already tracked under another listing — the card is accounted
        # for; don't create a conflicting duplicate.
        return False
    return True


def _heal_image_url(item_id: str) -> None:
    """Copy a listing's cached picture onto its blank inventory rows."""
    if not item_id:
        return
    cached = load_cache()
    for it in (cached or {}).get("items", []):
        if it.get("item_id") == item_id:
            url = it.get("image_url", "")
            if url:
                backfill_image_urls({item_id: url})
            return


def _sync_sold(order: dict, result: SyncResult, platform: str = "ebay") -> None:
    """Mark inventory cards as sold for a paid/shipped order."""
    order_id = order["order_id"]

    # Cards already marked sold for this order
    already_sold = get_locations_by_order(order_id)
    sold_by_item: dict[str, int] = {}
    listing_by_slot: dict[str, str] = {}
    for loc in already_sold:
        item_id = loc.get("ebay_item_id", "")
        sold_by_item[item_id] = sold_by_item.get(item_id, 0) + 1
        listing_by_slot[loc.get("storage_location", "")] = item_id

    for li in order.get("line_items", []):
        item_id = li.get("item_id", "")
        if not item_id:
            continue

        sku = li.get("sku", "").strip()
        qty_needed = li.get("quantity", 1)
        qty_already = sold_by_item.get(item_id, 0)
        relisted_as = listing_by_slot.get(sku, item_id) if sku else item_id
        if relisted_as != item_id:
            qty_already += sold_by_item.get(relisted_as, 0)
        remaining = qty_needed - qty_already

        if remaining <= 0:
            result.skipped += 1
            continue

        # Ensure the item is tracked in local inventory
        li_title = li.get("title", "")
        _ensure_inventory_entry(item_id, sku, title=li_title)

        for _ in range(remaining):
            loc = get_available_location(item_id)
            # Fallback: item_id may have changed after combine — try by SKU
            if not loc and sku:
                loc = get_available_location_by_storage(sku)
            # Last resort: the listing's rows were marked 'ended' before this
            # order was imported. Selling out is exactly what ends a listing, so
            # the publish path's ended-listing sweep routinely eats the copies
            # the buyer just paid for — leaving the order with no locations and
            # the pull sheet falling back to the listing's (stale) SKU. An ended
            # row no order has claimed is still a physical card owed to someone.
            if not loc:
                loc = get_unclaimed_ended_location(item_id)
                if loc:
                    logger.warning(
                        "Order %s claimed ended row %d (%s) for item %s — no available copy left",
                        order_id,
                        loc["id"],
                        loc.get("storage_location", ""),
                        item_id,
                    )
            if loc:
                mark_sold(loc["id"], order_id)
                result.auto_sold += 1
                # A sold-out listing gets ended by eBay and then drops out of the
                # cache, taking its picture with it. This is the last moment the
                # picture is still reachable, so a blank row is filled here rather
                # than left to a later backfill that would find nothing.
                if not (loc.get("image_url") or ""):
                    _heal_image_url(loc.get("ebay_item_id") or item_id)
                # Track the listing this row belongs to (may differ from the
                # line-item id after a combine) so eBay can be revised down.
                listing_id = loc.get("ebay_item_id") or item_id
                result.sold_item_ids.add(listing_id)
                # Record the physical card + reflect the sale in the unified
                # registry so the cross-channel oversell guard can take it down
                # everywhere else it's still listed.
                storage = loc.get("storage_location") or ""
                if storage and storage != "Missing SKU":
                    result.sold_storage_locations.add(storage)
                    upsert_listing(storage, platform, platform_listing_id=listing_id, status="sold")
            else:
                result.warnings.append(f"No available card for item {item_id} (order {order_id})")
                break


def _sync_cancelled(order: dict, old_status: str | None, result: SyncResult, platform: str = "ebay") -> None:
    """Revert sold cards when an order is cancelled."""
    order_id = order["order_id"]
    locations = get_locations_by_order(order_id)

    if not locations:
        result.skipped += 1
        return

    for loc in locations:
        if loc["status"] in ("sold", "shipped"):
            mark_available(loc["id"])
            result.reverted += 1
            # The card is for sale again — reflect that in the unified registry
            # so it isn't left looking sold to the oversell guard / audit.
            storage = loc.get("storage_location") or ""
            if storage and storage != "Missing SKU":
                set_listing_status(storage, platform, "listed")
            logger.info(
                "Reverted location %d (%s) for cancelled order %s",
                loc["id"],
                loc["storage_location"],
                order_id,
            )


def _local_available_count(item_id: str) -> int:
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM inventory WHERE ebay_item_id = ? AND status = 'available'",
            (item_id,),
        ).fetchone()
    return row["cnt"] if row else 0


async def reconcile_sold_quantities(item_ids: set[str]) -> int:
    """Push eBay quantity down to local stock for listings that just sold a copy.

    eBay's native decrement on a sale doesn't always stick (listings revised via
    the Inventory API have their quantity overwritten and lose eBay's sold
    accounting), leaving eBay advertising a copy that's gone. After order sync
    records the sale locally, each affected listing is live-verified and revised
    down to the current local available count when eBay still over-advertises.

    The listing's *live* quantity is written back to the cache either way. Nothing
    else decrements the cache when a card sells, so without this every sale left
    the cached quantity one too high until the next full sync — a phantom "eBay
    over local" row in the repair preview that only disappeared once the user ran
    the repair (which live-verifies and rewrites the same value).

    Never pushes eBay up. Returns the number of listings revised.
    """
    if not item_ids:
        return 0

    from app.services.ebay_trading_cache_sync import _update_cache_item
    from app.services.ebay_trading_read import get_items_batch
    from app.services.ebay_trading_revise import revise_listing

    ids = sorted(item_ids)
    try:
        live = await get_items_batch(ids)
    except Exception as e:  # best-effort write-back; never break the order sync
        logger.warning("Post-sale live verify failed for %d listing(s): %s", len(ids), e)
        return 0

    revised = 0
    for iid in ids:
        lv = live.get(iid) or {}
        if lv.get("status") == "error" or "quantity_available" not in lv:
            # Couldn't read eBay — don't guess at its quantity in either
            # direction, and leave the cached value alone.
            continue
        live_avail = lv["quantity_available"]
        local = await asyncio.to_thread(_local_available_count, iid)
        if live_avail <= local:
            # eBay already decremented itself (or is under local, which this path
            # must never "fix" upward). Record what eBay really shows so the
            # audit compares against truth instead of a pre-sale snapshot.
            await asyncio.to_thread(_update_cache_item, iid, quantity=live_avail)
            continue
        try:
            result = await revise_listing(iid, quantity=local)
            if result.get("status") != "error":
                revised += 1
                logger.info("Revised eBay %s down to %d after sale", iid, local)
            else:
                await asyncio.to_thread(_update_cache_item, iid, quantity=live_avail)
        except RuntimeError as e:
            logger.warning("Post-sale revise failed for %s: %s", iid, e)
            continue
    return revised
