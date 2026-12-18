"""One-off: renumber the Aug 21 drop into Box5-28 to slots 154-187.

The watcher numbered that drop from a count of processed *files* (two per card
in front-back mode), so 34 new cards came out numbered 150-171 and 325-357
instead of 154-187 -- restarting on top of slots 150-153, which four cards
scanned in July already occupy and have live listings for. The publish guard
caught it (DuplicateSlotError) after 30 of the 34 were already listed.

This rewrites the session's slots and the inventory rows that were published
from them, in scan order, so the app's numbering matches the physical box. It
is local only: for these listings the eBay SKU is the label of whichever copy
the listing was first created from, never a per-copy field, and order sync
resolves a sale to a slot by item_id.

Run with --apply to write; the default is a dry run.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import DATA_DIR

SESSION_ID = "watcher-w1-box5-28"
LABEL = "Box5-28"
# The July scan filled 1-153; the Aug 21 drop is the 34 cards after it.
FIRST_NEW_INDEX = 153
FIRST_NEW_SLOT = 154


def _card_name(card: dict) -> str:
    return ((card.get("result") or {}).get("top_match") or {}).get("card", {}).get("name", "?")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    args = ap.parse_args()

    ss = sqlite3.connect(DATA_DIR / "session_store.db")
    ss.row_factory = sqlite3.Row
    row = ss.execute("SELECT data FROM session_store WHERE id = ?", (SESSION_ID,)).fetchone()
    if row is None:
        print(f"session {SESSION_ID} not found")
        return 1
    session = json.loads(row["data"])
    cards = session["cards"]
    new_cards = cards[FIRST_NEW_INDEX:]

    inv = sqlite3.connect(DATA_DIR / "inventory.db")
    inv.row_factory = sqlite3.Row
    # Only rows from the Aug 21 publish run: the slots themselves are ambiguous
    # (150-153 are held by the July cards that must not move).
    published = {
        r["storage_location"]: r
        for r in inv.execute(
            "SELECT id, storage_location, ebay_item_id, card_name FROM inventory "
            "WHERE storage_location LIKE ? AND created_at > '2026-08-21'",
            (f"{LABEL}-%",),
        )
    }

    renames: list[tuple[int, str, str]] = []  # (row id, from, to)
    session_moves: list[tuple[int, int, int]] = []  # (card index, from, to)
    unpublished: list[tuple[str, int, int]] = []

    for offset, card in enumerate(new_cards):
        want = FIRST_NEW_SLOT + offset
        storage = card.get("storage") or {}
        if storage.get("locationLabel") != LABEL:
            print(f"!! card {FIRST_NEW_INDEX + offset} has label {storage.get('locationLabel')!r}; aborting")
            return 1
        cur = storage.get("position")
        name = _card_name(card)
        session_moves.append((FIRST_NEW_INDEX + offset, cur, want))

        old_loc, new_loc = f"{LABEL}-{cur}", f"{LABEL}-{want}"
        r = published.get(old_loc)
        if r is None:
            unpublished.append((name, cur, want))
            continue
        if r["card_name"] != name:
            print(f"!! {old_loc}: session says {name}, inventory says {r['card_name']}; aborting")
            return 1
        if old_loc != new_loc:
            renames.append((r["id"], old_loc, new_loc))

    print(f"session cards to renumber : {len(session_moves)}")
    print(f"inventory rows to rename  : {len(renames)}")
    print(f"not yet published         : {len(unpublished)}")
    for name, cur, want in unpublished:
        print(f"    {name:<24} {cur} -> {want}")

    if not args.apply:
        print("\ndry run -- rerun with --apply to write")
        return 0

    # Phase 1 parks every row on a name nothing else can hold, so a row moving
    # into a slot its neighbour has not vacated yet can't trip the unique index.
    with inv:
        for row_id, old_loc, _ in renames:
            inv.execute(
                "UPDATE inventory SET storage_location = ? WHERE id = ?",
                (f"__renumber__{row_id}__{old_loc}", row_id),
            )
        for row_id, _, new_loc in renames:
            inv.execute(
                "UPDATE inventory SET storage_location = ?, updated_at = datetime('now') WHERE id = ?",
                (new_loc, row_id),
            )

    for idx, _, want in session_moves:
        cards[idx]["storage"] = {"locationLabel": LABEL, "position": want}
    with ss:
        ss.execute(
            "UPDATE session_store SET data = ?, updated_at = datetime('now') WHERE id = ?",
            (json.dumps(session), SESSION_ID),
        )

    print(f"\napplied: {len(renames)} inventory rows, {len(session_moves)} session cards")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
