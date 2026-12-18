"""Cache file storage: load/save/invalidate the inventory cache on disk."""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from app.config import DATA_DIR, settings
from app.services.cache_store import JsonCacheFile

logger = logging.getLogger(__name__)

CACHE_STALE_SECONDS = 3600


# ---------------------------------------------------------------------------
# Cache file path
# ---------------------------------------------------------------------------


def _cache_file() -> Path:
    env = "sandbox" if settings.ebay_use_sandbox else "production"
    # Under pytest, use a separate file. Tests that exercise a cache write
    # without stubbing the path otherwise land on the *real* cache: a suite run
    # replaced the live 8k-listing production cache with a one-item fixture,
    # which reads downstream as "nothing is listed" — thousands of false orphans,
    # and only a full eBay re-sync (10 minutes, subject to the daily call limit)
    # puts it back. Same path for reads and writes, so save→load tests still work.
    if "PYTEST_CURRENT_TEST" in os.environ:
        return DATA_DIR / f"ebay_inventory_cache_{env}.pytest.json"
    return DATA_DIR / f"ebay_inventory_cache_{env}.json"


# ---------------------------------------------------------------------------
# Load / staleness
# ---------------------------------------------------------------------------

_mem_cache: dict | None = None
_mem_cache_mtime: float = 0.0

# Serializes read-modify-write cycles on the cache file. Repairs, publishes and
# post-sale reconciles all run concurrently (asyncio.gather + to_thread), and
# each one loads the cache, edits one item and saves the whole file back. Without
# this lock a save landing between another writer's load and save silently drops
# that writer's edit — the repaired quantity never sticks and the same mismatch
# resurfaces on the next run.
cache_write_lock = threading.RLock()


def load_cache() -> dict | None:
    """Load the cached inventory data from disk (with in-memory mtime cache)."""
    global _mem_cache, _mem_cache_mtime
    path = _cache_file()
    if not path.exists():
        _mem_cache = None
        _mem_cache_mtime = 0.0
        return None
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    if _mem_cache is not None and mtime == _mem_cache_mtime:
        return _mem_cache
    data = JsonCacheFile(path).load()
    if data is None:
        return None
    _mem_cache = data
    _mem_cache_mtime = mtime
    return data


def invalidate_cache_memory() -> None:
    """Clear in-memory cache (call after writing new cache to disk)."""
    global _mem_cache, _mem_cache_mtime
    _mem_cache = None
    _mem_cache_mtime = 0.0


def save_cache(data: dict) -> None:
    """Write the inventory cache to disk and drop the in-memory copy."""
    JsonCacheFile(_cache_file(), indent=2).save(data)
    invalidate_cache_memory()


# ---------------------------------------------------------------------------
# Mutation journal — protects mid-fetch cache edits from snapshot clobbering
# ---------------------------------------------------------------------------
#
# A full GetSellerList fetch takes minutes. Refreshes that land while it runs
# edit the cache on disk (remove the ended listing, inject its replacement);
# saving the fetch snapshot verbatim would resurrect the ended listings, whose
# pages were fetched before they ended (the 2026-07-12 ghost-relist incident).
# The journal records identity mutations so the snapshot can be reconciled
# against them just before saving. In-process state is enough: the fetch and
# every cache mutation run in the same server process.

_MUTATION_JOURNAL_TTL_SECONDS = 2 * 3600
_removed_ids: dict[str, float] = {}
_injected_items: dict[str, tuple[float, dict]] = {}
_updated_fields: dict[str, tuple[float, dict]] = {}


def _gc_mutation_journal() -> None:
    cutoff = time.time() - _MUTATION_JOURNAL_TTL_SECONDS
    for iid in [i for i, ts in _removed_ids.items() if ts < cutoff]:
        del _removed_ids[iid]
    for iid in [i for i, (ts, _) in _injected_items.items() if ts < cutoff]:
        del _injected_items[iid]
    for iid in [i for i, (ts, _) in _updated_fields.items() if ts < cutoff]:
        del _updated_fields[iid]


def record_cache_removal(item_id: str) -> None:
    """Journal an item removed from the cache (its listing was ended)."""
    _gc_mutation_journal()
    _removed_ids[item_id] = time.time()


