"""Tests for app.services.identification.energy_symbol.

These exercise the symbol-shape basic-energy discriminator that fixes
galaxy-foil energies (e.g. Crown Zenith Metal Energy) being misread as the
wrong type by color-based reranking.
"""

from __future__ import annotations

import pytest
from PIL import Image

from app.services.identification.energy_symbol import (
    _IMAGES_DIR,
    _ref_symbol_phash,
    _symbol_phash,
    rerank_energy_by_symbol,
)
from app.services.identification.hashing import StrategyResult
from tests.conftest import SCANS_DIR

# Crown Zenith galaxy-foil basic energies, one per type.
GALAXY_ENERGIES = {
    "swsh12pt5-152": "grass",
    "swsh12pt5-153": "fire",
    "swsh12pt5-154": "water",
    "swsh12pt5-155": "lightning",
    "swsh12pt5-156": "psychic",
    "swsh12pt5-157": "fighting",
    "swsh12pt5-158": "darkness",
    "swsh12pt5-159": "metal",
}

FIXTURE = "metal_energy_galaxy.png"
METAL_ID = "swsh12pt5-159"
WRONG_LIGHTNING_ID = "swsh7-235"


def _refs_available(*card_ids: str) -> bool:
    return all((_IMAGES_DIR / f"{cid}.png").exists() for cid in card_ids)


def _sr(card_id: str, dist: float) -> StrategyResult:
    return StrategyResult(card_id, dist, int(dist), {"phash": 0})


def _fixture_image() -> Image.Image:
    return Image.open(SCANS_DIR / FIXTURE).convert("RGB")


def test_symbol_phash_returns_hash():
    h = _symbol_phash(_fixture_image())
    # 16x16 hash → 256 bits.
    assert len(str(h)) == 64


@pytest.mark.skipif(
    not (SCANS_DIR / FIXTURE).exists() or not _refs_available(*GALAXY_ENERGIES),
    reason="fixture or galaxy energy reference images not cached",
)
def test_metal_symbol_is_nearest_reference():
    """The fixture's symbol matches the Metal reference best, by a clear margin."""
    query = _symbol_phash(_fixture_image())
    dists = {cid: query - _ref_symbol_phash(cid) for cid in GALAXY_ENERGIES}
    ranked = sorted(dists.items(), key=lambda kv: kv[1])
    assert ranked[0][0] == METAL_ID, f"nearest was {ranked[0]}, all={ranked}"
    # Clear separation over the next (different) type.
    assert ranked[1][1] - ranked[0][1] >= 16


@pytest.mark.skipif(
    not (SCANS_DIR / FIXTURE).exists() or not _refs_available(METAL_ID, WRONG_LIGHTNING_ID),
    reason="fixture or reference images not cached",
)
def test_rerank_promotes_metal_over_wrong_lightning():
    """A scored list topped by the wrong Lightning card gets Metal promoted to #1."""
    scored = [
        _sr(WRONG_LIGHTNING_ID, 20.0),
        _sr("zsv10pt5-172", 16.0),  # non-energy noise
        _sr(METAL_ID, 20.0),
    ]
    names = {
        WRONG_LIGHTNING_ID: "Lightning Energy",
        "zsv10pt5-172": "Zekrom ex",
        METAL_ID: "Metal Energy",
    }
    reranked = rerank_energy_by_symbol(_fixture_image(), scored, names)
    assert reranked is not None
    assert reranked[0].card_id == METAL_ID


def test_rerank_returns_none_with_too_few_energy_candidates():
    """No reranking when there aren't enough energy candidates."""
    scored = [_sr("zsv10pt5-172", 16.0), _sr("rsv10pt5-124", 16.0)]
    names = {"zsv10pt5-172": "Zekrom ex", "rsv10pt5-124": "Gothita"}
    assert rerank_energy_by_symbol(_fixture_image(), scored, names) is None


def test_ref_symbol_phash_missing_returns_none():
    assert _ref_symbol_phash("does-not-exist-xyz") is None
