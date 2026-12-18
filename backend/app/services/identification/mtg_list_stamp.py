"""Detection of The List's planeswalker stamp in the bottom-left corner.

The List (Scryfall set ``plst``) reprints a card in the frame it was originally
printed in, with the same artwork and the same collector info line — the only
mark on the face that separates the two is a small planeswalker symbol stamped
into the bottom-left corner. Artwork phash cannot see a stamp that small, and
the info line does not mention it, so without this detector a List card is
indistinguishable from the printing it copies, which is a different product at a
different price.

The stamp sits at the same spot whatever frame the reprinted card uses (x 1.4 –
5.2%, y 92.5 – 97.7% of the card face), so it is found by normalised template
matching over the bottom-left corner across a range of stamp sizes. The search
window is deliberately larger than the stamp: a scan comes in warped, a degree
or two rotated, and sometimes clipped at the very bottom edge.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

_TEMPLATE_PATH = Path(__file__).parent / "assets" / "mtg_list_stamp.png"

# Corner searched for the stamp, as fractions of the card face.
_WINDOW_RIGHT = 0.16
_WINDOW_TOP = 0.85
# Stamp heights tried, as a fraction of card height; the printed stamp is ~5.2%.
_SCALES = (0.036, 0.042, 0.048, 0.054, 0.060, 0.066)
# Correlation above which the corner is taken to carry the stamp. Measured over a
# scanned The List box (stamped scans 0.87 and up, unstamped 0.72 and below) and
# over reference images (99% of non-List cards below 0.77).
_MATCH_THRESHOLD = 0.80

_template: np.ndarray | None = None
_template_lock = threading.Lock()
_template_failed = False


def _load_template() -> np.ndarray | None:
    """The stamp template, loaded once. None when the asset cannot be read."""
    global _template, _template_failed
    if _template is None and not _template_failed:
        with _template_lock:
            if _template is None and not _template_failed:
                try:
                    _template = np.array(Image.open(_TEMPLATE_PATH).convert("L"))
                except (OSError, ValueError) as e:
                    logger.warning("List-stamp template unavailable: %s", e)
                    _template_failed = True
    return _template


def stamp_score(image: Image.Image) -> float:
    """Best normalised correlation with the stamp in the card's bottom-left corner."""
    template = _load_template()
    if template is None:
        return 0.0
    import cv2

    try:
        gray = np.array(image.convert("L"))
    except (OSError, ValueError):
        return 0.0
    height, width = gray.shape[:2]
    window = gray[int(height * _WINDOW_TOP) :, : int(width * _WINDOW_RIGHT)]
    if window.size == 0:
        return 0.0

    aspect = template.shape[1] / template.shape[0]
    best = 0.0
    for scale in _SCALES:
        stamp_h = int(height * scale)
        stamp_w = max(6, int(stamp_h * aspect))
        if stamp_h < 8 or window.shape[0] < stamp_h or window.shape[1] < stamp_w:
            continue
        resized = cv2.resize(template, (stamp_w, stamp_h), interpolation=cv2.INTER_AREA)
        match = cv2.matchTemplate(window, resized, cv2.TM_CCOEFF_NORMED)
        best = max(best, float(match.max()))
    return best


def has_list_stamp(*images: Image.Image | None) -> bool:
    """True when any of the given views of one card shows the List stamp.

    Both the warped card and the raw scan are worth trying: warping squares the
    card up for matching, but it also occasionally clips the bottom edge the
    stamp sits on, and the raw scan still has it.
    """
    for image in images:
        if image is None:
            continue
        try:
            if stamp_score(image) >= _MATCH_THRESHOLD:
                return True
        except (ImportError, RuntimeError, ValueError) as e:
            logger.warning("List-stamp detection failed: %s", e)
            return False
    return False