def record_cache_update(item_id: str, fields: dict) -> None:
    """Journal a field-level cache edit (revise: price/quantity/title/images/aspects).

    Without this, a revise that lands while a full fetch is in flight is
    clobbered by the snapshot save — the eBay side keeps the new value but the
    cache reverts to the pre-revise one, surfacing later as a phantom qty/price
    mismatch in the repair audit.
    """
    _gc_mutation_journal()
    ts = time.time()
    prev = _updated_fields.get(item_id)
    merged = {**prev[1], **fields} if prev else dict(fields)
    _updated_fields[item_id] = (ts, merged)


def reconcile_snapshot(snapshot: dict, fetch_started_at: float) -> dict:
    """Re-apply cache mutations made while a full fetch was in flight.

    Items removed after the fetch started are dropped from the snapshot (their
    pages were fetched before the listing ended, so the snapshot would
    resurrect them); items injected after the fetch started are merged in
    unless the fetch already saw them — the snapshot's copy wins then, since
    eBay's data is richer than the locally-built entry.
    """
    items = snapshot.get("items", [])
    removed = {iid for iid, ts in _removed_ids.items() if ts > fetch_started_at}
    if removed:
        kept = [it for it in items if it.get("item_id") not in removed]
        if len(kept) != len(items):
            logger.info("Reconciled snapshot: dropped %d listing(s) ended during the fetch", len(items) - len(kept))
        items = kept

    present = {it.get("item_id") for it in items}
    merged = 0
    for iid, (ts, entry) in _injected_items.items():
        if ts > fetch_started_at and iid not in present and iid not in removed:
            items.append(entry)
            merged += 1
    if merged:
        logger.info("Reconciled snapshot: merged %d listing(s) published during the fetch", merged)

    # Re-apply field-level edits (revises) that landed mid-fetch: the snapshot's
    # copy of those items predates the revise, while eBay already has the new
    # values. Same merge semantics as _update_cache_item.
    reapplied = 0
    by_id = {it.get("item_id"): it for it in items}
    for iid, (ts, fields) in _updated_fields.items():
        item = by_id.get(iid)
        if ts <= fetch_started_at or item is None:
            continue
        for key, value in fields.items():
            if key == "aspects":
                existing = item.get("aspects") or {}
                existing.update(value)
                item["aspects"] = existing
            elif key == "image_urls":
                item["image_urls"] = value
                item["image_url"] = value[0] if value else ""
            else:
                item[key] = value
        reapplied += 1
    if reapplied:
        logger.info("Reconciled snapshot: re-applied %d revise(s) made during the fetch", reapplied)

    snapshot["items"] = items
    snapshot["metadata"]["total_items"] = len(items)
    return snapshot


def cache_age_seconds() -> float | None:
    cached = load_cache()
    if not cached:
        return None
    fetched_at = cached.get("metadata", {}).get("fetched_at", 0)
    return time.time() - fetched_at


def is_cache_stale() -> bool:
    age = cache_age_seconds()
    return age is None or age > CACHE_STALE_SECONDS


def inject_published_items(new_items: list[dict]) -> None:
    """Merge newly published items into the existing cache.

    Each item should have: item_id, sku, title, price, quantity, image_url, aspects, category_id.
    Updates existing items (by item_id) or appends new ones.
    """
    if not new_items:
        return

    with cache_write_lock:
        cached = load_cache()
        if not cached:
            # No cache yet — create a minimal one
            cached = {"metadata": {"fetched_at": time.time(), "total_items": 0}, "items": []}

        existing_ids = {it["item_id"]: i for i, it in enumerate(cached["items"]) if it.get("item_id")}

        _gc_mutation_journal()
        for item in new_items:
            item_id = item.get("item_id", "")
            if not item_id:
                continue
            if item_id in existing_ids:
                # Update existing entry (e.g. quantity changed)
                idx = existing_ids[item_id]
                cached["items"][idx].update(item)
            else:
                cached["items"].append(item)
            # Journal the injection so a full fetch running concurrently doesn't
            # lose this listing when its snapshot is saved.
            _injected_items[item_id] = (time.time(), item)

        cached["metadata"]["total_items"] = len(cached["items"])

        save_cache(cached)
    logger.info("Injected %d items into cache (total: %d)", len(new_items), len(cached["items"]))


def clear_cache() -> None:
    path = _cache_file()
    if path.exists():
        path.unlink()
    invalidate_cache_memory()
