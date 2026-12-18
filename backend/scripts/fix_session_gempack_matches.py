#!/usr/bin/env python3
"""Apply vision-reviewed Gem Pack identifications to a saved review session.

A batch of Simplified-Chinese "Gem Pack" cards in one session was badly
mis-identified: the image matcher confused the ~15 near-identical variants per
species and invented matches via set_number_lookup for cards whose true species
wasn't indexed (e.g. a Voltorb/Koffing matched as "Eevee [Pokeball]").  Each card
was re-identified from its scan by vision review; this script applies that mapping.

Input map (data/session_fix_map.json): list of
    {card_id, target_db_id | null, needs_review, species, variant, note}
For every card dict in the session whose id matches:
  - target_db_id set: replace result.top_match.card AND listing.card wholesale with
    the canonical card from cards.db (Card.from_row(...).model_dump() — the app's own
    serialization, same lesson as remap_catchall_session_refs.py), set top_match
    confidence=100 / method="manual_vision_review", push the prior top_match into
    alternatives (so the user can revert), and set needs_review per the map.
  - target_db_id null: leave the card object intact but force needs_review=True
    (species not in DB — flagged for manual handling).
listing.finish is left untouched: Gem Pack cards carry no tcgplayer_prices, so the
finish dropdown is rarity-derived and the variant lives in the card NAME, not finish.

Idempotent: re-running with the same map produces no further change.

Usage:
    python -m scripts.fix_session_gempack_matches --dry-run
    python -m scripts.fix_session_gempack_matches
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db.database import DB_DIR, get_connection
from app.models.card import Card

SESSION_ID = "session-1781331470171-6uxnt0"
MAP_PATH = Path(__file__).resolve().parent.parent / "data" / "session_fix_map.json"


def _load_map(path: Path) -> dict[str, dict]:
    return {e["card_id"]: e for e in json.loads(path.read_text())}


def _serialize(cards_conn: sqlite3.Connection, card_id: str) -> dict | None:
    row = cards_conn.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
    if row is None:
        return None
    return Card.from_row(dict(row)).model_dump()


def _apply(session: dict, fixmap: dict[str, dict], cards_conn: sqlite3.Connection) -> tuple[int, int, list[str]]:
    serialized_cache: dict[str, dict] = {}
    changed = flagged = 0
    errors: list[str] = []
    for card in session.get("cards", []):
        entry = fixmap.get(card.get("id"))
        if entry is None:
            continue
        result = card.setdefault("result", {})
        target = entry.get("target_db_id")

        if not target:
            if result.get("needs_review") is not True:
                result["needs_review"] = True
            flagged += 1
            print(f"  FLAG  {card['id']}: {entry.get('species')} -> needs_review (no DB match: {entry.get('note')})")
            continue

        if target not in serialized_cache:
            s = _serialize(cards_conn, target)
            if s is None:
                errors.append(f"{card['id']} -> {target} (cards.db row missing)")
                continue
            serialized_cache[target] = s
        new_card = json.loads(json.dumps(serialized_cache[target]))  # deep copy per card

        old_top = result.get("top_match") or {}
        old_name = (old_top.get("card") or {}).get("name")
        result["top_match"] = {
            "card": new_card,
            "confidence": 100,
            "phash_distance": 0,
            "method": "manual_vision_review",
            "set_verification": None,
        }
        # preserve prior pick(s) as alternatives so the choice is reversible
        alts = result.get("alternatives") or []
        if old_top:
            alts = [old_top, *alts]
        seen, deduped = set(), []
        for a in alts:
            aid = (a.get("card") or {}).get("id")
            if aid == target or aid in seen:
                continue
            seen.add(aid)
            deduped.append(a)
        result["alternatives"] = deduped[:6]
        result["needs_review"] = bool(entry.get("needs_review"))

        listing = card.get("listing")
        if isinstance(listing, dict):
            listing["card"] = json.loads(json.dumps(new_card))

        changed += 1
        tag = " [review]" if entry.get("needs_review") else ""
        print(f"  FIX   {card['id']}: {old_name!r} -> {new_card['name']!r} ({target}){tag}")
    return changed, flagged, errors


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--session-id", default=SESSION_ID)
    ap.add_argument("--map", default=str(MAP_PATH))
    ap.add_argument("--dry-run", action="store_true", help="print changes without writing")
    args = ap.parse_args()
    if args.dry_run:
        print("=== DRY RUN (no writes) ===")

    fixmap = _load_map(Path(args.map))
    print(f"[map] {len(fixmap)} card decisions loaded")
    cards_conn = get_connection()
    store = sqlite3.connect(DB_DIR / "session_store.db", timeout=30)
    store.row_factory = sqlite3.Row
    try:
        row = store.execute("SELECT data FROM session_store WHERE id=?", (args.session_id,)).fetchone()
        if row is None:
            sys.exit(f"session {args.session_id} not found")
        session = json.loads(row["data"])
        changed, flagged, errors = _apply(session, fixmap, cards_conn)
        for e in errors:
            print(f"    ERROR: {e}")
        print(f"[summary] {changed} card(s) remapped, {flagged} flagged needs_review, {len(errors)} error(s)")
        if not args.dry_run and (changed or flagged):
            now = datetime.now(UTC).isoformat()
            session["updatedAt"] = now
            store.execute(
                "UPDATE session_store SET data=?, updated_at=? WHERE id=?",
                (json.dumps(session), now, args.session_id),
            )
            store.commit()
            print("[done] session written")
        elif args.dry_run:
            print("[dry-run] no writes performed")
    finally:
        cards_conn.close()
        store.close()


if __name__ == "__main__":
    main()
