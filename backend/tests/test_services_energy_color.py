"""Tests for app.services.identification.energy_color."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from app.services.identification.energy_color import (
    _card_energy_type,
    _detect_energy_type_from_color,
    _dominant_hue,
    _hue_matches_type,
    rerank_energy_by_color,
)
from app.services.identification.hashing import StrategyResult

# ---------- _card_energy_type ----------


def test_card_energy_type_fire():
    assert _card_energy_type("Fire Energy") == "fire"


def test_card_energy_type_water():
    assert _card_energy_type("Water Energy") == "water"


def test_card_energy_type_grass():
    assert _card_energy_type("Grass Energy") == "grass"


def test_card_energy_type_lightning():
    assert _card_energy_type("Lightning Energy") == "lightning"


def test_card_energy_type_psychic():
    assert _card_energy_type("Psychic Energy") == "psychic"


def test_card_energy_type_darkness():
    assert _card_energy_type("Darkness Energy") == "darkness"
    assert _card_energy_type("Dark Energy") == "darkness"


def test_card_energy_type_metal():
    assert _card_energy_type("Metal Energy") == "metal"
    assert _card_energy_type("Steel Energy") == "metal"


def test_card_energy_type_fairy():
    assert _card_energy_type("Fairy Energy") == "fairy"


def test_card_energy_type_dragon():
    assert _card_energy_type("Dragon Energy") == "dragon"


def test_card_energy_type_non_energy():
    assert _card_energy_type("Pikachu") is None
    assert _card_energy_type("Charizard ex") is None


def test_card_energy_type_case_insensitive():
    assert _card_energy_type("fire energy") == "fire"
    assert _card_energy_type("WATER ENERGY") == "water"


# ---------- _hue_matches_type ----------


def test_hue_matches_fire():
    """Fire hue range is (0,12) and (168,180)."""
    assert _hue_matches_type(5.0, 100.0, 150.0, "fire") is True
    assert _hue_matches_type(175.0, 100.0, 150.0, "fire") is True
    assert _hue_matches_type(90.0, 100.0, 150.0, "fire") is False


def test_hue_matches_water():
    """Water hue range is (85, 130)."""
    assert _hue_matches_type(100.0, 100.0, 150.0, "water") is True
    assert _hue_matches_type(5.0, 100.0, 150.0, "water") is False


def test_hue_matches_grass():
    """Grass hue range is (35, 80)."""
    assert _hue_matches_type(60.0, 100.0, 150.0, "grass") is True
    assert _hue_matches_type(120.0, 100.0, 150.0, "grass") is False


def test_hue_matches_darkness_achromatic():
    """Darkness = low sat + low val."""
    assert _hue_matches_type(0.0, 30.0, 80.0, "darkness") is True
    assert _hue_matches_type(0.0, 100.0, 80.0, "darkness") is False  # high sat


def test_hue_matches_darkness_teal():
    """Darkness cards with teal backgrounds should still match darkness."""
    assert _hue_matches_type(105.0, 75.0, 150.0, "darkness") is True


def test_hue_matches_darkness_rejects_bright_chromatic():
    """A very bright blue card should not match darkness."""
    assert _hue_matches_type(100.0, 120.0, 180.0, "darkness") is False


def test_hue_matches_metal_achromatic():
    """Metal = low sat + high val."""
    assert _hue_matches_type(0.0, 30.0, 150.0, "metal") is True
    assert _hue_matches_type(0.0, 100.0, 150.0, "metal") is False  # high sat


def test_hue_matches_fairy():
    """Fairy hue range is (155, 172)."""
    assert _hue_matches_type(165.0, 150.0, 200.0, "fairy") is True
    assert _hue_matches_type(155.0, 150.0, 200.0, "fairy") is True
    assert _hue_matches_type(172.0, 150.0, 200.0, "fairy") is True
    assert _hue_matches_type(140.0, 150.0, 200.0, "fairy") is False
    assert _hue_matches_type(175.0, 150.0, 200.0, "fairy") is False


def test_hue_matches_dragon_passthrough():
    """Dragon has no hue range, should always return True."""
    assert _hue_matches_type(100.0, 150.0, 200.0, "dragon") is True


# ---------- _detect_energy_type_from_color ----------


def test_detect_achromatic_darkness():
    assert _detect_energy_type_from_color(0.0, 30.0, 80.0) == "darkness"


def test_detect_achromatic_metal():
    assert _detect_energy_type_from_color(0.0, 30.0, 150.0) == "metal"


def test_detect_fire():
    assert _detect_energy_type_from_color(5.0, 100.0, 150.0) == "fire"


def test_detect_water():
    assert _detect_energy_type_from_color(100.0, 100.0, 150.0) == "water"


def test_detect_grass():
    assert _detect_energy_type_from_color(60.0, 100.0, 150.0) == "grass"


def test_detect_lightning():
    assert _detect_energy_type_from_color(30.0, 100.0, 150.0) == "lightning"


def test_detect_psychic():
    assert _detect_energy_type_from_color(150.0, 100.0, 150.0) == "psychic"


def test_detect_dim_green_not_darkness():
    """A dim green card (dark-artwork grass energy) should detect as grass, not darkness."""
    assert _detect_energy_type_from_color(60.0, 45.0, 100.0) == "grass"


def test_detect_teal_darkness_not_water():
    """A teal-hued darkness card should detect as darkness, not water."""
    assert _detect_energy_type_from_color(105.0, 75.0, 150.0) == "darkness"


def test_detect_bright_water_stays_water():
    """A bright saturated water card should still detect as water."""
    assert _detect_energy_type_from_color(100.0, 100.0, 170.0) == "water"


def test_detect_fairy():
    """Fairy pink (hue ~160-170) should detect as fairy."""
    assert _detect_energy_type_from_color(165.0, 150.0, 200.0) == "fairy"


def test_detect_fairy_not_psychic():
    """Hue 160 should detect as fairy, not psychic."""
    assert _detect_energy_type_from_color(160.0, 150.0, 200.0) == "fairy"


def test_detect_fairy_not_fire():
    """Hue 170 should detect as fairy, not fire."""
    assert _detect_energy_type_from_color(170.0, 150.0, 200.0) == "fairy"


def test_detect_psychic_not_fairy():
    """Hue 140 (solidly purple) should detect as psychic, not fairy."""
    assert _detect_energy_type_from_color(140.0, 150.0, 200.0) == "psychic"


def test_detect_ambiguous_returns_none():
    """A hue that doesn't match any range should return None."""
    # hue=82 falls between grass (35-80) and water (85-130)
    assert _detect_energy_type_from_color(82.0, 100.0, 150.0) is None


