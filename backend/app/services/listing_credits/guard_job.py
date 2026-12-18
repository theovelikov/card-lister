"""Ending listings before they renew, when a cycle is heading over budget.

The one lever that actually saves a credit is **darkness**: a listing that is off
eBay across a renewal boundary costs nothing that month. Ending it and relisting
later doesn't avoid the credit, it moves it — which is only worth doing when the
receiving cycle has room.

Two design points that are easy to get wrong:

**Decide on the projection, end just before the renewal.** Every active listing
renews exactly once a cycle, so a cycle's fate is set on day one — the active count
*is* the month's renewal bill, and the guard picks which listings go dark from the
whole cycle at once. But it ends each one only in the last few hours before its own
renewal: the month since its last renewal is already paid for, so ending it a
week early throws away a week of visibility and saves nothing extra.

**Select by renewal date, not by age.** A GTC listing renews on its start
day-of-month, so a 171-day-old listing has renewed five times and its next renewal
is no sooner than a 20-day-old one's — measured correlation between age and
days-to-renewal is only -0.25.

**Among listings renewing in the same window, shed the deadest stock first.** The
order is: no sales before any sale, no watchers before any watcher, fewest views
before most, and only then youngest first. Sales and watchers are the two signals
that a buyer is actually circling a listing, so every listing with neither is
exhausted before one with either is touched — and there are far more of them than
any plausible deficit needs (12,471 of 13,002 active listings carry no sale and no
watcher; 10,407 of those have never been viewed). Age is the last tiebreaker
because it is the weakest: listings under 15 days old have generated no sales at
all, while the 90-day+ cohort earns an order of magnitude more per listing.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta

from app.db import credits_db
from app.services import dev_mode
from app.services.listing_credits.accounting import renewals_in_cycle
from app.services.listing_credits.cycle import format_ebay_ts, local_date, parse_ebay_ts
from app.services.listing_credits.settings import (
    GUARD_LAST_RUN_KEY,
    CreditSettings,
    load_last_run,
    load_settings,
    save_last_run,
)
from app.services.listing_credits.status import credit_status, reconcile_renewals, sync_renewal_schedule
from app.services.notifications import send_alert

OVERAGE_ALERT_COOLDOWN_HOURS = 24 * 31

logger = logging.getLogger(__name__)

_MIN_RUN_INTERVAL_HOURS = 3.0
#: Refuse to end anything on a snapshot older than this. Ending a listing that
#: already renewed spends the credit *and* loses the listing — the worst outcome
#: this job can produce — so it fails closed rather than guessing.
_MAX_SNAPSHOT_AGE_HOURS = 6.0
#: When the cycle is over budget the guard refreshes the snapshot itself once it is
#: older than this, instead of waiting for some other job's sync. Relying on the
#: daily metrics sync left it skipping every tick for a day while renewals billed.
_REFRESH_SNAPSHOT_AFTER_HOURS = 2.0
#: RelistFixedPriceItem only works within 90 days of the end date.
RELIST_WINDOW_DAYS = 90


def _shed_rank(row: dict, age_days: float) -> tuple[int, int, int, float]:
    """Sort key for "end this one first" — lower is shed sooner.

    Sales and watchers come first and are *ordinal*, not a filter: every listing
    with neither is ranked ahead of every listing with either, so the guard has to
    run out of genuine dead stock before it touches something a buyer is circling.
    Views then rank the dead stock itself (never viewed → shed first), and age only
    splits listings that are otherwise identical.

    A missing ``views``/``watchers`` means the metrics table has nothing for that
    listing, which is the same evidence as a zero — see :func:`attach_engagement`,
    which fails the whole enrichment closed rather than half-populating it.
    """
    has_sales = 1 if (row.get("quantity_sold") or 0) > 0 else 0
    return (has_sales, row.get("watchers") or 0, row.get("views") or 0, age_days)


def attach_engagement(candidates: list[dict]) -> list[dict]:
    """Stamp ``views``/``watchers`` onto renewal rows and correct ``quantity_sold``.

    Mutates and returns ``candidates``. Views are the listing's lifetime total and
    watchers its peak, both over the retained metrics window — not the latest day,
    which is zero for almost every listing on almost every day and would rank them
    all identically.

    ``quantity_sold`` arrives on the renewal row from the eBay cache, which only
    moves on a full sync; imported order lines for the same item id are written on
    order import and are hours fresher. The two are max'd rather than replaced, so a sale eBay knows
    about but we never tracked locally still counts.

    Both reads are advisory in the sense that a failure must not stop the guard, but
    each fails *closed* for its own signal: an unstamped row keeps whatever it
    already had, so a half-populated ranking is never built.
    """
    from app.db import metrics_db
    from app.db.inventory_db import sold_counts_by_listing

    try:
        latest = metrics_db.get_latest_per_item()
    except Exception as e:
        logger.warning("Credit guard could not load listing metrics — shedding by age only: %s", e)
        latest = {}

    try:
        sold = sold_counts_by_listing()
    except Exception as e:
        logger.warning("Credit guard could not load order-line sold counts — falling back to the eBay cache: %s", e)
        sold = {}

    for row in candidates:
        item_id = row.get("item_id") or ""
        m = latest.get(item_id) or {}
        row["views"] = m.get("win_views") or 0
        row["watchers"] = m.get("win_watchers") or 0
        row["quantity_sold"] = max(row.get("quantity_sold") or 0, sold.get(item_id, 0))
    return candidates


def _engagement_summary(targets: list[dict]) -> dict:
    """How much live interest the plan is about to end. Should be all zeroes."""
    return {
        "untouched": sum(1 for t in targets if not t["views"] and not t["watchers"] and not t["quantity_sold"]),
        "viewed": sum(1 for t in targets if t["views"] and not t["watchers"] and not t["quantity_sold"]),
        "watched": sum(1 for t in targets if t["watchers"] and not t["quantity_sold"]),
        "sold": sum(1 for t in targets if t["quantity_sold"]),
    }


def plan_ends(
    *,
    status: dict,
    candidates: list[dict],
    settings: CreditSettings,
    now: datetime,
    protected_ids: set[str] | None = None,
    fee_line_date: str | None = None,
    ends_left_in_cycle: int | None = None,
) -> dict:
    """Choose which listings to end. Pure — no I/O, so it is directly testable.

    ``candidates`` are ``listing_renewal`` rows for listings still due to renew
    this cycle, each optionally carrying the ``views``/``watchers`` stamped on
    by :func:`attach_engagement` (absent means "no traffic on record", which ranks
    as zero). ``fee_line_date`` is the Pacific date the free allotment runs
    out (``status["fee_line_date"]``); a listing renewing before it is left alone,
    because its credit was never going to be billed. ``ends_left_in_cycle`` is
    ``max_ends_per_cycle`` less what the guard has already ended this cycle, and
    ``None`` means uncapped. Returns the plan plus a
    ``shortfall`` when the safety valves couldn't close the gap, which callers must
    surface rather than swallow.
    """
    cycle_start = datetime.fromisoformat(status["cycle_start"])
    cycle_end = datetime.fromisoformat(status["cycle_end"])
    target = settings.cap - settings.reserve
    deficit = status["projected_total"] - target

    skipped = {"protected": 0, "no_renewal_left": 0, "over_valve": 0, "before_fee_line": 0}
    if deficit <= 0:
        return {
            "deficit": 0,
            "selected": [],
            "targets": [],
            "waiting": 0,
            "next_end_at": None,
            "credits_saved": 0,
            "projected_after": status["projected_total"],
            "shortfall": 0,
            "skipped": skipped,
            "target_engagement": _engagement_summary([]),
            "fee_line_date": fee_line_date,
        }

    protected = protected_ids or set()
    # Shedding opens `guard_fee_line_lead_days` before the free allotment runs out,
    # so one missed run doesn't land straight on a fee.
    shed_from = (
        (date.fromisoformat(fee_line_date) - timedelta(days=settings.guard_fee_line_lead_days)).isoformat()
        if fee_line_date
        else None
    )
    eligible: list[tuple[int, float, dict]] = []
    for row in candidates:
        item_id = row.get("item_id")
        if not item_id or item_id in protected:
            skipped["protected"] += 1
            continue

        anchor = parse_ebay_ts(row.get("end_time"))
        start = parse_ebay_ts(row.get("start_time"))
        if anchor is not None and shed_from is not None and local_date(anchor) < shed_from:
            # This renewal lands inside the free allotment. Ending it forfeits the
            # listing for the rest of the cycle and saves a credit eBay was never
            # going to charge for — the overage has to come out of the renewals
            # that fall *after* the fee line, and there are more of those than the
            # deficit needs.
            skipped["before_fee_line"] += 1
            continue

        saves = renewals_in_cycle(anchor, max(cycle_start, now), cycle_end, start_time=start)
        if saves < 1:
            # Ending this saves nothing: its remaining renewals fall outside the
            # cycle, so we'd lose the listing for free.
            skipped["no_renewal_left"] += 1
            continue

        age_days = (now - start).total_seconds() / 86400 if start else 0.0
        eligible.append((saves, _shed_rank(row, age_days), row, anchor))

    # Most credits saved first, then deadest stock first. Under monthly renewal
    # every eligible listing saves exactly 1, so the shed rank is what actually
    # orders the list; the first key stays because it is what excludes a listing
    # whose renewal has already fired.
    eligible.sort(key=lambda t: (-t[0], t[1]))

    # Both valves bound the same list, so take the tighter one up front rather
    # than letting one full run silently swallow the cycle's remaining budget.
    run_limit = settings.max_ends_per_run
    if ends_left_in_cycle is not None:
        run_limit = min(run_limit, max(0, ends_left_in_cycle))

    # Choose across the whole cycle, so the deadest stock goes dark whenever it
    # renews, then end only the chosen listings whose renewal is about to fire.
    # The rest wait for a later tick: ending one now would forfeit the days its
    # last renewal already paid for.
    end_by = now + timedelta(hours=settings.guard_end_lead_hours)
    selected: list[dict] = []
    targets: list[dict] = []
    later: list[datetime] = []
    chosen = 0
    saved = 0
    for saves, (_sold, watchers, views, age_days), row, anchor in eligible:
        if chosen >= deficit:
            break
        target = {
            "item_id": row["item_id"],
            "title": row.get("title"),
            "price": row.get("price"),
            "start_time": row.get("start_time"),
            "end_time": row.get("end_time"),
            "age_days": round(age_days, 1),
            "renewals_saved": saves,
            "views": views,
            "watchers": watchers,
            "quantity_sold": row.get("quantity_sold") or 0,
        }
        if anchor is not None and anchor > end_by:
            selected.append(target)
            later.append(anchor)
            chosen += saves
            continue
        if len(targets) >= run_limit:
            skipped["over_valve"] += 1
            continue
        selected.append(target)
        targets.append(target)
        chosen += saves
        saved += saves

    next_end_at = None
    if later:
        next_end_at = (min(later) - timedelta(hours=settings.guard_end_lead_hours)).isoformat()
    return {
        "deficit": deficit,
        "selected": selected,
        "targets": targets,
        "waiting": len(later),
        "next_end_at": next_end_at,
        "credits_saved": saved,
        "projected_after": status["projected_total"] - saved,
        "shortfall": max(0, deficit - chosen),
        "skipped": skipped,
        "target_engagement": _engagement_summary(selected),
        "fee_line_date": fee_line_date,
        "shed_from": shed_from,
        "ends_left_in_cycle": ends_left_in_cycle,
    }


async def run_credit_guard(*, dry_run: bool = False, settings: CreditSettings | None = None) -> dict:
    """Plan and (unless ``dry_run``) execute a round of pre-renewal ends."""
    cfg = settings or await asyncio.to_thread(load_settings)
    now = datetime.now(UTC)

    await asyncio.to_thread(sync_renewal_schedule)
    status = await asyncio.to_thread(credit_status, None, settings=cfg)

    age = status.get("snapshot_age_hours")
    over_budget = status["projected_total"] > cfg.cap - cfg.reserve
    if over_budget and (age is None or age > _REFRESH_SNAPSHOT_AFTER_HOURS):
        status = await _refresh_snapshot(cfg) or status
        age = status.get("snapshot_age_hours")

    if age is None or age > _MAX_SNAPSHOT_AGE_HOURS:
        logger.warning("Credit guard skipped: inventory snapshot is %s hours old", age)
        if over_budget:
            await send_alert(
                "credit-guard-stale",
                f"Credit guard is NOT ending listings: eBay snapshot is {age}h old and the refresh "
                f"failed. {status['cycle']} is projected {status['projected_total']} / {cfg.cap} credits.",
            )
        return {
            "dry_run": dry_run,
            "status": "skipped",
            "reason": f"inventory snapshot too old ({age}h) — refusing to end listings on stale data",
            "snapshot_age_hours": age,
        }

    # Every renewal left in the cycle, so the plan can choose the deadest stock
    # across the whole month; plan_ends then ends only the chosen listings whose
    # renewal is inside guard_end_lead_hours.
    cycle_end = datetime.fromisoformat(status["cycle_end"])
    candidates = await asyncio.to_thread(
        credits_db.renewals_between, format_ebay_ts(now), format_ebay_ts(cycle_end), limit=20000
    )
    # Sales and traffic decide the shedding order, so they have to be on the rows
    # before the plan is built rather than checked per-listing at end time.
    await asyncio.to_thread(attach_engagement, candidates)
    already_held = {r["item_id"] for r in await asyncio.to_thread(credits_db.pending_relists, limit=100_000)}
    ends_this_cycle = await asyncio.to_thread(credits_db.guard_ends_since, status["cycle_start"])

    plan = plan_ends(
        status=status,
        candidates=candidates,
        settings=cfg,
        now=now,
        protected_ids=already_held,
        fee_line_date=status.get("fee_line_date"),
        ends_left_in_cycle=cfg.max_ends_per_cycle - ends_this_cycle,
    )
    plan["dry_run"] = dry_run
    plan["cycle"] = status["cycle"]
    plan["candidates_in_horizon"] = len(candidates)
    plan["selected"] = len(plan["selected"])
    if plan["waiting"]:
        logger.info(
            "Credit guard for %s: %d listing(s) chosen to go dark, each ended within %sh of its renewal (next at %s)",
            status["cycle"],
            plan["waiting"],
            cfg.guard_end_lead_hours,
            plan["next_end_at"],
        )

    # A deficit with nothing left to renew is not a failure: the cycle's remaining
    # renewals have all been ended already or are protected.
    if plan["shortfall"] and plan["skipped"]["before_fee_line"] and not plan["targets"]:
        # The cycle is over budget but still inside its free allotment. Ending
        # anything now would cost weeks of visibility to save a credit that was
        # never going to be billed, so the whole deficit waits for the fee line.
        plan["deferred"] = plan["shortfall"]
        plan["shortfall"] = 0
        plan["reason"] = (
            f"{plan['deferred']} credits over, but free credits last until "
            f"{status['fee_line_date']} — shedding starts {plan['shed_from']}"
        )
        logger.info("Credit guard for %s: %s", status["cycle"], plan["reason"])
    elif plan["shortfall"] and not candidates:
        plan["deferred"] = plan["shortfall"]
        plan["shortfall"] = 0
        plan["reason"] = f"{plan['deferred']} credits over, but nothing left renews this cycle"
        logger.info("Credit guard for %s: %s", status["cycle"], plan["reason"])
    elif plan["shortfall"]:
        logger.warning(
            "Credit guard for %s could not close the gap: %d credits still projected over "
            "(%d candidates in horizon, valves: %s)",
            status["cycle"],
            plan["shortfall"],
            len(candidates),
            plan["skipped"],
        )
        # Only page when a valve held the guard back. A shortfall with every
        # eligible listing already targeted is just a cycle past saving (the rest
        # have sales), and would otherwise page every tick until month end.
        if not dry_run and plan["skipped"]["over_valve"]:
            await send_alert(
                "credit-guard-shortfall",
                f"Credit guard can't close the gap: {plan['shortfall']} credits still projected over "
                f"for {status['cycle']} after this run (skipped: {plan['skipped']}).",
            )

    if dry_run or not plan["targets"]:
        plan["sample"] = plan["targets"][:50]
        plan["targets"] = len(plan["targets"]) if dry_run else plan["targets"]
        return plan

    from app.services.store_closing import close_now

    closing = await asyncio.to_thread(close_now, now)
    if closing:
        if closing == "moved":
            await send_alert(
                "store-closing-early",
                f"Free listings run out {status['fee_line_date']}, so the eBay store is closing now: "
                "ending every listing instead of paying renewals.",
                level="info",
            )
        plan["sample"] = plan["targets"][:50]
        plan["targets"] = len(plan["targets"])
        return {**plan, "status": "store_closing", "ended": 0}

    # A relist migrates rows to a new item_id, so a sale that hasn't been imported
    # yet would arrive against the old one. Same reasoning as refresh_listings:
    # stale sold state here is worse than not acting.
    from app.services.order_sync import fetch_orders_and_sync

    try:
        await fetch_orders_and_sync(force=True)
    except Exception as e:
        logger.warning("Credit guard aborted: order sync failed: %s", e)
        await send_alert("credit-guard-aborted", f"Credit guard aborted before ending listings: order sync failed: {e}")
        return {**plan, "status": "aborted", "reason": f"order sync failed: {e}", "ended": 0}

    ended, errors = await _end_targets(plan["targets"], cycle=status["cycle"])
    if errors:
        await send_alert(
            "credit-guard-end-errors",
            f"Credit guard failed to end {errors} of {len(plan['targets'])} listings — they will renew and bill.",
        )
    plan["ended"] = ended
    plan["errors"] = errors
    plan["sample"] = plan["targets"][:50]
    plan["targets"] = len(plan["targets"])
    return plan


async def _refresh_snapshot(cfg: CreditSettings) -> dict | None:
    """Full eBay sync, then a fresh status. ``None`` when the sync failed.

    The sync is single-flight, so if another job is already mid-sync this waits for
    that one rather than starting a second.
    """
    from app.services.ebay_inventory_cache import fetch_and_cache_inventory

    try:
        await fetch_and_cache_inventory()
    except Exception as e:
        logger.warning("Credit guard could not refresh the eBay snapshot: %s", e)
        return None
    await asyncio.to_thread(sync_renewal_schedule)
    return await asyncio.to_thread(credit_status, None, settings=cfg)


async def alert_on_overage() -> None:
    """Alert each time the cycle's recorded usage grows past the free allotment."""
    cfg = await asyncio.to_thread(load_settings)
    status = await asyncio.to_thread(credit_status, None, settings=cfg)
    over = status["used"] - cfg.cap
    if over > 0:
        await send_alert(
            f"credit-overage-{status['cycle']}-{status['used']}",
            f"Paying insertion fees: {status['used']} / {cfg.cap} listing credits used in {status['cycle']} "
            f"({over} over, {status['projected_renewals_remaining']} more renewals projected). "
            f"Guard enabled: {cfg.guard_enabled}.",
            cooldown_hours=OVERAGE_ALERT_COOLDOWN_HOURS,
        )


