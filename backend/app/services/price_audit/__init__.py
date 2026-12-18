"""
Price audit: compare eBay listing prices against TCG market prices.

Cross-references the eBay inventory cache with the card database to
identify listings whose prices have drifted from the current market.
Target formula: floor(tcg_market + 1.31) + 0.99

Split into submodules:
- ``store``: audit result cache and hidden-item persistence
- ``pricing``: target-price math and variant market-price resolution
- ``graded``: graded-slab comp pricing via eBay Browse active listings
- ``audit``: the run_price_audit pipeline
"""

from __future__ import annotations

# refactor-shim: re-export every name the old single-module price_audit
# exposed (including underscore-prefixed helpers) so existing imports and
# unittest.mock patch targets keep working unchanged. This is the permanent
# public API of the package.
from app.services.price_audit.audit import run_price_audit  # noqa: F401
from app.services.price_audit.graded import (  # noqa: F401
    GRADED_ACTIVE_SOLD_FACTOR,
    GRADED_COMP_CONCURRENCY,
    MIN_GRADED_ACTIVE,
    GradedJob,
    _build_graded_query,
    _comp_entry_from_result,
    _gather_graded_comps,
    _graded_cache_key,
    _load_graded_price_cache,
    _save_graded_price_cache,
)
from app.services.price_audit.pricing import (  # noqa: F401
    _get_variant_market_price,
    _load_pricing_settings,
    _tcgplayer_url_for_product,
    compute_target_price,
    condition_adjusted_price,
)
from app.services.price_audit.store import (  # noqa: F401
    DIRECTION_GRADED_UNPRICED,
    _load_hidden,
    _save_audit_cache,
    _save_hidden,
    get_hidden_audit_items,
    get_hidden_ids,
    hide_audit_items,
    load_cached_audit,
    remove_items_from_cache,
    unhide_audit_items,
)