# ---------- _dominant_hue ----------


def _make_rgb_image(r: int, g: int, b: int, size: int = 200) -> Image.Image:
    """Create a solid-color RGB image."""
    arr = np.full((size, size, 3), [r, g, b], dtype=np.uint8)
    return Image.fromarray(arr, "RGB")


def test_dominant_hue_red_image():
    img = _make_rgb_image(255, 0, 0)
    hue, _sat, _val = _dominant_hue(img)
    # Red in OpenCV HSV is hue ~0 or ~180
    assert hue < 10 or hue > 170


def test_dominant_hue_green_image():
    img = _make_rgb_image(0, 255, 0)
    hue, _sat, _val = _dominant_hue(img)
    # Green in OpenCV HSV is hue ~60
    assert 50 < hue < 70


def test_dominant_hue_blue_image():
    img = _make_rgb_image(0, 0, 255)
    hue, _sat, _val = _dominant_hue(img)
    # Blue in OpenCV HSV is hue ~120
    assert 110 < hue < 130


def test_dominant_hue_pink_image():
    """Pink/magenta image should have fairy-range hue."""
    img = _make_rgb_image(255, 105, 180)
    hue, _sat, _val = _dominant_hue(img)
    assert 155 <= hue <= 172


def test_dominant_hue_low_saturation():
    """Gray image should have low saturation."""
    img = _make_rgb_image(128, 128, 128)
    _hue, sat, _val = _dominant_hue(img)
    assert sat < 10


