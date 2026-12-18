#!/usr/bin/env python3
"""Remove phantom duplicate Scarlet & Violet Energies cards and remap references.

`sve-33 … sve-40` are byte-identical duplicate imports of `sve-25 … sve-32`
(same TCGPlayer productId / image / url).  They were created by a second build
run of ``fetch_energy_reprint_cards`` back when it deduped on the
number-derived card id instead of the productId, so the 8 Shrouded Fable
reverse-holo energies got re-imported under fresh numbers 33-40.  The importer
is now productId-deduped (see build_card_db.py), so this one-shot only has to
clean up the rows that already exist.

For each N in 33..40 the canonical card is `sve-(N-8)` (the subtraction keeps
the energy type, since both ranges follow the same _ENERGY_TYPE_ORDER).

Steps (every write gated by --dry-run):
  1. session_store.db : in any session that references a reprint energy
     (sve-25..40), remap dup card dicts (id/number 33->25 … 40->32) and refresh
     the price + image fields of *all* SVE card dicts from cards.db (session load
     refreshes images but not prices, so the missing TCG Mkt price must be baked
     in). Fields are built via Card.from_row().model_dump() so the normalized
     variant-key format matches how sessions are stored.
  2. inventory.db     : shift SVE energy rows numbered 33-40 down by 8.
  3. cards.db         : delete sve-33 … sve-40.
  4. re-enrich the surviving SVE cards.

Idempotent: once the dup rows are gone, every step is a no-op.

Usage:
    python -m scripts.dedup_sve_energies --dry-run
    python -m scripts.dedup_sve_energies
"""

from __future__ import annotations

import argparse
import json
import sqlite3

from app.db.database import DB_DIR, get_connection
from app.models.card import Card
from app.services.price_enrichment import enrich_cards
from app.services.tcgcsv_api import product_id_from_url

DUP_NUMS = range(33, 41)  # 33..40
DUP_IDS = {f"sve-{n}" for n in DUP_NUMS}
# Reprint energies (native SVE is 1-24; reprints are 25-40, of which 33-40 are
# the phantom dups). Sessions referencing any of these are refreshed so the
# previously-unpriced reprints show their restored TCG Mkt price.
REPRINT_IDS = {f"sve-{n}" for n in range(25, 41)}
SET_NAME_LIKE = "%Scarlet & Violet Energ%"


def _is_sve_card_dict(obj: object) -> bool:
    return (
        isinstance(obj, dict)
        and isinstance(obj.get("id"), str)
        and obj["id"].startswith("sve-")
        and ("set_id" in obj or "number" in obj)
    )


_REFRESH_FIELDS = (
    "number",
    "image_url_small",
    "image_url_large",
    "tcgplayer_url",
    "tcgplayer_price_market",
    "tcgplayer_price_low",
    "tcgplayer_price_mid",
    "tcgplayer_price_high",
    "tcgplayer_prices",
)


def _load_canon_map(conn: sqlite3.Connection) -> dict[str, dict]:
    """Build {sve_id: refresh_fields} for every SURVIVING SVE card (numbers 1-32).

    Fields are produced via Card.from_row(...).model_dump() — the exact path the
    app uses to serialize a card into a session — so the baked tcgplayer_prices
    use normalized variant keys ("reverse_holofoil"), matching how sessions are
    stored, not the raw TCGCSV subtype names ("Reverse Holofoil") in cards.db.
    """
    rows = conn.execute("SELECT * FROM cards WHERE set_id='sve' AND language='en'").fetchall()
    canon: dict[str, dict] = {}
    for r in rows:
        if r["number"].isdigit() and int(r["number"]) in DUP_NUMS:
            continue  # skip the dup rows themselves; they get deleted
        dumped = Card.from_row(dict(r)).model_dump(exclude_none=True)
        canon[r["id"]] = {f: dumped.get(f) for f in _REFRESH_FIELDS}
    return canon


def _verify_dups(conn: sqlite3.Connection) -> None:
    """Assert each surviving dup shares its canonical card's productId."""
    rows = {
        r["id"]: r["tcgplayer_url"]
        for r in conn.execute("SELECT id, tcgplayer_url FROM cards WHERE set_id='sve' AND language='en'").fetchall()
    }
    for n in DUP_NUMS:
        dup_id, canon_id = f"sve-{n}", f"sve-{n - 8}"
        if dup_id not in rows:
            continue  # already deleted -> idempotent
        if canon_id not in rows:
            raise SystemExit(f"ABORT: canonical {canon_id} missing for dup {dup_id}")
        dpid, cpid = product_id_from_url(rows[dup_id]), product_id_from_url(rows[canon_id])
        if dpid != cpid:
            raise SystemExit(f"ABORT: {dup_id} productId {dpid} != {canon_id} productId {cpid}; not a true duplicate")


