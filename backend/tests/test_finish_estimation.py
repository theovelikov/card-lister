"""Tests for app.services.finish_estimation — CV card-finish estimator.

Pure PIL/numpy/cv2, no DB (the one DB-touching function, ``estimation_enabled``,
is exercised by monkeypatching ``get_setting``).  Synthetic card FRONTS model
the CV signature that actually separates finishes: holofoil is per-pixel
*rainbow speckle* (hue scatters wildly inside any small tile) while a printed
illustration is locally smooth (neighboring pixels share a hue) even when
globally colorful.  Matte regions are low-frequency colorful gradients; foiled
regions are per-pixel random high-saturation hue noise.  Foil is injected into
the artwork window (-> Holo), the body/text probe below it (-> Reverse Holo),
both (ambiguous -> abstain), or neither (-> Normal).
"""

import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Import inventory_db before settings_db: the two form a circular import that
# only resolves cleanly when inventory_db initializes first (the order the app
# uses). The estimation_enabled tests touch settings_db.
import pytest as _pytest


@_pytest.fixture(autouse=True)
def _no_body_model(monkeypatch):
    """Keep these tests hermetic: synthetic fixtures must exercise the legacy
    chroma/pattern paths, not whatever learned model file happens to be
    installed in data/."""
    monkeypatch.setattr("app.services.body_finish.body_foil_prob", lambda img: None)


import app.db.inventory_db  # noqa: F401
import app.db.settings_db as settings_db
from app.models.card import Card, CardPrice, CardPrices
from app.services.finish_estimation import (
    DEFAULT_THRESHOLDS,
    estimate_finish,
    estimation_enabled,
    get_available_finishes,
)

BED = (215, 218, 222)  # light scan bed

# Card-crop probe fractions the estimator uses (kept in sync with FinishThresholds).
_ARTWORK = DEFAULT_THRESHOLDS.artwork_region
_BODY = DEFAULT_THRESHOLDS.body_region

TRIPLE = ["Normal", "Reverse Holo", "Holo"]


def _low_freq_color(h: int, w: int, rng: np.random.Generator, blocks=(4, 6)) -> np.ndarray:
    """A locally-smooth but globally colorful, high-saturation BGR field.

    Upscaling a tiny random-hue block grid with cubic interpolation makes hue
    vary slowly across the region — within any 16px tile the hue is nearly
    constant (low circular variance), the matte signature.
    """
    small = np.zeros((blocks[0], blocks[1], 3), dtype=np.uint8)
    small[..., 0] = rng.integers(0, 180, size=blocks)  # hue
    small[..., 1] = rng.integers(170, 256, size=blocks)  # high saturation
    small[..., 2] = rng.integers(110, 220, size=blocks)  # value below specular clip
    bgr_small = cv2.cvtColor(small, cv2.COLOR_HSV2BGR)
    big = cv2.resize(bgr_small, (w, h), interpolation=cv2.INTER_CUBIC)
    return big.astype(np.float32)


def _foil_fill(h: int, w: int, rng: np.random.Generator) -> np.ndarray:
    """Per-pixel random-hue high-saturation speckle with bright glints (foil)."""
    hsv = np.zeros((h, w, 3), dtype=np.uint8)
    hsv[..., 0] = rng.integers(0, 180, size=(h, w))  # random hue per pixel
    hsv[..., 1] = rng.integers(150, 256, size=(h, w))  # high saturation
    hsv[..., 2] = rng.integers(120, 256, size=(h, w))  # bright, some near-clip -> glints
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR).astype(np.float32)


def _fill_region(card: np.ndarray, box, patch_fn, rng) -> None:
    ch, cw = card.shape[:2]
    left, top, right, bottom = box
    x0, x1 = int(left * cw), int(right * cw)
    y0, y1 = int(top * ch), int(bottom * ch)
    card[y0:y1, x0:x1] = patch_fn(y1 - y0, x1 - x0, rng)