# ---------- rerank_energy_by_color ----------


def _make_sr(card_id: str, combined_distance: float) -> StrategyResult:
    return StrategyResult(
        card_id=card_id,
        combined_distance=combined_distance,
        main_distance=int(combined_distance),
        query_hashes={"phash": MagicMock()},
    )


def test_rerank_empty_scored():
    img = Image.new("RGB", (100, 100))
    assert rerank_energy_by_color(img, []) is None


def test_rerank_non_energy_cards_returns_none():
    """When top candidates are not energy cards, reranking should not happen."""
    scored = [_make_sr("card-a", 2.0), _make_sr("card-b", 3.0)]
    img = _make_rgb_image(255, 0, 0)

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "card-a", "name": "Pikachu", "name_en": None, "language": "en"},
        {"id": "card-b", "name": "Charizard", "name_en": None, "language": "en"},
    ]

    with patch("app.services.identification.energy_color.get_connection", return_value=mock_conn):
        result = rerank_energy_by_color(img, scored)

    assert result is None


def test_rerank_correct_type_already_top_returns_none():
    """When the top match already has the correct energy type, no reranking needed."""
    scored = [_make_sr("fire-energy-1", 2.0), _make_sr("water-energy-1", 3.0)]
    img = _make_rgb_image(255, 30, 0)  # Red/fire color

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "fire-energy-1", "name": "Fire Energy", "name_en": None, "language": "en"},
        {"id": "water-energy-1", "name": "Water Energy", "name_en": None, "language": "en"},
    ]

    with patch("app.services.identification.energy_color.get_connection", return_value=mock_conn):
        result = rerank_energy_by_color(img, scored)

    assert result is None


def test_rerank_fairy_over_fire():
    """A pink card matched to fire energy should be reranked to fairy."""
    scored = [
        _make_sr("fire-energy-1", 2.0),
        _make_sr("fairy-energy-1", 3.0),
        _make_sr("water-energy-1", 4.0),
    ]
    img = _make_rgb_image(255, 105, 180)

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "fire-energy-1", "name": "Fire Energy", "name_en": None, "language": "en"},
        {"id": "fairy-energy-1", "name": "Fairy Energy", "name_en": None, "language": "en"},
        {"id": "water-energy-1", "name": "Water Energy", "name_en": None, "language": "en"},
    ]

    with patch("app.services.identification.energy_color.get_connection", return_value=mock_conn):
        result = rerank_energy_by_color(img, scored)

    assert result is not None
    assert result[0].card_id == "fairy-energy-1"


def test_rerank_keeps_psychic_top_on_pink_scan():
    """The 30th Celebration Psychic Energy (and Base Set's) reads pink, inside
    the fairy hue range — color must not swap a phash-best Psychic for Fairy."""
    scored = [
        _make_sr("mee-13", 11.9),
        _make_sr("water-energy-1", 16.5),
    ]
    img = _make_rgb_image(255, 105, 180)

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "mee-13", "name": "Basic Psychic Energy", "name_en": None, "language": "en"},
        {"id": "water-energy-1", "name": "Water Energy", "name_en": None, "language": "en"},
    ]

    with (
        patch("app.services.identification.energy_color.get_connection", return_value=mock_conn),
        patch(
            "app.services.identification.energy_color._search_energy_cards_by_type",
            return_value=[_make_sr("sm3-169", 23.6)],
        ),
    ):
        result = rerank_energy_by_color(img, scored)

    assert result is None


def test_rerank_promotes_correct_energy_type():
    """When the top match is wrong energy type, promote the correct one from candidates."""
    scored = [
        _make_sr("fire-energy-1", 2.0),
        _make_sr("water-energy-1", 3.0),
        _make_sr("grass-energy-1", 4.0),
    ]
    # Create a strongly blue image (water)
    img = _make_rgb_image(0, 50, 255)

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "fire-energy-1", "name": "Fire Energy", "name_en": None, "language": "en"},
        {"id": "water-energy-1", "name": "Water Energy", "name_en": None, "language": "en"},
        {"id": "grass-energy-1", "name": "Grass Energy", "name_en": None, "language": "en"},
    ]

    with patch("app.services.identification.energy_color.get_connection", return_value=mock_conn):
        result = rerank_energy_by_color(img, scored)

    assert result is not None
    assert result[0].card_id == "water-energy-1"


