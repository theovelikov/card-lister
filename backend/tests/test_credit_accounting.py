"""Renewal derivation and forecasting.

The load-bearing property is that a single snapshot reconstructs a whole cycle:
renewals already fired and renewals still due both fall out of the same monthly
series, so a skipped sync loses nothing and a repeated sync double-counts nothing.

The series is monthly, not 30-day: eBay renews a GTC listing on its start
day-of-month, which is what ``ListingDetails/EndTime`` reports.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.listing_credits.accounting import (
    derive_renewals,
    forecast_renewals,
    relist_cost_in_cycle,
    renewal_aligned,
    renewals_in_cycle,
)
from app.services.listing_credits.cycle import add_months, cycle_bounds


def _item(item_id: str, start: datetime, end: datetime | None = None, **extra) -> dict:
    fmt = "%Y-%m-%dT%H:%M:%S.000Z"
    return {
        "item_id": item_id,
        "start_time": start.strftime(fmt),
        "end_time": end.strftime(fmt) if end else None,
        **extra,
    }


class TestRenewalsInCycle:
    """Monthly renewal against a monthly cycle: one credit per listing, every month."""

    def test_a_thirty_one_day_cycle_still_costs_one(self):
        # The old 30-day model billed this listing twice — Oct 1 and Oct 31 —
        # and that phantom second renewal is what shrank the catalogue.
        start, end = cycle_bounds("2026-10")
        anchor = datetime(2026, 10, 1, 12, tzinfo=UTC)
        assert renewals_in_cycle(anchor, start, end) == 1

    def test_february_costs_one_like_every_other_month(self):
        # And the same model *under*-counted here: 28 days never reaches a
        # 30-day boundary, so a whole month of renewals went unbilled.
        start, end = cycle_bounds("2027-02")
        assert renewals_in_cycle(datetime(2027, 2, 15, tzinfo=UTC), start, end) == 1

    def test_month_end_anchor_clamps_into_a_short_month(self):
        """A Jan-31 listing renews Feb 28 — once, not zero times and not twice."""
        start, end = cycle_bounds("2027-02")
        assert renewals_in_cycle(datetime(2027, 3, 31, 12, tzinfo=UTC), start, end) == 1

    def test_listing_published_mid_cycle_has_no_earlier_renewals(self):
        start, end = cycle_bounds("2026-10")
        published = datetime(2026, 10, 25, tzinfo=UTC)
        anchor = add_months(published, 1)  # first renewal falls in November
        assert renewals_in_cycle(anchor, start, end, start_time=published) == 0

    def test_missing_anchor_costs_nothing(self):
        start, end = cycle_bounds("2026-09")
        assert renewals_in_cycle(None, start, end) == 0

    def test_matches_a_brute_force_walk(self):
        """Closed-form vs. an explicit loop, across a spread of anchors."""
        start, end = cycle_bounds("2026-10")
        for offset_hours in range(0, 31 * 24, 7):
            anchor = start + timedelta(hours=offset_hours)
            brute = 0
            step = -13
            while add_months(anchor, step) < end:
                boundary = add_months(anchor, step)
                if boundary >= start:
                    brute += 1
                step += 1
            assert renewals_in_cycle(anchor, start, end) == brute, offset_hours


class TestDeriveRenewals:
    NOW = datetime(2026, 9, 20, tzinfo=UTC)

    def test_ignores_boundaries_before_the_listing_existed(self):
        start, _ = cycle_bounds("2026-09")
        published = datetime(2026, 9, 15, tzinfo=UTC)
        items = [_item("A", published, add_months(published, 1))]
        assert derive_renewals(items, cycle="2026-09", cycle_start=start, now=self.NOW) == []

    def test_skips_rows_without_an_item_id(self):
        start, _ = cycle_bounds("2026-09")
        items = [{"item_id": "", "start_time": "2026-06-10T00:00:00.000Z"}]
        assert derive_renewals(items, cycle="2026-09", cycle_start=start, now=self.NOW) == []


class TestForecastRenewals:
    NOW = datetime(2026, 10, 5, tzinfo=UTC)

    def test_remaining_excludes_renewals_already_fired(self):
        start, end = cycle_bounds("2026-10")
        items = [
            _item("spent", datetime(2026, 9, 1, 12, tzinfo=UTC), datetime(2026, 10, 1, 12, tzinfo=UTC)),
            _item("due", datetime(2026, 9, 20, tzinfo=UTC), datetime(2026, 10, 20, tzinfo=UTC)),
        ]
        out = forecast_renewals(items, cycle_start=start, cycle_end=end, now=self.NOW)
        assert out["total"] == 2
        assert out["remaining"] == 1  # Oct 1 already happened; Oct 20 has not

    def test_excluded_listings_do_not_contribute(self):
        start, end = cycle_bounds("2026-10")
        items = [_item("held", datetime(2026, 9, 20, tzinfo=UTC), datetime(2026, 10, 20, tzinfo=UTC))]
        out = forecast_renewals(items, cycle_start=start, cycle_end=end, now=self.NOW, exclude_ids={"held"})
        assert out["total"] == 0

    def test_grouped_by_pacific_date_for_the_burn_down(self):
        start, end = cycle_bounds("2026-10")
        # 20:00 UTC is still Oct 20 in Pacific; midnight UTC would be Oct 19.
        renews = datetime(2026, 10, 20, 20, tzinfo=UTC)
        items = [_item(f"i{n}", add_months(renews, -1), renews) for n in range(3)]
        out = forecast_renewals(items, cycle_start=start, cycle_end=end, now=self.NOW)
        assert out["by_date"]["2026-10-20"] == 3

    def test_burn_down_buckets_use_pacific_not_utc_days(self):
        start, end = cycle_bounds("2026-10")
        # Midnight UTC on Oct 20 is 17:00 Oct 19 in Pacific — the cycle's own clock.
        renews = datetime(2026, 10, 20, tzinfo=UTC)
        items = [_item("a", add_months(renews, -1), renews)]
        out = forecast_renewals(items, cycle_start=start, cycle_end=end, now=self.NOW)
        assert list(out["by_date"]) == ["2026-10-19"]


class TestRelistCost:
    """A relist inside a cycle renews in the next one, so it costs one credit."""

    def test_day_one_of_a_thirty_one_day_cycle_costs_one(self):
        # Under the 30-day model this was 2, which is why the relist job still
        # refuses to run on day one of a long month. That rule is now redundant.
        _, end = cycle_bounds("2026-10")
        assert relist_cost_in_cycle(datetime(2026, 10, 1, 12, tzinfo=UTC), end) == 1

    def test_a_relist_after_the_cycle_ends_costs_one(self):
        _, end = cycle_bounds("2026-10")
        assert relist_cost_in_cycle(end + timedelta(days=3), end) == 1


class TestRenewalAligned:
    NOW = datetime(2026, 9, 20, tzinfo=UTC)

    def test_true_at_the_boundary_where_the_relist_is_free(self):
        item = _item("A", datetime(2026, 8, 21, tzinfo=UTC), self.NOW + timedelta(hours=6))
        assert renewal_aligned(item, self.NOW) is True

    def test_false_mid_cycle_where_a_relist_wastes_a_credit(self):
        item = _item("A", datetime(2026, 9, 10, tzinfo=UTC), self.NOW + timedelta(days=20))
        assert renewal_aligned(item, self.NOW) is False

    def test_false_without_usable_timestamps(self):
        assert renewal_aligned({"item_id": "A"}, self.NOW) is False
