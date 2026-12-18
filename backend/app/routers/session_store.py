"""Session store router -- stores full session data as JSON blobs.

Replaces browser-side IndexedDB storage so session data is accessible
from any frontend origin / port.  DB backend selection (SQLite vs Postgres)
is handled by :mod:`app.db.session_store_db`.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter, OrderedDict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.auth.dependencies import User, get_current_user
from app.db.session_store_db import (
    SESSION_IDENTIFYING,
    SESSION_READY,
    _build_summary,
    _refresh_card_data,
    get_session_store,
)
from app.infrastructure import local_images
from app.services.card_db_install import require_card_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/session-store", tags=["session-store"])


class SaveSessionRequest(BaseModel):
    session: dict[str, Any]
    summary: dict[str, Any]


class UpdatePlatformsRequest(BaseModel):
    platforms: list[Literal["ebay", "tcgplayer"]]
    mode: Literal["add", "set"] = "add"


class UpdateCardRequest(BaseModel):
    card: dict[str, Any]


class RotatePreviewRequest(BaseModel):
    preview: str
    quarter_turns: int = 1


class SwapSidesRequest(BaseModel):
    """Cards to swap. Empty means the whole session (a box scanned backs-first)."""

    cardIds: list[str] = []


class SkipCardsRequest(BaseModel):
    cardIds: list[str] = []


class ChaosSortSpec(BaseModel):
    locationLabel: str
    startNumber: int


class CreateIngestRequest(BaseModel):
    """Everything the background job needs to identify a drop the same way the
    browser would have: the settings are captured once, at drop time."""

    name: str = ""
    mode: Literal["front-back", "front-only"] = "front-only"
    game: str = "pokemon"
    language: str = "en"
    verifySet: bool = True
    setIds: list[str] = []
    chaosSort: ChaosSortSpec | None = None
    settings: dict[str, Any] = {}


@router.get("/ids")
async def list_session_ids(
    platform: str | None = Query(None),
    user: User = Depends(get_current_user),
):
    """Return just session IDs in created_at DESC order (lightweight)."""
    store = get_session_store()
    ids = await store.list_session_ids(user.id, platform)
    return {"ids": ids}


@router.get("/")
async def list_sessions(
    offset: int = 0,
    limit: int = 20,
    platform: str | None = Query(None, description="Filter by platform: 'ebay', 'tcgplayer', or 'unpublished'."),
    user: User = Depends(get_current_user),
):
    """List session summaries (without full data)."""
    store = get_session_store()
    summaries, has_more = await store.list_sessions(user.id, offset, limit, platform)
    return {"summaries": summaries, "has_more": has_more}


@router.get("/last-published-time")
async def get_last_published_time(
    user: User = Depends(get_current_user),
):
    """Get the global max last_published_scheduled_time across all sessions."""
    store = get_session_store()
    val = await store.get_last_published_time(user.id)
    return {"last_published_scheduled_time": val}


def _resolve_upload_path(preview: str) -> Path:
    """Map a ``/uploads/...`` preview URL to its file, refusing anything else.

    Resolving before the containment check is what makes ``..`` segments
    harmless: they collapse first, so an escaping path fails ``is_relative_to``.
    """
    ref = local_images.uploads_ref(preview)
    if ref is None:
        raise HTTPException(status_code=400, detail="Not a server-hosted scan")
    try:
        path = local_images.resolve_local_image(ref)
    except local_images.UnsafeImagePath:
        raise HTTPException(status_code=404, detail="Scan image not found") from None
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Scan image not found")
    return path


# Card quads are pure functions of the file's bytes, and detection costs ~20ms.
# Keying on mtime means an in-place rotate (below) invalidates the entry for free.
_CARD_QUAD_CACHE: OrderedDict[tuple[str, int], list[list[float]] | None] = OrderedDict()
_CARD_QUAD_CACHE_MAX = 256


def _card_quad_sync(path: Path) -> list[list[float]] | None:
    from PIL import Image

    from app.services.preprocessing import card_quad_fractions

    with Image.open(path) as img:
        return card_quad_fractions(img.convert("RGB"))


def _card_quad_cached(path: Path) -> list[list[float]] | None:
    """The scan's quad, detected once per file version. Sync — call in a thread.

    Shared with the alignment route below, which needs the same quad and should
    not pay for a second detection to get it.
    """
    key = (str(path), path.stat().st_mtime_ns)
    if key in _CARD_QUAD_CACHE:
        _CARD_QUAD_CACHE.move_to_end(key)
        return _CARD_QUAD_CACHE[key]

    try:
        quad = _card_quad_sync(path)
    except Exception:
        logger.exception("Card-quad detection failed for %s", path)
        quad = None

    _CARD_QUAD_CACHE[key] = quad
    if len(_CARD_QUAD_CACHE) > _CARD_QUAD_CACHE_MAX:
        _CARD_QUAD_CACHE.popitem(last=False)
    return quad


@router.get("/scan-card-quad")
async def scan_card_quad(
    preview: str = Query(..., description="A /uploads/... scan URL"),
    user: User = Depends(get_current_user),
):
    """Locate the card within a server-hosted scan: four corners, as fractions.

    Lets the client address points in *card* space rather than frame space. The
    card drifts by a few percent inside the frame from scan to scan and lands a
    degree or two off square, neither of which shows at whole-card size but both
    of which throw off a magnified crop of one line of the card (see the
    identity strip in the match panel).

    ``quad`` is null when no card-shaped contour is found; treat the whole image
    as the card in that case.
    """
    path = _resolve_upload_path(preview)
    return {"quad": await asyncio.to_thread(_card_quad_cached, path)}


# Alignments are a pure function of (this scan file, this catalog image), so they
# cache the same way quads do — including the mtime key that a rotate invalidates.
_ALIGNMENT_CACHE: OrderedDict[tuple[str, int, str], dict] = OrderedDict()
_ALIGNMENT_CACHE_MAX = 256


def _scan_match_alignment_sync(path: Path, match: str) -> dict:
    from PIL import Image

    from app.routers.card_images import resolve_card_image_path
    from app.services.card_alignment import align_scan_to_catalog

    catalog_path = resolve_card_image_path(match)
    if catalog_path is None:
        return {"affine": None, "confidence": 0.0}

    quad = _card_quad_cached(path)
    with Image.open(path) as scan_img, Image.open(catalog_path) as catalog_img:
        alignment = align_scan_to_catalog(
            scan_img.convert("RGB"),
            catalog_img.convert("RGB"),
            scan_quad=quad,
        )
    if alignment is None:
        return {"affine": None, "confidence": 0.0}
    return {"affine": alignment.as_rows(), "confidence": alignment.confidence}


@router.get("/scan-match-alignment")
async def scan_match_alignment(
    preview: str = Query(..., description="A /uploads/... scan URL"),
    match: str = Query(..., description="The matched card's image: a CDN URL or /card-images/<file>"),
    user: User = Depends(get_current_user),
):
    """Register a scan against its matched catalog image, in card space.

    Returns the affine that carries a point given as a fraction of the catalog
    card face to the same printing on the scan's card face. The corners alone
    (``/scan-card-quad``) leave the two about 0.6% of the card apart, which is
    invisible at whole-card size and about a line of text at the identity
    strip's magnification.

    ``affine`` is null whenever the fit is missing or fails its guards; that is
    the uncorrected behaviour, and the caller should simply not correct.
    """
    path = _resolve_upload_path(preview)
    key = (str(path), path.stat().st_mtime_ns, match)
    if key in _ALIGNMENT_CACHE:
        _ALIGNMENT_CACHE.move_to_end(key)
        return _ALIGNMENT_CACHE[key]

    try:
        result = await asyncio.to_thread(_scan_match_alignment_sync, path, match)
    except Exception:
        logger.exception("Scan/match alignment failed for %s against %s", path, match)
        result = {"affine": None, "confidence": 0.0}

    _ALIGNMENT_CACHE[key] = result
    if len(_ALIGNMENT_CACHE) > _ALIGNMENT_CACHE_MAX:
        _ALIGNMENT_CACHE.popitem(last=False)
    return result


@router.post("/rotate-preview")
async def rotate_preview(
    body: RotatePreviewRequest,
    user: User = Depends(get_current_user),
):
    """Rotate a server-hosted ``/uploads/...`` scan 90° clockwise, in place.

    Scans that live under ``/uploads`` are the full-resolution originals. A
    client-side rotation replaces the preview with a canvas blob, which the
    session save then persists as a 200px thumbnail (the full-res copy survives
    only in that browser's IndexedDB), so rotating server-side is what keeps the
    scan sharp everywhere.
    """
    from app.services.scan_image_prep import rotate_image_file

    preview = body.preview
    path = _resolve_upload_path(preview)

    try:
        await run_in_threadpool(rotate_image_file, path, body.quarter_turns)
    except Exception as exc:
        logger.exception("Rotating scan %s failed", path)
        raise HTTPException(status_code=500, detail="Could not rotate scan") from exc

    return {"preview": preview, "version": path.stat().st_mtime_ns}


@router.post("/ingest", dependencies=[Depends(require_card_db)])
async def create_ingest_session(
    body: CreateIngestRequest,
    user: User = Depends(get_current_user),
):
    """Create an empty session marked ``identifying`` and return its id.

    The row exists before a single scan is uploaded, so the drop is durable
    (and visible in History) from the first request onwards.
    """
    from app.services import session_ingest

    session_ingest.register_loop(asyncio.get_running_loop())

    now = datetime.now(UTC).isoformat()
    session_id = f"session-{int(datetime.now(UTC).timestamp() * 1000)}-{uuid4().hex[:6]}"
    session_data = {
        "id": session_id,
        "name": body.name.strip(),
        "createdAt": now,
        "updatedAt": now,
        "cardCount": 0,
        "identifiedCount": 0,
        "cards": [],
        "sessions": [
            {
                "id": session_id,
                "name": body.name.strip(),
                "createdAt": now,
                "cardIds": [],
                "mode": body.mode,
            }
        ],
        "settings": body.settings,
        "language": body.language,
        "ingest": {
            "mode": body.mode,
            "game": body.game,
            "language": body.language,
            "verifySet": body.verifySet,
            "setIds": body.setIds,
            "chaosSort": body.chaosSort.model_dump() if body.chaosSort else None,
        },
    }
    store = get_session_store()
    await store.upsert_session(user.id, session_data, _build_summary(session_data), SESSION_IDENTIFYING)
    return {"sessionId": session_id}


@router.post("/{session_id}/scans")
async def upload_scans(
    session_id: str,
    start_index: int = Form(...),
    files: list[UploadFile] = File(...),
    user: User = Depends(get_current_user),
):
    """Store one chunk of a drop.

    The client sorts the whole drop once and sends an explicit ``start_index``
    per chunk, so chunks may be uploaded concurrently and out of order without
    disturbing front/back pairing or chaos-sort slot numbers.
    """
    from app.services import session_ingest

    store = get_session_store()
    if await store.get_session(user.id, session_id) is None:
        raise HTTPException(status_code=404, detail="Session not found")

    stored: list[str] = []
    for offset, upload in enumerate(files):
        data = await upload.read()
        try:
            stored.append(
                await run_in_threadpool(
                    session_ingest.store_scan,
                    user.id,
                    session_id,
                    start_index + offset,
                    upload.filename or f"scan-{start_index + offset}",
                    data,
                )
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"stored": len(stored), "names": stored}


@router.post("/{session_id}/ingest/start", dependencies=[Depends(require_card_db)])
async def start_ingest(
    session_id: str,
    user: User = Depends(get_current_user),
):
    """Turn the uploaded scans into pending cards and start identifying them.

    Safe to call again after a second drop onto the same session: only scans
    that don't already belong to a card get placeholders, and a job that's
    already running picks them up on its next slice.

    Doubles as the resume path for a drop whose job stopped early: the markers
    are restored first, so ``build_placeholders`` recognises the existing cards
    as already covering their scans instead of appending a duplicate of the
    whole drop.
    """
    from app.services import session_ingest

    session_ingest.register_loop(asyncio.get_running_loop())

    store = get_session_store()
    session = await store.get_session(user.id, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")

    restored = await run_in_threadpool(session_ingest.backfill_ingest_markers, user.id, session_id, session)
    if restored:
        logger.info("Restored %d ingest markers for session %s before resuming", restored, session_id)
    # A resume starts the crash budget over: the earlier attempts are what the
    # user is explicitly retrying, so they must not count against MAX_RESUMES.
    session.setdefault("ingest", {})["resumeCount"] = 0

    added = await run_in_threadpool(session_ingest.build_placeholders, user.id, session_id, session)
    upload_session = (session.get("sessions") or [{}])[0]
    if isinstance(upload_session, dict):
        upload_session["cardIds"] = [c["id"] for c in session.get("cards", [])]
    await store.upsert_session(user.id, session, _build_summary(session), SESSION_IDENTIFYING)

    session_ingest.start_job(user.id, session_id)
    return {
        "added": len(added),
        "cardCount": session.get("cardCount", 0),
        "restoredMarkers": restored,
        "pending": sum(1 for c in session.get("cards", []) if c.get("status") == "pending"),
    }


@router.post("/{session_id}/swap-sides", dependencies=[Depends(require_card_db)])
async def swap_card_sides(
    session_id: str,
    body: SwapSidesRequest,
    user: User = Depends(get_current_user),
):
    """Swap front and back on cards whose box was scanned backs-first, and
    re-identify them from the new front.

    Re-uses the ingest job rather than re-identifying inline: the swapped cards
    go back to ``pending`` and the job regenerates their enhanced previews,
    match, and condition/finish estimates exactly as it did the first time.
    Only cards that came from an upload have both scans on the server, so
    anything else (watcher or legacy sessions) is reported as skipped.
    """
    from app.services import session_ingest

    session_ingest.register_loop(asyncio.get_running_loop())

    store = get_session_store()
    session = await store.get_session(user.id, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")

    wanted = set(body.cardIds) if body.cardIds else None
    swapped = 0
    skipped = 0
    for card in session.get("cards", []):
        if wanted is not None and card.get("id") not in wanted:
            continue
        if card.get("ingestFront") is None or card.get("ingestBack") is None:
            skipped += 1
            continue
        card["ingestFront"], card["ingestBack"] = card["ingestBack"], card["ingestFront"]
        card["preview"], card["backPreview"] = card.get("backPreview", ""), card.get("preview", "")
        card["status"] = "pending"
        card.pop("result", None)
        swapped += 1

    if swapped == 0:
        return {"swapped": 0, "skipped": skipped}

    session["identifiedCount"] = sum(1 for c in session.get("cards", []) if c.get("status") == "identified")
    session["updatedAt"] = datetime.now(UTC).isoformat()
    await store.upsert_session(user.id, session, _build_summary(session), SESSION_IDENTIFYING)
    session_ingest.start_job(user.id, session_id)
    return {"swapped": swapped, "skipped": skipped}


@router.post("/{session_id}/ingest/skip")
async def skip_pending_cards(
    session_id: str,
    body: SkipCardsRequest,
    user: User = Depends(get_current_user),
):
    from app.services import session_ingest

    store = get_session_store()
    session = await store.get_session(user.id, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")

    pending = {c["id"] for c in session.get("cards", []) if c.get("status") == "pending" and c.get("id")}
    wanted = pending & set(body.cardIds) if body.cardIds else pending
    if wanted and session_ingest.is_running(user.id, session_id):
        session_ingest.skip_cards(user.id, session_id, wanted)
    skipped = session_ingest.remove_skipped_cards(session, wanted)
    remaining = len(pending - wanted)
    if skipped:
        cards = session.get("cards", [])
        session["cardCount"] = len(cards)
        session["identifiedCount"] = sum(1 for c in cards if c.get("status") == "identified")
        session["updatedAt"] = datetime.now(UTC).isoformat()
        status_after = SESSION_READY if remaining == 0 else None
        await store.upsert_session(user.id, session, _build_summary(session), status_after)
    return {"skipped": skipped, "pending": remaining}


@router.get("/ingest/active")
async def list_active_ingests(
    user: User = Depends(get_current_user),
):
    """Sessions currently being identified, for the app-wide progress pill."""
    rows = await get_session_store().list_identifying(user.id)
    return {"sessions": [{k: v for k, v in row.items() if k != "userId"} for row in rows]}


@router.get("/{session_id}/status")
async def get_ingest_status(
    session_id: str,
    user: User = Depends(get_current_user),
):
    """Ingest progress. Reads summary columns only -- cheap enough to poll."""
    progress = await get_session_store().get_progress(user.id, session_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return progress


@router.get("/{session_id}")
async def get_session(
    session_id: str,
    user: User = Depends(get_current_user),
):
    """Return the full Session JSON blob."""
    store = get_session_store()
    data = await store.get_session(user.id, session_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return _refresh_card_data(data)


def _preserve_ingest_state(incoming: dict[str, Any], stored: dict[str, Any] | None) -> None:
    """Carry the server's ingest bookkeeping across a client's full upsert.

    A client rebuilds the session from its own model and knows nothing about
    ingest, so a save drops the ``ingest`` block and every card's scan indices --
    which is how a stalled drop became unresumable and ``swap-sides`` became a
    no-op on every uploaded session. Same intent as the ``listedPlatforms``
    preservation in ``upsert_session``, but the per-card half can't be expressed
    as a JSON-path clause, so it lives here where both DB backends get it.
    """
    if stored is None:
        return
    if not incoming.get("ingest") and stored.get("ingest"):
        incoming["ingest"] = stored["ingest"]

    stored_cards = {c["id"]: c for c in stored.get("cards", []) if c.get("id")}
    incoming_ids = {c.get("id") for c in incoming.get("cards", [])}
    removed = [c for cid, c in stored_cards.items() if cid not in incoming_ids and c.get("status") != "pending"]
    if removed and isinstance(incoming.get("ingest"), dict):
        from app.services import session_ingest

        session_ingest.record_removed_scans(incoming["ingest"], removed)
    for card in incoming.get("cards", []):
        prior = stored_cards.get(card.get("id"))
        if prior is None:
            continue
        for marker in ("ingestFront", "ingestBack"):
            if not isinstance(card.get(marker), int) and isinstance(prior.get(marker), int):
                card[marker] = prior[marker]


@router.put("/{session_id}")
async def save_session(
    session_id: str,
    body: SaveSessionRequest,
    user: User = Depends(get_current_user),
):
    """Create or update a session (full upsert)."""
    store = get_session_store()
    _preserve_ingest_state(body.session, await store.get_session(user.id, session_id))
    await store.upsert_session(user.id, body.session, body.summary)
    return {"status": "ok"}


@router.post("/{session_id}/platforms")
async def update_listed_platforms(
    session_id: str,
    body: UpdatePlatformsRequest,
    user: User = Depends(get_current_user),
):
    """Atomically merge/set the session's listed platforms (summary column + data blob)."""
    store = get_session_store()
    result = await store.update_listed_platforms(user.id, session_id, body.platforms, body.mode)
    if result is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"listedPlatforms": result}


