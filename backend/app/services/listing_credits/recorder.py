"""Recording credit spends as they happen, and gating them before they do.

Four functions actually spend a listing credit, and there is no chokepoint above
them:

* ``_publish_offer``            (Inventory API publish)
* ``_bulk_publish_offers``      (Inventory API bulk publish)
* ``relist_item``               (Trading RelistFixedPriceItem)
* ``add_fixed_price_item``      (Trading AddFixedPriceItem)

Instrumenting *those* rather than the routers is deliberate: it covers all six
publishing endpoints and the three scripts that import the services directly, and
there is no way to add a seventh caller that slips past.

Two rules make the ledger trustworthy:

1. **Record only on confirmed success**, keyed on the id eBay actually returned.
   Several call sites retry, so a failed-then-succeeded publish must not count
   twice — and a success eBay reported through a transport error must not be
   invented. A missing listing id means *unknown*, not zero.
2. **Never let recording break a publish.** The ledger is bookkeeping; a sqlite
   hiccup must not fail a listing that already went live on eBay.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextvars import ContextVar
from datetime import UTC, datetime

from app.db import credits_db
from app.services import dev_mode
from app.services.listing_credits.cycle import cycle_of, local_date, utc_iso
from app.services.listing_credits.settings import CreditSettings, load_settings

logger = logging.getLogger(__name__)

#: Set by a caller that has explicitly chosen to spend past the cap (a ``force``
#: flag on an endpoint). Scoped to the current task, so it can't leak across
#: concurrent requests the way a module-level flag would.
_override: ContextVar[bool] = ContextVar("listing_credit_override", default=False)


class CreditCapExceeded(RuntimeError):
    """Raised when a spend would push the cycle past its hard ceiling."""

    def __init__(self, need: int, headroom: int, cycle: str):
        self.need = need
        self.headroom = headroom
        self.cycle = cycle
        super().__init__(
            f"eBay listing credit cap reached for {cycle}: need {need}, {max(0, headroom)} left. "
            "Raise the cap or overage allowance in Listing Credits settings to continue."
        )


@contextlib.contextmanager
def credit_override():
    """Allow spends past the cap inside this block (an explicit ``force``)."""
    token = _override.set(True)
    try:
        yield
    finally:
        _override.reset(token)


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------


def _event(kind: str, *, item_id: str | None, dedupe_key: str, source: str, sku: str | None, detail: dict | None):
    now = datetime.now(UTC)
    cfg = load_settings()
    return {
        "cycle": cycle_of(now, start_day=cfg.cycle_start_day),
        "occurred_at": utc_iso(now),
        "occurred_date_pt": local_date(now),
        "kind": kind,
        "item_id": item_id,
        "sku": sku,
        "source": source,
        "credits": 1,
        "dedupe_key": dedupe_key,
        "detail": detail,
    }


def record_spend_sync(events: list[dict]) -> int:
    """Write credit events, swallowing failures — bookkeeping must never break a publish."""
    if not events:
        return 0
    try:
        return credits_db.record_credits(events)
    except Exception:
        logger.exception("Failed to record %d listing-credit events", len(events))
        return 0


async def record_publish(listing_id: str | None, *, source: str, sku: str | None = None) -> None:
    """Record one Inventory-API publish.

    Keyed on the listing id eBay minted. Republishing an already-published offer
    returns the same id and costs nothing, so the key collapses it; a retry that
    mints a *different* id genuinely cost two credits and correctly writes two rows.
    """
    if not listing_id:
        return
    event = _event(
        "publish",
        item_id=listing_id,
        dedupe_key=f"publish:{listing_id}",
        source=source,
        sku=sku,
        detail=None,
    )
    await asyncio.to_thread(record_spend_sync, [event])


async def record_publishes(entries: list[tuple[str, str | None]], *, source: str) -> None:
    """Record a batch of successful bulk publishes as ``(listing_id, sku)`` pairs."""
    events = [
        _event("publish", item_id=lid, dedupe_key=f"publish:{lid}", source=source, sku=sku, detail=None)
        for lid, sku in entries
        if lid
    ]
    if events:
        await asyncio.to_thread(record_spend_sync, events)


async def record_relist(old_item_id: str, new_item_id: str | None, *, source: str) -> None:
    """Record a Trading relist.

    Keyed on the **old** id, not the new one: RelistFixedPriceItem only succeeds
    against an ended listing, so a given old id can be relisted successfully
    exactly once. That also survives ``relist_item``'s fallback of returning the
    old id when the response carries no ItemID, and neutralises the known
    double-relist race.
    """
    if not old_item_id:
        return
    event = _event(
        "relist",
        item_id=new_item_id or old_item_id,
        dedupe_key=f"relist:{old_item_id}",
        source=source,
        sku=None,
        detail={"old_item_id": old_item_id, "new_item_id": new_item_id},
    )
    await asyncio.to_thread(record_spend_sync, [event])


async def record_create(item_id: str | None, *, source: str, sku: str | None = None) -> None:
    """Record a Trading AddFixedPriceItem (a genuinely new listing)."""
    if not item_id:
        return
    event = _event("create", item_id=item_id, dedupe_key=f"create:{item_id}", source=source, sku=sku, detail=None)
    await asyncio.to_thread(record_spend_sync, [event])


# ---------------------------------------------------------------------------
# Gating
# ---------------------------------------------------------------------------


def _headroom_sync(cfg: CreditSettings) -> tuple[int, str]:
    """Credits left before the hard ceiling, and the cycle they belong to.

    Reads the ledger directly rather than the full ``credit_status`` — this runs
    on the publish path, so it must stay a single indexed COUNT.
    """
    now = datetime.now(UTC)
    cycle = cycle_of(now, start_day=cfg.cycle_start_day)
    anchor = credits_db.latest_reconcile_anchor(cycle)
    if anchor:
        used = anchor["reported"] + credits_db.credits_in_cycle(cycle, after=anchor["as_of"])
    else:
        used = credits_db.credits_in_cycle(cycle)
    ceiling = cfg.cap + cfg.overage_allowance - cfg.hard_margin
    return ceiling - used, cycle


def enforcing(cfg: CreditSettings) -> bool:
    return cfg.enforcement_enabled and dev_mode.is_enabled()


async def budget_headroom() -> int:
    """Credits still spendable this cycle before the hard ceiling."""
    cfg = await asyncio.to_thread(load_settings)
    headroom, _ = await asyncio.to_thread(_headroom_sync, cfg)
    return headroom


async def spend_gate(n: int = 1, *, purpose: str) -> None:
    """Raise :class:`CreditCapExceeded` if spending ``n`` credits would breach the cap.

    Disabled entirely when ``enforcement_enabled`` is off, and bypassed inside a
    :func:`credit_override` block.
    """
    if _override.get():
        return
    cfg = await asyncio.to_thread(load_settings)
    if not enforcing(cfg):
        return
    headroom, cycle = await asyncio.to_thread(_headroom_sync, cfg)
    if n > headroom:
        logger.warning("Listing credit gate blocked %s: need %d, headroom %d (%s)", purpose, n, headroom, cycle)
        raise CreditCapExceeded(n, headroom, cycle)


async def trim_to_budget(n: int, *, purpose: str) -> int:
    """How many of ``n`` requested spends fit in the budget, clamped to ``[0, n]``.

    Batch callers use this instead of :func:`spend_gate` so a large session lists
    what it can and explains the shortfall, rather than failing wholesale.
    """
    if _override.get():
        return n
    cfg = await asyncio.to_thread(load_settings)
    if not enforcing(cfg):
        return n
    headroom, cycle = await asyncio.to_thread(_headroom_sync, cfg)
    allowed = max(0, min(n, headroom))
    if allowed < n:
        logger.warning("Listing credit budget trimmed %s: %d requested, %d allowed (%s)", purpose, n, allowed, cycle)
    return allowed


async def refresher_headroom() -> int:
    """Credits left in the auto-refresher's own sub-budget this cycle.

    The refresher relists stale listings at one credit each and burned ~1,750 in
    August — 16% of the allotment — so it is capped separately from the general
    pool rather than competing with new listings for it.
    """
    cfg = await asyncio.to_thread(load_settings)
    now = datetime.now(UTC)
    cycle = cycle_of(now, start_day=cfg.cycle_start_day)
    spent = await asyncio.to_thread(credits_db.credits_for_source, cycle, "refresher")
    general = await budget_headroom()
    return max(0, min(cfg.refresher_credit_budget - spent, general))
