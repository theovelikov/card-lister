"""Dead-stock suggestion logic: no-op drop guard + signal-driven lever routing.

These are pure functions over a listing dict, so no cache/metrics fixtures are
needed. Regression target: the aging panel used to suggest "Drop to $X" at the
price a card was already listed at, and forced a price drop even on cards that
are dead from invisibility (no views) rather than overpricing.
"""

from __future__ import annotations

import pytest

from app.services.portfolio_analytics import (
    _dead_stock_remediation,
    _suggested_drop_price,
)


@pytest.mark.parametrize(
    "price,expected",
    [
        (None, None),
        (0.99, None),  # already at the floor — no real drop exists
        (1.99, None),  # 10% rounds back to $1.99 (the screenshot bug)
        (2.99, None),  # 10% rounds back to $2.99
        (9.99, 8.99),  # genuine drop
    ],
)
def test_suggested_drop_price_never_a_noop(price, expected):
    assert _suggested_drop_price(price) == expected


def test_suggested_drop_price_always_below_current():
    # Prices high enough that a 10% markdown clears the next charm step.
    for price in (9.99, 24.99, 25.00, 100.0):
        sp = _suggested_drop_price(price)
        assert sp is not None and sp < price


def test_dead_stock_routes_near_market_to_reindex():
    # Invisible & stale but priced at market — visibility problem, not price.
    row = {"price": 1.99, "price_target": 1.95}
    action, sp, detail = _dead_stock_remediation(row)
    assert action == "reindex"
    assert sp is None
    assert "Re-index" in detail


def test_dead_stock_routes_no_target_to_reindex():
    # No market anchor at all — don't guess a price drop.
    row = {"price": 2.99, "price_target": None}
    action, sp, _ = _dead_stock_remediation(row)
    assert action == "reindex"
    assert sp is None


def test_dead_stock_routes_overpriced_to_market_drop():
    # Meaningfully over market (~67%) — a real, market-anchored drop.
    row = {"price": 10.0, "price_target": 6.0}
    action, sp, detail = _dead_stock_remediation(row)
    assert action == "drop_price"
    assert sp == 6.0
    assert detail == "Drop to $6.00 (≈67% over market)"


def test_dead_stock_ignores_trivially_over_market():
    # 2% over market isn't worth a reprice — refresh visibility instead.
    row = {"price": 5.10, "price_target": 5.0}
    action, sp, _ = _dead_stock_remediation(row)
    assert action == "reindex"
    assert sp is None
