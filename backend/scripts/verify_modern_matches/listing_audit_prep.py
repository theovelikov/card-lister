#!/usr/bin/env python3
"""Prep for the listing-photo re-audit (closes the gap: the original audit only
checked scan sessions, never already-listed inventory).

For every LISTED inventory card sitting on a "twin-ambiguous" set/number (art is
byte-identical to a card in another set, so only the printed number/set-code
disambiguates), this:
  1. builds a per-listing work item with its twin candidates,
  2. downloads the eBay listing photo,
  3. crops + upscales the bottom strip where the set code + collector number print.

Output: data/verify_modern_matches/listing_audit/worklist.json  + crops/<item>.jpg
Read-only against eBay (uses stored image_url; no API writes).
"""

from __future__ import annotations

import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.config import DATA_DIR

OUT = DATA_DIR / "verify_modern_matches" / "listing_audit"
CROPS = OUT / "crops"
PHASH_MAX = 6  # hamming distance: <= means "same artwork"
SKIP_NAMES = {
    "grass energy",
    "fire energy",
    "water energy",
    "lightning energy",
    "psychic energy",
    "fighting energy",
    "darkness energy",
    "metal energy",
    "fairy energy",
    "double colorless energy",
}


def _ham(a: str, b: str) -> int:
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except ValueError:
        return 99


def build_worklist() -> list[dict]:
    cards = sqlite3.connect(DATA_DIR / "cards.db")
    cards.row_factory = sqlite3.Row
    # index catalog by lowercase name -> rows (only need names present in inventory)
    inv = sqlite3.connect(DATA_DIR / "inventory.db")
    inv.row_factory = sqlite3.Row
    listed = inv.execute(
        """SELECT id,ebay_item_id,card_name,set_name,card_number,image_url,storage_location
           FROM inventory
           WHERE status='available' AND ebay_item_id IS NOT NULL AND ebay_item_id!=''
                 AND card_name!='' AND image_url IS NOT NULL AND image_url!=''"""
    ).fetchall()

    names = {r["card_name"].lower() for r in listed if r["card_name"].lower() not in SKIP_NAMES}
    name_cards: dict[str, list] = {}
    for n in names:
        rs = cards.execute(
            "SELECT name,set_name,number,set_ptcgo_code,phash FROM cards WHERE LOWER(name)=? AND phash!=''",
            (n,),
        ).fetchall()
        if rs:
            name_cards[n] = rs

    def candidates(name: str, set_name: str, number: str) -> list[dict]:
        rs = name_cards.get(name.lower(), [])
        self_ = next(
            (c for c in rs if c["set_name"].lower() == set_name.lower() and str(c["number"]).lower() == number.lower()),
            None,
        )
        if not self_:
            return []
        out = [{"set_name": self_["set_name"], "code": self_["set_ptcgo_code"], "number": str(self_["number"])}]
        for c in rs:
            if c["set_name"] == self_["set_name"]:
                continue
            if _ham(c["phash"], self_["phash"]) <= PHASH_MAX:
                out.append({"set_name": c["set_name"], "code": c["set_ptcgo_code"], "number": str(c["number"])})
        return out if len(out) > 1 else []

    # one work item per listing (its rows share one photo / one card identity)
    by_listing: dict[str, dict] = {}
    for r in listed:
        cand = candidates(r["card_name"], r["set_name"], str(r["card_number"]))
        if not cand:
            continue
        item = r["ebay_item_id"]
        if item not in by_listing:
            by_listing[item] = {
                "item_id": item,
                "card_name": r["card_name"],
                "labeled_set": r["set_name"],
                "labeled_number": str(r["card_number"]),
                "candidates": cand,
                "image_url": r["image_url"],
                "row_ids": [],
                "storage": [],
            }
        by_listing[item]["row_ids"].append(r["id"])
        by_listing[item]["storage"].append(r["storage_location"])
    return list(by_listing.values())


def fetch_and_crop(items: list[dict]) -> None:
    from PIL import Image

    CROPS.mkdir(parents=True, exist_ok=True)
    ok = fail = 0
    for it in items:
        dst = CROPS / f"{it['item_id']}.jpg"
        it["crop_path"] = str(dst)
        if dst.exists():
            ok += 1
            continue
        try:
            raw = OUT / f"_raw_{it['item_id']}.jpg"
            req = urllib.request.Request(it["image_url"], headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw.write_bytes(resp.read())
            im = Image.open(raw).convert("RGB")
            w, h = im.size
            # bottom 28% strip holds set code + collector number on modern cards
            crop = im.crop((0, int(h * 0.72), w, h))
            scale = max(1, 900 // max(1, crop.width))
            if scale > 1:
                crop = crop.resize((crop.width * scale, crop.height * scale))
            crop.save(dst, "JPEG", quality=85)
            raw.unlink(missing_ok=True)
            ok += 1
        except Exception as e:
            it["crop_error"] = str(e)
            fail += 1
    print(f"[prep] crops ready: {ok}, failed: {fail}")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    items = build_worklist()
    print(f"[prep] {len(items)} listings to audit")
    fetch_and_crop(items)
    (OUT / "worklist.json").write_text(json.dumps(items, indent=2))
    print(f"[prep] wrote {OUT / 'worklist.json'}")


if __name__ == "__main__":
    main()
