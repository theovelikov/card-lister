#!/usr/bin/env python3
"""Re-identify the MTG session cards that fell back to artwork-only matching.

Two identification bugs could only ever change a card that ended on the
``mtg_phash`` fallback -- a moire'd foil whose fully-read collector line was
refuted by a reprint's reference scan, and a cardinal-rotation retry that adopted
the least-bad noise on a scan nothing matched. So that is the scope here: cards
matched off their collector line are left alone, and of the rest only the ones
whose answer actually changes are written.

Each card is re-read from the raw archived scan (``data/raw_cache/<stem>-raw``,
oriented the way ingest oriented it) and falls back to the enhanced preview under
``data/uploads``. A legacy session that kept only a ~200px base64 thumbnail is
skipped and reported: a collector line is barely two pixels tall there, which is
the very evidence this rescan exists to use.

The listing merge mirrors ``applyIdentificationResult`` (useAppState.cards.ts):
the embedded card copy follows the new match, a finish the new card does not
offer falls back to its first available one, and a price that was never set by
hand is recomputed -- keeping the higher of old and new, as the app does. Every
before/after pair is written to a JSON log next to the DB backup.

Usage:
    python -m scripts.reidentify_mtg_fallbacks --dry-run
    python -m scripts.reidentify_mtg_fallbacks --dry-run --session session-...
    python -m scripts.reidentify_mtg_fallbacks --apply
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image

from app.db.database import DATA_DIR, DB_DIR

# The correction the identifier reports is clockwise degrees; these are the pixel
# operations that apply it, matching session_ingest and the frontend rescan.
_TRANSPOSE = {
    90: Image.Transpose.ROTATE_270,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}

FALLBACK_METHOD_PREFIX = "mtg_phash"


def _top_match(card: dict) -> dict:
    return ((card.get("result") or {}).get("top_match")) or {}


def _matched_card(card: dict) -> dict:
    return _top_match(card).get("card") or {}


def _is_fallback(card: dict) -> bool:
    """A card matched on artwork alone -- the only kind either fix can change."""
    return _matched_card(card).get("game") == "mtg" and str(_top_match(card).get("method", "")).startswith(
        FALLBACK_METHOD_PREFIX
    )


def _raw_dir(session_id: str) -> Path:
    """Ingest's raw-scan archive for a session (see session_ingest._training_dir)."""
    stem = session_id[len("session-") :] if session_id.startswith("session-") else session_id
    return DATA_DIR / "raw_cache" / f"{stem}-raw"


def _preview_path(preview: str) -> Path | None:
    if "/uploads/" not in preview:
        return None
    return DATA_DIR / "uploads" / preview.split("/uploads/", 1)[1]


def _source_image(session_id: str, card: dict) -> tuple[Image.Image, str, Path | None, Path | None] | None:
    """The best available scan of this card: (image, kind, preview_path, raw_path).

    ``kind`` is "raw" when the image is the archived scan oriented the way ingest
    oriented it -- identification then sees exactly what ingest saw, and the
    preview can simply be rebuilt from it. From a preview the correction the
    identifier reports is relative to what is already on disk, so it is applied
    as a turn instead.
    """
    from app.services.orientation import orient_scan

    preview = card.get("preview") or ""
    preview_path = _preview_path(preview)
    basename = preview_path.name if preview_path else None

    if basename:
        raw = _raw_dir(session_id) / basename
        if raw.is_file():
            try:
                image, _ = orient_scan(Image.open(raw))
                return image.convert("RGB"), "raw", preview_path, raw
            except Exception:
                pass

    if preview_path and preview_path.is_file():
        with Image.open(preview_path) as handle:
            return handle.convert("RGB"), "preview", preview_path, None

    return None


def _merge_listing(listing: dict, new_card: dict, settings, condition: str) -> None:
    """Carry a listing onto a new match the way the Review page's rescan does."""
    from app.models.card import Card
    from app.services.finish_estimation import available_finishes_for_card_dict
    from app.services.price_enrichment import compute_listing_price

    listing["card"] = json.loads(json.dumps(new_card))

    available = available_finishes_for_card_dict(new_card)
    if available and listing.get("finish") not in available:
        listing["finish"] = available[0]
        listing.pop("finish_manually_set", None)

    if listing.get("price_manually_set"):
        return
    try:
        price = compute_listing_price(
            Card.model_validate(new_card), settings, condition=condition, finish=listing.get("finish") or ""
        )
    except Exception:
        price = None
    if price is not None and price > (listing.get("price") or 0):
        listing["price"] = price


