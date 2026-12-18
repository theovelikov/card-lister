"""
Card identification engine using perceptual hashing with BK-tree indexing.

Multi-stage pipeline:
1. Extract card from scan
2. Crop artwork region
3. Compute pHash
4. Find nearest match via BK-tree
5. OCR fallback for disambiguation
"""

from __future__ import annotations

import atexit
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from PIL import Image

from app.config import settings
from app.db.database import get_connection
from app.models.card import Card, IdentificationResponse, IdentificationResult, SetVerification
from app.services.languages import catalog_language
from app.services.ocr import extract_card_text, extract_set_number_only
from app.services.preprocessing import (
    FULLART_CROP,
    POKEMON_CARD_ASPECT,
    STANDARD_CROP,
    detect_card_border_insets,
    extract_card_from_scan,
)
from app.services.store_exclusive import is_store_exclusive_url

from .bktree import BKTree, _hamming
from .card_back import CARD_BACK_METHOD, MAX_BACK_DISTANCE, back_distance
from .collector_strip import StripReading, read_collector_strip
from .hash_index import HashIndex
from .hashing import (
    MAX_SEARCH_DISTANCE,
    StrategyResult,
    compute_confidence,
    compute_query_hashes,
    distance_to_confidence,
    hex_to_int,
)
from .ocr_number_matching import (
    SET_RERANK_MAX_DISTANCE_GAP,
    SET_RERANK_MAX_PROMOTED_DISTANCE,
    normalize_card_number,
)
from .ocr_reranking import (
    ocr_only_identification,
    set_number_lookup,
)
from .pipeline import (
    apply_energy_reranking,
    apply_ocr_reranking,
    apply_set_verification,
    apply_supertype_guard,
    infer_supertype,
    merge_strategy_results,
)
from .stamp_variants import rerank_by_stamp

logger = logging.getLogger(__name__)

_strategy_pool = ThreadPoolExecutor(max_workers=2)
_ocr_pool = ThreadPoolExecutor(max_workers=1)
atexit.register(_strategy_pool.shutdown, wait=False, cancel_futures=True)
atexit.register(_ocr_pool.shutdown, wait=False, cancel_futures=True)


_TCG_CLASSIC_SUFFIX_RE = re.compile(r"\s+\((?:CLB|CLC|CLV)\)$", re.IGNORECASE)


def _catalog_base_name(name: str) -> str:
    return _TCG_CLASSIC_SUFFIX_RE.sub("", name).strip().casefold()


def blind_number_override_blocked(
    ocr_fallback: IdentificationResponse | None,
    candidate_ids: list[str],
    set_verifications: dict[str, SetVerification],
) -> bool:
    """A match found from set-number digits alone must not override a
    set-verified phash candidate — misread OCR digits (e.g. "104" for "004",
    "0097" for "009") would replace a corroborated match with a guess.

    Checks every scored candidate, not just the top: on foil/reverse-holo
    scans the phash top is often garbage while the true card sits verified
    a few ranks down.

    A number-only match that lands on one of the visual candidates is not
    blind — the digits corroborate a card phash already surfaced — so it is
    allowed through.
    """
    if ocr_fallback is None or ocr_fallback.top_match.method != "ocr_only_number":
        return False
    if ocr_fallback.top_match.card.id in candidate_ids:
        return False
    for cid in candidate_ids:
        sv = set_verifications.get(cid)
        if sv is not None and sv.verified:
            return True
    return False


def number_only_rescue_allowed(candidate_distance: float, top_distance: float) -> bool:
    """Bound the weaker, number-only set rescue by visual proximity.

    A promo without a printed total verifies on the collector number alone, so
    one stray digit run — the copyright year, a damage counter — can
    "corroborate" any card whose number shares those digits. Requiring the
    rescued candidate to stay within the normal set-rerank gap of the current
    winner keeps single-field evidence from promoting a visually distant card
    (Chilling Reign Malamar at distance 12 lost to a promo at 18 verified
    against the "©2021" line).
    """
    return (
        candidate_distance <= SET_RERANK_MAX_PROMOTED_DISTANCE
        and candidate_distance - top_distance <= SET_RERANK_MAX_DISTANCE_GAP
    )


def _name_key(name: str) -> str:
    """Comparison key for card names: case/punctuation/space insensitive."""
    return re.sub(r"[^a-z0-9]", "", (name or "").casefold())


def is_evolution_banner_name(name: str | None, evolves_from: str | None) -> bool:
    """True when *name* is the pre-evolution printed on a card's banner.

    Evolution cards print "Evolves from X" directly beneath their own name, and
    the name crop catches both lines. When the title itself is unreadable (holo
    glare) OCR comes back with X alone — a real card name, so every name-driven
    stage happily swaps the correct match for its pre-evolution (Galarian
    Sirfetch'd -> Farfetch'd, Golurk -> Golett). The banner belongs to the very
    card phash picked, so that agreement is evidence *for* the visual match, not
    against it.

    Regional forms are compared on the base name ("Galarian Farfetch'd" is
    still the banner for an OCR read of "Farfetch'd").
    """
    if not name or not evolves_from:
        return False
    name_key = _name_key(name)
    banner_key = _name_key(evolves_from)
    if len(name_key) < 4 or not banner_key:
        return False
    return banner_key == name_key or banner_key.endswith(name_key)


def evolution_banner_override_blocked(
    ocr_fallback: IdentificationResponse | None,
    top_card_id: str,
    evolves_from: str | None,
) -> bool:
    """Block an OCR-only match that is the visual top's pre-evolution."""
    if ocr_fallback is None or ocr_fallback.top_match.method != "ocr_only":
        return False
    if ocr_fallback.top_match.card.id == top_card_id:
        return False
    return is_evolution_banner_name(ocr_fallback.top_match.card.name, evolves_from)


# Reprint catalogues (cosmos-holo / cracked-ice blister exclusives, misc promos)
# are excluded from the phash index because they are near-pixel-twins of their
# base cards and would otherwise displace the canonical match.  When a base card
# is identified we look up its same-number twin and surface it as a selectable
# alternative so the (often more valuable) blister variant is one click away.
# "dke" (Deck Exclusives) is deliberately absent: those non-holo theme-deck
# printings exist in the DB for manual card search only, not as auto-surfaced
# match alternatives.
_REPRINT_TWIN_SET_IDS = ("ble", "mcap", "ppsc")

