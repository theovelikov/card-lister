"""Chaos-sort storage slots -- the one place a scan becomes a physical location.

Both ingest paths assign slots: the scan watcher (label from the subfolder name,
counting from 1) and uploaded sessions (label and start number parsed from the
chaos-sort input). They used to compute the position inline, in slightly
different arithmetic, which is how the two flows drifted -- so the label/number
pair is built here and nowhere else.

The frontend counterpart is ``parseLocationInput`` / ``formatLocationInput`` in
``frontend/src/types/settings.ts``: a location reads and writes as
``{label}-{number}`` with no spaces, so "MTG1-3-1" advances to "MTG1-3-2" and
matches the labels the watcher derives from a folder called "MTG1-3".
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

# The watcher has no explicit start number: a subfolder's first scan is slot 1.
DEFAULT_START_NUMBER = 1


def storage_slot(label: str, offset: int, start_number: int = DEFAULT_START_NUMBER) -> dict[str, Any]:
    """Slot for the ``offset``-th card (0-based) of a run starting at ``start_number``."""
    return {"locationLabel": label, "position": start_number + offset}


def next_offset(existing_cards: Iterable[dict[str, Any]], label: str) -> int:
    """Offset a follow-up batch should start at, given the cards ``label`` already holds.

    A slot number is a physical position in a box, and a published card carries
    it as its eBay SKU -- so a second drop into an already-scanned subfolder has
    to continue past the highest number handed out, never restart or overshoot
    into numbers no card occupies. Reading that from the session's own slots is
    what makes it safe: a count of *files* is two per card in front-back mode,
    and a count of *cards* silently reuses numbers whenever one is deleted.
    """
    return max(
        (
            (card.get("storage") or {}).get("position") or 0
            for card in existing_cards
            if (card.get("storage") or {}).get("locationLabel") == label
        ),
        default=0,
    )
