"""CV-based card-finish estimator (FRONT-of-card analysis).

Suggests a card's finish — **Normal / Reverse Holo / Holo** — from the FRONT
scan.  The three finishes differ in *where* the holofoil sits, and holofoil has
one CV signature that survives scanning: a per-pixel *rainbow speckle* whose hue
scatters wildly inside any small patch, unlike a printed illustration whose hue
is locally smooth even when globally colorful.

  * **Normal**       — no foil anywhere: matte body, matte artwork.
  * **Reverse Holo**  — foil over the whole card EXCEPT the illustration: the
    body/text/attack area is foiled, the artwork window is matte.
  * **Holo**          — foil in the illustration only: matte body, foiled artwork.

So two probe regions decide it: the *artwork window* (STANDARD_CROP geometry
from preprocessing) and a *body probe* deliberately placed BELOW the artwork
(the text/attack box), where a reverse's foil lands but a holo's does not.  Each
region gets a foil score in ``[0, 1]`` built from within-tile circular hue
variance (weighted by saturation, so gray text edges don't fake speckle), per-
tile saturation variance, and a specular-glint fraction.  The scan is scored
against the three signatures — Normal ``(low, low)``, Reverse ``(high body, low
art)``, Holo ``(low body, high art)`` — restricted to the finishes the card can
actually be, and the winner is emitted only if it clears the runner-up by a
margin.

This is **suggest-only**.  It never blocks a listing or overrides a human; it
only proposes a starting finish.  Every numeric knob lives on
``FinishThresholds`` and is expected to be recalibrated against a labelled
sample by ``scripts/calibrate_finish_estimator.py``.

Discipline notes:
  * The candidate finishes come from the same rarity+priced-variant rules the
    frontend uses (``get_available_finishes`` ports ``getAvailableFinishes``),
    so a common is only ever decided between Normal/Reverse Holo and a
    holo-rare between Holo/Reverse Holo — the estimator never invents a finish
    the card cannot have.
  * A singleton candidate set has nothing to decide (the finish is forced) →
    ``None``.  A card whose art AND body both read foiled (full-art / cosmos)
    collapses every signature margin → ``None``.
  * Exotic reverse variants (Poke Ball / Cosmos / Master Ball Reverse Holo …)
    are treated as a *reverse family*: we can see the card is reverse-foiled but
    not which pattern.  When a plain Reverse Holo is also a candidate we emit it
    with a ``pattern_undecided`` flag; when only exotic reverses exist we abstain
    rather than guess a ball.
  * A blank/gray/garbage scan has no colorful artwork; the saturation floor
    rejects it (a real card front always has a saturated illustration).
  * Never raises (blanket except → ``logger.warning`` → ``None``).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from app.models.card import Card, FinishEstimate, FinishMetrics
from app.services.preprocessing import (
    ASPECT_TOLERANCE,
    POKEMON_CARD_ASPECT,
    STANDARD_CROP,
    detect_card_border_insets,
    extract_card_from_scan,
    pil_to_cv2,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Finish vocabulary — ported from frontend/src/types/settings.ts so the backend
# derives the SAME candidate finishes the UI shows (getAvailableFinishes).
# ---------------------------------------------------------------------------

BASE_FINISHES: list[str] = ["Holo", "Reverse Holo", "Normal"]
MTG_FINISHES: list[str] = ["Non-Foil", "Foil", "Etched"]

# Canonical variant-key -> user-facing finish name (mirrors _VARIANT_TO_FINISH).
_VARIANT_TO_FINISH: dict[str, str] = {
    "normal": "Normal",
    "holofoil": "Holo",
    "reverse_holofoil": "Reverse Holo",
    "first_edition_holofoil": "1st Edition Holo",
    "first_edition_normal": "1st Edition Normal",
    "1st_edition": "1st Edition",
    "unlimited": "Unlimited",
    "unlimited_holofoil": "Unlimited Holo",
    "unlimited_normal": "Unlimited Normal",
    "poke_ball_holofoil": "Poke Ball Holo",
    "poke_ball_reverse_holofoil": "Poke Ball Reverse Holo",
    "master_ball_holofoil": "Master Ball Holo",
    "master_ball_reverse_holofoil": "Master Ball Reverse Holo",
    "love_ball_holofoil": "Love Ball Holo",
    "love_ball_reverse_holofoil": "Love Ball Reverse Holo",
    "friend_ball_holofoil": "Friend Ball Holo",
    "friend_ball_reverse_holofoil": "Friend Ball Reverse Holo",
    "quick_ball_holofoil": "Quick Ball Holo",
    "quick_ball_reverse_holofoil": "Quick Ball Reverse Holo",
    "dusk_ball_holofoil": "Dusk Ball Holo",
    "dusk_ball_reverse_holofoil": "Dusk Ball Reverse Holo",
    "team_rocket_holofoil": "Team Rocket Holo",
    "team_rocket_reverse_holofoil": "Team Rocket Reverse Holo",
    "energy_symbol_holofoil": "Energy Symbol Holo",
    "energy_symbol_reverse_holofoil": "Energy Symbol Reverse Holo",
    "cracked_ice_holofoil": "Cracked Ice Holo",
    "cracked_ice_reverse_holofoil": "Cracked Ice Reverse Holo",
    "mirror_holofoil": "Mirror Holo",
    "mirror_reverse_holofoil": "Mirror Reverse Holo",
    "shiny_holofoil": "Shiny Holo",
    "shiny_reverse_holofoil": "Shiny Reverse Holo",
    "reverse_cosmos_holofoil": "Reverse Cosmos Holo",
    "reverse_cosmos_reverse_holofoil": "Reverse Cosmos Reverse Holo",
    "foil": "Foil",
    "etched": "Etched",
    "pokemon_center_holofoil": "Pokemon Center Holo",
    "pokemon_center_reverse_holofoil": "Pokemon Center Reverse Holo",
    "cosmos_holo_holofoil": "Cosmos Holo",
    "cosmos_holofoil": "Cosmos Holo",
    "cosmos_reverse_holofoil": "Cosmos Reverse Holo",
    "prerelease_holofoil": "Prerelease Holo",
    "prerelease_staff_holofoil": "Prerelease Staff Holo",
}

_STANDARD_FINISH_ORDER: list[str] = [
    "Holo",
    "Reverse Holo",
    "Normal",
    "1st Edition Holo",
    "1st Edition Normal",
]

# The set of genuine, user-facing finishes; anything not reachable here collapses
# to its base finish (or is dropped) in get_available_finishes.
VALID_FINISHES: frozenset[str] = frozenset(BASE_FINISHES) | frozenset(_VARIANT_TO_FINISH.values())

# The three finishes this estimator can name.
_BASE_DECIDABLE: frozenset[str] = frozenset(("Normal", "Reverse Holo", "Holo"))

_HOLO_ONLY_RARITIES = re.compile(
    r"ultra|illustration|special|double|hyper|secret|full art|amazing|radiant|vstar|vmax|shiny",
    re.IGNORECASE,
)


def variant_key_to_finish(key: str) -> str:
    """Map a CardPrices field key to its user-facing finish name."""
    if key in _VARIANT_TO_FINISH:
        return _VARIANT_TO_FINISH[key]
    titled = " ".join(w[:1].upper() + w[1:] for w in key.split("_") if w)
    return titled.replace("Holofoil", "Holo")


def _base_finish_of(variant_key: str) -> str | None:
    """Reduce an unrecognized variant key to the base finish it is a printing of."""
    if variant_key.endswith("reverse_holofoil"):
        return "Reverse Holo"
    if variant_key.endswith("holofoil"):
        return "Holo"
    if variant_key.endswith("normal"):
        return "Normal"
    return None


def _normalize_finish(variant_key: str) -> str | None:
    """Surface a price key as its canonical finish, else its base finish, else None."""
    finish = variant_key_to_finish(variant_key)
    if finish in VALID_FINISHES:
        return finish
    return _base_finish_of(variant_key)


def _allowed_by_rarity(rarity: str | None) -> list[str]:
    """Finishes a card's rarity permits (ported from _allowedByRarity)."""
    if not rarity:
        return list(BASE_FINISHES)
    r = rarity.lower()
    if r in ("common", "uncommon"):
        return ["Normal", "Reverse Holo"]
    if _HOLO_ONLY_RARITIES.search(r):
        return ["Holo"]
    if "holo" in r:
        return ["Holo", "Reverse Holo"]
    return list(BASE_FINISHES)