# Above this visual confidence the artwork hash is speaking clearly enough that
# a collector-strip read has nothing to add, and the strip's OCR cost is not
# worth paying. Below it, on a match nothing has verified, the printed set code
# is better evidence than the hash.
STRIP_RESCUE_MAX_CONFIDENCE = 60.0

# Confidence granted to a match the collector strip resolved. Deliberately the
# same as set_number_lookup's: both answers come from the printed collector
# line rather than from the artwork, and both still want a human to look.
STRIP_RESCUE_CONFIDENCE = 65.0


def _twin_number_key(number: str | None) -> str:
    """Normalize a printed number to its base form for twin matching.

    "085/197" -> "85", "60" -> "60", "TG01/TG30" -> "tg01".
    """
    if not number:
        return ""
    head = number.split("/")[0].strip()
    return str(int(head)) if head.isdigit() else normalize_card_number(head)


def find_reprint_twins(
    top_card: Card | None,
    query_phash: int | None,
    existing_ids: set[str],
    language: str,
    limit: int = 4,
) -> list[IdentificationResult]:
    """Find excluded-set reprints sharing the top card's name + printed number.

    Returns IdentificationResults ranked by phash distance to the scan, so an
    actual cosmos-holo scan ranks its blister twin highest.  Returns [] for the
    common case where the matched card has no blister/misc reprint.
    """
    if top_card is None or not top_card.name or top_card.set_id in _REPRINT_TWIN_SET_IDS:
        return []
    target = _twin_number_key(top_card.number)
    if not target:
        return []

    placeholders = ",".join("?" for _ in _REPRINT_TWIN_SET_IDS)
    conn = get_connection()
    try:
        rows = conn.execute(
            f"SELECT * FROM cards WHERE set_id IN ({placeholders}) AND language = ? "
            "AND strip_accents(lower(name)) = strip_accents(lower(?))",
            (*_REPRINT_TWIN_SET_IDS, language, top_card.name),
        ).fetchall()
    except Exception as e:
        logger.debug("Reprint twin lookup failed: %s", e)
        return []
    finally:
        conn.close()

    scored: list[tuple[bool, int, str, IdentificationResult]] = []
    for row in rows:
        d = dict(row)
        if d["id"] in existing_ids or _twin_number_key(d.get("number")) != target:
            continue
        phash_hex = d.get("phash")
        dist = 999
        if query_phash is not None and phash_hex:
            try:
                dist = _hamming(hex_to_int(phash_hex), query_phash)
            except (ValueError, TypeError):
                dist = 999
        result = IdentificationResult(
            card=Card.from_row(d),
            confidence=distance_to_confidence(float(dist)),
            phash_distance=dist,
            method="reprint_twin",
        )
        # Release date (YYYY/MM/DD strings sort lexically; undated last) is the
        # final tiebreak so pixel-identical twins (equal phash distance) surface
        # in a deterministic, sensible order — earliest print first — instead of
        # whatever order the DB happened to return.
        release = d.get("set_release_date") or "9999"
        scored.append((is_store_exclusive_url(d.get("tcgplayer_url")), dist, release, result))
    # Rank normal reprints ahead of retail store-exclusives (gamestop/eb-games/…)
    # so a plain cosmos-holo scan surfaces the normal promo first, then by phash
    # distance, then by earliest release. Store exclusives stay selectable, lower.
    scored.sort(key=lambda t: (t[0], t[1], t[2]))
    return [t[3] for t in scored[:limit]]


