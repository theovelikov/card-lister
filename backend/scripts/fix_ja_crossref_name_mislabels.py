#!/usr/bin/env python3
"""Repair Japanese ``name_en`` values wholesale-copied from English cards.

``strategy_2_set_number_crossref`` in ``backfill_ja_name_en.py`` was meant to
cross-reference *Trainer/Energy* cards by set+number, but the SQL carried no
supertype filter. So for every Japanese card with ``name_en IS NULL`` it copied
the English card's ``name`` whenever ``LOWER(set_id)+number`` (2a) or
``set_name+number`` (2b) matched. Japanese set numbering does not line up with
English numbering, so ~2000 Japanese Pokemon rows inherited a completely wrong
English species, e.g. ``ja-SVP-6`` is クエスパトラ (Espathra) but the DB carried
``name=''`` with ``name_en='Pawmot'`` (copied from EN ``svp-6``).

Because ``Card.display_name`` is ``name_en or name`` and these rows also have an
empty Japanese ``name``, they surface under the wrong English species in the UI
and on eBay -- they look like a different card entirely.

This one-shot repair uses limitlesstcg's Japanese list view as ground truth:

  https://limitlesstcg.com/cards/jp/{SET_ID}?display=list

which returns an HTML table (Set | No. | Name | ...) of the real Japanese names.
For each affected set it:

1. Detects poisoned rows -- ``language='ja'`` Pokemon rows with an empty ``name``
   whose ``name_en`` equals the English card's ``name`` at the same
   ``LOWER(set_id)+number`` OR ``set_name+number`` (numbers compared with leading
   zeros stripped).
2. Fetches the limitless list once (polite 0.5s between sets) and builds a
   number -> Japanese-name map.
3. Fills the empty ``name`` on every JA row in the set from that map (additive,
   safe -- the Japanese display name is always an improvement).
4. Recomputes ``name_en`` for the poisoned rows from the Japanese name:
     (a) the curated ``KNOWN_NAMES`` dictionary via ``resolve_known_name``
         (handles ex/V suffixes, Mega/possessive prefixes);
     (b) consensus -- the majority ``name_en`` of *other* JA rows in the DB that
         share the identical Japanese ``name`` and are not themselves poisoned
         (rescues Trainers/Items and possessive-owner Pokemon);
     (c) if neither resolves, ``name_en`` is set to NULL -- the accurate Japanese
         display name beats a confidently-wrong English one -- and counted as
         unresolved in the summary.
5. Leaves ``name_en`` untouched when the recomputed value already matches (the
   crossref happened to be correct), keeping the script idempotent: a second run
   reports zero changes because the poisoned rows now have a non-empty ``name``
   and drop out of the detection query.

Nothing is deleted. The DB is backed up before any write (non-dry-run only).

Usage:
    python -m scripts.fix_ja_crossref_name_mislabels --dry-run
    python -m scripts.fix_ja_crossref_name_mislabels
"""

from __future__ import annotations

import argparse
import html
import re
import shutil
import time
from collections import Counter, defaultdict
from datetime import datetime

import requests

from app.db.database import DB_PATH, get_connection
from scripts.backfill_ja_name_en import KNOWN_NAMES, extract_suffix, resolve_known_name  # noqa: F401

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "PokemonCardLister/1.0"})

LIST_URL = "https://limitlesstcg.com/cards/jp/{set_id}?display=list"

# The list view renders each card as a No. cell followed by a Name cell, both
# plain ``<td><a href="/cards/jp/{set}/{num}">...</a></td>`` (the Type cell that
# follows carries ``class="md-only"`` so it is never captured). Group 1 is the
# canonical number from the href; group 2 is the Japanese name.
ROW_RE = re.compile(
    r'<td><a href="/cards/jp/[^"/]+/([^"]+)">[^<]*</a></td>\s*'
    r'<td><a href="/cards/jp/[^"/]+/[^"]+">([^<]*)</a></td>'
)

# Trailing English suffixes stripped to obtain a base species for consensus.
EN_SUFFIX_RE = re.compile(r"\s+(?:ex|EX|GX|V|VMAX|VSTAR|V-UNION|BREAK|LEGEND|Prism Star|δ|◇)\s*$")


