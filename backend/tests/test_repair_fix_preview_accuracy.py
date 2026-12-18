"""Accuracy-guard tests for the listing-health title optimizer.

The optimizer must never mess up a finish or condition: it preserves the finish a
listing already advertises, never asserts a possibly-wrong default condition, and
rejects any rewrite that would alter the finish.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.condition_resolution import resolve_condition_trusted
from app.services.listing_health.repair import _finish_compatible, _safe_finish
from tests.conftest import _make_card

# ---------------------------------------------------------------------------
# _safe_finish — the original title's finish is sacred
# ---------------------------------------------------------------------------


class TestSafeFinish:
    def test_original_reverse_holo_survives_stale_normal(self):
        # The exact bug: a stale stored "Normal" must not erase a title's Reverse Holo.
        card = _make_card(rarity="Rare Holo")
        finish, note = _safe_finish("Normal", "Pikachu 25/102 Base Set Reverse Holo NM", card)
        assert finish == "Reverse Holo"
        assert "Reverse Holo" in note

    def test_original_finish_wins_over_different_resolved(self):
        card = _make_card(rarity="Rare Holo")
        finish, _ = _safe_finish("Holo", "Charizard Base Set Reverse Holo", card)
        assert finish == "Reverse Holo"

    def test_more_specific_resolved_upgrades_generic_title(self):
        card = _make_card(rarity="Rare Holo")
        finish, note = _safe_finish("Poke Ball Holo", "Pikachu Holo", card)
        assert finish == "Poke Ball Holo"
        assert "Upgraded" in note

    def test_holo_rarity_derived_when_silent(self):
        card = _make_card(rarity="Rare Holo")
        finish, note = _safe_finish("", "Pikachu 25/102 Base Set", card)
        assert finish == "Holo"
        assert "Derived" in note

    def test_non_holo_silent_omits_finish(self):
        card = _make_card(rarity="Common")
        finish, note = _safe_finish("", "Pikachu 25/102 Base Set", card)
        assert finish == ""
        assert note is None

    def test_explicit_normal_kept(self):
        card = _make_card(rarity="Common")
        finish, _ = _safe_finish("Normal", "Pikachu 25/102 Base Set", card)
        assert finish == "Normal"

    def test_trusted_resolved_finish_used_when_title_silent(self):
        card = _make_card(rarity="Common")
        finish, _ = _safe_finish("Reverse Holo", "Pikachu 25/102 Base Set", card)
        assert finish == "Reverse Holo"


# ---------------------------------------------------------------------------
# _finish_compatible — post-rewrite safety net
# ---------------------------------------------------------------------------


class TestFinishCompatible:
    def test_dropped_finish_rejected(self):
        assert _finish_compatible("Pikachu Reverse Holo", "Pikachu") is False

    def test_holo_to_reverse_flip_rejected(self):
        assert _finish_compatible("Pikachu Holo", "Pikachu Reverse Holo") is False

    def test_reverse_to_holo_flip_rejected(self):
        assert _finish_compatible("Pikachu Reverse Holo", "Pikachu Holo") is False

    def test_specific_upgrade_allowed(self):
        assert _finish_compatible("Pikachu Holo", "Pikachu Poke Ball Holo") is True

    def test_same_finish_allowed(self):
        assert _finish_compatible("Pikachu Reverse Holo", "Charizard Reverse Holo NM") is True

    def test_original_without_finish_never_blocks(self):
        assert _finish_compatible("Pikachu Base Set", "Pikachu Base Set Holo") is True


# ---------------------------------------------------------------------------
# resolve_condition_trusted — never assert an unknown condition
# ---------------------------------------------------------------------------


class TestResolveConditionTrusted:
    def test_inventory_overrides_title(self):
        # Inventory is authoritative: a title saying NM is corrected to the DB's LP.
        item = {"item_id": "1", "title": "Pikachu Base Set NM"}
        inv = {"1": {"condition": "LP"}}
        assert resolve_condition_trusted(item, inv) == ("LP", True)

    def test_title_condition_trusted_when_no_inventory(self):
        item = {"item_id": "1", "title": "Pikachu Base Set (LP)"}
        assert resolve_condition_trusted(item, {}) == ("LP", True)

    def test_unknown_returns_untrusted_empty(self):
        item = {"item_id": "1", "title": "Pikachu Base Set"}
        cond, trusted = resolve_condition_trusted(item, {})
        assert cond == ""
        assert trusted is False

    def test_sku_encoded_condition_trusted(self):
        item = {"item_id": "1", "title": "Pikachu Base Set", "sku": "PKMN-base1-25-MP-001"}
        assert resolve_condition_trusted(item, {}) == ("MP", True)
