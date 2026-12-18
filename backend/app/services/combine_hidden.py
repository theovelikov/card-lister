"""Hidden items persistence for combine-duplicates view."""

from __future__ import annotations

from datetime import UTC, datetime

from app.services.cache_store import JsonCacheFile

_HIDDEN_FILE = JsonCacheFile("combine_hidden.json")


def _load_hidden() -> dict[str, dict]:
    return _HIDDEN_FILE.load({}).get("hidden_ids", {})


def _save_hidden(hidden: dict[str, dict]) -> None:
    _HIDDEN_FILE.save({"hidden_ids": hidden})


def hide_combine_items(items_to_hide: list[dict]) -> int:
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
    return count


def unhide_combine_items(item_ids: list[str]) -> int:
    """Unhide items by ID. Returns count removed from hidden list."""
    hidden = _load_hidden()
    count = 0
    for item_id in item_ids:
        if item_id in hidden:
            del hidden[item_id]
            count += 1
    _save_hidden(hidden)
    return count


def get_hidden_combine_items() -> list[dict]:
    """Return list of hidden items with metadata."""
    hidden = _load_hidden()
    return [{"item_id": k, **v} for k, v in hidden.items()]


def get_hidden_combine_ids() -> set[str]:
    """Return the set of hidden item IDs for filtering."""
    return set(_load_hidden().keys())
