"""Background identification for uploaded scan sessions.

The browser used to identify its own drop, one ``/api/identify`` request per
card, and only saved the session once every card came back. Closing the tab
threw the whole drop away. Here the scans are uploaded once, the session row is
created immediately with ``status="identifying"``, and this module identifies
the cards in the background, writing each slice into the session as it lands --
so the session is durable from the first byte and the user can walk away.

This is the same shape as :mod:`app.services.scan_watcher`, which already does
server-side identification into ``session_store``; the per-card work here is
deliberately the same sequence (HEIC convert, orient, enhanced preview,
identify with retries, orientation re-save, condition/finish estimates) so the
two ingest paths cannot drift in what a card ends up looking like.

Disk layout, all under the existing ``/uploads`` static mount::

    uploads/sessions/{user_id}/{session_id}/raw/000000__front.jpg   uploaded bytes
    uploads/sessions/{user_id}/{session_id}/000000__front.jpg       enhanced preview

A placeholder card points at the raw copy so the tile renders the moment the
upload lands; the job repoints it at the enhanced copy when it identifies.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import threading
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from PIL import Image

from app.config import DATA_DIR
from app.db.session_store_db import (
    SESSION_FAILED,
    SESSION_IDENTIFYING,
    SESSION_READY,
    _build_summary,
    get_session_store,
)
from app.services.storage_slots import storage_slot

logger = logging.getLogger(__name__)

# Cards identified between persists. A slice is also the unit of contention
# with the scan watcher: the shared processing lock is taken per slice, so a
# 500-card drop can't lock the scanner out for the length of the whole job.
SLICE_SIZE = 16
SLICE_WORKERS = 4
PERSIST_INTERVAL_SECONDS = 2.0

# Give up waiting for the watcher's lock rather than wedging the job forever.
LOCK_WAIT_SECONDS = 600

# Consecutive slices that couldn't get the watcher's lock before the job calls it
# wedged. A single timeout is contention, not a fault -- the pending cards are
# still there and the next slice retries -- so failing the session on the first
# one threw away the rest of a drop for a transient loss of a lock race.
MAX_LOCK_TIMEOUTS = 5

# A session that has crashed its job this many times is poison, not unlucky.
# Only resumes after a *crash* count -- see _CLEAN_SHUTDOWN_FLAG.
MAX_RESUMES = 3

# Process start. Sessions created after this cannot have been interrupted by
# the restart we're recovering from -- see resume_interrupted_jobs.
_BOOT_TIME = datetime.now(UTC).isoformat()

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]")

# Threads currently identifying, keyed by (user_id, session_id).
_jobs: dict[tuple[str, str], threading.Thread] = {}
_jobs_lock = threading.Lock()
_skipped: dict[tuple[str, str], set[str]] = {}

# One drop identifies at a time. Jobs used to run fully in parallel and fight
# each other for the watcher's (non-FIFO) processing lock a slice at a time;
# drop seven boxes at once and one of them can lose every race until it times
# out. Identification is CPU-bound and SLICE_WORKERS already saturates the box,
# so queueing costs no throughput and makes progress deterministic.
_ingest_gate = threading.Semaphore(1)

# The app's event loop, so worker threads can drive the async session store
# (which is Postgres-backed in hosted mode) without owning a loop themselves.
_loop: asyncio.AbstractEventLoop | None = None

# Set when the process is going down: jobs stop at their next slice boundary and
# leave the session "identifying", which is exactly what startup resume expects.
_shutdown = threading.Event()

# Dropped on the way down by request_shutdown, read and cleared at boot.
#
# A session left "identifying" looks identical whether the process exited on
# purpose or died on a card that took it with them, and resume_interrupted_jobs
# charged the resume budget either way -- so three dev-server reloads during a
# drop (one edit under app/ is enough for each) marked a perfectly healthy
# session "failed" for good. This flag is that missing distinction: present
# means the last exit was deliberate, so what it interrupted was not a fault.
# A hard crash never gets to write it, which is exactly when the budget should
# bite.
_CLEAN_SHUTDOWN_NAME = "ingest_clean_shutdown"

# A store call that hasn't come back by now means the app loop is stopping, not
# that the query is slow -- every one of these is a single indexed row.
STORE_CALL_TIMEOUT = 30


def register_loop(loop: asyncio.AbstractEventLoop, *, reset: bool = False) -> None:
    """Point jobs at the app's event loop.

    ``reset=True`` only from startup: a request arriving mid-shutdown must not
    re-arm jobs the lifespan is in the middle of stopping.
    """
    global _loop
    _loop = loop
    if reset:
        _shutdown.clear()


def _clean_shutdown_flag() -> Path:
    # Resolved per call, not at import: the tests point DATA_DIR at a tmp dir,
    # and a flag baked in at import time would be written to (and read from) the
    # developer's real data dir instead.
    return DATA_DIR / _CLEAN_SHUTDOWN_NAME


def request_shutdown() -> None:
    _shutdown.set()
    # First thing in the lifespan's teardown, before anything can be killed, so
    # the flag lands even on a shutdown too short for jobs to reach a slice
    # boundary.
    try:
        flag = _clean_shutdown_flag()
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text(_BOOT_TIME)
    except OSError:
        logger.warning("Could not record a clean ingest shutdown", exc_info=True)


def _take_clean_shutdown_flag() -> bool:
    """Whether the previous process exited on purpose. Clears the flag.

    Cleared on read, so a crash later in *this* process is not excused by the
    last restart.
    """
    try:
        flag = _clean_shutdown_flag()
        if not flag.exists():
            return False
        flag.unlink()
        return True
    except OSError:
        logger.warning("Could not clear the clean-shutdown flag", exc_info=True)
        return False


def _run_sync(make_coro):
    """Run a store coroutine from a worker thread.

    Takes a factory rather than a coroutine so the fallback can build a fresh
    one: if the app loop is closing, work handed to it may never be picked up,
    and waiting on that future would wedge the thread forever.
    """
    loop = _loop
    if loop is not None and not loop.is_closed():
        future = None
        try:
            future = asyncio.run_coroutine_threadsafe(make_coro(), loop)
            return future.result(timeout=STORE_CALL_TIMEOUT)
        except (RuntimeError, TimeoutError):
            if future is not None:
                future.cancel()
            logger.warning("Ingest store call did not complete on the app loop; running it standalone")
    return asyncio.run(make_coro())


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def _safe(segment: str) -> str:
    return _SAFE_NAME.sub("_", segment)[:120] or "_"


def session_dir(user_id: str, session_id: str) -> Path:
    return DATA_DIR / "uploads" / "sessions" / _safe(user_id) / _safe(session_id)


def _raw_dir(user_id: str, session_id: str) -> Path:
    return session_dir(user_id, session_id) / "raw"


def _url(user_id: str, session_id: str, name: str, *, raw: bool) -> str:
    mid = "raw/" if raw else ""
    return f"/uploads/sessions/{_safe(user_id)}/{_safe(session_id)}/{mid}{name}"


def _training_dir(session_id: str) -> Path:
    """Raw-scan cache the condition/finish estimator retrainer looks in.

    ``estimator_training._raw_dir_candidate`` strips the ``session-`` prefix and
    matches on preview basenames, so archiving here (under the same basenames)
    is what makes a drag-drop session usable as training data at all.
    """
    stem = session_id[len("session-") :] if session_id.startswith("session-") else session_id
    return DATA_DIR / "raw_cache" / f"{_safe(stem)}-raw"


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------


def store_scan(user_id: str, session_id: str, index: int, filename: str, data: bytes) -> str:
    """Persist one uploaded scan. Returns the stored basename.

    The index comes from the client, which sorted the whole drop once before
    chunking it. Front/back pairing and chaos-sort slots are derived from it, so
    they never depend on the order chunks happen to arrive in.
    """
    from app.services.scan_image_prep import is_scan_image_name

    original = Path(Path(filename).name)
    if not is_scan_image_name(original.name):
        raise ValueError(f"Not a supported scan image: {original.name}")
    name = f"{index:06d}__{_safe(original.stem)}{_safe(original.suffix)}"
    raw_dir = _raw_dir(user_id, session_id)
    raw_dir.mkdir(parents=True, exist_ok=True)
    dest = (raw_dir / name).resolve()
    if not dest.is_relative_to(raw_dir.resolve()):
        raise ValueError(f"Refusing to write outside the session directory: {filename}")
    dest.write_bytes(data)
    return name


def _stored_scans(user_id: str, session_id: str) -> list[tuple[int, Path]]:
    raw_dir = _raw_dir(user_id, session_id)
    if not raw_dir.is_dir():
        return []
    found: list[tuple[int, Path]] = []
    for path in raw_dir.iterdir():
        if not path.is_file():
            continue
        head = path.name.split("__", 1)[0]
        if head.isdigit():
            found.append((int(head), path))
    found.sort(key=lambda item: item[0])
    return found


# ---------------------------------------------------------------------------
# Placeholders
# ---------------------------------------------------------------------------


def _scan_index_from_preview(url: str | None) -> int | None:
    """The scan index a preview URL points at, or None.

    Both copies of a scan keep the uploaded basename -- ``raw/000160__img.png``
    while pending, ``000160__img.png`` once the enhanced preview replaces it --
    so the index survives in the URL even when the card's marker doesn't.
    """
    if not url:
        return None
    head = url.rsplit("/", 1)[-1].split("__", 1)[0]
    return int(head) if head.isdigit() else None


def _rebuild_ingest_settings(session: dict) -> dict[str, Any]:
    """Reconstruct the drop settings from the cards themselves.

    Only for sessions whose ``ingest`` block was lost. A session carries no game
    of its own, so it's a majority vote over the cards that did identify -- the
    same technique ``reidentify_errors`` uses, and for the same reason: an MTG
    drop re-run through the Pokemon pipeline searches a different index entirely.
    """
    cards = session.get("cards", [])
    games: Counter[str] = Counter()
    languages: Counter[str] = Counter()
    for card in cards:
        matched = ((card.get("result") or {}).get("top_match") or {}).get("card") or {}
        if game := matched.get("game"):
            games[game] += 1
        if language := matched.get("language"):
            languages[language] += 1

    chaos = None
    slots = [c["storage"] for c in cards if isinstance(c.get("storage"), dict) and c["storage"].get("locationLabel")]
    if slots:
        chaos = {
            "locationLabel": slots[0]["locationLabel"],
            "startNumber": min(int(s.get("position") or 1) for s in slots),
        }

    return {
        "mode": "front-back" if any(c.get("backPreview") for c in cards) else "front-only",
        "game": games.most_common(1)[0][0] if games else "pokemon",
        "language": languages.most_common(1)[0][0] if languages else session.get("language", "en"),
        # Neither is recoverable from the cards. The permissive values are the
        # safe ones: an unscoped search still finds a scoped drop's cards.
        "verifySet": True,
        "setIds": None,
        "chaosSort": chaos,
    }


def backfill_ingest_markers(user_id: str, session_id: str, session: dict) -> int:
    """Restore the ``ingestFront``/``ingestBack`` markers a client save erased.

    The browser's autosave rebuilds every card from a fixed literal, so it drops
    the scan indices the job needs to find a card's source images -- which left
    a stalled drop impossible to resume and ``swap-sides`` a no-op. The indices
    are still in the preview URLs, so this recovers them (and the session-level
    ``ingest`` block) in place. Returns the number of markers restored.

    Idempotent, and a no-op for sessions with no uploaded scans on disk (the
    watcher, legacy and combined sessions), whose cards never had markers.
    """
    available = {index for index, _ in _stored_scans(user_id, session_id)}
    if not available:
        return 0

    restored = 0
    for card in session.get("cards", []):
        for marker, preview_key in (("ingestFront", "preview"), ("ingestBack", "backPreview")):
            if isinstance(card.get(marker), int):
                continue
            index = _scan_index_from_preview(card.get(preview_key))
            if index is None or index not in available:
                continue
            card[marker] = index
            restored += 1

    if not session.get("ingest"):
        session["ingest"] = _rebuild_ingest_settings(session)

    return restored


def build_placeholders(user_id: str, session_id: str, session: dict) -> list[dict]:
    """Add a pending card for every uploaded scan not already covered.

    Idempotent, and safe to call again after a second drop onto the same
    session: cards record the scan indices they own, so a re-run only picks up
    what arrived since.
    """
    ingest = session.get("ingest") or {}
    front_back = ingest.get("mode") == "front-back"
    chaos = ingest.get("chaosSort")

    cards: list[dict] = session.setdefault("cards", [])
    covered: set[int] = set()
    for card in cards:
        for key in ("ingestFront", "ingestBack"):
            idx = card.get(key)
            if isinstance(idx, int):
                covered.add(idx)

    covered.update(i for i in ingest.get("removedScans") or [] if isinstance(i, int))

    fresh = [(i, p) for i, p in _stored_scans(user_id, session_id) if i not in covered]
    pairs: list[tuple[tuple[int, Path], tuple[int, Path] | None]] = []
    if front_back:
        # An odd trailing scan becomes a front-only card: unlike the watcher
        # there is no "its back is still arriving" case -- the drop is complete.
        for i in range(0, len(fresh), 2):
            pairs.append((fresh[i], fresh[i + 1] if i + 1 < len(fresh) else None))
    else:
        pairs = [(item, None) for item in fresh]

    position_offset = len(cards)
    added: list[dict] = []
    for offset, (front, back) in enumerate(pairs):
        card: dict[str, Any] = {
            "id": f"card-{uuid4().hex[:12]}",
            "preview": _url(user_id, session_id, front[1].name, raw=True),
            "sessionId": session_id,
            "status": "pending",
            "ingestFront": front[0],
        }
        if back is not None:
            card["backPreview"] = _url(user_id, session_id, back[1].name, raw=True)
            card["ingestBack"] = back[0]
        if chaos:
            card["storage"] = storage_slot(
                chaos["locationLabel"],
                position_offset + offset,
                chaos["startNumber"],
            )
        cards.append(card)
        added.append(card)

    session["cardCount"] = len(cards)
    session["identifiedCount"] = sum(1 for c in cards if c.get("status") == "identified")
    return added


# ---------------------------------------------------------------------------
# Per-card identification (mirrors scan_watcher._identify_one)
# ---------------------------------------------------------------------------


def _scan_path(user_id: str, session_id: str, index: int) -> Path | None:
    for i, path in _stored_scans(user_id, session_id):
        if i == index:
            return path
    return None


def _identify_card(
    user_id: str,
    session_id: str,
    card: dict,
    *,
    ingest: dict,
    identifier,
    condition_on: bool,
    finish_on: bool,
) -> dict:
    """Identify one placeholder in place. Never raises -- a card that can't be
    identified comes back with ``status="error"`` so the job keeps moving."""
    from app.services.condition_estimation import estimate_condition
    from app.services.finish_estimation import available_finishes_for_card_dict, estimate_finish
    from app.services.orientation import orient_scan
    from app.services.retry import call_with_retries
    from app.services.scan_image_prep import (
        convert_heic_to_jpeg,
        save_enhanced_preview,
        save_enhanced_preview_from_image,
    )

    preview_dir = session_dir(user_id, session_id)
    preview_dir.mkdir(parents=True, exist_ok=True)

    front_path = _scan_path(user_id, session_id, card.get("ingestFront", -1))
    if front_path is None:
        logger.error("Scan for card %s in session %s is missing from disk", card.get("id"), session_id)
        card["status"] = "error"
        card["errorReason"] = "unreadable"
        return card

    back_index = card.get("ingestBack")
    back_path = _scan_path(user_id, session_id, back_index) if isinstance(back_index, int) else None

    front_path = convert_heic_to_jpeg(front_path)
    if back_path:
        back_path = convert_heic_to_jpeg(back_path)

    # Archive the raw (pre-enhancement) scans for estimator retraining under the
    # same basenames the previews use -- that pairing is how the retrainer
    # matches a stored card back to its unenhanced source.
    training_dir = _training_dir(session_id)
    training_dir.mkdir(parents=True, exist_ok=True)
    for raw_path in (front_path, back_path):
        if raw_path is None:
            continue
        try:
            shutil.copy2(raw_path, training_dir / raw_path.name)
        except OSError:
            logger.warning("Could not cache raw training scan %s", raw_path, exc_info=True)

    # Decode once and share between the enhanced preview and identification.
    try:
        front_img, _ = orient_scan(Image.open(front_path))
    except Exception:
        front_img = None

    front_dest = preview_dir / front_path.name
    if front_img is not None:
        save_enhanced_preview_from_image(front_img, front_path, front_dest)
    elif not save_enhanced_preview(front_path, front_dest):
        logger.error("Scan for card %s in session %s is not a readable image", card.get("id"), session_id)
        card["status"] = "error"
        card["errorReason"] = "unreadable"
        return card
    card["preview"] = _url(user_id, session_id, front_path.name, raw=False)

    back_img = None
    if back_path:
        try:
            back_img, _ = orient_scan(Image.open(back_path), side="back")
        except Exception:
            back_img = None
        back_dest = preview_dir / back_path.name
        if back_img is not None:
            save_enhanced_preview_from_image(back_img, back_path, back_dest)
        if back_img is not None or save_enhanced_preview(back_path, back_dest):
            card["backPreview"] = _url(user_id, session_id, back_path.name, raw=False)

    set_ids = ingest.get("setIds") or None
    game = ingest.get("game", "pokemon")

    def _attempt() -> dict:
        image = front_img if front_img is not None else Image.open(front_path).convert("RGB")
        result = identifier.identify(
            image,
            use_ocr_fallback=True,
            set_ids=set_ids,
            language=ingest.get("language", "en"),
            verify_set=ingest.get("verifySet", True),
            game=game,
        )
        return result.model_dump(mode="json")

    try:
        payload = call_with_retries(_attempt, attempts=3, base_delay=0.5, label=f"identify {front_path.name}")
    except Exception:
        logger.exception("Failed to identify %s after 3 attempts", front_path.name)
        card["status"] = "error"
        return card

    # The identifier's cardinal-rotation retry is authoritative where ingest-time
    # orientation gave up; apply it to the preview so matching and presentation
    # cannot diverge.
    correction = payload.get("orientation_correction", 0)
    transpose = {
        90: Image.Transpose.ROTATE_270,
        180: Image.Transpose.ROTATE_180,
        270: Image.Transpose.ROTATE_90,
    }
    if front_img is not None and correction in transpose:
        front_img = front_img.transpose(transpose[correction])
        save_enhanced_preview_from_image(front_img, front_path, front_dest)

    # Suggest-only estimates from the RAW scans. A failure here must never
    # demote a card that identified fine.
    if back_img is not None and condition_on:
        try:
            est = estimate_condition(back_img, game=game)
            if est is not None:
                payload["condition_estimate"] = est.model_dump(mode="json")
        except Exception:
            logger.warning("Condition estimation failed for %s", front_path.name, exc_info=True)
    if front_img is not None and finish_on:
        try:
            candidates = available_finishes_for_card_dict(payload.get("top_match", {}).get("card"))
            if candidates:
                fin = estimate_finish(front_img, candidates, game=game)
                if fin is not None:
                    payload["finish_estimate"] = fin.model_dump(mode="json")
        except Exception:
            logger.warning("Finish estimation failed for %s", front_path.name, exc_info=True)

    card["status"] = "identified"
    card["result"] = payload
    return card


# ---------------------------------------------------------------------------
# Job
# ---------------------------------------------------------------------------


def _acquire_processing_lock(deadline: float) -> bool:
    """Take the lock the scan watcher serializes batches on.

    Held per slice rather than per job: identification is CPU-bound and the
    scanner must not be starved for the length of a 500-card drop.
    """
    from app.services.scan_watcher import _processing_lock

    while not _processing_lock.acquire(timeout=1):
        if time.monotonic() >= deadline:
            return False
    return True


def _release_processing_lock() -> None:
    from app.services.scan_watcher import _processing_lock

    _processing_lock.release()


def _persist(user_id: str, session: dict, status: str | None) -> None:
    cards = session.get("cards", [])
    session["cardCount"] = len(cards)
    session["identifiedCount"] = sum(1 for c in cards if c.get("status") == "identified")
    session["updatedAt"] = datetime.now(UTC).isoformat()
    _run_sync(lambda: get_session_store().upsert_session(user_id, session, _build_summary(session), status))


def _enrich_slice(cards: list[dict]) -> None:
    card_ids = [
        c["result"]["top_match"]["card"]["id"]
        for c in cards
        if c.get("status") == "identified" and (c.get("result") or {}).get("top_match")
    ]
    if not card_ids:
        return
    try:
        from app.services.price_enrichment import enrich_cards

        enrich_cards(card_ids)
    except Exception:
        # Prices are re-read from the card DB on every session load
        # (_refresh_card_data), so a failed enrich costs freshness, not data.
        logger.warning("Price enrichment failed for an ingest slice", exc_info=True)


def _wait_for_ingest_gate() -> bool:
    """Queue behind any other drop. False if the process is going down first."""
    while not _ingest_gate.acquire(timeout=1):
        if _shutdown.is_set():
            return False
    return True


def skip_cards(user_id: str, session_id: str, card_ids: set[str]) -> None:
    with _jobs_lock:
        _skipped.setdefault((user_id, session_id), set()).update(card_ids)


def _skipped_ids(user_id: str, session_id: str) -> set[str]:
    with _jobs_lock:
        return set(_skipped.get((user_id, session_id), ()))


def record_removed_scans(ingest: dict, cards: list[dict]) -> None:
    scans = {
        card[marker] for card in cards for marker in ("ingestFront", "ingestBack") if isinstance(card.get(marker), int)
    }
    if scans:
        ingest["removedScans"] = sorted(scans | set(ingest.get("removedScans") or []))


def remove_skipped_cards(session: dict, card_ids: set[str]) -> int:
    cards = session.get("cards", [])
    removed = [c for c in cards if c.get("id") in card_ids]
    if not removed:
        return 0
    record_removed_scans(session.setdefault("ingest", {}), removed)
    session["cards"] = [c for c in cards if c.get("id") not in card_ids]
    for upload in session.get("sessions") or []:
        if isinstance(upload, dict) and isinstance(upload.get("cardIds"), list):
            upload["cardIds"] = [cid for cid in upload["cardIds"] if cid not in card_ids]
    return len(removed)


def _merge_finished(user_id: str, session_id: str, finished: list[dict]) -> bool:
    _enrich_slice(finished)
    latest = _run_sync(lambda: get_session_store().get_session(user_id, session_id))
    if latest is None:
        return False
    done = {c["id"]: c for c in finished}
    latest["cards"] = [done.get(c.get("id"), c) for c in latest.get("cards", [])]
    remove_skipped_cards(latest, _skipped_ids(user_id, session_id))
    _persist(user_id, latest, SESSION_IDENTIFYING)
    return True


def _identify_slice(user_id: str, session_id: str, batch: list[dict], work) -> bool:
    pool = ThreadPoolExecutor(max_workers=SLICE_WORKERS, thread_name_prefix="ingest")
    try:
        futures: dict[Future, str] = {pool.submit(work, card): card["id"] for card in batch}
        waiting = set(futures)
        finished: list[dict] = []
        last_persist = time.monotonic()
        while waiting:
            done, waiting = wait(waiting, timeout=1, return_when=FIRST_COMPLETED)
            finished.extend(future.result() for future in done)
            skipped = _skipped_ids(user_id, session_id)
            for future in [f for f in waiting if futures[f] in skipped]:
                future.cancel()
                waiting.discard(future)
            due = time.monotonic() - last_persist >= PERSIST_INTERVAL_SECONDS
            if finished and (due or not waiting):
                if not _merge_finished(user_id, session_id, finished):
                    return False
                finished = []
                last_persist = time.monotonic()
        return True
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _run_job(user_id: str, session_id: str) -> None:
    from app.services.identification import CardIdentifier

    identifier = CardIdentifier.get_instance()
    lock_timeouts = 0
    gated = _wait_for_ingest_gate()
    try:
        if not gated:
            logger.info("Shutting down; leaving session %s to be resumed at next boot", session_id)
            return
        while True:
            if _shutdown.is_set():
                logger.info("Shutting down; leaving session %s to be resumed at next boot", session_id)
                return
            session = _run_sync(lambda: get_session_store().get_session(user_id, session_id))
            if session is None:
                logger.info("Ingest session %s vanished; stopping job", session_id)
                return
            skipped = _skipped_ids(user_id, session_id)
            pending = [c for c in session.get("cards", []) if c.get("status") == "pending" and c["id"] not in skipped]
            if not pending:
                break

            batch = pending[:SLICE_SIZE]
            ingest = session.get("ingest") or {}

            # Read the estimator toggles once per slice rather than per card:
            # each is a settings-table read (same as the watcher does per batch).
            from app.services import finish_estimation
            from app.services.condition_estimation import estimation_enabled

            condition_on = estimation_enabled()
            finish_on = finish_estimation.estimation_enabled()

            deadline = time.monotonic() + LOCK_WAIT_SECONDS
            if not _acquire_processing_lock(deadline):
                # Contention, not a fault: the cards are still pending and the
                # next pass retries them. Only a run of these means the watcher
                # is genuinely wedged and the session should stop pretending.
                lock_timeouts += 1
                logger.warning(
                    "Could not acquire the processing lock for session %s (%d/%d)",
                    session_id,
                    lock_timeouts,
                    MAX_LOCK_TIMEOUTS,
                )
                if lock_timeouts >= MAX_LOCK_TIMEOUTS:
                    logger.error("Giving up on session %s: the processing lock never came free", session_id)
                    _run_sync(lambda: get_session_store().set_status(user_id, session_id, SESSION_FAILED))
                    return
                continue
            lock_timeouts = 0
            try:
                skipped = _skipped_ids(user_id, session_id)
                batch = [c for c in batch if c["id"] not in skipped]
                work = partial(
                    _identify_card,
                    user_id,
                    session_id,
                    ingest=ingest,
                    identifier=identifier,
                    condition_on=condition_on,
                    finish_on=finish_on,
                )
                if batch and not _identify_slice(user_id, session_id, batch, work):
                    return
            finally:
                _release_processing_lock()

        final = _run_sync(lambda: get_session_store().get_session(user_id, session_id))
        if final is not None:
            remove_skipped_cards(final, _skipped_ids(user_id, session_id))
            _persist(user_id, final, SESSION_READY)
        logger.info("Ingest finished for session %s", session_id)
    except Exception:
        logger.exception("Ingest job crashed for session %s", session_id)
        try:
            _run_sync(lambda: get_session_store().set_status(user_id, session_id, SESSION_FAILED))
        except Exception:
            logger.exception("Could not mark session %s failed", session_id)
    finally:
        if gated:
            _ingest_gate.release()
        with _jobs_lock:
            _jobs.pop((user_id, session_id), None)
            _skipped.pop((user_id, session_id), None)


def start_job(user_id: str, session_id: str) -> bool:
    """Start identifying, unless this session is already being identified.

    Returns True if a thread was started. A running job re-reads its pending
    cards each slice, so appending to an in-flight session needs no restart.
    """
    key = (user_id, session_id)
    with _jobs_lock:
        existing = _jobs.get(key)
        if existing is not None and existing.is_alive():
            return False
        thread = threading.Thread(
            target=_run_job,
            args=(user_id, session_id),
            name=f"ingest-{session_id}",
            daemon=True,
        )
        _jobs[key] = thread
    thread.start()
    return True


def is_running(user_id: str, session_id: str) -> bool:
    with _jobs_lock:
        thread = _jobs.get((user_id, session_id))
    return thread is not None and thread.is_alive()


async def resume_interrupted_jobs() -> None:
    """Restart jobs for sessions left mid-identification by a server restart.

    The session row is durable; the job is not. Must run after the hash index is
    warm, or every resumed card would race the identifier's warmup -- which also
    means this runs well after the server starts accepting requests, so it only
    considers sessions that already existed at boot. Without that cutoff it
    would "resume" a session a user has just created, find no pending cards
    because the upload is still in flight, and mark the drop finished.

    Only a resume after a *crash* costs a session part of its MAX_RESUMES
    budget. Restarts are free -- see _CLEAN_SHUTDOWN_FLAG.
    """
    store = get_session_store()
    try:
        rows = await store.list_identifying()
    except Exception:
        logger.exception("Could not list interrupted ingest sessions")
        return

    # A deliberate restart interrupted these jobs; it did not fault them.
    restarted = _take_clean_shutdown_flag()

    for row in rows:
        created_at = row.get("createdAt") or ""
        if created_at >= _BOOT_TIME:
            continue
        user_id, session_id = row["userId"], row["id"]
        session = await store.get_session(user_id, session_id)
        if session is None:
            continue
        ingest = session.setdefault("ingest", {})
        resumes = int(ingest.get("resumeCount") or 0)
        if not restarted:
            resumes += 1
            if resumes > MAX_RESUMES:
                logger.error("Session %s has crashed %d ingest jobs; marking failed", session_id, resumes - 1)
                await store.set_status(user_id, session_id, SESSION_FAILED)
                continue
            ingest["resumeCount"] = resumes
        await store.upsert_session(user_id, session, _build_summary(session), SESSION_IDENTIFYING)
        logger.info(
            "Resuming ingest for session %s (%s, crash attempts: %d)",
            session_id,
            "after a restart" if restarted else "after a crash",
            resumes,
        )
        start_job(user_id, session_id)
