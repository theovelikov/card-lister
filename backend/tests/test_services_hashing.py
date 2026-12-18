"""Tests for app.services.identification.hashing module."""

import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.identification.hashing import (
    StrategyResult,
    compute_combined_distance,
    compute_confidence,
    compute_query_hashes,
    distance_to_confidence,
    hex_to_int,
)

# ---------------------------------------------------------------------------
# compute_query_hashes
# ---------------------------------------------------------------------------


class TestComputeQueryHashes:
    def test_returns_all_nine_keys(self):
        img = Image.new("RGB", (200, 200), "blue")
        hashes = compute_query_hashes(img)
        expected_keys = {
            "phash",
            "phash_r",
            "phash_g",
            "phash_b",
            "dhash",
            "dhash_r",
            "dhash_g",
            "dhash_b",
            "hue_phash",
        }
        assert set(hashes.keys()) == expected_keys

    def test_values_are_int(self):
        img = Image.new("RGB", (200, 200), "green")
        hashes = compute_query_hashes(img)
        for key, val in hashes.items():
            assert isinstance(val, int), f"{key} is not int"

    def test_deterministic(self):
        img = Image.new("RGB", (150, 150), "red")
        h1 = compute_query_hashes(img)
        h2 = compute_query_hashes(img)
        for key in h1:
            assert h1[key] == h2[key], f"{key} mismatch across calls"

    def test_different_images_produce_different_hashes(self):
        red = Image.new("RGB", (200, 200), (255, 0, 0))
        blue = Image.new("RGB", (200, 200), (0, 0, 255))
        h_red = compute_query_hashes(red)
        h_blue = compute_query_hashes(blue)
        # At least the color-channel hashes should differ
        assert h_red["phash_r"] != h_blue["phash_r"] or h_red["phash_b"] != h_blue["phash_b"]

    def test_handles_non_square_input(self):
        img = Image.new("RGB", (400, 100), "yellow")
        hashes = compute_query_hashes(img)
        assert len(hashes) == 9

    def test_handles_rgba_input(self):
        img = Image.new("RGBA", (128, 128), (100, 200, 50, 128))
        # RGBA has 4 channels; split()[:3] should still work
        hashes = compute_query_hashes(img)
        assert len(hashes) == 9


# ---------------------------------------------------------------------------
# compute_combined_distance
# ---------------------------------------------------------------------------


class TestComputeCombinedDistance:
    def _make_query_hashes(self, hex_str="a0b1c2d3e4f50617"):
        h = hex_to_int(hex_str)
        return {
            "phash": h,
            "phash_r": h,
            "phash_g": h,
            "phash_b": h,
            "dhash": h,
            "dhash_r": h,
            "dhash_g": h,
            "dhash_b": h,
        }

    def test_empty_card_entry_returns_main_distance_as_float(self):
        qh = self._make_query_hashes()
        result = compute_combined_distance(qh, {}, 12)
        assert result == 12.0
        assert isinstance(result, float)

    def test_empty_card_entry_none_returns_float(self):
        qh = self._make_query_hashes()
        # Explicitly empty dict
        result = compute_combined_distance(qh, {}, 7)
        assert result == 7.0

    def test_with_color_channels_reduces_distance(self):
        qh = self._make_query_hashes("0000000000000000")
        # Card entry with identical hashes -> color distance 0
        card_entry = {
            "phash_r": hex_to_int("0000000000000000"),
            "phash_g": hex_to_int("0000000000000000"),
            "phash_b": hex_to_int("0000000000000000"),
        }
        result = compute_combined_distance(qh, card_entry, 10)
        # phash_combined = 10 * (1 - 0.4) + 0 * 0.4 = 6.0
        assert result == pytest.approx(6.0)

    def test_with_dhash_blends_correctly(self):
        qh = self._make_query_hashes("0000000000000000")
        card_entry = {
            "phash_r": hex_to_int("0000000000000000"),
            "phash_g": hex_to_int("0000000000000000"),
            "phash_b": hex_to_int("0000000000000000"),
            "dhash": hex_to_int("0000000000000000"),
            "dhash_r": hex_to_int("0000000000000000"),
            "dhash_g": hex_to_int("0000000000000000"),
            "dhash_b": hex_to_int("0000000000000000"),
        }
        result = compute_combined_distance(qh, card_entry, 10)
        # phash_combined = 10 * 0.6 + 0 * 0.4 = 6.0
        # dhash_combined = 0 * 0.6 + 0 * 0.4 = 0.0
        # final = 6.0 * 0.75 + 0.0 * 0.25 = 4.5
        assert result == pytest.approx(4.5)

    def test_custom_color_weight(self):
        qh = self._make_query_hashes("0000000000000000")
        card_entry = {
            "phash_r": hex_to_int("0000000000000000"),
            "phash_g": hex_to_int("0000000000000000"),
            "phash_b": hex_to_int("0000000000000000"),
        }
        result = compute_combined_distance(qh, card_entry, 10, color_weight=0.5)
        # phash_combined = 10 * 0.5 + 0 * 0.5 = 5.0
        assert result == pytest.approx(5.0)

    def test_no_dhash_in_card_entry(self):
        qh = self._make_query_hashes("0000000000000000")
        card_entry = {
            "phash_r": hex_to_int("0000000000000000"),
            "phash_g": hex_to_int("0000000000000000"),
            "phash_b": hex_to_int("0000000000000000"),
        }
        result = compute_combined_distance(qh, card_entry, 8)
        # phash_combined = 8 * 0.6 + 0 * 0.4 = 4.8, no dhash blend
        assert result == pytest.approx(4.8)


