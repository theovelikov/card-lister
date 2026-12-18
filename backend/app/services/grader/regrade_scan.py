"""PSA 9 regrade finder: scan eBay for PSA 9 slabs worth cracking/resubmitting for a 10.

A scan searches newly listed fixed-price PSA 9 Pokemon slabs, grades each
listing's photos (PSA's own cert scans when available) in regrade mode
(``Slab(True, "PSA", "9")``), prices the card's PSA 10/9/8 comps, and upserts a
ranked ``regrade_candidates`` row. Every candidate the search matched (graded
now or earlier) is stamped with the scan's job id, so the finder can show just
that scan's results. One scan runs at a time as a background asyncio task; its
progress is module state read by ``GET /regrade-scan/status``, and each run is
recorded in ``regrade_scans`` so the latest one outlives a restart. Image analysis is bounded to ``ANALYSIS_CONCURRENCY``
listings at once (each holds at most ``IMAGES_PER_LISTING`` decoded photos).
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from app.db import grader_db
from app.models.grader import (
    AnalysisResult,
    Candidate,
    Centering,
    Comps,
    GradeEstimate,
    RegradeScanRequest,
    RegradeScanStatus,
    SideAnalysis,
    Slab,
    WorstWear,
)
from app.services.ebay_constants import EBAY_CATEGORY_CCG_SINGLES
from app.services.grader import psa_source, psa_web
from app.services.grader.comps import compute_comps, is_exact_psa_grade
from app.services.grader.ebay_source import (
    EbayFetchError,
    Listing,
    analyze_listing,
    fetch_listing,
    listing_from_item,
    search_items,
)
from app.services.grader.grade import centering_pass_prob
from app.services.grader.psa_source import PhotoSource

logger = logging.getLogger(__name__)

ANALYSIS_CONCURRENCY = 3
IMAGES_PER_LISTING = 6
SEARCH_PAGE_LIMIT = 200
REGRADE_SLAB = Slab(slabbed=True, company="PSA", grade="9")
# A side's centering kills a candidate only when a 10 is this unlikely after
# line error and detection confidence (low-confidence lines have a wide sigma,
# so they never kill); borderline reads are left to p10.
CENTERING_DEAD_P = 0.1


class ScanAlreadyRunning(RuntimeError):
    pass


# ── EV ───────────────────────────────────────────────────────────────────────


def expected_value(grade: GradeEstimate, comps: Comps | None, total_cost: float, regrade_cost: float) -> float | None:
    """Expected profit of buying the slab and resubmitting it to PSA.

    ``ev = p10*v10 + p9*v9 + p8*v8 - total_cost - regrade_cost`` with the
    analysis distribution, where p8 is ``distribution["8"] + distribution["<=7"]``
    (anything below a 9 is valued as an 8). Missing comps: no v10 means no EV
    (None); a missing v9 is proxied by ``total_cost`` (a 9 resells for what
    it cost); a missing v8 by ``0.6 * v9``.
    """
    if comps is None or comps.v10 is None:
        return None
    dist = grade.distribution
    v9 = comps.v9 if comps.v9 is not None else total_cost
    v8 = comps.v8 if comps.v8 is not None else 0.6 * v9
    p8 = dist.get("8", 0.0) + dist.get("<=7", 0.0)
    ev = dist.get("10", 0.0) * comps.v10 + dist.get("9", 0.0) * v9 + p8 * v8 - total_cost - regrade_cost
    return round(ev, 2)


def _ratio(centering: Centering) -> str:
    pair = centering.lr if max(centering.lr) >= max(centering.tb) else centering.tb
    heavy = round(max(pair))
    return f"{heavy}/{100 - heavy}"


def dead_reason(analysis: AnalysisResult) -> str | None:
    """Why this listing can't regrade to a 10 regardless of price, or None.

    No front photo, or a side whose centering is clearly outside PSA 10 limits
    (front 55/45, back 75/25): P(within the limit) under ``CENTERING_DEAD_P``
    after line error and confidence, e.g. ``"front centering 61/39"``. A
    borderline read (44/56) is left to p10: PSA judges centering by eye."""
    if analysis.front is None:
        return "no front image"
    for side in (analysis.front, analysis.back):
        if side is not None and centering_pass_prob(side, "10") < CENTERING_DEAD_P:
            return f"{side.side} centering {_ratio(side.centering)}"
    return None


def worst_wear(analysis: AnalysisResult) -> WorstWear | None:
    """The corner/edge least likely to pass a 10, across both sides."""
    worst: WorstWear | None = None
    sides: tuple[SideAnalysis | None, ...] = (analysis.front, analysis.back)
    for side in sides:
        if side is None:
            continue
        for loc in (*side.corners, *side.edges):
            if worst is None or loc.pass_prob < worst.pass_prob:
                worst = WorstWear(side=side.side, location=loc.location, pass_prob=loc.pass_prob)
    return worst


# ── Candidates ───────────────────────────────────────────────────────────────


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _scored(analysis: AnalysisResult, comps: Comps | None, total_cost: float, regrade_cost: float) -> dict[str, Any]:
    """The analysis-derived candidate columns: p10, ev, dead_reason, summary_json."""
    reason = dead_reason(analysis)
    ev = None
    if reason is None:
        ev = expected_value(analysis.grade, comps, total_cost, regrade_cost)
        if ev is None:
            reason = "no PSA 10 comps" if comps is not None else "not priced yet — rescan to fetch comps"
    summary = {
        "front_centering": analysis.front.centering.model_dump() if analysis.front else None,
        "back_centering": analysis.back.centering.model_dump() if analysis.back else None,
        "worst_wear": (w.model_dump() if (w := worst_wear(analysis)) else None),
        "p10": analysis.grade.p10,
    }
    return {"p10": analysis.grade.p10, "ev": ev, "dead_reason": reason, "summary_json": json.dumps(summary)}


def build_candidate(
    listing: Listing,
    analysis: AnalysisResult | None,
    comps: Comps | None,
    regrade_cost: float,
    *,
    failure: str | None = None,
    scan_id: str | None = None,
) -> dict[str, Any]:
    """A ``regrade_candidates`` row (scan-owned columns) for ``grader_db.upsert_candidate``;
    ``scan_id`` is the scan that matched the listing."""
    if analysis is not None and failure is None:
        scored = _scored(analysis, comps, listing.total_cost, regrade_cost)
    else:
        empty = {"front_centering": None, "back_centering": None, "worst_wear": None, "p10": None}
        scored = {
            "p10": None,
            "ev": None,
            "dead_reason": failure or "no front image",
            "summary_json": json.dumps(empty),
        }
    return {
        "item_id": listing.item_id,
        "analysis_id": analysis.id if analysis else None,
        "title": listing.title,
        "listing_url": listing.listing_url,
        "image_url": listing.thumbnail_url or (listing.image_urls[0] if listing.image_urls else None),
        "price": listing.price,
        "shipping": listing.shipping,
        "company": listing.company,
        "grade": listing.grade,
        "comps_json": comps.model_dump_json() if comps else None,
        "analyzed_at": _now(),
        "regrade_cost": regrade_cost,
        "scan_id": scan_id,
        **scored,
    }


def rescore_candidate(analysis: AnalysisResult) -> dict[str, Any] | None:
    """Re-derive the candidate built from ``analysis`` after its lines changed; returns the row.

    Only a candidate whose current analysis *is* this one is touched. Its stored
    comps and scan cost are reused, so this never calls eBay. None when the
    analysis backs no candidate."""
    if analysis.item_id is None:
        return None
    row = grader_db.get_candidate(analysis.item_id)
    if row is None or row.get("analysis_id") != analysis.id:
        return None
    comps = Comps.model_validate_json(row["comps_json"]) if row.get("comps_json") else None
    total_cost = (row.get("price") or 0.0) + (row.get("shipping") or 0.0)
    regrade_cost = row.get("regrade_cost")
    if regrade_cost is None:  # rows scanned before the column existed
        regrade_cost = RegradeScanRequest().regrade_cost
    updated = row | _scored(analysis, comps, total_cost, regrade_cost)
    grader_db.upsert_candidate(updated)
    return updated


def candidate_from_row(row: dict[str, Any]) -> Candidate:
    """API model for a ``regrade_candidates`` row."""
    summary = json.loads(row.get("summary_json") or "{}")
    price = row.get("price") or 0.0
    shipping = row.get("shipping") or 0.0
    return Candidate(
        item_id=row["item_id"],
        analysis_id=row.get("analysis_id"),
        title=row.get("title") or "",
        listing_url=row.get("listing_url") or f"https://www.ebay.com/itm/{row['item_id']}",
        image_url=row.get("image_url"),
        price=price,
        shipping=shipping,
        total_cost=round(price + shipping, 2),
        company=row.get("company"),
        grade=row.get("grade"),
        front_centering=summary.get("front_centering"),
        back_centering=summary.get("back_centering"),
        worst_wear=summary.get("worst_wear"),
        p10=row.get("p10"),
        comps=Comps.model_validate_json(row["comps_json"]) if row.get("comps_json") else None,
        ev=row.get("ev"),
        dead_reason=row.get("dead_reason"),
        status=row.get("status") or "new",
        actual_grade=row.get("actual_grade"),
        analyzed_at=row.get("analyzed_at") or "",
        scan_id=row.get("scan_id"),
    )


def list_candidates(sort: grader_db.CandidateSort, include_dismissed: bool) -> list[Candidate]:
    """Candidates in ``sort`` order; ties fall through ev, p10, price, newest."""
    candidates = [candidate_from_row(r) for r in grader_db.list_candidates(sort, include_dismissed)]
    keys = {
        "ev": lambda c: (c.ev is None, -(c.ev or 0.0)),
        "p10": lambda c: (c.p10 is None, -(c.p10 or 0.0)),
        "price": lambda c: c.total_cost,
        "newest": lambda c: _negated_time(c.analyzed_at),
    }
    order = [sort, *(k for k in ("ev", "p10", "price", "newest") if k != sort)]
    return sorted(candidates, key=lambda c: tuple(keys[k](c) for k in order))


def _negated_time(iso: str) -> float:
    try:
        return -datetime.fromisoformat(iso).timestamp()
    except ValueError:
        return 0.0


# ── Search ───────────────────────────────────────────────────────────────────


def _search_params(req: RegradeScanRequest, offset: int, limit: int, aspect_filter: bool) -> dict[str, str]:
    params = {
        "q": req.query,
        "category_ids": EBAY_CATEGORY_CCG_SINGLES,
        "filter": (
            f"buyingOptions:{{FIXED_PRICE}},price:[{req.min_price:g}..{req.max_price:g}],"
            "priceCurrency:USD,conditionIds:{2750}"
        ),
        "sort": "newlyListed",
        "limit": str(limit),
        "offset": str(offset),
    }
    if aspect_filter:
        params["aspect_filter"] = f"categoryId:{EBAY_CATEGORY_CCG_SINGLES},Grade:{{9}}"
    return params


async def search_psa9_listings(client: httpx.AsyncClient, req: RegradeScanRequest) -> list[Listing]:
    """Newly listed PSA 9 slabs matching ``req``, post-filtered on the title (exactly PSA 9, no lots).

    The ``Grade:{9}`` aspect filter narrows the search server-side; if eBay
    rejects it the search is retried without it (the title filter still holds)."""
    listings: list[Listing] = []
    seen: set[str] = set()
    offset = 0
    aspect_filter = True
    limit = min(SEARCH_PAGE_LIMIT, req.max_listings)  # constant: Browse wants offset a multiple of limit
    while offset < req.max_listings:
        try:
            data = await search_items(client, _search_params(req, offset, limit, aspect_filter))
        except EbayFetchError:
            if not aspect_filter:
                raise
            logger.warning("Regrade scan: Grade aspect filter rejected; searching without it")
            aspect_filter = False
            continue
        summaries = data.get("itemSummaries") or []
        for summary in summaries[: req.max_listings - offset]:
            listing = listing_from_item(summary)
            if listing.item_id and listing.item_id not in seen and is_exact_psa_grade(listing.title, "9"):
                seen.add(listing.item_id)
                listings.append(listing)
        offset += len(summaries)
        if len(summaries) < limit or offset >= int(data.get("total") or 0):
            break
    return listings


# ── Job ──────────────────────────────────────────────────────────────────────


@dataclass
class _ScanJob:
    status: RegradeScanStatus
    task: asyncio.Task[None] | None = None


_job = _ScanJob(RegradeScanStatus())
_start_lock = asyncio.Lock()


def scan_status() -> RegradeScanStatus:
    """This process's current or last scan; before its first, the latest scan on record."""
    if _job.status.job_id is not None:
        return _job.status.model_copy()
    stored = grader_db.latest_scan()
    if stored is None:
        return RegradeScanStatus()
    if stored.finished_at is None:  # the backend stopped mid-scan
        return stored.model_copy(update={"error": stored.error or "scan interrupted"})
    return stored


