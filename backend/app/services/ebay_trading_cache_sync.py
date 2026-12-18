"""Local JSON inventory-cache sync helpers for Trading API writes.

Keep the on-disk eBay inventory cache consistent after a successful revise/end
so the UI doesn't show stale data until the next full sync.
"""

from __future__ import annotations


def _update_cache_item(
    item_id: str,
    *,
    title: str | None = None,
    price: float | None = None,
    quantity: int | None = None,
    picture_urls: list[str] | None = None,
    item_specifics: dict[str, str] | None = None,
) -> None:
    """Update a single item in the local JSON cache to stay in sync."""
    from app.services.ebay_inventory_cache import load_cache, record_cache_update, save_cache
    from app.services.ebay_inventory_cache.store import cache_write_lock

    # Journal the edit first so a full fetch running concurrently re-applies it
    # to its snapshot instead of clobbering it.
    fields: dict = {}
    if title is not None:
        fields["title"] = title
    if price is not None:
        fields["price"] = price
    if quantity is not None:
        fields["quantity"] = quantity
    if picture_urls is not None:
        fields["image_urls"] = picture_urls
    if item_specifics is not None:
        fields["aspects"] = item_specifics
    if fields:
        record_cache_update(item_id, fields)

    # Hold the write lock across load→edit→save: repairs revise dozens of
    # listings concurrently, and an interleaved save would drop this edit.
    with cache_write_lock:
        cached = load_cache()
        if not cached:
            return

        updated_sku = ""
        for item in cached.get("items", []):
            if item.get("item_id") == item_id:
                updated_sku = item.get("sku") or ""
                if title is not None:
                    item["title"] = title
                if price is not None:
                    item["price"] = price
                if quantity is not None:
                    item["quantity"] = quantity
                if picture_urls is not None:
                    item["image_urls"] = picture_urls
                    item["image_url"] = picture_urls[0] if picture_urls else ""
                if item_specifics is not None:
                    existing = item.get("aspects") or {}
                    existing.update(item_specifics)
                    item["aspects"] = existing
                break

        save_cache(cached)
    if item_specifics is not None and updated_sku:
        # Full inventory syncs hydrate aspects from a separate SKU cache. Keep
        # it in lockstep with every successful revise so sync cannot roll back
        # the change we just applied.
        from app.services.ebay_inventory_cache.enrich import update_aspects_cache

        update_aspects_cache(updated_sku, item_specifics)


def _remove_cache_item(item_id: str) -> None:
    """Remove an ended item from the local JSON cache."""
    from app.services.ebay_inventory_cache import load_cache, record_cache_removal, save_cache
    from app.services.ebay_inventory_cache.store import cache_write_lock

    # Journal first so a full fetch running concurrently can't resurrect the
    # ended listing when its snapshot is saved.
    record_cache_removal(item_id)

    with cache_write_lock:
        cached = load_cache()
        if not cached:
            return

        items = cached.get("items", [])
        cached["items"] = [it for it in items if it.get("item_id") != item_id]
        cached["metadata"]["total_items"] = len(cached["items"])
        save_cache(cached)
