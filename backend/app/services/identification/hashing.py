"""Hash computation and confidence scoring for card identification."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import imagehash
import numpy as np
from PIL import Image

HIGH_CONFIDENCE_THRESHOLD = 4
MEDIUM_CONFIDENCE_THRESHOLD = 10
MAX_SEARCH_DISTANCE = 22
COLOR_HASH_WEIGHT = 0.4
DHASH_WEIGHT = 0.25
HUE_HASH_WEIGHT = 0.3


def _hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _hash_to_int(h: imagehash.ImageHash) -> int:
    return int(str(h), 16)


@dataclass
class StrategyResult:
    """A single scored candidate from BK-tree search."""

    card_id: str
    combined_distance: float
    main_distance: int
    query_hashes: dict


def _compute_hue_phash(artwork_resized: Image.Image) -> int:
    """Compute phash of the Hue channel (HSV). Robust to holo foil effects."""
    hsv = cv2.cvtColor(np.array(artwork_resized), cv2.COLOR_RGB2HSV)
    hue_img = Image.fromarray(hsv[:, :, 0])
    return _hash_to_int(imagehash.phash(hue_img, hash_size=8))


def compute_query_hashes(artwork: Image.Image) -> dict:
    """Compute all hash variants for a query artwork image.

    Returns integer hashes (not ImageHash objects) for faster distance
    computation and lower memory usage.
    """
    artwork_resized = artwork.resize((128, 128), Image.LANCZOS)

    r, g, b = artwork_resized.split()[:3]

    return {
        "phash": _hash_to_int(imagehash.phash(artwork_resized, hash_size=8)),
        "phash_r": _hash_to_int(imagehash.phash(r, hash_size=8)),
        "phash_g": _hash_to_int(imagehash.phash(g, hash_size=8)),
        "phash_b": _hash_to_int(imagehash.phash(b, hash_size=8)),
        "dhash": _hash_to_int(imagehash.dhash(artwork_resized, hash_size=8)),
        "dhash_r": _hash_to_int(imagehash.dhash(r, hash_size=8)),
        "dhash_g": _hash_to_int(imagehash.dhash(g, hash_size=8)),
        "dhash_b": _hash_to_int(imagehash.dhash(b, hash_size=8)),
        "hue_phash": _compute_hue_phash(artwork_resized),
    }


def hex_to_int(hex_str: str) -> int:
    """Convert a hex hash string from the DB to an integer."""
    return int(hex_str, 16)


def compute_combined_distance(
    query_hashes: dict,
    card_entry: dict,
    main_distance: int,
    color_weight: float = COLOR_HASH_WEIGHT,
) -> float:
    """
    Compute a weighted combined distance using phash + dhash + hue with color channels.
    All hashes are 64-bit (hash_size=8), so no scaling needed.
    Lower is better.

    Hue hash is blended via min(rgb_dist, blended) so it can only improve
    the score — a poor hue match never penalizes a good RGB match.
    """
    if not card_entry:
        return float(main_distance)

    phash_color_dist = 0.0
    phash_color_count = 0
    for channel in ["phash_r", "phash_g", "phash_b"]:
        q = query_hashes.get(channel)
        c = card_entry.get(channel)
        if q is not None and c is not None:
            phash_color_dist += _hamming(c, q)
            phash_color_count += 1

    if phash_color_count > 0:
        avg_phash_color = phash_color_dist / phash_color_count
        phash_combined = main_distance * (1 - color_weight) + avg_phash_color * color_weight
    else:
        phash_combined = float(main_distance)

    q_dhash = query_hashes.get("dhash")
    c_dhash = card_entry.get("dhash")
    if q_dhash is not None and c_dhash is not None:
        dhash_main_dist = _hamming(c_dhash, q_dhash)
        dhash_color_dist = 0.0
        dhash_color_count = 0
        for channel in ["dhash_r", "dhash_g", "dhash_b"]:
            q = query_hashes.get(channel)
            c = card_entry.get(channel)
            if q is not None and c is not None:
                dhash_color_dist += _hamming(c, q)
                dhash_color_count += 1

        if dhash_color_count > 0:
            avg_dhash_color = dhash_color_dist / dhash_color_count
            dhash_combined = dhash_main_dist * (1 - color_weight) + avg_dhash_color * color_weight
        else:
            dhash_combined = float(dhash_main_dist)

        rgb_dist = phash_combined * (1 - DHASH_WEIGHT) + dhash_combined * DHASH_WEIGHT
    else:
        rgb_dist = phash_combined

    q_hue = query_hashes.get("hue_phash")
    c_hue = card_entry.get("hue_phash")
    if q_hue is not None and c_hue is not None:
        hue_dist = float(_hamming(q_hue, c_hue))
        if hue_dist < rgb_dist:
            return rgb_dist * (1 - HUE_HASH_WEIGHT) + hue_dist * HUE_HASH_WEIGHT

    return rgb_dist


def distance_to_confidence(distance: float) -> float:
    """Convert a combined hash distance to a 0-100 confidence score.

    64-bit phash scale:
      dist  0   = 100%
      dist  4   =  95%  (HIGH_CONFIDENCE_THRESHOLD)
      dist 10   =  70%  (MEDIUM_CONFIDENCE_THRESHOLD)
      dist 22   =   0%  (MAX_SEARCH_DISTANCE)
    """
    if distance <= 0:
        return 100.0
    if distance >= MAX_SEARCH_DISTANCE:
        return 0.0

    if distance <= HIGH_CONFIDENCE_THRESHOLD:
        return round(100.0 - (distance / HIGH_CONFIDENCE_THRESHOLD) * 5.0, 2)
    if distance <= MEDIUM_CONFIDENCE_THRESHOLD:
        span = MEDIUM_CONFIDENCE_THRESHOLD - HIGH_CONFIDENCE_THRESHOLD
        return round(95.0 - ((distance - HIGH_CONFIDENCE_THRESHOLD) / span) * 25.0, 2)
    span = MAX_SEARCH_DISTANCE - MEDIUM_CONFIDENCE_THRESHOLD
    return round(70.0 - ((distance - MEDIUM_CONFIDENCE_THRESHOLD) / span) * 70.0, 2)


def compute_confidence(scored: list[StrategyResult], index: int = 0) -> float:
    """Gap-aware confidence: base distance score + bonus for separation from next-best."""
    if not scored or index >= len(scored):
        return 0.0
    base = distance_to_confidence(scored[index].combined_distance)
    if index + 1 < len(scored):
        gap = scored[index + 1].combined_distance - scored[index].combined_distance
        gap_bonus = min(gap * 3.0, 15.0)
        return max(0.0, min(base + gap_bonus, 99.0))
    return min(base, 99.0)