async def start_scan(req: RegradeScanRequest) -> str:
    """Start a background scan and return its job id. Raises ``ScanAlreadyRunning``."""
    async with _start_lock:
        if _job.status.running:
            raise ScanAlreadyRunning(_job.status.job_id)
        job_id = uuid.uuid4().hex
        _job.status = RegradeScanStatus(running=True, job_id=job_id, query=req.query, started_at=_now())
        await asyncio.to_thread(grader_db.save_scan, _job.status)
        _job.task = asyncio.create_task(_run_scan(req, job_id), name=f"regrade-scan-{job_id}")
    return job_id


async def shutdown() -> None:
    """Cancel a running scan and wait for it (app lifespan shutdown)."""
    task = _job.task
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _has_good_analysis(item_id: str) -> bool:
    """Is there already a successfully analyzed row for this item (one a failed rescan must not clobber)?"""
    row = grader_db.get_candidate(item_id)
    return row is not None and row.get("analysis_id") is not None


async def process_listing(
    client: httpx.AsyncClient, listing: Listing, regrade_cost: float, scan_id: str | None
) -> dict[str, Any] | None:
    """Download (PSA cert scans or listing photos), grade, price and upsert one listing
    (stamped with ``scan_id``; None keeps the row's scan); returns the row written.

    A listing whose photos all fail to download is only recorded when it has no
    earlier good analysis (None is returned and that row is left as it was)."""
    listing = await _with_cert(client, listing)
    images, photo_source = await psa_source.listing_images(listing, client, IMAGES_PER_LISTING)
    analysis: AnalysisResult | None = None
    if images:
        analysis = await asyncio.to_thread(_analyze_and_save, listing, images, photo_source)
    elif await asyncio.to_thread(_has_good_analysis, listing.item_id):
        return None
    del images
    comps = None
    if analysis is not None and dead_reason(analysis) is None:
        comps = await compute_comps(client, listing.title)
    candidate = build_candidate(listing, analysis, comps, regrade_cost, scan_id=scan_id)
    await asyncio.to_thread(grader_db.upsert_candidate, candidate)
    return candidate


