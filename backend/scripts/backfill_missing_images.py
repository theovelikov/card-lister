#!/usr/bin/env python3
"""
Backfill missing image URLs and hashes for Japanese cards.

Finds cards with no image_url_large, constructs Limitless CDN URLs,
downloads images, and computes all hash variants (phash, dhash, hue_phash).

Usage:
    python scripts/backfill_missing_images.py [--set-ids SV11B,SV11W] [--workers 8] [--dry-run]
"""

import argparse
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db.database import DB_PATH

LIMITLESS_CDN = "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/tpc"
IMAGES_DIR = Path(__file__).resolve().parent.parent / "data" / "card_images"

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "PokemonCardLister/1.0"})


def get_missing_cards(conn: sqlite3.Connection, set_ids: list[str] | None) -> list[dict]:
    query = "SELECT id, number, set_id FROM cards WHERE language = 'ja' AND image_url_large IS NULL"
    params: list[str] = []
    if set_ids:
        placeholders = ",".join("?" for _ in set_ids)
        query += f" AND set_id IN ({placeholders})"
        params.extend(set_ids)
    rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def construct_limitless_url(set_id: str, number: str) -> tuple[str, str]:
    num = number.lstrip("0") or "0"
    large = f"{LIMITLESS_CDN}/{set_id}/{set_id}_{num}_R_JP_LG.png"
    small = f"{LIMITLESS_CDN}/{set_id}/{set_id}_{num}_R_JP_SM.png"
    return large, small


def download_image(card_id: str, url: str) -> tuple[str, bytes | None]:
    try:
        resp = SESSION.get(url, timeout=30)
        resp.raise_for_status()
        return card_id, resp.content
    except Exception:
        return card_id, None


def compute_hashes(img: Image.Image) -> dict:
    import cv2
    import imagehash
    import numpy as np

    from app.services.preprocessing import STANDARD_CROP

    w, h = img.size
    sl, st, sr, sb = STANDARD_CROP
    artwork = img.crop((int(w * sl), int(h * st), int(w * sr), int(h * sb)))
    artwork = artwork.resize((128, 128), Image.LANCZOS)

    phash = str(imagehash.phash(artwork, hash_size=8))
    r, g, b = artwork.split()[:3]
    phash_r = str(imagehash.phash(r, hash_size=8))
    phash_g = str(imagehash.phash(g, hash_size=8))
    phash_b = str(imagehash.phash(b, hash_size=8))

    dhash = str(imagehash.dhash(artwork, hash_size=8))
    dhash_r = str(imagehash.dhash(r, hash_size=8))
    dhash_g = str(imagehash.dhash(g, hash_size=8))
    dhash_b = str(imagehash.dhash(b, hash_size=8))

    hsv = cv2.cvtColor(np.array(artwork), cv2.COLOR_RGB2HSV)
    hue_img = Image.fromarray(hsv[:, :, 0])
    hue_phash = str(imagehash.phash(hue_img, hash_size=8))

    return {
        "phash": phash,
        "phash_r": phash_r,
        "phash_g": phash_g,
        "phash_b": phash_b,
        "dhash": dhash,
        "dhash_r": dhash_r,
        "dhash_g": dhash_g,
        "dhash_b": dhash_b,
        "hue_phash": hue_phash,
    }


