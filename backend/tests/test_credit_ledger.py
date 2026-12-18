"""Ledger writes, dedupe, and how a manual reconcile composes with derived events.

Renewals are re-derived from every cache snapshot, so the same renewal is
recomputed several times a day. The whole scheme depends on those collapsing to
one row — and on a Seller Hub reconcile *replacing* the derived history rather
than stacking on top of it.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import credits_db
from app.services.listing_credits.accounting import derive_renewals
from app.services.listing_credits.cycle import cycle_bounds

FMT = "%Y-%m-%dT%H:%M:%S.000Z"


@pytest.fixture
def credits_db_path(tmp_path, monkeypatch):
    """A throwaway inventory DB with the credit tables created."""
    import app.db.inventory_db.connection as connection

    monkeypatch.setattr(connection, "INVENTORY_DB_PATH", tmp_path / "inventory.db")
    connection.init_inventory_db()
    return tmp_path / "inventory.db"


def _event(item_id: str, kind: str = "publish", *, cycle: str = "2026-10", at: str | None = None) -> dict:
    at = at or "2026-10-05T12:00:00+00:00"
    return {
        "cycle": cycle,
        "occurred_at": at,
        "occurred_date_pt": at[:10],
        "kind": kind,
        "item_id": item_id,
        "source": "test",
        "credits": 1,
        "dedupe_key": f"{kind}:{item_id}",
    }


class TestDedupe:
    def test_relist_keyed_on_the_old_id_survives_a_retry(self, credits_db_path):
        """The retry may mint a different new id; the old id is the stable key."""
        first = {**_event("new-1", "relist"), "dedupe_key": "relist:old-1"}
        retry = {**_event("new-2", "relist"), "dedupe_key": "relist:old-1"}
        credits_db.record_credits([first])
        assert credits_db.record_credits([retry]) == 0
        assert credits_db.credits_in_cycle("2026-10") == 1

    def test_derived_renewals_are_stable_across_repeated_syncs(self, credits_db_path):
        """The property the whole renewal model rests on."""
        start, _ = cycle_bounds("2026-10")
        now = datetime(2026, 10, 20, tzinfo=UTC)
        items = [
            {
                "item_id": "A",
                "start_time": datetime(2026, 6, 10, tzinfo=UTC).strftime(FMT),
                "end_time": datetime(2026, 11, 6, tzinfo=UTC).strftime(FMT),
            }
        ]
        first = credits_db.record_credits(derive_renewals(items, cycle="2026-10", cycle_start=start, now=now))
        again = credits_db.record_credits(
            derive_renewals(items, cycle="2026-10", cycle_start=start, now=now + timedelta(hours=8))
        )
        assert first >= 1
        assert again == 0

    def test_a_corrected_anchor_replaces_the_old_renewal_instead_of_adding_to_it(self, credits_db_path):
        """The 990-listing double-charge, as a test.

        Dedupe is keyed on the renewal *instant*, so when a listing's anchor moves
        the corrected boundary is a different key and lands next to the wrong one.
        Insert-only reconciliation therefore bills one renewal twice; the derivation
        has to be able to withdraw the claim it previously made.
        """
        start, _ = cycle_bounds("2026-10")
        now = datetime(2026, 10, 20, tzinfo=UTC)
        base = {"item_id": "A", "start_time": datetime(2026, 6, 10, tzinfo=UTC).strftime(FMT)}
        # A snapshot with no end_time: the anchor is projected from start_time.
        guessed = derive_renewals([base], cycle="2026-10", cycle_start=start, now=now)
        credits_db.record_credits(guessed)
        # The next sync carries eBay's own EndTime, two days off the projection.
        corrected = derive_renewals(
            [{**base, "end_time": datetime(2026, 11, 12, tzinfo=UTC).strftime(FMT)}],
            cycle="2026-10",
            cycle_start=start,
            now=now,
        )
        credits_db.record_credits(corrected)
        assert credits_db.credits_in_cycle("2026-10") == 2, "both boundaries on file"

        pruned = credits_db.prune_derived_renewals("2026-10", {e["dedupe_key"] for e in corrected}, ["A"])
        assert pruned == 1
        assert credits_db.credits_in_cycle("2026-10") == 1

    def test_pruning_leaves_real_spends_and_unseen_listings_alone(self, credits_db_path):
        """Scope guard: a partial snapshot must not erase history it can't verify."""
        start, _ = cycle_bounds("2026-10")
        now = datetime(2026, 10, 20, tzinfo=UTC)
        absent = derive_renewals(
            [
                {
                    "item_id": "gone",
                    "start_time": datetime(2026, 6, 10, tzinfo=UTC).strftime(FMT),
                    "end_time": datetime(2026, 11, 6, tzinfo=UTC).strftime(FMT),
                }
            ],
            cycle="2026-10",
            cycle_start=start,
            now=now,
        )
        credits_db.record_credits(absent)
        credits_db.record_credits([_event("A", "relist")])
        # "A" was re-derived and has no renewal this cycle; "gone" wasn't looked at.
        assert credits_db.prune_derived_renewals("2026-10", set(), ["A"]) == 0
        assert credits_db.credits_in_cycle("2026-10") == 2

    def test_a_multi_copy_listing_costs_one_credit_not_one_per_copy(self, credits_db_path):
        """The August manifest held 5,220 rows across 1,904 listings — row-keyed
        counting would have overstated the bill by 2.7x."""
        credits_db.record_credits([_event("L1", "relist") for _ in range(37)])
        assert credits_db.credits_in_cycle("2026-10") == 1


