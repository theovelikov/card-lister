"""One listing must sell one card, and a group must show the card it sells.

Two defects met on eBay listing 206000000105: its two available slots held
*different* printings (a plain Reverse Holo and a Poké Ball Holo), and the row
the UI projected onto the group was the older one — so the header advertised the
wrong finish and nothing anywhere flagged the conflict.
"""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.inventory_db.queries import _identity_rank
from app.services import inventory_service


def _row(id_, *, name="", set_name="", number="", updated=""):
    return {"id": id_, "card_name": name, "set_name": set_name, "card_number": number, "updated_at": updated}


class TestGroupIdentityProjection:
    def test_complete_identity_beats_a_lower_id(self):
        """The 2026-06 row won on age alone and shadowed the corrected 2026-07 one."""
        stale = _row(1502, updated="2026-06-03")
        corrected = _row(3639, name="Noctowl", set_name="Prismatic Evolutions", number="78", updated="2026-07-22")
        assert max([stale, corrected], key=_identity_rank) is corrected

    def test_recency_breaks_ties_between_complete_rows(self):
        older = _row(10, name="Pikachu", set_name="151", number="25", updated="2026-01-01")
        newer = _row(11, name="Pikachu", set_name="151", number="58", updated="2026-05-01")
        assert max([older, newer], key=_identity_rank) is newer


class TestMixedIdentityDetection:
    """Per-slot eBay aspects are the evidence: ``inventory.finish`` said
    "Reverse Holo" for both Noctowl rows even though the listing advertised two
    different finishes, which is how they merged onto one listing to begin with."""

    def _run(self, rows, aspects):
        with (
            patch.object(inventory_service, "get_inventory_db") as db,
            patch("app.services.ebay_inventory_cache.enrich._load_aspects_cache", return_value=aspects),
        ):
            db.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = rows
            return inventory_service.find_mixed_identity_listings()

    @staticmethod
    def _row(id_, item_id, slot, finish="", number="78"):
        return {
            "id": id_,
            "ebay_item_id": item_id,
            "storage_location": slot,
            "title": "Noctowl",
            "card_name": "Noctowl",
            "set_name": "Prismatic Evolutions",
            "card_number": number,
            "finish": finish,
        }

    def test_poke_ball_and_plain_reverse_are_flagged(self):
        rows = [self._row(1, "ITEM", "A"), self._row(2, "ITEM", "B")]
        aspects = {"A": {"Finish": "Reverse Holo"}, "B": {"Finish": "Poke Ball Holo"}}
        out = self._run(rows, aspects)
        assert len(out) == 1 and out[0]["ebay_item_id"] == "ITEM"
        assert {v["finish"] for v in out[0]["variants"]} == {"reverse_holofoil", "poke_ball_holofoil"}

    def test_holo_and_holofoil_are_the_same_card(self):
        """Spelling, not a variant — flagging these would bury the real ones."""
        rows = [self._row(1, "ITEM", "A"), self._row(2, "ITEM", "B")]
        assert self._run(rows, {"A": {"Finish": "Holo"}, "B": {"Finish": "Holofoil"}}) == []

    def test_different_collector_numbers_are_flagged(self):
        """Chespin 7/8/9 shared one listing — same finish, three different cards."""
        rows = [
            self._row(1, "ITEM", "A", number="7"),
            self._row(2, "ITEM", "B", number="8"),
            self._row(3, "ITEM", "C", number="9"),
        ]
        aspects = {s: {"Finish": "Normal", "Card Number": n} for s, n in (("A", "7"), ("B", "8"), ("C", "9"))}
        out = self._run(rows, aspects)
        assert len(out) == 1
        assert {v["card_number"] for v in out[0]["variants"]} == {"7", "8", "9"}


class TestFinishAspectCleanup:
    """The repair must be provable, not a guess: a leading number is only a leak
    when it *is* this card's collector number."""

    @staticmethod
    def _clean(raw, number=""):
        # Load the script by path rather than putting scripts/ on sys.path, where
        # its ~60 module names could shadow a real import for the whole session.
        import importlib.util

        path = Path(__file__).resolve().parent.parent / "scripts" / "fix_malformed_finish_aspects.py"
        spec = importlib.util.spec_from_file_location("_fix_malformed_finish_aspects", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.clean_finish(raw, number)

    def test_leaked_card_number_is_stripped(self):
        assert self._clean("38 Normal", "38") == "Normal"
        assert self._clean("011 Reverse Holo", "011/165") == "Reverse Holo"

    def test_a_number_that_is_not_the_card_number_stays(self):
        """ "2022 Copyright Date Holo" is a real variant — the year is the point."""
        assert self._clean("2022 Copyright Date Holo", "66") is None