def _remap_card_dict(card: dict, canon: dict[str, dict]) -> bool:
    """Remap a single SVE card dict in place. Returns True if anything changed."""
    cid = card["id"]
    target_id = f"sve-{int(cid.split('-')[1]) - 8}" if cid in DUP_IDS else cid
    fields = canon.get(target_id)
    if fields is None:
        return False
    before = json.dumps(card, sort_keys=True)
    card["id"] = target_id
    card.update(fields)
    return json.dumps(card, sort_keys=True) != before


def remap_sessions(cards_conn: sqlite3.Connection, dry_run: bool) -> None:
    canon = _load_canon_map(cards_conn)
    path = DB_DIR / "session_store.db"
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        like = " OR ".join("data LIKE ?" for _ in REPRINT_IDS)
        params = [f'%"{d}"%' for d in REPRINT_IDS]
        rows = conn.execute(f"SELECT id, data FROM session_store WHERE {like}", params).fetchall()
        print(f"[session_store] {len(rows)} session(s) reference reprint energies")
        for r in rows:
            data = json.loads(r["data"])
            changed = 0

            def _walk(o):
                nonlocal changed
                if _is_sve_card_dict(o):
                    if _remap_card_dict(o, canon):
                        changed += 1
                if isinstance(o, dict):
                    for v in o.values():
                        _walk(v)
                elif isinstance(o, list):
                    for v in o:
                        _walk(v)

            _walk(data)
            print(f"  {r['id']}: {changed} card dict(s) remapped/refreshed")
            if not dry_run and changed:
                conn.execute(
                    "UPDATE session_store SET data=? WHERE id=?",
                    (json.dumps(data), r["id"]),
                )
        if not dry_run:
            conn.commit()
    finally:
        conn.close()


def remap_inventory(dry_run: bool) -> None:
    path = DB_DIR / "inventory.db"
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """SELECT id, card_number FROM inventory
                WHERE set_name LIKE ? AND CAST(card_number AS INTEGER) BETWEEN 33 AND 40""",
            (SET_NAME_LIKE,),
        ).fetchall()
        print(f"[inventory] {len(rows)} SVE energy row(s) numbered 33-40")
        for r in rows:
            print(f"  inv#{r['id']}: {r['card_number']} -> {int(r['card_number']) - 8}")
        if not dry_run and rows:
            conn.execute(
                """UPDATE inventory
                    SET card_number = CAST(CAST(card_number AS INTEGER) - 8 AS TEXT)
                    WHERE set_name LIKE ? AND CAST(card_number AS INTEGER) BETWEEN 33 AND 40""",
                (SET_NAME_LIKE,),
            )
            conn.commit()
    finally:
        conn.close()


def delete_dup_cards(conn: sqlite3.Connection, dry_run: bool) -> None:
    ph = ",".join("?" for _ in DUP_IDS)
    existing = [
        r["id"]
        for r in conn.execute(f"SELECT id FROM cards WHERE id IN ({ph}) AND language='en'", list(DUP_IDS)).fetchall()
    ]
    print(f"[cards] deleting {len(existing)} dup card row(s): {sorted(existing)}")
    if not dry_run and existing:
        conn.execute(f"DELETE FROM cards WHERE id IN ({ph}) AND language='en'", list(DUP_IDS))
        conn.commit()


def reenrich(conn: sqlite3.Connection, dry_run: bool) -> None:
    ids = [r["id"] for r in conn.execute("SELECT id FROM cards WHERE set_id='sve' AND language='en'").fetchall()]
    print(f"[enrich] refreshing prices for {len(ids)} surviving SVE card(s)")
    if not dry_run:
        enrich_cards(ids, force=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="print changes without writing")
    args = ap.parse_args()
    if args.dry_run:
        print("=== DRY RUN (no writes) ===")

    conn = get_connection()
    try:
        _verify_dups(conn)
        # Order matters: remap references BEFORE deleting the cards they point at.
        remap_sessions(conn, args.dry_run)
        remap_inventory(args.dry_run)
        delete_dup_cards(conn, args.dry_run)
        reenrich(conn, args.dry_run)
    finally:
        conn.close()
    print("=== done ===" if not args.dry_run else "=== dry run complete ===")


if __name__ == "__main__":
    main()
