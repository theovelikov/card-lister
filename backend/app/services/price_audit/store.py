"""Price-audit result cache and hidden-item persistence."""

from __future__ import annotations

from datetime import UTC, datetime

from app.services.cache_store import JsonCacheFile
from app.services.ebay_inventory_cache import load_cache, sellable_items

_CACHE_FILE = JsonCacheFile("price_audit_cache.json")
_HIDDEN_FILE = JsonCacheFile("price_audit_hidden.json")

DIRECTION_GRADED_UNPRICED = "graded_unpriced"


def _save_audit_cache(result: dict) -> None:
    _CACHE_FILE.save(result)


def _recount(cached: dict, remaining: list[dict]) -> dict:
    """Replace ``items`` and recompute every summary total in place."""
    cached["items"] = remaining
    cached["total_checked"] = len(remaining)
    cached["total_flagged"] = sum(1 for i in remaining if i.get("needs_update"))
    cached["total_overpriced"] = sum(1 for i in remaining if i.get("direction") == "overpriced")
    cached["total_underpriced"] = sum(1 for i in remaining if i.get("direction") == "underpriced")
    cached["total_correct"] = sum(1 for i in remaining if i.get("direction") == "correct")
    cached["total_unmatched"] = sum(1 for i in remaining if i.get("direction") == "unknown")
    cached["total_graded"] = sum(1 for i in remaining if i.get("is_graded"))
    cached["total_graded_unpriced"] = sum(1 for i in remaining if i.get("direction") == DIRECTION_GRADED_UNPRICED)
    cached["total_difference"] = round(
        sum(abs(i.get("difference") or 0) for i in remaining if i.get("direction") == "underpriced"),
        2,
    )
    return cached


def _drop_unsellable(cached: dict) -> dict:
    """Hide audit rows whose listing has since sold/shipped/ended.

    The cached audit is loaded on page mount without re-scanning, so a card sold
    after the last scan would otherwise keep showing until the user re-scans.
    Re-filter against the *current* live cache + local-DB stock so sold/shipped
    cards disappear immediately. If the live cache is unavailable, leave the
    cached result untouched rather than blanking the view.
    """
    live = load_cache()
    if not live:
        return cached
    sellable_ids = {it.get("item_id") for it in sellable_items(live) if it.get("item_id")}
    items = cached.get("items", [])
    remaining = [i for i in items if i.get("item_id") in sellable_ids]
    if len(remaining) == len(items):
        return cached
    return _recount(cached, remaining)


def load_cached_audit() -> dict | None:
    cached = _CACHE_FILE.load()
    if cached is None:
        return None
    return _drop_unsellable(cached)


def remove_items_from_cache(item_ids: set[str]) -> None:
    cached = _CACHE_FILE.load()
    if cached is None:
        return
    remaining = [i for i in cached.get("items", []) if i.get("item_id") not in item_ids]
    _save_audit_cache(_recount(cached, remaining))


# ---------------------------------------------------------------------------
# Hidden items persistence
# ---------------------------------------------------------------------------


def _load_hidden() -> dict[str, dict]:
    return _HIDDEN_FILE.load({}).get("hidden_ids", {})


def _save_hidden(hidden: dict[str, dict]) -> None:
    _HIDDEN_FILE.save({"hidden_ids": hidden})


def hide_audit_items(items_to_hide: list[dict]) -> int:
    """Hide items by ID. Each item should have item_id and title. Returns count added."""
    hidden = _load_hidden()
    now = datetime.now(UTC).isoformat()
    count = 0
    for item in items_to_hide:
        item_id = item["item_id"]
        if item_id not in hidden:
            hidden[item_id] = {"title": item.get("title", ""), "hidden_at": now}
            count += 1
    _save_hidden(hidden)
    if count:
        remove_items_from_cache({item["item_id"] for item in items_to_hide})
    return count


def unhide_audit_items(item_ids: list[str]) -> int:
    """Unhide items by ID. Returns count removed from hidden list."""
    hidden = _load_hidden()
    count = 0
    for item_id in item_ids:
        if item_id in hidden:
            del hidden[item_id]
            count += 1
    _save_hidden(hidden)
    return count


def get_hidden_audit_items() -> list[dict]:
    """Return list of hidden items with metadata."""
    hidden = _load_hidden()
    return [{"item_id": k, **v} for k, v in hidden.items()]


def get_hidden_ids() -> set[str]:
    """Return the set of hidden item IDs for filtering."""
    return set(_load_hidden().keys())
