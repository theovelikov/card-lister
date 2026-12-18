"""
OCR-based card text extraction for disambiguation fallback.

Extracts card name, set number, and HP from scanned card images
using Tesseract OCR, then matches against card database candidates.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import weakref
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING

from PIL import Image

if TYPE_CHECKING:
    import numpy as np

logger = logging.getLogger(__name__)

_DIGITS_RE = re.compile(r"\d{2,}")
_HP_FORWARD_RE = re.compile(r"(\d+)\s*HP", re.IGNORECASE)
_HP_REVERSE_RE = re.compile(r"HP\s*(\d+)", re.IGNORECASE)
_NUM_ONLY_RE = re.compile(r"(\d+)")
_SET_NUMBER_RE = re.compile(r"([A-Za-z]*\d+)\s*/\s*([A-Za-z]*\d+)")

from app.services.tesseract import pytesseract, tesseract_available

# Hard per-call ceiling for each Tesseract subprocess; healthy region reads
# finish well under 1s, so this only fires on pathological inputs that would
# otherwise hang the identify worker forever.
_TESS_TIMEOUT = 10

from app.services.preprocessing import (
    crop_hp_region,
    crop_name_region,
    crop_set_number_region,
    preprocess_for_ocr,
)


def _clean_text(text: str) -> str:
    """Strip and normalize OCR output for card names."""
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[^\w\s/\-.'éÉ]", "", text)
    text = re.sub(r"^\d+\s*", "", text)
    return text.strip()


def _clean_number_text(text: str) -> str:
    """Strip and normalize OCR output for set number regions (preserves leading digits)."""
    text = text.strip()
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[^\w\s/\-]", "", text)
    return text.strip()


_NAME_PATTERN = re.compile(r"[A-Z][a-z]{3,}")
# Tesseract commonly removes the spaces ("EvolvesfromRockruff") or clips the
# leading "Evo" ("lves from Rockruff"). Either form is still the evolution
# banner, never the current card's name.
_EVOLVES_RE = re.compile(
    r"\b(?:[a-z]\s*)?(?:e?volves?|lves?)\s*(?:from|into)\s*.*",
    re.IGNORECASE,
)


def _extract_text_multi_threshold(region: Image.Image) -> str:
    """Fallback: try multiple fixed thresholds on upscaled grayscale.

    Handles gradient backgrounds (common on phone photos) where Otsu and
    adaptive thresholding fail.  Returns the first result containing a
    capitalized word (likely a Pokemon name).
    """
    import cv2

    from app.services.preprocessing import pil_to_cv2

    w, h = region.size
    scale = max(4, 400 // max(h, 1))
    up = region.resize((w * scale, h * scale), Image.LANCZOS)
    gray = cv2.cvtColor(pil_to_cv2(up), cv2.COLOR_BGR2GRAY)

    best = ""
    for thresh in [100, 120, 140]:
        _, binary = cv2.threshold(gray, thresh, 255, cv2.THRESH_BINARY)
        try:
            text = _clean_text(
                pytesseract.image_to_string(Image.fromarray(binary), config="--psm 7", timeout=_TESS_TIMEOUT)
            )
            if text and _NAME_PATTERN.search(text):
                return text
            if text and len(text) > len(best):
                best = text
        except (RuntimeError, OSError):
            continue

    if best:
        return best

    for thresh in [100, 120, 140]:
        _, binary = cv2.threshold(gray, thresh, 255, cv2.THRESH_BINARY)
        try:
            text = _clean_text(
                pytesseract.image_to_string(Image.fromarray(binary), config="--psm 6", timeout=_TESS_TIMEOUT)
            )
            if text and _NAME_PATTERN.search(text):
                return text
        except (RuntimeError, OSError):
            continue

    return best


def _extract_text_from_region(region: Image.Image, single_line_region: Image.Image | None = None) -> str:
    """Run OCR on a card image region, trying multiple approaches.

    ``single_line_region`` — a tighter crop holding one line of text, used for
    the --psm 7 (single line) passes. Feeding psm 7 a two-line crop makes
    Tesseract blend the lines into one string, which is how an evolution banner
    ("Evolves from Galarian Farfetch'd") leaks into the card name and cannot be
    stripped afterwards. The multi-line passes still see the full region.
    """
    if not tesseract_available():
        return ""

    line_region = single_line_region if single_line_region is not None else region

    # Tesseract frequently confuses short, hyphenated titles at native scanner
    # resolution (Ho-Oh -> "F1Q-Oh"). Upscale the untouched color crop before
    # thresholded fallbacks; preserving the printed outline is important here.
    scale = max(1, 220 // max(line_region.height, 1))
    direct = (
        line_region.resize((line_region.width * scale, line_region.height * scale), Image.LANCZOS)
        if scale > 1
        else line_region
    )
    raw_text = _clean_text(pytesseract.image_to_string(direct, config="--psm 7", timeout=_TESS_TIMEOUT))
    if raw_text and len(raw_text) >= 2:
        return raw_text

    processed = preprocess_for_ocr(line_region)
    text = _clean_text(pytesseract.image_to_string(processed, config="--psm 7", timeout=_TESS_TIMEOUT))
    if text and len(text) >= 2 and _NAME_PATTERN.search(text):
        return text

    psm6_text = _clean_text(pytesseract.image_to_string(region, config="--psm 6", timeout=_TESS_TIMEOUT))
    if psm6_text and _NAME_PATTERN.search(psm6_text):
        return psm6_text

    text = _extract_text_multi_threshold(region)
    if text and _NAME_PATTERN.search(text):
        return text

    return psm6_text if psm6_text and len(psm6_text) >= 2 else (text if text and len(text) >= 2 else "")


def _ocr_binaries(
    binaries: list[np.ndarray],
    digit_config: str,
    general_config: str,
) -> list[str]:
    """Run Tesseract on a list of binary images, return matched set numbers."""
    candidates: list[str] = []
    for binary_variant in binaries:
        img = Image.fromarray(binary_variant)
        for config in [digit_config, general_config]:
            try:
                text = _clean_number_text(pytesseract.image_to_string(img, config=config, timeout=_TESS_TIMEOUT))
                m = _SET_NUMBER_RE.search(text)
                if m:
                    candidates.append(m.group(0))
            except (RuntimeError, OSError):
                continue
    return candidates


def _prefer_letter_prefix(winner: str, candidates: list[str]) -> str:
    """If winner is digit-only (e.g. '10/32'), return a letter-prefixed version
    from candidates (e.g. 'RC10/RC32') that has the same numeric core."""
    digits = re.sub(r"[A-Za-z]", "", winner)
    if digits != winner:
        return winner
    for c in candidates:
        if re.sub(r"[A-Za-z]", "", c) == digits and c != winner:
            return c
    return winner


def _pick_consensus(candidates: list[str]) -> str | None:
    """Return the consensus winner from a list of OCR candidates, or None.

    Normalizes candidates by stripping letter prefixes for counting (so
    '10/32' from digit-only OCR and 'RC10/RC32' from general OCR count
    together), then returns the most informative version (with prefix).
    """
    if not candidates:
        return None
    from collections import Counter

    normalized = {c: re.sub(r"[A-Za-z]", "", c) for c in candidates}
    norm_counts = Counter(normalized[c] for c in candidates)
    winner_norm, count = norm_counts.most_common(1)[0]
    if count < 2 and len(candidates) > 1:
        winner_norm = normalized[candidates[0]]
    matching = [c for c in candidates if normalized[c] == winner_norm]
    matching.sort(key=len, reverse=True)
    return matching[0]


def _ocr_right_crop_fixed_thresholds(
    gray: np.ndarray,
    morph_kernel: np.ndarray,
    digit_config: str,
    general_config: str,
) -> tuple[list[str], str]:
    """Primary pass: fixed thresholds on the right-cropped region."""
    import cv2

    candidates: list[str] = []
    best_text = ""

    for thresh in [100, 120, 140, 160]:
        _, binary = cv2.threshold(gray, thresh, 255, cv2.THRESH_BINARY)
        binary_clean = cv2.morphologyEx(binary, cv2.MORPH_OPEN, morph_kernel)
        found = _ocr_binaries([binary, binary_clean], digit_config, general_config)
        candidates.extend(found)

        if len(candidates) >= 3:
            from collections import Counter

            norm_counts = Counter(re.sub(r"[A-Za-z]", "", c) for c in candidates)
            _, top_count = norm_counts.most_common(1)[0]
            if top_count >= 3:
                return candidates, best_text

        if not found:
            for variant in [binary, binary_clean]:
                try:
                    text = _clean_number_text(
                        pytesseract.image_to_string(
                            Image.fromarray(variant),
                            config=digit_config,
                            timeout=_TESS_TIMEOUT,
                        )
                    )
                    if _DIGITS_RE.search(text) and len(text) > len(best_text):
                        best_text = text
                except (RuntimeError, OSError):
                    continue

    return candidates, best_text


def _ocr_clahe_full_region(
    region: Image.Image,
    morph_kernel: np.ndarray,
    digit_config: str,
    general_config: str,
) -> list[str]:
    """Fallback: CLAHE on the full region (no right crop).

    Handles cards where the right crop cuts into digits (small set symbol
    badges) or where adaptive contrast normalizes variable backgrounds.
    """
    import cv2

    from app.services.preprocessing import pil_to_cv2

    w, h = region.size
    scale = max(4, 240 // max(h, 1))
    upscaled = region.resize((w * scale, h * scale), Image.LANCZOS)
    cv_img = pil_to_cv2(upscaled)
    full_gray = cv2.cvtColor(cv_img, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(full_gray)

    candidates: list[str] = []
    for thresh in [120, 140, 160]:
        _, binary = cv2.threshold(enhanced, thresh, 255, cv2.THRESH_BINARY)
        binary_clean = cv2.morphologyEx(binary, cv2.MORPH_OPEN, morph_kernel)
        candidates.extend(_ocr_binaries([binary, binary_clean], digit_config, general_config))
    return candidates


def _ocr_inverted_thresholds(
    gray: np.ndarray,
    morph_kernel: np.ndarray,
    digit_config: str,
    general_config: str,
) -> list[str]:
    """Fallback: inverted thresholds on the right crop.

    Handles metallic cards with light text on dark background.
    """
    import cv2

    candidates: list[str] = []
    for thresh in [80, 100, 120]:
        _, inv = cv2.threshold(gray, thresh, 255, cv2.THRESH_BINARY_INV)
        inv_clean = cv2.morphologyEx(inv, cv2.MORPH_OPEN, morph_kernel)
        candidates.extend(_ocr_binaries([inv, inv_clean], digit_config, general_config))
    return candidates


# Geometry of the sub-crop that `_extract_set_number_from_region` actually feeds Tesseract,
# as fractions of the already-cropped collector-line region. Named so the A/B harness in
# `scripts/measure_set_number_ocr.py` can retune them against the stored scan corpus.
SET_NUMBER_LEFT_TRIM = 0.45
SET_NUMBER_TOP_TRIM = 0.25

# Order in which `crop_set_number_region`'s narrow and tall variants are tried. The first
# crop yielding a plausible number/total pair wins, so this is a real precedence decision.
SET_NUMBER_WIDE_ORDER = (False, True)

# Whether to retry the tall left crop without the top trim once every other crop failed
# to yield a number/total pair. Off only so the A/B harness can measure what it recovers.
SET_NUMBER_UNTRIMMED_RETRY = True


def _extract_set_number_from_region(region: Image.Image, top_trim: float | None = None) -> str:
    """
    Aggressive OCR pipeline specifically for the set number region.

    Runs three passes (right-crop fixed thresholds, CLAHE full-region,
    inverted thresholds) and picks the result with the strongest consensus.

    *top_trim* overrides how much of the region's top is discarded before OCR; the
    default keeps the regulation-mark/set-code row out of the read, but on cards whose
    collector line sits high in the crop it beheads the digits instead, so the caller
    can retry without it.
    """
    if not tesseract_available():
        return ""

    from collections import Counter

    import cv2

    from app.services.preprocessing import pil_to_cv2

    w, h = region.size
    if top_trim is None:
        top_trim = SET_NUMBER_TOP_TRIM

    right_crop = region.crop((int(w * SET_NUMBER_LEFT_TRIM), int(h * top_trim), w, h))
    rw, rh = right_crop.size

    scale = max(8, 400 // max(rh, 1))
    upscaled = right_crop.resize((rw * scale, rh * scale), Image.LANCZOS)

    cv_img = pil_to_cv2(upscaled)
    gray = cv2.cvtColor(cv_img, cv2.COLOR_BGR2GRAY)

    digit_config = "--psm 6 -c tessedit_char_whitelist=0123456789/"
    general_config = "--psm 6"
    morph_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))

    # Quick pre-check: one or two Tesseract calls on a mid-range threshold.
    # Succeeds for most clear scans, avoiding the full multi-pass pipeline.
    _, quick_bin = cv2.threshold(gray, 120, 255, cv2.THRESH_BINARY)
    try:
        quick_img = Image.fromarray(quick_bin)
        digit_text = _clean_number_text(
            pytesseract.image_to_string(quick_img, config=digit_config, timeout=_TESS_TIMEOUT)
        )
        digit_m = _SET_NUMBER_RE.search(digit_text)
        if digit_m and _is_plausible_set_number(digit_m):
            result = digit_m.group(0)
            gen_text = _clean_number_text(
                pytesseract.image_to_string(quick_img, config=general_config, timeout=_TESS_TIMEOUT)
            )
            gen_m = _SET_NUMBER_RE.search(gen_text)
            if gen_m:
                gen_digits = re.sub(r"[A-Za-z]", "", gen_m.group(0))
                dig_digits = re.sub(r"[A-Za-z]", "", result)
                if gen_digits == dig_digits and gen_m.group(0) != result:
                    result = gen_m.group(0)
            return result
    except (RuntimeError, OSError):
        pass

    # Quick check failed — run the full multi-pass pipeline.
    # Start fallback passes early so they run in parallel with the primary
    # pass. If primary reaches consensus we ignore the results; otherwise
    # the fallbacks have had a head-start and we avoid waiting sequentially.
    clahe_fut = _fallback_pool.submit(_ocr_clahe_full_region, region, morph_kernel, digit_config, general_config)
    inv_fut = _fallback_pool.submit(_ocr_inverted_thresholds, gray, morph_kernel, digit_config, general_config)

    # Primary pass (runs on calling thread while fallbacks run on pool threads)
    primary_candidates, best_text = _ocr_right_crop_fixed_thresholds(gray, morph_kernel, digit_config, general_config)

    # Short-circuit: if the primary pass has strong consensus, skip the
    # expensive CLAHE and inverted fallback results (~2-4s of Tesseract).
    if primary_candidates:
        norm_counts = Counter(re.sub(r"[A-Za-z]", "", c) for c in primary_candidates)
        _, norm_count = norm_counts.most_common(1)[0]
        if norm_count >= 3:
            return _pick_consensus(primary_candidates)

    # Primary consensus weak — collect fallback results (already running).
    clahe_candidates = clahe_fut.result()
    inv_candidates = inv_fut.result()

    # Pick the pool with the strongest consensus count.
    # Pools are kept separate to avoid cross-contamination (mixing inverted
    # results into the primary pool caused regressions on cards like froslass).
    # Fallback pools need count >= 2 to be eligible (single garbage matches
    # from CLAHE/inverted shouldn't participate).
    best_result = None
    best_count = 0
    for candidates in [primary_candidates, clahe_candidates, inv_candidates]:
        if not candidates:
            continue
        counts = Counter(candidates)
        winner, count = counts.most_common(1)[0]
        if candidates is not primary_candidates and count < 2:
            continue
        if count > best_count:
            best_count = count
            best_result = winner

    if best_result is not None:
        return best_result

    if _DIGITS_RE.search(best_text) and len(re.findall(r"\d", best_text)) >= 3:
        return best_text

    # Final fallback: Otsu on the full region
    full_scale = max(5, 300 // max(h, 1))
    full_up = region.resize((w * full_scale, h * full_scale), Image.LANCZOS)
    full_cv = pil_to_cv2(full_up)
    full_gray = cv2.cvtColor(full_cv, cv2.COLOR_BGR2GRAY)
    _, otsu = cv2.threshold(full_gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    for config in [digit_config, general_config]:
        try:
            text = _clean_number_text(
                pytesseract.image_to_string(Image.fromarray(otsu), config=config, timeout=_TESS_TIMEOUT)
            )
            if _SET_NUMBER_RE.search(text):
                return text
            if _DIGITS_RE.search(text) and len(text) > len(best_text):
                best_text = text
        except (RuntimeError, OSError) as e:
            logger.warning("Tesseract OCR failed for set number fallback: %s", e)
            continue

    return best_text


def _extract_set_number_from_right_region(region: Image.Image) -> str:
    """Add right-aware OCR only when the established pipeline reads nothing."""
    result = _extract_set_number_from_region(region)
    if result:
        return result

    # Padding by one third makes the established 25% top crop land on the
    # original top edge instead of shearing the right-side number band.
    w, h = region.size
    pad = (h + 2) // 3
    padded = Image.new(region.mode, (w, h + pad), "white")
    padded.paste(region, (0, pad))
    result = _extract_set_number_from_region(padded)
    if result:
        return result

    try:
        import cv2
        import numpy as np

        gray = np.asarray(region.convert("L"))
        denoised = cv2.medianBlur(gray, 3)
        upscaled = cv2.resize(denoised, None, fx=10, fy=10, interpolation=cv2.INTER_LANCZOS4)
        blurred = cv2.GaussianBlur(upscaled, (5, 5), 0)
        _, otsu = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        text = _clean_number_text(
            pytesseract.image_to_string(
                Image.fromarray(otsu),
                config="--psm 7 -c tessedit_char_whitelist=0123456789/",
                timeout=_TESS_TIMEOUT,
            )
        )
        if _SET_NUMBER_RE.search(text):
            return text
    except (RuntimeError, OSError, ValueError):
        pass
    return result


def _extract_name_aggressive(name_region: Image.Image, card_image: Image.Image = None) -> str | None:
    """Multi-threshold name OCR for phone photos where standard OCR fails."""
    if not tesseract_available():
        return None

    import re as _re

    import cv2

    from app.services.preprocessing import pil_to_cv2

    def _try_region(region: Image.Image) -> str | None:
        w, h = region.size
        upscaled = region.resize((w * 4, h * 4), Image.LANCZOS)
        cv_img = pil_to_cv2(upscaled)
        gray = cv2.cvtColor(cv_img, cv2.COLOR_BGR2GRAY)
        best_text = None
        best_score = 0
        for thresh in [100, 120, 140]:
            _, binary = cv2.threshold(gray, thresh, 255, cv2.THRESH_BINARY)
            try:
                text = _clean_text(
                    pytesseract.image_to_string(
                        Image.fromarray(binary),
                        config="--psm 6",
                        timeout=_TESS_TIMEOUT,
                    )
                )
                if not text or len(text) < 3:
                    continue
                alpha_words = [_re.sub(r"[^a-zA-ZéÉ]", "", w) for w in text.split()]
                score = sum(len(w) for w in alpha_words if len(w) >= 4)
                if score > best_score:
                    best_score = score
                    best_text = text
            except (RuntimeError, OSError):
                continue
        return best_text

    result = _try_region(name_region)
    if result and _has_plausible_name(result):
        return result

    if card_image is not None:
        cw, ch = card_image.size
        wider = card_image.crop((int(cw * 0.02), int(ch * 0.01), int(cw * 0.85), int(ch * 0.12)))
        wider_result = _try_region(wider)
        if wider_result and _has_plausible_name(wider_result):
            return wider_result

    return result


_NON_NAME_WORDS = frozenset(
    {
        "basic",
        "stage",
        "mega",
        "break",
        "level",
        "vstar",
        "vmax",
        "item",
        "trainer",
        "supporter",
        "stadium",
        "energy",
        "evolve",
        "evolves",
        "from",
        "into",
    }
)


def _has_plausible_name(text: str) -> bool:
    """Check if OCR text contains at least one word that looks like a card name."""
    import re as _re

    for w in text.split():
        cleaned = _re.sub(r"[^a-zA-ZéÉ]", "", w)
        if len(cleaned) >= 4 and cleaned.lower() not in _NON_NAME_WORDS:
            return True
    return False


def _strip_evolution_text(text: str) -> str:
    """Remove 'Evolves from/into X' — it's the pre-evolution, not the card name."""
    return _EVOLVES_RE.sub("", text).strip()


