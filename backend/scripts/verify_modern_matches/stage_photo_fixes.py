#!/usr/bin/env python3
"""Stage the photo re-audit mislabels (mismatches.json) as fixable actions so they
show up on the single /verify-review page with an Approve button.

Each fix RETITLES the listing to the correct twin set and corrects the local
inventory rows' identity. The exact eBay title is generated at approve-time inside
the app (correct template, no circular import) — here we just resolve the correct
catalog card and carry the display facts.

Output: data/verify_modern_matches/pending_photo_fixes.jsonl
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.config import DATA_DIR

OUT = DATA_DIR / "verify_modern_matches"
AUDIT = OUT / "listing_audit"


def _num(n: str) -> str:
    import re

    head = re.split(r"[/\s]", str(n).strip())[0]
    return (re.sub(r"[^0-9a-zA-Z]", "", head).lstrip("0") or "0").lower()


def main() -> None:
    mismatches = json.loads((AUDIT / "mismatches.json").read_text())
    cards = sqlite3.connect(DATA_DIR / "cards.db")
    cards.row_factory = sqlite3.Row
    inv = sqlite3.connect(DATA_DIR / "inventory.db")
    inv.row_factory = sqlite3.Row

    staged, unresolved = [], []
    for m in mismatches:
        # resolve the correct catalog card: name + actual_set + actual_number
        rows = cards.execute(
            "SELECT id,name,set_name,number FROM cards WHERE LOWER(name)=? AND LOWER(set_name)=?",
            (m["card_name"].lower(), m["actual_set"].lower()),
        ).fetchall()
        cid = next((r["id"] for r in rows if _num(r["number"]) == _num(m["actual_number"])), None)
        if not cid:
            unresolved.append(m)
            continue
        # representative row's finish/condition (all rows of the listing share the fix)
        rep = inv.execute("SELECT finish,condition FROM inventory WHERE id=?", (m["row_ids"][0],)).fetchone()
        staged.append(
            {
                "key": f"photofix-{m['item_id']}",
                "item_id": m["item_id"],
                "correct_card_id": cid,
                "card_name": m["card_name"],
                "labeled_set": m["labeled_set"],
                "labeled_number": m["labeled_number"],
                "actual_set": m["actual_set"],
                "actual_number": m["actual_number"],
                "finish": rep["finish"] if rep else "",
                "condition": (rep["condition"] if rep else "") or "NM",
                "row_ids": m["row_ids"],
                "crop_path": m.get("crop_path"),
                "read_code": m.get("read_code"),
                "read_number": m.get("read_number"),
            }
        )

    (OUT / "pending_photo_fixes.jsonl").write_text("\n".join(json.dumps(s) for s in staged) + "\n")
    print(f"[stage] {len(staged)} photo fixes staged, {len(unresolved)} unresolved (no catalog card)")
    for m in unresolved:
        print(f"    unresolved: {m['item_id']} {m['card_name']} -> {m['actual_set']} {m['actual_number']}")


if __name__ == "__main__":
    main()