class TestBreakdowns:
    def test_by_kind_separates_the_spenders(self, credits_db_path):
        credits_db.record_credits(
            [_event("A", "publish"), _event("B", "relist"), _event("C", "renewal"), _event("D", "renewal")]
        )
        assert credits_db.credits_by_kind("2026-10") == {"publish": 1, "relist": 1, "create": 0, "renewal": 2}

    def test_by_source_isolates_the_refresher_sub_budget(self, credits_db_path):
        credits_db.record_credits(
            [
                {**_event("A", "relist"), "source": "refresher"},
                {**_event("B", "relist"), "source": "bulk_publish"},
            ]
        )
        assert credits_db.credits_for_source("2026-10", "refresher") == 1

    def test_by_day_feeds_the_burn_down(self, credits_db_path):
        credits_db.record_credits(
            [
                {**_event("A"), "occurred_date_pt": "2026-10-01"},
                {**_event("B"), "occurred_date_pt": "2026-10-01"},
                {**_event("C"), "occurred_date_pt": "2026-10-02"},
            ]
        )
        by_day = {r["date"]: r["credits"] for r in credits_db.credits_by_day("2026-10")}
        assert by_day == {"2026-10-01": 2, "2026-10-02": 1}


class TestReconcileAnchor:
    """An anchor replaces the derived count; it never adds to it."""

    def test_anchor_supersedes_everything_recorded_before_it(self, credits_db_path):
        past = (datetime.now(UTC) - timedelta(hours=2)).isoformat(timespec="microseconds")
        credits_db.record_credits([_event(f"A{n}", at=past) for n in range(5)])
        credits_db.set_reconcile_anchor("2026-10", 4000)
        anchor = credits_db.latest_reconcile_anchor("2026-10")
        after = credits_db.credits_in_cycle("2026-10", after=anchor["as_of"])
        assert anchor["reported"] == 4000
        assert after == 0  # the 5 pre-anchor events are inside eBay's own number

    def test_events_after_the_anchor_add_on_top(self, credits_db_path):
        credits_db.set_reconcile_anchor("2026-10", 4000)
        anchor = credits_db.latest_reconcile_anchor("2026-10")
        future = (datetime.now(UTC) + timedelta(hours=1)).isoformat(timespec="microseconds")
        credits_db.record_credits([_event("later", at=future)])
        assert credits_db.credits_in_cycle("2026-10", after=anchor["as_of"]) == 1

    def test_a_backdated_late_event_is_excluded(self, credits_db_path):
        """A renewal detected now whose boundary was hours ago is already billed."""
        credits_db.set_reconcile_anchor("2026-10", 4000)
        anchor = credits_db.latest_reconcile_anchor("2026-10")
        stale = (datetime.now(UTC) - timedelta(hours=6)).isoformat(timespec="microseconds")
        credits_db.record_credits([_event("backdated", "renewal", at=stale)])
        assert credits_db.credits_in_cycle("2026-10", after=anchor["as_of"]) == 0

    def test_a_second_anchor_replaces_the_first(self, credits_db_path):
        credits_db.set_reconcile_anchor("2026-10", 4000)
        credits_db.set_reconcile_anchor("2026-10", 4500, note="checked again")
        anchor = credits_db.latest_reconcile_anchor("2026-10")
        assert anchor["reported"] == 4500
        assert anchor["note"] == "checked again"


