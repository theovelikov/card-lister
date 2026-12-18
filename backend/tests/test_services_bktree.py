"""Tests for app.services.identification.bktree module."""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.identification.bktree import BKTree


def _hex_hash(hex_str: str) -> int:
    """Convert a hex string to an integer hash."""
    return int(hex_str, 16)


def _random_hash(seed: int | None = None) -> int:
    """Generate a random 64-bit integer hash."""
    rng = random.Random(seed)
    return rng.getrandbits(64)


# ---------------------------------------------------------------------------
# Basic operations
# ---------------------------------------------------------------------------


class TestBKTreeBasic:
    def test_empty_tree_search_returns_empty(self):
        tree = BKTree()
        results = tree.search(_hex_hash("0000000000000000"), 10)
        assert results == []

    def test_insert_single_exact_search(self):
        tree = BKTree()
        h = _hex_hash("a0b1c2d3e4f50617")
        tree.insert("card1", h)
        results = tree.search(h, 0)
        assert len(results) == 1
        assert results[0] == ("card1", 0)


# ---------------------------------------------------------------------------
# Distance filtering and sorting
# ---------------------------------------------------------------------------


class TestBKTreeFiltering:
    def test_max_distance_filtering(self):
        tree = BKTree()
        h_base = _hex_hash("0000000000000000")
        h_near = _hex_hash("0000000000000001")  # dist 1
        h_mid = _hex_hash("000000000000000f")  # dist 4
        h_far = _hex_hash("00000000000000ff")  # dist 8
        tree.insert("near", h_near)
        tree.insert("mid", h_mid)
        tree.insert("far", h_far)

        results = tree.search(h_base, 4)
        ids = [r[0] for r in results]
        assert "near" in ids
        assert "mid" in ids
        assert "far" not in ids

    def test_results_sorted_by_distance(self):
        tree = BKTree()
        h_base = _hex_hash("0000000000000000")
        # Insert in reverse distance order
        hashes = [
            ("far", _hex_hash("00000000000000ff")),  # dist 8
            ("mid", _hex_hash("000000000000000f")),  # dist 4
            ("near", _hex_hash("0000000000000001")),  # dist 1
            ("exact", _hex_hash("0000000000000000")),  # dist 0
        ]
        for cid, hval in hashes:
            tree.insert(cid, hval)

        results = tree.search(h_base, 10)
        distances = [r[1] for r in results]
        assert distances == sorted(distances)

    def test_zero_max_distance_returns_only_exact(self):
        tree = BKTree()
        h = _hex_hash("abcdef0123456789")
        tree.insert("exact", h)
        tree.insert("other", _hex_hash("abcdef0123456780"))

        results = tree.search(h, 0)
        assert len(results) == 1
        assert results[0][0] == "exact"


# ---------------------------------------------------------------------------
# Duplicate hashes and edge cases
# ---------------------------------------------------------------------------


class TestBKTreeDuplicates:
    def test_duplicate_hash_different_ids_both_appear(self):
        tree = BKTree()
        h = _hex_hash("1234567890abcdef")
        tree.insert("card_a", h)
        tree.insert("card_b", h)

        results = tree.search(h, 0)
        ids = {r[0] for r in results}
        assert "card_a" in ids
        assert "card_b" in ids
        assert tree.size == 2
