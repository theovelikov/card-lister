"""Color-based energy card type discrimination.

Energy cards share nearly identical structure (border, layout, centered symbol)
and differ primarily by color.  Perceptual hashing, which is grayscale-based,
cannot reliably distinguish them.  This module extracts the dominant color from
the card artwork and uses it to rerank energy card candidates.
"""

from __future__ import annotations

import logging

import cv2
import numpy as np
from PIL import Image

from app.db.database import get_connection

from .bktree import _hamming
from .hash_index import DEFAULT_EXCLUDED_SET_IDS
from .hashing import StrategyResult, compute_combined_distance, hex_to_int
from .ocr_number_matching import IDENTICAL_ART_MAX_GAP

logger = logging.getLogger(__name__)

# Energy type → expected dominant HSV hue range (OpenCV 0-180 scale).
ENERGY_HUE_RANGES: dict[str, list[tuple[int, int]]] = {
    "fire": [(0, 10), (173, 180)],
    "fighting": [(10, 22)],
    "lightning": [(22, 42)],
    "grass": [(35, 80)],
    "water": [(85, 130)],
    "psychic": [(125, 154)],
    "fairy": [(155, 172)],
}

ENERGY_ACHROMATIC: set[str] = {"darkness", "metal"}

# Psychic and Fairy share hues 155-165 on real prints (Base Set, SVE and the
# 30th Celebration Psychic all read pink), so color can't arbitrate between them.
COLOR_INDISTINGUISHABLE: frozenset[str] = frozenset({"psychic", "fairy"})

_NAME_TO_TYPE: dict[str, str] = {
    "grass": "grass",
    "fire": "fire",
    "water": "water",
    "lightning": "lightning",
    "psychic": "psychic",
    "fighting": "fighting",
    "darkness": "darkness",
    "dark": "darkness",
    "metal": "metal",
    "steel": "metal",
    "fairy": "fairy",
    "dragon": "dragon",
}

# Reverse mapping: energy type → search keywords for DB lookup
_TYPE_TO_SEARCH: dict[str, list[str]] = {
    "grass": ["Grass Energy"],
    "fire": ["Fire Energy"],
    "water": ["Water Energy"],
    "lightning": ["Lightning Energy"],
    "psychic": ["Psychic Energy"],
    "fighting": ["Fighting Energy"],
    "darkness": ["Darkness Energy", "Dark Energy"],
    "metal": ["Metal Energy", "Steel Energy"],
    "fairy": ["Fairy Energy"],
    "dragon": ["Dragon Energy"],
}


def _card_energy_type(name: str) -> str | None:
    """Extract the energy type from a card name, or None if not a basic energy."""
    lower = name.lower()
    if "energy" not in lower:
        return None
    for fragment, energy_type in _NAME_TO_TYPE.items():
        if fragment in lower:
            return energy_type
    return None


def _dominant_hue(image: Image.Image) -> tuple[float, float, float]:
    """Return (dominant_hue, mean_saturation, mean_value) from the center of the image."""
    w, h = image.size
    center = image.crop((int(w * 0.3), int(h * 0.3), int(w * 0.7), int(h * 0.7)))
    arr = np.array(center.convert("RGB"))
    hsv = cv2.cvtColor(arr, cv2.COLOR_RGB2HSV)

    sat_mask = hsv[:, :, 1] > 40
    if sat_mask.sum() < 100:
        return 0.0, float(np.mean(hsv[:, :, 1])), float(np.mean(hsv[:, :, 2]))

    hues = hsv[:, :, 0][sat_mask]
    angles = hues.astype(np.float64) * 2.0 * np.pi / 180.0
    mean_angle = np.arctan2(np.mean(np.sin(angles)), np.mean(np.cos(angles)))
    dominant = (mean_angle * 180.0 / (2.0 * np.pi)) % 180.0

    return dominant, float(np.mean(hsv[:, :, 1][sat_mask])), float(np.mean(hsv[:, :, 2][sat_mask]))


