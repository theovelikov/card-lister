"""Listing Health: analyze eBay listings for optimization opportunities."""

# refactor-shim: re-export every name the old single-module listing_health
# exposed so existing imports keep working unchanged.

from __future__ import annotations

from app.services.ebay_inventory_cache import load_cache
from app.services.ebay_trading_api import revise_listing
from app.services.grading import is_graded
from app.services.listing_health.audit import (
    _CACHE_FILE,
    HEALTH_CACHE_VERSION,
    _load_card,
    _load_price_audit_map,
    _save_health_cache,
    load_cached_health,
    run_health_audit,
)
from app.services.listing_health.repair import (
    apply_fixes,
    apply_price_drops,
    generate_fix_preview,
    reindex_listings,
)
from app.services.listing_health.scoring import (
    _FLUFF_RE,
    ALL_ASPECTS,
    DIAGNOSIS_ACTION,
    PERF_BENCHMARKS,
    RECOMMENDED_ASPECTS,
    REQUIRED_ASPECTS,
    _detect_title_fluff,
    _is_graded_listing,
    _score_age,
    _score_photos,
    _score_price,
    _score_specifics,
    _score_title,
    benchmarks_for,
    classify_diagnosis,
    compute_health_score,
    compute_performance_score,
    resolve_display_condition,
)

__all__ = [
    "ALL_ASPECTS",
    "DIAGNOSIS_ACTION",
    "HEALTH_CACHE_VERSION",
    "PERF_BENCHMARKS",
    "RECOMMENDED_ASPECTS",
    "REQUIRED_ASPECTS",
    "_CACHE_FILE",
    "_FLUFF_RE",
    "_detect_title_fluff",
    "_is_graded_listing",
    "_load_card",
    "_load_price_audit_map",
    "_save_health_cache",
    "_score_age",
    "_score_photos",
    "_score_price",
    "_score_specifics",
    "_score_title",
    "apply_fixes",
    "apply_price_drops",
    "benchmarks_for",
    "classify_diagnosis",
    "compute_health_score",
    "compute_performance_score",
    "generate_fix_preview",
    "is_graded",
    "load_cache",
    "load_cached_health",
    "reindex_listings",
    "resolve_display_condition",
    "revise_listing",
    "run_health_audit",
]