async def _with_cert(client: httpx.AsyncClient, listing: Listing) -> Listing:
    """The full listing when a PSA lookup could use its cert: search summaries omit
    condition descriptors, where the cert number lives. Otherwise ``listing`` as is."""
    if listing.company != "PSA" or psa_source.cert_number(listing) or not psa_web.available():
        return listing
    try:
        return await fetch_listing(listing.item_id, client)
    except EbayFetchError as exc:
        logger.info("Regrade scan: %s cert lookup skipped (%s)", listing.item_id, exc)
        return listing


def _analyze_and_save(listing: Listing, images: list[Any], photo_source: PhotoSource) -> AnalysisResult:
    result = analyze_listing(listing, images, REGRADE_SLAB, photo_source=photo_source)
    grader_db.save_analysis(result)
    return result


def _short(exc: BaseException) -> str:
    text = str(exc) or type(exc).__name__
    return text if len(text) <= 120 else f"{text[:117]}..."


async def _open_candidates_off_search(client: httpx.AsyncClient, found: set[str]) -> list[Listing]:
    """Open candidates the search no longer returns (it only sees newly listed
    items), fetched by id so a rescan still re-grades and prices them. Ended
    or unavailable listings are skipped."""
    ids = await asyncio.to_thread(grader_db.open_candidate_ids)

    async def fetch(item_id: str) -> Listing | None:
        try:
            return await fetch_listing(item_id, client)
        except EbayFetchError as exc:
            logger.info("Regrade rescan: %s skipped (%s)", item_id, exc)
            return None

    fetched = await asyncio.gather(*(fetch(i) for i in sorted(ids - found)))
    return [lst for lst in fetched if lst is not None]


