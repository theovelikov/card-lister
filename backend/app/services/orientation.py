"""
Automatic orientation correction for uploaded card scans.

Runs at the two ingest decode points (HTTP identify endpoints and the scan
watcher) so every downstream consumer — phash matching, OCR crops,
condition/finish estimation, stored previews, eBay photos — sees an upright
card without manual rotation.

Three stages, each skippable on failure:
1. EXIF transpose (phone photos carry orientation tags PIL ignores on decode).
2. Aspect step: landscape card → portrait via a lossless 90° CW transpose.
3. 0-vs-180 disambiguation — fronts compare OCR confidence upright vs flipped
   (tesseract's dedicated OSD mode was evaluated and rejected: on card art it
   returns confidences near zero and misreads full-art trainers outright);
   backs check the central Pokéball, whose red hemisphere sits on top.
"""

from __future__ import annotations

import logging
import re
from functools import lru_cache

from PIL import Image, ImageOps

from app.config import settings
from app.services.preprocessing import (
    _EXTRACT_MAX_LONG_EDGE,
    ASPECT_TOLERANCE,
    POKEMON_CARD_ASPECT,
    _find_card_contour,
    extract_card_from_scan,
    pil_to_cv2,
)

logger = logging.getLogger(__name__)

# Flip 180 only when the flipped read clearly dominates: text-light cards
# (basic energies) score in the low hundreds either way, and one fixture
# scores 0 upright / ~550 flipped — a lower floor would flip upright cards.
# Missed flips are safe (identifier's 180° retry still handles matching).
_FLIP_MARGIN = 1.5
_FLIP_FLOOR = 800

# Minimum word confidence counted toward an orientation's score.
_WORD_CONF_MIN = 30

# OCR needs legible text; extracted cards are upscaled to at least this height.
_OCR_MIN_HEIGHT = 1000

# Matches ocr._TESS_TIMEOUT — hard ceiling per tesseract subprocess.
_TESS_TIMEOUT = 10

# Back-side Pokéball check: fraction of strongly-red pixels in the card's
# central region, split top vs bottom half. Real back measures ~0.22 top /
# 0.00 bottom upright; MTG backs and sleeves measure ~0 everywhere and fall
# under the floor, making the check a no-op for them.
_BALL_RED_FLOOR = 0.02
_BALL_RED_MARGIN = 2.0


def _card_is_landscape(image: Image.Image) -> bool | None:
    """Return True/False for the card's orientation, None when undecidable."""
    import cv2

    cv_img = pil_to_cv2(image)
    h, w = cv_img.shape[:2]
    long_edge = max(h, w)
    if long_edge > _EXTRACT_MAX_LONG_EDGE:
        scale = _EXTRACT_MAX_LONG_EDGE / long_edge
        cv_img = cv2.resize(cv_img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)

    # Include nested contours here because scanner bed/frame edges frequently
    # enclose the actual card.  The orientation-only search ranks candidates by
    # closeness to the physical card aspect; extraction remains conservative.
    contour = _find_card_contour(cv_img, include_nested=True)
    if contour is not None:
        _, _, bw, bh = cv2.boundingRect(contour)
        aspect = min(bw, bh) / max(bw, bh) if max(bw, bh) > 0 else 0
        if abs(aspect - POKEMON_CARD_ASPECT) <= ASPECT_TOLERANCE:
            return bw > bh

    # No usable contour: trust the whole frame only when it is itself
    # card-shaped (borderless scan / tight phone crop).
    frame_aspect = min(w, h) / max(w, h) if max(w, h) > 0 else 0
    if abs(frame_aspect - POKEMON_CARD_ASPECT) <= ASPECT_TOLERANCE:
        return w > h
    return None


def _ocr_conf_score(image: Image.Image) -> int:
    """Sum of confident OCR word scores — higher when text is upright."""
    import pytesseract
    from pytesseract import Output

    data = pytesseract.image_to_data(image, config="--psm 6", output_type=Output.DICT, timeout=_TESS_TIMEOUT)
    return sum(
        int(conf)
        for conf, text in zip(data["conf"], data["text"], strict=False)
        if int(conf) > _WORD_CONF_MIN and text.strip()
    )


@lru_cache(maxsize=1)
def _normalized_card_names() -> frozenset[str]:
    """Normalized English card names used only as an orientation sanity check."""
    from app.db.database import get_connection

    conn = get_connection()
    try:
        rows = conn.execute("SELECT DISTINCT name FROM cards WHERE language = 'en' AND game = 'pokemon'").fetchall()
    finally:
        conn.close()
    return frozenset(re.sub(r"[^a-z0-9]", "", row["name"].lower()) for row in rows if row["name"])


