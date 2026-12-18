#!/usr/bin/env python3
"""Repair cross-language TCGplayer price contamination on Japanese Neo cards.

CAUSE
-----
``price_enrichment.enrich_cards`` grouped cards by ``set_id`` alone and, in its
write step, ran ``SELECT ... FROM cards WHERE set_id = ?`` with no language
filter. ``neo1``..``neo4`` are the only Pokemon set_ids shared *verbatim* between
English (TCGCSV category 3) and Japanese (category 85) cards. So whenever the
English Neo sets were enriched, the English category-3 index was matched to the
Japanese rows by card number and the English product's URL + prices were stamped
onto them. Every JA Neo row ended up carrying an English product: e.g.
``ja-neo1-006`` (サンカーン / Sunkern) pointed at ``pokemon-neo-genesis-heracross``
with a market of $192.90 — Heracross's 1st-Edition-Holofoil price.

The live bug is fixed separately (enrich_cards now keys by ``(set_id, language)``
and language-filters its write; ``find_jp_group_id`` gained explicit
``JP_GROUP_ID_OVERRIDES`` for neo1..neo4). This script repairs the already-poisoned
data.

WHAT IT DOES (per JA neo1..neo4 set)
------------------------------------
1. Clears the poisoned English link on every JA Neo row: ``tcgplayer_url``,
   ``tcgplayer_product_id`` and all price fields (market/low/mid/high +
   prices_json). These are English products and are never correct for a JA row.
2. Re-links each row by NAME. The Japanese Neo groups on TCGCSV carry no card
   Number in extendedData, so number-keyed matching is impossible. Each product's
   ``name`` field is the English card name (e.g. "Chikorita", "Dark Feraligatr"),
   so we match the normalized product name to the row's ``name_en``.
   * TRUST GUARD: some ``name_en`` values could themselves be English-copied
     poison (the same strategy-2 crossref bug that mislabelled other JA rows).
     Before matching, each row's Japanese ``name`` is resolved through the curated
     ``KNOWN_NAMES`` dictionary (via ``resolve_known_name`` / ``extract_suffix``).
     If the dictionary maps the JP name to a *different base species* than
     ``name_en``, ``name_en`` is corrected from the dictionary first (counted as
     ``en_fixed``). If the JP name is unknown to the dictionary the row is still
     matched by its existing ``name_en`` but counted as ``unverified``.
   * Neo4 has Dark/Light/Shining prefixed cards. Product names include the prefix
     and so should ``name_en``; matching is on the FULL normalized name with no
     species-only fallback (a prefix-stripped ``name_en`` simply won't match and is
     left NULL rather than mis-priced against the plain species).
3. Ambiguity is never guessed: if the normalized name matches 2+ products, or
   matches nothing, the row's price fields are left NULL and counted.
4. On a match, writes the Japanese product's URL, product_id and prices
   (market/low/mid/high + a prices_json subtype dict shaped exactly like the
   enrichment writes: ``{subTypeName: {market, low, mid, high, product_id}}``).

Nothing is deleted. The DB is backed up before any write (non-dry-run only).
Idempotent: values are compared before writing, so a second run reports 0 changes.

Usage:
    python -m scripts.fix_ja_neo_price_contamination --dry-run
    python -m scripts.fix_ja_neo_price_contamination
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from collections import Counter, defaultdict
from datetime import UTC, datetime

import requests

from app.db.database import DB_PATH, get_connection
from app.services.tcgcsv_api import (
    JP_GROUP_ID_OVERRIDES,
    POKEMON_JP_CATEGORY_ID,
    _pick_best_price,
)
from scripts.backfill_ja_name_en import resolve_known_name

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "PokemonCardLister/1.0"})

TCGCSV_BASE = "https://tcgcsv.com/tcgplayer"
NEO_SETS = ["neo1", "neo2", "neo3", "neo4"]

# Trailing English suffixes stripped to obtain a base species for the trust-guard
# comparison (so "Feraligatr ex" vs "Feraligatr" is not treated as a mismatch).
EN_SUFFIX_RE = re.compile(r"\s+(?:ex|EX|GX|V|VMAX|VSTAR|V-UNION|BREAK|LEGEND|Prism Star|δ|◇)\s*$")


def norm_name(name: str | None) -> str:
    """Normalize a card name for matching: lowercase, strip everything non-alnum."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def en_base(name_en: str | None) -> str:
    """Base species of an English name (drops a trailing ex/V-style suffix)."""
    return EN_SUFFIX_RE.sub("", name_en or "").strip().lower()


