"""Reads the set code and collector line off a modern card's bottom-left strip.

Cards from Sword & Shield onwards print a boxed block at the bottom left —
regulation mark, set code and language ("J | CRI EN") — immediately followed by
the collector line ("072/086") and the rarity glyph. The set code names the set
outright, so unlike the artwork hash it does not care that heavy reverse-holo
foil has destroyed every pixel statistic on the card.

Nothing else in the identification pipeline reads that box. This module does,
and only answers when the code and the printed denominator agree about the same
set — two independent groups off the same strip, so a stray letter run in the
foil noise cannot invent a set. The band is cropped and binarised for this line
specifically: the general set-number OCR aims at a wider bottom crop and, on
these cards, reads the rarity glyph as a digit or misses the line entirely.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from PIL import Image

from app.db.database import get_connection
from app.services.tesseract import pytesseract, tesseract_available

from .ocr_number_matching import normalize_card_number, ocr_total_prefix_match

logger = logging.getLogger(__name__)

# Fractional crop of the collector strip: the left third of the card, spanning
# the set-code box and the collector line but stopping above the copyright line.
_BAND = (0.02, 0.925, 0.34, 0.972)

_UPSCALE = 8
_TESS_TIMEOUT = 8
_TESS_CONFIG = "--psm 6"

# The strip's background is a printed gradient running green to brown, so one
# grey level binarises this scan and erases the next. Dividing the band by a
# morphological closing of itself — a background estimate taken with a kernel
# wider than any glyph — flattens the gradient first, after which a single Otsu
# split is stable. The kernel is a fraction of the band's height so it scales
# with the scan; three fractions cover the range from thin boxed capitals to
# the fat italic collector digits.
#
# Each fraction runs twice, on the band and on its negative. The collector line
# is printed dark on light on most cards but light on dark over a dark
# illustration (Pitch Black's Antique Armor Fossil), and closing only estimates
# the background it was aimed at.
_BACKGROUND_KERNEL_FRACTIONS = (0.20, 0.33, 0.50)
_POLARITIES = (False, True)

# Two plain percentile thresholds as well: background division occasionally
# eats a thin glyph outright, and these recover the collector line's slash,
# which is what turns a pair of digit runs into a number/total reading.
_PERCENTILES = (18, 30)

_ALPHA_RUN_RE = re.compile(r"[A-Z]{3,10}")

# Tesseract renders the boxed capitals in mixed case and confuses I with l and
# 1, so "CRI" comes back as "cRlad". Fold those before matching a set code.
_CODE_CONFUSIONS = str.maketrans({"l": "I", "1": "I", "|": "I", "0": "O", "5": "S"})
_PAIR_RE = re.compile(r"(\d{1,4})\s*/\s*(\d{1,4})")

# The boxed set code is a Sword & Shield-era printing element; earlier cards
# carry no such box, so a letter run read off one of them is noise. Older sets
# keep PTCGO codes in the catalog ("EX", "DP", "MA") and accepting those would
# let that noise name a set.
_CODE_ERA_START = "2020/01/01"


@dataclass(frozen=True)
class StripReading:
    """The set a collector strip names, plus the collector number printed on it.

    ``set_id`` is trustworthy: the code and the denominator had to agree on it.
    ``number`` is the best-voted numerator and is *not* — the band's left edge
    clips its leading digit often enough that callers should use it to choose
    among candidates already in the set, not as an identity on its own.
    """

    set_code: str
    set_id: str
    printed_total: int | None
    number: str | None


@lru_cache(maxsize=4)
def _code_index(language: str, game: str) -> dict[str, tuple[str, int | None]]:
    """PTCGO set code -> (set_id, printed total) for sets that print the code box.

    Codes shared by more than one set (the parallel trainer-gallery subsets) are
    dropped: without a unique set the code resolves nothing. A set whose printed
    total the catalog is missing is kept with ``None`` — the denominator cannot
    corroborate it, so it falls back to corroboration by visual candidate. Pitch
    Black shipped with no printed total and is exactly that case.
    """
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT DISTINCT set_ptcgo_code AS code, set_id, set_printed_total AS total
            FROM cards
            WHERE game = ? AND language = ? AND set_ptcgo_code IS NOT NULL AND set_ptcgo_code != ''
              AND set_release_date >= ?
            """,
            (game, language, _CODE_ERA_START),
        ).fetchall()
    finally:
        conn.close()
    index: dict[str, tuple[str, int | None]] = {}
    clashing: set[str] = set()
    for row in rows:
        code = str(row["code"]).upper()
        if len(code) < 3:
            continue
        if code in index and index[code][0] != row["set_id"]:
            clashing.add(code)
            continue
        index[code] = (row["set_id"], int(row["total"]) if row["total"] is not None else None)
    for code in clashing:
        index.pop(code, None)
    return index


def _band(card_image: Image.Image) -> Image.Image:
    width, height = card_image.size
    left, top, right, bottom = _BAND
    return card_image.crop((int(width * left), int(height * top), int(width * right), int(height * bottom))).convert(
        "L"
    )