class TestPendingRelistQueue:
    def _row(self, item_id: str, deadline: str) -> dict:
        return {
            "item_id": item_id,
            "ended_at": "2026-10-05T00:00:00+00:00",
            "ended_by": "credit_guard",
            "row_ids": [1, 2, 3],
            "relist_deadline": deadline,
            "price": 3.0,
        }

    def test_queueing_the_same_listing_twice_is_idempotent(self, credits_db_path):
        credits_db.add_pending_relists([self._row("A", "2027-01-01T00:00:00.000Z")])
        assert credits_db.add_pending_relists([self._row("A", "2027-01-01T00:00:00.000Z")]) == 0

    def test_marking_relisted_takes_it_out_of_the_queue(self, credits_db_path):
        credits_db.add_pending_relists([self._row("A", "2027-01-01T00:00:00.000Z")])
        credits_db.mark_relisted("A", "new-1")
        assert credits_db.pending_relists() == []
        assert credits_db.pending_relist_counts() == {"relisted": 1}

    def test_rows_past_the_ninety_day_window_expire(self, credits_db_path):
        credits_db.add_pending_relists(
            [self._row("stale", "2026-01-01T00:00:00.000Z"), self._row("fresh", "2027-01-01T00:00:00.000Z")]
        )
        expired = credits_db.expire_pending_relists("2026-10-05T00:00:00.000Z")
        assert expired == 1
        assert [r["item_id"] for r in credits_db.pending_relists()] == ["fresh"]

    def test_a_failed_attempt_leaves_it_queued(self, credits_db_path):
        credits_db.add_pending_relists([self._row("A", "2027-01-01T00:00:00.000Z")])
        credits_db.mark_relist_failed("A", "eBay said no")
        rows = credits_db.pending_relists()
        assert rows[0]["attempts"] == 1
        assert rows[0]["last_error"] == "eBay said no"

    @pytest.mark.asyncio
    async def test_orphan_import_queues_rows_without_marking_them_ended(self, credits_db_path):
        from app.db.inventory_db import add_location, get_locations_for_item
        from app.routers.inventory.credits import QueueOrphanRelistsRequest, import_orphan_relists

        add_location(ebay_item_id="ended-1", storage_location="Box-1", title="Pikachu")
        with patch(
            "app.services.integrity_audit.load_repair_preview",
            return_value={"unmatched": [{"ebay_item_id": "ended-1"}]},
        ):
            result = await import_orphan_relists(QueueOrphanRelistsRequest(item_ids=["ended-1", "missing"]))

        assert result["queued"] == 1
        assert result["skipped"] == 1
        assert credits_db.pending_relists()[0]["row_ids"] == [get_locations_for_item("ended-1")[0]["id"]]
        assert get_locations_for_item("ended-1")[0]["status"] == "available"


class TestTimestampFormat:
    """Ledger timestamps are string-compared, so every writer must agree.

    ``'Z'`` sorts after ``'+00:00'``, so mixing the eBay wire format with Python's
    isoformat would place a renewal on the wrong side of a reconcile anchor.
    """

    def test_derived_renewals_use_the_same_format_as_the_anchor(self, credits_db_path):
        start, _ = cycle_bounds("2026-10")
        now = datetime(2026, 10, 20, tzinfo=UTC)
        items = [
            {
                "item_id": "A",
                "start_time": datetime(2026, 6, 10, tzinfo=UTC).strftime(FMT),
                "end_time": datetime(2026, 11, 6, tzinfo=UTC).strftime(FMT),
            }
        ]
        events = derive_renewals(items, cycle="2026-10", cycle_start=start, now=now)
        anchor = credits_db.set_reconcile_anchor("2026-10", 1)
        assert events[0]["occurred_at"].endswith("+00:00")
        assert anchor["as_of"].endswith("+00:00")


class TestFeeLine:
    def test_renewals_still_due_today_count_toward_the_fee_line(self, credits_db_path):
        from app.services.listing_credits.status import _burn_down, _fee_line

        credits_db.record_credits(
            [
                {**_event("spent", "renewal", cycle="2026-11", at="2026-11-14T20:00:00+00:00"), "credits": 10471},
                {**_event("today", "renewal", cycle="2026-11", at="2026-11-15T09:00:00+00:00"), "credits": 70},
            ]
        )
        forecast = {"2026-11-15": 499, "2026-11-16": 102, "2026-11-17": 249, "2026-11-18": 53}
        now = datetime(2026, 11, 15, 10, 52, tzinfo=UTC)

        burn_down = _burn_down("2026-11", forecast, now)

        assert burn_down[-1]["cumulative"] == 10471 + 70 + 499 + 102 + 249 + 53
        assert _fee_line(burn_down, 10900) == "2026-11-15"