class CardIdentifier:
    """Main card identification engine.

    Delegates hash indexing and card lookups to HashIndex.
    Owns the multi-strategy identification pipeline and OCR fallback.
    """

    _instance: CardIdentifier | None = None
    _index: HashIndex
    _rebuild_lock = threading.Lock()

    MAX_SEARCH_DISTANCE = MAX_SEARCH_DISTANCE

    # Hue-tree escalation: heavy holo foil wrecks RGB phash (the true card can
    # sit past MAX_SEARCH_DISTANCE and never become a candidate) but largely
    # preserves hue structure. When every crop strategy is still non-credible,
    # the dedicated hue BK-tree is searched and a decisive hit merges like any
    # other strategy.
    HUE_ESCALATION_THRESHOLD = 16.0
    # Hue distance is a single 64-bit hash with no RGB/dhash corroboration, so
    # a hit only counts when it is both close and clearly separated from the
    # rest of the field — otherwise hue noise would outrank legitimate RGB
    # matches in the merge.
    HUE_MAX_CREDIBLE_DISTANCE = 12.0
    HUE_DECISIVE_GAP = 4.0
    HUE_MAX_TIES = 3
    HUE_RESULT_LIMIT = 10

    @property
    def HIGH_CONFIDENCE_THRESHOLD(self) -> int:
        return settings.identification_high_confidence_threshold

    @property
    def OCR_FALLBACK_THRESHOLD(self) -> float:
        return settings.identification_ocr_fallback_threshold

    @property
    def NEEDS_REVIEW_THRESHOLD(self) -> float:
        return settings.identification_needs_review_threshold

    @property
    def OCR_CONFIDENCE_BOOST(self) -> float:
        return settings.identification_ocr_confidence_boost

    @property
    def BORDER_INSET_THRESHOLD(self) -> float:
        return settings.identification_border_inset_threshold

    @property
    def CROSS_STRATEGY_WEIGHT(self) -> float:
        return settings.identification_cross_strategy_weight

    @classmethod
    def get_instance(cls) -> CardIdentifier:
        if cls._instance is None:
            with cls._rebuild_lock:
                if cls._instance is None:
                    inst = CardIdentifier()
                    inst._index = HashIndex()
                    excluded = frozenset(settings.excluded_set_ids) if settings.excluded_set_ids else None
                    inst._index.load_from_db(excluded_set_ids=excluded)
                    # Publish only once fully built so other threads never observe
                    # a half-initialized instance/index.
                    cls._instance = inst
        return cls._instance

    @classmethod
    def reset(cls):
        with cls._rebuild_lock:
            cls._instance = None

    @classmethod
    def rebuild(cls) -> CardIdentifier:
        """Rebuild the hash index with current settings and swap it in atomically.

        The new index is fully populated on a private ``HashIndex`` object and only
        assigned to the live instance once complete, so in-flight ``identify()``
        calls always see a complete index (old or new) — never a partially-built
        one.  Replaces the old reset()+get_instance() rebuild which cleared the
        live index in place and could make concurrent identify() calls throw.
        """
        with cls._rebuild_lock:
            excluded = frozenset(settings.excluded_set_ids) if settings.excluded_set_ids else None
            new_index = HashIndex()
            new_index.load_from_db(excluded_set_ids=excluded)
            inst = cls._instance
            if inst is None:
                inst = CardIdentifier()
                cls._instance = inst
            inst._index = new_index
        return cls._instance

    # Convenience accessors — delegate to HashIndex for backward compat
    # with code that reads _card_hashes / _card_set_ids directly.
    @property
    def _card_hashes(self) -> dict[str, dict]:
        return self._index.card_hashes

    @property
    def _card_set_ids(self) -> dict[str, str]:
        return self._index.card_set_ids

    @property
    def _card_variants(self) -> dict[str, str | None]:
        return self._index.card_variants

    @property
    def _card_supertypes(self) -> dict[str, str | None]:
        return self._index.card_supertypes

    @property
    def _bk_trees(self) -> dict[str, BKTree]:
        return self._index.bk_trees

    @staticmethod
    def _crop_artwork_standard(image: Image.Image) -> Image.Image:
        """Crop artwork using the same fixed percentages as the build script."""
        w, h = image.size
        l, t, r, b = STANDARD_CROP
        return image.crop((int(w * l), int(h * t), int(w * r), int(h * b)))

    @staticmethod
    def _crop_artwork_fullart(image: Image.Image) -> Image.Image:
        """Crop artwork using full-art percentages."""
        w, h = image.size
        l, t, r, b = FULLART_CROP
        return image.crop((int(w * l), int(h * t), int(w * r), int(h * b)))

    @staticmethod
    def _make_adaptive_crop(insets: tuple[float, float, float, float]):
        """Return a standard crop function adjusted by detected border insets."""
        top_in, right_in, bottom_in, left_in = insets
        sl, st, sr, sb = STANDARD_CROP

        def _crop(image: Image.Image) -> Image.Image:
            w, h = image.size
            left = int(w * (sl + left_in))
            right = int(w * (sr - right_in))
            top = int(h * (st + top_in))
            bottom = int(h * (sb - bottom_in * 0.5))
            return image.crop((left, top, right, bottom))

        return _crop

    @staticmethod
    def _image_looks_like_card(image: Image.Image) -> bool:
        """Check whether the image aspect ratio is close to a Pokemon card's."""
        w, h = image.size
        if w == 0 or h == 0:
            return False
        aspect = min(w, h) / max(w, h)
        return abs(aspect - POKEMON_CARD_ASPECT) < 0.08

    def _search_with_image(
        self,
        image: Image.Image,
        set_ids: set[str] | None = None,
        language: str = "en",
        game: str = "pokemon",
    ) -> list[StrategyResult]:
        """Search both BK-trees using artwork hashes from an image. Returns scored results."""
        query_hashes = compute_query_hashes(image)
        return self._index.search(query_hashes, set_ids=set_ids, language=language, game=game)

    @staticmethod
    def _extract_hue_channel(image: Image.Image) -> Image.Image:
        """Convert image to HSV and return the Hue channel as an RGB image.

        Holographic foil patterns primarily affect brightness/saturation while
        preserving the underlying hue structure of the artwork.
        """
        hsv = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2HSV)
        return Image.fromarray(hsv[:, :, 0]).convert("RGB")

    def _try_strategy(
        self,
        base_image: Image.Image,
        crop_fn,
        set_ids: set[str] | None = None,
        language: str = "en",
        game: str = "pokemon",
    ) -> tuple[list[StrategyResult], float]:
        """Run a single identification strategy. Returns (scored_results, best_distance)."""
        artwork = crop_fn(base_image)
        results = self._search_with_image(artwork, set_ids=set_ids, language=language, game=game)
        best_dist = results[0].combined_distance if results else float("inf")
        return results, best_dist

    def _try_hue_tree_strategy(
        self,
        base_image: Image.Image,
        crop_fn,
        set_ids: set[str] | None = None,
        language: str = "en",
    ) -> tuple[list[StrategyResult], float]:
        """Search the dedicated hue BK-tree for holo-robust matching."""
        artwork = crop_fn(base_image)
        query_hashes = compute_query_hashes(artwork)
        results = self._index.search_hue(query_hashes, set_ids=set_ids, language=language)
        best_dist = results[0].combined_distance if results else float("inf")
        return results, best_dist

    @classmethod
    def _hue_results_decisive(cls, results: list[StrategyResult]) -> bool:
        """True when a hue-tree hit is trustworthy enough to merge as a strategy.

        Identical-artwork reprints may tie at the top distance; a small tie
        group is fine (set verification arbitrates between them), a large one
        is foil noise.
        """
        if not results:
            return False
        top_dist = results[0].combined_distance
        if top_dist > cls.HUE_MAX_CREDIBLE_DISTANCE:
            return False
        ties = 1
        runner_up_dist = None
        for r in results[1:]:
            if r.combined_distance == top_dist:
                ties += 1
            else:
                runner_up_dist = r.combined_distance
                break
        if ties > cls.HUE_MAX_TIES:
            return False
        return runner_up_dist is None or runner_up_dist - top_dist >= cls.HUE_DECISIVE_GAP

    def identify(
        self,
        image: Image.Image,
        use_ocr_fallback: bool = True,
        max_results: int = 5,
        set_ids: list[str] | None = None,
        language: str = "en",
        verify_set: bool = True,
        game: str = "pokemon",
    ) -> IdentificationResponse:
        """
        Identify a Pokemon card from a scanned image.

        Runs cheap strategies in parallel, then escalates to expensive ones:

        1+2. Direct standard & full-art crops in parallel (cheap)
        3+4. Extracted standard & full-art crops in parallel (expensive OpenCV)

        Early-exits after 1+2 if a high-confidence match is found.

        When *set_ids* is provided, BK-tree results are post-filtered to only
        include cards belonging to those sets.

        The *language* parameter selects which BK-tree index to search.

        The *game* parameter selects the game partition: 'pokemon' (default)
        runs the Pokemon phash-first pipeline below; 'mtg' delegates to the
        OCR-first Magic: The Gathering path (see mtg_identify).
        """
        # Image.open() is lazy, but identification immediately shares this
        # object across strategy/OCR worker threads. Concurrent first reads can
        # race inside PIL's decoder (especially PNG), producing broken-stream
        # errors or incomplete crops. Decode once before any worker receives it.
        image.load()

        # A back has no name, no collector line and no set symbol, so nothing
        # downstream can refuse it: OCR finds nothing, phash still returns its
        # nearest neighbour, and the catalog holds reference images that *are*
        # card backs (see card_back). Reject it here, above the game split and
        # above the distance<=4 fast path further down, so every caller and
        # both games get the same answer.
        if (back_dist := back_distance(image)) <= MAX_BACK_DISTANCE:
            logger.info("Scan rejected as a card back (distance %d)", back_dist)
            return self._card_back_response(back_dist, game)

        # Review can mark a card a language this game's catalog never printed
        # (a French Pokemon card, a Chinese Magic one). Its BK-tree partition
        # would be empty, so identification runs against the printing that
        # exists instead of returning nothing at all.
        language = catalog_language(language, game)

        if game == "mtg":
            from .mtg_identify import identify_mtg

            return identify_mtg(
                self,
                image,
                use_ocr_fallback=use_ocr_fallback,
                max_results=max_results,
                set_ids=set_ids,
                language=language,
            )

        t_start = time.perf_counter()
        set_ids_set: set[str] | None = set(set_ids) if set_ids else None
        # Disable name-based OCR for non-English (Tesseract can't read CJK)
        # but keep set-number OCR since digits are language-agnostic
        effective_name_ocr = use_ocr_fallback and language == "en"
        effective_set_ocr = use_ocr_fallback

        # Degrees the input had to be rotated for the winning match. Ingest-time
        # OCR orientation misses 180° flips on low-contrast reverse holos; we
        # surface this so the preview + front-derived estimates can be corrected.
        rotation_applied = 0
        strategies: list[tuple[str, list[StrategyResult]]] = []

        fut_std = _strategy_pool.submit(
            self._try_strategy,
            image,
            self._crop_artwork_standard,
            set_ids=set_ids_set,
            language=language,
        )
        fut_full = _strategy_pool.submit(
            self._try_strategy,
            image,
            self._crop_artwork_fullart,
            set_ids=set_ids_set,
            language=language,
        )

        results_std, _dist_std = fut_std.result()
        results_full, _dist_full = fut_full.result()

        if results_std:
            strategies.append(("direct_standard", results_std))
        if results_full:
            strategies.append(("direct_fullart", results_full))

        best_so_far = min((s[1][0].combined_distance for s in strategies if s[1]), default=float("inf"))
        t_stage1 = time.perf_counter()
        logger.debug("Stage 1 (direct crops): %.1fms, best_dist=%.1f", (t_stage1 - t_start) * 1000, best_so_far)
        if best_so_far <= self.HIGH_CONFIDENCE_THRESHOLD:
            resp = self._build_response(
                strategies,
                image,
                effective_name_ocr,
                max_results,
                set_ids=set_ids,
                language=language,
                verify_set=verify_set,
                use_set_ocr=effective_set_ocr,
            )
            logger.info(
                "identify total=%.1fms method=fast_path dist=%.1f", (time.perf_counter() - t_start) * 1000, best_so_far
            )
            resp.orientation_correction = rotation_applied
            return resp

        # Retry every other cardinal orientation when the direct crops are not
        # credible.  Ingest-time contour detection can miss a sideways card on
        # a scanner bed; extraction later rotates its private crop, but that is
        # too late to correct the stored preview and can still produce a
        # plausible unrelated phash match.  The winning rotation is surfaced
        # to callers so they can rotate the source image as well.
        if best_so_far > 12:
            rotated_candidates = {
                # PIL transpose names describe the pixel operation.  These
                # values are the clockwise correction reported to callers.
                90: image.transpose(Image.Transpose.ROTATE_270),
                180: image.transpose(Image.Transpose.ROTATE_180),
                270: image.transpose(Image.Transpose.ROTATE_90),
            }
            rotated_futures = {}
            for degrees, rotated_image in rotated_candidates.items():
                rotated_futures[degrees] = (
                    _strategy_pool.submit(
                        self._try_strategy,
                        rotated_image,
                        self._crop_artwork_standard,
                        set_ids=set_ids_set,
                        language=language,
                    ),
                    _strategy_pool.submit(
                        self._try_strategy,
                        rotated_image,
                        self._crop_artwork_fullart,
                        set_ids=set_ids_set,
                        language=language,
                    ),
                )

            best_rotation = None
            best_rotated = float("inf")
            best_rotated_results = ([], [])
            for degrees, (std_future, full_future) in rotated_futures.items():
                r_std, _ = std_future.result()
                r_full, _ = full_future.result()
                candidate_distance = min(
                    r_std[0].combined_distance if r_std else float("inf"),
                    r_full[0].combined_distance if r_full else float("inf"),
                )
                if candidate_distance < best_rotated:
                    best_rotation = degrees
                    best_rotated = candidate_distance
                    best_rotated_results = (r_std, r_full)

            if best_rotation is not None and best_rotated < best_so_far - 2:
                logger.info("%d° rotation improved match: %.1f → %.1f", best_rotation, best_so_far, best_rotated)
                image = rotated_candidates[best_rotation]
                rotation_applied = best_rotation
                strategies.clear()
                r_std, r_full = best_rotated_results
                if r_std:
                    strategies.append(("direct_standard", r_std))
                if r_full:
                    strategies.append(("direct_fullart", r_full))
                best_so_far = best_rotated
                if best_so_far <= self.HIGH_CONFIDENCE_THRESHOLD:
                    resp = self._build_response(
                        strategies,
                        image,
                        effective_name_ocr,
                        max_results,
                        set_ids=set_ids,
                        language=language,
                        verify_set=verify_set,
                        use_set_ocr=effective_set_ocr,
                    )
                    logger.info(
                        "identify total=%.1fms method=rotated_fast_path dist=%.1f",
                        (time.perf_counter() - t_start) * 1000,
                        best_so_far,
                    )
                    resp.orientation_correction = rotation_applied
                    return resp

        speculative_ocr_fut = None
        if effective_name_ocr:
            speculative_ocr_fut = _ocr_pool.submit(extract_card_text, image)

        card_image = extract_card_from_scan(image)
        card_changed = card_image.size != image.size

        if card_changed:
            fut_ext_std = _strategy_pool.submit(
                self._try_strategy,
                card_image,
                self._crop_artwork_standard,
                set_ids=set_ids_set,
                language=language,
            )
            fut_ext_full = _strategy_pool.submit(
                self._try_strategy,
                card_image,
                self._crop_artwork_fullart,
                set_ids=set_ids_set,
                language=language,
            )

            results_ext_std, _ = fut_ext_std.result()
            results_ext_full, _ = fut_ext_full.result()

            if results_ext_std:
                strategies.append(("extracted_standard", results_ext_std))
            if results_ext_full:
                strategies.append(("extracted_fullart", results_ext_full))

            # Drop direct-crop strategies — they operated on the raw photo
            # with background and produce noise that pollutes the merge.
            # Safety valve: if extraction clearly failed (best extracted
            # distance at or beyond MAX_SEARCH_DISTANCE), keep direct instead.
            # When extracted distance is moderate (between thresholds), keep
            # both — holo cards often produce high distances from both
            # strategies and need all available signal for OCR/set reranking.
            best_extracted = min(
                (s[1][0].combined_distance for s in strategies if s[1] and s[0].startswith("extracted_")),
                default=float("inf"),
            )
            extraction_failed = best_extracted >= MAX_SEARCH_DISTANCE
            if extraction_failed:
                strategies = [s for s in strategies if not s[0].startswith("extracted_")]
            elif best_extracted <= MAX_SEARCH_DISTANCE - 4:
                strategies = [s for s in strategies if not s[0].startswith("direct_")]
        elif self._image_looks_like_card(image):
            extraction_failed = True
            insets = detect_card_border_insets(image)
            if any(v > self.BORDER_INSET_THRESHOLD for v in insets):
                adaptive_crop = self._make_adaptive_crop(insets)
                results, _best_dist = self._try_strategy(
                    image,
                    adaptive_crop,
                    set_ids=set_ids_set,
                    language=language,
                )
                if results:
                    strategies.append(("adaptive_standard", results))
        else:
            extraction_failed = True

        use_extracted = card_changed and not extraction_failed

        best_so_far = min((s[1][0].combined_distance for s in strategies if s[1]), default=float("inf"))

        # Stage 2.5: hue-tree escalation when every crop strategy is still
        # non-credible (heavy holo foil — see class constants). The raw photo
        # is searched even when extraction succeeded: the extractor's re-crop
        # shifts the artwork enough to perturb the hue hash, and the raw frame
        # is often the one that lands a decisive hit.
        if best_so_far > self.HUE_ESCALATION_THRESHOLD:
            hue_bases: list[tuple[str, Image.Image]] = [("", image)]
            if use_extracted:
                hue_bases.append(("extracted_", card_image))
            for base_prefix, hue_base in hue_bases:
                for crop_label, crop_fn in (
                    ("standard", self._crop_artwork_standard),
                    ("fullart", self._crop_artwork_fullart),
                ):
                    strat_name = f"hue_{base_prefix}{crop_label}"
                    hue_results, hue_dist = self._try_hue_tree_strategy(
                        hue_base,
                        crop_fn,
                        set_ids=set_ids_set,
                        language=language,
                    )
                    if self._hue_results_decisive(hue_results):
                        logger.info(
                            "Hue-tree escalation: %s hit %s at dist %.1f", strat_name, hue_results[0].card_id, hue_dist
                        )
                        strategies.append((strat_name, hue_results[: self.HUE_RESULT_LIMIT]))
                        best_so_far = min(best_so_far, hue_dist)

        t_stage2 = time.perf_counter()
        logger.debug(
            "Stage 2 (extraction+crops): %.1fms, best_dist=%.1f, card_changed=%s",
            (t_stage2 - t_stage1) * 1000,
            best_so_far,
            card_changed,
        )
        resp = self._build_response(
            strategies,
            card_image if use_extracted else image,
            effective_name_ocr,
            max_results,
            set_ids=set_ids,
            language=language,
            original_image=image if use_extracted else None,
            verify_set=verify_set,
            speculative_ocr=speculative_ocr_fut,
            use_set_ocr=effective_set_ocr,
        )
        logger.info(
            "identify total=%.1fms method=%s conf=%.1f",
            (time.perf_counter() - t_start) * 1000,
            resp.top_match.method,
            resp.top_match.confidence,
        )
        resp.orientation_correction = rotation_applied
        return resp

    def _build_response(
        self,
        strategies: list[tuple[str, list[StrategyResult]]],
        ocr_image: Image.Image,
        use_ocr_fallback: bool,
        max_results: int,
        set_ids: list[str] | None = None,
        language: str = "en",
        original_image: Image.Image | None = None,
        verify_set: bool = True,
        speculative_ocr=None,
        use_set_ocr: bool | None = None,
    ) -> IdentificationResponse:
        """Merge strategy results and build the final response."""
        if use_set_ocr is None:
            use_set_ocr = use_ocr_fallback
        if not strategies:
            if use_ocr_fallback:
                return ocr_only_identification(ocr_image, set_ids=set_ids, language=language)
            return self._unknown_response()

        internal_limit = max(max_results * 3, 15)
        scored, best_strategy_name = merge_strategy_results(
            strategies,
            self._card_set_ids,
            self._card_variants,
            self.CROSS_STRATEGY_WEIGHT,
            internal_limit,
        )

        if not scored:
            if use_ocr_fallback:
                return ocr_only_identification(ocr_image, set_ids=set_ids, language=language)
            return self._unknown_response()

        top = scored[0]
        top_confidence = compute_confidence(scored, 0)
        method = f"phash({best_strategy_name})"

        # OCR text extraction
        text_info = None
        t_ocr_start = time.perf_counter()
        if use_ocr_fallback and top_confidence < self.OCR_FALLBACK_THRESHOLD:
            try:
                if original_image is not None:
                    orig_fut = (
                        speculative_ocr
                        if speculative_ocr is not None
                        else _ocr_pool.submit(extract_card_text, original_image)
                    )
                    text_info = extract_card_text(ocr_image)
                    orig_info = orig_fut.result()
                    sn = text_info.get("set_number") or ""
                    orig_sn = orig_info.get("set_number") or ""
                    if "/" not in sn and ("/" in orig_sn or len(orig_sn) > len(sn)):
                        text_info["set_number"] = orig_info["set_number"]
                    orig_name = orig_info.get("name") or ""
                    cur_name = text_info.get("name") or ""
                    if orig_name and (not cur_name or len(cur_name) > len(orig_name) * 3):
                        text_info["name"] = orig_info["name"]
                elif speculative_ocr is not None:
                    text_info = speculative_ocr.result()
                else:
                    text_info = extract_card_text(ocr_image)
            except Exception as e:
                logger.warning("OCR text extraction failed during identification: %s", e)
                text_info = {"name": None, "set_number": None, "hp": None}

        # Infer the scan's supertype (HP read => Pokémon) and hard-exclude
        # conflicting Trainer/Energy candidates so a Pokémon scan can never be
        # matched to (or set-verified against) a Trainer card.
        inferred_supertype = infer_supertype(
            scored,
            self._index.card_names,
            text_info,
            self._index.card_supertypes,
            visual_confidence=top_confidence,
        )
        guarded = apply_supertype_guard(scored, inferred_supertype, self._index.card_supertypes)
        if guarded is not scored:
            scored = guarded
            top = scored[0]
            top_confidence = compute_confidence(scored, 0)

        # OCR reranking
        pre_ocr_top_id = scored[0].card_id
        scored, top_confidence, method, text_info = apply_ocr_reranking(
            scored,
            top_confidence,
            method,
            ocr_image,
            self._card_hashes,
            ocr_fallback_threshold=self.OCR_FALLBACK_THRESHOLD,
            ocr_confidence_boost=self.OCR_CONFIDENCE_BOOST,
            best_strategy_name=best_strategy_name,
            set_ids=set_ids,
            text_info=text_info,
            language=language,
            supertype=inferred_supertype,
            card_names_raw=self._index.card_names_raw,
        )
        top = scored[0]

        # A name read off the evolution banner promotes the pre-evolution over
        # the card that names it (Golurk -> Golett). The banner is printed *on*
        # the pre-rerank winner, so it corroborates that winner instead.
        if top.card_id != pre_ocr_top_id and any(s.card_id == pre_ocr_top_id for s in scored):
            pre_ocr_card = self._index.load_cards([pre_ocr_top_id]).get(pre_ocr_top_id)
            if pre_ocr_card is not None and is_evolution_banner_name(
                self._index.card_names_raw.get(top.card_id), pre_ocr_card.evolves_from
            ):
                logger.debug(
                    "OCR rerank to %s reverted: it is the pre-evolution printed on %s",
                    top.card_id,
                    pre_ocr_top_id,
                )
                scored = [s for s in scored if s.card_id == pre_ocr_top_id] + [
                    s for s in scored if s.card_id != pre_ocr_top_id
                ]
                top = scored[0]
                top_confidence = compute_confidence(scored, 0)

        t_ocr_end = time.perf_counter()
        if use_ocr_fallback and top_confidence < self.OCR_FALLBACK_THRESHOLD:
            logger.debug("OCR fallback: %.1fms", (t_ocr_end - t_ocr_start) * 1000)

        # Set verification
        (
            scored,
            top_confidence,
            method,
            set_verifications,
            set_reranked,
            set_text,
            reprint_ambiguous_unresolved,
        ) = apply_set_verification(
            scored,
            top_confidence,
            method,
            ocr_image,
            original_image,
            text_info,
            use_set_ocr,
            verify_set,
            _strategy_pool,
            self._index.card_names,
            self._card_set_ids,
            self._index.card_release_dates,
            self._card_hashes,
            self._index.card_numbers,
            self._index.card_printed_totals,
        )
        top = scored[0]

        # Set-number evidence is a veto, not merely a warning. If the current
        # winner contradicts the scan while a visual candidate verifies, restore
        # the closest verified candidate before any late heuristic can run.
        top_sv = set_verifications.get(top.card_id)
        if top_sv is not None and top_sv.verified is False:
            verified = [
                s
                for s in scored
                if (v := set_verifications.get(s.card_id)) is not None
                and v.verified
                and v.number_matches is True
                and (
                    # Prefer complete number+total corroboration whenever the
                    # catalogue carries both fields.
                    v.total_matches is True
                    # Some sets lack printed-total metadata. In that case a
                    # verified visual candidate with the exact number may still
                    # rescue a winner that explicitly contradicts the OCR'd
                    # number. Requiring the missing catalogue field keeps this
                    # from weakening the normal two-field safety gate.
                    or (
                        v.expected_total is None
                        and top_sv.number_matches is False
                        and number_only_rescue_allowed(s.combined_distance, top.combined_distance)
                    )
                )
            ]
            if verified:
                winner = min(verified, key=lambda s: s.combined_distance)
                if winner.card_id != top.card_id:
                    scored = [winner] + [s for s in scored if s.card_id != winner.card_id]
                    top = winner
                    top_confidence = compute_confidence(scored, 0)
                    method = f"{method}+set_rescue"

        # TCG Classic catalogue variants reuse artwork from ordinary printings,
        # so an artwork hash can rank CLB/CLC/CLV first even when the photographed
        # border and collector line belong to the canonical card. Keep a genuinely
        # set-verified Classic match; otherwise prefer the unsuffixed same-name
        # visual candidate already surfaced by the index.
        top_sv = set_verifications.get(top.card_id)
        if top.card_id.startswith("tcgc-") and (top_sv is None or not top_sv.verified):
            base_name = _catalog_base_name(self._index.card_names_raw.get(top.card_id, ""))
            canonical = [
                s
                for s in scored
                if not s.card_id.startswith("tcgc-")
                and _catalog_base_name(self._index.card_names_raw.get(s.card_id, "")) == base_name
            ]
            if canonical:
                winner = min(canonical, key=lambda s: s.combined_distance)
                scored = [winner] + [s for s in scored if s.card_id != winner.card_id]
                top = winner
                top_confidence = compute_confidence(scored, 0)
                method = f"{method}+catalog_fallback"

        # Energy color reranking
        scored, top_confidence, method, set_verifications = apply_energy_reranking(
            scored,
            top_confidence,
            method,
            ocr_image,
            self._card_hashes,
            self._index.card_names,
            self._card_set_ids,
            self._index.card_numbers,
            language,
            text_info,
            set_text,
            set_verifications,
            use_set_ocr,
            card_printed_totals=self._index.card_printed_totals,
            scan_supertype=inferred_supertype,
        )
        top = scored[0]

        # Stamped/unstamped promo pairs. A commemorative stamp says nothing about
        # which card this is, only which of two printings of it, so it is read
        # last — once the artwork, the collector line and the set have settled.
        # Nothing happens unless both halves of a pair are already in contention.
        scored, stamp_verdict = rerank_by_stamp(
            scored,
            self._card_variants,
            (ocr_image, original_image),
        )
        if stamp_verdict is not None:
            top = scored[0]
            # The two prints are the same picture, so each suppresses the other's
            # gap bonus and both land short of review. Once the stamp has ruled
            # one out it is no longer a rival, so confidence is scored against
            # the nearest candidate that still is.
            top_confidence = compute_confidence([s for s in scored if s.card_id != stamp_verdict.loser_id], 0)
            method = f"{method}+stamp"

        # Collector-strip rescue. Heavy reverse-holo foil can push the true card
        # past every credible phash distance while leaving the printed set code
        # ("J | CRI EN") and denominator perfectly legible, so read them and let
        # the set they name pick the winner. Gated on a weak, unverified top so
        # a confident or set-verified match is never disturbed.
        top_sv = set_verifications.get(top.card_id)
        if (
            use_set_ocr
            and language == "en"
            and top_confidence < STRIP_RESCUE_MAX_CONFIDENCE
            and (top_sv is None or not top_sv.verified)
        ):
            strip_candidates = frozenset(
                (self._card_set_ids.get(sr.card_id, ""), normalize_card_number(num))
                for sr in scored
                if (num := self._index.card_numbers.get(sr.card_id))
            )
            strip = read_collector_strip(ocr_image, language=language, candidates=strip_candidates)
            if strip is None and original_image is not None:
                # Card extraction can shave the bottom edge and take the
                # collector line's crop with it; the uncropped scan still has it.
                strip = read_collector_strip(original_image, language=language, candidates=strip_candidates)
            if strip is not None and self._card_set_ids.get(top.card_id) != strip.set_id:
                promoted = self._promote_strip_set(strip, scored)
                if promoted is not None:
                    scored = promoted
                    top = scored[0]
                    top_confidence = max(top_confidence, STRIP_RESCUE_CONFIDENCE)
                    method = f"{method}+set_code({strip.set_code})"
                    set_reranked = True
                    set_verifications[top.card_id] = self._strip_verification(strip, top.card_id)
                    logger.info("Collector strip %s promoted %s over %s", strip.set_code, top.card_id, top_sv)
                elif strip.number:
                    # The strip names a set none of the visual candidates belong
                    # to, so the hash did not merely rank the right card low --
                    # it never found it. The printed line is all there is.
                    sn_result = set_number_lookup(
                        f"{strip.number}/{strip.printed_total}", language, set_ids=[strip.set_id]
                    )
                    if sn_result and sn_result.top_match.card.id != "unknown":
                        sn_result.top_match.method = f"set_code({strip.set_code})"
                        sn_result.alternatives = self._as_alternatives(
                            scored[:max_results], set_verifications, method, exclude=sn_result.top_match.card.id
                        )
                        return sn_result

        # Direct set-number lookup. This is the normal non-English fallback,
        # and a last-resort rescue for English scans whose visual confidence is
        # too low to corroborate anything. A number/total pair must resolve to
        # exactly one catalog row before set_number_lookup returns it.
        if use_set_ocr and not set_reranked and (language != "en" or top_confidence < 30.0):
            sn_text = set_text
            if sn_text is None:
                try:
                    sn_text = extract_set_number_only(ocr_image)
                except Exception:
                    sn_text = None
            raw_sn = (sn_text.get("set_number") or "") if sn_text else ""
            if raw_sn:
                inferred_set_ids = set_ids
                if not inferred_set_ids and language != "en":
                    top_set = self._card_set_ids.get(top.card_id)
                    if top_set:
                        inferred_set_ids = [top_set]
                sn_result = set_number_lookup(raw_sn, language, set_ids=inferred_set_ids)
                if sn_result and sn_result.top_match.card.id != "unknown":
                    if sn_result.top_match.card.id != top.card_id:
                        sn_result.alternatives = self._as_alternatives(
                            scored[:max_results],
                            set_verifications,
                            method,
                            exclude=sn_result.top_match.card.id,
                        )
                        return sn_result

        # OCR-only fallback for very low confidence
        OCR_ONLY_THRESHOLD = 30.0
        OCR_ONLY_OVERRIDE_SET_RERANK = 15.0
        if (
            use_ocr_fallback
            and top_confidence < OCR_ONLY_THRESHOLD
            and (not set_reranked or top_confidence < OCR_ONLY_OVERRIDE_SET_RERANK)
        ):
            ocr_text = text_info
            if ocr_text is None:
                try:
                    ocr_text = extract_card_text(ocr_image)
                except Exception:
                    ocr_text = None
            if ocr_text:
                ocr_fallback = ocr_only_identification(
                    ocr_image,
                    set_ids=set_ids,
                    language=language,
                    text_info=ocr_text,
                    supertype=inferred_supertype,
                    visual_candidate_ids={s.card_id for s in scored[:max_results]},
                )
                blind_number_blocked = blind_number_override_blocked(
                    ocr_fallback,
                    [s.card_id for s in scored[:max_results]],
                    set_verifications,
                )
                verified_visual_ids = {
                    s.card_id
                    for s in scored[:max_results]
                    if (v := set_verifications.get(s.card_id)) is not None and v.verified
                }
                verified_visual_blocked = bool(
                    verified_visual_ids and ocr_fallback and ocr_fallback.top_match.card.id not in verified_visual_ids
                )
                visual_top_card = self._index.load_cards([scored[0].card_id]).get(scored[0].card_id)
                banner_blocked = evolution_banner_override_blocked(
                    ocr_fallback,
                    scored[0].card_id,
                    visual_top_card.evolves_from if visual_top_card else None,
                )
                if banner_blocked:
                    logger.debug(
                        "OCR-only match %s suppressed: it is the pre-evolution printed on %s",
                        ocr_fallback.top_match.card.id if ocr_fallback else None,
                        scored[0].card_id,
                    )
                if (
                    ocr_fallback
                    and ocr_fallback.top_match.card.id != "unknown"
                    and not blind_number_blocked
                    and not verified_visual_blocked
                    and not banner_blocked
                ):
                    ocr_fallback.alternatives = self._as_alternatives(
                        scored[:max_results],
                        set_verifications,
                        method,
                        exclude=ocr_fallback.top_match.card.id,
                    )
                    return ocr_fallback

        # Build final response
        scored = scored[:max_results]

        cards_by_id = self._index.load_cards([s.card_id for s in scored])
        self._index.backfill_name_en(cards_by_id)
        top_card = cards_by_id.get(top.card_id)
        if top_card is None:
            return self._unknown_response()

        top_set_v = set_verifications.get(top.card_id)

        alternatives = []
        for sr in scored[1:]:
            alt_card = cards_by_id.get(sr.card_id)
            if alt_card:
                alternatives.append(
                    IdentificationResult(
                        card=alt_card,
                        confidence=distance_to_confidence(sr.combined_distance),
                        phash_distance=sr.main_distance,
                        method=method,
                        set_verification=set_verifications.get(sr.card_id),
                    )
                )

        # Surface blister/misc reprints (excluded from the index) that share the
        # top card's name + printed number, so cosmos-holo variants are selectable.
        existing_ids = {top.card_id} | {a.card.id for a in alternatives}
        twin_phash = top.query_hashes.get("phash") if top.query_hashes else None
        alternatives.extend(find_reprint_twins(top_card, twin_phash, existing_ids, language))

        needs_review = top_confidence < self.NEEDS_REVIEW_THRESHOLD
        if top_set_v and not top_set_v.verified:
            needs_review = True
        # Identical-artwork reprint that OCR couldn't disambiguate: we defaulted to
        # the earliest print, but the choice is unverifiable from the image. Mark the
        # set verification unverified so it surfaces in the "Set Mismatch" review
        # filter (predicate: set_verification.verified === false), not just silently.
        if reprint_ambiguous_unresolved:
            needs_review = True
            if top_set_v is None or top_set_v.verified:
                raw_sn = (set_text.get("set_number") or "") if set_text else ""
                if "/" in raw_sn:
                    ocr_num = raw_sn.split("/")[0].strip() or None
                    ocr_tot = raw_sn.split("/")[1].strip() or None
                else:
                    ocr_num = raw_sn.strip() or None
                    ocr_tot = None
                top_set_v = SetVerification(
                    ocr_number=ocr_num,
                    ocr_total=ocr_tot,
                    expected_number=top_card.number,
                    expected_total=top_card.set_printed_total,
                    number_matches=None,
                    total_matches=None,
                    verified=False,
                )

        return IdentificationResponse(
            top_match=IdentificationResult(
                card=top_card,
                confidence=top_confidence,
                phash_distance=top.main_distance,
                method=method,
                set_verification=top_set_v,
            ),
            alternatives=alternatives,
            needs_review=needs_review,
        )

    def _as_alternatives(
        self,
        scored: list[StrategyResult],
        set_verifications: dict,
        method: str,
        exclude: str,
    ) -> list[IdentificationResult]:
        """Visual candidates as alternatives behind a text-resolved top match."""
        cards = self._index.load_cards([s.card_id for s in scored])
        self._index.backfill_name_en(cards)
        alternatives = []
        for sr in scored:
            card = cards.get(sr.card_id)
            if card and card.id != exclude:
                alternatives.append(
                    IdentificationResult(
                        card=card,
                        confidence=distance_to_confidence(sr.combined_distance),
                        phash_distance=sr.main_distance,
                        method=method,
                        set_verification=set_verifications.get(sr.card_id),
                    )
                )
        return alternatives

    def _promote_strip_set(self, strip: StripReading, scored: list[StrategyResult]) -> list[StrategyResult] | None:
        """Move the candidate from the strip's set to the front of *scored*.

        Returns None when no candidate belongs to that set, which means the
        artwork hash never surfaced the right card at all and the caller has to
        look it up from the printed number instead.
        """
        in_set = [s for s in scored if self._card_set_ids.get(s.card_id) == strip.set_id]
        if not in_set:
            return None
        if len(in_set) > 1 and strip.number:
            wanted = normalize_card_number(strip.number)
            numbered = [
                s for s in in_set if normalize_card_number(self._index.card_numbers.get(s.card_id, "")) == wanted
            ]
            in_set = numbered or in_set
        winner = min(in_set, key=lambda s: s.combined_distance)
        return [winner] + [s for s in scored if s.card_id != winner.card_id]

    def _strip_verification(self, strip: StripReading, card_id: str) -> SetVerification | None:
        """Set verification for a strip-promoted winner.

        Only claims ``verified`` when the numerator the strip read is actually
        this card's number. The band clips leading digits, so a promotion driven
        by the set code alone stays unverified and keeps the card in review.
        """
        expected = self._index.card_numbers.get(card_id)
        if expected is None or not strip.number:
            return None
        matches = normalize_card_number(strip.number) == normalize_card_number(expected)
        return SetVerification(
            ocr_number=strip.number,
            ocr_total=str(strip.printed_total) if strip.printed_total is not None else None,
            expected_number=expected,
            expected_total=strip.printed_total,
            number_matches=matches,
            # The catalog is missing this set's printed total, so the
            # denominator had nothing to be checked against.
            total_matches=True if strip.printed_total is not None else None,
            verified=matches,
        )

    @staticmethod
    def _unknown_response() -> IdentificationResponse:
        return IdentificationResponse(
            top_match=IdentificationResult(
                card=Card(id="unknown", name="Unknown", number="", set_id="", set_name=""),
                confidence=0.0,
                phash_distance=999,
                method="none",
            ),
            needs_review=True,
        )

    @staticmethod
    def _card_back_response(distance: int, game: str) -> IdentificationResponse:
        """The answer for a scan that shows a card's back rather than its face.

        Deliberately the shape of ``_unknown_response`` — the same stub card id,
        which everything downstream already knows how to leave alone — carrying
        the reason in ``method`` and a name worth reading in a table row. The
        card is not moved to an error status: it keeps its row, which is where
        the sidebar and the Flip button that fixes it live.
        """
        return IdentificationResponse(
            top_match=IdentificationResult(
                card=Card(id="unknown", name="Card Back", number="", set_id="", set_name="", game=game),
                confidence=0.0,
                phash_distance=distance,
                method=CARD_BACK_METHOD,
            ),
            needs_review=True,
        )