def norm_num(number: str | None) -> str | None:
    """Normalize a card number for comparison: int when numeric, else lowercased."""
    if number is None:
        return None
    number = number.strip()
    if re.fullmatch(r"0*\d+", number):
        return str(int(number))
    return number.lower()


def fetch_jp_names(set_id: str) -> dict[str, str] | None:
    """Fetch the limitless JP list view for ``set_id`` -> {norm_number: jp_name}.

    Returns None if the request fails so the caller can report the set as missing.
    """
    try:
        resp = SESSION.get(LIST_URL.format(set_id=set_id), timeout=25)
    except requests.RequestException as exc:
        print(f"    ! fetch error for {set_id}: {exc}")
        return None
    if resp.status_code != 200:
        print(f"    ! fetch {set_id} returned HTTP {resp.status_code}")
        return None

    mapping: dict[str, str] = {}
    for raw_num, raw_name in ROW_RE.findall(resp.text):
        name = html.unescape(raw_name).strip()
        if name:
            mapping[norm_num(raw_num)] = name
    return mapping


def _en_base(name_en: str) -> str:
    """Base species of an English name (drops a trailing ex/V-style suffix)."""
    return EN_SUFFIX_RE.sub("", name_en).strip()


def resolve_en(
    jp_name: str,
    consensus_exact: dict[str, Counter],
    consensus_base: dict[str, Counter],
) -> str | None:
    """Best English name for a Japanese card name, or None if unresolved."""
    # (a) curated dictionary (re-attaches ex/V suffixes and owner prefixes)
    resolved = resolve_known_name(jp_name)
    if resolved:
        return resolved

    # (b) consensus -- exact Japanese-name match against non-poisoned rows
    exact = consensus_exact.get(jp_name)
    if exact:
        return exact.most_common(1)[0][0]

    # (b') consensus on the base name, re-attaching the current card's suffix
    base_jp, en_suffix = extract_suffix(jp_name)
    base = consensus_base.get(base_jp)
    if base:
        return f"{base.most_common(1)[0][0]}{en_suffix}"

    return None


def _load_en_lookups(conn) -> tuple[dict, dict]:
    """(LOWER(set_id), norm_number) -> {names} and (set_name, norm_number) -> {names}."""
    by_set_id: dict[tuple[str, str], set[str]] = defaultdict(set)
    by_set_name: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in conn.execute(
        "SELECT set_id, set_name, number, name FROM cards WHERE language = 'en' AND game = 'pokemon'"
    ):
        nn = norm_num(row["number"])
        by_set_id[(row["set_id"].lower(), nn)].add(row["name"])
        by_set_name[(row["set_name"], nn)].add(row["name"])
    return by_set_id, by_set_name


def _detect_poisoned(conn, by_set_id, by_set_name) -> list[dict]:
    """JA Pokemon rows with empty name whose name_en was copied from an EN card."""
    rows = conn.execute(
        """
        SELECT id, set_id, set_name, number, name_en
        FROM cards
        WHERE language = 'ja' AND game = 'pokemon'
          AND (name = '' OR name IS NULL)
          AND name_en IS NOT NULL AND name_en != ''
        """
    ).fetchall()
    poisoned = []
    for row in rows:
        nn = norm_num(row["number"])
        name_en = row["name_en"]
        if name_en in by_set_id.get((row["set_id"].lower(), nn), ()) or name_en in by_set_name.get(
            (row["set_name"], nn), ()
        ):
            poisoned.append(dict(row))
    return poisoned


def _build_consensus(conn, poisoned_ids: set[str]) -> tuple[dict, dict]:
    """Japanese-name -> Counter(name_en) maps from clean (non-poisoned) JA rows."""
    exact: dict[str, Counter] = defaultdict(Counter)
    base: dict[str, Counter] = defaultdict(Counter)
    for row in conn.execute(
        """
        SELECT id, name, name_en FROM cards
        WHERE language = 'ja' AND game = 'pokemon'
          AND name IS NOT NULL AND name != ''
          AND name_en IS NOT NULL AND name_en != ''
        """
    ):
        if row["id"] in poisoned_ids:
            continue
        exact[row["name"]][row["name_en"]] += 1
        base_jp, _ = extract_suffix(row["name"])
        base[base_jp][_en_base(row["name_en"])] += 1
    return exact, base


