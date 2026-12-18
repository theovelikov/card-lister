#!/usr/bin/env python3
"""Propagate combined "Front // Back" names into saved scan sessions.

Scan sessions store a SNAPSHOT of each card dict (top match, alternatives and
the listing), so repairing ``cards.db`` alone leaves an already-scanned
double-faced card still reading "Aberrant Researcher" in Review and in its eBay
title. This copies ``physical_name`` / ``face_names`` from the current DB onto
every embedded card dict that has a double-faced row behind it.

Run ``backfill_mtg_dfc_names.py --apply`` first -- this script only mirrors what
``cards.db`` already says. Nothing else in the snapshot is touched: match
choices, confidence, prices, conditions and listing state are preserved.

Idempotent: a second run reports zero changes.

Usage:
    python -m scripts.backfill_session_dfc_names               # dry run
    python -m scripts.backfill_session_dfc_names --apply
    python -m scripts.backfill_session_dfc_names --session-id session-...
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

DB_DIR = Path(__file__).resolve().parent.parent / "data"

LAYOUTS = ("transform", "modal_dfc")


def _load_dfc_names(conn: sqlite3.Connection) -> dict[str, tuple[str, list[str] | None]]:
    placeholders = ",".join("?" * len(LAYOUTS))
    rows = conn.execute(
        "SELECT id, physical_name, face_names_json FROM cards "
        f"WHERE game='mtg' AND layout IN ({placeholders}) AND physical_name IS NOT NULL",
        LAYOUTS,
    ).fetchall()
    out: dict[str, tuple[str, list[str] | None]] = {}
    for card_id, physical_name, faces_json in rows:
        try:
            faces = json.loads(faces_json) if faces_json else None
        except json.JSONDecodeError:
            faces = None
        out[card_id] = (physical_name, faces)
    return out


def _walk(node, names: dict[str, tuple[str, list[str] | None]], touched: list[str]) -> None:
    """Recursively set physical_name/face_names on embedded double-faced card dicts."""
    if isinstance(node, dict):
        card_id = node.get("id")
        if isinstance(card_id, str) and card_id in names and "name" in node:
            physical_name, faces = names[card_id]
            changed = False
            if node.get("physical_name") != physical_name:
                node["physical_name"] = physical_name
                changed = True
            if faces is not None and node.get("face_names") != faces:
                node["face_names"] = faces
                changed = True
            if changed:
                touched.append(card_id)
        for value in node.values():
            _walk(value, names, touched)
    elif isinstance(node, list):
        for item in node:
            _walk(item, names, touched)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the names (default: dry run)")
    ap.add_argument("--session-id", help="limit to one session")
    args = ap.parse_args()

    cards_conn = sqlite3.connect(DB_DIR / "cards.db", timeout=60)
    names = _load_dfc_names(cards_conn)
    cards_conn.close()
    print(f"double-faced rows with a combined name in cards.db: {len(names)}")

    store_path = DB_DIR / "session_store.db"
    if args.apply:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = store_path.with_name(f"session_store.db.bak-{stamp}")
        shutil.copy2(store_path, backup)
        print(f"Backup: {backup}")

    store = sqlite3.connect(store_path, timeout=30)
    store.row_factory = sqlite3.Row
    if args.session_id:
        rows = store.execute("SELECT id, data FROM session_store WHERE id=?", (args.session_id,)).fetchall()
    else:
        rows = store.execute("SELECT id, data FROM session_store").fetchall()

    total_sessions = 0
    total_snapshots = 0
    for row in rows:
        try:
            session = json.loads(row["data"])
        except (TypeError, json.JSONDecodeError):
            continue
        touched: list[str] = []
        _walk(session, names, touched)
        if not touched:
            continue
        total_sessions += 1
        total_snapshots += len(touched)
        sample = ", ".join(sorted(set(touched))[:5])
        print(f"{row['id']}: {len(touched)} card snapshots ({sample})")
        if args.apply:
            store.execute(
                "UPDATE session_store SET data=?, updated_at=? WHERE id=?",
                (json.dumps(session), datetime.now(UTC).isoformat(), row["id"]),
            )
    if args.apply:
        store.commit()
    store.close()

    verb = "updated" if args.apply else "would update"
    print(f"\n{verb} {total_snapshots} card snapshots across {total_sessions} sessions")
    if not args.apply:
        print("dry run -- nothing written (pass --apply to write)")


if __name__ == "__main__":
    main()