# A second text line must start below this fraction of the name crop before it
# is treated as the evolution banner rather than a split of the title itself.
_SECOND_LINE_MIN_TOP = 0.45


def _crop_name_line(name_region: Image.Image) -> Image.Image:
    """Crop the name region down to its first text line.

    Evolution cards print "Evolves from X" immediately below the name, inside
    the same crop, and --psm 7 blends the two into one string (see
    _extract_text_from_region). The cut is driven by detected line geometry
    rather than a fixed fraction: on the usual one-line crop nothing is removed,
    so titles that sit low or run tall keep every pixel they have today.
    """
    if not tesseract_available():
        return name_region
    try:
        data = pytesseract.image_to_data(
            name_region,
            config="--psm 6",
            output_type=pytesseract.Output.DICT,
            timeout=_TESS_TIMEOUT,
        )
    except (RuntimeError, OSError, ValueError, TypeError) as e:
        logger.debug("Name line detection failed: %s", e)
        return name_region

    line_tops: dict[tuple[int, int, int], int] = {}
    for i, text in enumerate(data["text"]):
        if not text.strip() or int(data["conf"][i]) <= 0:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        top = data["top"][i]
        line_tops[key] = min(line_tops.get(key, top), top)
    lines = sorted(line_tops.values())
    if len(lines) < 2:
        return name_region
    w, h = name_region.size
    second_top = lines[1]
    if second_top < h * _SECOND_LINE_MIN_TOP:
        return name_region
    return name_region.crop((0, 0, w, second_top))