def backup_db() -> None:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = DB_PATH.with_name(f"cards.db.bak-{ts}")
    shutil.copy2(DB_PATH, dest)
    print(f"Backed up {DB_PATH.name} -> {dest.name}")


def fix(*, dry_run: bool) -> None:
    conn = get_connection()
    try:
        by_set_id, by_set_name = _load_en_lookups(conn)
        poisoned = _detect_poisoned(conn, by_set_id, by_set_name)
        poisoned_ids = {p["id"] for p in poisoned}
        consensus_exact, consensus_base = _build_consensus(conn, poisoned_ids)

        by_set: dict[str, list[dict]] = defaultdict(list)
        for p in poisoned:
            by_set[p["set_id"]].append(p)

        print(f"Detected {len(poisoned)} poisoned rows across {len(by_set)} sets.\n")

        if not dry_run:
            backup_db()

        totals = Counter()
        failed_sets: list[str] = []
        # per-set tallies: poisoned, name_filled, en_fixed, en_nulled, en_left
        print(f"{'set':8} {'pois':>5} {'nameFill':>9} {'enFix':>6} {'enNull':>7} {'enSame':>7}")
        for set_id in sorted(by_set):
            jp_map = fetch_jp_names(set_id)
            time.sleep(0.5)
            if jp_map is None:
                failed_sets.append(set_id)
                print(f"{set_id:8}  FETCH FAILED -- skipped")
                continue

            # (3) additive name fill for EVERY empty-name JA row in this set
            name_filled = 0
            empties = conn.execute(
                """
                SELECT id, number FROM cards
                WHERE language = 'ja' AND game = 'pokemon' AND set_id = ?
                  AND (name = '' OR name IS NULL)
                """,
                (set_id,),
            ).fetchall()
            for row in empties:
                jp = jp_map.get(norm_num(row["number"]))
                if not jp:
                    continue
                if not dry_run:
                    conn.execute("UPDATE cards SET name = ? WHERE id = ?", (jp, row["id"]))
                name_filled += 1

            # (4) recompute name_en for poisoned rows only
            en_fixed = en_nulled = en_left = en_nojp = 0
            for p in by_set[set_id]:
                jp = jp_map.get(norm_num(p["number"]))
                if not jp:
                    en_nojp += 1
                    continue
                new_en = resolve_en(jp, consensus_exact, consensus_base)
                current = p["name_en"]
                if new_en is None:
                    if current is None:
                        en_left += 1  # already NULL
                        continue
                    if not dry_run:
                        conn.execute("UPDATE cards SET name_en = NULL WHERE id = ?", (p["id"],))
                    en_nulled += 1
                elif new_en == current:
                    en_left += 1  # (5) idempotent -- crossref was correct
                else:
                    if not dry_run:
                        conn.execute("UPDATE cards SET name_en = ? WHERE id = ?", (new_en, p["id"]))
                    en_fixed += 1

            totals["poisoned"] += len(by_set[set_id])
            totals["name_filled"] += name_filled
            totals["en_fixed"] += en_fixed
            totals["en_nulled"] += en_nulled
            totals["en_left"] += en_left
            totals["en_nojp"] += en_nojp
            print(
                f"{set_id:8} {len(by_set[set_id]):5} {name_filled:9} {en_fixed:6} {en_nulled:7} {en_left:7}"
                + (f"  (no JP name for {en_nojp})" if en_nojp else "")
            )

        if not dry_run:
            conn.commit()

        print("\n=== Summary ===")
        print(f"Poisoned rows detected : {totals['poisoned']}")
        print(f"Names filled           : {totals['name_filled']}")
        print(f"name_en fixed          : {totals['en_fixed']}")
        print(f"name_en NULLed (unresolved): {totals['en_nulled']}")
        print(f"name_en left as-is (already correct): {totals['en_left']}")
        if totals["en_nojp"]:
            print(f"poisoned w/o limitless JP name: {totals['en_nojp']}")
        if failed_sets:
            print(f"\n!! Sets whose limitless fetch FAILED (not processed): {', '.join(failed_sets)}")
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
