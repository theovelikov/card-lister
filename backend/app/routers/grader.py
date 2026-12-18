"""Virtual PSA grader API: analyze photos or eBay listings, adjust centering lines, find PSA 9 regrades."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from PIL import Image

from app.db import grader_db
from app.db.grader_db import CandidateSort
from app.models.grader import (
    AnalysisResult,
    AnalyzeEbayRequest,
    Box,
    Candidate,
    CandidateList,
    CandidatePatch,
    LinesUpdate,
    RegradeScanRequest,
    RegradeScanStarted,
    RegradeScanStatus,
    Slab,
)
from app.routers.identify import _decode_oriented
from app.services.grader import PhotoRejected, ebay_source, psa_source, regrade_scan
from app.services.grader.ebay_source import EbayFetchError, EbayUnavailable

router = APIRouter(prefix="/api/grader", tags=["grader"])

LISTING_PHOTO_LIMIT = 6  # eBay photos downloaded per analyzed listing


def _is_image(upload: UploadFile) -> bool:
    is_image = bool(upload.content_type and upload.content_type.startswith("image/"))
    is_heic = bool(upload.filename and upload.filename.lower().endswith((".heic", ".heif")))
    return is_image or is_heic


async def _decode(upload: UploadFile, label: str) -> Image.Image:
    if not _is_image(upload):
        raise HTTPException(400, f"{label} must be an image (JPEG, PNG, HEIC, etc.)")
    try:
        contents = await upload.read()
        image, _rotation = await asyncio.to_thread(_decode_oriented, contents)
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(400, f"Could not read {label} image") from exc
    return image


def _run_analysis(
    front: Image.Image, back: Image.Image | None, slab: Slab, analysis_id: str, *, camera: bool = False
) -> AnalysisResult:
    from app.services.grader import analyze_images

    result = analyze_images(front, back, slab=slab, analysis_id=analysis_id, capture=camera)
    grader_db.save_analysis(result)
    return result


@router.post("/analyze", response_model=AnalysisResult)
async def analyze(
    front: UploadFile = File(...),
    back: UploadFile | None = File(None),
    slab_company: str | None = Form(None),
    slab_grade: str | None = Form(None),
    camera: bool = Form(False),
) -> AnalysisResult:
    """Grade a card from an uploaded front photo (+ optional back), raw or slabbed.

    ``camera`` marks phone camera shots: an unusable one (card not found or cut
    off, blurry, glare) is a 422 whose detail starts "Front photo:" / "Back
    photo:" with how to reshoot it, instead of a grade."""
    front_img = await _decode(front, "Front")
    back_img = await _decode(back, "Back") if back is not None and back.filename else None
    company = (slab_company or "").strip().upper() or None
    grade = (slab_grade or "").strip() or None
    slab = Slab(slabbed=bool(company or grade), company=company, grade=grade)
    try:
        return await asyncio.to_thread(_run_analysis, front_img, back_img, slab, uuid.uuid4().hex, camera=camera)
    except PhotoRejected as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/analyses/{analysis_id}", response_model=AnalysisResult)
async def get_analysis(analysis_id: str) -> AnalysisResult:
    result = await asyncio.to_thread(grader_db.get_analysis, analysis_id)
    if result is None:
        raise HTTPException(404, "Analysis not found")
    return result


def _check_lines(outer: Box, inner: Box, width: int, height: int) -> None:
    ok = (
        -1 <= outer.left < inner.left < inner.right < outer.right <= width + 1
        and -1 <= outer.top < inner.top < inner.bottom < outer.bottom <= height + 1
    )
    if not ok:
        raise HTTPException(422, "Lines must nest: outer edge < inner edge on every side, within the image")