def _extract_name(card_image: Image.Image) -> str | None:
    try:
        name_region = crop_name_region(card_image)
        name_text = _extract_text_from_region(name_region, single_line_region=_crop_name_line(name_region))
        if name_text:
            name_text = _strip_evolution_text(name_text)
        if name_text and len(name_text) >= 2 and _has_plausible_name(name_text):
            return name_text
        aggressive = _extract_name_aggressive(name_region, card_image)
        if aggressive:
            aggressive = _strip_evolution_text(aggressive)
        if aggressive and len(aggressive) >= 3 and _has_plausible_name(aggressive):
            return aggressive
        if name_text and len(name_text) >= 2:
            return name_text
    except (ValueError, RuntimeError, OSError) as e:
        logger.warning("OCR name extraction failed: %s", e)
    return None


def _is_plausible_set_number(m: re.Match) -> bool:
    """Return True if a regex match looks like a real set number, not noise.

    Rejects single-digit/single-digit matches like '7/7' (retreat cost) or
    '1/1' that are too small to be realistic set numbers.
    """
    num_digits = len(re.sub(r"[^0-9]", "", m.group(1)))
    total_digits = len(re.sub(r"[^0-9]", "", m.group(2)))
    return num_digits >= 2 or total_digits >= 2


# The copyright line ("©2021 Pokémon / Nintendo / Creatures / GAME FREAK") sits
# on the same bottom strip as the collector number and the wide crops routinely
# catch it. The © glyph reads as a digit or vanishes, so the year arrives as
# "2021", "02021" or "62021". No card prints a bare four-digit collector number,
# and letting a year through is actively harmful: a promo numbered 21 with no
# printed total "verifies" against "02021" and hijacks the match.
#
# Dual-copyright cards stack two marks on one line ("©2022 Niantic, ©2022
# Pokémon" on Pokemon GO), so both glyphs can survive as digits and the year
# arrives with TWO leading digits — "062022" on Numel 13/78, which then read as
# a collector number and raised a false "Set mismatch" against a correct match.
# A trailing year cannot be a real total either (no set prints 1900+ cards), so
# widening the leading allowance cannot swallow a genuine compact number/total
# pair like "171217" (171/217) — its last four digits are not a year.
_COPYRIGHT_YEAR_RE = re.compile(r"^[0-9]{0,2}(?:19|20)\d{2}$")


