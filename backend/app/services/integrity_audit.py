"""Nightly integrity audit: run the repair-orphans reconcile automatically.

The repair machinery (orphan relink, qty reconcile, false-ended fix) has only
ever run when the user opened the Repair modal and clicked the button, so
inventory↔eBay drift accumulated silently between visits. This loop runs the
same flow using the paginated active-listing snapshot for orphan classification
and live validation only for quantity writes. It surfaces what it found/fixed as a ``performance_events`` entry
so drift shows up in the events feed instead of waiting to be discovered.

Follows the gated-ticker pattern of ``auto_refresh_loop`` /
``oversell_audit_loop``. Enabled by default; disable by saving
``{"enabled": false}`` under the ``integrity_audit_settings`` key.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

logger = logging.getLogger(__name__)

_LAST_RUN_KEY = "integrity_audit_last_run"
_SETTINGS_KEY = "integrity_audit_settings"
_ALERT_KEY = "repair_alert_state"
_PREVIEW_KEY = "repair_preview_state"
_MIN_RUN_INTERVAL_HOURS = 24

# Zero-valued counts, shared by the reader fallbacks and the save path so the
# persisted shape and the never-run response never drift apart.
_ZERO_COUNTS = {
    "unmatched_orphans": 0,
    "oversold_orders": 0,
    "duplicate_slots": 0,
    "mixed_identity": 0,
    "errors": 0,
}


def build_repair_preview(disc: dict, *, generated_at: str, source: str) -> dict:
    """Convert a discrepancy scan into the repair modal's persisted payload."""
    orphans = disc["orphans"]
    return {
        "total": len(orphans["reassignments"]),
        "proposals": orphans["reassignments"],
        "unmatched": orphans["unmatched"],
        "total_unmatched": len(orphans["unmatched"]),
        "available_mismatches": disc["available_mismatches"],
        "false_ended": disc.get("false_ended", []),
        "duplicate_slots": disc.get("duplicate_slots", []),
        "oversold_orders": disc.get("oversold_orders", []),
        "sync_gaps": disc.get("sync_gaps", []),
        "mixed_identity": disc.get("mixed_identity", []),
        "summary": disc["summary"],
        "generated_at": generated_at,
        "source": source,
    }


def save_repair_preview(preview: dict) -> None:
    """Persist the full modal payload separately from the frequently-polled alert."""
    from app.db.settings_db import save_setting

    save_setting(_PREVIEW_KEY, json.dumps(preview))


def load_repair_preview() -> dict | None:
    """Return the last nightly/manual preview, or ``None`` when none exists."""
    from app.db.settings_db import get_setting

    raw = get_setting(_PREVIEW_KEY)
    if not raw:
        return None
    try:
        preview = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return preview if isinstance(preview, dict) else None


def compute_repair_counts(disc: dict, errors: int = 0) -> dict:
    """Extract the four human-attention counts from a discrepancy result.

    These are the issues the repair flows CANNOT auto-fix (auto-fixed qty
    mismatches are deliberately excluded): unmatched orphans the user must
    relink/relist, oversold orders needing a refund/source, duplicate storage
    slots, and any repair-execution errors passed in via *errors*.
    """
    return {
        "unmatched_orphans": len(disc["orphans"].get("unmatched", [])),
        "oversold_orders": len(disc.get("oversold_orders", [])),
        "duplicate_slots": len(disc.get("duplicate_slots", [])),
        # One listing selling two different printings ships the wrong card;
        # it belongs next to the other things only a human can resolve.
        "mixed_identity": len(disc.get("mixed_identity", [])),
        "errors": int(errors),
    }


def save_repair_alert(counts: dict, last_run_at: str) -> None:
    """Persist the repair-alert state, preserving the prior dismissal.

    ``has_issues`` is true when any count is positive. ``dismissed_run_at`` is
    carried forward from the previous state so a fresh run (new ``last_run_at``)
    re-surfaces the banner even if the last one was dismissed.
    """
    from app.db.settings_db import get_setting, save_setting

    prev_dismissed = None
    raw = get_setting(_ALERT_KEY)
    if raw:
        try:
            prev_dismissed = json.loads(raw).get("dismissed_run_at")
        except (ValueError, TypeError):
            prev_dismissed = None

    normalized = {k: int(counts.get(k, 0)) for k in _ZERO_COUNTS}
    state = {
        "last_run_at": last_run_at,
        "has_issues": any(v > 0 for v in normalized.values()),
        "counts": normalized,
        "dismissed_run_at": prev_dismissed,
    }
    save_setting(_ALERT_KEY, json.dumps(state))