def _hue_matches_type(hue: float, sat: float, val: float, energy_type: str) -> bool:
    """Check whether the observed hue/sat/val is consistent with the energy type."""
    if energy_type in ENERGY_ACHROMATIC:
        if energy_type == "darkness":
            if sat < 50:
                return True
            if any(lo <= hue <= hi for lo, hi in ENERGY_HUE_RANGES.get("water", [])):
                return val < 160
            return False
        if energy_type == "metal":
            return sat < 50 and val > 100
        return False

    ranges = ENERGY_HUE_RANGES.get(energy_type)
    if not ranges:
        return True
    return any(lo <= hue <= hi for lo, hi in ranges)


def _detect_energy_type_from_color(hue: float, sat: float, val: float) -> str | None:
    """Determine the energy type from dominant color, or None if ambiguous."""
    if sat < 35:
        if val < 120:
            return "darkness"
        return "metal"

    for energy_type, ranges in ENERGY_HUE_RANGES.items():
        if any(lo <= hue <= hi for lo, hi in ranges):
            if energy_type == "water" and (val < 145 or (val < 160 and sat < 85)):
                return "darkness"
            return energy_type

    if sat < 55 and val < 100:
        return "darkness"

    return None


def _search_energy_cards_by_type(
    energy_type: str,
    language: str,
    query_hashes: dict,
    card_hashes: dict[str, dict],
    excluded_set_ids: frozenset[str] | None = None,
) -> list[StrategyResult]:
    """Search DB for energy cards of the given type and score them by combined distance."""
    keywords = _TYPE_TO_SEARCH.get(energy_type, [])
    if not keywords:
        return []

    if excluded_set_ids is None:
        excluded_set_ids = DEFAULT_EXCLUDED_SET_IDS

    excl_ph = ",".join("?" for _ in excluded_set_ids)
    excl_clause = f" AND set_id NOT IN ({excl_ph})" if excluded_set_ids else ""
    excl_params = list(excluded_set_ids)

    conn = get_connection()
    try:
        all_rows = []
        for kw in keywords:
            rows = conn.execute(
                "SELECT id, phash FROM cards WHERE (name LIKE ? OR name_en LIKE ?) "
                "AND language = ? AND game = 'pokemon' AND phash IS NOT NULL"
                f"{excl_clause} LIMIT 50",
                [f"%{kw}%", f"%{kw}%", language, *excl_params],
            ).fetchall()
            all_rows.extend(rows)
    finally:
        conn.close()

    if not all_rows:
        return []

    results = []
    for row in all_rows:
        try:
            stored_hash = hex_to_int(row["phash"])
            main_dist = _hamming(stored_hash, query_hashes["phash"])
            card_entry = card_hashes.get(row["id"], {})
            combined = compute_combined_distance(query_hashes, card_entry, main_dist)
            results.append(StrategyResult(row["id"], combined, main_dist, query_hashes))
        except Exception:
            continue

    results.sort(key=lambda x: x.combined_distance)
    return results


