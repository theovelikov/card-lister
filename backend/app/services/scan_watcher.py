"""Scan Watcher – monitors a directory for new scanned card images.

When the Epson (or any) scanner saves images into subfolders of the
watched directory, this service auto-identifies the cards and persists
them as sessions in the session store.  Subfolder names become both the
session name *and* the chaos-sort locationLabel.

Architecture
------------
- Uses ``watchdog`` for native filesystem events (FSEvents/inotify).
- Per-subfolder debounce timers batch rapid file arrivals.
- Identification runs in a small ``ThreadPoolExecutor`` so the watcher
  thread is never blocked.
- Processed files are tracked in ``watcher.db`` and optionally moved
  to a ``_processed/`` subdirectory.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from PIL import Image
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from app.config import DATA_DIR, DESKTOP
from app.db import watcher_db
from app.services import finish_estimation
from app.services.condition_estimation import estimate_condition, estimation_enabled
from app.services.finish_estimation import available_finishes_for_card_dict, estimate_finish
from app.services.identification.card_back import is_card_back_file
from app.services.orientation import orient_scan
from app.services.retry import call_with_retries
from app.services.scan_image_prep import (
    SCAN_IMAGE_EXTENSIONS,
    convert_heic_to_jpeg,
    save_enhanced_preview,
    save_enhanced_preview_from_image,
)
from app.services.storage_slots import next_offset, storage_slot

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Module-level watcher registry (2 slots)
# ---------------------------------------------------------------------------

_instances: list[ScanWatcher | None] = [None, None]
_processing_lock = threading.Lock()

NUM_WATCHER_SLOTS = 2


def get_watcher(slot: int) -> ScanWatcher | None:
    return _instances[slot]


def start_watcher(
    slot: int,
    *,
    watch_dir: str,
    debounce_seconds: float = 5.0,
    mode: str = "front-back",
    language: str = "en",
    game: str = "pokemon",
    move_processed: bool = True,
    image_extensions: str = ".jpg,.jpeg,.png,.tiff,.tif,.bmp,.heic,.heif",
) -> ScanWatcher:
    if _instances[slot] and _instances[slot].is_running():
        _instances[slot].stop()
    watcher = ScanWatcher(
        slot=slot,
        watch_dir=watch_dir,
        debounce_seconds=debounce_seconds,
        mode=mode,
        language=language,
        game=game,
        move_processed=move_processed,
        image_extensions=set(ext.strip() for ext in image_extensions.split(",") if ext.strip()),
    )
    try:
        watcher.start()
    except Exception:
        watcher.stop()
        _instances[slot] = None
        raise
    _instances[slot] = watcher
    return watcher


def stop_watcher(slot: int) -> None:
    if _instances[slot]:
        _instances[slot].stop()
        _instances[slot] = None


def stop_all_watchers() -> None:
    for slot in range(NUM_WATCHER_SLOTS):
        stop_watcher(slot)


_SLUG_UNSAFE = re.compile(r"[^\w.-]+")
_URL_UNSAFE = re.compile(r"[#?%\\]")


def _legacy_folder_key(subfolder: str) -> str:
    return subfolder.lower().replace(" ", "-")


def watcher_folder_slug(subfolder: str) -> str:
    legacy = _legacy_folder_key(subfolder)
    slug = re.sub(r"-{2,}", "-", _SLUG_UNSAFE.sub("-", legacy)).strip("-.")
    if slug == legacy:
        return slug
    digest = hashlib.sha1(subfolder.encode()).hexdigest()[:6]
    return f"{slug}-{digest}" if slug else digest


def url_safe_name(name: str) -> str:
    return _URL_UNSAFE.sub("_", name)


def _permission_hint() -> str:
    if sys.platform != "darwin":
        return "Check that your user account can open this folder."
    app = "Card Lister" if DESKTOP else "the terminal/Python"
    return f"Grant {app} Files and Folders access to this folder in macOS System Settings."


_DEFAULT_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".tiff", ".tif", ".bmp", ".heic", ".heif"})


def allowed_extensions(requested: set[str] | None) -> set[str]:
    normalized = {f".{ext.strip().lower().lstrip('.')}" for ext in requested or () if ext.strip().strip(".")}
    return (normalized & SCAN_IMAGE_EXTENSIONS) or set(_DEFAULT_EXTENSIONS)


# ---------------------------------------------------------------------------
# Natural sort helper
# ---------------------------------------------------------------------------


def _natural_sort_key(p: Path):
    """Sort key that handles embedded numbers naturally."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", p.name)]