def _get(url: str) -> list[dict]:
    resp = SESSION.get(url, timeout=30)
    resp.raise_for_status()
    return resp.json().get("results", [])


def fetch_group(group_id: int) -> tuple[dict[str, int], set[str], dict[int, str], dict[int, list[dict]]]:
    """Fetch a JP group's products + prices.

    Returns:
      name_to_pid   -- normalized product name -> productId (first seen wins)
      dup_names     -- normalized names owned by >1 product (ambiguous)
      pid_to_url    -- productId -> product url
      pid_to_prices -- productId -> list of raw price objects
    """
    products = _get(f"{TCGCSV_BASE}/{POKEMON_JP_CATEGORY_ID}/{group_id}/products")
    prices = _get(f"{TCGCSV_BASE}/{POKEMON_JP_CATEGORY_ID}/{group_id}/prices")

    name_to_pid: dict[str, int] = {}
    dup_names: set[str] = set()
    pid_to_url: dict[int, str] = {}
    for p in products:
        pid = p.get("productId")
        if pid is None:
            continue
        pid_to_url[pid] = p.get("url", "") or ""
        key = norm_name(p.get("name"))
        if not key:
            continue
        if key in name_to_pid and name_to_pid[key] != pid:
            dup_names.add(key)
        else:
            name_to_pid.setdefault(key, pid)

    pid_to_prices: dict[int, list[dict]] = defaultdict(list)
    for pr in prices:
        pid = pr.get("productId")
        if pid is not None:
            pid_to_prices[pid].append(pr)

    return name_to_pid, dup_names, pid_to_url, pid_to_prices


def build_price_fields(pid: int, pid_to_url: dict[int, str], pid_to_prices: dict[int, list[dict]]) -> dict:
    """Build the DB price-field payload for a matched product.

    prices_json is shaped like enrichment writes: a subtype dict whose values
    carry market/low/mid/high/product_id. The headline market/low/mid/high are the
    best subtype (Holofoil > Normal > ...), mirroring _build_price_data.
    """
    subtypes: dict[str, dict] = {}
    for pr in pid_to_prices.get(pid, []):
        subtypes[pr.get("subTypeName", "Unknown")] = {
            "market": pr.get("marketPrice"),
            "low": pr.get("lowPrice"),
            "mid": pr.get("midPrice"),
            "high": pr.get("highPrice"),
            "product_id": pid,
        }
    best = _pick_best_price(subtypes)
    return {
        "url": pid_to_url.get(pid) or None,
        "product_id": pid,
        "market": best.get("market") if best else None,
        "low": best.get("low") if best else None,
        "mid": best.get("mid") if best else None,
        "high": best.get("high") if best else None,
        "prices_json": json.dumps(subtypes) if subtypes else None,
    }


_CLEARED_FIELDS = {
    "url": None,
    "product_id": None,
    "market": None,
    "low": None,
    "mid": None,
    "high": None,
    "prices_json": None,
}


def _current_fields(row) -> dict:
    return {
        "url": row["tcgplayer_url"],
        "product_id": row["tcgplayer_product_id"],
        "market": row["tcgplayer_price_market"],
        "low": row["tcgplayer_price_low"],
        "mid": row["tcgplayer_price_mid"],
        "high": row["tcgplayer_price_high"],
        "prices_json": row["tcgplayer_prices_json"],
    }


def _write_fields(conn, card_id: str, fields: dict) -> None:
    conn.execute(
        """UPDATE cards SET
            tcgplayer_url = ?,
            tcgplayer_product_id = ?,
            tcgplayer_price_market = ?,
            tcgplayer_price_low = ?,
            tcgplayer_price_mid = ?,
            tcgplayer_price_high = ?,
            tcgplayer_prices_json = ?,
            tcgplayer_updated_at = ?
        WHERE id = ?""",
        (
            fields["url"],
            fields["product_id"],
            fields["market"],
            fields["low"],
            fields["mid"],
            fields["high"],
            fields["prices_json"],
            datetime.now(UTC).isoformat(),
            card_id,
        ),
    )


