#!/usr/bin/env python3
"""Tier-1: deterministic suspect flagging for modern-era card matches.

Streams every saved session card whose match lands in a modern set and, using only
the stored OCR ``set_verification`` evidence + the identical-art twin index, flags
the ones that warrant a photo re-check. Emits ``tier1_suspects.jsonl`` — one record
per suspect, storing a *pointer* (session_id, card_index) plus the candidate correct
cards, never the base64 scan blob.

A card is a SUSPECT if any rule fires:
  HOT  R1  matched to a 2026 reprint set (me2pt5/me3/me4) AND has an identical-art twin
  HOT  R2  OCR total_matches == False AND has a twin (printed /total contradicts the set)
  HOT  R3  OCR verified == False AND has a twin
  HOT  R4  OCR number strong-matches a twin's number but NOT the matched card's number
  WARM R5  verified == False, no twin (some other mis-ID, not a reprint twin)
  WARM R6  total_matches == False, no twin
  WARM R7  matched to a reprint set, no twin, not OCR-verified

Cards that OCR-verify on number+total with no identical-art twin are NOT suspects
(genuine) and never reach a vision agent.

Usage:
    python -m scripts.verify_modern_matches.tier1_flag            # all sessions
    python -m scripts.verify_modern_matches.tier1_flag --session-id <id>
    python -m scripts.verify_modern_matches.tier1_flag --user-id <uid>
    python -m scripts.verify_modern_matches.tier1_flag --stats-only
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.services.identification.ocr_number_matching import _ocr_number_strong_match
from scripts.verify_modern_matches import common

MAX_CANDIDATES = 6


def _as_str(v) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def _evaluate(matched_id: str, sv: dict, cat: common.Catalog) -> tuple[list[str], str] | None:
    """Return (flags, band) if the card is a suspect, else None.

    ``sv`` is the stored set_verification dict (possibly empty)."""
    me = cat.cards.get(matched_id)
    if me is None or not cat.is_modern(me.set_id):
        return None

    twins = cat.twins_of(matched_id)
    has_twin = bool(twins)
    verified = sv.get("verified")
    total_matches = sv.get("total_matches")
    ocr_number = _as_str(sv.get("ocr_number"))

    flags: list[str] = []
    # HOT rules — identical-art twins make phash blind; the printed number/total
    # is the only disambiguator, so any doubt warrants a photo check.
    if me.set_id in common.REPRINT_SET_IDS and has_twin:
        flags.append("R1")
    if total_matches is False and has_twin:
        flags.append("R2")
    if verified is False and has_twin:
        flags.append("R3")
    if ocr_number and has_twin:
        hits_twin = any(_ocr_number_strong_match(ocr_number, t.number) for t in twins)
        hits_me = _ocr_number_strong_match(ocr_number, me.number)
        if hits_twin and not hits_me:
            flags.append("R4")

    hot = bool(flags)

    # WARM rules — no identical-art twin, so a wrong match is a different failure
    # class (mis-OCR, near-miss phash); still worth a look but lower priority.
    if verified is False and not has_twin:
        flags.append("R5")
    if total_matches is False and not has_twin:
        flags.append("R6")
    if me.set_id in common.REPRINT_SET_IDS and not has_twin and verified is not True:
        flags.append("R7")

    if not flags:
        return None
    return flags, ("HOT" if hot else "WARM")


def _candidates(matched_id: str, alt_ids: list[str], cat: common.Catalog) -> list[dict]:
    """Matched card + identical-art twins + stored alternatives, deduped, ranked,
    capped, each tagged by relationship to the match:

      rel="self"  the current match itself
      rel="twin"  an identical-artwork reprint in another set (same Pokemon/art);
                  ONLY these are safe targets for OCR number/total auto-remap.
      rel="alt"   a different card the matcher also considered (may be a different
                  Pokemon entirely) — vision-only context, never OCR-remapped.
    """
    me = cat.cards.get(matched_id)
    twin_map = {t.id: t for t in cat.twins_of(matched_id)}
    ordered: list[str] = [matched_id, *twin_map.keys(), *[a for a in alt_ids if a]]
    out: list[dict] = []
    seen: set[str] = set()
    for cid in ordered:
        if cid in seen:
            continue
        c = cat.cards.get(cid)
        if c is None:
            continue
        seen.add(cid)
        brief = common.card_brief(c)
        brief["image_url_large"] = c.image_url_large
        if cid == matched_id:
            brief["rel"] = "self"
        elif cid in twin_map:
            brief["rel"] = "twin"
            brief["phash_dist"] = twin_map[cid].phash_dist
            brief["dhash_dist"] = twin_map[cid].dhash_dist
        else:
            brief["rel"] = "alt"
        brief["same_name"] = bool(me) and c.name_norm == me.name_norm
        out.append(brief)
        if len(out) >= MAX_CANDIDATES:
            break
    return out


def _scan_session(
    session_id: str,
    user_id: str,
    data: dict,
    cat: common.Catalog,
) -> list[dict]:
    suspects: list[dict] = []
    for idx, card in enumerate(data.get("cards", [])):
        result = card.get("result") or {}
        top = result.get("top_match") or {}
        matched = top.get("card") or {}
        matched_id = matched.get("id")
        if not matched_id:
            continue
        sv = top.get("set_verification") or {}
        verdict = _evaluate(matched_id, sv, cat)
        if verdict is None:
            continue
        flags, band = verdict
        alt_ids = [(a.get("card") or {}).get("id") for a in (result.get("alternatives") or [])]
        listing = card.get("listing") or {}
        me = cat.cards[matched_id]
        # Photo quality determines whether vision can read the set number:
        #  fullres (/uploads original ~600px) -> readable; thumb (146x200 base64) -> not.
        prev = card.get("preview")
        if isinstance(prev, str) and prev.startswith("/uploads/"):
            photo_kind = "fullres"
        elif isinstance(prev, str) and prev.startswith("data:"):
            photo_kind = "thumb"
        elif isinstance(prev, str) and prev.startswith("http"):
            photo_kind = "http"
        else:
            photo_kind = "none"
        suspects.append(
            {
                "session_id": session_id,
                "user_id": user_id,
                "card_index": idx,
                "scan_card_id": card.get("id"),
                "band": band,
                "flags": flags,
                "has_preview": bool(card.get("preview")),
                "has_back_preview": bool(card.get("backPreview")),
                "photo_kind": photo_kind,
                "ebay_listing_id": listing.get("ebay_listing_id"),
                "ebay_published": bool(listing.get("ebay_published")),
                "current_match": common.card_brief(me),
                "sv": {
                    "ocr_number": sv.get("ocr_number"),
                    "ocr_total": sv.get("ocr_total"),
                    "number_matches": sv.get("number_matches"),
                    "total_matches": sv.get("total_matches"),
                    "verified": sv.get("verified"),
                },
                "candidates": _candidates(matched_id, alt_ids, cat),
            }
        )
    return suspects


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--session-id", help="flag a single session")
    ap.add_argument("--user-id", help="flag all sessions for one user")
    ap.add_argument("--stats-only", action="store_true", help="print counts; do not write the manifest")
    ap.add_argument("--out", type=Path, default=common.SUSPECTS_PATH, help="manifest output path")
    args = ap.parse_args()

    cards_conn = common.cards_connection()
    store = sqlite3.connect(common.session_store_path(), timeout=30)
    store.row_factory = sqlite3.Row
    try:
        cat = common.load_catalog(cards_conn)
        print(
            f"[catalog] {len(cat.cards)} EN cards | {len(cat.modern_set_ids)} modern set_ids "
            f"(series={common.MODERN_SERIES}, release>={common.MODERN_RELEASE_FLOOR}, +{sorted(common.REPRINT_SET_IDS)})"
        )

        if args.session_id:
            rows = store.execute(
                "SELECT id, user_id, data FROM session_store WHERE id=?", (args.session_id,)
            ).fetchall()
        elif args.user_id:
            rows = store.execute(
                "SELECT id, user_id, data FROM session_store WHERE user_id=?", (args.user_id,)
            ).fetchall()
        else:
            rows = store.execute("SELECT id, user_id, data FROM session_store").fetchall()
        print(f"[scan] {len(rows)} session(s)")

        band_counts: Counter[str] = Counter()
        flag_counts: Counter[str] = Counter()
        set_pair_counts: Counter[str] = Counter()
        live_count = 0
        no_preview = 0
        total_modern = 0
        all_suspects: list[dict] = []

        for r in rows:
            try:
                data = json.loads(r["data"])
            except (json.JSONDecodeError, TypeError) as e:
                print(f"  ERROR parsing {r['id']}: {e}")
                continue
            # cheap pre-count of in-scope matches for context
            for card in data.get("cards", []):
                mid = ((card.get("result") or {}).get("top_match") or {}).get("card", {}).get("id")
                if mid and cat.is_modern(cat.cards.get(mid).set_id if cat.cards.get(mid) else None):
                    total_modern += 1
            suspects = _scan_session(r["id"], r["user_id"], data, cat)
            for s in suspects:
                band_counts[s["band"]] += 1
                for f in s["flags"]:
                    flag_counts[f] += 1
                if s["ebay_listing_id"]:
                    live_count += 1
                if not s["has_preview"]:
                    no_preview += 1
                cur_set = s["current_match"]["set_id"]
                top_cand = next((c for c in s["candidates"] if c["id"] != s["current_match"]["id"]), None)
                if top_cand:
                    set_pair_counts[f"{cur_set} -> {top_cand['set_id']}"] += 1
            all_suspects.extend(suspects)

        print(f"\n[scope] {total_modern} session matches land in a modern set")
        print(f"[suspects] {len(all_suspects)} flagged  (HOT={band_counts['HOT']} WARM={band_counts['WARM']})")
        print(f"[suspects] {live_count} live on eBay | {no_preview} have NO scan photo (need_human)")
        print(f"[flags] {dict(sorted(flag_counts.items()))}")
        print("[top mislabel set-pairs]")
        for pair, n in set_pair_counts.most_common(15):
            print(f"    {pair}: {n}")

        if not args.stats_only:
            common.ensure_out_dir()
            with open(args.out, "w") as fh:
                for s in all_suspects:
                    fh.write(json.dumps(s) + "\n")
            print(f"\n[done] wrote {len(all_suspects)} suspect(s) -> {args.out}")
        else:
            print("\n[stats-only] no manifest written")
    finally:
        cards_conn.close()
        store.close()


if __name__ == "__main__":
    main()
