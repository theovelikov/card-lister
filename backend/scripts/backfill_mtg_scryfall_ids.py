"""Populate ``cards.scryfall_id`` for MTG rows seeded before the column existed.

The MTG builder writes the column today, but every row in a DB built before it
was added carries NULL. Card Kingdom keys its buylist products on the Scryfall
printing UUID, so the buylist join falls back to regexing that UUID out of the
Scryfall image URL on every scan -- and to the Scryfall API for anything it
misses. The URL always carries the id (``.../front/0/0/<uuid>.jpg``), so this
recovers it locally, once.

Idempotent: only touches rows whose ``scryfall_id`` is still empty.

    python scripts/backfill_mtg_scryfall_ids.py [--dry-run]
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import DATA_DIR

UUID_RE = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


def backfill(conn: sqlite3.Connection, *, dry_run: bool = False) -> dict[str, int]:
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT id, image_url_large, image_url_small FROM cards
           WHERE game = 'mtg' AND (scryfall_id IS NULL OR scryfall_id = '')"""
    ).fetchall()

    updates: list[tuple[str, str]] = []
    for row in rows:
        match = UUID_RE.search(row["image_url_large"] or row["image_url_small"] or "")
        if match:
            updates.append((match.group(1), row["id"]))

    if updates and not dry_run:
        conn.executemany("UPDATE cards SET scryfall_id = ? WHERE id = ?", updates)
        conn.commit()

    return {"candidates": len(rows), "recovered": len(updates), "unrecoverable": len(rows) - len(updates)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    parser.add_argument("--db", default=str(DATA_DIR / "cards.db"))
    args = parser.parse_args()

    conn = sqlite3.connect(args.db)
    try:
        stats = backfill(conn, dry_run=args.dry_run)
        remaining = conn.execute(
            "SELECT COUNT(*) FROM cards WHERE game='mtg' AND (scryfall_id IS NULL OR scryfall_id='')"
        ).fetchone()[0]
    finally:
        conn.close()

    verb = "would recover" if args.dry_run else "recovered"
    print(f"{stats['candidates']} MTG rows missing scryfall_id; {verb} {stats['recovered']}")
    if stats["unrecoverable"]:
        print(f"  {stats['unrecoverable']} had no Scryfall UUID in either image URL")
    print(f"  still missing after this run: {remaining}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
