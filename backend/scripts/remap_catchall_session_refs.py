#!/usr/bin/env python3
"""Remap stale number-keyed catch-all card ids in saved sessions to productId-keyed ids.

Catch-all sets (ble/mcap/ppsc/tcgc) are productId-keyed in cards.db
(id "{set_id}-p{productId}", see rebuild_catchall_sets.py), but sessions saved
while stale number-keyed rows ("mcap-67") existed still embed those ids.  After
a rebuild deletes the stale rows, such session card dicts point at nothing:
image refresh on load misses, prices stay frozen, and the same number-collision
photo leaks the rebuild fixed keep showing.

For every card dict in session_store.db belonging to a catch-all set:
  - number-keyed id: extract the productId from the dict's OWN tcgplayer_url
    (works after the stale row is deleted), remap to "{set}-p{pid}", and replace
    the dict wholesale with the canonical card from cards.db.
  - p-keyed id: refresh the dict wholesale from cards.db (prices are fresher
    after a rebuild).
  - no URL / no productId / no canonical row: report and leave intact.

Replacement uses Card.from_row(...).model_dump() — the app's own serialization —
so baked tcgplayer_prices use normalized variant keys ("reverse_holofoil"),
matching how sessions store cards (same lesson as dedup_sve_energies.py).

Idempotent: a second run remaps nothing and refreshes no-ops.

Usage:
    python -m scripts.remap_catchall_session_refs --dry-run
    python -m scripts.remap_catchall_session_refs
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3

from app.db.database import DB_DIR, get_connection
from app.models.card import Card
from app.services.tcgcsv_api import product_id_from_url

CATCHALL_SET_IDS = ("ble", "dke", "mcap", "ppsc", "tcgc")
_P_KEYED_RE = re.compile(rf"^({'|'.join(CATCHALL_SET_IDS)})-p\d+$")
_CATCHALL_ID_RE = re.compile(rf"^({'|'.join(CATCHALL_SET_IDS)})-")


def _is_catchall_card_dict(obj: object) -> bool:
    return (
        isinstance(obj, dict)
        and isinstance(obj.get("id"), str)
        and _CATCHALL_ID_RE.match(obj["id"]) is not None
        and ("set_id" in obj or "number" in obj)
    )


def _load_canon_map(cards_conn: sqlite3.Connection) -> dict[str, dict]:
    """{card_id: serialized card} for every catch-all row in cards.db."""
    ph = ",".join("?" for _ in CATCHALL_SET_IDS)
    rows = cards_conn.execute(
        f"SELECT * FROM cards WHERE set_id IN ({ph}) AND language='en'", list(CATCHALL_SET_IDS)
    ).fetchall()
    return {r["id"]: Card.from_row(dict(r)).model_dump() for r in rows}


def _replace_card_dict(card: dict, canon: dict[str, dict], unmapped: list[str]) -> bool:
    """Remap/refresh one catch-all card dict in place. Returns True if changed."""
    cid = card["id"]
    if _P_KEYED_RE.match(cid):
        target_id = cid
    else:
        pid = product_id_from_url(card.get("tcgplayer_url"))
        if pid is None:
            unmapped.append(f"{cid} (no productId in url)")
            return False
        target_id = f"{cid.split('-', 1)[0]}-p{pid}"
    fields = canon.get(target_id)
    if fields is None:
        unmapped.append(f"{cid} -> {target_id} (no canonical row)")
        return False
    before = json.dumps(card, sort_keys=True)
    card.clear()
    card.update(fields)
    return json.dumps(card, sort_keys=True) != before


def remap_sessions(cards_conn: sqlite3.Connection, dry_run: bool) -> None:
    canon = _load_canon_map(cards_conn)
    print(f"[cards] {len(canon)} canonical catch-all rows loaded")
    conn = sqlite3.connect(DB_DIR / "session_store.db", timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        like = " OR ".join("data LIKE ?" for _ in CATCHALL_SET_IDS)
        params = [f'%"{sid}-%' for sid in CATCHALL_SET_IDS]
        rows = conn.execute(f"SELECT id, data FROM session_store WHERE {like}", params).fetchall()
        print(f"[session_store] {len(rows)} session(s) reference catch-all sets")
        total_changed = 0
        all_unmapped: list[str] = []
        for r in rows:
            data = json.loads(r["data"])
            changed = 0
            unmapped: list[str] = []

            def _walk(o, unmapped=unmapped):
                nonlocal changed
                if _is_catchall_card_dict(o):
                    if _replace_card_dict(o, canon, unmapped):
                        changed += 1
                if isinstance(o, dict):
                    for v in o.values():
                        _walk(v)
                elif isinstance(o, list):
                    for v in o:
                        _walk(v)

            _walk(data)
            if changed or unmapped:
                print(f"  {r['id']}: {changed} card dict(s) remapped/refreshed, {len(unmapped)} unmapped")
            for u in unmapped:
                print(f"    UNMAPPED: {u}")
            all_unmapped.extend(unmapped)
            total_changed += changed
            if not dry_run and changed:
                conn.execute("UPDATE session_store SET data=? WHERE id=?", (json.dumps(data), r["id"]))
        if not dry_run:
            conn.commit()
        print(f"[done] {total_changed} card dict(s) changed, {len(all_unmapped)} left intact")
    finally:
        conn.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="print changes without writing")
    args = ap.parse_args()
    if args.dry_run:
        print("=== DRY RUN (no writes) ===")
    cards_conn = get_connection()
    try:
        remap_sessions(cards_conn, args.dry_run)
    finally:
        cards_conn.close()


if __name__ == "__main__":
    main()