async def _end_targets(targets: list[dict], *, cycle: str) -> tuple[int, int]:
    """End each target and queue it for relisting. Returns ``(ended, errors)``.

    Ends with ``mark_ended=False`` so the local inventory rows stay bound to the
    now-dead item_id — that is what lets the relist path migrate them in one step
    instead of hunting for orphans later.
    """
    from app.db.inventory_db import get_locations_for_item
    from app.services.ebay_trading_listings import end_listing

    sem = asyncio.Semaphore(4)
    now = datetime.now(UTC)
    deadline = format_ebay_ts(now + timedelta(days=RELIST_WINDOW_DAYS))

    async def _end_one(target: dict) -> dict | None:
        async with sem:
            try:
                result = await end_listing(target["item_id"], mark_ended=False)
            except Exception as e:
                logger.warning("Credit guard could not end %s: %s", target["item_id"], e)
                return None
            if result.get("status") != "ended":
                logger.warning("Credit guard could not end %s: %s", target["item_id"], result.get("error"))
                return None
            try:
                rows = await asyncio.to_thread(get_locations_for_item, target["item_id"])
                row_ids = [r["id"] for r in rows if r.get("status") == "available"]
            except Exception:
                row_ids = []
            return {
                "item_id": target["item_id"],
                "ended_at": now.isoformat(),
                "ended_by": "credit_guard",
                "reason": f"pre-renewal end to stay under the {cycle} listing-credit cap",
                "start_time": target.get("start_time"),
                "end_time": target.get("end_time"),
                "title": target.get("title"),
                "price": target.get("price"),
                "row_ids": row_ids,
                "relist_deadline": deadline,
            }

    outcomes = await asyncio.gather(*[_end_one(t) for t in targets])
    queued = [o for o in outcomes if o]
    if queued:
        await asyncio.to_thread(credits_db.add_pending_relists, queued)
        await asyncio.to_thread(credits_db.drop_renewals, [q["item_id"] for q in queued])
        from app.db import metrics_db

        await asyncio.to_thread(metrics_db.record_actions, [q["item_id"] for q in queued], "credit_end")
    return len(queued), len(targets) - len(queued)


