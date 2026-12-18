#!/usr/bin/env python3
"""Strip bogus non-Pokemon condition estimates from saved scan sessions.

``estimate_condition`` reads the English Pokemon card back and nothing else, but
until the game gate was added it ran on every back scan. A real Magic back is
brown and abstains on its own -- but the physical back of a DOUBLE-FACED card is
another card front, and a blue Magic frame clears the blue-border gate. That
graded a mint "Aberrant Researcher // Perfected Form" as DMG, and the review page
auto-applied it to the listing (condition DMG, price x0.40).

This removes ``condition_estimate`` from every non-Pokemon card snapshot and,
only when it is safe to do so, reverts the condition the estimate auto-applied:

  * the user never edited it       (``condition_manually_set`` falsy)
  * the listing is not published   (no ``ebay_published`` / ``ebay_listing_id``)
  * the condition still equals the bogus estimate

The price is recomputed from the reverted condition unless it was set by hand. A
user's own grade is never touched.

Idempotent: a second run reports zero changes.

Usage:
    python -m scripts.fix_mtg_condition_estimates               # dry run
    python -m scripts.fix_mtg_condition_estimates --apply
    python -m scripts.fix_mtg_condition_estimates --session-id session-...
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import app.db.inventory_db  # noqa: F401  (resolves settings_db circular import)
from app.db.session_store_db import _SQLITE_PATH, _build_summary, _get_conn, _upsert_sqlite
from app.models.card import Card, EbayExportSettings
from app.services.price_enrichment import compute_listing_price

# Mirrors frontend types/settings.ts CONDITIONS — the review page's dropdown ids.
CONDITION_IDS = {"NM": 3000, "LP": 4000, "MP": 5000, "HP": 6000, "DMG": 7000}


def _fix_card(card: dict, settings: EbayExportSettings) -> str | None:
    """Drop a non-Pokemon estimate and revert what it auto-applied. Returns a log line."""
    result = card.get("result") or {}
    estimate = result.get("condition_estimate")
    if not estimate:
        return None
    card_data = (result.get("top_match") or {}).get("card") or {}
    if (card_data.get("game") or "pokemon") == "pokemon":
        return None

    result.pop("condition_estimate", None)
    label = f"{card_data.get('id') or card.get('id')} ({card_data.get('name')})"
    note = f"{label}: estimate {estimate.get('condition')} removed"

    listing = card.get("listing")
    if not listing:
        return note
    if listing.get("condition_manually_set"):
        return f"{note}; condition {listing.get('condition')} kept (set by hand)"
    if listing.get("ebay_published") or listing.get("ebay_listing_id"):
        return f"{note}; condition {listing.get('condition')} kept (published)"
    if listing.get("condition") != estimate.get("condition"):
        return f"{note}; condition {listing.get('condition')} kept (no longer the estimate)"

    target = settings.default_condition or "NM"
    if listing["condition"] == target:
        return note
    note += f"; condition {listing['condition']} -> {target}"
    listing["condition"] = target
    listing["condition_id"] = CONDITION_IDS.get(target, listing.get("condition_id"))
    if not listing.get("price_manually_set"):
        price = compute_listing_price(Card.model_validate(card_data), settings, target, listing.get("finish") or "")
        if price is not None and price != listing.get("price"):
            note += f"; price {listing.get('price')} -> {price}"
            listing["price"] = price
    return note


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the repairs (default: dry run)")
    ap.add_argument("--session-id", help="limit to one session")
    args = ap.parse_args()

    if args.apply:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = _SQLITE_PATH.with_name(f"session_store.db.bak-{stamp}")
        shutil.copy2(_SQLITE_PATH, backup)
        print(f"Backup: {backup}")

    conn = _get_conn()
    if args.session_id:
        rows = conn.execute("SELECT id, user_id, data FROM session_store WHERE id=?", (args.session_id,)).fetchall()
    else:
        rows = conn.execute("SELECT id, user_id, data FROM session_store").fetchall()

    total_cards = 0
    total_sessions = 0
    for row in rows:
        try:
            session = json.loads(row["data"])
        except (TypeError, json.JSONDecodeError):
            continue
        settings = EbayExportSettings.model_validate(session.get("settings") or {})
        notes = [n for n in (_fix_card(c, settings) for c in session.get("cards", [])) if n]
        if not notes:
            continue
        total_sessions += 1
        total_cards += len(notes)
        print(f"\n{row['id']}")
        for note in notes:
            print(f"  {note}")
        if args.apply:
            _upsert_sqlite(conn, row["user_id"], session, _build_summary(session))
    if args.apply:
        conn.commit()
    conn.close()

    verb = "repaired" if args.apply else "would repair"
    print(f"\n{verb} {total_cards} cards across {total_sessions} sessions")
    if not args.apply:
        print("dry run -- nothing written (pass --apply to write)")


if __name__ == "__main__":
    main()