def _rewrite_preview(image: Image.Image, correction: int, raw_path: Path, preview_path: Path) -> None:
    """Rebuild the stored preview from the scan the rescan actually read.

    This is ingest's own last step (orient, apply the identifier's correction,
    enhance), so the preview cannot end up describing a different orientation
    than the match beside it -- which is how these cards got here: one was stored
    as an 822x610 landscape preview whose sideways artwork matched sideways noise.
    """
    from app.services.scan_image_prep import save_enhanced_preview_from_image

    oriented = image.transpose(_TRANSPOSE[correction]) if correction in _TRANSPOSE else image
    save_enhanced_preview_from_image(oriented, raw_path, preview_path)


def _turn_preview(path: Path, delta: int) -> None:
    """Turn a preview in place, for cards whose only image is that preview."""
    if delta not in _TRANSPOSE:
        return
    with Image.open(path) as handle:
        handle.load()
        rotated = handle.transpose(_TRANSPOSE[delta])
    rotated.save(path)


def _rescan_session(
    session: dict,
    *,
    identifier,
    settings,
    apply_changes: bool,
    limit: int | None,
) -> tuple[list[dict], list[dict], list[str]]:
    from app.services import finish_estimation
    from app.services.finish_estimation import available_finishes_for_card_dict, estimate_finish

    session_id = session["id"]
    ingest = session.get("ingest") or {}
    language = ingest.get("language") or session.get("language") or "en"
    set_ids = ingest.get("setIds") or None
    verify_set = ingest.get("verifySet", True)
    finish_on = finish_estimation.estimation_enabled()

    changes: list[dict] = []
    churn: list[dict] = []
    skipped: list[str] = []
    targets = [c for c in session.get("cards", []) if _is_fallback(c)]
    if limit is not None:
        targets = targets[:limit]

    for card in targets:
        source = _source_image(session_id, card)
        if source is None:
            skipped.append(card["id"])
            continue
        image, kind, preview_path, raw_path = source

        old_payload = card.get("result") or {}
        old_card = _matched_card(card)
        try:
            payload = identifier.identify(
                image,
                use_ocr_fallback=True,
                set_ids=set_ids,
                language=language,
                verify_set=verify_set,
                game="mtg",
            ).model_dump(mode="json")
        except Exception as exc:  # a failed rescan must never demote a card
            skipped.append(f"{card['id']} ({exc})")
            continue

        new_card = (payload.get("top_match") or {}).get("card") or {}
        if not new_card or new_card.get("id") == old_card.get("id"):
            continue

        # Only an answer the collector line carries is worth overwriting a stored
        # one with. Both fixes turn a fallback into an OCR-backed match, so that
        # is the bar; a fallback that merely lands on a *different* fallback is
        # noise re-ordering -- these scans are foils where nothing is closer than
        # 16 and the pool shifts whenever the card DB gains sets. One such flip
        # would have replaced a correct Idol of the Deep King (18.7%) with a
        # Reconstruction (22.8%), so churn is reported and never written.
        new_method = str((payload.get("top_match") or {}).get("method", ""))
        if new_method.startswith(FALLBACK_METHOD_PREFIX):
            churn.append(
                {
                    "session_name": session.get("name"),
                    "card_id": card["id"],
                    "preview": card.get("preview"),
                    "from": {"id": old_card.get("id"), "name": old_card.get("name")},
                    "to": {"id": new_card.get("id"), "name": new_card.get("name")},
                }
            )
            continue

        # The back-derived condition estimate says nothing about which card this
        # is, so it survives; the finish estimate is scored against the matched
        # card's finishes and has to be taken again (or dropped).
        if old_payload.get("condition_estimate"):
            payload["condition_estimate"] = old_payload["condition_estimate"]
        if finish_on and kind == "raw":
            try:
                candidates = available_finishes_for_card_dict(new_card)
                estimate = estimate_finish(image, candidates) if candidates else None
                if estimate is not None:
                    payload["finish_estimate"] = estimate.model_dump(mode="json")
            except Exception:
                pass

        new_correction = int(payload.get("orientation_correction") or 0)

        changes.append(
            {
                "session_id": session_id,
                "session_name": session.get("name"),
                "card_id": card["id"],
                "source": kind,
                "preview": card.get("preview"),
                "from": {
                    "id": old_card.get("id"),
                    "name": old_card.get("name"),
                    "method": _top_match(card).get("method"),
                    "confidence": _top_match(card).get("confidence"),
                },
                "to": {
                    "id": new_card.get("id"),
                    "name": new_card.get("name"),
                    "method": (payload.get("top_match") or {}).get("method"),
                    "confidence": (payload.get("top_match") or {}).get("confidence"),
                },
                "orientation_correction": new_correction,
            }
        )

        if not apply_changes:
            continue

        card["result"] = payload
        listing = card.get("listing")
        if isinstance(listing, dict):
            _merge_listing(listing, new_card, settings, listing.get("condition") or "NM")
        if preview_path is None:
            continue
        if kind == "raw" and raw_path is not None:
            _rewrite_preview(image, new_correction, raw_path, preview_path)
        elif new_correction and preview_path.is_file():
            _turn_preview(preview_path, new_correction % 360)

    return changes, churn, skipped


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="write the changes (default is a dry run)")
    ap.add_argument("--dry-run", action="store_true", help="explicit no-op default")
    ap.add_argument("--session", action="append", help="limit to these session ids (repeatable)")
    ap.add_argument("--limit", type=int, help="at most N cards per session (for a quick sample)")
    args = ap.parse_args()

    apply_changes = args.apply and not args.dry_run
    print("=== APPLY ===" if apply_changes else "=== DRY RUN (no writes) ===")

    from app.services.identification import CardIdentifier

    # The same Settings-page config the price audit prices against, loaded through
    # its helper because settings_db and inventory_db import each other.
    from app.services.price_audit.pricing import _load_pricing_settings

    settings = _load_pricing_settings()

    store_path = DB_DIR / "session_store.db"
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    log_dir = DATA_DIR / "backups"
    if apply_changes:
        log_dir.mkdir(parents=True, exist_ok=True)
        backup = log_dir / f"session_store.{stamp}.db"
        shutil.copy2(store_path, backup)
        print(f"[backup] {backup}")

    identifier = CardIdentifier.get_instance()
    store = sqlite3.connect(store_path, timeout=60)
    store.row_factory = sqlite3.Row

    all_changes: list[dict] = []
    all_churn: list[dict] = []
    all_skipped: list[str] = []
    try:
        rows = store.execute("SELECT id, name, data FROM session_store ORDER BY id").fetchall()
        for row in rows:
            if args.session and row["id"] not in args.session:
                continue
            session = json.loads(row["data"])
            if not any(_is_fallback(c) for c in session.get("cards", [])):
                continue

            changes, churn, skipped = _rescan_session(
                session,
                identifier=identifier,
                settings=settings,
                apply_changes=apply_changes,
                limit=args.limit,
            )
            targets = sum(1 for c in session.get("cards", []) if _is_fallback(c))
            print(
                f"[{row['name']}] {targets} fallback card(s): {len(changes)} changed, "
                f"{len(churn)} uncorroborated, {len(skipped)} unreadable"
            )
            for change in changes:
                print(
                    f"  {change['card_id']}  {change['from']['name']} ({change['from']['id']})"
                    f"  ->  {change['to']['name']} ({change['to']['id']})"
                    f"  [{change['to']['method']} {change['to']['confidence']:.0f}%, {change['source']}]"
                )
            for entry in churn:
                print(
                    f"  (kept) {entry['card_id']}  {entry['from']['name']} ({entry['from']['id']})"
                    f"  =/=  {entry['to']['name']} ({entry['to']['id']})"
                )
            all_changes.extend(changes)
            all_churn.extend(churn)
            all_skipped.extend(skipped)

            if apply_changes and changes:
                now = datetime.now(UTC).isoformat()
                session["updatedAt"] = now
                store.execute(
                    "UPDATE session_store SET data=?, updated_at=? WHERE id=?",
                    (json.dumps(session), now, row["id"]),
                )
                store.commit()
    finally:
        store.close()

    print(
        f"\n[summary] {len(all_changes)} card(s) re-identified, "
        f"{len(all_churn)} left alone as uncorroborated, {len(all_skipped)} unreadable"
    )
    if all_skipped:
        print(f"[skipped] {', '.join(all_skipped[:8])}{' ...' if len(all_skipped) > 8 else ''}")

    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"reidentify_mtg_fallbacks.{stamp}.json"
    log_path.write_text(json.dumps({"changes": all_changes, "churn": all_churn, "skipped": all_skipped}, indent=1))
    print(f"[log] {log_path}")

    if apply_changes and all_changes:
        from app.services.price_enrichment import enrich_cards

        try:
            enrich_cards([c["to"]["id"] for c in all_changes])
            print("[prices] enriched the newly matched cards")
        except Exception as exc:
            print(f"[prices] enrichment skipped ({exc}); session load refreshes them anyway")


if __name__ == "__main__":
    main()