def _get_mtg_finishes(card: Card) -> list[str]:
    """MTG finishes from priced variants or the card's printings (ported)."""
    out: list[str] = []

    def add(f: str) -> None:
        if f not in out:
            out.append(f)

    prices = card.tcgplayer_prices
    if prices is not None:
        dumped = prices.model_dump()
        if _has_market(dumped.get("normal")):
            add("Non-Foil")
        if _has_market(dumped.get("foil")):
            add("Foil")
        if _has_market(dumped.get("etched")):
            add("Etched")
    if not out and card.finishes:
        for f in card.finishes:
            if f == "nonfoil":
                add("Non-Foil")
            elif f == "foil":
                add("Foil")
            elif f == "etched":
                add("Etched")
    result = out if out else ["Non-Foil"]
    if card.variant and card.variant in result:
        return [card.variant, *[f for f in result if f != card.variant]]
    return result


def _has_market(value: object) -> bool:
    return isinstance(value, dict) and value.get("market") is not None


def get_available_finishes(card: Card | None) -> list[str]:
    """Which finishes a card can be — Python port of frontend getAvailableFinishes.

    Standard finishes (priced or rarity-implied) filtered by rarity and listed
    first; variant finishes (Poke Ball, Cosmos, …) appended.  This is the
    candidate set the finish estimator decides among.
    """
    if card is None:
        return list(BASE_FINISHES)
    if card.game == "mtg":
        return _get_mtg_finishes(card)

    allowed = _allowed_by_rarity(card.rarity)
    if not card.tcgplayer_prices:
        return allowed

    prices = card.tcgplayer_prices.model_dump()
    standard_set = set(_STANDARD_FINISH_ORDER)
    all_finishes: list[str] = []
    for key, value in prices.items():
        # A None value is a declared-but-absent variant (Pydantic surfaces the
        # optional field; the TS data object simply wouldn't have the key). Skip
        # it so structural nulls (foil/etched on Pokemon cards) don't leak in.
        if value is None:
            continue
        # A priced variant always counts; an unpriced key counts only when it is
        # a genuine variant (not one of the standard finishes lacking a price).
        if not (_has_market(value) or variant_key_to_finish(key) not in standard_set):
            continue
        normalized = _normalize_finish(key)
        if normalized is not None:
            all_finishes.append(normalized)

    if not all_finishes:
        return allowed

    standard = [f for f in _STANDARD_FINISH_ORDER if f in all_finishes]
    variants = list(dict.fromkeys(f for f in all_finishes if f not in standard_set))

    filtered_standard = [f for f in standard if f in allowed]
    result = [*(filtered_standard if filtered_standard else standard), *variants]

    if card.supertype == "Energy":
        return list(dict.fromkeys([*result, *allowed]))

    return result if result else allowed


