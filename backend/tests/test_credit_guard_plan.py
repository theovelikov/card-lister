"""Which listings the guard picks to end, and which it must never touch.

The selection rule is the part most likely to be got wrong from intuition: age is
a poor proxy for renewal proximity (a 171-day-old listing has renewed five times
and is no closer to renewing than a 20-day-old one), and among listings renewing
in the same window the *young* ones are the cheap ones to drop.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.listing_credits.cycle import add_months, cycle_bounds, local_date, parse_ebay_ts
from app.services.listing_credits.guard_job import plan_ends
from app.services.listing_credits.relist_job import plan_relists
from app.services.listing_credits.settings import CreditSettings

FMT = "%Y-%m-%dT%H:%M:%S.000Z"
NOW = datetime(2026, 10, 5, tzinfo=UTC)


def _status(projected_total: int, cycle: str = "2026-10", cap: int = 11000) -> dict:
    start, end = cycle_bounds(cycle)
    return {
        "cycle": cycle,
        "cycle_start": start.isoformat(),
        "cycle_end": end.isoformat(),
        "cap": cap,
        "projected_total": projected_total,
        "projected_renewals_total": projected_total,
    }


def _candidate(
    item_id: str,
    *,
    age_days: float,
    now: datetime = NOW,
    sold: int = 0,
    price: float = 2.0,
    views: int = 0,
    watchers: int = 0,
) -> dict:
    """A listing_renewal row whose renewal date is derived from its start date.

    Renewals are not free-standing dates — they land on the listing's own monthly
    series off ``start_time``. Deriving ``end_time`` here keeps every fixture
    internally consistent, which a hand-written pair silently would not be.
    """
    start = now - timedelta(days=age_days)
    step = 1
    while add_months(start, step) <= now:
        step += 1
    renews = add_months(start, step)
    return {
        "item_id": item_id,
        "start_time": start.strftime(FMT),
        "end_time": renews.strftime(FMT),
        "quantity_sold": sold,
        "price": price,
        "title": f"Card {item_id}",
        # Stamped on by ``attach_engagement`` before the plan is built.
        "views": views,
        "watchers": watchers,
    }


class TestPlanEnds:
    def test_no_op_when_the_projection_is_under_target(self):
        plan = plan_ends(
            status=_status(10_000),
            candidates=[_candidate("a", age_days=5)],
            settings=CreditSettings(),
            now=NOW,
        )
        assert plan["targets"] == []
        assert plan["deficit"] == 0

    def test_ends_enough_to_clear_the_target(self):
        cfg = CreditSettings(cap=11000, reserve=100)
        candidates = [_candidate(f"i{n}", age_days=29.8) for n in range(20)]
        plan = plan_ends(status=_status(11_050), candidates=candidates, settings=cfg, now=NOW)
        # Need to shed 11050 - (11000 - 100) = 150... capped by candidates available.
        assert plan["deficit"] == 150
        assert plan["credits_saved"] == len(plan["targets"])
        assert plan["shortfall"] == 150 - plan["credits_saved"]

    def test_no_listing_ever_saves_two_credits_in_a_thirty_one_day_cycle(self):
        """Renewal and cycle are both monthly, so one listing is worth one credit.

        The guard used to rank "double-renewers" first and charge the cycle twice
        for them. They never existed: that was a 30-day series walked across a
        31-day month, and acting on it shed listings to save credits eBay was
        never going to bill.
        """
        early = datetime(2026, 10, 1, 8, tzinfo=UTC)  # just after the cycle opens
        cfg = CreditSettings(cap=11000, reserve=0)
        candidates = [_candidate(f"i{n}", age_days=n, now=early) for n in range(31)]
        plan = plan_ends(status=_status(11_100), candidates=candidates, settings=cfg, now=early)
        assert plan["selected"], "expected the guard to shed something"
        assert {t["renewals_saved"] for t in plan["selected"]} == {1}

    def test_ending_after_the_renewal_has_fired_saves_nothing(self):
        """The reason the guard acts on the projection rather than the counter.

        The credit is spent at the boundary; ending the listing afterwards forfeits
        the visibility and recovers nothing until the *next* cycle.
        """
        early = datetime(2026, 10, 1, 8, tzinfo=UTC)
        cfg = CreditSettings(cap=11000, reserve=0)
        item = _candidate("x", age_days=29.9, now=early)  # renews Oct 2
        early_plan = plan_ends(status=_status(11_002), candidates=[item], settings=cfg, now=early)
        late_plan = plan_ends(
            status=_status(11_002), candidates=[item], settings=cfg, now=datetime(2026, 10, 15, tzinfo=UTC)
        )
        assert len(early_plan["selected"]) == 1
        assert late_plan["selected"] == []

    def test_youngest_first_among_equal_renewal_savings(self):
        """Both renew on the same day despite a 90-day age gap — age is not a
        proxy for renewal proximity, so it only breaks ties."""
        cfg = CreditSettings(cap=11000, reserve=0)
        old = _candidate("old", age_days=117)  # listed in June, renewed 3 times
        young = _candidate("young", age_days=25)
        assert old["end_time"] == young["end_time"]
        plan = plan_ends(status=_status(11_002), candidates=[old, young], settings=cfg, now=NOW)
        assert [t["item_id"] for t in plan["selected"]] == ["young", "old"]

    def test_lowest_views_first_among_untouched_stock(self):
        """Views rank the dead stock; age only splits listings tied on traffic."""
        cfg = CreditSettings(cap=11000, reserve=0)
        candidates = [
            _candidate("busy", age_days=25, views=400),
            _candidate("quiet", age_days=25, views=3),
            _candidate("never-seen", age_days=117, views=0),
        ]
        plan = plan_ends(status=_status(11_003), candidates=candidates, settings=cfg, now=NOW)
        assert [t["item_id"] for t in plan["selected"]] == ["never-seen", "quiet", "busy"]

    def test_untouched_stock_is_exhausted_before_anything_watched_or_sold(self):
        """The rule that matters: a watcher or a sale outranks every traffic number.

        The 400-view listing has nobody watching it, so it still goes before the
        zero-view listing someone is watching — and both go before a listing that
        has actually sold a copy.
        """
        cfg = CreditSettings(cap=11000, reserve=0)
        candidates = [
            _candidate("sold-one", age_days=25, sold=1),
            _candidate("watched", age_days=25, watchers=1),
            _candidate("busy", age_days=25, views=400),
        ]
        plan = plan_ends(status=_status(11_003), candidates=candidates, settings=cfg, now=NOW)
        assert [t["item_id"] for t in plan["selected"]] == ["busy", "watched", "sold-one"]
        assert plan["target_engagement"] == {"untouched": 0, "viewed": 1, "watched": 1, "sold": 1}

    def test_a_watched_listing_is_left_alone_when_dead_stock_covers_the_deficit(self):
        cfg = CreditSettings(cap=11000, reserve=0)
        candidates = [
            _candidate("watched", age_days=25, watchers=4),
            _candidate("dead", age_days=25),
        ]
        plan = plan_ends(status=_status(11_001), candidates=candidates, settings=cfg, now=NOW)
        assert [t["item_id"] for t in plan["selected"]] == ["dead"]
        assert plan["target_engagement"] == {"untouched": 1, "viewed": 0, "watched": 0, "sold": 0}

    def test_a_selling_listing_is_ended_only_once_unsold_stock_runs_out(self):
        """Sales order the list; they never block it. A renewal past the fee line
        bills whatever the listing has sold, so the guard sheds it last, not never."""
        cfg = CreditSettings(cap=11000, reserve=0)
        candidates = [_candidate("selling", age_days=29, sold=2), _candidate("dead", age_days=29)]
        one = plan_ends(status=_status(11_001), candidates=candidates, settings=cfg, now=NOW)
        assert [t["item_id"] for t in one["selected"]] == ["dead"]
        both = plan_ends(status=_status(11_002), candidates=candidates, settings=cfg, now=NOW)
        assert [t["item_id"] for t in both["selected"]] == ["dead", "selling"]

    def test_skips_listings_whose_renewals_fall_outside_the_cycle(self):
        """Ending these would lose the listing and save nothing.

        A listing published today renews in 30 days — past the end of a cycle
        with 27 days left, so it costs this cycle nothing either way.
        """
        cfg = CreditSettings(cap=11000, reserve=0)
        next_cycle = _candidate("later", age_days=0)  # renews Nov 4, cycle ends Nov 1
        plan = plan_ends(status=_status(11_050), candidates=[next_cycle], settings=cfg, now=NOW)
        assert plan["targets"] == []
        assert plan["skipped"]["no_renewal_left"] == 1

    def test_respects_max_ends_per_run(self):
        cfg = CreditSettings(cap=11000, reserve=0, max_ends_per_run=3)
        candidates = [_candidate(f"i{n}", age_days=29.8 - n * 0.01) for n in range(20)]
        plan = plan_ends(status=_status(11_100), candidates=candidates, settings=cfg, now=NOW)
        assert len(plan["targets"]) == 3
        assert plan["shortfall"] == 97

    def test_already_queued_listings_are_not_ended_twice(self):
        cfg = CreditSettings(cap=11000, reserve=0)
        candidates = [_candidate("held", age_days=29)]
        plan = plan_ends(status=_status(11_050), candidates=candidates, settings=cfg, now=NOW, protected_ids={"held"})
        assert plan["targets"] == []
        assert plan["skipped"]["protected"] == 1


class TestEndsJustBeforeRenewal:
    """A chosen listing stays live until its renewal is hours away.

    Its last renewal already paid for the month, so ending it a week early throws
    that week away and saves the same one credit. On 2026-10-01 the guard ended
    1,000 listings renewing Oct 19-22 — three weeks of paid visibility each.
    """

    def test_a_chosen_listing_renewing_next_week_is_not_ended_yet(self):
        cfg = CreditSettings(cap=11000, reserve=0)
        candidate = _candidate("dead", age_days=23)  # renews in ~7 days
        plan = plan_ends(status=_status(11_001), candidates=[candidate], settings=cfg, now=NOW)
        assert [t["item_id"] for t in plan["selected"]] == ["dead"]
        assert plan["targets"] == []
        assert plan["waiting"] == 1
        assert plan["shortfall"] == 0

        renews = parse_ebay_ts(candidate["end_time"])
        due = plan_ends(status=_status(11_001), candidates=[candidate], settings=cfg, now=renews - timedelta(hours=6))
        assert [t["item_id"] for t in due["targets"]] == ["dead"]

    def test_waiting_listings_still_hold_their_place_in_the_shed_order(self):
        """A busy listing renewing tonight is not ended just because it is due:
        the dead listing renewing next week already covers the deficit."""
        cfg = CreditSettings(cap=11000, reserve=0)
        candidates = [_candidate("busy-tonight", age_days=29.8, views=400), _candidate("dead-next-week", age_days=23)]
        plan = plan_ends(status=_status(11_001), candidates=candidates, settings=cfg, now=NOW)
        assert plan["targets"] == []
        assert [t["item_id"] for t in plan["selected"]] == ["dead-next-week"]


class TestFeeLineGate:
    """Nothing is ended while its renewal is still inside the free allotment.

    A cycle's projection goes over on day one, so without this gate the guard
    sheds from the first tick of the month — costing weeks of visibility to save
    credits that were never going to be billed. The overage has to come out of
    the renewals landing *after* the free credits run out.
    """

    def test_a_renewal_inside_the_free_allotment_is_left_alone(self):
        cfg = CreditSettings(cap=11000, reserve=0)
        # Renews tomorrow; the allotment does not run out until the 25th.
        plan = plan_ends(
            status=_status(11_500),
            candidates=[_candidate("early", age_days=29)],
            settings=cfg,
            now=NOW,
            fee_line_date="2026-10-25",
        )
        assert plan["targets"] == []
        assert plan["skipped"]["before_fee_line"] == 1
        assert plan["shed_from"] == "2026-10-24"

    def test_the_lead_day_opens_shedding_one_day_early(self):
        # The fee line is a Pacific date, because that is the axis the burn-down
        # and eBay's own billing day are drawn on — so the candidate's renewal
        # instant is compared in Pacific too, not UTC.
        candidate = _candidate("eve", age_days=11)
        assert local_date(parse_ebay_ts(candidate["end_time"])) == "2026-10-23"

        held = plan_ends(
            status=_status(11_500),
            candidates=[candidate],
            settings=CreditSettings(cap=11000, reserve=0, guard_fee_line_lead_days=0),
            now=NOW,
            fee_line_date="2026-10-24",
        )
        assert held["targets"] == []

        opened = plan_ends(
            status=_status(11_500),
            candidates=[candidate],
            settings=CreditSettings(cap=11000, reserve=0, guard_fee_line_lead_days=1),
            now=NOW,
            fee_line_date="2026-10-24",
        )
        assert [t["item_id"] for t in opened["selected"]] == ["eve"]


class TestCycleValve:
    """``max_ends_per_cycle`` bounds the guard's blast radius across a whole cycle.

    The per-run valve alone does not: the guard ticks every three hours, so eight
    full runs a day can shed thousands without ever tripping it.
    """

    def test_the_cycle_budget_caps_a_run_below_the_per_run_valve(self):
        cfg = CreditSettings(cap=11000, reserve=0, max_ends_per_run=400, max_ends_per_cycle=2000)
        candidates = [_candidate(f"i{n}", age_days=29.8) for n in range(50)]
        plan = plan_ends(
            status=_status(11_500),
            candidates=candidates,
            settings=cfg,
            now=NOW,
            ends_left_in_cycle=10,
        )
        assert len(plan["targets"]) == 10
        assert plan["skipped"]["over_valve"] == 40

    def test_an_exhausted_cycle_budget_ends_nothing(self):
        cfg = CreditSettings(cap=11000, reserve=0)
        plan = plan_ends(
            status=_status(11_500),
            candidates=[_candidate("a", age_days=29.8)],
            settings=cfg,
            now=NOW,
            ends_left_in_cycle=0,
        )
        assert plan["targets"] == []
        assert plan["shortfall"] == 500


class TestPlanRelists:
    def _queue(self, n: int, price: float = 5.0) -> list[dict]:
        return [
            {
                "item_id": f"q{i}",
                "ended_at": f"2026-09-{i + 1:02d}T00:00:00+00:00",
                "price": price + i,
                "relist_deadline": "2026-12-01T00:00:00.000Z",
                "row_ids": [i],
            }
            for i in range(n)
        ]

    def test_day_one_of_a_thirty_one_day_cycle_is_safe(self):
        """A relist on the 1st renews on the 1st of *next* month — one credit.

        Under the 30-day model this cost 2 and the job held until day 2, which
        stalled the restore queue for a day every long month for nothing.
        """
        status = _status(10_000)
        plan = plan_relists(
            status=status,
            queue=self._queue(5),
            settings=CreditSettings(relist_start_day=2),
            now=datetime(2026, 10, 1, 12, tzinfo=UTC),
        )
        assert plan["cost_each"] == 1
        assert len(plan["targets"]) > 0
        assert plan["reason"] is None

    def test_relists_nothing_when_the_cycle_has_no_headroom(self):
        plan = plan_relists(
            status=_status(11_295),
            queue=self._queue(50),
            settings=CreditSettings(reserve=100),
            now=NOW,
        )
        assert plan["targets"] == []
        assert "no headroom" in plan["reason"]

    def test_paces_within_the_remaining_days(self):
        plan = plan_relists(
            status=_status(9_000),
            queue=self._queue(400),
            settings=CreditSettings(reserve=0, max_relists_per_run=1000),
            now=NOW,
        )
        # 2000 affordable over ~27 remaining days — spread, not dumped.
        assert 0 < len(plan["targets"]) <= 150

    def test_value_order_relists_the_dearest_first(self):
        plan = plan_relists(
            status=_status(10_900),
            queue=self._queue(5),
            settings=CreditSettings(reserve=0, relist_order="value"),
            now=NOW,
        )
        prices = [t["price"] for t in plan["targets"]]
        assert prices == sorted(prices, reverse=True)

    def test_fifo_order_relists_the_longest_dark_first(self):
        plan = plan_relists(
            status=_status(10_900),
            queue=self._queue(5),
            settings=CreditSettings(reserve=0, relist_order="fifo"),
            now=NOW,
        )
        ended = [t["ended_at"] for t in plan["targets"]]
        assert ended == sorted(ended)

    def test_front_load_takes_the_whole_queue_past_the_projection(self):
        """ignore_budget spends past the cap on purpose — the guard sheds it later."""
        plan = plan_relists(
            status=_status(10_900),
            queue=self._queue(400),
            settings=CreditSettings(reserve=100, max_relists_per_run=150),
            now=NOW,
            ignore_budget=True,
        )
        assert len(plan["targets"]) == 400
        assert plan["ignore_budget"] is True
        # 10,900 projected + 400 relists against a 10,900 target.
        assert "400 credits past the target" in plan["reason"]

    def test_front_load_honours_an_explicit_limit(self):
        plan = plan_relists(
            status=_status(10_900),
            queue=self._queue(400),
            settings=CreditSettings(reserve=100),
            now=NOW,
            ignore_budget=True,
            limit=250,
        )
        assert len(plan["targets"]) == 250

    def test_listings_near_the_ninety_day_deadline_jump_the_queue(self):
        queue = self._queue(3, price=1.0)
        # The cheapest listing is the one expiring within 14 days, so value order
        # alone would relist it last.
        queue[0]["relist_deadline"] = "2026-10-10T00:00:00.000Z"
        plan = plan_relists(
            status=_status(10_900),
            queue=queue,
            settings=CreditSettings(reserve=0, relist_order="value"),
            now=NOW,
        )
        assert [t["item_id"] for t in plan["targets"]] == ["q0", "q2", "q1"]
