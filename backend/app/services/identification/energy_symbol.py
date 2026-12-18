"""Symbol-shape energy card type discrimination.

Basic energy cards are structurally identical in grayscale perceptual hashing and
their dominant artwork color is unreliable on holo/galaxy-foil printings (e.g. the
Crown Zenith metal symbol sits on a warm-gold frosted circle and reads as
"lightning" to the hue detector).  The one feature that *is* stable across foils
and lighting is the central type **symbol** itself.

This module crops just the central symbol, perceptual-hashes it, and compares it
against cached reference images of the energy candidates to determine the true
energy type — independent of background color.
"""

from __future__ import annotations

import logging

import imagehash
from PIL import Image

from app.db.database import DB_DIR

from .energy_color import _card_energy_type
from .hashing import StrategyResult

logger = logging.getLogger(__name__)

_IMAGES_DIR = DB_DIR / "card_images"

# Central symbol crop (fractions of the deskewed card) and hash size, both
# validated empirically against galaxy-foil energies: the metal symbol matches
# its reference at distance ~52 while the next-nearest type is ~106.
_SYMBOL_BOX = (0.30, 0.32, 0.70, 0.72)
_SYMBOL_HASH_SIZE = 16

# Each energy candidate is scored as `phash_distance + _SYMBOL_WEIGHT * symbol_distance`.
# phash dominates (it reliably picks the printing — e.g. MEE grass beats SVE grass by
# phash 10 vs 20 while their symbols are a near-tie), and the symbol term breaks phash
# ties and rejects wrong-type / wrong-era cards whose symbol is far off (an SVE energy
# read as an old Diamond & Pearl one: same phash 18, symbol 36 vs 134). The weight is
# small enough that a clear phash winner is never overturned by symbol noise.
_SYMBOL_WEIGHT = 0.25
# A promoted candidate must itself be a credible symbol match (guards non-energy
# scans that happen to have energy candidates nearby).
_MAX_SYMBOL_DIST = 90

# Memoized reference symbol phashes, keyed by card id.  None caches a known-missing
# reference image so we don't stat the filesystem repeatedly.
_ref_cache: dict[str, imagehash.ImageHash | None] = {}


def _symbol_phash(image: Image.Image) -> imagehash.ImageHash:
    """Perceptual hash of the card's central type symbol (grayscale)."""
    w, h = image.size
    crop = image.crop(
        (
            int(w * _SYMBOL_BOX[0]),
            int(h * _SYMBOL_BOX[1]),
            int(w * _SYMBOL_BOX[2]),
            int(h * _SYMBOL_BOX[3]),
        )
    ).convert("L")
    return imagehash.phash(crop, hash_size=_SYMBOL_HASH_SIZE)


def _ref_symbol_phash(card_id: str) -> imagehash.ImageHash | None:
    """Symbol phash of a cached reference image, or None if it isn't cached."""
    if card_id in _ref_cache:
        return _ref_cache[card_id]

    path = _IMAGES_DIR / f"{card_id.replace('/', '_')}.png"
    result: imagehash.ImageHash | None = None
    if path.exists():
        try:
            with Image.open(path) as img:
                result = _symbol_phash(img.convert("RGB"))
        except (OSError, ValueError):
            result = None
    _ref_cache[card_id] = result
    return result


def rerank_energy_by_symbol(
    card_image: Image.Image,
    scored: list[StrategyResult],
    card_names: dict[str, str] | None = None,
) -> list[StrategyResult] | None:
    """Rerank energy candidates using the central symbol shape.

    Determines the true energy type by matching the scanned card's symbol against
    cached reference images of the energy candidates, then promotes the best
    symbol-matching candidate to the top.  Returns the reranked list, or None when
    symbol matching is unavailable or inconclusive (caller should then fall back to
    color reranking).
    """
    if not scored:
        return None

    check = scored[: min(len(scored), 15)]

    if card_names is not None:
        name_by_id = {s.card_id: card_names.get(s.card_id, "") for s in check}
    else:
        from app.db.database import get_connection

        placeholders = ",".join("?" for _ in check)
        conn = get_connection()
        try:
            rows = conn.execute(
                f"SELECT id, name, name_en FROM cards WHERE id IN ({placeholders})",
                [s.card_id for s in check],
            ).fetchall()
        finally:
            conn.close()
        name_by_id = {r["id"]: (r["name_en"] or r["name"] or "") for r in rows}

    # Energy candidates that have both a recognizable type and a cached reference image.
    typed_refs: list[tuple[StrategyResult, str, imagehash.ImageHash]] = []
    for s in check:
        etype = _card_energy_type(name_by_id.get(s.card_id, ""))
        if not etype:
            continue
        ref = _ref_symbol_phash(s.card_id)
        if ref is not None:
            typed_refs.append((s, etype, ref))

    if len(typed_refs) < 2:
        return None

    query_sym = _symbol_phash(card_image)
    # Score each energy candidate by phash distance nudged toward the closer symbol
    # shape; pick the global minimum.
    scored_energy = [
        (sr, sym, sr.combined_distance + _SYMBOL_WEIGHT * sym)
        for sr, _etype, ref in typed_refs
        for sym in (query_sym - ref,)
    ]
    best_sr, best_sym, _best_score = min(scored_energy, key=lambda x: x[2])

    # Require a credible symbol match, and do nothing if the top is already the winner.
    if best_sym > _MAX_SYMBOL_DIST or best_sr.card_id == scored[0].card_id:
        return None

    logger.info(
        "Energy symbol rerank: %s -> %s (symdist=%d)",
        scored[0].card_id,
        best_sr.card_id,
        best_sym,
    )

    idx = next(i for i, s in enumerate(scored) if s.card_id == best_sr.card_id)
    reranked = list(scored)
    reranked[0], reranked[idx] = reranked[idx], reranked[0]
    return reranked
