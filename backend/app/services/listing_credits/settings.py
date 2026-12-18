"""Listing-credit governor settings, persisted as one JSON blob.

Follows the ``refresher_settings`` convention: a dataclass of defaults, a JSON
blob in the ``settings`` KV table, and sibling keys holding each job's last-run
summary so the "once per period" gates have something to compare against.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields

from app.db import settings_db

SETTINGS_KEY = "credit_settings"
GUARD_LAST_RUN_KEY = "credit_guard_last_run"
RELIST_LAST_RUN_KEY = "credit_relist_last_run"


@dataclass
class CreditSettings:
    """Budget, enforcement and job knobs for the listing-credit governor."""

    # -- Budget --
    cap: int = 11000
    #: Held back for new listings. Renewals start getting shed once the projection
    #: passes ``cap - reserve``; new publishes may still spend into it.
    reserve: int = 100
    #: Slack below the hard cap, so a small forecast error doesn't tip into $0.25 fees.
    hard_margin: int = 25
    #: Credits deliberately bought at $0.25 each this cycle. A bounded, priced
    #: alternative to a boolean bypass.
    overage_allowance: int = 0
    enforcement_enabled: bool = True
    #: Day of month the allotment resets. 1 = calendar month; set this if the
    #: store's billing anniversary falls elsewhere.
    cycle_start_day: int = 1

    # -- Refresher sub-budget --
    #: The auto-refresher relists stale listings, at one credit each. It burned
    #: ~1,750 in August, so it gets a capped pool of its own.
    refresher_credit_budget: int = 300
    #: Restrict the auto-refresher to listings at their renewal boundary, where the
    #: credit is being spent anyway and the relist is therefore free.
    only_relist_at_boundary: bool = True

    # -- Guard job (end before renewal) --
    guard_enabled: bool = False
    #: Start shedding this many days before the free allotment runs out. The guard
    #: never ends a listing whose renewal is still free — that saves a credit the
    #: cycle was not going to be charged for — so this is the only lead it gets,
    #: and it exists so one missed run (stale snapshot, downtime) doesn't go
    #: straight to $0.25 fees.
    guard_fee_line_lead_days: int = 1
    #: A chosen listing is ended only once its renewal is this close. It renewed a
    #: month ago and that month is paid for, so ending it any earlier throws away
    #: days already bought and saves nothing extra. Four 3h ticks fit inside it.
    guard_end_lead_hours: float = 12.0
    max_ends_per_run: int = 1000
    max_ends_per_cycle: int = 2000

    # -- Relist job --
    relist_enabled: bool = False
    #: Never relist on day 1 of a 31-day cycle — it would renew again on day 31 and
    #: cost two credits instead of one.
    relist_start_day: int = 2
    #: ``value`` relists proven earners first; ``fifo`` drains oldest-ended first.
    relist_order: str = "value"
    max_relists_per_run: int = 150
    max_relists_per_cycle: int = 2000


def load_settings() -> CreditSettings:
    """Saved settings merged over the defaults, tolerating unknown/legacy keys."""
    raw = settings_db.get_setting(SETTINGS_KEY)
    if not raw:
        return CreditSettings()
    try:
        loaded = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return CreditSettings()
    known = {f.name for f in fields(CreditSettings)}
    return CreditSettings(**{k: v for k, v in loaded.items() if k in known})


def save_settings(values: dict) -> CreditSettings:
    """Persist settings, dropping keys the model doesn't define."""
    known = {f.name for f in fields(CreditSettings)}
    merged = asdict(load_settings())
    merged.update({k: v for k, v in values.items() if k in known})
    settings_db.save_setting(SETTINGS_KEY, json.dumps(merged))
    return CreditSettings(**merged)


def load_last_run(key: str) -> dict | None:
    """A job's last-run summary, or ``None`` if it has never run."""
    raw = settings_db.get_setting(key)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None


def save_last_run(key: str, summary: dict) -> None:
    """Stamp a job's last-run summary."""
    settings_db.save_setting(key, json.dumps(summary))