def _is_copyright_year(text: str | None) -> bool:
    if not text:
        return False
    return bool(_COPYRIGHT_YEAR_RE.match(re.sub(r"[^0-9]", "", text)))


def _left_looks_like_set_number(raw: str) -> bool:
    """Return True only for a credible number-only collector-number read."""
    if not raw:
        return False
    candidates = [m.group(1) for m in _NUM_ONLY_RE.finditer(raw) if not _is_copyright_year(m.group(1))]
    return len(candidates) == 1 and len(candidates[0]) <= 5


# Memoizes set-number OCR per PIL Image *object* (identity-keyed via id(),
# never by pixel content — near-identical images must not collide; PIL Images
# are unhashable, so a WeakKeyDictionary is not an option). The same image
# object is OCR'd for the set number by several pipeline stages (speculative
# full OCR, set verification, energy rerank, OCR-only fallback); each pass
# costs dozens of Tesseract subprocesses. Future-based so concurrent callers
# on the same object also dedup. weakref.finalize evicts the entry when the
# image is garbage-collected (image objects live one identify call), which
# also guards against id() reuse.
_set_number_memo: dict[int, Future] = {}
_set_number_memo_lock = threading.Lock()


def _evict_set_number_memo(key: int) -> None:
    with _set_number_memo_lock:
        _set_number_memo.pop(key, None)


