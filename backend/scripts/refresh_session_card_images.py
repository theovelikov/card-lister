#!/usr/bin/env python3
"""Refresh stale card image URLs snapshotted inside scan sessions.

Scan sessions store full card JSON snapshots (match + alternatives) in
``session_store.data`` and the UI renders that snapshot, not the live DB row.
So when a catalogue image is repaired — e.g.
``fix_league_stamped_images.py`` swapping a Pokémon League stamped scan for the
clean print — every already-identified card keeps showing the old picture until
it is rescanned.

This walks every session's JSON and rewrites ``image_url_small`` /
``image_url_large`` on embedded card dicts whose stored URL differs from
``cards.db``. Nothing else is touched: match choices, confidence, prices,
aspects and listing state are preserved.

``--card-ids`` is required unless ``--all-cards`` is passed: the locally-served
image sets (promos, reprint catalogues) legitimately drifted away from what old
snapshots captured, and rewriting all of those is a different, much larger
operation than propagating a targeted image repair.

Idempotent: a second run reports zero changes.

Usage:
    python -m scripts.refresh_session_card_images --dry-run
    python -m scripts.refresh_session_card_images --card-ids xy4-31,xy3-63
    python -m scripts.refresh_session_card_images --session-id watcher-w1-box7-23
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BACKEND_DIR))

from app.config import DATA_DIR

DB_DIR = DATA_DIR
IMAGE_FIELDS = ("image_url_small", "image_url_large")


def _load_images(
    cards_conn: sqlite3.Connection,
    card_ids: list[str] | None,
    all_cards: bool,
) -> dict[str, dict[str, str | None]]:
    where = []
    params: list[str] = []
    if card_ids:
        where.append(f"id IN ({','.join('?' for _ in card_ids)})")
        params.extend(card_ids)
    elif not all_cards:
        raise SystemExit("Pass --card-ids <ids> (targeted refresh) or --all-cards (whole catalogue).")
    query = "SELECT id, image_url_small, image_url_large FROM cards"
    if where:
        query += " WHERE " + " AND ".join(where)
    return {r["id"]: {f: r[f] for f in IMAGE_FIELDS} for r in cards_conn.execute(query, params)}


def _walk(node, images: dict[str, dict[str, str | None]], touched: list[str]) -> None:
    """Recursively refresh image URLs on embedded card dicts."""
    if isinstance(node, dict):
        card_id = node.get("id")
        if isinstance(card_id, str) and card_id in images and any(f in node for f in IMAGE_FIELDS):
            db = images[card_id]
            changed = False
            for field in IMAGE_FIELDS:
                if field in node and db[field] and node[field] != db[field]:
                    node[field] = db[field]
                    changed = True
            if changed:
                touched.append(card_id)
        for value in node.values():
            _walk(value, images, touched)
    elif isinstance(node, list):
        for item in node:
            _walk(item, images, touched)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Report without writing")
    parser.add_argument("--session-id", help="Limit to one session")
    parser.add_argument("--card-ids", help="Comma-separated card ids to refresh")
    parser.add_argument(
        "--all-cards",
        action="store_true",
        help="Consider every catalogue row instead of a targeted id list",
    )
    args = parser.parse_args()

    card_ids = [c.strip() for c in args.card_ids.split(",") if c.strip()] if args.card_ids else None

    store_path = DB_DIR / "session_store.db"
    if not args.dry_run:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = store_path.with_name(f"session_store.db.bak-{stamp}")
        shutil.copy2(store_path, backup)
        print(f"Backup: {backup}")

    cards_conn = sqlite3.connect(DB_DIR / "cards.db", timeout=30)
    cards_conn.row_factory = sqlite3.Row
    images = _load_images(cards_conn, card_ids, args.all_cards)
    cards_conn.close()
    print(f"{len(images)} catalogue rows in scope")

    store = sqlite3.connect(store_path, timeout=30)
    store.row_factory = sqlite3.Row
    if args.session_id:
        rows = store.execute("SELECT id, data FROM session_store WHERE id=?", (args.session_id,)).fetchall()
    else:
        rows = store.execute("SELECT id, data FROM session_store").fetchall()

    total_sessions = 0
    total_cards = 0
    for row in rows:
        try:
            session = json.loads(row["data"])
        except (TypeError, json.JSONDecodeError):
            continue
        touched: list[str] = []
        _walk(session, images, touched)
        if not touched:
            continue
        total_sessions += 1
        total_cards += len(touched)
        sample = ", ".join(sorted(set(touched))[:5])
        print(f"{row['id']}: {len(touched)} card snapshots refreshed ({sample})")
        if not args.dry_run:
            store.execute(
                "UPDATE session_store SET data=?, updated_at=? WHERE id=?",
                (json.dumps(session), datetime.now(UTC).isoformat(), row["id"]),
            )
    if not args.dry_run:
        store.commit()
    store.close()

    verb = "would refresh" if args.dry_run else "refreshed"
    print(f"\n{verb.capitalize()} {total_cards} card snapshots across {total_sessions} sessions")


if __name__ == "__main__":
    main()