# ---------- non-energy top distance gate ----------


def _gold_trainer_scored():
    """Big Charm shape: decisive non-energy top, energies far behind."""
    return [
        _make_sr("swsh1-158", 14.8),
        _make_sr("metal-energy-1", 20.7),
        _make_sr("water-energy-1", 21.9),
    ]


def _gold_trainer_conn():
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "swsh1-158", "name": "Big Charm", "name_en": None, "language": "en"},
        {"id": "metal-energy-1", "name": "Metal Energy", "name_en": None, "language": "en"},
        {"id": "water-energy-1", "name": "Water Energy", "name_en": None, "language": "en"},
    ]
    return mock_conn


def test_rerank_non_energy_top_blocks_far_db_insert():
    """Gold trainer scan: hue reads fighting, DB-searched Fighting Energy sits
    far beyond the decisive non-energy top — must not be inserted."""
    img = _make_rgb_image(255, 165, 0)  # warm gold → fighting hue range

    with (
        patch("app.services.identification.energy_color.get_connection", return_value=_gold_trainer_conn()),
        patch(
            "app.services.identification.energy_color._search_energy_cards_by_type",
            return_value=[_make_sr("gym2-127", 26.2)],
        ),
    ):
        result = rerank_energy_by_color(img, _gold_trainer_scored())

    assert result is None


def test_rerank_non_energy_top_blocks_far_existing_swap():
    """Existing water candidate beyond the tie gap of a decisive non-energy
    top must not be swapped in either."""
    img = _make_rgb_image(0, 50, 255)  # blue → water

    with (
        patch("app.services.identification.energy_color.get_connection", return_value=_gold_trainer_conn()),
        patch(
            "app.services.identification.energy_color._search_energy_cards_by_type",
            return_value=[],
        ),
    ):
        result = rerank_energy_by_color(img, _gold_trainer_scored())

    assert result is None


def test_rerank_non_energy_top_allows_close_energy():
    """Achromatic rescue preserved: energy scan whose phash top is a wrong
    dark non-energy card, true darkness energy within the tie gap."""
    scored = [
        _make_sr("umbreon-1", 10.0),
        _make_sr("darkness-energy-1", 12.0),
        _make_sr("metal-energy-1", 13.0),
    ]
    img = _make_rgb_image(40, 40, 45)  # dark achromatic → darkness

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "umbreon-1", "name": "Umbreon", "name_en": None, "language": "en"},
        {"id": "darkness-energy-1", "name": "Darkness Energy", "name_en": None, "language": "en"},
        {"id": "metal-energy-1", "name": "Metal Energy", "name_en": None, "language": "en"},
    ]

    with patch("app.services.identification.energy_color.get_connection", return_value=mock_conn):
        result = rerank_energy_by_color(img, scored)

    assert result is not None
    assert result[0].card_id == "darkness-energy-1"


def test_rerank_energy_top_still_allows_far_db_insert():
    """When the top IS an energy (wrong type), color stays decisive — the
    distance gate applies only to non-energy tops."""
    scored = [
        _make_sr("fire-energy-1", 10.0),
        _make_sr("water-energy-1", 12.0),
    ]
    img = _make_rgb_image(255, 105, 180)  # pink → fairy, no phash support

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        {"id": "fire-energy-1", "name": "Fire Energy", "name_en": None, "language": "en"},
        {"id": "water-energy-1", "name": "Water Energy", "name_en": None, "language": "en"},
    ]

    with (
        patch("app.services.identification.energy_color.get_connection", return_value=mock_conn),
        patch(
            "app.services.identification.energy_color._search_energy_cards_by_type",
            return_value=[_make_sr("fairy-energy-db", 25.0)],
        ),
    ):
        result = rerank_energy_by_color(img, scored)

    assert result is not None
    assert result[0].card_id == "fairy-energy-db"
