"""Cycle boundary math — the likeliest place for this feature to be quietly wrong.

eBay stamps timestamps in UTC; the allotment resets on a Pacific calendar
boundary whose UTC offset moves with DST. Getting that wrong misfiles a day's
worth of spend into the neighbouring cycle without anything looking broken.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.listing_credits.cycle import (
    cycle_bounds,
    cycle_days,
    cycle_of,
    renewal_anchor,
)


class TestCycleOf:
    def test_utc_instant_before_pacific_midnight_belongs_to_previous_cycle(self):
        # 05:00Z on Oct 1 is 22:00 Sept 30 in Pacific.
        assert cycle_of(datetime(2026, 10, 1, 5, tzinfo=UTC)) == "2026-09"

    def test_custom_start_day_shifts_the_boundary(self):
        # With a billing anniversary on the 16th, Oct 10th is still the Sept cycle.
        assert cycle_of(datetime(2026, 10, 10, 20, tzinfo=UTC), start_day=16) == "2026-09"
        assert cycle_of(datetime(2026, 10, 20, 20, tzinfo=UTC), start_day=16) == "2026-10"


class TestCycleBounds:
    def test_cycle_spanning_the_fall_back_has_mismatched_offsets(self):
        # November starts in PDT and ends in PST, so the bounds differ by an hour
        # of offset — the case a hardcoded offset gets wrong.
        start, end = cycle_bounds("2026-11")
        assert start == datetime(2026, 11, 1, 7, tzinfo=UTC)
        assert end == datetime(2026, 12, 1, 8, tzinfo=UTC)
        assert cycle_days("2026-11") == 30

    def test_cycle_spanning_the_spring_forward_is_still_whole_days(self):
        assert cycle_days("2027-03") == 31


class TestRenewalAnchor:
    NOW = datetime(2026, 8, 27, tzinfo=UTC)

    def test_falls_back_to_projecting_from_start_time(self):
        # No end_time (a cache written before EndTime was captured). The fallback
        # steps in whole months, matching what eBay's own EndTime would have said —
        # a 30-day step landed on Aug 31 and made the ledger charge that listing
        # twice once the real anchor arrived.
        anchor = renewal_anchor("2026-08-01T07:00:00.000Z", None, self.NOW)
        assert anchor == datetime(2026, 9, 1, 7, tzinfo=UTC)

    def test_projection_skips_renewals_that_already_happened(self):
        # Listed 171 days ago: five renewals have already fired.
        start = self.NOW - timedelta(days=171)
        anchor = renewal_anchor(start.strftime("%Y-%m-%dT%H:%M:%S.000Z"), None, self.NOW)
        assert anchor is not None
        assert 0 < (anchor - self.NOW).days <= 30

    def test_stale_end_time_in_the_past_is_ignored(self):
        anchor = renewal_anchor("2026-08-01T07:00:00.000Z", "2026-08-10T07:00:00.000Z", self.NOW)
        assert anchor is not None
        assert anchor > self.NOW

    def test_returns_none_without_usable_timestamps(self):
        assert renewal_anchor(None, None, self.NOW) is None
        assert renewal_anchor("not-a-date", "", self.NOW) is None