def _extract_set_number(card_image: Image.Image) -> str | None:
    key = id(card_image)
    with _set_number_memo_lock:
        fut = _set_number_memo.get(key)
        is_owner = fut is None
        if is_owner:
            fut = Future()
            _set_number_memo[key] = fut
            weakref.finalize(card_image, _evict_set_number_memo, key)
    if not is_owner:
        return fut.result()
    try:
        result = _extract_set_number_uncached(card_image)
    except BaseException as e:
        _evict_set_number_memo(key)
        fut.set_exception(e)
        raise
    fut.set_result(result)
    return result


def _extract_set_number_uncached(card_image: Image.Image) -> str | None:
    try:
        best_raw: str = ""

        for side in ("left", "right"):
            for wide in SET_NUMBER_WIDE_ORDER:
                region = crop_set_number_region(card_image, wide=wide, side=side)
                raw = (
                    _extract_set_number_from_right_region(region)
                    if side == "right"
                    else _extract_set_number_from_region(region)
                )
                m = _SET_NUMBER_RE.search(raw)
                # Pair discovery has structural precedence: every crop gets a
                # chance to supply a pair before any bare number is considered.
                if m and _is_plausible_set_number(m) and not _is_copyright_year(m.group(1)):
                    return f"{m.group(1)}/{m.group(2)}"
                if _is_copyright_year(raw):
                    # A crop that read nothing but the copyright year carries no
                    # collector-number signal; let the remaining crops speak.
                    continue
                if not best_raw and raw and (side == "right" or _left_looks_like_set_number(raw)):
                    best_raw = raw

        # Last pair-discovery attempt: the tall left crop read without the top trim.
        # When the collector line sits high in that crop the trim slices the digits in
        # half and every attempt above returns noise -- Fan Rotom ASC 171/217 read as
        # nothing at all, so the scan fell through to the earliest-print default and
        # came back as its Stellar Crown original. Running last means it can only
        # supply a pair where none was found, never displace one that already worked.
        if SET_NUMBER_UNTRIMMED_RETRY:
            region = crop_set_number_region(card_image, wide=True, side="left")
            raw = _extract_set_number_from_region(region, top_trim=0.0)
            m = _SET_NUMBER_RE.search(raw)
            if m and _is_plausible_set_number(m) and not _is_copyright_year(m.group(1)):
                return f"{m.group(1)}/{m.group(2)}"

        # Only after the complete pair-discovery phase may a bare number win.
        # Number-only fallback, for promos that print no "/total". Measured over
        # 34.5k stored readings it was right 6% of the time (237/4011) against
        # 74% for readings that carried a total — it was mostly mining stray
        # digits out of the copyright strip and reporting them as the scanned
        # number, which then failed verification and raised a false "Set
        # mismatch" on an otherwise correct match (Numel 13/78 read "062022").
        # A crop that genuinely shows just a collector number yields ONE digit
        # run; several runs means we are reading noise, so decline instead.
        candidates = [m.group(1) for m in _NUM_ONLY_RE.finditer(best_raw) if not _is_copyright_year(m.group(1))]
        if len(candidates) == 1:
            return candidates[0]
    except (ValueError, RuntimeError, OSError) as e:
        logger.warning("OCR set number extraction failed: %s", e)
    return None