def _make_card_front(w=620, h=860, foil_regions=(), seed=7) -> Image.Image:
    """Synthetic card front: colorful matte gradient card over a light bed, with
    optional per-pixel foil speckle injected into the given probe regions."""
    rng = np.random.default_rng(seed)
    canvas = np.array(BED, dtype=np.float32) * np.ones((h, w, 3), dtype=np.float32)
    mx, my = int(0.05 * w), int(0.05 * h)
    cw, ch = w - 2 * mx, h - 2 * my

    card = _low_freq_color(ch, cw, rng)
    for box in foil_regions:
        _fill_region(card, box, _foil_fill, rng)

    canvas[my : my + ch, mx : mx + cw] = np.clip(card, 0, 255)
    canvas += np.random.default_rng(seed + 1).normal(0.0, 1.0, canvas.shape)
    return Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8), "RGB")


# ---------------------------------------------------------------------------
# Core decision
# ---------------------------------------------------------------------------


class TestFinishDecision:
    def test_matte_front_is_normal(self):
        # Body-foil decision: matte body + {Normal, Reverse Holo} -> Normal.
        est = estimate_finish(_make_card_front(), ["Normal", "Reverse Holo"])
        assert est is not None
        assert est.finish == "Normal"
        assert est.metrics.body_foil < 0.2
        assert est.confidence > 0

    def test_matte_triple_abstains(self):
        # Body matte with a triple candidate set leaves Normal-vs-Holo — an
        # artwork-based call the estimator deliberately refuses to make.
        assert estimate_finish(_make_card_front(), TRIPLE) is None

    def test_body_foil_is_reverse_holo(self):
        est = estimate_finish(_make_card_front(foil_regions=(_BODY,)), ["Normal", "Reverse Holo"])
        assert est is not None
        assert est.finish == "Reverse Holo"
        assert est.metrics.body_foil > est.metrics.artwork_foil

    def test_body_foil_reverse_with_triple_candidates(self):
        # Chroma-only body-foil evidence with a live Holo candidate is the
        # measured marble-print false-RH signature (VIV Charizard / CRZ
        # holo-rare class): without model or tiling corroboration the
        # estimator now abstains instead of guessing Reverse.
        est = estimate_finish(_make_card_front(foil_regions=(_BODY,)), TRIPLE)
        assert est is None

    def test_normal_vs_holo_abstains(self):
        # Artwork texture cannot separate holo foil from busy art — any
        # Normal-vs-Holo decision abstains, foiled artwork or not.
        assert estimate_finish(_make_card_front(foil_regions=(_ARTWORK,)), ["Normal", "Holo"]) is None
        assert estimate_finish(_make_card_front(foil_regions=(_ARTWORK,)), TRIPLE) is None

    def test_holo_via_matte_body_against_reverse(self):
        # {Holo, Reverse Holo} IS decidable on body foil: matte body -> Holo.
        est = estimate_finish(_make_card_front(foil_regions=(_ARTWORK,)), ["Holo", "Reverse Holo"])
        assert est is not None
        assert est.finish == "Holo"

    def test_confidence_scales_with_margin(self):
        est = estimate_finish(_make_card_front(), ["Normal", "Reverse Holo"])
        assert est is not None
        assert 0.0 <= est.confidence <= 100.0
        # A clean matte card should be a confident Normal.
        assert est.confidence > 40.0


# ---------------------------------------------------------------------------
# Abstention
# ---------------------------------------------------------------------------


