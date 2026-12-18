#!/usr/bin/env python3
"""Replace catalogue reference images that show another card's artwork.

A few pokemontcg.io scans are hybrids: the card frame and text belong to the
row, but the artwork window is another print's picture. Jungle Electrode
(https://images.pokemontcg.io/base2/18_hires.png) carries the Base Set /
Base Set 2 Electrode artwork — smiling, rainbow rays — instead of Jungle's
angry Electrode on orange rays. The wrong artwork is worse than a cosmetic
problem: every hash in the row is computed from the artwork region, so real
copies of the card can never match it, and whatever the matcher does pick is
wrong by construction.

--scan finds the class the same way it was found by hand: an artwork hash that
sits on top of another card which shares the name but not the attacks or HP
(a genuine reprint shares both, so it is not flagged).

Repairs come from pkmncards, which hosts the WOTC-era prints the pokemontcg.io
scans are missing, and are verified before anything is written: the new artwork
has to actually differ from the stored hash, and it has to stop colliding with
the card whose picture had been sitting in the row.

Usage:
    python -m scripts.fix_hybrid_artwork_images --scan --before 2004
    python -m scripts.fix_hybrid_artwork_images --card-ids base2-18
    python -m scripts.fix_hybrid_artwork_images --card-ids base2-18 --apply
"""

from __future__ import annotations

import argparse
import io
import itertools
import json
import re
import sys
from pathlib import Path

from PIL import Image

_BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BACKEND_DIR))

from app.db.database import get_connection
from scripts.cardbuild.image_hash import (
    IMAGES_DIR,
    SESSION,
    compute_artwork_dhash,
    compute_artwork_hue_phash,
    compute_artwork_phash,
)

PKMNCARDS_CARD_URL = "https://pkmncards.com/card/{slug}/"

# Artwork phash distance at or below which two rows are showing the same
# picture. Measured on the Jungle Electrode case: the hybrid scan sits 2 from
# the Base Set 2 print it was taken from, while the correct Jungle artwork is
# 20 away from its own holo sibling once foil is in play.
SAME_ART_DISTANCE = 6

# Distance a replacement must move to count as a different picture.
CHANGED_ART_DISTANCE = 8


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def attack_names(attacks_json: str | None) -> tuple[str, ...]:
    try:
        return tuple(sorted(a.get("name", "") for a in json.loads(attacks_json or "[]")))
    except Exception:
        return ()


def same_card_text(a: dict, b: dict) -> bool:
    """True when two rows print the same rules text — a genuine reprint."""
    return attack_names(a["attacks_json"]) == attack_names(b["attacks_json"]) and (a["hp"] or "") == (b["hp"] or "")


def find_collisions(rows: list[dict]) -> list[tuple[dict, dict, int]]:
    """Same-name rows sitting on the same artwork while printing different text."""
    by_name: dict[str, list[dict]] = {}
    for row in rows:
        by_name.setdefault(row["name"], []).append(row)

    hits = []
    for group in by_name.values():
        for a, b in itertools.combinations(group, 2):
            distance = hamming(a["phash"], b["phash"])
            if distance <= SAME_ART_DISTANCE and not same_card_text(a, b):
                hits.append((a, b, distance))
    return sorted(hits, key=lambda h: h[2])


def slugify(text: str) -> str:
    text = text.lower().replace("é", "e").replace("&", "and")
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", text)).strip("-")


def pkmncards_slug(row: dict) -> str | None:
    """pkmncards card slug: <name>-<set name>-<ptcgo code>-<number>."""
    if not row["set_ptcgo_code"] or not row["number"]:
        return None
    return "-".join(
        (
            slugify(row["name"]),
            slugify(row["set_name"]),
            row["set_ptcgo_code"].lower(),
            row["number"].lower(),
        )
    )


def pkmncards_image(row: dict) -> tuple[Image.Image, str] | None:
    """Fetch the pkmncards scan for a row, or None when it cannot be located."""
    slug = pkmncards_slug(row)
    if slug is None:
        return None

    page_url = PKMNCARDS_CARD_URL.format(slug=slug)
    try:
        page = SESSION.get(page_url, timeout=30)
        if page.status_code != 200:
            print(f"  {row['id']}: no pkmncards page at {page_url} ({page.status_code})")
            return None
        # The scan is the only upload whose filename is the card's own slug.
        match = re.search(
            rf"https://pkmncards\.com/wp-content/uploads/{re.escape(slug)}[^\"' ]*\.(?:jpg|png)",
            page.text,
        )
        if not match:
            print(f"  {row['id']}: pkmncards page has no scan for {slug}")
            return None
        image_url = match.group(0)
        resp = SESSION.get(image_url, timeout=30)
        if resp.status_code != 200:
            print(f"  {row['id']}: scan fetch failed ({resp.status_code}) {image_url}")
            return None
        return Image.open(io.BytesIO(resp.content)).convert("RGB"), image_url
    except Exception as exc:
        print(f"  {row['id']}: pkmncards fetch error ({exc})")
        return None


