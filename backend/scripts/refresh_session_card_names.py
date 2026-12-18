#!/usr/bin/env python3
"""Refresh stale Japanese card names snapshotted inside scan sessions.

Scan sessions store full card JSON snapshots (match + alternatives) in
``session_store.data``. The EN-crossref poisoning repaired by
``fix_ja_crossref_name_mislabels.py`` fixed ``cards.db``, but sessions saved
before the repair still display the poisoned ``name_en`` (e.g. ja-SVP-6
showing "Pawmot" instead of "Espathra") because the UI renders the snapshot,
not the live DB row.

This script walks every session's JSON, finds embedded card dicts whose ``id``
is a Japanese card (``ja-`` prefix), and rewrites their ``name`` / ``name_en``
fields to the current values in ``cards.db`` when they differ. Nothing else in
the snapshot is touched: match choices, confidence, prices, aspects and
listing state are preserved.

With ``--prices`` it ALSO refreshes the TCGplayer price fields
(``tcgplayer_url``, ``tcgplayer_price_market/low/mid/high``, ``tcgplayer_prices``,
``tcgplayer_product_id``) on embedded ``ja-neo1``..``ja-neo4`` card dicts from the
current DB. Those rows carried English-product prices from the cross-language
contamination bug (see ``fix_ja_neo_price_contamination.py``); this propagates the
repaired Japanese prices into any snapshot that captured a poisoned copy.

Idempotent: a second run reports zero changes.

Usage:
    python -m scripts.refresh_session_card_names --dry-run
    python -m scripts.refresh_session_card_names
    python -m scripts.refresh_session_card_names --prices
    python -m scripts.refresh_session_card_names --session-id session-...
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

DB_DIR = Path(__file__).resolve().parent.parent / "data"

# Japanese Neo sets whose prices were repaired by fix_ja_neo_price_contamination.py.
NEO_PREFIXES = ("ja-neo1-", "ja-neo2-", "ja-neo3-", "ja-neo4-")
# TCGplayer fields synced onto embedded ja-neo card dicts under --prices.
PRICE_FIELDS = (
    "tcgplayer_url",
    "tcgplayer_price_market",
    "tcgplayer_price_low",
    "tcgplayer_price_mid",
    "tcgplayer_price_high",
    "tcgplayer_product_id",
    "tcgplayer_prices",
)


def _load_ja_names(cards_conn: sqlite3.Connection) -> dict[str, tuple[str | None, str | None]]:
    rows = cards_conn.execute("SELECT id, name, name_en FROM cards WHERE language='ja'").fetchall()
    return {r[0]: (r[1] or None, r[2] or None) for r in rows}


def _load_neo_prices(cards_conn: sqlite3.Connection) -> dict[str, dict]:
    """{ja-neo card id: {price field: current DB value}} for ja-neo1..neo4 rows.

    ``tcgplayer_prices`` is serialized via the Card model so it matches the shape
    the app writes into fresh scan snapshots (finish-keyed CardPrices), not the
    raw ``tcgplayer_prices_json`` DB column.
    """
    from app.models.card import Card

    cards_conn.row_factory = sqlite3.Row
    rows = cards_conn.execute(
        "SELECT * FROM cards WHERE language='ja' AND set_id IN ('neo1','neo2','neo3','neo4')"
    ).fetchall()
    out: dict[str, dict] = {}
    for r in rows:
        card = Card.from_row(dict(r))
        prices = card.tcgplayer_prices.model_dump(mode="json", exclude_none=True) if card.tcgplayer_prices else None
        out[r["id"]] = {
            "tcgplayer_url": r["tcgplayer_url"],
            "tcgplayer_price_market": r["tcgplayer_price_market"],
            "tcgplayer_price_low": r["tcgplayer_price_low"],
            "tcgplayer_price_mid": r["tcgplayer_price_mid"],
            "tcgplayer_price_high": r["tcgplayer_price_high"],
            "tcgplayer_product_id": r["tcgplayer_product_id"],
            "tcgplayer_prices": prices,
        }
    return out


def _sync_prices(node: dict, card_id: str, prices: dict[str, dict]) -> bool:
    """Refresh TCGplayer fields on a ja-neo card dict from the DB. Returns True if changed."""
    if not card_id.startswith(NEO_PREFIXES) or card_id not in prices or "tcgplayer_url" not in node:
        return False
    db = prices[card_id]
    changed = False
    for field in PRICE_FIELDS:
        if node.get(field) != db[field]:
            node[field] = db[field]
            changed = True
    return changed


def _walk(
    node,
    names: dict[str, tuple[str | None, str | None]],
    prices: dict[str, dict] | None,
    touched: list[str],
) -> None:
    """Recursively fix name/name_en (and, when ``prices`` given, TCGplayer fields) on ja- card dicts."""
    if isinstance(node, dict):
        card_id = node.get("id")
        if (
            isinstance(card_id, str)
            and card_id.startswith("ja-")
            and card_id in names
            and ("name" in node or "name_en" in node)
        ):
            db_name, db_name_en = names[card_id]
            changed = False
            if db_name and node.get("name") != db_name:
                node["name"] = db_name
                changed = True
            if node.get("name_en") != db_name_en and "name_en" in node:
                node["name_en"] = db_name_en
                changed = True
            if prices is not None and _sync_prices(node, card_id, prices):
                changed = True
            if changed:
                touched.append(card_id)
        for value in node.values():
            _walk(value, names, prices, touched)
    elif isinstance(node, list):
        for item in node:
            _walk(item, names, prices, touched)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Report without writing")
    parser.add_argument("--session-id", help="Limit to one session")
    parser.add_argument(
        "--prices",
        action="store_true",
        help="Also refresh TCGplayer price fields on embedded ja-neo1..neo4 card dicts",
    )
    args = parser.parse_args()

    store_path = DB_DIR / "session_store.db"
    if not args.dry_run:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = store_path.with_name(f"session_store.db.bak-{stamp}")
        shutil.copy2(store_path, backup)
        print(f"Backup: {backup}")

    cards_conn = sqlite3.connect(DB_DIR / "cards.db", timeout=30)
    names = _load_ja_names(cards_conn)
    prices = _load_neo_prices(cards_conn) if args.prices else None
    cards_conn.close()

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
        _walk(session, names, prices, touched)
        if not touched:
            continue
        total_sessions += 1
        total_cards += len(touched)
        sample = ", ".join(sorted(set(touched))[:5])
        print(f"{row['id']}: {len(touched)} card snapshots refreshed ({sample}...)")
        if not args.dry_run:
            store.execute(
                "UPDATE session_store SET data=?, updated_at=? WHERE id=?",
                (
                    json.dumps(session),
                    datetime.now(UTC).isoformat(),
                    row["id"],
                ),
            )
    if not args.dry_run:
        store.commit()
    store.close()

    verb = "would refresh" if args.dry_run else "refreshed"
    print(f"\n{verb.capitalize()} {total_cards} card snapshots across {total_sessions} sessions")


if __name__ == "__main__":
    main()
