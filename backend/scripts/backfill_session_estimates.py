#!/usr/bin/env python3
"""Backfill condition/finish estimates onto an existing review session.

The estimators normally run only inside the scan watcher at ingestion time
(scan_watcher.py). Sessions scanned before the estimators existed have no
condition_estimate/finish_estimate on their cards. This script re-runs both
estimators from the RAW scans (the watcher's _processed/ folder — NOT the
normalize_scan-enhanced upload previews) and writes results into the session
blob so the review page shows the badges.

Raw files are resolved by joining each card's preview/backPreview basename
onto --raw-dir. Estimates are suggest-only fields; nothing else on the card
is touched.

Usage:
    .venv/bin/python scripts/backfill_session_estimates.py \
        --session-id watcher-w1-box5-27 \
        --raw-dir "$HOME/Documents/Pokemon Card Lister/EBAY/Box5-27/_processed" \
        [--user-id dev-user] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import app.db.inventory_db  # noqa: F401  (resolves settings_db circular import)
from app.db.session_store_db import _build_summary, _get_conn, _upsert_sqlite
from app.models.card import Card, EbayExportSettings
from app.services.condition_estimation import estimate_condition
from app.services.finish_estimation import available_finishes_for_card_dict, estimate_finish
from app.services.price_enrichment import compute_listing_price

# Mirrors frontend types/settings.ts CONDITIONS — the review page's dropdown ids.
CONDITION_IDS = {"NM": 3000, "LP": 4000, "MP": 5000, "HP": 6000, "DMG": 7000}


def _open_raw(raw_dir: Path, preview: str | None) -> Image.Image | None:
    if not preview or preview.startswith("data:"):
        return None
    path = raw_dir / Path(preview).name
    if not path.is_file():
        return None
    try:
        return Image.open(path).convert("RGB")
    except Exception:
        return None


def _back_from_front(raw_dir: Path, front_preview: str | None, front_names: set[str]) -> Image.Image | None:
    """Back raw derived from the front's scan number (watcher pairs are
    front=img_N, back=img_N+1). Needed for old sessions whose backPreview is
    an inline data URI instead of an uploads path. In a fronts-only batch
    img_N+1 is the NEXT CARD'S FRONT, not a back — feeding it to the condition
    estimator produces garbage grades — so any file that is some card's front
    is never used as a back."""
    if not front_preview or front_preview.startswith("data:"):
        return None
    stem = Path(front_preview).stem
    prefix, _, num = stem.rpartition("_")
    if not num.isdigit():
        return None
    candidate = f"{prefix}_{int(num) + 1:0{len(num)}d}{Path(front_preview).suffix}"
    if candidate in front_names:
        return None
    return _open_raw(raw_dir, candidate)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--session-id", default="watcher-w1-box5-27")
    ap.add_argument("--user-id", default="dev-user")
    ap.add_argument(
        "--raw-dir",
        default=str(Path.home() / "Documents" / "Pokemon Card Lister" / "EBAY" / "Box5-27" / "_processed"),
        help="Folder holding the RAW scans whose basenames match preview/backPreview",
    )
    ap.add_argument("--dry-run", action="store_true", help="Estimate + report only; no DB write")
    ap.add_argument("--overwrite", action="store_true", help="Recompute cards that already have estimates")
    ap.add_argument(
        "--sync-listing",
        action="store_true",
        help="Also update listing.condition/condition_id to the new estimate. Without "
        "this, a rerun refreshes the estimate badge but leaves the pre-filled listing "
        "condition stale (snapshotted from whatever estimator version ran at listing "
        "creation). Prices are NOT recomputed; review them in the UI.",
    )
    ap.add_argument(
        "--sync-finish",
        action="store_true",
        help="Sync listing.finish to the fresh estimate when it NAMES one of the "
        "card's candidate finishes (abstains never change the listing). Fixes "
        "listings snapshotted from an estimator version that has since been "
        "corrected. On change: recomputes the price (unless manually set) and "
        "clears ebay_listing_id/existing_listing/related_listings so the UI "
        "re-matches by the new finish. Published rows are never touched.",
    )
    args = ap.parse_args()

    raw_dir = Path(args.raw_dir)
    if not raw_dir.is_dir():
        sys.exit(f"raw dir not found: {raw_dir}")

    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT data FROM session_store WHERE id = ? AND user_id = ?",
            (args.session_id, args.user_id),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        sys.exit(f"session not found: {args.session_id} (user {args.user_id})")
    session = json.loads(row["data"])
    cards = session.get("cards", [])
    print(f"session {args.session_id}: {len(cards)} cards")

    cond_grades: Counter[str] = Counter()
    cond_flags: Counter[str] = Counter()
    fin_suggested: Counter[str] = Counter()
    fin_flags: Counter[str] = Counter()
    fin_agree = fin_disagree = 0
    missing_back: list[str] = []
    missing_front: list[str] = []
    cond_synced: list[str] = []
    fin_synced: list[str] = []
    fin_sync_skipped_published: list[str] = []
    cond_none = fin_none = fin_no_candidates = 0
    touched = 0
    settings = EbayExportSettings.model_validate(session.get("settings") or {})
    front_names = {Path(c["preview"]).name for c in cards if c.get("preview") and not c["preview"].startswith("data:")}

    for card in cards:
        if card.get("status") != "identified":
            continue
        result = card.get("result")
        if not result:
            continue
        if not args.overwrite and ("condition_estimate" in result or "finish_estimate" in result):
            continue
        if args.overwrite:
            # Recompute from scratch: an estimator that now abstains must
            # clear the previous run's suggestion, not leave it dangling.
            if result.pop("condition_estimate", None) is not None:
                touched += 1
            if result.pop("finish_estimate", None) is not None:
                touched += 1
        label = f"{card.get('storage', {}).get('position', '?')} ({Path(card.get('preview', '')).name})"

        back_img = _open_raw(raw_dir, card.get("backPreview"))
        if back_img is None:
            back_img = _back_from_front(raw_dir, card.get("preview"), front_names)
        if back_img is None:
            missing_back.append(label)
        else:
            try:
                est = estimate_condition(back_img)
            except Exception as exc:  # estimator promises not to raise, but never abort the run
                print(f"  condition failed on {label}: {exc}")
                est = None
            if est is not None:
                result["condition_estimate"] = est.model_dump(mode="json")
                cond_grades[est.condition] += 1
                cond_flags.update(est.flags)
                touched += 1
                listing = card.get("listing")
                if args.sync_listing and listing and listing.get("condition") != est.condition:
                    cond_synced.append(f"{label}: {listing.get('condition')} -> {est.condition}")
                    listing["condition"] = est.condition
                    listing["condition_id"] = CONDITION_IDS.get(est.condition, listing.get("condition_id"))
                    touched += 1
            else:
                cond_none += 1

        front_img = _open_raw(raw_dir, card.get("preview"))
        if front_img is None:
            missing_front.append(label)
        else:
            try:
                card_data = result.get("top_match", {}).get("card")
                candidates = available_finishes_for_card_dict(card_data)
                if not candidates:
                    fin_no_candidates += 1
                else:
                    fin = estimate_finish(front_img, candidates)
                    if fin is not None:
                        result["finish_estimate"] = fin.model_dump(mode="json")
                        fin_suggested[fin.finish] += 1
                        fin_flags.update(fin.flags)
                        current = (card.get("listing") or {}).get("finish") or (card_data or {}).get("finish")
                        if current:
                            if current == fin.finish:
                                fin_agree += 1
                            else:
                                fin_disagree += 1
                        touched += 1
                    else:
                        fin_none += 1
                    if args.sync_finish:
                        listing = card.get("listing")
                        target: str | None = None
                        if listing and listing.get("finish"):
                            # Sync ONLY to a finish the estimator NAMED. An
                            # abstain is no evidence against the current value:
                            # Box1-28 vision audit showed 14 of 20 abstained
                            # Reverse Holo pre-fills were genuine reverses, so
                            # reverting abstains to the rarity default corrupts
                            # more than it fixes.
                            if fin is not None and fin.finish in candidates:
                                target = fin.finish
                            if target is not None and target != listing["finish"]:
                                if listing.get("ebay_published"):
                                    fin_sync_skipped_published.append(
                                        f"{label}: {listing['finish']} -> {target} (published — left alone)"
                                    )
                                else:
                                    note = ""
                                    if not listing.get("price_manually_set"):
                                        price = compute_listing_price(
                                            Card.model_validate(card_data),
                                            settings,
                                            listing.get("condition") or "NM",
                                            target,
                                        )
                                        if price is not None:
                                            note = f", price {listing.get('price')} -> {price}"
                                            listing["price"] = price
                                    fin_synced.append(f"{label}: {listing['finish']} -> {target}{note}")
                                    listing["finish"] = target
                                    # Stale channel pointers were matched by the old
                                    # finish; the UI re-fetches them on session load.
                                    listing.pop("ebay_listing_id", None)
                                    listing.pop("existing_listing", None)
                                    listing.pop("related_listings", None)
                                    touched += 1
            except Exception as exc:
                print(f"  finish failed on {label}: {exc}")

    print()
    print(
        f"condition estimates: {sum(cond_grades.values())}  (no estimate: {cond_none}, no back scan: {len(missing_back)})"
    )
    for grade, n in cond_grades.most_common():
        print(f"  {grade:4} {n}")
    if cond_flags:
        print("  flags:", dict(cond_flags.most_common()))
    print(
        f"finish estimates: {sum(fin_suggested.values())}  (no estimate: {fin_none}, <2 candidates: {fin_no_candidates}, no front scan: {len(missing_front)})"
    )
    for fin_name, n in fin_suggested.most_common():
        print(f"  {fin_name:14} {n}")
    if fin_flags:
        print("  flags:", dict(fin_flags.most_common()))
    print(f"finish vs current: agree {fin_agree}, disagree {fin_disagree}")
    if cond_synced:
        print(f"listing conditions synced ({len(cond_synced)}):")
        for line in cond_synced:
            print(f"  {line}")
    if fin_synced:
        print(f"listing finishes synced ({len(fin_synced)}):")
        for line in fin_synced:
            print(f"  {line}")
    if fin_sync_skipped_published:
        print(f"finish sync skipped on published rows ({len(fin_sync_skipped_published)}):")
        for line in fin_sync_skipped_published:
            print(f"  {line}")
    if missing_back:
        print(f"missing back scans ({len(missing_back)}):", ", ".join(missing_back[:10]))
    if missing_front:
        print(f"missing front scans ({len(missing_front)}):", ", ".join(missing_front[:10]))

    if args.dry_run:
        print("\ndry run — nothing written")
        return
    if touched == 0:
        print("\nno estimates produced — nothing written")
        return

    conn = _get_conn()
    try:
        _upsert_sqlite(conn, args.user_id, session, _build_summary(session))
        conn.commit()
    finally:
        conn.close()
    print(f"\nwrote session {args.session_id} ({touched} estimate fields added)")


if __name__ == "__main__":
    main()