async def _run_scan(req: RegradeScanRequest, job_id: str) -> None:
    status = _job.status
    sem = asyncio.Semaphore(ANALYSIS_CONCURRENCY)

    async def one(client: httpx.AsyncClient, listing: Listing, scan_id: str | None) -> None:
        async with sem:
            try:
                await process_listing(client, listing, req.regrade_cost, scan_id)
            except Exception as exc:
                logger.warning("Regrade scan: %s failed", listing.item_id, exc_info=True)
                status.failed += 1
                # A rescan failure keeps the earlier good analysis and EV; only
                # never-analyzed listings get a failure row.
                if not await asyncio.to_thread(_has_good_analysis, listing.item_id):
                    failed = build_candidate(
                        listing,
                        None,
                        None,
                        req.regrade_cost,
                        failure=f"analysis failed: {_short(exc)}",
                        scan_id=scan_id,
                    )
                    await asyncio.to_thread(grader_db.upsert_candidate, failed)
            finally:
                status.done += 1

    try:
        async with httpx.AsyncClient() as client:
            listings = await search_psa9_listings(client, req)
            matched = {lst.item_id for lst in listings}
            # Known matches join this scan's results now, whether or not they get re-graded.
            await asyncio.to_thread(grader_db.stamp_scan, job_id, sorted(matched))
            if req.rescan:
                # Off-search refreshes keep the scan that matched them.
                listings += await _open_candidates_off_search(client, matched)
            else:
                known = await asyncio.to_thread(grader_db.analyzed_item_ids)
                listings = [lst for lst in listings if lst.item_id not in known]
            status.total = len(listings)
            await asyncio.gather(*(one(client, lst, job_id if lst.item_id in matched else None) for lst in listings))
    except asyncio.CancelledError:
        status.error = "scan cancelled"
        raise
    except Exception as exc:
        logger.exception("Regrade scan failed")
        status.error = _short(exc)
    finally:
        status.running = False
        status.finished_at = _now()
        await asyncio.to_thread(grader_db.save_scan, status)
