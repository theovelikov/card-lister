#!/usr/bin/env python3
"""Give existing double-faced MTG rows their combined "Front // Back" name.

``build_mtg_card_db.py`` indexes each face of a transform/modal-DFC printing as
its own row, named after that face alone -- so a scan of Shadows over Innistrad
#49 listed as "Aberrant Researcher", never "Aberrant Researcher // Perfected
Form", and a back-face match listed as "Perfected Form". The builder now writes
``physical_name`` (which ``Card.display_name`` and the frontend's
``displayName()`` both prefer), but the rows already in ``cards.db`` predate it.

This backfills them WITHOUT re-streaming the 2.5 GB Scryfall bulk file: the
combined name is derivable from the two rows already present. Front row ``X``
pairs with back row ``X-b``; both get ``physical_name`` and ``face_names_json``.

Excluded layouts:
  * art_series / reversible_card -- both faces carry the SAME name, so joining
    them yields "Fell Beast's Shriek // Fell Beast's Shriek".
  * double_faced_token -- ``mtg_token_pairs`` owns those rows' pair metadata
    (from TCGCSV) and deliberately controls ``physical_name`` there.

Idempotent: a second run reports zero changes.

Usage:
    python -m scripts.backfill_mtg_dfc_names               # dry run
    python -m scripts.backfill_mtg_dfc_names --apply
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "cards.db"

# Only layouts whose two faces are two different cards on one piece of cardboard.
DEFAULT_LAYOUTS = ("transform", "modal_dfc")

PAIRS_SQL = """
SELECT f.id            AS fid,
       f.name_en       AS fname,
       f.type_line     AS ftype,
       f.physical_name AS fphys,
       f.face_names_json AS fjson,
       b.id            AS bid,
       b.name_en       AS bname,
       b.type_line     AS btype,
       b.physical_name AS bphys,
       b.face_names_json AS bjson
FROM cards f
JOIN cards b
  ON b.id = f.id || '-b'
 AND b.game = 'mtg'
 AND b.layout = f.layout
 AND b.set_id = f.set_id
 AND b.language = f.language
 AND b.collector_number_raw IS f.collector_number_raw
WHERE f.game = 'mtg'
  AND f.layout IN ({placeholders})
  AND f.token_products_json IS NULL
  AND b.token_products_json IS NULL
ORDER BY f.id
"""


def _pairs(conn: sqlite3.Connection, layouts: tuple[str, ...]) -> list[sqlite3.Row]:
    sql = PAIRS_SQL.format(placeholders=",".join("?" * len(layouts)))
    return conn.execute(sql, layouts).fetchall()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the names (default: dry run)")
    ap.add_argument("--limit", type=int, help="stop after this many pairs")
    ap.add_argument("--layouts", default=",".join(DEFAULT_LAYOUTS), help="comma-separated layouts to backfill")
    ap.add_argument("--db", type=Path, default=DB_PATH, help="path to cards.db")
    args = ap.parse_args()

    layouts = tuple(x.strip() for x in args.layouts.split(",") if x.strip())
    conn = sqlite3.connect(args.db, timeout=60)
    conn.row_factory = sqlite3.Row

    pairs = _pairs(conn, layouts)
    if args.limit:
        pairs = pairs[: args.limit]

    updates: list[tuple[str, str, str]] = []
    skipped_same_name = 0
    skipped_missing = 0
    examples: list[str] = []

    for row in pairs:
        fname, bname = (row["fname"] or "").strip(), (row["bname"] or "").strip()
        if not fname or not bname:
            skipped_missing += 1
            continue
        if fname == bname:
            # Shape of an art_series/reversible row that slipped past --layouts.
            skipped_same_name += 1
            continue
        combined = f"{fname} // {bname}"
        faces = json.dumps([fname, bname])
        stale = [
            row[f"{side}id"] for side in ("f", "b") if row[f"{side}phys"] != combined or row[f"{side}json"] != faces
        ]
        if not stale:
            continue
        updates.extend((combined, faces, cid) for cid in stale)
        if len(examples) < 10:
            examples.append(f"  {row['fid']:<24} {combined}")

    print(f"pairs matched: {len(pairs)}   rows needing update: {len(updates)}")
    if skipped_same_name:
        print(f"skipped (both faces same name): {skipped_same_name} pairs")
    if skipped_missing:
        print(f"skipped (missing name_en):      {skipped_missing} pairs")
    if examples:
        print("\n".join(examples))

    if not args.apply:
        print("\ndry run -- nothing written (pass --apply to write)")
        conn.close()
        return

    conn.executemany(
        "UPDATE cards SET physical_name=?, face_names_json=? WHERE id=?",
        updates,
    )
    conn.commit()
    conn.close()
    print(f"\nupdated {len(updates)} rows")


if __name__ == "__main__":
    main()