def backup_db() -> None:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = DB_PATH.with_name(f"cards.db.bak-{ts}")
    shutil.copy2(DB_PATH, dest)
    print(f"Backed up {DB_PATH.name} -> {dest.name}")


def fix(*, dry_run: bool) -> None:
    conn = get_connection()
    try:
        if not dry_run:
            backup_db()

        totals: Counter = Counter()
        print(
            f"{'set':6} {'rows':>4} {'cleared':>7} {'relink':>6} {'noPrice':>7} "
            f"{'enFix':>5} {'unver':>5} {'ambig':>5} {'unmat':>5}"
        )
        for set_id in NEO_SETS:
            group_id = JP_GROUP_ID_OVERRIDES[set_id]
            name_to_pid, dup_names, pid_to_url, pid_to_prices = fetch_group(group_id)

            rows = conn.execute(
                """SELECT id, name, name_en, number, tcgplayer_url, tcgplayer_product_id,
                          tcgplayer_price_market, tcgplayer_price_low, tcgplayer_price_mid,
                          tcgplayer_price_high, tcgplayer_prices_json
                   FROM cards WHERE language = 'ja' AND set_id = ? ORDER BY number""",
                (set_id,),
            ).fetchall()

            c = Counter()
            for row in rows:
                current = _current_fields(row)
                had_poison = bool(current["url"]) and "pokemon-japan" not in (current["url"] or "")

                # --- TRUST GUARD: reconcile name_en against the JP name ---
                effective_name_en = row["name_en"]
                dict_en = resolve_known_name(row["name"]) if row["name"] else None
                if dict_en is not None:
                    if en_base(dict_en) != en_base(effective_name_en):
                        # Dictionary disagrees on the base species -> name_en is poison.
                        if not dry_run:
                            conn.execute("UPDATE cards SET name_en = ? WHERE id = ?", (dict_en, row["id"]))
                        effective_name_en = dict_en
                        c["en_fixed"] += 1
                    # else: dictionary confirms name_en (verified, not counted).
                elif effective_name_en:
                    # JP name unknown to the dictionary: trust name_en but flag it.
                    c["unverified"] += 1

                # --- match by name -> desired price fields ---
                key = norm_name(effective_name_en)
                if not key:
                    outcome, desired = "unmatched", dict(_CLEARED_FIELDS)
                elif key in dup_names:
                    outcome, desired = "ambiguous", dict(_CLEARED_FIELDS)
                elif key in name_to_pid:
                    outcome = "relinked"
                    desired = build_price_fields(name_to_pid[key], pid_to_url, pid_to_prices)
                else:
                    outcome, desired = "unmatched", dict(_CLEARED_FIELDS)

                c[outcome] += 1
                if outcome == "relinked" and desired["market"] is None and desired["prices_json"] is None:
                    c["relinked_no_price"] += 1
                if had_poison:
                    c["cleared"] += 1

                if desired != current:
                    if not dry_run:
                        _write_fields(conn, row["id"], desired)

            print(
                f"{set_id:6} {len(rows):4} {c['cleared']:7} {c['relinked']:6} {c['relinked_no_price']:7} "
                f"{c['en_fixed']:5} {c['unverified']:5} {c['ambiguous']:5} {c['unmatched']:5}"
            )
            for k, v in c.items():
                totals[k] += v

        if not dry_run:
            conn.commit()

        print("\n=== Summary ===")
        print(f"Cleared (poison removed): {totals['cleared']}")
        print(f"Relinked to JP product  : {totals['relinked']}  (of which no price yet: {totals['relinked_no_price']})")
        print(f"name_en fixed via dict  : {totals['en_fixed']}")
        print(f"unverified (dict blind) : {totals['unverified']}")
        print(f"ambiguous (>=2 products): {totals['ambiguous']}")
        print(f"unmatched (no product)  : {totals['unmatched']}")
        if dry_run:
            print("\nDry run complete. Re-run without --dry-run to apply.")
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Report changes without writing")
    args = parser.parse_args()
    fix(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