# ---------------------------------------------------------------------------
# Duplicate-name renumbering helpers
# ---------------------------------------------------------------------------

_STEM_NUMBER_RE = re.compile(r"^(.*?)(\d+)$")


def _find_max_file_number(directory: Path, extensions: set[str]) -> int:
    """Highest trailing number in any image filename in directory and its _processed/ subdir."""
    max_num = 0
    dirs_to_scan = [directory]
    processed = directory / "_processed"
    if processed.is_dir():
        dirs_to_scan.append(processed)
    for d in dirs_to_scan:
        try:
            for f in d.iterdir():
                if not f.is_file() or f.suffix.lower() not in extensions:
                    continue
                m = _STEM_NUMBER_RE.match(f.stem)
                if m:
                    max_num = max(max_num, int(m.group(2)))
        except OSError:
            pass
    return max_num


def _renumber_file(file_path: Path, next_num: int) -> Path:
    """Rename a file on disk replacing its trailing number with next_num.

    Preserves prefix and zero-padding width.  Returns the new Path.
    If the stem has no trailing number, appends _N before the extension.
    """
    stem = file_path.stem
    suffix = file_path.suffix
    m = _STEM_NUMBER_RE.match(stem)
    if m:
        prefix = m.group(1)
        old_num_str = m.group(2)
        pad_width = max(len(old_num_str), len(str(next_num)))
        new_stem = f"{prefix}{str(next_num).zfill(pad_width)}"
    else:
        prefix = None
        pad_width = 0
        new_stem = f"{stem}_{next_num}"
    new_path = file_path.with_name(f"{new_stem}{suffix}")
    while new_path.exists():
        next_num += 1
        if m:
            new_stem = f"{prefix}{str(next_num).zfill(pad_width)}"
        else:
            new_stem = f"{stem}_{next_num}"
        new_path = file_path.with_name(f"{new_stem}{suffix}")
    file_path.rename(new_path)
    return new_path


# ---------------------------------------------------------------------------
# ScanWatcher
# ---------------------------------------------------------------------------


