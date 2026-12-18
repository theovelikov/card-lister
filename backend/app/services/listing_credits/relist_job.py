"""Bringing back listings the guard ended, once a cycle has room for them.

Relisting is not free — it spends a credit exactly like the renewal it replaced —
so the queue drains against measured headroom rather than on a fixed schedule.
Two rules do most of the work:

* **Pace across the cycle.** Restoring the whole queue at once would spend a
  large slice of the allotment in a day, and — because a relist resets
  ``StartTime`` — would manufacture a permanent renewal spike the following
  month, which is precisely the cliff-shaped burn-down that causes the problem.

The other rule used to be "never relist on day 1 of a 31-day cycle", on the
belief that such a relist renews again on the 31st for two credits. Renewals are
monthly, so it never did; :func:`relist_cost_in_cycle` now returns 1 there and
the hold no longer fires.

Ordering defaults to highest measured revenue first: if the budget only covers
part of the queue, what stays dark should be the stock that wasn't selling.

Both pacing rules are advisory: ``ignore_budget`` front-loads the whole queue on
purpose and hands the overage to the guard, which sheds it at renewal boundaries
where no paid-for days are forfeited. That is the right trade when the catalogue
is structurally larger than the cap and the only real question is *which*
listings sit dark, not how many.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import UTC, datetime, timedelta

from app.db import credits_db
from app.services import dev_mode
from app.services.listing_credits.accounting import relist_cost_in_cycle
from app.services.listing_credits.cycle import format_ebay_ts, parse_ebay_ts
from app.services.listing_credits.settings import (
    RELIST_LAST_RUN_KEY,
    CreditSettings,
    load_last_run,
    load_settings,
    save_last_run,
)
from app.services.listing_credits.status import credit_status

logger = logging.getLogger(__name__)

#: Never restore more than this in one day, however much headroom exists — a
#: burst becomes a renewal spike one cycle later.
_MAX_PER_DAY = 150

#: Live counters for a front-load run. Restoring a whole queue takes far longer
#: than one HTTP request survives, so the router spawns it and the UI polls here.
#: One run at a time (it is a button, and a second would double-spend the queue),
#: so a single module-level dict is enough.
_progress: dict = {
    "active": False,
    "done": 0,
    "total": 0,
    "relisted": 0,
    "errors": 0,
    "deferred": 0,
    "finished_at": None,
    "reason": None,
}


def relist_progress() -> dict:
    """Snapshot of the in-flight (or last) front-load run."""
    return dict(_progress)


def plan_relists(
    *,
    status: dict,
    queue: list[dict],
    settings: CreditSettings,
    now: datetime,
    ignore_budget: bool = False,
    limit: int | None = None,
) -> dict:
    """Choose which queued listings to bring back. Pure — no I/O.

    Returns the plan plus the reason when nothing is planned, because "relisted 0
    of 1,904" is frequently the correct answer and needs to be legible rather than
    look like a failure.

    ``ignore_budget`` front-loads instead of pacing: it restores as much of the
    queue as asked and leaves the projection deliberately over the cap, on the bet
    that the guard claws the overage back at renewal boundaries — where ending a
    listing forfeits no days already paid for. The trade is real: a credit spent
    on day 1 buys a full month of visibility while the same credit paced out on
    day 25 buys five, and the price is a renewal spike one cycle later.

    The day-1 rule survives the override — but it is gated on the *cost*, and under
    monthly renewal a relist inside a cycle renews in the next one, so the cost is
    always 1 and the rule no longer fires. It stays as a backstop in case eBay ever
    prorates a renewal onto the cycle a relist happens in.
    """
    cycle_end = datetime.fromisoformat(status["cycle_end"])
    cycle_start = datetime.fromisoformat(status["cycle_start"])
    day_of_cycle = (now - cycle_start).days + 1
    cost_each = relist_cost_in_cycle(now, cycle_end)
    budget = status["cap"] - settings.reserve - status["projected_total"]
    affordable = max(0, budget) // cost_each
    days_left = max(1, (cycle_end - now).days)
    per_day = max(1, min(_MAX_PER_DAY, affordable // days_left or affordable))

    def _empty(reason: str) -> dict:
        return {
            "targets": [],
            "cost_each": cost_each,
            "budget": budget,
            "affordable": affordable,
            "per_day": per_day,
            "queue_size": len(queue),
            "ignore_budget": ignore_budget,
            "reason": reason,
        }

    # The first day only needs special handling when a relist would renew again
    # before this cycle ends — which monthly renewal never does. Gating on the
    # cost rather than the date is what makes that self-correcting: the hold went
    # away with the phantom second credit instead of stalling the queue for a day
    # at the start of every long month.
    if day_of_cycle < settings.relist_start_day and cost_each > 1:
        return _empty(
            f"holding until day {settings.relist_start_day} of the cycle — "
            f"a relist today would cost {cost_each} credits instead of 1"
        )

    reason = None
    if ignore_budget:
        take = min(limit if limit is not None else len(queue), len(queue))
        overshoot = (status["projected_total"] + take * cost_each) - (status["cap"] - settings.reserve)
        if overshoot > 0:
            reason = (
                f"front-loading {take} now, {overshoot} credits past the target — the guard has to shed "
                f"that many renewals before the cycle ends or they bill at $0.25 each"
            )
    else:
        if budget <= 0:
            return _empty(
                f"no headroom this cycle — {status['projected_renewals_total']} renewals "
                f"already projected against a cap of {status['cap']}"
            )
        take = min(affordable, per_day, settings.max_relists_per_run, len(queue))
        if limit is not None:
            take = min(take, limit)

    if settings.relist_order == "value":
        ranked = sorted(queue, key=lambda r: -(r.get("price") or 0.0))
    else:
        ranked = sorted(queue, key=lambda r: r.get("ended_at") or "")

    # Anything close to the 90-day RelistFixedPriceItem deadline jumps the queue:
    # past it the cheap one-step relist is gone for good.
    soon = format_ebay_ts(now + timedelta(days=14))
    ranked.sort(key=lambda r: (r.get("relist_deadline") or "9999") > soon)

    return {
        "targets": ranked[:take],
        "cost_each": cost_each,
        "budget": budget,
        "affordable": affordable,
        "per_day": per_day,
        "queue_size": len(queue),
        "ignore_budget": ignore_budget,
        "reason": reason,
    }


async def relist_and_migrate(row: dict) -> dict:
    """Relist one ended listing and move its inventory rows onto the new id.

    The same three steps ``POST /relist-repair`` performs: relist, repoint the
    rows, and inject the new listing into the cache so the rest of the app doesn't
    read it as an orphan until the next full sync hours later.
    """
    from app.db.inventory_db import count_available_for_listing, update_rows_item_id
    from app.services.ebay_trading_listings import relist_item

    ended_item_id = row["item_id"]
    row_ids = row.get("row_ids") or []
    result = await relist_item(ended_item_id, credit_source="credit_relist")
    if result.get("status") != "relisted":
        return {"ended_item_id": ended_item_id, "status": "error", "error": result.get("error", "relist failed")}

    new_item_id = result["new_item_id"]
    updated = await asyncio.to_thread(update_rows_item_id, row_ids, new_item_id) if row_ids else 0

    # RelistFixedPriceItem already confirmed success and returned the new id.
    # Seed the local cache from the queued row instead of spending a second API
    # call on GetItem for every relist.
    with contextlib.suppress(Exception):
        from app.services.ebay_inventory_cache import inject_published_items

        now_iso = format_ebay_ts(datetime.now(UTC))
        quantity = await asyncio.to_thread(count_available_for_listing, new_item_id)
        inject_published_items(
            [
                {
                    "item_id": new_item_id,
                    "title": row.get("title") or "",
                    "sku": "",
                    "quantity": quantity,
                    "quantity_sold": 0,
                    "price": row.get("price"),
                    "image_url": "",
                    "image_urls": [],
                    "listing_status": "Active",
                    "start_time": now_iso,
                    "end_time": format_ebay_ts(datetime.now(UTC) + timedelta(days=30)),
                    "aspects": {},
                }
            ]
        )

    return {
        "ended_item_id": ended_item_id,
        "new_item_id": new_item_id,
        "status": "relisted",
        "rows_updated": updated,
    }


async def run_credit_relist(
    *,
    dry_run: bool = False,
    settings: CreditSettings | None = None,
    ignore_budget: bool = False,
    limit: int | None = None,
) -> dict:
    """Plan and (unless ``dry_run``) execute a round of queue restoration.

    ``ignore_budget`` is the manual front-load: it spends past the projection and
    relies on the guard to shed the overage at renewal boundaries. The automatic
    job never passes it — an automatic front-load would re-relist whatever the
    guard just ended, and the two would churn credits against each other forever.
    """
    cfg = settings or await asyncio.to_thread(load_settings)
    now = datetime.now(UTC)
    if not dry_run:
        # Claim the progress slot before the first await, so a UI that starts
        # polling immediately never reads the previous run's finished state.
        _progress.update(active=True, done=0, total=0, relisted=0, errors=0, deferred=0, finished_at=None, reason=None)

    expired = await asyncio.to_thread(credits_db.expire_pending_relists, format_ebay_ts(now))
    if expired:
        logger.warning("%d pending relist(s) passed the 90-day RelistFixedPriceItem window", expired)
    settled = await asyncio.to_thread(credits_db.close_settled_relists)
    if any(settled.values()):
        logger.info("closed settled relist queue rows: %s", settled)

    status = await asyncio.to_thread(credit_status, None, settings=cfg)
    queue = await asyncio.to_thread(credits_db.pending_relists, status="pending", limit=100_000)

    plan = plan_relists(status=status, queue=queue, settings=cfg, now=now, ignore_budget=ignore_budget, limit=limit)
    plan["dry_run"] = dry_run
    plan["cycle"] = status["cycle"]
    plan["expired"] = expired

    if dry_run or not plan["targets"]:
        plan["sample"] = [
            {"item_id": t["item_id"], "title": t.get("title"), "price": t.get("price")} for t in plan["targets"][:50]
        ]
        plan["targets"] = len(plan["targets"])
        if not dry_run:
            _progress.update(active=False, finished_at=datetime.now(UTC).isoformat(), reason=plan["reason"])
        return plan

    sem = asyncio.Semaphore(3)
    quota_exhausted = asyncio.Event()
    _progress["total"] = len(plan["targets"])

    def _is_quota_error(result: dict) -> bool:
        error = str(result.get("error") or "").lower()
        return "call usage limit has been reached" in error or "daily call limit reached" in error

    async def _one(row: dict) -> dict:
        async with sem:
            if quota_exhausted.is_set():
                _progress["done"] += 1
                _progress["deferred"] += 1
                return {"ended_item_id": row["item_id"], "status": "deferred"}
            try:
                result = await relist_and_migrate(row)
            except Exception as e:
                result = {"ended_item_id": row["item_id"], "status": "error", "error": str(e)}
            if result.get("status") == "relisted":
                await asyncio.to_thread(credits_db.mark_relisted, row["item_id"], result["new_item_id"])
            elif _is_quota_error(result):
                # Running out of eBay's daily calls says nothing about this listing,
                # so it is deferred rather than failed. Counting it as an attempt
                # would bury a healthy row under retries it never actually got —
                # the value-ranked head of the queue absorbs every quota outage.
                quota_exhausted.set()
                result["status"] = "deferred"
            else:
                await asyncio.to_thread(credits_db.mark_relist_failed, row["item_id"], result.get("error", "unknown"))
            _progress["done"] += 1
            _progress["relisted"] += result.get("status") == "relisted"
            _progress["errors"] += result.get("status") == "error"
            _progress["deferred"] += result.get("status") == "deferred"
            return result

    try:
        results = list(await asyncio.gather(*[_one(t) for t in plan["targets"]]))
    finally:
        _progress.update(active=False, finished_at=datetime.now(UTC).isoformat())
    relisted = [r for r in results if r.get("status") == "relisted"]

    if relisted:
        from app.db import metrics_db

        await asyncio.to_thread(metrics_db.record_actions, [r["new_item_id"] for r in relisted], "refresh")

    plan["sample"] = results[:50]
    plan["targets"] = len(plan["targets"])
    plan["relisted"] = len(relisted)
    plan["errors"] = sum(r.get("status") == "error" for r in results)
    plan["deferred"] = sum(r.get("status") == "deferred" for r in results)
    if quota_exhausted.is_set():
        plan["reason"] = "eBay's API call limit is exhausted. The remaining queue was left untouched for retry."
    _progress["reason"] = plan["reason"]
    return plan


async def maybe_run_credit_relist() -> dict | None:
    """Run the relist job at most once per cycle, when enabled."""
    if not dev_mode.is_enabled():
        return None
    cfg = await asyncio.to_thread(load_settings)
    if not cfg.relist_enabled:
        return None

    status_cycle = None
    last = await asyncio.to_thread(load_last_run, RELIST_LAST_RUN_KEY)
    now = datetime.now(UTC)
    from app.services.listing_credits.cycle import cycle_of

    status_cycle = cycle_of(now, start_day=cfg.cycle_start_day)
    if last and last.get("cycle") == status_cycle and last.get("relisted", 0) >= cfg.max_relists_per_cycle:
        return None
    # Pace within the cycle: at most one run per day.
    if last and last.get("ran_at"):
        ran_at = parse_ebay_ts(last["ran_at"]) or datetime.fromisoformat(last["ran_at"])
        if now - ran_at < timedelta(hours=20):
            return None

    summary = await run_credit_relist(settings=cfg)
    summary["ran_at"] = now.isoformat()
    if last and last.get("cycle") == status_cycle:
        summary["relisted"] = last.get("relisted", 0) + summary.get("relisted", 0)
    await asyncio.to_thread(save_last_run, RELIST_LAST_RUN_KEY, summary)
    return summary