def repair_alert_response() -> dict:
    """Build the ``GET /repair-alert`` payload from the persisted state."""
    from app.db.settings_db import get_setting

    raw = get_setting(_ALERT_KEY)
    fallback = {"has_issues": False, "last_run_at": None, "counts": dict(_ZERO_COUNTS), "dismissed": False}
    if not raw:
        return fallback
    try:
        state = json.loads(raw)
    except (ValueError, TypeError):
        return fallback

    last_run_at = state.get("last_run_at")
    dismissed_run_at = state.get("dismissed_run_at")
    return {
        "has_issues": bool(state.get("has_issues")),
        "last_run_at": last_run_at,
        "counts": {**_ZERO_COUNTS, **(state.get("counts") or {})},
        "dismissed": dismissed_run_at is not None and dismissed_run_at == last_run_at,
    }


def dismiss_repair_alert() -> None:
    """Mark the current alert dismissed by pinning ``dismissed_run_at`` to it."""
    from app.db.settings_db import get_setting, save_setting

    raw = get_setting(_ALERT_KEY)
    if not raw:
        return
    try:
        state = json.loads(raw)
    except (ValueError, TypeError):
        return
    state["dismissed_run_at"] = state.get("last_run_at")
    save_setting(_ALERT_KEY, json.dumps(state))


async def run_integrity_audit() -> dict:
    """Order-sync, then run the full repair flow and record an event.

    Mirrors the manual ``POST /repair-orphans`` endpoint: fresh orders first so
    a qty revise can never re-advertise a just-sold copy, then
    ``repair_orphans_flow`` using the bulk active-listing snapshot.
    """
    from app.db import events_db
    from app.services.ebay_inventory_cache import load_cache
    from app.services.ebay_inventory_cache.active_set import load_active_ids
    from app.services.inventory_service import find_all_discrepancies, repair_orphans_flow
    from app.services.order_sync import fetch_orders_and_sync

    await fetch_orders_and_sync(force=True)

    cached = await asyncio.to_thread(load_cache)
    if not cached:
        logger.info("Integrity audit: no inventory cache yet, skipping")
        return {"skipped": "no_cache"}

    # Refuse to run against a cache that lost most of its listings (a truncated
    # or half-written sync). Everything this audit does keys off "local rows
    # whose listing isn't in the cache", so a gutted cache turns the whole
    # inventory into orphans — thousands of false positives, and
    # a report that reads like a catastrophe. Wait for a healthy sync instead.
    from app.db.inventory_db import available_counts_by_listing

    tracked = sum(1 for n in (await asyncio.to_thread(available_counts_by_listing)).values() if n > 0)
    cached_count = len({it.get("item_id") for it in cached.get("items", []) if it.get("item_id")})
    if tracked and cached_count < tracked * 0.5:
        logger.warning(
            "Integrity audit: cache holds %d listing(s) but %d are locally stocked — "
            "skipping until a full sync restores it",
            cached_count,
            tracked,
        )
        return {"skipped": "cache_incomplete", "cached": cached_count, "tracked": tracked}

    # verify_recent_hours: also live-check listings that gained a copy since the
    # last daily run (plus slack). Those revises are fire-and-forget and leave no
    # cache-visible trace when eBay drops one, so nothing else would catch them.
    result = await repair_orphans_flow(cached, verify_recent_hours=30)

    reconciliation = result.get("reconciliation") or {}
    oversold_orders = result.get("oversold_orders", [])
    summary = {
        "orphans_relinked": result.get("repaired", 0),
        "rows_updated": result.get("rows_updated", 0),
        "qty_revised": result.get("ebay_revised", 0),
        "false_ended_fixed": result.get("false_ended_fixed", 0),
        "unresolved_over": len(reconciliation.get("ebay_over", [])),
        "unresolved_under": len(reconciliation.get("ebay_under", [])),
        # Detection-only: sales with no physical copy to fill them. Never
        # auto-acted on — surfaced here (and in the event) so the user can
        # refund or source the card.
        "oversold_orders": len(oversold_orders),
    }

    acted = summary["orphans_relinked"] or summary["qty_revised"] or summary["false_ended_fixed"]
    unresolved = summary["unresolved_over"] + summary["unresolved_under"]
    if acted or unresolved or summary["oversold_orders"]:
        today = datetime.now(UTC).date().isoformat()
        oversold_note = f", {summary['oversold_orders']} OVERSOLD order(s)" if summary["oversold_orders"] else ""
        title = (
            f"Integrity audit: {summary['rows_updated']} row(s) relinked, "
            f"{summary['qty_revised']} quantity fix(es), {unresolved} left flagged{oversold_note}"
        )
        await asyncio.to_thread(
            events_db.record_events,
            [
                {
                    "event_date": today,
                    "event_type": "integrity_drift",
                    "source": "integrity_audit",
                    "title": title,
                    "detail": summary,
                    "dedupe_key": f"integrity:{today}",
                }
            ],
        )

    # Recompute discrepancies AFTER the repair flow so the alert reflects only
    # what remains for a human: unmatched orphans, oversold orders, duplicate
    # slots, and any repair-execution errors. Auto-fixed qty mismatches are gone
    # by now and correctly don't count as issues.
    # Pass the same active-listing oracle the repair used. Without it this
    # post-scan counted every cache gap as an orphan while the repair preview
    # (which live-verifies) counted almost none, so the banner flipped between
    # 210 and 10 for identical underlying state depending on which path wrote it.
    post_cached = await asyncio.to_thread(load_cache) or cached
    post_disc = await asyncio.to_thread(find_all_discrepancies, post_cached, load_active_ids())
    errors = sum(
        1
        for entry in (result.get("available_fixes") or []) + (result.get("details") or [])
        if entry.get("status") == "error"
    )
    generated_at = datetime.now(UTC).isoformat()
    counts = compute_repair_counts(post_disc, errors)
    preview = build_repair_preview(post_disc, generated_at=generated_at, source="nightly")
    await asyncio.to_thread(save_repair_preview, preview)
    await asyncio.to_thread(save_repair_alert, counts, generated_at)

    logger.info("Integrity audit: %s", summary)
    return summary