def _update_lines(analysis_id: str, body: LinesUpdate) -> AnalysisResult:
    from app.services.grader import auto_centering_confidence, recompute

    result = grader_db.get_analysis(analysis_id)
    if result is None:
        raise HTTPException(404, "Analysis not found")
    side = result.front if body.side == "front" else result.back
    if side is None:
        raise HTTPException(400, f"Analysis has no {body.side} image")

    auto_conf = None
    if body.reset:
        lines = side.auto_lines
        conf = auto_centering_confidence(analysis_id, body.side)
        auto_conf = {body.side: conf} if conf is not None else None
    else:
        outer = body.outer or side.lines.outer
        inner = body.inner or side.lines.inner
        _check_lines(outer, inner, side.width, side.height)
        lines = side.lines.model_copy(update={"outer": outer, "inner": inner})

    updated_side = side.model_copy(update={"lines": lines})
    updated = recompute(result.model_copy(update={body.side: updated_side}), auto_confidence=auto_conf)
    grader_db.save_analysis(updated)
    regrade_scan.rescore_candidate(updated)  # a regrade candidate built on it re-ranks with the new lines
    return updated


@router.post("/analyses/{analysis_id}/lines", response_model=AnalysisResult)
async def update_lines(analysis_id: str, body: LinesUpdate) -> AnalysisResult:
    """Move a side's centering lines (or reset them to auto) and regrade."""
    return await asyncio.to_thread(_update_lines, analysis_id, body)


@router.post("/analyze-ebay", response_model=AnalysisResult)
async def analyze_ebay(body: AnalyzeEbayRequest, refresh: bool = False) -> AnalysisResult:
    """Grade an eBay listing (cached per item unless ``refresh``): PSA's cert scans when available, else its photos."""
    item_id = ebay_source.parse_item_id(body.url)
    if item_id is None:
        raise HTTPException(400, "Not an eBay listing URL or item id")
    if not refresh:
        cached = await asyncio.to_thread(grader_db.find_analysis_by_item, item_id)
        if cached is not None:
            return cached
    try:
        async with httpx.AsyncClient() as client:
            listing = await ebay_source.fetch_listing(item_id, client)
            images, photo_source = await psa_source.listing_images(listing, client, LISTING_PHOTO_LIMIT)
    except EbayUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except EbayFetchError as exc:
        raise HTTPException(502, str(exc)) from exc
    if not images:
        raise HTTPException(502, "Could not download any photos from the listing")
    slab = Slab(slabbed=listing.company is not None, company=listing.company, grade=listing.grade)
    result = await asyncio.to_thread(ebay_source.analyze_listing, listing, images, slab, photo_source=photo_source)
    await asyncio.to_thread(grader_db.save_analysis, result)
    return result


@router.post("/regrade-scan", response_model=RegradeScanStarted)
async def start_regrade_scan(body: RegradeScanRequest) -> RegradeScanStarted:
    """Start the background PSA 9 regrade scan (409 while one is running)."""
    if body.min_price > body.max_price:
        raise HTTPException(422, "min_price must not exceed max_price")
    try:
        job_id = await regrade_scan.start_scan(body)
    except regrade_scan.ScanAlreadyRunning as exc:
        raise HTTPException(409, "A regrade scan is already running") from exc
    return RegradeScanStarted(job_id=job_id)


@router.get("/regrade-scan/status", response_model=RegradeScanStatus)
async def regrade_scan_status() -> RegradeScanStatus:
    return await asyncio.to_thread(regrade_scan.scan_status)


@router.get("/regrade-candidates", response_model=CandidateList)
async def list_regrade_candidates(sort: CandidateSort = "ev", include_dismissed: bool = Query(False)) -> CandidateList:
    candidates = await asyncio.to_thread(regrade_scan.list_candidates, sort, include_dismissed)
    return CandidateList(candidates=candidates)


def _patch_candidate(item_id: str, body: CandidatePatch) -> dict[str, Any] | None:
    if "actual_grade" in body.model_fields_set:
        return grader_db.update_candidate(item_id, status=body.status, actual_grade=body.actual_grade)
    return grader_db.update_candidate(item_id, status=body.status)


@router.patch("/regrade-candidates/{item_id}", response_model=Candidate)
async def update_regrade_candidate(item_id: str, body: CandidatePatch) -> Candidate:
    """Set a candidate's status and/or actual grade (``actual_grade: null`` clears it)."""
    row = await asyncio.to_thread(_patch_candidate, item_id, body)
    if row is None:
        raise HTTPException(404, "Candidate not found")
    return regrade_scan.candidate_from_row(row)
