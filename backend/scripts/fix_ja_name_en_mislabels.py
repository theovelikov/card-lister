#!/usr/bin/env python3
"""Correct Japanese ``name_en`` values that were poisoned by the phash backfill.

The fresh-build pipeline used to run the fuzzy perceptual-hash backfill
(``backfill_name_en_phash``) BEFORE the deterministic dictionary/Pokedex
strategies (``run_all_strategies``). Because those strategies only fill rows
``WHERE name_en IS NULL``, any card the phash pass guessed wrong was then frozen
with that wrong English name. A fuzzy image match can land on a completely
different species, e.g. オーダイル (Feraligatr, ``ja-SV8a-034``) was tagged
"Regidrago", and 基本水エネルギー (Water Energy) was tagged "Scraggy".

Since ``Card.display_name`` is ``name_en or name``, these cards surface under the
wrong English name in the UI and on eBay listings -- they look missing.

``build_card_db.py`` now runs the deterministic strategies first and constrains
the phash pass with a Pokedex-agreement guard, so a fresh rebuild is correct.
This one-shot script repairs the *existing* committed-locally ``cards.db``
without the multi-hour full rebuild.

For each Japanese card it derives a high-confidence English base name from the
curated ``KNOWN_NAMES`` dictionary (keyed on the Japanese card name, after
stripping any ex/V suffix) and OVERWRITES ``name_en`` only when the current value
does not already contain that base species (compared whitespace-insensitively).
That precisely targets the cross-identity mislabels while leaving legitimately
suffixed/prefixed names (e.g. "Feraligatr ex", "Iono's Bellibolt ex",
"Team Rocket's Nidoran") untouched.

Only the dictionary tier is used -- deliberately NOT a Pokedex-number fallback,
because cards with no Japanese name (alt-art / secret rares) carry unreliable
Pokedex numbers that produce bogus "corrections". Nothing is deleted. Idempotent:
a second run reports zero changes.

Usage:
    python -m scripts.fix_ja_name_en_mislabels --dry-run
    python -m scripts.fix_ja_name_en_mislabels
"""

from __future__ import annotations

import argparse
import re

from app.db.database import get_connection
from scripts.backfill_ja_name_en import KNOWN_NAMES, extract_suffix, resolve_known_name


def _norm(s: str) -> str:
    """Whitespace-insensitive, case-insensitive key for species comparison."""
    return re.sub(r"\s+", "", s).lower()


def _expected_base(ja_name: str) -> str | None:
    """English base species/name from the curated dictionary, or None.

    Strips any ex/V-style suffix first so e.g. "リーフィアex" resolves via "リーフィア".
    """
    if not ja_name:
        return None
    base_ja, _suffix = extract_suffix(ja_name)
    return KNOWN_NAMES.get(base_ja)


def fix(*, dry_run: bool) -> None:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, name, name_en FROM cards WHERE language = 'ja' AND name_en IS NOT NULL AND name_en != ''"
        ).fetchall()

        fixed = 0
        for row in rows:
            ja_name = row["name"] or ""
            current = row["name_en"] or ""

            base = _expected_base(ja_name)
            if not base:
                continue  # no high-confidence dictionary anchor; leave as-is
            if _norm(base) in _norm(current):
                continue  # already correct (possibly prefixed/suffixed)

            # Authoritative corrected name (keeps ex/V suffix); fall back to the base
            # species, but never write something that lacks the expected species.
            corrected = resolve_known_name(ja_name) or base
            if _norm(base) not in _norm(corrected):
                corrected = base
            if corrected == current:
                continue

            print(
                f"  {row['id']:24} {ja_name or '(empty)':16} "
                f"{current!r} -> {corrected!r}" + ("  [dry-run]" if dry_run else "")
            )
            if not dry_run:
                conn.execute(
                    "UPDATE cards SET name_en = ? WHERE id = ?",
                    (corrected, row["id"]),
                )
            fixed += 1

        if not dry_run:
            conn.commit()

        print(
            f"\n{'Would fix' if dry_run else 'Fixed'} {fixed} mislabeled Japanese name_en values ({len(rows)} scanned)."
        )
        if dry_run:
            print("Dry run complete. Run without --dry-run to apply.")
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Report fixes without writing")
    args = parser.parse_args()
    fix(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
