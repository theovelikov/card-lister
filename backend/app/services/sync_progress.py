"""Shared in-memory progress state for the eBay sync flows.

Both the inventory cache refresh (``ebay_inventory_cache.fetch_and_cache_inventory``)
and the analytics sync (``metrics_sync.sync_metrics``) write phase labels here as
they run; the ``GET /api/inventory/sync/status`` endpoint reads it so the frontend
can poll for live progress.

Only one sync runs at a time (each is triggered by a user button click), so a
single module-level dict is sufficient — it is not keyed per user.  Lives in its
own module to avoid import cycles between the cache service, metrics service, and
the router.
"""

from __future__ import annotations

_state: dict = {
    "active": False,
    "phase": "idle",
    "label": "",
    "current": 0,
    "total": 0,
}

# Nesting depth. ``sync_metrics`` calls ``fetch_and_cache_inventory`` as a
# sub-step, and both bracket their work with begin()/finish(). The counter
# ensures the inner finish() doesn't clear the outer sync's progress — only the
# outermost finish() resets the state.
_depth: int = 0


def set_progress(phase: str, label: str, current: int = 0, total: int = 0, active: bool = True) -> None:
    """Overwrite the current progress with a new phase/label and optional counts."""
    _state.update(phase=phase, label=label, current=current, total=total, active=active)


def begin(label: str = "Starting sync…") -> None:
    """Mark a sync as started with an optimistic initial label (nesting-safe)."""
    global _depth
    _depth += 1
    if _depth == 1:
        set_progress("starting", label, 0, 0, True)


def finish() -> None:
    """Clear progress when the outermost sync ends (success or failure)."""
    global _depth
    if _depth > 0:
        _depth -= 1
    if _depth == 0:
        _state.update(active=False, phase="idle", label="", current=0, total=0)


def get_progress() -> dict:
    """Snapshot of the current progress state for the status endpoint."""
    return dict(_state)
