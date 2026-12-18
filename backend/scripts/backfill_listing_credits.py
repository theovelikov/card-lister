#!/usr/bin/env python3
"""Seed the listing-credit ledger from data we already have.

Without this the governor knows nothing until it has watched a full cycle. Three
sources make it useful on day one:

1. **Renewals** derived from the inventory cache — every active listing's 30-day
   series, walked backwards through the cycle.
2. **Relists** from ``listing_action_log``, where the auto-refresher has been
   recording its end+relist actions all along. Those are real credits (~1,750 in
   August alone) that would otherwise be invisible.
3. **The August pre-September end** manifest, so the listings ended by hand on
   2026-08-26 enter the relist queue instead of living in a JSON file.

Dry-run by default. The numbers it prints are what you compare against Seller
Hub's counter before setting the first reconcile anchor.

Usage::

    python scripts/backfill_listing_credits.py                  # dry run, current cycle
    python scripts/backfill_listing_credits.py --cycles 3 --apply
    python scripts/backfill_listing_credits.py --import-manifest --apply
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import DATA_DIR, load_persisted_settings

# The backend CLI defaults to sandbox while the running app is production, and
# the whole point here is to read the production cache.
load_persisted_settings()

from app.db import credits_db
from app.db.inventory_db.connection import init_inventory_db
from app.services.listing_credits.accounting import derive_renewals
from app.services.listing_credits.cycle import (
    cycle_bounds,
    cycle_of,
    local_date,
    utc_iso,
)
from app.services.listing_credits.settings import load_settings
from app.services.listing_credits.status import _active_items, sync_renewal_schedule

MANIFEST = DATA_DIR.parent / "data" / "ended_pre_sept_2026-08-26.json"
RELIST_WINDOW_DAYS = 90


def _previous_cycles(count: int, start_day: int) -> list[str]:
    """The current cycle and the ``count - 1`` before it, oldest first."""
    cycle = cycle_of(datetime.now(UTC), start_day=start_day)
    out = [cycle]
    for _ in range(count - 1):
        year, month = (int(p) for p in out[-1].split("-"))
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        out.append(f"{year:04d}-{month:02d}")
    return list(reversed(out))


def backfill_renewals(cycles: list[str], start_day: int, *, apply: bool) -> dict[str, int]:
    """Derive every renewal that has already fired in each cycle."""
    items, _ = _active_items()
    now = datetime.now(UTC)
    counts: dict[str, int] = {}
    for cycle in cycles:
        cycle_start, cycle_end = cycle_bounds(cycle, start_day=start_day)
        events = derive_renewals(items, cycle=cycle, cycle_start=cycle_start, now=min(now, cycle_end))
        counts[cycle] = len(events)
        if apply:
            credits_db.record_credits(events)
    return counts


def backfill_refresher_relists(cycles: list[str], start_day: int, *, apply: bool) -> dict[str, int]:
    """Recover past relists from the refresher's own action log.

    ``listing_action_log`` records the new item_id of each ``refresh`` (end +
    relist), one credit apiece. Keyed distinctly from live recording so a
    historical row can never collide with one the recorder writes.
    """
    from app.db.inventory_db import get_inventory_db

    counts: dict[str, int] = {}
    for cycle in cycles:
        cycle_start, cycle_end = cycle_bounds(cycle, start_day=start_day)
        with get_inventory_db() as conn:
            rows = conn.execute(
                "SELECT item_id, created_at FROM listing_action_log "
                "WHERE action = 'refresh' AND created_at >= ? AND created_at < ?",
                (cycle_start.isoformat(), cycle_end.isoformat()),
            ).fetchall()

        events = []
        for row in rows:
            try:
                at = datetime.fromisoformat(row["created_at"])
            except (ValueError, TypeError):
                continue
            at = at.replace(tzinfo=UTC) if at.tzinfo is None else at
            events.append(
                {
                    "cycle": cycle,
                    "occurred_at": utc_iso(at),
                    "occurred_date_pt": local_date(at),
                    "kind": "relist",
                    "item_id": row["item_id"],
                    "source": "refresher-backfill",
                    "credits": 1,
                    "dedupe_key": f"backfill_relist:{row['item_id']}:{utc_iso(at)}",
                }
            )
        counts[cycle] = len(events)
        if apply:
            credits_db.record_credits(events)
    return counts


def backfill_publishes(cycles: list[str], start_day: int, *, apply: bool) -> dict[str, int]:
    """Recover first-listing credits from each active listing's ``start_time``.

    A listing whose start date falls inside a cycle spent a credit there. The
    catch: a relist *resets* ``start_time``, so a listing the refresher relisted
    would be counted twice — once here and once from the action log. Item ids
    already claimed by :func:`backfill_refresher_relists` are therefore skipped.
    """
    items, _ = _active_items()
    counts: dict[str, int] = {}

    for cycle in cycles:
        cycle_start, cycle_end = cycle_bounds(cycle, start_day=start_day)
        claimed = {
            row["item_id"] for row in credits_db.ledger_page(cycle, kind="relist", limit=100_000) if row.get("item_id")
        }

        events = []
        for item in items:
            item_id = item.get("item_id")
            started = item.get("start_time")
            if not item_id or not started or item_id in claimed:
                continue
            try:
                at = datetime.fromisoformat(started.replace("Z", "+00:00"))
            except (ValueError, TypeError):
                continue
            if not (cycle_start <= at < cycle_end):
                continue
            events.append(
                {
                    "cycle": cycle,
                    "occurred_at": utc_iso(at),
                    "occurred_date_pt": local_date(at),
                    "kind": "publish",
                    "item_id": item_id,
                    "sku": item.get("sku") or None,
                    "source": "start-time-backfill",
                    "credits": 1,
                    "dedupe_key": f"publish:{item_id}",
                }
            )
        counts[cycle] = len(events)
        if apply:
            credits_db.record_credits(events)
    return counts


def import_ended_manifest(*, apply: bool) -> int:
    """Load the 2026-08-26 pre-September ends into the relist queue.

    The manifest holds one row per inventory copy, but a credit is spent per
    *listing* — so group by ended item_id or the count comes out ~2.7x too high.
    """
    if not MANIFEST.exists():
        print(f"  manifest not found at {MANIFEST}")
        return 0

    payload = json.loads(MANIFEST.read_text())
    rows = payload if isinstance(payload, list) else payload.get("rows", payload.get("items", []))

    by_listing: dict[str, dict] = {}
    for row in rows:
        item_id = row.get("ended_item_id") or row.get("item_id")
        if not item_id:
            continue
        entry = by_listing.setdefault(
            item_id,
            {
                "item_id": item_id,
                "ended_at": row.get("ended_at") or "2026-08-26T00:00:00+00:00",
                "ended_by": "import",
                "reason": "pre-September 2026 renewal-fee avoidance (manual)",
                "title": row.get("title"),
                "price": row.get("price"),
                "row_ids": [],
            },
        )
        row_id = row.get("db_row_id") or row.get("id")
        if row_id is not None:
            entry["row_ids"].append(row_id)

    for entry in by_listing.values():
        ended = datetime.fromisoformat(entry["ended_at"].replace("Z", "+00:00"))
        entry["relist_deadline"] = utc_iso(ended + timedelta(days=RELIST_WINDOW_DAYS))

    print(f"  {len(rows)} manifest rows → {len(by_listing)} distinct listings ({len(by_listing)} credits to relist)")
    if apply:
        return credits_db.add_pending_relists(list(by_listing.values()))
    return len(by_listing)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cycles", type=int, default=2, help="how many cycles back to seed (default 2)")
    parser.add_argument("--apply", action="store_true", help="write to the DB (default is a dry run)")
    parser.add_argument("--import-manifest", action="store_true", help="also load the August ended-listings manifest")
    args = parser.parse_args()

    init_inventory_db()
    cfg = load_settings()
    cycles = _previous_cycles(args.cycles, cfg.cycle_start_day)
    mode = "APPLY" if args.apply else "DRY RUN"

    print(f"\nListing-credit backfill · {mode} · cycles {', '.join(cycles)}\n")

    tracked = sync_renewal_schedule() if args.apply else len(_active_items()[0])
    print(f"Renewal schedule: {tracked:,} active listings")

    print("\nRenewals already fired:")
    for cycle, n in backfill_renewals(cycles, cfg.cycle_start_day, apply=args.apply).items():
        print(f"  {cycle}  {n:>7,}")

    # Relists first: they claim item_ids so the publish pass can't count a
    # relisted listing's reset start_time as a second, separate credit.
    print("\nRefresher relists recovered from the action log:")
    for cycle, n in backfill_refresher_relists(cycles, cfg.cycle_start_day, apply=args.apply).items():
        print(f"  {cycle}  {n:>7,}")

    print("\nNew listings inferred from start_time:")
    for cycle, n in backfill_publishes(cycles, cfg.cycle_start_day, apply=args.apply).items():
        print(f"  {cycle}  {n:>7,}")
    if not args.apply:
        print("  (upper bound — relists are deduped against these only once written)")

    if args.import_manifest:
        print("\nEnded-listings manifest:")
        import_ended_manifest(apply=args.apply)

    if args.apply:
        print("\nLedger totals now:")
        for cycle in cycles:
            kinds = credits_db.credits_by_kind(cycle)
            total = sum(kinds.values())
            detail = " ".join(f"{k}={v:,}" for k, v in kinds.items() if v)
            over = total - cfg.cap
            flag = f"  ⚠ {over:,} over cap" if over > 0 else ""
            print(f"  {cycle}  {total:>7,}  ({detail}){flag}")
        print("\nCompare these against Seller Hub, then set the anchor:")
        print('  POST /api/inventory/credits/reconcile  {"reported_used": <number>}')
    else:
        print("\nNothing written. Re-run with --apply once the numbers look right.")


if __name__ == "__main__":
    main()