async def maybe_run_credit_guard() -> dict | None:
    """Run the guard if it's enabled and hasn't run in the last few hours."""
    if not dev_mode.is_enabled():
        return None
    cfg = await asyncio.to_thread(load_settings)
    if not cfg.guard_enabled:
        return None

    last = await asyncio.to_thread(load_last_run, GUARD_LAST_RUN_KEY)
    if last and last.get("ran_at"):
        ran_at = parse_ebay_ts(last["ran_at"]) or datetime.fromisoformat(last["ran_at"])
        if datetime.now(UTC) - ran_at < timedelta(hours=_MIN_RUN_INTERVAL_HOURS):
            return None

    summary = await run_credit_guard(settings=cfg)
    summary["ran_at"] = datetime.now(UTC).isoformat()
    await asyncio.to_thread(save_last_run, GUARD_LAST_RUN_KEY, summary)
    return summary


async def credit_guard_loop(check_interval_hours: float = 3.0) -> None:
    """Ticker for the guard. Faster than the other jobs — renewals fire hourly."""
    from app.services.listing_credits.relist_job import maybe_run_credit_relist

    await asyncio.sleep(210)  # boot settle, staggered against the other tickers
    while True:
        try:
            # Renewal accounting must run even when the end/relist automations
            # are disabled. eBay has no usage API, so this is what keeps the
            # local monthly ledger current without a manual UI resync.
            await asyncio.to_thread(sync_renewal_schedule)
            await asyncio.to_thread(reconcile_renewals)
        except Exception:
            logger.exception("Listing-credit accounting sync failed")
        try:
            result = await maybe_run_credit_guard()
            if result and result.get("ended"):
                logger.info("Credit guard ended %d listing(s) ahead of renewal", result["ended"])
        except Exception as e:
            logger.exception("Credit guard tick failed")
            await send_alert("credit-guard-crash", f"Credit guard tick crashed: {e!r}")
        try:
            await alert_on_overage()
        except Exception:
            logger.exception("Listing-credit overage check failed")
        try:
            # Same ticker: the queue can only drain when the guard's projection
            # says there is room, so the two are always looking at one snapshot.
            restored = await maybe_run_credit_relist()
            if restored and restored.get("relisted"):
                logger.info("Credit relist restored %d listing(s)", restored["relisted"])
        except Exception:
            logger.exception("Credit relist tick failed")
        await asyncio.sleep(check_interval_hours * 3600)