def available_finishes_for_card_dict(card_dict: dict | None) -> list[str]:
    """``get_available_finishes`` for a serialized card dict; never raises.

    The watcher holds the identified card as a JSON dict (``top_match.card``);
    this reconstructs it and returns candidate finishes, or ``[]`` on any error.
    """
    if not card_dict:
        return []
    try:
        return get_available_finishes(Card.model_validate(card_dict))
    except Exception:
        logger.debug("could not derive finishes from card dict", exc_info=True)
        return []


# ---------------------------------------------------------------------------
# CV estimator
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FinishThresholds:
    """All tunable knobs for :func:`estimate_finish`.

    Recalibrated by ``scripts/calibrate_finish_estimator.py`` against a labelled
    sample; treat the defaults as a reasonable starting point only.
    """

    # Working resolution and tiling. Foil reads as fine-grained chroma noise;
    # downscaling averages it away, so scans are only ever shrunk when LARGER
    # than working_height (never upscaled) and the ceiling sits above the
    # scanner's native ~830px.
    working_height: int = 1000
    tile_size: int = 16

    # Probe regions as (left, top, right, bottom) fractions of the card crop.
    # Artwork = STANDARD_CROP illustration window; body = text/attack box placed
    # BELOW the artwork so a reverse's foil lands there but a holo's does not.
    # Both avoid the outer border frame.
    artwork_region: tuple[float, float, float, float] = STANDARD_CROP
    body_region: tuple[float, float, float, float] = (0.10, 0.60, 0.90, 0.90)

    # Foil-score blend, normalized per feature via (x - lo) / (hi - lo)
    # clipped to 0-1. Values measured on real flatbed scans (one confirmed
    # reverse holo vs presumed-normal fronts, body region, native ~830px):
    # LAB a/b per-tile noise separated best (5.85 vs 2.6-3.9), saturation
    # std next (0.075 vs 0.03-0.054), hue dispersion weakly (0.009 vs
    # 0.001-0.003). Median-across-tiles aggregation resists text glyphs.
    w_ab: float = 0.50
    w_sat: float = 0.30
    w_hue: float = 0.20
    ab_noise_lo: float = 4.0
    ab_noise_hi: float = 7.0
    sat_std_lo: float = 0.055
    sat_std_hi: float = 0.10
    hue_disp_lo: float = 0.004
    hue_disp_hi: float = 0.02

    # Specular glint (reported in metrics only): a pixel near the value
    # ceiling AND locally brighter than its tile mean.
    specular_v: float = 240.0
    specular_margin: float = 12.0

    # Decision rests on BODY foil only: the artwork window's texture stats
    # cannot separate holo foil from ordinarily busy illustrations (measured
    # artwork ab-noise for plain normals spans 6.8-17.8, swamping any foil
    # delta). body_foil >= body_foil_high means reverse-family foil.
    body_foil_high: float = 0.30

    # The body-foil score must clear body_foil_high by this margin (either
    # side), else abstain. Confidence scales the margin so conf_scale maps
    # to 100.
    decision_margin: float = 0.10
    conf_scale: float = 0.40

    # Quality gates on the artwork region's mean saturation: below the hard floor
    # there is no card illustration to measure (blank/garbage) → abstain; below
    # the soft floor the foil metrics are shaky → "low_quality" flag but emit.
    min_artwork_saturation: float = 0.03
    low_quality_saturation: float = 0.10

    # Dead-zone tiling rescue. Modern silver-mosaic reverses (SWSH/SV energy
    # motif grids) carry almost no chroma noise, so their body-foil score lands
    # in the abstain dead zone — but their motif grid is strongly PERIODIC in
    # BOTH axes, while matte bodies are not (text rows are periodic vertically
    # only, marble prints in neither). Peak = min over axes of the max 1-D
    # autocorrelation peak of the high-passed body band of the raw scan.
    # Measured on 157 labeled Box5-27 fronts: matte bodies max 0.182, mosaic
    # reverses reach 0.49; 0.20 rescued 20 with zero false positives THERE —
    # but scanner moiré (diagonal descreen banding, tcg4-14/15 batches) pushes
    # matte commons to 0.20-0.247, which mass-flipped user-confirmed normals
    # to Reverse. 0.25 clears every moiré matte (253 measured, max 0.247)
    # while true mosaic reverses that even need this rescue sit above it.
    tiling_peak_min: float = 0.25
    tiling_hp_sigma: float = 6.0
    tiling_band: tuple[float, float, float, float] = (0.06, 0.55, 0.94, 0.88)

    # Learned body-finish model decision band (see app/services/body_finish.py):
    # probability >= hi ⇒ foiled body, <= lo ⇒ matte body, between ⇒ fall back
    # to the legacy chroma/tiling/watermark chain.
    model_foil_hi: float = 0.60
    model_matte_lo: float = 0.40

    # Stricter model bar for naming Reverse when Holo is also a candidate.
    # Glossy holo-rare fronts false-positive every body-foil channel, so plain
    # model_foil_hi is not enough there. Calibrated by 5-fold held-out CV over
    # the full label set (2026-07-17: 70 holos / 246 reverses / 298 normals):
    # every held-out holo except one scores <= 0.80 (the exception, a dingy
    # sheen-bodied Noivern at 0.93, false-fires at ANY workable bar), and the
    # holo-FP count is identical anywhere in 0.80-0.90 — so the bar sits at
    # 0.85, a 0.05 margin above the holo cluster, recovering the 0.85-0.90
    # reverses (Box2-24 Steelix class, 0.887) that 0.90 forced to abstain.
    model_reverse_over_holo: float = 0.85

    # Artwork holo-bar stripes. Holofoil art windows scan as fine periodic
    # VERTICAL bars; a reverse's art window is plain print and never shows
    # them. Peak = max 1-D autocorrelation peak of the high-passed art band's
    # column profile on the raw scan. Measured on 169 estimated Box1-28
    # fronts: striped holo arts read 0.70-0.86, every reverse-called card
    # (132) at most 0.285. SV-era smooth holofoil does NOT produce bars, so a
    # low peak proves nothing — the signal only ever argues FOR Holo.
    art_stripe_min: float = 0.45
    art_stripe_hp_sigma: float = 2.0