def rerank_energy_by_color(
    card_image: Image.Image,
    scored: list[StrategyResult],
    card_hashes: dict[str, dict] | None = None,
    card_names: dict[str, str] | None = None,
    language: str = "en",
) -> list[StrategyResult] | None:
    """Rerank energy card candidates using dominant artwork color.

    When the top candidates are energy cards but the top match's energy type
    doesn't match the card's dominant color, this function:
    1. First checks existing candidates for a color-matching alternative.
    2. If none found, searches the DB for energy cards of the correct type.

    Returns reranked list, or None if no reranking was needed/possible.
    """
    if not scored:
        return None

    check_ids = [s.card_id for s in scored[: min(len(scored), 15)]]

    if card_names is not None:
        name_by_id = {cid: card_names.get(cid, "") for cid in check_ids}
        lang = language
    else:
        placeholders = ",".join("?" for _ in check_ids)
        conn = get_connection()
        try:
            rows = conn.execute(
                f"SELECT id, name, name_en, language FROM cards WHERE id IN ({placeholders})",
                check_ids,
            ).fetchall()
        finally:
            conn.close()

        name_by_id = {}
        lang = "en"
        for r in rows:
            name_by_id[r["id"]] = r["name_en"] or r["name"] or ""
            lang = r["language"] or "en"

    # Determine energy types for each candidate
    types_by_id = {}
    for cid, name in name_by_id.items():
        t = _card_energy_type(name)
        if t:
            types_by_id[cid] = t

    # Need at least a few energy candidates to consider reranking.
    # Lowered from //2 to //4 because achromatic energy cards (darkness,
    # metal) often phash-match non-energy dark cards.
    top_slice = scored[: min(len(scored), 10)]
    energy_count = sum(1 for s in top_slice if s.card_id in types_by_id)
    if energy_count < max(len(top_slice) // 4, 2):
        return None

    # Extract dominant color from the scanned card
    hue, sat, val = _dominant_hue(card_image)

    top_type = types_by_id.get(scored[0].card_id)
    if top_type:
        logger.debug(
            "Energy color check: hue=%.1f sat=%.1f val=%.1f, top_type=%s",
            hue,
            sat,
            val,
            top_type,
        )
        # If top match's type already matches the color, no reranking needed
        if _hue_matches_type(hue, sat, val, top_type):
            return None

    # Determine what energy type the card actually is
    detected_type = _detect_energy_type_from_color(hue, sat, val)
    if not detected_type:
        return None

    # If the top match is already the detected type, no reranking needed
    if top_type == detected_type:
        return None
    if {top_type, detected_type} == COLOR_INDISTINGUISHABLE:
        return None

    # Don't override if the detected type has zero phash support —
    # some printings (e.g. SVE Metal Energy) have colorful backgrounds
    # that confuse the hue detector.  But do allow a DB search fallback.
    phash_type_set = set(types_by_id.values())
    allow_db_search = detected_type not in phash_type_set
    if allow_db_search:
        logger.debug(
            "Energy color: detected %s has no phash support (candidates: %s), will try DB search",
            detected_type,
            phash_type_set,
        )

    logger.info(
        "Energy color mismatch: top=%s, detected=%s (hue=%.1f)",
        top_type,
        detected_type,
        hue,
    )

    # When the top match is NOT an energy card, phash disagrees with the
    # energy hypothesis — only an energy candidate that is distance-competitive
    # with the top may displace it.  A decisive non-energy winner (e.g. Big
    # Charm at 14.8 vs energies at 20+) must not lose to a hue guess: warm
    # gold-foil trainers land squarely in the fire/fighting hue ranges.  The
    # achromatic-energy rescue (energy scan whose phash top is a wrong dark
    # card) survives because there the true energy sits within the tie gap.
    non_energy_top_ceiling = scored[0].combined_distance + IDENTICAL_ART_MAX_GAP if top_type is None else float("inf")

    # First: check existing candidates for a color-matching alternative
    if not allow_db_search:
        for i, sr in enumerate(scored[1:], start=1):
            if sr.combined_distance > non_energy_top_ceiling:
                continue
            alt_type = types_by_id.get(sr.card_id)
            if alt_type == detected_type:
                logger.info(
                    "Energy color rerank (existing): %s (%s) → %s (%s)",
                    scored[0].card_id,
                    top_type,
                    sr.card_id,
                    detected_type,
                )
                reranked = list(scored)
                reranked[0], reranked[i] = reranked[i], reranked[0]
                return reranked

    # Second: search DB for energy cards of the correct type
    query_hashes = scored[0].query_hashes
    db_matches = _search_energy_cards_by_type(
        detected_type,
        lang,
        query_hashes,
        card_hashes or {},
    )
    if db_matches:
        best = db_matches[0]
        if best.combined_distance > non_energy_top_ceiling:
            logger.info(
                "Energy color rerank (db search) rejected: %s dist=%.1f beyond non-energy top %s dist=%.1f",
                best.card_id,
                best.combined_distance,
                scored[0].card_id,
                scored[0].combined_distance,
            )
            return None
        logger.info(
            "Energy color rerank (db search): %s (%s) → %s (%s), dist=%.1f",
            scored[0].card_id,
            top_type,
            best.card_id,
            detected_type,
            best.combined_distance,
        )
        # Insert the DB match at the top
        reranked = [best] + [s for s in scored if s.card_id != best.card_id]
        return reranked

    return None