class TestAbstain:
    def test_singleton_candidate_returns_none(self):
        assert estimate_finish(_make_card_front(foil_regions=(_ARTWORK,)), ["Holo"]) is None

    def test_empty_candidates_returns_none(self):
        assert estimate_finish(_make_card_front(), []) is None

    def test_both_foiled_is_reverse(self):
        # Foil across artwork AND body is the reverse-family signature (holo
        # foil never covers the text box) -> Reverse Holo when emittable.
        # With a Holo candidate present, chroma-only evidence needs
        # corroboration (marble-print guard) -> abstain; without a Holo
        # candidate the Reverse call stands.
        assert estimate_finish(_make_card_front(foil_regions=(_ARTWORK, _BODY)), TRIPLE) is None
        est = estimate_finish(_make_card_front(foil_regions=(_ARTWORK, _BODY)), ["Normal", "Reverse Holo"])
        assert est is not None
        assert est.finish == "Reverse Holo"

    def test_garbage_returns_none(self):
        garbage = Image.new("RGB", (620, 860), (30, 30, 30))
        assert estimate_finish(garbage, TRIPLE) is None

    def test_non_pokemon_game_returns_none(self):
        # Magic candidates (Non-Foil / Foil / Etched) are none of the decidable
        # base finishes, so the estimator already abstained -- but only after a
        # full isolation + model + pattern pass on every scan. The gate skips it.
        front = _make_card_front(foil_regions=(_ARTWORK, _BODY))
        assert estimate_finish(front, ["Normal", "Reverse Holo"]) is not None
        assert estimate_finish(front, ["Non-Foil", "Foil", "Etched"], game="mtg") is None

    def test_reverse_card_without_reverse_candidate_abstains(self):
        # Body-foiled (reverse) but candidates offer only Normal/Holo -> the
        # reverse signature dominates a label we cannot emit -> abstain.
        est = estimate_finish(_make_card_front(foil_regions=(_BODY,)), ["Normal", "Holo"])
        assert est is None


# ---------------------------------------------------------------------------
# Exotic reverse family
# ---------------------------------------------------------------------------


def _stub_pattern(monkeypatch, family, shape=None):
    """Make the pattern stage report a fixed family/shape (hermetic — no CV,
    no trained model)."""
    import app.services.pattern_estimation as pe

    class _Res:
        pass

    res = _Res()
    res.family = family
    res.watermark_shape = shape
    res.topology = "body_only"
    res.metrics = {}
    res.flags = []
    monkeypatch.setattr(pe, "analyze_pattern", lambda img, thresholds=None: res)


class TestPatternResolution:
    ASC = ["Normal", "Reverse Holo", "Energy Symbol Reverse Holo", "Dusk Ball Reverse Holo"]

    def test_ball_watermark_names_unique_ball_candidate(self, monkeypatch):
        _stub_pattern(monkeypatch, "giant_watermark", "ball")
        est = estimate_finish(_make_card_front(foil_regions=(_BODY,)), self.ASC)
        assert est is not None
        assert est.finish == "Dusk Ball Reverse Holo"
        assert "pattern_matched:giant_watermark" in est.flags
        assert est.finish in est.scores

    def test_energy_glyph_names_energy_symbol(self, monkeypatch):
        _stub_pattern(monkeypatch, "giant_watermark", "energy_glyph")
        est = estimate_finish(_make_card_front(foil_regions=(_BODY,)), self.ASC)
        assert est is not None
        assert est.finish == "Energy Symbol Reverse Holo"

    def test_letter_r_names_team_rocket(self, monkeypatch):
        _stub_pattern(monkeypatch, "giant_watermark", "letter_r")
        est = estimate_finish(
            _make_card_front(foil_regions=(_BODY,)),
            ["Normal", "Reverse Holo", "Team Rocket Reverse Holo"],
        )
        assert est is not None
        assert est.finish == "Team Rocket Reverse Holo"

    def test_two_ball_candidates_abstain_to_plain_reverse(self, monkeypatch):
        # PRE/BB-WF: both Poke and Master Ball priced -> "ball" is ambiguous.
        _stub_pattern(monkeypatch, "giant_watermark", "ball")
        est = estimate_finish(
            _make_card_front(foil_regions=(_BODY,)),
            ["Normal", "Reverse Holo", "Poke Ball Holo", "Master Ball Holo"],
        )
        assert est is not None
        assert est.finish == "Reverse Holo"
        assert "pattern_undecided" in est.flags

    def test_speckle_names_cosmos_without_plain_reverse(self, monkeypatch):
        # Promo card: body foiled, no Reverse Holo candidate at all — cosmos
        # rescues what used to be a hard abstain.
        _stub_pattern(monkeypatch, "speckle")
        est = estimate_finish(
            _make_card_front(foil_regions=(_ARTWORK, _BODY)),
            ["Holo", "Cosmos Holo"],
        )
        assert est is not None
        assert est.finish == "Cosmos Holo"

    def test_facet_names_cracked_ice(self, monkeypatch):
        _stub_pattern(monkeypatch, "facet")
        est = estimate_finish(
            _make_card_front(foil_regions=(_ARTWORK, _BODY)),
            ["Holo", "Cracked Ice Holo"],
        )
        assert est is not None
        assert est.finish == "Cracked Ice Holo"

    def test_none_family_keeps_pattern_undecided(self, monkeypatch):
        _stub_pattern(monkeypatch, "none")
        est = estimate_finish(_make_card_front(foil_regions=(_BODY,)), self.ASC)
        assert est is not None
        assert est.finish == "Reverse Holo"
        assert "pattern_undecided" in est.flags


