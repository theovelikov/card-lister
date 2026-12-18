"""Telling a stamped promo apart from the unstamped print of the same card.

Some promos are reprinted with a commemorative mark added to the face — the
25th-anniversary Pikachu logo on ``swshp-SWSH167`` Professor Burnet, the Play!
Pokemon staff stamp on the ``mep`` promos. The two prints are separate TCGPlayer
products at different prices, and the catalogue holds both (``<id>`` and
``<id>-stamped``), but the mark covers barely 1.5% of the card: the artwork phash
puts the pair 2-4 bits apart, inside the noise of any real scan. Left to the
hashes, whichever print the index happens to rank first wins, and a stamped card
is listed (and priced) as the plain one.

This is the same problem MTG's The List has, and :mod:`mtg_list_stamp` answers it
with a hand-made template of the one stamp that set uses. That does not carry
over here: every Pokemon stamp is a different mark in a different place. So the
mark is located from the catalogue itself. The pair's two reference images are
the same card differing *only* where the stamp is, so the largest region they
disagree on is the stamp — no asset, no per-stamp tuning — and the scan is then
asked which of the two references its own copy of that region looks like.

Deliberately conservative in three ways, because the cost of a wrong flip is a
mispriced listing:

* it only ever runs when both halves of a ``-stamped`` pair are already
  competing on artwork, so a card with no stamped twin can never reach it;
* the reference diff must be one solid blob, not the scattered pixels two
  differently-sourced scans of the *same* print produce;
* the winning region has to actually look like its reference
  (:data:`_MIN_SCORE`) and beat the other one (:data:`_MIN_MARGIN`), or the
  verdict is "undecided" and the ranking is left exactly as it was.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping, Sequence
from typing import NamedTuple

import numpy as np
from PIL import Image

from app.config import DATA_DIR

logger = logging.getLogger(__name__)

STAMPED_SUFFIX = "-stamped"
STAMPED_VARIANT = "stamped"

_REFERENCE_DIR = DATA_DIR / "card_images"

# Every image is compared on this grid, so all geometry below is in fractions of
# the card face and independent of the source resolution.
_REF_W, _REF_H = 400, 557

# Per-pixel grey difference that counts as "these references disagree here".
_DIFF_THRESHOLD = 45
# Morphological open/close kernel. Opening erases the one-pixel seams two
# differently-sourced renders of the same print leave along every printed edge;
# closing knits the surviving blob back together.
_MORPH_KERNEL = 7
# What "the same picture apart from one mark" has to look like, measured over
# every stamped pair this catalogue holds. Professor Burnet's two references
# disagree over 0.9% of the face and 81% of that disagreement is the stamp; every
# other pair is two differently-sourced renders that disagree all over (1.6% to
# 35% of the face, the biggest blob holding 17-50% of it), where no region can be
# trusted to mean "stamp". Those pairs abstain, which is the honest answer.
_MAX_TOTAL_DIFF_FRACTION = 0.015
_MIN_BLOB_SHARE = 0.6
# Smallest blob (in pixels of the 400x557 grid) taken to be a stamp, and the
# widest/tallest: a stamp is a compact mark, not a band across the card.
_MIN_BLOB_AREA = 400
_MAX_BLOB_WIDTH = 0.35
_MAX_BLOB_HEIGHT = 0.30

# Slack around the stamp region when searching the scan, absorbing the residual
# warp and rotation the card extractor leaves behind.
_SEARCH_PAD = 0.035
# Correlation the winning reference must reach, and the lead it must hold over
# the loser. Measured on this catalogue: the two real stamped Professor Burnet
# scans score 0.94 and 0.86 with leads of +0.48 and +0.35, a reference against
# itself scores 1.00, and 30 scans of unrelated cards peak at 0.42.
_MIN_SCORE = 0.60
_MIN_MARGIN = 0.15

_references: dict[str, np.ndarray | None] = {}
_stamp_boxes: dict[tuple[str, str], tuple[float, float, float, float] | None] = {}
_cache_lock = threading.Lock()


def stamp_pair_ids(card_id: str, variants: Mapping[str, str | None]) -> tuple[str, str] | None:
    """``(base_id, stamped_id)`` when *card_id* is one half of a stamped pair.

    None for the overwhelming majority of cards, which have no stamped print in
    the catalogue at all — that is what keeps this whole check off their path.
    """
    if card_id.endswith(STAMPED_SUFFIX):
        base_id = card_id[: -len(STAMPED_SUFFIX)]
        if variants.get(card_id) == STAMPED_VARIANT and base_id in variants:
            return base_id, card_id
        return None
    stamped_id = f"{card_id}{STAMPED_SUFFIX}"
    if variants.get(stamped_id) == STAMPED_VARIANT:
        return card_id, stamped_id
    return None


def _to_grid(image: Image.Image) -> np.ndarray:
    return np.asarray(image.convert("L").resize((_REF_W, _REF_H), Image.LANCZOS))


def _reference(card_id: str) -> np.ndarray | None:
    """The card's catalogue image on the comparison grid, loaded once.

    Reads only the local mirror under ``DATA_DIR/card_images`` that the build and
    repair pipelines populate: identification must not wait on a CDN, and a card
    whose image was never mirrored simply opts out of the check.
    """
    with _cache_lock:
        if card_id in _references:
            return _references[card_id]
    grid: np.ndarray | None = None
    path = _REFERENCE_DIR / f"{card_id.replace('/', '_')}.png"
    if path.is_file():
        try:
            with Image.open(path) as img:
                grid = _to_grid(img)
        except (OSError, ValueError) as e:
            logger.warning("Stamp reference unreadable for %s: %s", card_id, e)
    with _cache_lock:
        _references[card_id] = grid
    return grid


def _largest_diff_box(base: np.ndarray, stamped: np.ndarray) -> tuple[float, float, float, float] | None:
    """The one region the two references disagree on, as face fractions.

    None unless the disagreement really is a single mark on an otherwise
    identical picture — two renders of the same print from different sources
    disagree along every printed edge and over whole bands of the face, and no
    region of such a pair means "stamp".
    """
    import cv2

    mask = (np.abs(base.astype(np.int16) - stamped.astype(np.int16)) > _DIFF_THRESHOLD).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_MORPH_KERNEL, _MORPH_KERNEL))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    total = int(mask.sum())
    if total == 0 or total > _MAX_TOTAL_DIFF_FRACTION * _REF_W * _REF_H:
        return None
    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(mask, 8)
    if count < 2:
        return None
    largest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, w, h, area = (int(v) for v in stats[largest])
    if area < _MIN_BLOB_AREA or area < _MIN_BLOB_SHARE * total:
        return None
    if w > _MAX_BLOB_WIDTH * _REF_W or h > _MAX_BLOB_HEIGHT * _REF_H:
        return None
    return x / _REF_W, y / _REF_H, (x + w) / _REF_W, (y + h) / _REF_H


def _stamp_box(base_id: str, stamped_id: str) -> tuple[float, float, float, float] | None:
    """:func:`_largest_diff_box` for a pair, computed once per process."""
    key = (base_id, stamped_id)
    with _cache_lock:
        if key in _stamp_boxes:
            return _stamp_boxes[key]
    base = _reference(base_id)
    stamped = _reference(stamped_id)
    box = None if base is None or stamped is None else _largest_diff_box(base, stamped)
    if box is None:
        logger.debug("No stamp region found between %s and %s", base_id, stamped_id)
    with _cache_lock:
        _stamp_boxes[key] = box
    return box


def _region_score(scan: np.ndarray, reference: np.ndarray, box: tuple[float, float, float, float]) -> float:
    """How well the scan's stamp region correlates with this reference's."""
    import cv2

    x0, y0, x1, y1 = box
    patch = reference[int(y0 * _REF_H) : int(y1 * _REF_H), int(x0 * _REF_W) : int(x1 * _REF_W)]
    window = scan[
        int(max(0.0, y0 - _SEARCH_PAD) * _REF_H) : int(min(1.0, y1 + _SEARCH_PAD) * _REF_H),
        int(max(0.0, x0 - _SEARCH_PAD) * _REF_W) : int(min(1.0, x1 + _SEARCH_PAD) * _REF_W),
    ]
    if patch.size == 0 or window.shape[0] < patch.shape[0] or window.shape[1] < patch.shape[1]:
        return 0.0
    return float(cv2.matchTemplate(window, patch, cv2.TM_CCOEFF_NORMED).max())


def which_print(base_id: str, stamped_id: str, *images: Image.Image | None) -> bool | None:
    """True when the scan shows the stamped print, False the plain one, None undecided.

    More than one view of the card is worth trying — the extractor squares the
    card up for comparison but can shave an edge, and the raw frame still has it.
    The first view that decides, decides.
    """
    box = _stamp_box(base_id, stamped_id)
    if box is None:
        return None
    base = _reference(base_id)
    stamped = _reference(stamped_id)
    if base is None or stamped is None:
        return None

    for image in images:
        if image is None:
            continue
        try:
            scan = _to_grid(image)
            base_score = _region_score(scan, base, box)
            stamped_score = _region_score(scan, stamped, box)
        except (ImportError, OSError, ValueError, RuntimeError) as e:
            logger.warning("Stamp-region comparison failed for %s: %s", stamped_id, e)
            return None
        winner_is_stamped = stamped_score > base_score
        best, other = (stamped_score, base_score) if winner_is_stamped else (base_score, stamped_score)
        if best >= _MIN_SCORE and best - other >= _MIN_MARGIN:
            logger.info(
                "Stamp region on %s/%s: base=%.3f stamped=%.3f -> %s",
                base_id,
                stamped_id,
                base_score,
                stamped_score,
                "stamped" if winner_is_stamped else "plain",
            )
            return winner_is_stamped
    return None


class StampVerdict(NamedTuple):
    """Which print of a stamped pair the scan showed, and which it ruled out."""

    winner_id: str
    loser_id: str


def rerank_by_stamp(
    scored: Sequence,
    variants: Mapping[str, str | None],
    images: Sequence[Image.Image | None],
    pool: int = 8,
    max_gap: int = 6,
) -> tuple[list, StampVerdict | None]:
    """Promote the half of a stamped pair the scan's own pixels name.

    Returns the (possibly reordered) candidates and the verdict, or None when no
    pair was in contention or the evidence was unclear — in which case the order
    is returned untouched. The losing print stays in the list: the ranking is
    settled, but it is still the one alternative a reviewer might need to pick.

    Both halves have to already be competing on artwork: they are the same
    picture, so the index surfaces them together or not at all, and requiring it
    means this can never invent a candidate the image did not support.
    """
    ranked = list(scored)
    if not ranked:
        return ranked, None
    limit = ranked[0].main_distance + max_gap
    head = ranked[:pool]
    present = {s.card_id for s in head}

    for candidate in head:
        if candidate.main_distance > limit:
            continue
        pair = stamp_pair_ids(candidate.card_id, variants)
        if pair is None:
            continue
        base_id, stamped_id = pair
        if base_id not in present or stamped_id not in present:
            continue
        decision = which_print(base_id, stamped_id, *images)
        if decision is None:
            return ranked, None
        verdict = StampVerdict(*((stamped_id, base_id) if decision else (base_id, stamped_id)))
        if ranked[0].card_id == verdict.winner_id:
            return ranked, verdict
        winner = next(s for s in ranked if s.card_id == verdict.winner_id)
        return [winner, *(s for s in ranked if s.card_id != verdict.winner_id)], verdict
    return ranked, None


def reset_caches() -> None:
    """Drop the memoised references and stamp regions (tests, catalogue rebuilds)."""
    with _cache_lock:
        _references.clear()
        _stamp_boxes.clear()