DEFAULT_THRESHOLDS = FinishThresholds()


def estimation_enabled() -> bool:
    """Whether finish estimation is turned on.

    Reads the ``finish_estimation`` setting as JSON ``{"enabled": bool}``.
    Defaults to ``True`` when the setting is missing or malformed: the
    pattern stage was calibrated 2026-07-15 against the 15.2k-row labeled
    dataset (99.0% decided precision, wrong names were inventory label
    errors on spot check), so the estimator is on by default like condition
    estimation. Toggleable from the scanner watcher panel.
    """
    from app.db.settings_db import get_setting

    raw = get_setting("finish_estimation")
    if not raw:
        return True
    try:
        data = json.loads(raw)
        return bool(data.get("enabled", True))
    except (ValueError, TypeError, AttributeError):
        return True


def _aspect_ok(w: int, h: int) -> bool:
    if min(w, h) < 2:
        return False
    aspect = min(w, h) / max(w, h)
    return abs(aspect - POKEMON_CARD_ASPECT) <= ASPECT_TOLERANCE


def _resize_working(card_bgr: np.ndarray, thresholds: FinishThresholds) -> np.ndarray:
    h, w = card_bgr.shape[:2]
    if h <= thresholds.working_height:
        return card_bgr  # never upscale — foil grain doesn't survive resampling
    scale = thresholds.working_height / h
    new_w = max(1, round(w * scale))
    return cv2.resize(card_bgr, (new_w, thresholds.working_height), interpolation=cv2.INTER_AREA)


def _isolate_card(front_image: Image.Image, thresholds: FinishThresholds) -> tuple[np.ndarray, list[str]] | None:
    """Isolate the card and resize to working height.

    Prefers the contour extraction; on its identity-failure (or a non-card
    aspect) falls back to a border-inset crop and flags ``extraction_fallback``.
    Returns ``(card_bgr, flags)`` or ``None`` when no card-aspect crop is found.
    """
    extracted = extract_card_from_scan(front_image)
    # extract_card_from_scan returns the ORIGINAL object on failure (identity).
    if extracted is not front_image and _aspect_ok(*extracted.size):
        return _resize_working(pil_to_cv2(extracted), thresholds), []

    top, right, bottom, left = detect_card_border_insets(front_image)
    if any(v > 0 for v in (top, right, bottom, left)):
        w, h = front_image.size
        box = (round(left * w), round(top * h), round(w - right * w), round(h - bottom * h))
        crop = front_image.crop(box)
    else:
        crop = front_image

    if not _aspect_ok(*crop.size):
        return None
    return _resize_working(pil_to_cv2(crop), thresholds), ["extraction_fallback"]


