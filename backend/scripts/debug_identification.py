#!/usr/bin/env python3
"""
Debug tool for card identification pipeline.

Runs identification on a scan image and prints detailed intermediate results
at each stage: card extraction, artwork crops, per-strategy BK-tree results,
OCR output, cross-strategy merge, and final ranking.

Usage:
    .venv/bin/python scripts/debug_identification.py <image_path> [--save-crops <dir>]
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

# Ensure backend is on sys.path
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from PIL import Image

from app.db.database import get_connection, init_db
from app.services.identification import CardIdentifier
from app.services.identification.hashing import (
    compute_confidence,
    distance_to_confidence,
)
from app.services.identification.ocr_reranking import ocr_verify_and_rerank
from app.services.ocr import TESSERACT_AVAILABLE, extract_card_text
from app.services.preprocessing import (
    crop_hp_region,
    crop_name_region,
    crop_set_number_region,
    extract_card_from_scan,
    preprocess_for_ocr,
)


def _card_name(card_id: str) -> str:
    """Look up card name from DB."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT name, set_name, number, hp FROM cards WHERE id = ?", (card_id,)).fetchone()
        if row:
            return f"{row['name']} ({row['set_name']} #{row['number']}, {row['hp']}HP)"
        return card_id
    finally:
        conn.close()