class TestReverseFamily:
    def test_plain_reverse_wins_with_pattern_undecided(self):
        est = estimate_finish(
            _make_card_front(foil_regions=(_BODY,)),
            ["Normal", "Reverse Holo", "Poke Ball Reverse Holo"],
        )
        assert est is not None
        assert est.finish == "Reverse Holo"
        assert "reverse_family" in est.flags
        assert "pattern_undecided" in est.flags

    def test_exotic_only_reverse_abstains(self):
        # Body-foiled with only an exotic reverse (no plain Reverse Holo) -> we
        # cannot name the ball pattern -> abstain.
        est = estimate_finish(
            _make_card_front(foil_regions=(_BODY,)),
            ["Normal", "Poke Ball Reverse Holo"],
        )
        assert est is None

    def test_exotic_reverse_present_but_matte_is_normal(self):
        # Matte card: even with an exotic reverse candidate we confidently pick
        # Normal (no reverse foiling detected).
        est = estimate_finish(
            _make_card_front(),
            ["Normal", "Poke Ball Reverse Holo"],
        )
        assert est is not None
        assert est.finish == "Normal"
        assert "reverse_family" in est.flags


# ---------------------------------------------------------------------------
# get_available_finishes — port of frontend getAvailableFinishes
# ---------------------------------------------------------------------------


def _card(**kw) -> Card:
    base = dict(id="c1", name="Pikachu", number="25", set_id="base1", set_name="Base Set")
    base.update(kw)
    return Card(**base)