@router.put("/{session_id}/cards/{card_id}")
async def update_session_card(
    session_id: str,
    card_id: str,
    body: UpdateCardRequest,
    user: User = Depends(get_current_user),
):
    """Atomically persist a background rescan without replacing the session."""
    updated = await get_session_store().update_card(user.id, session_id, card_id, body.card)
    if not updated:
        raise HTTPException(status_code=404, detail="Session or card not found")
    return {"status": "ok"}


@router.post("/{session_id}/reidentify-errors")
async def reidentify_errors(
    session_id: str,
    user: User = Depends(get_current_user),
):
    """Re-run identification on this session's ``status == "error"`` cards using
    their stored preview images, persisting any that now identify.

    Lets a user recover cards that failed transiently (e.g. an index rebuild that
    raced the scan) without re-scanning source files — works for combined sessions
    too, where the source images are no longer reachable.
    """
    store = get_session_store()
    data = await store.get_session(user.id, session_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Session not found")

    language = data.get("language", "en")
    cards = data.get("cards", [])
    # A session carries no game of its own — the frontend derives it by majority
    # vote over the cards that did identify, so do the same here. Without it an
    # MTG session's error cards were re-run through the Pokemon pipeline, which
    # searches an entirely different index and can only fail again.
    game_votes: Counter[str] = Counter(
        g for c in cards if (g := ((c.get("result") or {}).get("top_match") or {}).get("card", {}).get("game"))
    )
    game = game_votes.most_common(1)[0][0] if game_votes else "pokemon"

    def _run() -> tuple[int, int]:
        # Heavy / blocking — runs off the event loop via run_in_threadpool.
        from PIL import Image

        from app.services.identification import CardIdentifier

        identifier = CardIdentifier.get_instance()
        ok = 0
        failed = 0
        for card in cards:
            if card.get("status") != "error":
                continue
            preview = card.get("preview") or ""
            ref = local_images.uploads_ref(preview)
            try:
                img_path = local_images.resolve_local_image(ref) if ref else None
            except local_images.UnsafeImagePath:
                img_path = None
            if img_path is None or not img_path.is_file():
                failed += 1
                continue
            try:
                image = Image.open(img_path).convert("RGB")
                result = identifier.identify(
                    image, use_ocr_fallback=True, language=language, verify_set=True, game=game
                )
                card["status"] = "identified"
                card["result"] = result.model_dump(mode="json")
                ok += 1
            except Exception:
                logger.exception("Re-identify failed for card %s in session %s", card.get("id"), session_id)
                failed += 1
        return ok, failed

    reidentified, still_failed = await run_in_threadpool(_run)

    if reidentified:
        from app.db.session_store_db import _build_summary

        data["identifiedCount"] = sum(1 for c in cards if c.get("status") == "identified")
        summary = _build_summary(data)
        await store.upsert_session(user.id, data, summary)

    return {"reidentified": reidentified, "stillFailed": still_failed}


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: str,
    user: User = Depends(get_current_user),
):
    """Delete a session."""
    if session_id.startswith("watcher-"):
        from app.db import watcher_db

        parts = session_id.split("-", 2)
        slot_prefix = parts[1] if len(parts) > 2 and parts[1] in ("w0", "w1") else "w0"
        subfolders = watcher_db.get_subfolders_for_session(session_id)
        for sf in subfolders:
            watcher_db.mark_subfolder_consumed(f"{slot_prefix}:{sf}")

    store = get_session_store()
    deleted = await store.delete_session(user.id, session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found")