def main():
    parser = argparse.ArgumentParser(description="Backfill missing JA card images and hashes")
    parser.add_argument("--set-ids", type=str, help="Comma-separated set IDs to target (e.g. SV11B,SV11W)")
    parser.add_argument("--workers", type=int, default=8, help="Download workers (default: 8)")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be done without changing anything")
    args = parser.parse_args()

    set_ids = [s.strip() for s in args.set_ids.split(",")] if args.set_ids else None

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row

    cards = get_missing_cards(conn, set_ids)
    if not cards:
        print("No cards with missing images found.")
        return

    by_set: dict[str, int] = {}
    for c in cards:
        by_set[c["set_id"]] = by_set.get(c["set_id"], 0) + 1
    print(f"Found {len(cards)} cards missing images:")
    for sid, count in sorted(by_set.items(), key=lambda x: -x[1]):
        print(f"  {sid}: {count}")

    if args.dry_run:
        print("\nDry run — no changes made.")
        return

    IMAGES_DIR.mkdir(parents=True, exist_ok=True)

    # Reconcile orphaned image files (rename ja-SV11B-9.png -> ja-SV11B-009.png)
    import re as _re

    db_ids = {r["id"] for r in conn.execute("SELECT id FROM cards WHERE language = 'ja'").fetchall()}
    renamed = 0
    for f in IMAGES_DIR.iterdir():
        if not f.name.startswith("ja-") or not f.name.endswith(".png"):
            continue
        card_id = f.stem
        if card_id in db_ids:
            continue
        m = _re.match(r"^(ja-[A-Za-z0-9]+-?)(\d+)$", card_id)
        if not m:
            continue
        prefix, num_str = m.group(1), m.group(2)
        padded = num_str.zfill(3)
        if padded == num_str:
            continue
        new_id = f"{prefix}{padded}"
        if new_id in db_ids:
            dst = IMAGES_DIR / f"{new_id}.png"
            if not dst.exists():
                f.rename(dst)
                renamed += 1
    if renamed:
        print(f"Renamed {renamed} orphaned image files to match TCGdex card IDs.")

    # Build download tasks (skip cards that already have a local image after reconciliation)
    # Also validate per-set with HEAD request to avoid 404-hammering old sets
    from collections import defaultdict

    by_set: dict[str, list[dict]] = defaultdict(list)
    for card in cards:
        filepath = IMAGES_DIR / f"{card['id'].replace('/', '_')}.png"
        if filepath.exists() and filepath.stat().st_size > 0:
            continue
        by_set[card["set_id"]].append(card)

    valid_sets: set[str] = set()
    for sid in by_set:
        test_url = f"{LIMITLESS_CDN}/{sid}/{sid}_1_R_JP_LG.png"
        try:
            resp = SESSION.head(test_url, timeout=10)
            if resp.status_code < 400:
                valid_sets.add(sid)
        except Exception:
            pass

    skipped = len(by_set) - len(valid_sets)
    if skipped:
        skipped_count = sum(len(by_set[s]) for s in by_set if s not in valid_sets)
        print(f"Skipping {skipped} sets ({skipped_count} cards) — no Limitless CDN coverage.")

    tasks = []
    for sid in valid_sets:
        for card in by_set[sid]:
            url_large, url_small = construct_limitless_url(card["set_id"], card["number"])
            tasks.append({"card": card, "url_large": url_large, "url_small": url_small})

    # Download images in parallel
    print(f"\nDownloading {len(tasks)} images ({args.workers} workers)...")
    downloaded = 0
    failed = 0
    results: dict[str, dict] = {}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(download_image, t["card"]["id"], t["url_large"]): t for t in tasks}
        for i, future in enumerate(as_completed(futures)):
            task = futures[future]
            card_id, content = future.result()
            if content:
                results[card_id] = {"content": content, "task": task}
                downloaded += 1
            else:
                failed += 1
            done = i + 1
            if done % 50 == 0 or done == len(tasks):
                print(f"  Progress: {done}/{len(tasks)} (ok={downloaded}, 404/fail={failed})")

    print(f"\nDownloaded {downloaded} images, {failed} not available on CDN.")

    # Process reconciled files (renamed but not yet in results)
    reconciled_tasks = []
    for card in cards:
        card_id = card["id"]
        if card_id in results:
            continue
        filepath = IMAGES_DIR / f"{card_id.replace('/', '_')}.png"
        if filepath.exists() and filepath.stat().st_size > 0:
            url_large, url_small = construct_limitless_url(card["set_id"], card["number"])
            reconciled_tasks.append(
                {"card": card, "url_large": url_large, "url_small": url_small, "filepath": filepath}
            )

    # Save downloaded images, compute hashes, update DB
    all_items = []
    for card_id, data in results.items():
        filepath = IMAGES_DIR / f"{card_id.replace('/', '_')}.png"
        filepath.write_bytes(data["content"])
        all_items.append((card_id, data["task"], filepath))
    for rt in reconciled_tasks:
        all_items.append((rt["card"]["id"], rt, rt["filepath"]))

    print(f"\nComputing hashes and updating database for {len(all_items)} cards...")
    hashed = 0
    hash_failed = 0

    for card_id, task, filepath in all_items:
        try:
            img = Image.open(filepath).convert("RGB")
            hashes = compute_hashes(img)
        except Exception as e:
            print(f"  Hash failed for {card_id}: {e}")
            hash_failed += 1
            continue

        conn.execute(
            """UPDATE cards SET
                image_url_large=?, image_url_small=?,
                phash=?, phash_r=?, phash_g=?, phash_b=?,
                dhash=?, dhash_r=?, dhash_g=?, dhash_b=?,
                hue_phash=?
            WHERE id=?""",
            (
                task["url_large"],
                task["url_small"],
                hashes["phash"],
                hashes["phash_r"],
                hashes["phash_g"],
                hashes["phash_b"],
                hashes["dhash"],
                hashes["dhash_r"],
                hashes["dhash_g"],
                hashes["dhash_b"],
                hashes["hue_phash"],
                card_id,
            ),
        )
        hashed += 1

    conn.commit()
    conn.close()

    print(f"\nDone. Updated {hashed} cards with images and hashes.")
    if hash_failed:
        print(f"  {hash_failed} cards failed hash computation.")
    if failed:
        print(f"  {failed} cards had no image on Limitless CDN (may not be available yet).")
    print("\nRestart the server to reload the hash index.")


if __name__ == "__main__":
    main()