def _extract_hp(card_image: Image.Image) -> str | None:
    try:
        hp_region = crop_hp_region(card_image)
        hp_text = _extract_text_from_region(hp_region)
        hp_match = _HP_FORWARD_RE.search(hp_text)
        if hp_match:
            return hp_match.group(1)
        hp_match = _HP_REVERSE_RE.search(hp_text)
        if hp_match:
            return hp_match.group(1)
    except (ValueError, RuntimeError, OSError) as e:
        logger.warning("OCR HP extraction failed: %s", e)
    return None


_ocr_pool = ThreadPoolExecutor(max_workers=3)
_fallback_pool = ThreadPoolExecutor(max_workers=2)


def extract_set_number_only(card_image: Image.Image) -> dict[str, str | None]:
    """Lightweight OCR: extract only the set number (skip name and HP)."""
    return {
        "name": None,
        "set_number": _extract_set_number(card_image),
        "hp": None,
    }


def extract_card_text(card_image: Image.Image) -> dict[str, str | None]:
    """
    Extract text from key regions of a Pokemon card.

    Returns dict with keys: name, set_number, hp
    """
    # PIL opens files lazily.  The three workers below can otherwise race while
    # decoding the same image stream, corrupting the PNG parser and silently
    # losing the name/HP signals that keep number-only OCR from picking an
    # unrelated card.  Materialize the pixels once on the calling thread before
    # sharing the image for read-only crops.
    card_image.load()
    t0 = time.perf_counter()
    fut_name = _ocr_pool.submit(_extract_name, card_image)
    fut_set = _ocr_pool.submit(_extract_set_number, card_image)
    fut_hp = _ocr_pool.submit(_extract_hp, card_image)

    result = {
        "name": fut_name.result(),
        "set_number": fut_set.result(),
        "hp": fut_hp.result(),
    }
    logger.debug(
        "extract_card_text: %.1fms name=%s set=%s hp=%s",
        (time.perf_counter() - t0) * 1000,
        result["name"],
        result["set_number"],
        result["hp"],
    )
    return result
