"""Listing-credit budget endpoints.

eBay gives the store a fixed number of free listings per month and no way to ask
how many are left, so this exposes the locally reconstructed picture: what the
cycle has spent, what it is projected to spend, and the two jobs that keep the
projection under the cap.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.db import credits_db
from app.services.listing_credits import settings as credit_settings
from app.services.listing_credits.guard_job import run_credit_guard
from app.services.listing_credits.relist_job import relist_progress, run_credit_relist
from app.services.listing_credits.status import (
    credit_status,
    forecast_cycles,
    reconcile_renewals,
    sync_renewal_schedule,
)

router = APIRouter()

# Front-load runs are detached; keep the task referenced so the loop can't GC it.
_bg_tasks: set[asyncio.Task] = set()


class CreditSettingsUpdate(BaseModel):
    """Partial settings update — only the supplied keys are written."""

    model_config = {"extra": "ignore"}

    cap: int | None = Field(default=None, ge=1)
    reserve: int | None = Field(default=None, ge=0)
    hard_margin: int | None = Field(default=None, ge=0)
    overage_allowance: int | None = Field(default=None, ge=0)
    enforcement_enabled: bool | None = None
    cycle_start_day: int | None = Field(default=None, ge=1, le=28)

    refresher_credit_budget: int | None = Field(default=None, ge=0)
    only_relist_at_boundary: bool | None = None

    guard_enabled: bool | None = None
    max_ends_per_run: int | None = Field(default=None, ge=1)
    max_ends_per_cycle: int | None = Field(default=None, ge=1)

    relist_enabled: bool | None = None
    relist_start_day: int | None = Field(default=None, ge=1, le=28)
    relist_order: str | None = None
    max_relists_per_run: int | None = Field(default=None, ge=1)
    max_relists_per_cycle: int | None = Field(default=None, ge=1)


class ReconcileRequest(BaseModel):
    """What Seller Hub reports as used, which supersedes our derived count."""

    reported_used: int = Field(ge=0)
    cycle: str | None = None
    note: str | None = None


class QueueOrphanRelistsRequest(BaseModel):
    """Ended item ids confirmed by the inventory-repair preview."""

    item_ids: list[str] = Field(min_length=1, max_length=5000)


@router.get("/credits/status")
async def get_credit_status(cycle: str | None = None):
    """Budget picture for a cycle: used, projected, headroom and the burn-down."""
    return await asyncio.to_thread(credit_status, cycle)


@router.get("/credits/forecast")
async def get_credit_forecast(months: int = Query(3, ge=1, le=12)):
    """Renewal projection for upcoming cycles.

    The one number worth watching: a 31-day cycle can breach the cap on renewals
    alone, weeks before the counter shows anything.
    """
    return {"cycles": await asyncio.to_thread(forecast_cycles, months)}


@router.get("/credits/settings")
async def get_credit_settings():
    return {"settings": asdict(await asyncio.to_thread(credit_settings.load_settings))}


@router.put("/credits/settings")
async def put_credit_settings(body: CreditSettingsUpdate):
    values = body.model_dump(exclude_none=True)
    saved = await asyncio.to_thread(credit_settings.save_settings, values)
    return {"status": "saved", "settings": asdict(saved)}


@router.post("/credits/reconcile")
async def post_reconcile(body: ReconcileRequest):
    """Anchor the ledger to Seller Hub's own count.

    The anchor *replaces* the derived history rather than adding to it — events at
    or before the anchor's timestamp are already inside eBay's number — so
    repeated reconciles converge instead of compounding.
    """
    from datetime import UTC, datetime

    from app.services.listing_credits.cycle import cycle_of

    cfg = await asyncio.to_thread(credit_settings.load_settings)
    cycle = body.cycle or cycle_of(datetime.now(UTC), start_day=cfg.cycle_start_day)
    anchor = await asyncio.to_thread(credits_db.set_reconcile_anchor, cycle, body.reported_used, body.note)
    return {"status": "saved", "anchor": anchor, "status_after": await asyncio.to_thread(credit_status, cycle)}


@router.get("/credits/ledger")
async def get_credit_ledger(
    cycle: str,
    kind: str | None = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    """Raw credit events. Paginated — this table grows 10k+ rows a month."""
    rows = await asyncio.to_thread(credits_db.ledger_page, cycle, kind=kind, limit=limit, offset=offset)
    return {"rows": rows, "limit": limit, "offset": offset}


@router.post("/credits/sync")
async def post_credit_sync():
    """Rebuild the renewal schedule and record any renewals that have since fired."""
    tracked = await asyncio.to_thread(sync_renewal_schedule)
    recorded = await asyncio.to_thread(reconcile_renewals)
    return {"status": "ok", "listings_tracked": tracked, "renewals_recorded": recorded}


@router.post("/credits/guard/run-now")
async def post_guard_run_now(dry_run: bool = True):
    """Plan (and optionally perform) a round of pre-renewal ends."""
    try:
        return await run_credit_guard(dry_run=dry_run)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/credits/relist/run-now")
async def post_relist_run_now(
    dry_run: bool = True,
    ignore_budget: bool = False,
    limit: int | None = Query(None, ge=1),
):
    """Plan (and optionally perform) a round of queue restoration.

    ``ignore_budget`` front-loads past the projection instead of pacing into
    measured headroom. A front-load is one Trading API call per listing and can
    run for tens of minutes, far longer than a request survives, so it is spawned
    detached and the UI follows ``GET /credits/relist/progress``.
    """
    if ignore_budget and not dry_run:
        if relist_progress()["active"]:
            raise HTTPException(status_code=409, detail="A relist run is already in flight")
        task = asyncio.create_task(run_credit_relist(dry_run=False, ignore_budget=True, limit=limit))
        _bg_tasks.add(task)
        task.add_done_callback(_bg_tasks.discard)
        return {"status": "started", "detached": True}
    try:
        return await run_credit_relist(dry_run=dry_run, ignore_budget=ignore_budget, limit=limit)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/credits/relist/progress")
async def get_relist_progress():
    """Live counters for a detached front-load run."""
    return relist_progress()


@router.get("/credits/pending-relist")
async def get_pending_relists(status: str = "pending", limit: int = Query(500, ge=1, le=5000)):
    """The relist queue — listings ended to dodge a renewal, awaiting headroom."""
    rows = await asyncio.to_thread(credits_db.pending_relists, status=status, limit=limit)
    return {"rows": rows, "counts": await asyncio.to_thread(credits_db.pending_relist_counts)}


@router.post("/credits/pending-relist/import-orphans")
async def import_orphan_relists(body: QueueOrphanRelistsRequest):
    """Queue confirmed-ended orphan listings without ending local inventory.

    The server accepts only ids in its persisted repair audit. It derives row
    ids from the database instead of trusting the browser, and only queues
    listings with available local inventory.
    """
    from app.db.inventory_db import get_inventory_db
    from app.services.integrity_audit import load_repair_preview

    requested_ids = list(dict.fromkeys(item_id for item_id in body.item_ids if item_id))
    preview = await asyncio.to_thread(load_repair_preview)
    confirmed = {
        str(row.get("ebay_item_id")) for row in (preview or {}).get("unmatched", []) if row.get("ebay_item_id")
    }
    item_ids = [item_id for item_id in requested_ids if item_id in confirmed]

    def _local_candidates() -> list[dict]:
        candidates: list[dict] = []
        with get_inventory_db() as conn:
            for start in range(0, len(item_ids), 500):
                batch = item_ids[start : start + 500]
                placeholders = ",".join("?" * len(batch))
                rows = conn.execute(
                    "SELECT ebay_item_id, MAX(title) AS title, GROUP_CONCAT(id) AS row_ids "
                    "FROM inventory "
                    f"WHERE status = 'available' AND ebay_item_id IN ({placeholders}) "
                    "GROUP BY ebay_item_id",
                    batch,
                ).fetchall()
                candidates.extend(
                    {
                        "item_id": row["ebay_item_id"],
                        "title": row["title"] or "",
                        "row_ids": [int(value) for value in (row["row_ids"] or "").split(",") if value],
                    }
                    for row in rows
                )
        return candidates

    candidates = await asyncio.to_thread(_local_candidates)
    now = datetime.now(UTC).isoformat()
    queued = await asyncio.to_thread(
        credits_db.add_pending_relists,
        [
            {
                **candidate,
                "ended_at": now,
                "ended_by": "orphan_repair",
                "reason": "ended on eBay; queued from inventory repair",
                # The original eBay end time is not present in local inventory.
                # Leave the deadline unknown rather than inventing a fresh 90-day window.
                "relist_deadline": None,
            }
            for candidate in candidates
        ],
    )
    counts = await asyncio.to_thread(credits_db.pending_relist_counts)
    return {
        "status": "queued",
        "requested": len(requested_ids),
        "queued": queued,
        "already_queued": len(candidates) - queued,
        "skipped": len(requested_ids) - len(candidates),
        "counts": counts,
    }


@router.get("/credits/jobs-status")
async def get_jobs_status():
    """Last-run summaries for the guard and relist jobs."""
    guard = await asyncio.to_thread(credit_settings.load_last_run, credit_settings.GUARD_LAST_RUN_KEY)
    relist = await asyncio.to_thread(credit_settings.load_last_run, credit_settings.RELIST_LAST_RUN_KEY)
    return {"guard": guard, "relist": relist}