class TestGetAvailableFinishes:
    def test_none_card_is_base_finishes(self):
        assert get_available_finishes(None) == ["Holo", "Reverse Holo", "Normal"]

    def test_common_no_prices_normal_and_reverse(self):
        assert get_available_finishes(_card(rarity="Common")) == ["Normal", "Reverse Holo"]

    def test_uncommon_no_prices_normal_and_reverse(self):
        assert get_available_finishes(_card(rarity="Uncommon")) == ["Normal", "Reverse Holo"]

    def test_holo_rare_no_prices(self):
        assert get_available_finishes(_card(rarity="Rare Holo")) == ["Holo", "Reverse Holo"]

    def test_ultra_rare_is_holo_only(self):
        assert get_available_finishes(_card(rarity="Ultra Rare")) == ["Holo"]

    def test_secret_rare_is_holo_only(self):
        assert get_available_finishes(_card(rarity="Rare Secret")) == ["Holo"]

    def test_unknown_rarity_is_base_finishes(self):
        assert get_available_finishes(_card(rarity="Promo")) == ["Holo", "Reverse Holo", "Normal"]

    def test_priced_variants_filtered_by_rarity(self):
        prices = CardPrices(normal=CardPrice(market=1.0), reverse_holofoil=CardPrice(market=2.0))
        got = get_available_finishes(_card(rarity="Common", tcgplayer_prices=prices))
        assert got == ["Reverse Holo", "Normal"]

    def test_exotic_variant_appended(self):
        prices = CardPrices(
            reverse_holofoil=CardPrice(market=2.0),
            poke_ball_reverse_holofoil=CardPrice(market=9.0),
        )
        got = get_available_finishes(_card(rarity="Common", tcgplayer_prices=prices))
        assert "Poke Ball Reverse Holo" in got
        assert got[-1] == "Poke Ball Reverse Holo"  # variants appended after standard

    def test_holofoil_priced_beats_rarity_allow(self):
        # A "Common"-rarity card that actually has a holofoil price surfaces Holo
        # even though rarity alone would not allow it (standard fallback branch).
        prices = CardPrices(holofoil=CardPrice(market=5.0))
        got = get_available_finishes(_card(rarity="Common", tcgplayer_prices=prices))
        assert got == ["Holo"]

    def test_energy_merges_allowed(self):
        prices = CardPrices(holofoil=CardPrice(market=5.0))
        got = get_available_finishes(_card(rarity="Common", supertype="Energy", tcgplayer_prices=prices))
        # Energy merges rarity-allowed finishes in with the priced ones.
        assert "Holo" in got
        assert "Normal" in got and "Reverse Holo" in got

    def test_mtg_finishes_from_prices(self):
        prices = CardPrices(normal=CardPrice(market=1.0), foil=CardPrice(market=3.0))
        got = get_available_finishes(_card(game="mtg", tcgplayer_prices=prices))
        assert got == ["Non-Foil", "Foil"]

    def test_mtg_finishes_from_printings(self):
        got = get_available_finishes(_card(game="mtg", finishes=["nonfoil", "etched"]))
        assert got == ["Non-Foil", "Etched"]


# ---------------------------------------------------------------------------
# estimation_enabled
# ---------------------------------------------------------------------------


class TestEstimationEnabled:
    def test_missing_defaults_true(self, monkeypatch):
        # Default ON since the 2026-07-15 pattern-stage calibration.
        monkeypatch.setattr(settings_db, "get_setting", lambda k: None)
        assert estimation_enabled() is True

    def test_enabled_flag(self, monkeypatch):
        monkeypatch.setattr(settings_db, "get_setting", lambda k: '{"enabled": true}')
        assert estimation_enabled() is True

    def test_disabled_flag(self, monkeypatch):
        monkeypatch.setattr(settings_db, "get_setting", lambda k: '{"enabled": false}')
        assert estimation_enabled() is False

    def test_malformed_defaults_true(self, monkeypatch):
        monkeypatch.setattr(settings_db, "get_setting", lambda k: "garbage")
        assert estimation_enabled() is True


# ---------------------------------------------------------------------------
# Serialization shape (for the frontend)
# ---------------------------------------------------------------------------


class TestSerialization:
    def test_estimate_json_shape(self):
        est = estimate_finish(_make_card_front(foil_regions=(_BODY,)), ["Normal", "Reverse Holo"])
        assert est is not None
        data = est.model_dump(mode="json")
        assert set(data) == {"finish", "confidence", "candidates", "scores", "metrics", "flags", "version"}
        assert set(data["metrics"]) == {
            "body_foil",
            "artwork_foil",
            "body_hue_dispersion",
            "artwork_hue_dispersion",
            "specular_frac",
        }
        assert data["finish"] in ("Normal", "Reverse Holo")
        assert isinstance(data["candidates"], list)
        assert isinstance(data["scores"], dict)