def _name_crop_matches_catalog(image: Image.Image) -> bool:
    """Whether the top name strip contains a known card name.

    OCR sometimes splits a title (``Bina cle``), so contiguous word runs are
    joined before comparison. Short one-character debris is excluded.
    """
    from app.services.ocr import _extract_name

    text = (_extract_name(image) or "").strip()
    words = [re.sub(r"[^a-z0-9]", "", word.lower()) for word in text.split()]
    words = [word for word in words if len(word) >= 2]
    names = _normalized_card_names()
    for start in range(len(words)):
        joined = ""
        for end in range(start, min(len(words), start + 5)):
            joined += words[end]
            if len(joined) >= 4 and joined in names:
                return True
    return False


def _is_upside_down(scan: Image.Image) -> bool:
    """Compare OCR confidence of the extracted card as-is vs flipped 180."""
    from app.services.tesseract import tesseract_available

    if not tesseract_available():
        return False

    card = extract_card_from_scan(scan)
    if card.height < _OCR_MIN_HEIGHT:
        scale = _OCR_MIN_HEIGHT / card.height
        card = card.resize((int(card.width * scale), _OCR_MIN_HEIGHT), Image.LANCZOS)

    try:
        upright = _ocr_conf_score(card)
        flipped = _ocr_conf_score(card.transpose(Image.Transpose.ROTATE_180))
    except Exception:
        # Tesseract timeout / subprocess failure — non-fatal, keep as-is.
        return False
    confidence_votes_flip = flipped > max(upright * _FLIP_MARGIN, _FLIP_FLOOR)
    if not confidence_votes_flip:
        return False

    # Regression: an upright reverse-holo Binacle scored 220 upright / 885
    # flipped because Tesseract assigned high confidence to upside-down attack
    # text. Its upright name crop cleanly reads "Binacle", while the flipped
    # crop is a long collector/legal-text hallucination. Do not let aggregate
    # confidence overturn that stronger positional evidence.
    try:
        upright_has_name = _name_crop_matches_catalog(card)
        flipped_has_name = _name_crop_matches_catalog(card.transpose(Image.Transpose.ROTATE_180))
        if upright_has_name and not flipped_has_name:
            return False
    except Exception:
        # Keep the existing confidence decision when the semantic veto fails.
        pass
    return True


def _back_is_upside_down(scan: Image.Image) -> bool:
    """Detect a flipped card back via the central Pokéball's red hemisphere.

    The Pokemon back design is otherwise 180°-symmetric (the wordmark appears
    upright at the top and mirrored at the bottom), but the ball's red half
    always sits on top. Text-free, so OCR comparison can't work here.
    """
    import numpy as np

    def _red_split(img: Image.Image) -> tuple[float, float, float]:
        w, h = img.size
        center = img.crop((int(w * 0.2), int(h * 0.28), int(w * 0.8), int(h * 0.72)))
        arr = np.asarray(center, dtype=np.int16)
        red = (arr[:, :, 0] > arr[:, :, 1] + 40) & (arr[:, :, 0] > arr[:, :, 2] + 40) & (arr[:, :, 0] > 90)
        half = red.shape[0] // 2
        return red.mean(), red[:half].mean(), red[half:].mean()

    card = extract_card_from_scan(scan)
    total, top, bottom = _red_split(card)
    if card is not scan and total < _BALL_RED_FLOOR:
        # A bad extraction can crop the ball away entirely — retry on the raw
        # scan, where the center region still lands on the ball for the usual
        # card-filling capture.
        total, top, bottom = _red_split(scan)
    if total < _BALL_RED_FLOOR:
        return False
    return bottom > top * _BALL_RED_MARGIN


def orient_scan(image: Image.Image, *, side: str = "front") -> tuple[Image.Image, int]:
    """Return (upright image, degrees rotated clockwise: 0/90/180/270).

    Never raises — any failure returns the exif-transposed input and 0.
    Pass side="back" for card backs: 0-vs-180 is then decided by the
    Pokéball red-hemisphere check instead of OCR confidence.
    """
    img = ImageOps.exif_transpose(image)
    img = img.convert("RGB")
    if not settings.auto_orient_enabled:
        return img, 0

    applied = 0
    try:
        if _card_is_landscape(img):
            # PIL ROTATE_270 turns the content 90° clockwise, matching the
            # extract_card_from_scan cv2.ROTATE_90_CLOCKWISE convention.
            img = img.transpose(Image.Transpose.ROTATE_270)
            applied = 90

        flipped = _back_is_upside_down(img) if side == "back" else _is_upside_down(img)
        if flipped:
            img = img.transpose(Image.Transpose.ROTATE_180)
            applied = (applied + 180) % 360
    except Exception:
        logger.warning("orient_scan failed; returning image unrotated", exc_info=True)
        return img, applied

    if applied:
        logger.info("orient_scan applied %d° clockwise rotation", applied)
    return img, applied