def _ocr(binary: np.ndarray) -> str:
    try:
        return pytesseract.image_to_string(Image.fromarray(binary), config=_TESS_CONFIG, timeout=_TESS_TIMEOUT).replace(
            "\n", " "
        )
    except (RuntimeError, OSError) as e:
        logger.debug("Collector-strip OCR pass failed: %s", e)
        return ""


def _read_band(band: Image.Image) -> Iterator[str]:
    """OCR the strip once per binarisation, yielding each read as it lands.

    Lazy so the caller can stop early: most scans reach an answer on the first
    pass or two, and cards old enough to print no code box bail out after one.
    """
    import cv2

    upscaled = np.asarray(band.resize((band.width * _UPSCALE, band.height * _UPSCALE), Image.LANCZOS))
    for inverted in _POLARITIES:
        source = 255 - upscaled if inverted else upscaled
        for fraction in _BACKGROUND_KERNEL_FRACTIONS:
            size = int(source.shape[0] * fraction) | 1
            background = cv2.morphologyEx(
                source, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
            )
            flattened = cv2.divide(source, background, scale=255)
            yield _ocr(cv2.threshold(flattened, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1])
    for percentile in _PERCENTILES:
        threshold = int(np.percentile(upscaled, percentile))
        yield _ocr(cv2.threshold(upscaled, threshold, 255, cv2.THRESH_BINARY)[1])


def _codes_in(text: str, index: dict[str, tuple[str, int]]) -> list[str]:
    """Catalog set codes appearing in one read of the strip."""
    folded = text.translate(_CODE_CONFUSIONS).upper()
    # The box prints the code flush against the "EN" language tag and the
    # collector digits crowd it from the right, so Tesseract returns it inside
    # a longer run ("CRIEX", "HASCEN"): match within the run.
    return [code for run in _ALPHA_RUN_RE.findall(folded) for code in index if code in run]


def _total_corroborates(ocr_total: str, printed_total: int) -> bool:
    """True when the printed denominator agrees with the set the code named.

    Equality is the normal case. A strict prefix is accepted because the band's
    right edge clips the last digit often enough to matter ("176/217" reads as
    "176/21"), and a prefix still tells the sets apart.
    """
    if normalize_card_number(ocr_total) == normalize_card_number(str(printed_total)):
        return True
    return ocr_total_prefix_match(ocr_total, printed_total)


def read_collector_strip(
    card_image: Image.Image,
    language: str = "en",
    game: str = "pokemon",
    candidates: frozenset[tuple[str, str]] | None = None,
) -> StripReading | None:
    """Resolve the set a card belongs to from the code box on its collector strip.

    Returns None unless a catalog set code and a denominator belonging to that
    same set are both read off the strip — two independent printed groups
    agreeing, which is what keeps a stray letter run in the foil noise from
    naming a set.

    *candidates* are the ``(set_id, number)`` pairs artwork hashing surfaced, and
    stand in for the denominator on sets whose printed total the catalog does not
    carry: a code plus a numerator that together name a card the hash already
    ranked is the same two-signal agreement by another route.
    """
    if not tesseract_available():
        return None
    index = _code_index(language, game)
    if not index:
        return None

    votes: dict[str, int] = {}
    pairs: list[tuple[str, str]] = []
    try:
        for passes_done, text in enumerate(_read_band(_band(card_image)), start=1):
            for code in _codes_in(text, index):
                votes[code] = votes.get(code, 0) + 1
            pairs.extend(_PAIR_RE.findall(text))
            reading = _resolve(votes, pairs, index, candidates or frozenset())
            if reading is not None:
                return reading
            if not votes and passes_done >= len(_BACKGROUND_KERNEL_FRACTIONS) * len(_POLARITIES):
                # The background-division passes are the ones that read the
                # boxed capitals. No set code out of any of them means this card
                # prints no code box, and the remaining passes cannot change it.
                break
    except (ValueError, RuntimeError, OSError) as e:
        logger.debug("Collector-strip read failed: %s", e)
    return None


def _resolve(
    votes: dict[str, int],
    pairs: list[tuple[str, str]],
    index: dict[str, tuple[str, int | None]],
    candidates: frozenset[tuple[str, str]],
) -> StripReading | None:
    for code in sorted(votes, key=lambda c: votes[c], reverse=True):
        set_id, printed_total = index[code]
        if printed_total is None:
            numbers = [n for n, _ in pairs if (set_id, normalize_card_number(n)) in candidates]
        else:
            numbers = [number for number, total in pairs if _total_corroborates(total, printed_total)]
        if not numbers:
            continue
        # Ties go to the longest read: the band clips leading digits far more
        # often than it invents them, so "176" beats "76" on equal votes.
        best = max(numbers, key=lambda n: (numbers.count(n), len(n)))
        logger.info("Collector strip read %s (%s) number=%s", code, set_id, best)
        return StripReading(set_code=code, set_id=set_id, printed_total=printed_total, number=best)
    return None