def _audit_enabled(raw: str | None) -> bool:
    if not raw:
        return True  # default ON — the whole point is that it runs unattended
    try:
        return bool(json.loads(raw).get("enabled", True))
    except (ValueError, TypeError):
        return True


async def maybe_run_integrity_audit() -> dict | None:
    """Run the audit if enabled and it hasn't run in the last 24h."""
    from app.db.settings_db import get_setting, save_setting

    raw = await asyncio.to_thread(get_setting, _SETTINGS_KEY)
    if not _audit_enabled(raw):
        return None

    from app.services.ebay_auth import get_auth_status

    if not get_auth_status().get("connected"):
        return None

    last_raw = await asyncio.to_thread(get_setting, _LAST_RUN_KEY)
    if last_raw:
        try:
            ran_at = datetime.fromisoformat(json.loads(last_raw)["ran_at"])
            if (datetime.now(UTC) - ran_at) < timedelta(hours=_MIN_RUN_INTERVAL_HOURS):
                return None
        except (ValueError, TypeError, KeyError):
            pass

    logger.info("Integrity audit: starting scheduled run")
    result = await run_integrity_audit()
    payload = {"ran_at": datetime.now(UTC).isoformat(), **result}
    await asyncio.to_thread(save_setting, _LAST_RUN_KEY, json.dumps(payload))
    return result


async def integrity_audit_loop(check_interval_hours: float = 6.0) -> None:
    """Gated ticker that reconciles inventory↔eBay drift daily."""
    await asyncio.sleep(420)  # let boot + the first metrics/cache syncs settle
    while True:
        try:
            await maybe_run_integrity_audit()
        except Exception:
            logger.exception("Integrity audit tick failed")
        await asyncio.sleep(check_interval_hours * 3600)
