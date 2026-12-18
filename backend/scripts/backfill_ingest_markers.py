#!/usr/bin/env python3
"""Restore the ``ingestFront``/``ingestBack`` scan indices client saves erased.

The browser rebuilds a session from its own model on every autosave, and that
model never knew about the markers the server-side ingest job writes onto each
card. So every session the review page has ever been opened on lost them, which
silently broke two things:

* a drop whose job stopped early could not be resumed -- ``/ingest/start``
  derives "which scans already belong to a card" from the markers, so with none
  present it would have appended a duplicate of the entire drop;
* ``swap-sides`` skips any card without both markers, i.e. all of them.

The indices survive in the preview URLs (``raw/000160__img_0161.png`` while
pending, ``000160__img_0161.png`` once enhanced), so this recovers them in
place, along with the session-level ``ingest`` block when that is missing too.

Sessions with no uploaded scans on disk -- the scan watcher's, legacy ones,
combined ones -- never had markers and are skipped. ``updated_at`` is left
alone: this repairs fields nothing displays, and bumping it would reshuffle the
History list.

Idempotent: a second run reports zero changes.

Usage:
    python -m scripts.backfill_ingest_markers --dry-run
    python -m scripts.backfill_ingest_markers
    python -m scripts.backfill_ingest_markers --session-id session-...
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

DB_DIR = Path(__file__).resolve().parent.parent / "data"


def main() -> None:
    from app.services.session_ingest import backfill_ingest_markers

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Report without writing")
    parser.add_argument("--session-id", help="Limit to one session")
    args = parser.parse_args()

    store_path = DB_DIR / "session_store.db"
    if not args.dry_run:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = store_path.with_name(f"session_store.db.bak-{stamp}")
        shutil.copy2(store_path, backup)
        print(f"Backup: {backup}")

    store = sqlite3.connect(store_path, timeout=30)
    store.row_factory = sqlite3.Row
    query = "SELECT id, user_id, name, data FROM session_store"
    rows = (
        store.execute(f"{query} WHERE id=?", (args.session_id,)).fetchall()
        if args.session_id
        else store.execute(query).fetchall()
    )

    total_sessions = 0
    total_markers = 0
    skipped = 0
    for row in rows:
        try:
            session = json.loads(row["data"])
        except (TypeError, json.JSONDecodeError):
            continue

        had_ingest = bool(session.get("ingest"))
        restored = backfill_ingest_markers(row["user_id"], row["id"], session)
        ingest = session.get("ingest") if not had_ingest else None
        if not restored and ingest is None:
            skipped += 1
            continue

        total_sessions += 1
        total_markers += restored
        rebuilt = f", rebuilt ingest ({ingest['game']}/{ingest['mode']})" if ingest else ""
        print(f"{row['name'] or row['id']}: {restored} markers restored{rebuilt}")
        if not args.dry_run:
            store.execute(
                "UPDATE session_store SET data=? WHERE id=? AND user_id=?",
                (json.dumps(session), row["id"], row["user_id"]),
            )

    if not args.dry_run:
        store.commit()
    store.close()

    verb = "would restore" if args.dry_run else "restored"
    print(f"\n{verb.capitalize()} {total_markers} markers across {total_sessions} sessions ({skipped} already intact)")


if __name__ == "__main__":
    main()
