"""eBay listing-credit budget governor.

The store gets a fixed number of free listings per month (11,000). A new listing,
a relist, and — overwhelmingly — a GTC listing's automatic monthly renewal each
spend one. eBay exposes no API for the remaining count, so this package
reconstructs it: a ledger of what we spent, a renewal forecast derived from the
active set, and jobs that end listings before a renewal fires when the cycle is
about to overrun.

Modules:
    cycle       billing-cycle boundaries and GTC renewal date math (pure)
    accounting  deriving past renewals and forecasting future ones (pure)
    recorder    writing credit events as the four spending primitives succeed
    status      the composed budget picture: used, forecast, headroom
    guard       the pre-flight spend gate the primitives call
"""

from __future__ import annotations

from app.services.listing_credits.accounting import (
    derive_renewals,
    forecast_renewals,
    relist_cost_in_cycle,
    renewal_aligned,
    renewals_in_cycle,
)
from app.services.listing_credits.cycle import (
    PACIFIC,
    add_months,
    cycle_bounds,
    cycle_days,
    cycle_of,
    format_ebay_ts,
    local_date,
    parse_ebay_ts,
    renewal_anchor,
)

__all__ = [
    "PACIFIC",
    "add_months",
    "cycle_bounds",
    "cycle_days",
    "cycle_of",
    "derive_renewals",
    "forecast_renewals",
    "format_ebay_ts",
    "local_date",
    "parse_ebay_ts",
    "relist_cost_in_cycle",
    "renewal_aligned",
    "renewal_anchor",
    "renewals_in_cycle",
]
