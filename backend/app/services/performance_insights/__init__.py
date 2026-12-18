"""Store insights — slow-day analytics, inventory aging, pricing rollup, and
the actionable recommendations they drive.

Everything here is computed from data already on disk (orders, the inventory
cache, ``listing_metrics_daily``, the cached price audit) and rides the
Performance dashboard payload assembled in ``portfolio_analytics``.

All order timestamps are converted to the seller's timezone before any
day-of-week bucketing — UTC weekday math shifts US-evening sales into the next
day and skews the whole "slow weekday" analysis.

Split into submodules:
- ``common``: seller timezone, localized sold items, listing ages, audit map
- ``analytics``: slow-day profile, WoW deltas, aging, rollup, sold-vs-market, ads
- ``recommendations``: the ranked slow-day action list
"""

from __future__ import annotations

# refactor-shim: re-export every name the old single-module performance_insights
# exposed (including underscore-prefixed helpers) so existing imports and
# unittest.mock patch targets keep working unchanged. This is the permanent
# public API of the package.
from app.services.performance_insights.analytics import (  # noqa: F401
    _AGING_BUCKETS,
    PREMIUM_MIN_MARKET,
    PREMIUM_MIN_SAMPLE,
    PREMIUM_SIGNAL_PCT,
    PRICING_ROLLUP_STALE_HOURS,
    SLOW_DAY_INDEX,
    _delta_pct,
    _median,
    ad_listing_roi,
    ad_performance,
    inventory_aging,
    pricing_rollup,
    relist_check,
    sales_cadence,
    slow_day_insights,
    sold_vs_market,
    wow_deltas,
)
from app.services.performance_insights.common import (  # noqa: F401
    DEAD_STOCK_AGE_DAYS,
    DEAD_STOCK_MAX_VIEWS_30D,
    DEAD_STOCK_MAX_WATCHERS,
    DEFAULT_SELLER_TZ,
    DOW_NAMES,
    SELLER_TZ_KEY,
    _audit_target_map,
    _listing_age_days,
    _local_sold_items,
    seller_tz,
)
from app.services.performance_insights.events import (  # noqa: F401
    MASS_ACTION_THRESHOLD,
    SYNC_GAP_MIN_DAYS,
    events_feed,
)
from app.services.performance_insights.recommendations import (  # noqa: F401
    _ad_boost_candidates,
    _slowest_day_phrase,
    slow_day_recommendations,
)
from app.services.performance_insights.slump import (  # noqa: F401
    SLUMP_DROP_PCT,
    SLUMP_MIN_DAYS,
    detect_slumps,
)