def _region(card_bgr: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
    h, w = card_bgr.shape[:2]
    left, top, right, bottom = box
    x0, x1 = int(left * w), int(right * w)
    y0, y1 = int(top * h), int(bottom * h)
    return card_bgr[y0:y1, x0:x1]


@dataclass(frozen=True)
class _RegionStats:
    ab_noise: float  # median per-tile LAB a/b std (foil grain — primary signal)
    hue_dispersion: float  # median per-tile circular hue variance
    sat_variance: float  # median per-tile saturation std
    specular_frac: float  # mean per-tile specular-glint fraction
    mean_saturation: float  # region mean saturation (quality gate)


def _region_stats(region_bgr: np.ndarray, thresholds: FinishThresholds) -> _RegionStats:
    """Vectorized per-tile foil statistics for one region.

    Tiles the region into ``tile_size`` cells and, with NO python-level
    per-tile loops, computes each tile's LAB a/b chroma noise, circular hue
    variance, saturation std, and specular-glint fraction.  Aggregation is
    the MEDIAN across tiles: foil grain covers the whole region, while text
    glyphs and art edges inflate only a minority of tiles.
    """
    t = thresholds.tile_size
    h, w = region_bgr.shape[:2]
    ny, nx = h // t, w // t
    if ny == 0 or nx == 0:
        return _RegionStats(0.0, 0.0, 0.0, 0.0, 0.0)

    def blocks_of(img: np.ndarray) -> np.ndarray:
        # (ny*nx, tile_px, C) — pure reshape/transpose, no per-tile iteration.
        c = img.shape[2]
        return img[: ny * t, : nx * t].reshape(ny, t, nx, t, c).transpose(0, 2, 1, 3, 4).reshape(ny * nx, t * t, c)

    hsv = blocks_of(cv2.cvtColor(region_bgr, cv2.COLOR_BGR2HSV)).astype(np.float32)
    lab = blocks_of(cv2.cvtColor(region_bgr, cv2.COLOR_BGR2LAB)).astype(np.float32)

    hue = hsv[:, :, 0] * (np.pi / 90.0)  # OpenCV H 0-179 -> radians (H*2 deg)
    sat = hsv[:, :, 1] / 255.0
    val = hsv[:, :, 2]

    ab_noise_tiles = np.sqrt(lab[:, :, 1].std(axis=1) ** 2 + lab[:, :, 2].std(axis=1) ** 2)

    cos_mean = np.cos(hue).mean(axis=1)
    sin_mean = np.sin(hue).mean(axis=1)
    circ_var = 1.0 - np.sqrt(cos_mean**2 + sin_mean**2)

    sat_std = sat.std(axis=1)

    val_mean = val.mean(axis=1, keepdims=True)
    glint = (val > thresholds.specular_v) & (val > val_mean + thresholds.specular_margin)

    return _RegionStats(
        ab_noise=float(np.median(ab_noise_tiles)),
        hue_dispersion=float(np.median(circ_var)),
        sat_variance=float(np.median(sat_std)),
        specular_frac=float(glint.mean(axis=1).mean()),
        mean_saturation=float(sat.mean()),
    )


def _body_tiling_peak(front_image: Image.Image, thresholds: FinishThresholds) -> float:
    """Both-axes periodicity of the body band on the RAW scan (0..1).

    High-pass the luminance of the lower body band, collapse to a 1-D profile
    per axis, and take each axis's max normalized autocorrelation peak past
    the near-zero lags; return the MIN across axes. A repeating reverse-motif
    grid is periodic along both axes; text lines only vertically; marble/cloud
    prints in neither. Runs on the raw (un-resized) image — the motif pitch
    survives at any scan resolution the watcher produces.
    """
    gray = np.asarray(front_image.convert("L"), dtype=np.float32)
    h, w = gray.shape
    left, top, right, bottom = thresholds.tiling_band
    band = gray[int(top * h) : int(bottom * h), int(left * w) : int(right * w)]
    if band.size == 0:
        return 0.0
    band = band - cv2.GaussianBlur(band, (0, 0), thresholds.tiling_hp_sigma)
    peaks: list[float] = []
    for axis in (0, 1):
        prof = band.mean(axis=axis)
        prof = prof - prof.mean()
        n = prof.size
        if n < 32:
            return 0.0
        ac = np.correlate(prof, prof, mode="full")[n - 1 :]
        if ac[0] <= 0:
            return 0.0
        ac = ac / ac[0]
        lo_lag = int(0.01 * n) + 8
        hi_lag = int(0.5 * n)
        if hi_lag <= lo_lag:
            return 0.0
        peaks.append(float(ac[lo_lag:hi_lag].max()))
    return min(peaks)


def _art_stripe_peak(front_image: Image.Image, thresholds: FinishThresholds) -> float:
    """Column-profile periodicity of the artwork band on the RAW scan (0..1).

    Holofoil art windows produce fine periodic vertical bars under the
    scanner light; plain-print art (incl. every reverse variant's art) does
    not. High-pass the art-window luminance, collapse to a per-column
    profile, and return its max normalized autocorrelation peak. Runs on the
    raw (un-resized) image — the bar pitch is a few pixels and does not
    survive resampling.
    """
    gray = np.asarray(front_image.convert("L"), dtype=np.float32)
    h, w = gray.shape
    left, top, right, bottom = thresholds.artwork_region
    band = gray[int(top * h) : int(bottom * h), int(left * w) : int(right * w)]
    if band.size == 0:
        return 0.0
    band = band - cv2.GaussianBlur(band, (0, 0), thresholds.art_stripe_hp_sigma)
    prof = band.mean(axis=0)
    prof = prof - prof.mean()
    n = prof.size
    if n < 32:
        return 0.0
    ac = np.correlate(prof, prof, mode="full")[n - 1 :]
    if ac[0] <= 0:
        return 0.0
    ac = ac / ac[0]
    return float(ac[2 : n // 4].max())


def _watermark_rescue(front_image: Image.Image) -> bool:
    """True when a shape-NAMED giant watermark is printed on the card body.

    The learned shape model (ball / letter_r / energy_glyph) naming a shape
    means a real mirror-stamp watermark print — which only exists on
    reverse-family variants. Family detection alone is NOT enough (SV
    pinwheels fire giant_watermark on base cards); the named shape is the
    gate. Measured on 157 labeled Box5-27 fronts: rescues 8 reverses the
    chroma score missed (incl. ASC Marill/Raichu confidently mis-called
    Normal); the two true Normals report family=none. Known FP class: a holo
    Supporter whose art circles named a ball (1 of 25 matte bodies).
    """
    try:
        from app.services.pattern_estimation import analyze_pattern

        res = analyze_pattern(front_image)
        return bool(res and res.family == "giant_watermark" and res.watermark_shape)
    except Exception:
        return False


def _norm(x: float, lo: float, hi: float) -> float:
    if hi <= lo:
        return 0.0
    return float(np.clip((x - lo) / (hi - lo), 0.0, 1.0))


def _foil_score(stats: _RegionStats, thresholds: FinishThresholds) -> float:
    return float(
        np.clip(
            thresholds.w_ab * _norm(stats.ab_noise, thresholds.ab_noise_lo, thresholds.ab_noise_hi)
            + thresholds.w_sat * _norm(stats.sat_variance, thresholds.sat_std_lo, thresholds.sat_std_hi)
            + thresholds.w_hue * _norm(stats.hue_dispersion, thresholds.hue_disp_lo, thresholds.hue_disp_hi),
            0.0,
            1.0,
        )
    )


def _classify_candidates(candidates: list[str]) -> tuple[set[str], list[str]]:
    """Split candidate finishes into decidable base finishes and exotic reverses.

    Returns ``(emittable_base_finishes, exotic_reverse_finishes)``.  Only the
    three base finishes can be *named*; exotic reverse variants (ball / cosmos /
    mirror Reverse Holo) tell us the reverse family is possible but not which
    pattern.
    """
    emittable = {c for c in candidates if c in _BASE_DECIDABLE}
    exotic_reverses = [
        c for c in candidates if c not in _BASE_DECIDABLE and _base_finish_of(finish_to_key(c)) == "Reverse Holo"
    ]
    return emittable, exotic_reverses


def finish_to_key(finish: str) -> str:
    """Finish name -> variant key (local inverse of variant_key_to_finish)."""
    return re.sub(r"\bHolo\b(?!foil)", "Holofoil", finish).lower().replace(" ", "_").replace("-", "_")


def _resolve_pattern(
    front_image: Image.Image,
    exotic_reverses: list[str],
    holo_exotics: list[str],
    flags: list[str],
) -> str | None:
    """Name an exotic pattern finish from what is physically on the card.

    Maps the pattern detector's family/shape onto the card's OWN candidates
    (never invents a finish): a giant watermark names the energy-symbol /
    Team-Rocket / ball reverse (ASC assigns exactly one ball type per card, so
    a unique "Ball" candidate is the full answer); whole-card speckle names a
    Cosmos variant; straight-edged facets name Cracked Ice. Tiled ball motifs
    (BB/WF) are detected but NOT resolved — Poke-vs-Master needs the raw-scan
    M-crest test, which is future work. Returns None to keep the caller's
    abstain behavior.
    """
    # Local import: pattern_estimation reuses this module's CV primitives, so a
    # top-level import here would be circular.
    from app.services.pattern_estimation import analyze_pattern

    res = analyze_pattern(front_image)
    if res is None:
        return None

    def unique(pool: list[str], needle: str) -> str | None:
        matches = [f for f in pool if needle in f]
        return matches[0] if len(matches) == 1 else None

    winner: str | None = None
    if res.family == "giant_watermark":
        if res.watermark_shape == "energy_glyph":
            winner = unique(exotic_reverses, "Energy Symbol")
        elif res.watermark_shape == "letter_r":
            winner = unique(exotic_reverses, "Team Rocket")
        elif res.watermark_shape == "ball":
            winner = unique(exotic_reverses, "Ball")
    elif res.family == "speckle":
        winner = unique(exotic_reverses + holo_exotics, "Cosmos")
    elif res.family == "facet":
        winner = unique(exotic_reverses + holo_exotics, "Cracked Ice")

    if winner is not None:
        flags.append(f"pattern_matched:{res.family}")
    return winner


def estimate_finish(
    front_image: Image.Image,
    candidate_finishes: list[str],
    thresholds: FinishThresholds = DEFAULT_THRESHOLDS,
    game: str = "pokemon",
) -> FinishEstimate | None:
    """Estimate a card's finish (Normal / Reverse Holo / Holo) from a FRONT scan.

    ``candidate_finishes`` is the card's possible finishes (from
    :func:`get_available_finishes`).  Returns a :class:`FinishEstimate`
    (suggest-only) or ``None`` when there is nothing to decide (fewer than two
    candidates), the scan is unusable (no colorful artwork), the winning
    signature is too ambiguous, or only un-nameable exotic reverses remain.
    Never raises.

    ``game`` gates the estimator like :func:`estimate_condition` does.  Magic
    candidates (Non-Foil / Foil / Etched) are none of the three decidable base
    finishes and match no pattern needle, so every stage below already abstains
    -- but only after a full card isolation, body-finish model and pattern pass
    per scan.  Magic foil is read from the collector line (the star) and the
    Scryfall printing, never guessed from chroma.
    """
    if game != "pokemon":
        return None
    try:
        candidates = list(dict.fromkeys(candidate_finishes or []))
        if len(candidates) < 2:
            return None

        isolated = _isolate_card(front_image, thresholds)
        if isolated is None:
            return None
        card_bgr, flags = isolated

        art_stats = _region_stats(_region(card_bgr, thresholds.artwork_region), thresholds)
        body_stats = _region_stats(_region(card_bgr, thresholds.body_region), thresholds)

        # No colorful illustration -> not a usable card front (blank / garbage).
        if art_stats.mean_saturation < thresholds.min_artwork_saturation:
            return None
        if art_stats.mean_saturation < thresholds.low_quality_saturation:
            flags.append("low_quality")

        a = _foil_score(art_stats, thresholds)  # artwork foil (metrics/calibration only)
        b = _foil_score(body_stats, thresholds)  # body foil — the decision signal

        emittable, exotic_reverses = _classify_candidates(candidates)
        if exotic_reverses:
            flags.append("reverse_family")

        non_reverse = [f for f in emittable if f != "Reverse Holo"]
        reverse_possible = "Reverse Holo" in emittable or bool(exotic_reverses)

        # The decision rests on body foil ONLY: artwork texture stats cannot
        # separate holo foil from a busy illustration, so Normal-vs-Holo
        # questions always abstain.
        body_high = b >= thresholds.body_foil_high
        margin = abs(b - thresholds.body_foil_high)
        rescue_confidence: float | None = None

        # PRIMARY: learned body-finish classifier (foiled vs matte body).
        # Chroma stats measurably fail on modern silver mosaic / mandala /
        # smooth prismatic reverses; the model reads physical sheen. The
        # legacy chroma chain below remains the fallback when no model file
        # is installed or the model itself is unsure.
        from app.services.body_finish import body_foil_prob

        model_p = body_foil_prob(front_image)
        model_decided = model_p is not None and (
            model_p >= thresholds.model_foil_hi or model_p <= thresholds.model_matte_lo
        )
        if model_decided:
            body_high = model_p >= thresholds.model_foil_hi
            flags.append("body_model")
            rescue_confidence = float(np.clip(200.0 * abs(model_p - 0.5), 5.0, 100.0))
            # A confident matte verdict is FINAL. Grid tiling used to outrank
            # it, but Prismatic-Evolutions trainer bodies print a periodic
            # grid that reaches 0.44-0.47 (user-confirmed normal Ciphermaniac
            # pair, 2026-07-16) — far above any workable bar — and after the
            # tcg_confirmed retrain no labeled reverse both reads confident-
            # matte AND tiles above the bar, so the override rescued nothing.
            # The watermark detector never got this power either (ball-fires
            # on art circles, Garchomp/Bede class).
        elif model_p is not None and model_p < thresholds.model_foil_hi and b >= thresholds.body_foil_high:
            # Legacy chroma reads foiled but the model does not corroborate:
            # measured conflict signature of busy-print bodies (VIV Charizard
            # class). Only precise tiling evidence may still decide reverse.
            if reverse_possible and _body_tiling_peak(front_image, thresholds) >= thresholds.tiling_peak_min:
                body_high = True
                flags.append("pattern_over_model")
            else:
                return None
        elif margin < thresholds.decision_margin:
            # Chroma dead zone. Modern silver-mosaic reverses land here (their
            # foil is luminance texture, not chroma noise); a both-axes
            # periodicity peak on the raw body band identifies them, and a
            # shape-named giant watermark catches the mirror-stamp styles.
            if not reverse_possible:
                return None
            peak = _body_tiling_peak(front_image, thresholds)
            if peak >= thresholds.tiling_peak_min:
                body_high = True
                flags.append("tiling_rescue")
                rescue_confidence = float(np.clip(100.0 * (peak - thresholds.tiling_peak_min) / 0.20, 5.0, 100.0))
            elif _watermark_rescue(front_image):
                body_high = True
                flags.append("watermark_rescue")
                rescue_confidence = 30.0
            else:
                return None
        # Exotic HOLO-family variants (Cosmos Holo, Cracked Ice Holo, ...) are
        # neither base-emittable nor reverse-family; the pattern stage can name
        # them when their motif is physically on the card.
        holo_exotics = [f for f in candidates if f not in emittable and f not in exotic_reverses]
        if body_high and "Holo" in emittable:
            # Glossy holo-rare fronts false-positive the ORDINARY body-foil
            # channels (chroma reads the busy print as grain, the tiling grid
            # fires on SV textured bodies at 0.20-0.23, the watermark detector
            # ball-fires on art circles, and the pre-retrain model read varnish
            # as sheen — Box1-28, 10/10 user-checked Reverse calls were wrong).
            # So picking Reverse over Holo takes either striped holofoil art
            # (names Holo outright), a model verdict clearing the STRICTER
            # model_reverse_over_holo bar (retrained on the vision-audited
            # Box1-28 rares), or a physically-named exotic pattern; otherwise
            # abstain.
            stripe = _art_stripe_peak(front_image, thresholds)
            if stripe >= thresholds.art_stripe_min:
                winner = "Holo"
                flags.append("art_stripes_holo")
                rescue_confidence = float(np.clip(100.0 * (stripe - thresholds.art_stripe_min) / 0.30, 5.0, 100.0))
            elif model_p is not None and model_p >= thresholds.model_reverse_over_holo and "Reverse Holo" in emittable:
                winner = "Reverse Holo"
                flags.append("body_model_strong")
                rescue_confidence = float(np.clip(200.0 * (model_p - 0.5), 5.0, 100.0))
                if exotic_reverses or holo_exotics:
                    resolved = _resolve_pattern(front_image, exotic_reverses, holo_exotics, flags)
                    if resolved is not None:
                        winner = resolved
                    else:
                        flags.append("pattern_undecided")
            else:
                winner = _resolve_pattern(front_image, exotic_reverses, holo_exotics, flags)
                if winner is None:
                    return None
                rescue_confidence = 30.0
        elif body_high:
            if "Reverse Holo" not in emittable:
                # Foiled body but no nameable reverse candidate. A whole-card
                # pattern (cosmos speckle / cracked-ice facets) can still name
                # an exotic holo variant; otherwise never guess.
                winner = _resolve_pattern(front_image, exotic_reverses, holo_exotics, flags)
                if winner is None:
                    return None
            else:
                winner = "Reverse Holo"
                if exotic_reverses or holo_exotics:
                    resolved = _resolve_pattern(front_image, exotic_reverses, holo_exotics, flags)
                    if resolved is not None:
                        winner = resolved
                    else:
                        flags.append("pattern_undecided")
        else:
            if not reverse_possible or len(non_reverse) != 1:
                # Either a Normal-vs-Holo call (artwork-based, unreliable) or
                # nothing left to decide.
                return None
            if model_p is not None and model_p > thresholds.model_matte_lo:
                # Chroma reads matte but the PRIMARY model sits in its dead
                # zone, refusing to corroborate. Measured on Box1-28: this
                # signature covers both a subtle MEW-mosaic reverse (#96, would
                # be named Normal) and a glossy holo rare (#74, would be named
                # Holo) — indistinguishable here, so naming either is a guess.
                return None
            winner = non_reverse[0]
            if exotic_reverses or holo_exotics:
                # Confidently-low body foil would decide Normal — but a
                # mirror-stamp watermark whose SHAPE names one of the exotic
                # candidates is physically printed on the card, and that print
                # only exists on the foiled variant (ASC Marill/Raichu class:
                # matte-reading chroma, obvious stamp). The unique-candidate
                # match inside _resolve_pattern absorbs watermark FPs.
                named = _resolve_pattern(front_image, exotic_reverses, holo_exotics, flags)
                if named is not None:
                    winner = named
                    flags.append("watermark_override")
                    rescue_confidence = 30.0

        scores = {f: (b if f == "Reverse Holo" else 1.0 - b) for f in emittable}
        if winner not in scores:
            # Pattern-named exotic: its evidence is the foiled body, same as Reverse.
            scores[winner] = b
        if rescue_confidence is not None:
            confidence = rescue_confidence
        else:
            confidence = float(np.clip(100.0 * margin / thresholds.conf_scale, 0.0, 100.0))
        metrics = FinishMetrics(
            body_foil=round(b, 4),
            artwork_foil=round(a, 4),
            body_hue_dispersion=round(body_stats.hue_dispersion, 4),
            artwork_hue_dispersion=round(art_stats.hue_dispersion, 4),
            specular_frac=round(max(body_stats.specular_frac, art_stats.specular_frac), 4),
        )
        return FinishEstimate(
            finish=winner,
            confidence=round(confidence, 2),
            candidates=candidates,
            scores={k: round(float(v), 4) for k, v in scores.items()},
            metrics=metrics,
            flags=flags,
            version=2,
        )
    except Exception:
        # Suggest-only: never raise into callers.
        logger.warning("finish estimation failed", exc_info=True)
        return None