# ---------------------------------------------------------------------------
# distance_to_confidence
# ---------------------------------------------------------------------------


class TestDistanceToConfidence:
    def test_zero_distance_is_100(self):
        assert distance_to_confidence(0) == 100.0

    def test_negative_distance_is_100(self):
        assert distance_to_confidence(-1) == 100.0
        assert distance_to_confidence(-100) == 100.0

    def test_max_distance_is_zero(self):
        assert distance_to_confidence(22) == 0.0

    def test_beyond_max_distance_is_zero(self):
        assert distance_to_confidence(30) == 0.0
        assert distance_to_confidence(100) == 0.0

    def test_high_confidence_boundary(self):
        # dist=4 -> 100 - (4/4)*5 = 95
        assert distance_to_confidence(4) == 95.0

    def test_medium_confidence_boundary(self):
        # dist=10 -> 95 - ((10-4)/6)*25 = 95 - 25 = 70
        assert distance_to_confidence(10) == 70.0

    def test_midpoint_in_high_range(self):
        # dist=2 -> 100 - (2/4)*5 = 100 - 2.5 = 97.5
        assert distance_to_confidence(2) == 97.5

    def test_midpoint_in_medium_range(self):
        # dist=7 -> 95 - ((7-4)/6)*25 = 95 - 12.5 = 82.5
        assert distance_to_confidence(7) == 82.5

    def test_in_low_range(self):
        # dist=16 -> 70 - ((16-10)/12)*70 = 70 - 35 = 35
        assert distance_to_confidence(16) == 35.0

    @pytest.mark.parametrize(
        "dist,expected",
        [
            (0, 100.0),
            (1, 98.75),
            (4, 95.0),
            (10, 70.0),
            (22, 0.0),
        ],
    )
    def test_parametrized_boundaries(self, dist, expected):
        assert distance_to_confidence(dist) == pytest.approx(expected)


# ---------------------------------------------------------------------------
# compute_confidence
# ---------------------------------------------------------------------------


class TestComputeConfidence:
    def _sr(self, card_id, combined_dist, main_dist=0):
        return StrategyResult(
            card_id=card_id,
            combined_distance=combined_dist,
            main_distance=main_dist,
            query_hashes={},
        )

    def test_empty_list_returns_zero(self):
        assert compute_confidence([]) == 0.0

    def test_invalid_index_returns_zero(self):
        results = [self._sr("a", 5.0)]
        assert compute_confidence(results, index=5) == 0.0

    def test_single_result_capped_at_99(self):
        # dist=0 -> base=100, but single result caps at 99
        results = [self._sr("a", 0.0)]
        assert compute_confidence(results) == 99.0

    def test_gap_bonus_applied(self):
        # first dist=4 -> base=95, second dist=14 -> gap=10, bonus=min(30,15)=15
        # total = 95 + 15 = 110 -> capped at 99
        results = [self._sr("a", 4.0), self._sr("b", 14.0)]
        assert compute_confidence(results) == 99.0

    def test_gap_bonus_moderate(self):
        # first dist=10 -> base=70, second dist=12 -> gap=2, bonus=min(6,15)=6
        # total = 76
        results = [self._sr("a", 10.0), self._sr("b", 12.0)]
        assert compute_confidence(results) == 76.0

    def test_gap_bonus_capped_at_15(self):
        # gap=20, bonus=min(60,15)=15
        results = [self._sr("a", 0.0), self._sr("b", 20.0)]
        # base=100, bonus=15, total=115 -> capped at 99
        assert compute_confidence(results) == 99.0

    def test_gap_bonus_small_gap(self):
        # first dist=10 -> base=70, second dist=11 -> gap=1, bonus=min(3,15)=3
        # total = 73
        results = [self._sr("a", 10.0), self._sr("b", 11.0)]
        assert compute_confidence(results) == 73.0

    def test_index_parameter(self):
        results = [self._sr("a", 2.0), self._sr("b", 8.0), self._sr("c", 20.0)]
        # index=1: dist=8 -> base = 95 - ((8-4)/6)*25 = 95 - 16.67 = 78.33
        # gap = 20 - 8 = 12, bonus = min(36, 15) = 15
        # total = 78.33 + 15 = 93.33 -> capped at 93.33
        conf = compute_confidence(results, index=1)
        assert conf == pytest.approx(93.33, abs=0.1)

    def test_no_gap_when_last_result(self):
        results = [self._sr("a", 2.0), self._sr("b", 8.0)]
        # index=1 is last, no next -> just base capped at 99
        conf = compute_confidence(results, index=1)
        base = distance_to_confidence(8.0)
        assert conf == min(base, 99.0)