class ScanWatcher:
    """Monitors a directory for new scanned card images and processes them."""

    def __init__(
        self,
        slot: int,
        watch_dir: str,
        debounce_seconds: float = 5.0,
        mode: str = "front-back",
        language: str = "en",
        game: str = "pokemon",
        move_processed: bool = True,
        image_extensions: set[str] | None = None,
    ):
        self._slot = slot
        self._prefix = f"w{slot}"
        self._configured_dir = Path(watch_dir)
        self._watch_dir = self._configured_dir.expanduser().resolve()
        self._debounce_seconds = debounce_seconds
        self._mode = mode
        self._language = language
        self._game = game
        self._move_processed = move_processed
        self._image_extensions = allowed_extensions(image_extensions)

        self._observer: Observer | None = None
        self._pending: dict[str, set[Path]] = {}  # subfolder -> set of paths
        # In front/back mode an odd trailing scan is a front whose back has not
        # arrived yet. Carry it into the next debounce batch instead of
        # finalizing it as a front-only card and shifting every later pair.
        self._unpaired_fronts: dict[str, Path] = {}
        self._debounce_timers: dict[str, threading.Timer] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="watcher")
        self._shutting_down = threading.Event()

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        if not self._watch_dir.is_dir():
            raise FileNotFoundError(f"Watcher directory does not exist: {self._watch_dir}")
        # os.access() can report readable on macOS even when TCC denies the
        # actual Documents folder operation. Exercise scandir before starting
        # the observer so a denied watcher never appears healthy.
        try:
            with os.scandir(self._watch_dir):
                pass
        except PermissionError as exc:
            raise PermissionError(
                f"Cannot read watcher directory '{self._configured_dir}'. {_permission_hint()}"
            ) from exc
        handler = _ScanEventHandler(self)
        self._observer = Observer()
        self._observer.schedule(handler, str(self._watch_dir), recursive=True)
        self._observer.daemon = True
        self._observer.start()
        logger.info("ScanWatcher started – watching %s", self._watch_dir)

        # Scan for existing unprocessed files so we don't miss anything
        self._pool.submit(self._initial_scan)

    def stop(self) -> None:
        logger.info("ScanWatcher stopping…")
        self._shutting_down.set()
        with self._lock:
            for timer in self._debounce_timers.values():
                timer.cancel()
            self._debounce_timers.clear()
        if self._observer:
            self._observer.stop()
            self._observer.join(timeout=5)
            self._observer = None
        self._pool.shutdown(wait=True, cancel_futures=True)
        logger.info("ScanWatcher stopped")

    def is_running(self) -> bool:
        return self._observer is not None and self._observer.is_alive()

    def get_status(self) -> dict:
        with self._lock:
            pending_count = sum(len(v) for v in self._pending.values())
            pending_subfolders = list(self._pending.keys())
        return {
            "slot": self._slot,
            "running": self.is_running(),
            "watch_directory": str(self._configured_dir),
            "mode": self._mode,
            "language": self._language,
            "game": self._game,
            "debounce_seconds": self._debounce_seconds,
            "move_processed": self._move_processed,
            "image_extensions": sorted(self._image_extensions),
            "pending_subfolders": pending_subfolders,
            "pending_file_count": pending_count,
        }

    # -- initial scan --------------------------------------------------------

    def _initial_scan(self) -> None:
        """Scan for existing unprocessed files in the watched directory."""
        try:
            found: dict[str, list[Path]] = {}
            for item in self._watch_dir.iterdir():
                if item.is_dir() and not item.is_symlink() and not item.name.startswith((".", "_")):
                    subfolder = item.name
                    raw_files = [f for f in item.iterdir() if self._accepts(f)]
                    files = self._resolve_duplicate_names(subfolder, raw_files)
                    if files:
                        found[subfolder] = sorted(files, key=_natural_sort_key)

            # Also check root-level files
            raw_root_files = [f for f in self._watch_dir.iterdir() if self._accepts(f)]
            root_files = self._resolve_duplicate_names("Unsorted", raw_root_files)
            if root_files:
                found["Unsorted"] = sorted(root_files, key=_natural_sort_key)

            for subfolder, files in sorted(found.items(), key=lambda kv: _natural_sort_key(Path(kv[0]))):
                if self._shutting_down.is_set():
                    logger.info("Initial scan aborted — watcher shutting down")
                    return
                logger.info(
                    "Initial scan: found %d unprocessed files in '%s'",
                    len(files),
                    subfolder,
                )
                self._process_subfolder_batch(subfolder, files, skip_stability=True, initial_scan=True)
                time.sleep(2.0)
        except Exception:
            logger.exception("Initial scan failed")

    def _accepts(self, path: Path) -> bool:
        if path.suffix.lower() not in self._image_extensions:
            return False
        try:
            if path.is_symlink() or not path.is_file():
                return False
            return path.resolve().is_relative_to(self._watch_dir.resolve())
        except OSError:
            return False

    # -- internal event handling ---------------------------------------------

    def _on_new_file(self, path: Path) -> None:
        """Called by the event handler when a new image file appears."""
        if not self._accepts(path):
            return
        # Determine subfolder.  Files directly in the root use "Unsorted".
        try:
            relative = path.relative_to(self._watch_dir)
        except ValueError:
            return
        parts = relative.parts
        if len(parts) < 2:
            subfolder = "Unsorted"
        else:
            subfolder = parts[0]

        # Skip files inside _processed directories
        if "_processed" in parts:
            return

        with self._lock:
            if subfolder not in self._pending:
                self._pending[subfolder] = set()
            self._pending[subfolder].add(path)

            # Reset debounce timer for this subfolder
            if subfolder in self._debounce_timers:
                self._debounce_timers[subfolder].cancel()
            timer = threading.Timer(
                self._debounce_seconds,
                self._fire_batch,
                args=(subfolder,),
            )
            timer.daemon = True
            timer.start()
            self._debounce_timers[subfolder] = timer

    def _fire_batch(self, subfolder: str) -> None:
        """Timer callback – submit the batch to the thread pool."""
        with self._lock:
            files = self._pending.pop(subfolder, set())
            self._debounce_timers.pop(subfolder, None)
        if files:
            self._pool.submit(self._process_subfolder_batch, subfolder, sorted(files, key=_natural_sort_key))

    # -- batch processing ----------------------------------------------------

    def _process_subfolder_batch(
        self,
        subfolder: str,
        files: list[Path],
        *,
        skip_stability: bool = False,
        initial_scan: bool = False,
    ) -> None:
        """Identify a batch of scanned images and save as a session."""
        try:
            self._process_batch_inner(subfolder, files, skip_stability=skip_stability, initial_scan=initial_scan)
        except Exception:
            logger.exception("Watcher batch processing failed for subfolder '%s'", subfolder)
            # errors tracked in watcher_db per-file

    def _process_batch_inner(
        self,
        subfolder: str,
        files: list[Path],
        *,
        skip_stability: bool = False,
        initial_scan: bool = False,
    ) -> None:
        if self._shutting_down.is_set():
            logger.info("Watcher shutting down, skipping batch for '%s'", subfolder)
            return

        # Poll the lock in short intervals so we can bail on shutdown
        deadline = time.monotonic() + 300
        while not _processing_lock.acquire(timeout=1):
            if self._shutting_down.is_set():
                logger.info("Watcher shutting down while waiting for lock, skipping '%s'", subfolder)
                return
            if time.monotonic() >= deadline:
                logger.warning("Could not acquire processing lock for '%s', skipping", subfolder)
                return
        try:
            self._process_batch_locked(subfolder, files, skip_stability=skip_stability, initial_scan=initial_scan)
        finally:
            _processing_lock.release()

    def _process_batch_locked(
        self,
        subfolder: str,
        files: list[Path],
        *,
        skip_stability: bool = False,
        initial_scan: bool = False,
    ) -> None:
        held_front = getattr(self, "_unpaired_fronts", {}).pop(subfolder, None)
        if held_front is not None and held_front.exists():
            files = [held_front, *files]
        files = [f for f in dict.fromkeys(files) if self._accepts(f)]

        # Filter out already-processed files; rename duplicates from scanner numbering resets
        new_files = self._resolve_duplicate_names(subfolder, files)

        if not new_files:
            logger.info("No new files to process in '%s'", subfolder)
            return

        if watcher_db.is_subfolder_consumed(f"{self._prefix}:{subfolder}"):
            logger.info(
                "Subfolder '%s' consumed — recording %d files as processed without creating session",
                subfolder,
                len(new_files),
            )
            session_id = self._session_id(subfolder)
            for f in new_files:
                try:
                    fhash = watcher_db.file_hash(f)
                    watcher_db.record_processed_file(str(f), fhash, session_id, subfolder, status="consumed")
                except FileNotFoundError:
                    pass
            return

        logger.info("Processing %d new files in '%s'", len(new_files), subfolder)

        # Wait for file write stability (skip for initial scan of existing files)
        if skip_stability:
            stable_files = [f for f in new_files if f.exists() and f.stat().st_size > 0]
        else:
            stable_files = self._wait_for_stability(new_files)
        if not stable_files:
            return

        # An odd batch usually means the last card's back has not been written
        # yet, so the trailing front waits for it. When that trailing file is
        # itself a back the imbalance came from a lost *front* instead, and
        # holding a back as if it were a front would desync the next batch too
        # — leave it for _pair_files to resync.
        if self._mode == "front-back" and len(stable_files) % 2 and not is_card_back_file(stable_files[-1]):
            trailing_front = stable_files.pop()
            self._unpaired_fronts[subfolder] = trailing_front
            logger.info(
                "Holding unpaired front '%s' in '%s' until its back arrives",
                trailing_front.name,
                subfolder,
            )
        if not stable_files:
            return

        # Pair files for front-back or treat each as front-only
        pairs = self._pair_files(stable_files, subfolder)

        # Imports deferred to avoid circular import at module load time
        from app.services.identification import CardIdentifier

        identifier = CardIdentifier.get_instance()

        now = datetime.now(UTC).isoformat()
        # Deterministic ID per subfolder — all cards from the same subfolder
        # merge into one session via upsert instead of creating duplicates.
        session_id = self._session_id(subfolder)

        # Preserve the unenhanced scans for estimator retraining.  Preview
        # images under uploads/ are normalized for display and therefore are
        # not suitable model inputs.  The cache name deliberately mirrors the
        # deterministic watcher session id consumed by estimator_training.
        training_raw_dir = DATA_DIR / "raw_cache" / f"{session_id.removeprefix(f'watcher-{self._prefix}-')}-raw"
        training_raw_dir.mkdir(parents=True, exist_ok=True)

        # Load existing session data if it exists (to merge cards)
        from app.db.session_store_db import _build_summary, _get_conn, _init_sqlite, _upsert_sqlite

        _init_sqlite()
        existing_cards: list[dict] = []
        existing_created_at = now
        conn = _get_conn()
        try:
            row = conn.execute(
                "SELECT data FROM session_store WHERE id = ? AND user_id = ?",
                (session_id, "dev-user"),
            ).fetchone()
            if row:
                import json as _json

                existing_data = _json.loads(row["data"])
                existing_cards = existing_data.get("cards", [])
                existing_created_at = existing_data.get("createdAt", now)
        finally:
            conn.close()

        position_offset = next_offset(existing_cards, subfolder)

        # Ensure upload directory exists for preview images
        uploads_folder = watcher_folder_slug(subfolder) if _URL_UNSAFE.search(subfolder) else subfolder
        uploads_dir = DATA_DIR / "uploads" / "watcher" / self._prefix / uploads_folder
        uploads_dir.mkdir(parents=True, exist_ok=True)

        cards: list[dict] = [None] * len(pairs)  # type: ignore[list-item]
        identified_count = 0
        undecodable: set[int] = set()
        id_lock = threading.Lock()
        estimate_enabled = estimation_enabled()
        finish_enabled = finish_estimation.estimation_enabled()

        def _identify_one(i: int, front_path: Path, back_path: Path | None) -> None:
            nonlocal identified_count
            if self._shutting_down.is_set():
                return
            if watcher_db.is_file_processed(str(front_path)):
                logger.info("File already processed (concurrent): %s", front_path.name)
                return
            card_id = f"watcher-{uuid4().hex[:8]}"
            # 'slot' elsewhere in this module means the watcher index (w0/w1).
            # The real number is stamped once the batch is done: a pair that gets
            # skipped or deduped here must not burn a slot number, or the
            # numbering grows holes that the next batch then reuses.
            card_slot: dict[str, Any] | None = None

            # Convert HEIC to JPEG upfront so previews render and PIL can open
            front_path = convert_heic_to_jpeg(front_path, training_raw_dir)
            if back_path:
                back_path = convert_heic_to_jpeg(back_path, training_raw_dir)

            # Archive after HEIC conversion so the cached basename matches the
            # preview URL stored on the card and remains readable by Pillow.
            for raw_path in (front_path, back_path):
                if raw_path is None:
                    continue
                cached = training_raw_dir / url_safe_name(raw_path.name)
                if cached == raw_path:
                    continue
                try:
                    shutil.copy2(raw_path, cached)
                except OSError:
                    # A cache failure must not prevent identification, but make
                    # the missing training data visible in server logs.
                    logger.warning("Could not cache raw training scan %s", raw_path, exc_info=True)

            # Decode the front image once and share it between the enhanced
            # preview and identification (a decode failure falls through to the
            # path-based preview fallback and surfaces in _attempt as today).
            try:
                front_img, _ = orient_scan(Image.open(front_path))
            except Exception:
                front_img = None

            # Copy images to uploads for preview serving (with auto-enhancement)
            front_dest = uploads_dir / url_safe_name(front_path.name)
            if front_img is not None:
                save_enhanced_preview_from_image(front_img, front_path, front_dest)
            elif not save_enhanced_preview(front_path, front_dest):
                logger.warning("Skipping %s: not a readable image", front_path.name)
                with id_lock:
                    undecodable.add(i)
                return
            front_preview = f"/uploads/watcher/{self._prefix}/{uploads_folder}/{front_dest.name}"

            # Decode the back once and share it between the enhanced preview
            # and condition estimation (which must see the RAW scan, not the
            # normalize_scan-enhanced preview copy).
            back_img = None
            back_preview = None
            if back_path:
                try:
                    back_img, _ = orient_scan(Image.open(back_path), side="back")
                except Exception:
                    back_img = None
                back_dest = uploads_dir / url_safe_name(back_path.name)
                if back_img is not None:
                    save_enhanced_preview_from_image(back_img, back_path, back_dest)
                if back_img is not None or save_enhanced_preview(back_path, back_dest):
                    back_preview = f"/uploads/watcher/{self._prefix}/{uploads_folder}/{back_dest.name}"

            def _attempt() -> dict:
                image = front_img if front_img is not None else Image.open(front_path).convert("RGB")
                result = identifier.identify(
                    image,
                    use_ocr_fallback=True,
                    language=self._language,
                    verify_set=True,
                    game=self._game,
                )
                return result.model_dump(mode="json")

            card_dict: dict
            try:
                result_payload = call_with_retries(
                    _attempt, attempts=3, base_delay=0.5, label=f"identify {front_path.name}"
                )
                # The identifier's cardinal-rotation retry is authoritative
                # where ingest-time contour/OCR orientation gives up. Apply
                # its correction to both the preview and finish-estimation
                # source so matching and presentation cannot diverge.
                correction = result_payload.get("orientation_correction", 0)
                transpose_by_clockwise_degrees = {
                    90: Image.Transpose.ROTATE_270,
                    180: Image.Transpose.ROTATE_180,
                    270: Image.Transpose.ROTATE_90,
                }
                if front_img is not None and correction in transpose_by_clockwise_degrees:
                    front_img = front_img.transpose(transpose_by_clockwise_degrees[correction])
                    save_enhanced_preview_from_image(front_img, front_path, front_dest)
                # Suggest-only condition estimate from the back scan. Runs after
                # identification succeeded; failure here must never demote the
                # card to error or trigger the identify retry loop.
                if back_img is not None and estimate_enabled:
                    try:
                        est = estimate_condition(back_img, game=self._game)
                        if est is not None:
                            result_payload["condition_estimate"] = est.model_dump(mode="json")
                    except Exception:
                        logger.warning(
                            "Condition estimation failed for %s; continuing without estimate",
                            back_path.name if back_path else front_path.name,
                            exc_info=True,
                        )
                # Suggest-only finish estimate from the SAME raw front scan.
                # Candidates come from the identified card's rarity/priced
                # variants; failure here must never demote the card.
                if front_img is not None and finish_enabled:
                    try:
                        card_data = result_payload.get("top_match", {}).get("card")
                        candidates = available_finishes_for_card_dict(card_data)
                        if candidates:
                            fin = estimate_finish(front_img, candidates, game=self._game)
                            if fin is not None:
                                result_payload["finish_estimate"] = fin.model_dump(mode="json")
                    except Exception:
                        logger.warning(
                            "Finish estimation failed for %s; continuing without estimate",
                            front_path.name,
                            exc_info=True,
                        )
                card_dict = {
                    "id": card_id,
                    "preview": front_preview,
                    "sessionId": session_id,
                    "status": "identified",
                    "result": result_payload,
                    "storage": card_slot,
                }
                with id_lock:
                    identified_count += 1
            except Exception:
                logger.exception("Failed to identify %s after 3 attempts", front_path.name)
                card_dict = {
                    "id": card_id,
                    "preview": front_preview,
                    "sessionId": session_id,
                    "status": "error",
                    "storage": card_slot,
                }
            if back_preview:
                card_dict["backPreview"] = back_preview

            cards[i] = card_dict
            logger.info(
                "Identified card %d/%d in '%s': %s → %s (%.1f%%)",
                i + 1,
                len(pairs),
                subfolder,
                front_path.name,
                card_dict.get("result", {}).get("top_match", {}).get("card", {}).get("name", "?"),
                card_dict.get("result", {}).get("top_match", {}).get("confidence", 0),
            )

        # Identify cards in parallel (fewer workers during initial scan to stay responsive)
        from concurrent.futures import ThreadPoolExecutor as _TPE

        id_workers = 2 if initial_scan else 4
        with _TPE(max_workers=id_workers, thread_name_prefix="identify") as id_pool:
            futures = [id_pool.submit(_identify_one, i, front, back) for i, (front, back) in enumerate(pairs)]
            for fut in futures:
                if self._shutting_down.is_set():
                    id_pool.shutdown(wait=False, cancel_futures=True)
                    break
                try:
                    fut.result()
                except Exception:
                    logger.exception("Unexpected error in identification worker")

        # Record processed files and move to _processed in order.
        # Skip files that were never attempted (cards[i] is None) so they get
        # retried on the next scan instead of being permanently stuck as errors.
        for i, (front, back) in enumerate(pairs):
            card_dict = cards[i]
            if card_dict is None and i not in undecodable:
                continue
            if card_dict is None:
                status = "unreadable"
            elif card_dict.get("status") == "identified":
                status = "success"
            else:
                status = "error"
            for fp in [front] + ([back] if back else []):
                try:
                    fhash = watcher_db.file_hash(fp)
                except FileNotFoundError:
                    logger.warning("File disappeared before hashing: %s", fp)
                    continue
                watcher_db.record_processed_file(
                    file_path=str(fp),
                    file_hash_val=fhash,
                    session_id=session_id,
                    subfolder=subfolder,
                    status=status,
                )
                if self._move_processed and status == "success":
                    processed_dir = fp.parent / "_processed"
                    processed_dir.mkdir(exist_ok=True)
                    dest = processed_dir / fp.name
                    try:
                        shutil.move(str(fp), str(dest))
                    except OSError as e:
                        logger.warning("Could not move %s to _processed: %s", fp.name, e)

        # Filter out cards that failed before assignment (e.g. file disappeared)
        new_cards = [c for c in cards if c is not None]

        # Merge with existing cards, deduplicating by preview URL
        existing_previews = {c["preview"] for c in existing_cards if "preview" in c}
        deduplicated_new = [c for c in new_cards if c.get("preview") not in existing_previews]
        if len(deduplicated_new) != len(new_cards):
            logger.warning(
                "Dedup removed %d duplicate cards in '%s' (had %d new, kept %d)",
                len(new_cards) - len(deduplicated_new),
                subfolder,
                len(new_cards),
                len(deduplicated_new),
            )
        # Stamp slot numbers now that the surviving set is known, in file order,
        # continuing from the highest slot the session already holds. Doing it
        # here rather than per-worker is what guarantees the numbers are dense
        # and never collide with a slot that is already on a live listing.
        for offset, card in enumerate(deduplicated_new):
            card["storage"] = storage_slot(subfolder, position_offset + offset)

        all_cards = existing_cards + deduplicated_new
        total_identified = sum(1 for c in all_cards if c.get("status") == "identified")

        # Build session data matching frontend Session interface
        session_data = {
            "id": session_id,
            "name": subfolder,
            "createdAt": existing_created_at,
            "updatedAt": now,
            "cardCount": len(all_cards),
            "identifiedCount": total_identified,
            "cards": all_cards,
            "language": self._language,
            "game": self._game,
            "sessions": [
                {
                    "id": session_id,
                    "name": subfolder,
                    "createdAt": existing_created_at,
                    "cardIds": [c["id"] for c in all_cards],
                    "mode": self._mode,
                }
            ],
            "settings": {
                "shipping_type": "Flat",
                "shipping_service": "USPSFirstClass",
                "shipping_cost": 1.0,
                "returns_accepted": True,
                "returns_within_days": 30,
                # 3000 = eBay "Near Mint" (see frontend CONDITIONS); 4000 here
                # silently listed every default-NM card as Lightly Played.
                "default_condition": "NM",
                "default_condition_id": 3000,
                "default_finish": "auto",
                "pricing_rule": "market",
                "pricing_adjustment": 0,
                "floor_price": 0.99,
                "title_template": "{name} - {set_name} ({condition}) {finish}",
            },
        }

        summary = _build_summary(session_data)
        conn = _get_conn()
        try:
            _upsert_sqlite(conn, "dev-user", session_data, summary)
            conn.commit()
        finally:
            conn.close()

        # session count tracked in watcher_db via distinct session_id
        logger.info(
            "Watcher: processed %d cards from '%s' (%d identified, %d errors)",
            len(cards),
            subfolder,
            identified_count,
            len(cards) - identified_count,
        )

    # -- helpers -------------------------------------------------------------

    def _wait_for_stability(self, files: list[Path], retries: int = 5, interval: float = 0.5) -> list[Path]:
        """Wait until file sizes stop changing (scanner finished writing)."""
        stable: list[Path] = []
        for f in files:
            if self._shutting_down.is_set():
                return stable
            for _attempt in range(retries):
                if self._shutting_down.is_set():
                    return stable
                try:
                    size1 = f.stat().st_size
                    if size1 == 0:
                        time.sleep(interval)
                        continue
                    time.sleep(interval)
                    size2 = f.stat().st_size
                    if size1 == size2:
                        stable.append(f)
                        break
                except OSError:
                    break
            else:
                # File never stabilized – still include it, identification may fail gracefully
                if f.exists():
                    stable.append(f)
        return stable

    def _pair_files(self, files: list[Path], subfolder: str = "") -> list[tuple[Path, Path | None]]:
        """Pair fronts with backs, resyncing when the scanner drops a frame.

        Pairing on position alone assumes the run is a perfect front-back
        alternation, and a single missing capture breaks that assumption for
        every card after it: one lost frame desynced a 211-card session and
        identified its last 67 cards off their backs. Checking what each image
        actually shows turns that into a one-card loss.

        Nothing is ever discarded. An image left over by a resync is emitted as
        its own front-only card, so a mis-detection costs a card an odd match
        the user can see and correct, never a scan that silently disappears.
        """
        if self._mode == "front-only":
            return [(f, None) for f in files]

        pairs: list[tuple[Path, Path | None]] = []
        i = 0
        while i < len(files):
            front = files[i]
            if is_card_back_file(front):
                # A back where a front belongs: this is the orphaned back of the
                # card before it, whose own front never arrived.
                logger.warning(
                    "Pair resync in '%s': '%s' is a card back in a front slot — "
                    "a scan was lost; emitting it alone and realigning",
                    subfolder,
                    front.name,
                )
                pairs.append((front, None))
                i += 1
                continue
            if i + 1 >= len(files):
                # A resync can leave one front over. Hold it for the next batch,
                # where its back may still be coming — unless this folder is
                # already holding one, which _process_folder stashed before
                # calling us; overwriting that would lose the earlier scan.
                if subfolder in self._unpaired_fronts:
                    pairs.append((front, None))
                else:
                    self._unpaired_fronts[subfolder] = front
                break
            back = files[i + 1]
            # A front where a back belongs means this card's back never arrived.
            # Requiring the image after it to be a back is what makes that safe:
            # "not a back" is the absence of evidence, and acting on absence
            # alone would let one detector miss — a sleeved card, a back style
            # with no template — cost a good card its back scan and desync
            # everything after it. Demanding a real back on the far side means
            # the run has to actually look shifted before anything moves.
            if not is_card_back_file(back) and i + 2 < len(files) and is_card_back_file(files[i + 2]):
                logger.warning(
                    "Pair resync in '%s': '%s' is a front in a back slot — "
                    "a scan was lost; identifying '%s' front-only and realigning",
                    subfolder,
                    back.name,
                    front.name,
                )
                pairs.append((front, None))
                i += 1
                continue
            pairs.append((front, back))
            i += 2
        return pairs

    def _session_id(self, subfolder: str) -> str:
        legacy = _legacy_folder_key(subfolder)
        slug = watcher_folder_slug(subfolder)
        if slug != legacy:
            from app.db.session_store_db import _get_conn, _init_sqlite

            legacy_id = f"watcher-{self._prefix}-{legacy}"
            _init_sqlite()
            conn = _get_conn()
            try:
                exists = conn.execute("SELECT 1 FROM session_store WHERE id = ?", (legacy_id,)).fetchone()
            finally:
                conn.close()
            if exists:
                return legacy_id
        return f"watcher-{self._prefix}-{slug}"

    def _resolve_duplicate_names(self, subfolder: str, files: list[Path]) -> list[Path]:
        """Rename files whose path is already recorded but with different content (scanner numbering reset)."""
        resolved: list[Path] = []
        max_num: int | None = None

        for f in files:
            if not f.exists():
                continue
            stored_hash = watcher_db.get_stored_hash(str(f))
            if stored_hash is None:
                resolved.append(f)
                continue

            try:
                current_hash = watcher_db.file_hash(f)
            except (FileNotFoundError, OSError):
                continue

            if current_hash == stored_hash:
                continue

            if max_num is None:
                max_num = _find_max_file_number(f.parent, self._image_extensions)

            max_num += 1
            new_path = _renumber_file(f, max_num)
            logger.info("Renamed duplicate-path file: %s → %s", f.name, new_path.name)
            resolved.append(new_path)

        return resolved


# ---------------------------------------------------------------------------
# Watchdog event handler
# ---------------------------------------------------------------------------


class _ScanEventHandler(FileSystemEventHandler):
    def __init__(self, watcher: ScanWatcher):
        super().__init__()
        self._watcher = watcher

    def on_created(self, event):
        if event.is_directory:
            return
        self._watcher._on_new_file(Path(event.src_path))

    def on_moved(self, event):
        # Some scanners write to a temp file then rename
        if event.is_directory:
            return
        self._watcher._on_new_file(Path(event.dest_path))