def debug_identify(image_path: str, save_dir: str | None = None):
    save = Path(save_dir) if save_dir else None
    if save:
        save.mkdir(parents=True, exist_ok=True)

    print(f"\n{'=' * 70}")
    print(f"DEBUG IDENTIFICATION: {image_path}")
    print(f"{'=' * 70}")

    image = Image.open(image_path).convert("RGB")
    print(f"\nInput image: {image.size[0]}x{image.size[1]}")

    # ── 1. Card Extraction ──
    print(f"\n{'─' * 40}")
    print("1. CARD EXTRACTION")
    print(f"{'─' * 40}")
    card_image = extract_card_from_scan(image)
    card_changed = card_image.size != image.size
    print(f"   Extraction changed image: {card_changed}")
    print(f"   Result size: {card_image.size[0]}x{card_image.size[1]}")
    aspect = min(card_image.size) / max(card_image.size)
    print(f"   Aspect ratio: {aspect:.3f} (card=0.714)")

    if save:
        card_image.save(save / "extracted_card.png")
        print(f"   Saved: {save / 'extracted_card.png'}")

    # ── 2. Artwork Crops ──
    print(f"\n{'─' * 40}")
    print("2. ARTWORK CROPS")
    print(f"{'─' * 40}")
    ci = CardIdentifier.get_instance()

    std_crop = ci._crop_artwork_standard(image)
    full_crop = ci._crop_artwork_fullart(image)
    print(f"   Direct standard crop: {std_crop.size}")
    print(f"   Direct full-art crop: {full_crop.size}")

    if save:
        std_crop.save(save / "crop_direct_standard.png")
        full_crop.save(save / "crop_direct_fullart.png")

    if card_changed:
        ext_std = ci._crop_artwork_standard(card_image)
        ext_full = ci._crop_artwork_fullart(card_image)
        print(f"   Extracted standard crop: {ext_std.size}")
        print(f"   Extracted full-art crop: {ext_full.size}")
        if save:
            ext_std.save(save / "crop_extracted_standard.png")
            ext_full.save(save / "crop_extracted_fullart.png")

    # Hue channel
    hue_std = ci._extract_hue_channel(std_crop)
    if save:
        hue_std.save(save / "crop_hue_standard.png")

    # ── 3. Per-Strategy BK-tree Results ──
    print(f"\n{'─' * 40}")
    print("3. PER-STRATEGY BK-TREE RESULTS")
    print(f"{'─' * 40}")

    strategies = []

    # Direct standard
    results_std = ci._search_with_image(std_crop)
    if results_std:
        strategies.append(("direct_standard", results_std))
    # Direct full-art
    results_full = ci._search_with_image(full_crop)
    if results_full:
        strategies.append(("direct_fullart", results_full))
    # Extracted
    if card_changed:
        results_ext_std = ci._search_with_image(ext_std)
        results_ext_full = ci._search_with_image(ext_full)
        if results_ext_std:
            strategies.append(("extracted_standard", results_ext_std))
        if results_ext_full:
            strategies.append(("extracted_fullart", results_ext_full))

    # Hue
    hue_artwork = ci._crop_artwork_standard(image)
    hue_img = ci._extract_hue_channel(hue_artwork)
    results_hue = ci._search_with_image(hue_img)
    if results_hue:
        strategies.append(("hue_standard", results_hue))

    for strat_name, strat_results in strategies:
        print(f"\n   Strategy: {strat_name}")
        for i, sr in enumerate(strat_results[:8]):
            name = _card_name(sr.card_id)
            marker = ""
            if "whimsicott" in name.lower():
                marker = " ← WHIMSICOTT"
            elif "xerneas" in name.lower():
                marker = " ← XERNEAS"
            print(
                f"     #{i + 1}: {sr.card_id:20s} dist={sr.combined_distance:6.2f} (main={sr.main_distance:2d})  {name}{marker}"
            )

    # ── 4. Cross-Strategy Merge ──
    print(f"\n{'─' * 40}")
    print("4. CROSS-STRATEGY MERGE")
    print(f"{'─' * 40}")

    card_distances: dict[str, list[tuple[float, int, dict, str]]] = {}
    for strat_name, strat_results in strategies:
        for sr in strat_results:
            card_distances.setdefault(sr.card_id, []).append(
                (sr.combined_distance, sr.main_distance, sr.query_hashes, strat_name)
            )

    w = ci.CROSS_STRATEGY_WEIGHT
    print(f"   Cross-strategy weight: {w}")

    from app.services.identification.hashing import StrategyResult

    merged: dict[str, tuple[float, int, dict, str]] = {}
    for card_id, entries in card_distances.items():
        entries.sort(key=lambda x: x[0])
        best_dist, best_main, best_qh, best_strat = entries[0]
        n_strats = len(entries)
        if n_strats >= 2:
            blended = best_dist * (1 - w) + entries[1][0] * w
        else:
            blended = best_dist
        merged[card_id] = (blended, best_main, best_qh, best_strat)

    scored = []
    for cid, (comb, md, qh, _) in merged.items():
        scored.append(StrategyResult(cid, comb, md, qh))
    scored.sort(key=lambda x: x.combined_distance)

    print("\n   Top 10 after merge:")
    for i, sr in enumerate(scored[:10]):
        name = _card_name(sr.card_id)
        n_strats = len(card_distances.get(sr.card_id, []))
        strat_names = [e[3] for e in card_distances.get(sr.card_id, [])]
        conf = distance_to_confidence(sr.combined_distance)
        marker = ""
        if "whimsicott" in name.lower():
            marker = " ← WHIMSICOTT"
        elif "xerneas" in name.lower():
            marker = " ← XERNEAS"
        print(
            f"     #{i + 1}: {sr.card_id:20s} dist={sr.combined_distance:6.2f} conf={conf:5.1f}% strats={n_strats} ({', '.join(strat_names)})  {name}{marker}"
        )

    # ── 5. OCR Output ──
    print(f"\n{'─' * 40}")
    print("5. OCR OUTPUT")
    print(f"{'─' * 40}")

    ocr_target = card_image if card_changed else image
    print(f"   Tesseract available: {TESSERACT_AVAILABLE}")

    if TESSERACT_AVAILABLE:
        # Name region
        name_region = crop_name_region(ocr_target)
        if save:
            name_region.save(save / "ocr_name_region.png")
            preprocess_for_ocr(name_region).save(save / "ocr_name_preprocessed.png")
            print("   Saved name region crops")

        # Set number region
        set_region = crop_set_number_region(ocr_target)
        if save:
            set_region.save(save / "ocr_set_region.png")

        # HP region
        hp_region = crop_hp_region(ocr_target)
        if save:
            hp_region.save(save / "ocr_hp_region.png")

        text_info = extract_card_text(ocr_target)
        print(f"   OCR name:       '{text_info.get('name', '')}'")
        print(f"   OCR set_number: '{text_info.get('set_number', '')}'")
        print(f"   OCR hp:         '{text_info.get('hp', '')}'")

        # Raw OCR on name region for debugging
        import pytesseract

        raw_name = pytesseract.image_to_string(name_region, config="--psm 7").strip()
        print(f"   Raw name OCR:   '{raw_name}'")
        processed_name = preprocess_for_ocr(name_region)
        proc_text = pytesseract.image_to_string(processed_name, config="--psm 7").strip()
        print(f"   Processed OCR:  '{proc_text}'")

        # Try with higher upscaling
        import cv2

        from app.services.preprocessing import pil_to_cv2

        w_n, h_n = name_region.size
        upscaled_5x = name_region.resize((w_n * 5, h_n * 5), Image.LANCZOS)
        text_5x = pytesseract.image_to_string(upscaled_5x, config="--psm 7").strip()
        print(f"   5x upscale OCR: '{text_5x}'")

        # Try fixed thresholds (like set number does)
        cv_name = pil_to_cv2(upscaled_5x)
        gray_name = cv2.cvtColor(cv_name, cv2.COLOR_BGR2GRAY)
        print("   Fixed threshold OCR attempts:")
        for thresh in [80, 100, 120, 140, 160, 180]:
            _, binary = cv2.threshold(gray_name, thresh, 255, cv2.THRESH_BINARY)
            img = Image.fromarray(binary)
            t = pytesseract.image_to_string(img, config="--psm 7").strip()
            if t:
                print(f"     thresh={thresh}: '{t}'")
            if save:
                img.save(save / f"ocr_name_thresh_{thresh}.png")
    else:
        print("   ⚠ Tesseract not available!")

    # ── 6. OCR Reranking ──
    print(f"\n{'─' * 40}")
    print("6. OCR RERANKING SIMULATION")
    print(f"{'─' * 40}")

    if TESSERACT_AVAILABLE and scored:
        top_conf = compute_confidence(scored, 0)
        print(f"   Top confidence before OCR: {top_conf:.1f}%")
        print(f"   OCR fallback threshold:    {ci.OCR_FALLBACK_THRESHOLD}%")
        print(f"   Would trigger OCR:         {top_conf < ci.OCR_FALLBACK_THRESHOLD}")

        ocr_result = ocr_verify_and_rerank(
            ocr_target,
            scored[:15],
            ci._card_hashes,
            text_info=text_info,
        )
        if ocr_result:
            # Returns (reranked_scored, name_verified), not a bare list.
            reranked, name_verified = ocr_result
            print(f"   OCR reranking: CHANGED top match (name_verified={name_verified})")
            print(f"   New #1: {reranked[0].card_id} = {_card_name(reranked[0].card_id)}")
        else:
            print("   OCR reranking: NO CHANGE (returned None)")

    # ── 7. Full Pipeline Result ──
    print(f"\n{'─' * 40}")
    print("7. FULL PIPELINE RESULT")
    print(f"{'─' * 40}")

    resp = ci.identify(image, use_ocr_fallback=True, max_results=5)
    top = resp.top_match
    print(f"   Top match: {top.card.id}")
    print(f"   Name:      {top.card.name} ({top.card.set_name})")
    print(f"   Confidence: {top.confidence:.1f}%")
    print(f"   Method:    {top.method}")
    print(f"   Distance:  {top.phash_distance}")
    print(f"   Review:    {resp.needs_review}")

    if resp.alternatives:
        print("\n   Alternatives:")
        for alt in resp.alternatives:
            marker = ""
            if "whimsicott" in alt.card.name.lower():
                marker = " ← CORRECT"
            print(f"     - {alt.card.id}: {alt.card.name} ({alt.card.set_name}) conf={alt.confidence:.1f}%{marker}")

    print(f"\n{'=' * 70}\n")


def main():
    parser = argparse.ArgumentParser(description="Debug card identification pipeline")
    parser.add_argument("image_path", help="Path to scan image")
    parser.add_argument("--save-crops", help="Directory to save intermediate crops")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("app.services.ocr").setLevel(logging.DEBUG)

    init_db()
    debug_identify(args.image_path, args.save_crops)


if __name__ == "__main__":
    main()