def repair(row: dict, twins: list[dict], apply: bool) -> bool:
    fetched = pkmncards_image(row)
    if fetched is None:
        return False
    clean, image_url = fetched

    phash, pr, pg, pb = compute_artwork_phash(clean)
    moved = hamming(phash, row["phash"])
    if moved < CHANGED_ART_DISTANCE:
        print(f"  {row['id']}: replacement artwork is the stored one (moved {moved}) — skipped")
        return False

    for twin in twins:
        distance = hamming(phash, twin["phash"])
        if distance <= SAME_ART_DISTANCE:
            print(f"  {row['id']}: replacement still collides with {twin['id']} ({distance}) — skipped")
            return False

    twin_note = ", ".join(f"{t['id']} now {hamming(phash, t['phash'])}" for t in twins)
    print(
        f"  {row['id']}: {row['phash']} -> {phash} (moved {moved}{'; ' + twin_note if twin_note else ''}) via {image_url}"
    )
    if not apply:
        return True

    local_name = f"{row['id'].replace('/', '_')}.png"
    served_url = f"/card-images/{local_name}"
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    clean.save(IMAGES_DIR / local_name)

    dhash, dr, dg, db = compute_artwork_dhash(clean)
    hue = compute_artwork_hue_phash(clean)
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE cards SET image_url_small=?, image_url_large=?, "
            "phash=?, phash_r=?, phash_g=?, phash_b=?, "
            "dhash=?, dhash_r=?, dhash_g=?, dhash_b=?, hue_phash=? WHERE id=?",
            (served_url, served_url, phash, pr, pg, pb, dhash, dr, dg, db, hue, row["id"]),
        )
        conn.commit()
    finally:
        conn.close()
    return True


def load_rows(card_ids: list[str] | None, set_ids: list[str] | None, before: str | None) -> list[dict]:
    where = ["language = 'en'", "game = 'pokemon'", "phash IS NOT NULL"]
    params: list[str] = []
    if card_ids:
        where.append(f"id IN ({','.join('?' for _ in card_ids)})")
        params.extend(card_ids)
    if set_ids:
        where.append(f"set_id IN ({','.join('?' for _ in set_ids)})")
        params.extend(set_ids)
    if before:
        where.append("set_release_date < ?")
        params.append(before)

    conn = get_connection()
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT id, name, number, set_id, set_name, set_ptcgo_code, hp, attacks_json, "
                f"phash, image_url_small FROM cards WHERE {' AND '.join(where)}",
                params,
            )
        ]
    finally:
        conn.close()


def twins_of(row: dict, before: str | None) -> list[dict]:
    """Rows whose artwork the given row is currently sitting on."""
    conn = get_connection()
    try:
        others = [
            dict(r)
            for r in conn.execute(
                "SELECT id, name, number, set_id, set_name, hp, attacks_json, phash FROM cards "
                "WHERE language='en' AND game='pokemon' AND phash IS NOT NULL AND name=? AND id!=?",
                (row["name"], row["id"]),
            )
        ]
    finally:
        conn.close()
    return [o for o in others if hamming(o["phash"], row["phash"]) <= SAME_ART_DISTANCE and not same_card_text(o, row)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scan", action="store_true", help="Report artwork collisions instead of repairing")
    parser.add_argument("--card-ids", help="Comma-separated card ids to repair")
    parser.add_argument("--set-ids", help="Comma-separated set ids to limit --scan")
    parser.add_argument("--before", help="Only cards released before this date (e.g. 2004)")
    parser.add_argument("--apply", action="store_true", help="Write changes (default: report only)")
    args = parser.parse_args()

    card_ids = [c.strip() for c in (args.card_ids or "").split(",") if c.strip()]
    set_ids = [s.strip() for s in (args.set_ids or "").split(",") if s.strip()]

    if args.scan:
        rows = load_rows(None, set_ids, args.before)
        print(f"Scanning {len(rows)} rows for artwork borrowed from another print...")
        hits = find_collisions(rows)
        if not hits:
            print("No artwork collisions found.")
            return 0
        print(f"\n{len(hits)} collision(s) — one of each pair is showing the other's artwork:")
        for a, b, distance in hits:
            print(
                f"  {distance:2d}  {a['id']} ({a['set_name']} #{a['number']}, hp{a['hp']}, {attack_names(a['attacks_json'])})"
                f"  ==  {b['id']} ({b['set_name']} #{b['number']}, hp{b['hp']}, {attack_names(b['attacks_json'])})"
            )
        return 0

    if not card_ids:
        parser.error("--card-ids is required unless --scan is passed")

    rows = load_rows(card_ids, None, None)
    missing = set(card_ids) - {r["id"] for r in rows}
    for card_id in sorted(missing):
        print(f"  {card_id}: no such card row")

    print(f"Repairing {len(rows)} reference image(s) from pkmncards...")
    repaired = sum(repair(row, twins_of(row, args.before), args.apply) for row in rows)
    verb = "repaired" if args.apply else "repairable (dry run — pass --apply to write)"
    print(f"\n{repaired}/{len(rows)} {verb}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
