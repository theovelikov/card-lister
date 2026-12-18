"""Detection of a card back fed into identification as if it were a front.

A back carries no printed name, no collector line, no set symbol — nothing OCR
can read — so it falls straight through to phash, and phash always returns
*something*. What it returns is whatever reference image happens to look like a
card back, and the catalog contains two: ``mtg-mb2-548-en-b`` and
``mtg-mb2-582-en-b``, Mystery Booster 2 playtest transform cards whose Scryfall
``/back/`` face is the plain Deckmaster back. A scanned back sits at Hamming
distance 0 from both. One lost scanner frame desynced a 211-card session and
identified 67 cards off their backs, 65 of them as the same Treefolk.

Detection is a perceptual hash against a handful of committed templates, taking
the best match over four rotations and two views of the card. Three details are
load bearing, and all three were found by measuring rather than by reasoning:

*Rotations.* Cards go through the feeder in whatever orientation they were
boxed. Backs fed upside-down or sideways read at distance 24-34 against an
upright-only template — indistinguishable from a front. Rotating the templates
costs nothing, since they are hashed once at import.

*Several templates.* phash is not crop-invariant, and the capture paths frame a
card differently. Clustering the corpus found five distinct appearances: the
Magic back at two framings, the English Pokemon back from a flatbed and from a
phone camera, and the Japanese Pokemon back. One template alone misses two
thirds of all backs.

*Both views, raw and deskewed.* The scan as it arrives is the better view and
does most of the work — over the corpus it puts backs at 10 and below, fronts at
14 and above. What it cannot do is recognise a back photographed with a phone,
where framing varies enough to push a real back out to 18. Squaring the card up
first fixes those, at the price of dragging fronts down too: warping crops away
the printed border that made a front distinctive, and one front lands at 12.
Taking the nearer of the two views buys the phone captures back for two points
of margin, and costs ~25 ms per scan for the deskew.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import imagehash
from PIL import Image

from .hashing import _hamming, _hash_to_int

logger = logging.getLogger(__name__)

_TEMPLATE_DIR = Path(__file__).parent / "assets" / "card_backs"

# Distance at or below which a scan is taken to be a card back. Measured over
# 1,100 scans from real sessions (700 fronts whose stored match was OCR-read, so
# the label is trustworthy, and 400 backs; both games, all three capture paths):
# backs reach 10, fronts come down to 12. At 10 that is no false positives and
# no misses; 12 flags a real Nantuko Shaman.
#
# The margin is only two, so the asymmetry matters: a missed back costs one card
# the user can flip by hand, while a flagged front costs a correct
# identification and hides a real card behind a warning. When this needs
# re-deriving, err downward.
MAX_BACK_DISTANCE = 10

# Rotations each template is hashed at, so a card fed in any orientation still
# matches the one template. Only templates are rotated; see _view_hashes.
_ROTATIONS = (0, 90, 180, 270)

# Returned when the templates could not be loaded, and by convention larger than
# any real Hamming distance over a 64-bit hash.
_NO_MATCH = 999

# ``top_match.method`` on the response a detected back produces. The frontend
# keys its "Card Back" flag off this exact string.
CARD_BACK_METHOD = "card_back"

_template_hashes: tuple[int, ...] | None = None
_template_lock = threading.Lock()
_templates_failed = False


def _view_hashes(image: Image.Image, *, rotations: tuple[int, ...]) -> list[int]:
    """The image hashed as it is and squared up, at each given rotation.

    Only the templates are rotated. Every orientation is already represented on
    that side, so rotating the query as well would just repeat the same
    comparisons at four times the cost.
    """
    from app.services.preprocessing import extract_card_from_scan

    # extract_card_from_scan returns its input unchanged when it cannot find a
    # card, so a scan that is already squared up simply yields the view twice.
    views = (image, extract_card_from_scan(image))
    return [
        _hash_to_int(imagehash.phash(view.rotate(angle, expand=True), hash_size=8))
        for view in views
        for angle in rotations
    ]


def _load_template_hashes() -> tuple[int, ...]:
    """Every template hashed at every rotation, computed once.

    Empty when the assets cannot be read, which makes the detector fail open:
    a guard that cannot see must never flag a card.
    """
    global _template_hashes, _templates_failed
    if _template_hashes is None and not _templates_failed:
        with _template_lock:
            if _template_hashes is None and not _templates_failed:
                try:
                    hashes: list[int] = []
                    for path in sorted(_TEMPLATE_DIR.glob("*.png")):
                        with Image.open(path) as template:
                            hashes.extend(_view_hashes(template.convert("RGB"), rotations=_ROTATIONS))
                    if not hashes:
                        raise ValueError(f"no templates in {_TEMPLATE_DIR}")
                    _template_hashes = tuple(hashes)
                except (OSError, ValueError) as e:
                    logger.warning("Card-back templates unavailable: %s", e)
                    _templates_failed = True
    return _template_hashes or ()


def back_distance(image: Image.Image) -> int:
    """Hamming distance from this scan to the nearest card back.

    ``_NO_MATCH`` when the scan cannot be hashed or no template loaded.
    """
    templates = _load_template_hashes()
    if not templates:
        return _NO_MATCH
    try:
        queries = _view_hashes(image.convert("RGB"), rotations=(0,))
    except (OSError, ValueError) as e:
        logger.warning("Card-back hashing failed: %s", e)
        return _NO_MATCH
    return min(_hamming(query, template) for query in queries for template in templates)


def is_card_back(image: Image.Image) -> bool:
    """Whether this scan shows the back of a card rather than its face."""
    return back_distance(image) <= MAX_BACK_DISTANCE


def is_card_back_file(path: Path) -> bool:
    """``is_card_back`` for a file on disk, for callers that only hold paths.

    Used while pairing a scanner run, where the same file can be examined again
    in a later batch, so results are memoised on the file's identity. ``draft``
    lets JPEG decode at reduced scale — phash downsamples to 32x32 regardless.
    """
    try:
        stat = path.stat()
    except OSError:
        return False
    return _is_card_back_cached(str(path), stat.st_mtime_ns, stat.st_size)


def _is_card_back_cached(path: str, mtime_ns: int, size: int) -> bool:
    key = (path, mtime_ns, size)
    cached = _file_cache.get(key)
    if cached is None:
        try:
            with Image.open(path) as scan:
                scan.draft("RGB", (256, 256))
                cached = is_card_back(scan.convert("RGB"))
        except (OSError, ValueError) as e:
            logger.warning("Card-back detection failed for %s: %s", path, e)
            cached = False
        if len(_file_cache) >= _FILE_CACHE_MAX:
            _file_cache.clear()
        _file_cache[key] = cached
    return cached


# Bounded because a long-lived watcher would otherwise accumulate an entry per
# scan it has ever seen; the only reuse that matters is a file held over from
# one batch to the next, so a full clear on overflow is enough.
_FILE_CACHE_MAX = 4096
_file_cache: dict[tuple[str, int, int], bool] = {}
