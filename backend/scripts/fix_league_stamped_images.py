#!/usr/bin/env python3
"""Replace catalogue reference images that show a Pokémon League stamped print.

pokemontcg.io hosts a handful of XY-era scans taken from League promo copies —
the same card, but with the red "Pokémon League" logo printed over the artwork
(https://images.pokemontcg.io/xy4/31.png is Phantom Forces Zubat with a stamp).
The row itself is the right card, so identification still works (the stamp moves
the artwork phash by ~2), but every surface that shows the match — the review
panel, set coverage, listings — renders a card the seller does not have.

This script finds those rows by template-matching the League logo against the
stored reference image, then repairs each one from the Limitless CDN, which
carries the unstamped print:

    <CDN>/tpci/<PTCGO_CODE>/<CODE>_<nnn>_R_EN_LG.png

The replacement is verified to be stamp-free before anything is written, saved
under DATA_DIR/card_images/<card_id>.png (served by /card-images/<file>), and
the artwork hashes are recomputed from the clean scan.

Usage:
    python scripts/fix_league_stamped_images.py --set-ids xy4,xy5      # scan only
    python scripts/fix_league_stamped_images.py --card-ids xy4-31 --apply
    python scripts/fix_league_stamped_images.py --before 2018 --apply  # whole era
"""

from __future__ import annotations

import argparse
import io
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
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

TEMPLATE_PATH = Path(__file__).resolve().parent / "assets" / "league_stamp_template.png"
LIMITLESS_EN_CDN = "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/tpci"

# Template-match score above which the reference image is considered stamped.
# Measured on the XY block: a stamped scan matches at ~1.0, the best unstamped
# card sits at 0.37, so the midpoint is a wide, safe margin.
STAMP_THRESHOLD = 0.65

# The reference crop is a 245px-wide "small" scan; matching happens at that
# scale so the logo is the same size as the template regardless of source.
MATCH_WIDTH = 245


def _load_template() -> np.ndarray:
    img = Image.open(TEMPLATE_PATH).convert("RGB")
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


_TEMPLATE = _load_template()


def stamp_score(image: Image.Image) -> float:
    """Best League-logo template match within the lower-right of the artwork."""
    scale = MATCH_WIDTH / image.width
    resized = image.resize((MATCH_WIDTH, max(1, int(image.height * scale))), Image.LANCZOS)
    cv_img = cv2.cvtColor(np.array(resized), cv2.COLOR_RGB2BGR)
    h, w = cv_img.shape[:2]
    band = cv_img[int(h * 0.20) : int(h * 0.60), int(w * 0.55) : w]
    th, tw = _TEMPLATE.shape[:2]
    if band.shape[0] < th or band.shape[1] < tw:
        return 0.0
    return float(cv2.matchTemplate(band, _TEMPLATE, cv2.TM_CCOEFF_NORMED).max())


def fetch_image(url: str) -> Image.Image | None:
    try:
        resp = SESSION.get(url, timeout=30)
        if resp.status_code != 200:
            return None
        return Image.open(io.BytesIO(resp.content)).convert("RGB")
    except Exception:
        return None


def limitless_url(ptcgo_code: str, number: str) -> str | None:
    """Clean-print URL for an English card, or None when the number isn't plain.

    Secret rares and 'a'-suffixed variants don't map onto the CDN's zero-padded
    numbering, so they are left for manual handling rather than guessed at.
    """
    if not ptcgo_code or not number or not number.isdigit():
        return None
    return f"{LIMITLESS_EN_CDN}/{ptcgo_code}/{ptcgo_code}_{int(number):03d}_R_EN_LG.png"


def scan(rows: list[dict], workers: int) -> list[dict]:
    def check(row: dict) -> dict | None:
        image = fetch_image(row["image_url_small"])
        if image is None:
            print(f"  ! could not fetch {row['id']} ({row['image_url_small']})")
            return None
        score = stamp_score(image)
        return {**row, "score": score} if score >= STAMP_THRESHOLD else None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [r for r in pool.map(check, rows) if r]


def repair(row: dict, apply: bool) -> bool:
    url = limitless_url(row["set_ptcgo_code"], row["number"])
    if url is None:
        # Suffixed numbers ("124a") and promo numbering ("XY204") are the two
        # rows where the stamp belongs: the League variant of a set card, and
        # the Gym Badge promos handed out at leagues. Their scans are correct.
        print(f"  {row['id']}: number {row['number']!r} — League print is the real card, left as-is")
        return False

    clean = fetch_image(url)
    if clean is None:
        print(f"  {row['id']}: clean print not on the CDN ({url}) — skipped")
        return False

    clean_score = stamp_score(clean)
    if clean_score >= STAMP_THRESHOLD:
        print(f"  {row['id']}: replacement is stamped too (score {clean_score:.2f}) — skipped")
        return False

    local_name = f"{row['id'].replace('/', '_')}.png"
    served_url = f"/card-images/{local_name}"
    print(f"  {row['id']}: stamped {row['score']:.2f} -> clean {clean_score:.2f} via {url}")
    if not apply:
        return True

    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    clean.save(IMAGES_DIR / local_name)

    phash, pr, pg, pb = compute_artwork_phash(clean)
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--card-ids", help="Comma-separated card ids to check")
    parser.add_argument("--set-ids", help="Comma-separated set ids to check")
    parser.add_argument("--before", help="Only cards released before this date (e.g. 2018)")
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--apply", action="store_true", help="Write changes (default: report only)")
    args = parser.parse_args()

    where = ["language = 'en'", "game = 'pokemon'", "image_url_small LIKE 'http%'"]
    params: list[str] = []
    if args.card_ids:
        ids = [c.strip() for c in args.card_ids.split(",") if c.strip()]
        where.append(f"id IN ({','.join('?' for _ in ids)})")
        params.extend(ids)
    if args.set_ids:
        sets = [s.strip() for s in args.set_ids.split(",") if s.strip()]
        where.append(f"set_id IN ({','.join('?' for _ in sets)})")
        params.extend(sets)
    if args.before:
        where.append("set_release_date < ?")
        params.append(args.before)

    conn = get_connection()
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                f"SELECT id, number, set_id, set_ptcgo_code, image_url_small FROM cards WHERE {' AND '.join(where)}",
                params,
            )
        ]
    finally:
        conn.close()

    print(f"Checking {len(rows)} reference images for the Pokémon League stamp...")
    stamped = scan(rows, args.workers)
    if not stamped:
        print("No stamped reference images found.")
        return 0

    print(f"\n{len(stamped)} stamped reference image(s):")
    repaired = sum(repair(row, args.apply) for row in sorted(stamped, key=lambda r: r["id"]))
    verb = "repaired" if args.apply else "repairable (dry run — pass --apply to write)"
    print(f"\n{repaired}/{len(stamped)} {verb}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
