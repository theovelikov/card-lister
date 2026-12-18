"""
eBay inventory cache: fetch ALL active listings and persist to disk.

Uses the Trading API (GetSellerList) to retrieve every active listing
regardless of how it was created (Inventory API, File Exchange, web).
Writes a JSON cache file alongside the other eBay data files in DATA_DIR.

Analysis (duplicates, broken titles) lives in ebay_cache_analysis.py.
ReviseItem / Trading API helpers live in ebay_trading_api.py.

Split into submodules:
- ``store``: cache file load/save/invalidate and staleness helpers
- ``fetch``: GetSellerList XML building/parsing and the fetch-and-cache loop
- ``enrich``: card-DB enrichment and persistent condition/aspects caches
- ``active_set``: the authoritative "which listings are active" ID set
"""

from __future__ import annotations

# refactor-shim: expose every name the old single-module ebay_inventory_cache
# exposed (including underscore-prefixed helpers) so existing imports keep
# working unchanged. Forwarding is dynamic (module-level __getattr__, PEP 562)
# rather than static re-exports so that unittest.mock patches applied to a
# submodule attribute (e.g. ``...ebay_inventory_cache.store._cache_file``) are
# also seen by consumers that lazily import the name from this package.
from app.services.ebay_inventory_cache import active_set, enrich, fetch, store

_SUBMODULES = (store, fetch, enrich, active_set)


def __getattr__(name: str):
    for _mod in _SUBMODULES:
        try:
            return getattr(_mod, name)
        except AttributeError:
            continue
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
