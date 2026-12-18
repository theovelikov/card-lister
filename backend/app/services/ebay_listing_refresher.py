"""Listing Refresher: identify stale eBay listings and refresh them via end + relist."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from datetime import UTC, datetime, timedelta

from app.db.inventory_db import get_locations_for_item, reassign_listing_rows
from app.db.listing_channel import INVENTORY, clear_channel, set_channel
from app.services.ebay_inventory_cache import inject_published_items, load_cache
from app.services.ebay_trading_api import (
    _is_already_ended_error,
    end_listing,
    relist_inventory_listing,
    relist_item,
)
from app.services.ebay_trading_cache_sync import _remove_cache_item
from app.services.ebay_trading_read import get_item
from app.services.order_sync import fetch_orders_and_sync

logger = logging.getLogger(__name__)


def get_stale_listings(
    threshold_days: int = 90,
    skip_with_sales: bool = False,
    skip_views_over: int | None = None,
    skip_watchers_over: int | None = None,
) -> tuple[list[dict], int]:
    """Return ``(stale_listings, skipped_by_traffic)`` for listings older than
    *threshold_days*.

    Deduplicates by item_id (multi-variation listings share one).
    Items without ``start_time`` (pre-cache-enhancement) are skipped.
    ``skip_views_over`` / ``skip_watchers_over`` exclude listings whose latest
    metrics snapshot shows more views/watchers than the threshold — refreshing
    (end + relist) one of those would throw away traffic it's actively getting.
    ``skipped_by_traffic`` counts how many otherwise-stale listings those two
    gates removed, so the UI can say "skipped" instead of "nothing stale".
    """
    cached = load_cache()
    if not cached:
        return [], 0

    from app.db import metrics_db
    from app.db.inventory_db import available_counts_by_listing
    from app.services.card_matching import _build_inventory_lookup
    from app.services.listing_health import resolve_display_condition

    inv_lookup = _build_inventory_lookup()
    # Latest traffic snapshot per listing (empty if metrics never synced).
    try:
        latest_metrics = metrics_db.get_latest_per_item()
    except Exception as e:  # metrics are additive — never block the scan
        logger.warning("Could not load listing metrics for stale scan: %s", e)
        latest_metrics = {}
    # Authoritative sold signal: the local DB tracks status per copy and is
    # updated on order import, while the eBay cache only reflects the last sync
    # (so a freshly-sold item still shows quantity_sold=0 until re-fetched).
    available_counts = available_counts_by_listing()
    now = datetime.now(UTC)
    seen_ids: set[str] = set()
    stale: list[dict] = []
    skipped_by_traffic = 0

    for item in cached.get("items", []):
        item_id = item.get("item_id", "")
        if not item_id or item_id in seen_ids:
            continue
        seen_ids.add(item_id)

        start_time = item.get("start_time", "")
        if not start_time:
            continue

        try:
            started = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
        except (ValueError, TypeError):
            continue

        age_days = (now - started).days
        if age_days < threshold_days:
            continue

        # Skip sold-out listings: nothing left to relist. ``quantity`` is the
        # remaining available qty (total minus quantity_sold) per the cache.
        if (item.get("quantity") or 0) <= 0:
            continue

        # Skip listings the local DB knows are fully sold/shipped/ended, even if
        # a stale cache still reports stock. Listings with no tracked rows fall
        # through (count is absent) and rely on the cache quantity above.
        if item_id in available_counts and available_counts[item_id] == 0:
            continue

        if skip_with_sales and (item.get("quantity_sold") or 0) > 0:
            continue

        m = latest_metrics.get(item_id) or {}
        views = m.get("views")
        watchers = m.get("watchers")
        over_views = skip_views_over is not None and (views or 0) > skip_views_over
        over_watchers = skip_watchers_over is not None and (watchers or 0) > skip_watchers_over
        if over_views or over_watchers:
            skipped_by_traffic += 1
            continue

        stale.append(
            {
                **item,
                "age_days": age_days,
                "condition": resolve_display_condition(item, inv_lookup),
                "views": views,
                "watchers": watchers,
            }
        )

    stale.sort(key=lambda x: x["age_days"], reverse=True)
    return stale, skipped_by_traffic


def _available_count(rows: list[dict]) -> int:
    return sum(1 for row in rows if row.get("status") == "available")


async def _unsold_quantity(item_id: str) -> int | None:
    rows = get_locations_for_item(item_id)
    live = await get_item(item_id)
    remaining = live.get("quantity_available")
    if not rows:
        return remaining
    local = _available_count(rows)
    if remaining is None:
        return local
    return min(max(0, remaining), local)


async def refresh_single_listing(item_id: str, cached_item: dict | None = None) -> dict:
    """End a listing and immediately relist it, minting a new item_id.

    Inventory-API-managed listings are relisted via a non-destructive Inventory
    API republish (withdraw offer + re-publish → new listingId); Trading-managed
    listings go through the classic end + relist. Relisting an inventory-managed
    listing through the Trading path used to orphan it (end deletes the item,
    then RelistFixedPriceItem is rejected), so we dispatch on channel *before*
    ending anything. Both branches converge on the shared migration tail below.

    Returns ``{item_id, status, new_item_id?, error?, phase?, ended_but_not_relisted?}``.
    """
    rows = get_locations_for_item(item_id)
    if rows and not _available_count(rows):
        return {
            "item_id": item_id,
            "status": "skipped",
            "sold_out": True,
            "error": "every copy on this listing has sold — not relisted",
        }

    # Try the inventory republish first — it self-detects (probes for an offer)
    # and returns ``not_inventory`` when the SKU has no offer, i.e. Trading path.
    inv = await relist_inventory_listing(item_id, cached_item)
    inventory_relisted = False

    if inv.get("already_refreshed"):
        # The SKU's offer backs a different live listing: this entry is a ghost
        # of an already-refreshed listing (e.g. resurrected by a full-sync
        # snapshot that raced the refresher). Relisting it would end or
        # duplicate the live replacement — drop the dead entry instead.
        _remove_cache_item(item_id)
        return {
            "item_id": item_id,
            "status": "skipped",
            "already_refreshed": True,
            "error": "already relisted under a new item id — stale cache entry removed",
        }

    if inv.get("not_inventory"):
        # A blocked relist must not strand a currently-live Trading listing.
        # Preflight before EndItem, then tell relist_item not to repeat the gate.
        from app.services.listing_credits.recorder import spend_gate

        unsold_before_end = await _unsold_quantity(item_id)
        if unsold_before_end is None:
            return {
                "item_id": item_id,
                "status": "error",
                "error": "couldn't read how many copies are left on eBay — not refreshed",
                "phase": "end",
            }
        await spend_gate(1, purpose="refresher")
        end_result = await end_listing(item_id, mark_ended=False)
        if end_result.get("status") != "ended":
            err = end_result.get("error", "End failed")
            if _is_already_ended_error(err):
                # eBay already ended this listing (ghost of a completed refresh
                # or a sale). Relisting would mint a duplicate of the live twin;
                # remove the dead cache entry so it stops surfacing as stale.
                _remove_cache_item(item_id)
                return {
                    "item_id": item_id,
                    "status": "skipped",
                    "already_ended": True,
                    "error": "listing already ended on eBay — stale cache entry removed",
                }
            return {
                "item_id": item_id,
                "status": "error",
                "error": err,
                "phase": "end",
            }

        unsold_after_end = await _unsold_quantity(item_id)
        quantity = unsold_before_end if unsold_after_end is None else unsold_after_end
        if quantity == 0:
            logger.warning("Refresh %s: every copy sold before the end — not relisted", item_id)
            _remove_cache_item(item_id)
            return {
                "item_id": item_id,
                "status": "skipped",
                "sold_out": True,
                "error": "sold out while refreshing — ended, not relisted",
            }

        # The listing is now ended on eBay. If the relist fails the local rows are
        # stranded on a dead listing (an orphan), so retry once before giving up.
        relist_result = await relist_item(
            item_id, credit_source="refresher", credit_preflighted=True, quantity=quantity
        )
        if relist_result.get("status") != "relisted":
            relist_result = await relist_item(
                item_id, credit_source="refresher", credit_preflighted=True, quantity=quantity
            )
        if relist_result.get("status") != "relisted":
            logger.warning("Refresh %s ended on eBay but relist failed: %s", item_id, relist_result.get("error"))
            return {
                "item_id": item_id,
                "status": "error",
                "error": relist_result.get("error", "Relist failed"),
                "phase": "relist",
                "ended_but_not_relisted": True,
            }
        new_item_id = relist_result["new_item_id"]
    else:
        if inv.get("status") != "relisted":
            logger.warning("Inventory relist %s failed: %s", item_id, inv.get("error"))
            return {
                "item_id": item_id,
                "status": "error",
                "error": inv.get("error", "Relist failed"),
                "phase": "relist",
                "ended_but_not_relisted": inv.get("ended_but_not_relisted", False),
            }
        new_item_id = inv["new_item_id"]
        inventory_relisted = True

    # Migrate local rows to the new item_id. Use the conflict-tolerant variant
    # so a storage UNIQUE collision can't roll the migration back and silently
    # orphan the rows (the eBay relist already happened and can't be undone).
    rows_migrated = reassign_listing_rows(item_id, new_item_id, status="available")
    leftover = _available_count(get_locations_for_item(item_id))

    # The old listing was ended and replaced by new_item_id; drop its now-dead
    # cache entry so it doesn't linger as a duplicate until the next full sync.
    _remove_cache_item(item_id)

    if inventory_relisted:
        # We definitively republished via the Inventory API, so record the new
        # id as inventory-managed — the next cycle skips its (no-op) soft reindex
        # and the health UI badges it correctly, without waiting to re-learn.
        set_channel(new_item_id, INVENTORY)
        clear_channel(item_id)

    if cached_item:
        new_entry = {**cached_item}
        new_entry["item_id"] = new_item_id
        new_entry["start_time"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        inject_published_items([new_entry])
    else:
        # The old listing wasn't in the cache (the seller-list fetch drops live
        # listings), so there's no entry to copy. Build one from the live listing
        # instead — leaving it out strands the rows we just migrated as orphans
        # and keeps the new listing out of the quantity reconcile until some
        # later full sync happens to return it.
        with contextlib.suppress(Exception):
            from app.db.inventory_db import identity_by_listing
            from app.services.ebay_inventory_cache.fetch import _build_rescued_entry
            from app.services.ebay_trading_read import get_item

            live = await get_item(new_item_id)
            if live.get("listing_status") == "Active":
                identity = await asyncio.to_thread(identity_by_listing)
                entry = _build_rescued_entry(new_item_id, live, identity.get(new_item_id, {}))
                entry["start_time"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                inject_published_items([entry])

    logger.info("Refreshed listing %s → %s (%d rows migrated)", item_id, new_item_id, rows_migrated)
    result = {
        "item_id": item_id,
        "new_item_id": new_item_id,
        "status": "refreshed",
        "rows_migrated": rows_migrated,
    }
    if leftover:
        # Rows still pointing at the dead listing couldn't migrate (storage
        # collision). Surface it — these are orphaned and need recovery.
        logger.warning("Refresh %s → %s left %d row(s) on the ended listing", item_id, new_item_id, leftover)
        result["unmigrated_rows"] = leftover
    return result


def boundary_first(item_ids: list[str], cache_map: dict[str, dict], now=None) -> list[str]:
    """Order a relist batch so the free relists happen first.

    At its renewal boundary a listing's credit is being spent within the day
    whether we act or not, so relisting there costs nothing extra and buys a fresh
    30 days plus the Best Match boost. Relisting mid-cycle spends a credit *and*
    forfeits the days already paid for — so when the budget only covers part of a
    batch, the boundary-aligned listings are the ones worth spending it on.
    """
    from datetime import UTC as _UTC
    from datetime import datetime as _datetime

    from app.services.listing_credits.accounting import renewal_aligned

    now = now or _datetime.now(_UTC)
    return sorted(item_ids, key=lambda iid: not renewal_aligned(cache_map.get(iid) or {}, now))


async def _apply_credit_budget(item_ids: list[str], cache_map: dict[str, dict]) -> tuple[list[str], list[dict]]:
    """Cut a relist batch down to the refresher's listing-credit sub-budget.

    A relist costs one credit — the same as the renewal it pre-empts — and the
    refresher spent ~1,750 of them in a single month, so it gets a pool sized
    separately from the general budget rather than competing with new listings.

    Only the *budget* is enforced here, because this function governs manual
    relists too and an explicit user action shouldn't be refused for being
    off-boundary. The stricter boundary-only rule belongs to the unattended job
    (see :func:`run_auto_refresh`). Within the budget, boundary-aligned listings
    are spent on first.

    Fails **open**: a ledger read problem must never block a relist the user asked
    for. The hard cap in the publish primitives is the real backstop.

    Returns ``(kept_ids, skipped_results)``.
    """
    from app.services.listing_credits.recorder import enforcing, refresher_headroom
    from app.services.listing_credits.settings import load_settings

    if not item_ids:
        return item_ids, []

    try:
        cfg = await asyncio.to_thread(load_settings)
        if not enforcing(cfg):
            return item_ids, []
        headroom = await refresher_headroom()
    except Exception as e:
        logger.warning("Could not read listing-credit budget (%s) — relisting unbudgeted", e)
        return item_ids, []

    ranked = boundary_first(item_ids, cache_map)
    kept, over_budget = ranked[:headroom], ranked[headroom:]

    skipped = [
        {"item_id": iid, "status": "skipped", "error": "refresher listing-credit budget exhausted for this month"}
        for iid in over_budget
    ]
    if skipped:
        logger.info("Refresher credit budget: relisting %d of %d", len(kept), len(item_ids))
    return kept, skipped


async def refresh_listings(item_ids: list[str]) -> dict:
    """Refresh multiple listings with bounded concurrency.

    Enforces the dead-stock relist guard (:func:`relist_eligible`) before
    touching eBay, so a listing with sales or live traffic is reported
    ``skipped`` (with a reason) and never relisted — relisting resets its
    item_id and wipes that history. This is the authoritative gate for every
    relist path (manual Refresher + Needs-Attention), regardless of the caller.
    """
    from app.db import metrics_db
    from app.db.inventory_db import available_counts_by_listing

    # Import fresh orders before touching any listing: a relist migrates rows to
    # a NEW item_id, so a sale that hasn't been imported yet would arrive
    # referencing the old id and fall into the fragile SKU-fallback attribution
    # path. Fresh sold state also feeds the dead-stock guard below. Stale data
    # here is worse than not relisting, so a failed sync aborts the batch.
    #
    # ``force=True`` is load-bearing: without it a sub-5-minute-old orders cache
    # short-circuits the fetch AND the sync, so the "fresh orders" this comment
    # promises never get imported and the dead-stock guard reads pre-sale state.
    try:
        await fetch_orders_and_sync(force=True)
    except Exception as e:
        logger.warning("Refresh aborted for %d listing(s): order sync failed: %s", len(item_ids), e)
        return {
            "total": len(item_ids),
            "refreshed": 0,
            "skipped": 0,
            "errors": len(item_ids),
            "ended_not_relisted": 0,
            "migration_warnings": 0,
            "results": [
                {"item_id": iid, "status": "error", "error": f"order sync failed — relist aborted: {e}"}
                for iid in item_ids
            ],
        }

    cached = load_cache()
    cache_map: dict[str, dict] = {}
    if cached:
        for it in cached.get("items", []):
            iid = it.get("item_id", "")
            if iid and iid not in cache_map:
                cache_map[iid] = it

    skip_views_over, skip_watchers_over = await asyncio.to_thread(relist_guard_gates)
    # Authoritative local sold state (just refreshed by the order sync above).
    available_counts = await asyncio.to_thread(available_counts_by_listing)
    try:
        latest_metrics = await asyncio.to_thread(metrics_db.get_latest_per_item)
    except Exception as e:  # metrics are additive — never block a relist on them
        logger.warning("Could not load metrics for relist guard: %s", e)
        latest_metrics = {}

    # A relist spends a listing credit, exactly like the auto-renewal it replaces.
    # The refresher gets a capped pool of its own rather than competing with new
    # listings for the general budget, and prefers listings at their renewal
    # boundary — there the credit is being spent either way, so the relist is free.
    item_ids, credit_skipped = await _apply_credit_budget(item_ids, cache_map)

    sem = asyncio.Semaphore(2)

    async def _refresh_one(item_id: str) -> dict:
        async with sem:
            # Local DB says every tracked copy is sold/shipped — nothing to
            # relist, even if the (older) eBay cache still shows stock.
            if available_counts.get(item_id) == 0:
                return {"item_id": item_id, "status": "skipped", "error": "all tracked copies sold — nothing to relist"}
            citem = cache_map.get(item_id) or {}
            m = latest_metrics.get(item_id) or {}
            ok, reason = relist_eligible(
                quantity_sold=citem.get("quantity_sold"),
                views=m.get("views"),
                watchers=m.get("watchers"),
                skip_views_over=skip_views_over,
                skip_watchers_over=skip_watchers_over,
            )
            if not ok:
                return {"item_id": item_id, "status": "skipped", "error": reason}
            return await refresh_single_listing(item_id, cache_map.get(item_id))

    results = list(await asyncio.gather(*[_refresh_one(iid) for iid in item_ids]))
    results.extend(credit_skipped)

    refreshed = sum(1 for r in results if r["status"] == "refreshed")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    errors = sum(1 for r in results if r["status"] not in ("refreshed", "skipped"))
    ended_not_relisted = sum(1 for r in results if r.get("ended_but_not_relisted"))
    migration_warnings = sum(1 for r in results if r.get("unmigrated_rows"))

    # Relist migrates to a NEW item_id; log those for the same cooldown +
    # attribution semantics the soft reindex gets (so a just-relisted listing
    # doesn't immediately reappear in Needs Attention). Single place this is
    # done now — the auto job relies on refresh_listings for it.
    new_ids = [r["new_item_id"] for r in results if r.get("status") == "refreshed" and r.get("new_item_id")]
    if new_ids:
        await asyncio.to_thread(metrics_db.record_actions, new_ids, "refresh")

    return {
        "total": len(item_ids),
        "refreshed": refreshed,
        "skipped": skipped,
        "errors": errors,
        "ended_not_relisted": ended_not_relisted,
        "migration_warnings": migration_warnings,
        "results": results,
    }


def relist_guard_gates() -> tuple[int | None, int | None]:
    """``(skip_views_over, skip_watchers_over)`` from the saved refresher settings.

    Same source the auto job reads, so the relist guard is identical whether it
    fires from a manual action or the scheduled run."""
    from app.db.settings_db import get_setting

    views, watchers = _DEFAULT_SKIP_VIEWS_OVER, _DEFAULT_SKIP_WATCHERS_OVER
    raw = get_setting("refresher_settings")
    if raw:
        try:
            s = json.loads(raw)
            views = s.get("skip_views_over", views)
            watchers = s.get("skip_watchers_over", watchers)
        except (ValueError, TypeError):
            pass
    return views, watchers


# ---------------------------------------------------------------------------
# Automatic tiered re-indexing
# ---------------------------------------------------------------------------
#
# Stale listings sink in Best Match, so they stop getting views and sales. The
# auto-refresher restores their ranking on a tiered strategy:
#   * soft tier -> ``reindex_listings`` toggles DispatchTimeMax (a ReviseItem
#     that nudges eBay to re-crawl). Keeps the ItemID, watchers, and sales
#     history, so it's safe for the broad stale population.
#   * hard tier -> ``refresh_listings`` ends + relists for a brand-new ItemID
#     and the strongest "newly listed" boost. It discards watchers/sales
#     signals, so it's reserved for very old dead stock (no sales, low traffic).

_LAST_RUN_KEY = "refresher_last_run"
_MIN_RUN_INTERVAL_HOURS = 24

# Default relist guard gates (overridden by the saved refresher settings).
_DEFAULT_SKIP_VIEWS_OVER = 50
_DEFAULT_SKIP_WATCHERS_OVER = 3


def relist_eligible(
    *,
    quantity_sold: int | None,
    views: int | None,
    watchers: int | None,
    skip_views_over: int | None,
    skip_watchers_over: int | None,
) -> tuple[bool, str | None]:
    """Whether a listing is safe to hard-relist (end + relist → new item_id).

    A relist resets the listing's identity, wiping its sales history and the Best
    Match boost that sales/traffic earn — so we only relist genuine dead stock:
    no sales, and traffic at or below the gates (a ``None`` gate is disabled).
    Returns ``(eligible, reason)`` with a short user-facing reason when blocked.

    Single source of truth shared by the manual Refresher, the Needs-Attention
    relist, and the auto job's hard tier, so the rule is identical everywhere.
    """
    if (quantity_sold or 0) > 0:
        return False, "has sales — relisting would reset its history"
    if skip_views_over is not None and (views or 0) > skip_views_over:
        return False, f"still getting views (>{skip_views_over})"
    if skip_watchers_over is not None and (watchers or 0) > skip_watchers_over:
        return False, f"has watchers (>{skip_watchers_over})"
    return True, None


def classify_stale(
    candidates: list[dict],
    *,
    reindex_threshold_days: int,
    refresh_threshold_days: int,
    skip_views_over: int | None,
    skip_watchers_over: int | None,
    on_cooldown: set[str] | None = None,
) -> dict:
    """Split stale ``candidates`` into soft-reindex and hard-relist tiers.

    ``candidates`` are rows from :func:`get_stale_listings` (each carries
    ``item_id``, ``age_days``, ``views``, ``watchers``, ``quantity_sold``).
    A listing goes to the *hard* tier only when it is very old AND has no sales
    AND is below the views/watchers gates — otherwise it gets a *soft* reindex.
    ``on_cooldown`` ids (recently acted on) are dropped so we don't re-touch the
    same listings run after run — the cooldown is the only thing pacing repeats
    now that there's no per-run cap. The result is sorted oldest-first.

    Pure — no eBay/DB calls — so it unit-tests cleanly. Returns
    ``{"soft": [ids], "hard": [ids], "skipped_cooldown": int}``.
    """
    on_cooldown = on_cooldown or set()
    eligible: list[tuple[str, str, int]] = []  # (item_id, tier, age_days)
    skipped_cooldown = 0

    for it in candidates:
        item_id = it.get("item_id", "")
        if not item_id:
            continue
        if item_id in on_cooldown:
            skipped_cooldown += 1
            continue

        age = it.get("age_days", 0)
        # Hard tier = very old AND safe to relist (dead stock: no sales/traffic),
        # using the same guard the manual relist enforces.
        can_relist, _ = relist_eligible(
            quantity_sold=it.get("quantity_sold"),
            views=it.get("views"),
            watchers=it.get("watchers"),
            skip_views_over=skip_views_over,
            skip_watchers_over=skip_watchers_over,
        )
        if age >= refresh_threshold_days and can_relist:
            eligible.append((item_id, "hard", age))
        elif age >= reindex_threshold_days:
            eligible.append((item_id, "soft", age))

    # Oldest first — process the most-stale listings before fresher ones.
    eligible.sort(key=lambda e: e[2], reverse=True)

    return {
        "soft": [e[0] for e in eligible if e[1] == "soft"],
        "hard": [e[0] for e in eligible if e[1] == "hard"],
        "skipped_cooldown": skipped_cooldown,
    }


async def _boundary_only_hard_tier(hard: list[str], candidates: list[dict]) -> tuple[list[str], int]:
    """Restrict the auto job's relist tier to listings at their renewal boundary.

    Returns ``(kept, skipped_count)``. Disabled by the ``only_relist_at_boundary``
    setting, and fails **open** so a settings/ledger problem can't quietly stop the
    auto job from doing anything.
    """
    if not hard:
        return hard, 0
    try:
        from app.services import dev_mode
        from app.services.listing_credits.settings import load_settings

        cfg = await asyncio.to_thread(load_settings)
        if not cfg.only_relist_at_boundary or not dev_mode.is_enabled():
            return hard, 0

        from datetime import UTC as _UTC
        from datetime import datetime as _datetime

        from app.services.listing_credits.accounting import renewal_aligned

        now = _datetime.now(_UTC)
        by_id = {c.get("item_id"): c for c in candidates}
        kept = [iid for iid in hard if renewal_aligned(by_id.get(iid) or {}, now)]
        return kept, len(hard) - len(kept)
    except Exception as e:
        logger.warning("Could not apply the boundary-only relist rule (%s) — relisting all eligible", e)
        return hard, 0


async def run_auto_refresh(settings: dict, *, dry_run: bool = False) -> dict:
    """Do daily what "Refresh All" does: relist every stale, dead-stock-eligible
    listing, using the same stale set the Refresher page shows.

    Every stale listing safe to relist (the ``relist_eligible`` dead-stock guard:
    no sales, traffic at/below the gates) is relisted; the rest — still getting
    traffic — get a gentle, history-preserving soft reindex instead. Listings on
    cooldown rest before being touched again. ``dry_run`` returns the plan/counts
    without touching eBay. Sync DB/cache reads run in threads.
    """
    from app.db import metrics_db
    from app.services.listing_health import reindex_listings

    # The single "stale" threshold the Refresher page uses — one concept, so the
    # auto job relists exactly what a manual "Refresh All" would.
    stale_days = int(settings.get("threshold_days", 90))
    cooldown_days = int(settings.get("cooldown_days", 14))
    skip_with_sales = bool(settings.get("skip_with_sales", False))
    skip_views_over = settings.get("skip_views_over", 50)
    skip_watchers_over = settings.get("skip_watchers_over", 3)

    # Pull the full stale set with traffic gates OFF, so the relist guard (not a
    # pre-filter) decides eligibility and traffic'd listings can still get a soft
    # reindex rather than being dropped.
    candidates, _ = await asyncio.to_thread(get_stale_listings, stale_days, skip_with_sales, None, None)
    on_cooldown = await asyncio.to_thread(metrics_db.actioned_within, cooldown_days)

    # Relist fires at the stale floor for every eligible listing (both thresholds
    # set to stale_days), so classify_stale routes all dead stock → relist and
    # the traffic'd remainder → soft reindex.
    plan = classify_stale(
        candidates,
        reindex_threshold_days=stale_days,
        refresh_threshold_days=stale_days,
        skip_views_over=skip_views_over,
        skip_watchers_over=skip_watchers_over,
        on_cooldown=on_cooldown,
    )

    # Unattended relists are held to the stricter rule: only relist a listing at
    # its renewal boundary, where the credit is being spent anyway. Off-boundary
    # the job would be buying a Best Match reset with a credit it didn't need to
    # spend — at ~1,750 relists a month that is a sixth of the allotment. A manual
    # relist is still free to ignore this; an unattended one shouldn't be.
    hard, off_boundary = await _boundary_only_hard_tier(plan["hard"], candidates)

    if dry_run:
        return {
            "dry_run": True,
            "candidates": len(candidates),
            "soft": len(plan["soft"]),
            "hard": len(hard),
            "skipped_off_boundary": off_boundary,
            "skipped_cooldown": plan["skipped_cooldown"],
        }

    soft_result = await reindex_listings(plan["soft"]) if plan["soft"] else {"reindexed": 0, "errors": 0}
    hard_result = await refresh_listings(hard) if hard else {"refreshed": 0, "errors": 0}

    # Cooldown/attribution for both tiers is recorded by the called services:
    # ``reindex_listings`` logs the soft tier, ``refresh_listings`` logs the new
    # item_ids of the hard tier — so nothing to record here.

    return {
        "dry_run": False,
        "candidates": len(candidates),
        "soft_reindexed": soft_result.get("reindexed", 0),
        "soft_errors": soft_result.get("errors", 0),
        "hard_refreshed": hard_result.get("refreshed", 0),
        "hard_errors": hard_result.get("errors", 0),
        "skipped_off_boundary": off_boundary,
        "skipped_cooldown": plan["skipped_cooldown"],
    }


async def maybe_run_auto_refresh() -> dict | None:
    """Run the auto-refresher if enabled and it hasn't run in the last 24h.

    Returns the stored run summary, or ``None`` when skipped. The summary is
    persisted under ``refresher_last_run`` so the UI can show last-run status.
    """
    from app.db.settings_db import get_setting, save_setting

    raw = await asyncio.to_thread(get_setting, "refresher_settings")
    if not raw:
        return None
    try:
        settings = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not settings.get("auto_refresh_enabled"):
        return None

    last_raw = await asyncio.to_thread(get_setting, _LAST_RUN_KEY)
    if last_raw:
        try:
            ran_at = datetime.fromisoformat(json.loads(last_raw)["ran_at"])
            if (datetime.now(UTC) - ran_at) < timedelta(hours=_MIN_RUN_INTERVAL_HOURS):
                return None
        except (ValueError, TypeError, KeyError):
            pass

    logger.info("Auto-refresh: starting scheduled run")
    result = await run_auto_refresh(settings)
    summary = {
        "ran_at": datetime.now(UTC).isoformat(),
        "candidates": result.get("candidates", 0),
        "soft_reindexed": result.get("soft_reindexed", 0),
        "hard_refreshed": result.get("hard_refreshed", 0),
        "soft_errors": result.get("soft_errors", 0),
        "hard_errors": result.get("hard_errors", 0),
        "skipped_cooldown": result.get("skipped_cooldown", 0),
    }
    await asyncio.to_thread(save_setting, _LAST_RUN_KEY, json.dumps(summary))
    logger.info("Auto-refresh: %s", summary)
    return summary


async def auto_refresh_loop(check_interval_hours: float = 6.0) -> None:
    """Gated ticker that runs the auto-refresher when enabled.

    Mirrors :func:`portfolio_analytics.daily_rebuild_loop`. The default-off
    ``auto_refresh_enabled`` flag gates all real work, so this is a no-op until
    the user opts in. No scheduler lib — just a ticker on the app event loop.
    """
    await asyncio.sleep(120)  # boot settle before first check
    while True:
        try:
            await maybe_run_auto_refresh()
        except Exception:
            logger.exception("Auto-refresh tick failed")
        await asyncio.sleep(check_interval_hours * 3600)
